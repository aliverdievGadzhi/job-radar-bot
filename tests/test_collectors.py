import httpx

from src.collectors.arbeitnow import ArbeitnowCollector
from src.collectors.bundesagentur import BundesagenturCollector
from src.collectors import base as collectors_base
from src.collectors.base import SourceBlocked
from src.collectors.linkedin import LinkedInPublicCollector, extract_linkedin_job_id, parse_job_detail
from src.collectors.manual import ManualInputError, job_from_input
from src.models import UserPrefs

import pytest

PREFS = UserPrefs(role_formats=["Werkstudent"], locations=["Darmstadt"])


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    """Replace asyncio.sleep in collectors: tests stay fast, delays are recorded for asserts."""
    recorded: list[float] = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(collectors_base.asyncio, "sleep", fake_sleep)
    return recorded


LI_SEARCH = """
<li><div class="base-card job-search-card" data-entity-urn="urn:li:jobPosting:4011111111">
  <a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/werkstudent-python-at-acme-4011111111?trk=x"></a>
  <h3 class="base-search-card__title"> Werkstudent Python (m/w/d) </h3>
  <h4 class="base-search-card__subtitle"><a>ACME</a></h4>
  <span class="job-search-card__location">Darmstadt, Hesse, Germany</span>
  <time datetime="2026-11-28"></time>
</div></li>
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4022222222">
  <a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/4022222222"></a>
  <h3 class="base-search-card__title">Working Student Data</h3>
</div></li>
"""
LI_DETAIL = """<section><h2 class="top-card-layout__title">Werkstudent Python</h2>
<a class="topcard__org-name-link">ACME</a>
<div class="show-more-less-html__markup"><p>Wir suchen <b>Python</b>-Talente.</p><p>Mail: jobs@acme.de</p></div></section>"""


# a full page (>= PAGE_SIZE // 2 cards) so the collector asks for the next page
LI_SEARCH_FULL = "".join(
    f'<li><div class="base-card" data-entity-urn="urn:li:jobPosting:40500000{i:02d}">'
    f'<a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/40500000{i:02d}"></a>'
    f"<h3>Werkstudent {i}</h3></div></li>"
    for i in range(13)
)

def client_with(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_linkedin_search_and_enrich(sleeps):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request.url)
        assert "Mozilla" in request.headers["user-agent"]
        assert "cookie" not in request.headers
        if "seeMoreJobPostings" in request.url.path:
            if request.url.params["start"] == "0":
                return httpx.Response(200, text=LI_SEARCH)
            return httpx.Response(200, text="")
        return httpx.Response(200, text=LI_DETAIL)

    c = LinkedInPublicCollector(client_with(handler), max_pages=2)
    jobs = await c.collect(PREFS)
    assert [j.title for j in jobs] == ["Werkstudent Python (m/w/d)", "Working Student Data"]
    assert jobs[0].url == "https://www.linkedin.com/jobs/view/4011111111/"
    assert jobs[0].company == "ACME" and jobs[0].location.startswith("Darmstadt")
    enriched = await c.enrich(jobs[0])
    assert "Python-Talente" in enriched.description_text
    assert enriched.contact_email == "jobs@acme.de"
    # one pause after the search page, one after the detail page, all within the default range
    assert len(sleeps) == 2
    assert all(3.5 <= s <= 6.5 for s in sleeps)


async def test_linkedin_custom_delay_range(sleeps):
    c = LinkedInPublicCollector(client_with(lambda r: httpx.Response(200, text=LI_DETAIL)), delay=(1.0, 1.5))
    await c.enrich(make_li_job("4011111111"))
    assert len(sleeps) == 1 and 1.0 <= sleeps[0] <= 1.5


def make_li_job(native_id):
    from src.models import JobPosting, make_job_id
    return JobPosting(id=make_job_id("linkedin", native_id), source="linkedin", title="Werkstudent",
                      url=f"https://www.linkedin.com/jobs/view/{native_id}/")


@pytest.mark.parametrize("status", [429, 999])
async def test_linkedin_detail_block_stops_further_requests(status):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, text=LI_DETAIL) if len(calls) == 1 else httpx.Response(status)

    c = LinkedInPublicCollector(client_with(handler))
    ok = await c.enrich(make_li_job("4011111111"))
    assert "Python-Talente" in ok.description_text
    with pytest.raises(SourceBlocked):
        await c.enrich(make_li_job("4022222222"))
    with pytest.raises(SourceBlocked):
        await c.enrich(make_li_job("4033333333"))
    assert len(calls) == 2  # the third job never hit the network
    assert c.blocked and any(str(status) in w for w in c.warnings)


@pytest.mark.parametrize("status", [429, 999])
async def test_linkedin_search_block_returns_jobs_so_far(status):
    calls = []

    def handler(request):
        calls.append(request.url)
        if request.url.params["location"].startswith("Darmstadt"):
            return httpx.Response(200, text=LI_SEARCH)
        return httpx.Response(status)

    prefs = UserPrefs(role_formats=["Werkstudent", "Praktikum"], locations=["Darmstadt", "Mainz"])
    c = LinkedInPublicCollector(client_with(handler), max_pages=2)
    jobs = await c.collect(prefs)
    assert len(jobs) == 2  # collected before the block
    assert len(calls) == 2  # Darmstadt ok, Mainz blocked, Praktikum queries never sent
    assert c.blocked and any("blocked" in w for w in c.warnings)
    with pytest.raises(SourceBlocked):  # details are skipped for the rest of the scan
        await c.enrich(jobs[0])
    assert len(calls) == 2


