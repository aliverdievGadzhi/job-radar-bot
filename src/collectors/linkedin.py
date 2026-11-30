"""LinkedIn public (guest) job search — no login, no cookies.

Be gentle: randomized delays, few pages, hard cap on jobs per run. If LinkedIn answers with
429/403/empty body/captcha/authwall we log a warning and stop this source only.
"""

import logging
import re
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

from ..models import JobPosting, UserPrefs, make_job_id
from ..text import extract_email, html_to_text
from .base import BaseCollector, browser_headers, polite_sleep

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
VIEW_URL = "https://www.linkedin.com/jobs/view/{job_id}/"
PAGE_SIZE = 25

LOCATION_MAP = {
    "rhein-main": "Frankfurt Rhine-Main Metropolitan Area",
    "remote": "Germany",
}

_JOB_ID_RE = re.compile(r"(?:currentJobId=|/jobs/view/(?:[^/?#]*?-)?|jobPosting[:/])(\d{6,})")


class LinkedInBlocked(Exception):
    pass


def extract_linkedin_job_id(url: str) -> str | None:
    m = _JOB_ID_RE.search(url)
    return m.group(1) if m else None


def _looks_blocked(text: str) -> bool:
    low = text[:5000].lower()
    return not text.strip() or "captcha" in low or "authwall" in low or ("challenge" in low and "security" in low)


def parse_search_results(html: str) -> list[JobPosting]:
    soup = BeautifulSoup(html, "html.parser")
    jobs: list[JobPosting] = []
    for card in soup.select("div.base-card, div.job-search-card, li"):
        urn = card.get("data-entity-urn", "")
        link = card.select_one("a.base-card__full-link, a[href*='/jobs/view/']")
        title_el = card.select_one("h3.base-search-card__title, h3")
        if not link or not title_el:
            continue
        href = link.get("href", "").split("?")[0]
        job_id = urn.rsplit(":", 1)[-1] if urn else extract_linkedin_job_id(href)
        if not job_id or not job_id.isdigit():
            continue
        company_el = card.select_one("h4.base-search-card__subtitle, h4")
        loc_el = card.select_one("span.job-search-card__location")
        time_el = card.select_one("time")
        published = None
        if time_el and time_el.get("datetime"):
            try:
                published = datetime.fromisoformat(time_el["datetime"])
            except ValueError:
                pass
        jobs.append(
            JobPosting(
                id=make_job_id("linkedin", job_id),
                source="linkedin",
                title=title_el.get_text(strip=True),
                company=company_el.get_text(strip=True) if company_el else None,
                location=loc_el.get_text(strip=True) if loc_el else None,
                url=VIEW_URL.format(job_id=job_id),
                published_at=published,
            )
        )
    # cards may be nested (li > div.base-card): dedupe by id preserving order
    unique = {j.id: j for j in jobs}
    return list(unique.values())


def parse_job_detail(html: str) -> dict[str, str | None]:
    soup = BeautifulSoup(html, "html.parser")
    desc = soup.select_one("div.show-more-less-html__markup, div.description__text")
    title = soup.select_one("h2.top-card-layout__title, h1, h2")
    company = soup.select_one("a.topcard__org-name-link, span.topcard__flavor")
    location = soup.select_one("span.topcard__flavor--bullet")
    desc_html = str(desc) if desc else None
    desc_text = html_to_text(desc_html)
    return {
        "title": title.get_text(strip=True) if title else None,
        "company": company.get_text(strip=True) if company else None,
        "location": location.get_text(strip=True) if location else None,
        "description_html": desc_html,
        "description_text": desc_text,
        "contact_email": extract_email(desc_text),
    }


class LinkedInPublicCollector(BaseCollector):
    name = "linkedin"

    def __init__(self, client: httpx.AsyncClient | None = None, max_pages: int = 2, max_jobs: int = 40,
                 delay: tuple[float, float] = (2.0, 5.0)):
        super().__init__(client)
        self.max_pages = max_pages
        self.max_jobs = max_jobs
        self.delay = delay

    async def _get(self, url: str, params: dict | None = None) -> str:
        resp = await self.client().get(url, params=params, headers=browser_headers())
        if resp.status_code in (403, 429, 999):
            raise LinkedInBlocked(f"HTTP {resp.status_code}")
        resp.raise_for_status()
        if _looks_blocked(resp.text):
            raise LinkedInBlocked("empty response or captcha/authwall")
        return resp.text

    async def _collect(self, prefs: UserPrefs) -> list[JobPosting]:
        found: dict[str, JobPosting] = {}
        queries = prefs.role_formats or ["Werkstudent"]
        locations = prefs.locations or ["Germany"]
        try:
            for query in queries:
                for loc in locations:
                    for page in range(self.max_pages):
                        if len(found) >= self.max_jobs:
                            return list(found.values())
                        params = {
                            "keywords": query,
                            "location": LOCATION_MAP.get(loc.lower(), f"{loc}, Germany"),
                            "f_TPR": "r604800",  # posted in the last 7 days
                            "start": page * PAGE_SIZE,
                        }
                        if loc.lower() == "remote":
                            params["f_WT"] = "2"
                        try:
                            html = await self._get(SEARCH_URL, params)
                        except httpx.HTTPStatusError as exc:
                            if exc.response.status_code == 400:  # past last page
                                break
                            raise
                        except LinkedInBlocked as exc:
                            if page > 0:  # LinkedIn returns an empty body after the last page
                                break
                            raise
                        batch = parse_search_results(html)
                        for job in batch:
                            found.setdefault(job.id, job)
                        await polite_sleep(*self.delay)
                        if len(batch) < PAGE_SIZE // 2:
                            break
        except LinkedInBlocked as exc:
            self.warn(f"blocked ({exc}); returning {len(found)} jobs collected so far")
        except httpx.HTTPError as exc:
            self.warn(f"network error: {exc!r}")
        return list(found.values())[: self.max_jobs]

    async def enrich(self, job: JobPosting) -> JobPosting:
        """Load the public detail page for a single job (called only for unseen jobs)."""
        native_id = extract_linkedin_job_id(job.url)
        if not native_id:
            return job
        try:
            html = await self._get(DETAIL_URL.format(job_id=native_id))
        except (LinkedInBlocked, httpx.HTTPError) as exc:
            self.warn(f"detail {native_id} failed: {exc!r}")
            return job
        finally:
            await polite_sleep(*self.delay)
        detail = parse_job_detail(html)
        update = {k: v for k, v in detail.items() if v and not getattr(job, k, None)}
        update["description_html"] = detail["description_html"]
        update["description_text"] = detail["description_text"] or job.description_text
        return job.model_copy(update=update)

    async def fetch_by_url(self, url: str) -> JobPosting | None:
        """Used by /check for a pasted LinkedIn link."""
        native_id = extract_linkedin_job_id(url)
        if not native_id:
            return None
        stub = JobPosting(id=make_job_id("linkedin", native_id), source="linkedin", title="",
                          url=VIEW_URL.format(job_id=native_id))
        self.delay = (0.0, 0.0)
        job = await self.enrich(stub)
        return job if job.description_text else None