async def test_linkedin_status_block_on_later_page_is_not_end_of_results():
    def handler(request):
        if request.url.params["start"] == "0":
            return httpx.Response(200, text=LI_SEARCH_FULL)
        return httpx.Response(429)

    c = LinkedInPublicCollector(client_with(handler), max_pages=3)
    jobs = await c.collect(PREFS)
    assert len(jobs) == 13 and c.blocked


async def test_linkedin_429_does_not_raise():
    c = LinkedInPublicCollector(client_with(lambda r: httpx.Response(429)))
    assert await c.collect(PREFS) == []
    assert any("blocked" in w for w in c.warnings)


async def test_linkedin_captcha_page_is_detected():
    c = LinkedInPublicCollector(client_with(lambda r: httpx.Response(200, text="<html>captcha</html>")))
    assert await c.collect(PREFS) == []
    assert c.warnings


def test_linkedin_job_id_extraction():
    assert extract_linkedin_job_id("https://www.linkedin.com/jobs/view/werkstudent-x-4012345678/") == "4012345678"
    assert extract_linkedin_job_id("https://www.linkedin.com/jobs/search/?currentJobId=4012345678&x=1") == "4012345678"
    assert extract_linkedin_job_id("https://example.org") is None
    assert parse_job_detail(LI_DETAIL)["title"] == "Werkstudent Python"


async def test_arbeitnow_parses_and_paginates():
    payload = {
        "data": [{"slug": "dev-acme", "company_name": "ACME", "title": "Werkstudent Backend",
                  "description": "<p>Python &amp; SQL</p>", "remote": True, "url": "https://arbeitnow.com/jobs/dev-acme",
                  "tags": ["IT"], "job_types": ["working student"], "location": "Berlin", "created_at": 1764000000}],
        "links": {"next": None},
    }
    c = ArbeitnowCollector(client_with(lambda r: httpx.Response(200, json=payload)))
    jobs = await c.collect(PREFS)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.location == "Berlin (Remote)"
    assert "Python & SQL" in job.description_text and "working student" in job.description_text
    assert job.published_at is not None


async def test_arbeitnow_network_error_is_graceful():
    def handler(request):
        raise httpx.ConnectError("down")

    c = ArbeitnowCollector(client_with(handler))
    assert await c.collect(PREFS) == []
    assert c.warnings


async def test_bundesagentur_parses_enriches_and_sends_api_key():
    payload = {"ergebnisliste": [{
        "referenznummer": "10000-123-S", "stellenangebotsTitel": "Werkstudent Softwareentwicklung",
        "alleBerufe": ["Informatiker/in"], "firma": "Muster AG", "datumErsteVeroeffentlichung": "2026-11-27",
        "homeofficemoeglich": True,
        "stellenlokationen": [{"adresse": {"ort": "Darmstadt", "region": "HESSEN"}}],
    }]}
    detail = {"stellenangebotsBeschreibung": "Du entwickelst Python-Services. Bewerbung an jobs@muster.de " * 2}

    def handler(request):
        assert request.headers["X-API-Key"] == "jobboerse-jobsuche"
        if "/jobdetails/" in request.url.path:
            assert request.url.path.endswith("MTAwMDAtMTIzLVM=")  # base64(refnr)
            return httpx.Response(200, json=detail)
        assert request.url.path.endswith("/pc/v6/jobs")
        assert request.url.params["was"] == "Werkstudent" and request.url.params["wo"] == "Darmstadt"
        return httpx.Response(200, json=payload)

    c = BundesagenturCollector(client_with(handler))
    jobs = await c.collect(PREFS)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.url.endswith("/jobdetail/10000-123-S")
    assert job.location == "Darmstadt, Hessen (Remote möglich)"
    assert "Informatiker" in job.description_text
    enriched = await c.enrich(job)
    assert "Python-Services" in enriched.description_text and enriched.contact_email == "jobs@muster.de"


async def test_bundesagentur_timeout_is_graceful():
    def handler(request):
        raise httpx.ReadTimeout("slow")

    c = BundesagenturCollector(client_with(handler))
    assert await c.collect(PREFS) == []
    assert "timeout" in c.warnings[0]


async def test_manual_text_and_url():
    text = "Werkstudent Python (m/w/d)\nWir suchen Unterstützung im Backend-Team mit Python und SQL. Kontakt: hr@x.de"
    job = await job_from_input(text)
    assert job.source == "manual" and job.title == "Werkstudent Python (m/w/d)"
    assert job.contact_email == "hr@x.de"

    page = "<html><body><main><h1>Junior Dev</h1><p>" + "Python Aufgaben. " * 30 + "</p></main></body></html>"
    job2 = await job_from_input("https://jobs.example.org/42", client_with(lambda r: httpx.Response(200, text=page)))
    assert job2.title == "Junior Dev" and job2.url == "https://jobs.example.org/42"

    with pytest.raises(ManualInputError):
        await job_from_input("zu kurz")


async def test_manual_linkedin_url_uses_guest_api():
    def handler(request):
        assert "jobs-guest/jobs/api/jobPosting/4012345678" in str(request.url)
        return httpx.Response(200, text=LI_DETAIL)

    job = await job_from_input("https://www.linkedin.com/jobs/view/4012345678/", client_with(handler))
    assert job.title == "Werkstudent Python" and job.source == "linkedin"
