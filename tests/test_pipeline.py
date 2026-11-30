from src.collectors.base import BaseCollector
from src.pipeline import Pipeline, clean_job, pick_language
from src.models import UserPrefs
from tests.conftest import FakeLLM, make_eval, make_job


class StaticCollector(BaseCollector):
    name = "static"

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs
        self.enriched = []

    async def _collect(self, prefs):
        return list(self.jobs)

    async def enrich(self, job):
        self.enriched.append(job.id)
        return job


class BrokenCollector(BaseCollector):
    name = "broken"

    async def _collect(self, prefs):
        raise RuntimeError("boom")


JOBS = [
    make_job("good", title="Werkstudent Python Backend"),
    make_job("senior", title="Senior Python Engineer"),
    make_job("far", title="Werkstudent Python", location="München"),
    make_job("good", title="Werkstudent Python Backend"),  # duplicate inside one batch
]


async def test_scan_flow(db):
    llm = FakeLLM(score=8)
    collector = StaticCollector(JOBS)
    pipeline = Pipeline(db, llm, [collector, BrokenCollector()])
    cards = []

    async def notify(job, evaluation):
        cards.append((job.id, evaluation.score))

    report = await pipeline.run_scan(notify)
    assert report.collected == 4
    assert report.duplicates == 1
    assert report.filtered == 2
    assert report.evaluated == 1 and report.cards_sent == 1
    assert any("broken" in e for e in report.errors)
    good_id = JOBS[0].id
    assert cards == [(good_id, 8)]
    # senior job rejected by the cheap title check -> no detail fetch
    assert JOBS[1].id not in collector.enriched
    row = db.get_job(good_id)
    assert row["status"] == "notified" and row["cover_letter"].endswith("[de]")
    assert db.get_job(JOBS[1].id)["filter_reason"].startswith("stop word")

    # second scan: everything already seen -> zero tokens spent
    report2 = await pipeline.run_scan(notify)
    assert report2.duplicates == 4 and report2.evaluated == 0
    assert llm.evaluated == [good_id]


async def test_low_score_gets_no_letter_and_no_card(db):
    llm = FakeLLM(score=4)
    pipeline = Pipeline(db, llm, [StaticCollector([JOBS[0]])])
    report = await pipeline.run_scan(lambda *a: None)
    assert report.evaluated == 1 and report.cards_sent == 0
    assert llm.letters == []
    assert db.get_job(JOBS[0].id)["status"] == "scored"


async def test_max_evaluations_leaves_rest_unseen(db):
    jobs = [make_job(str(i), title=f"Werkstudent Python {i}") for i in range(5)]
    pipeline = Pipeline(db, FakeLLM(score=2), [StaticCollector(jobs)], max_evaluations=2)
    report = await pipeline.run_scan(lambda *a: None)
    assert report.evaluated == 2
    assert sum(db.is_seen(j) for j in jobs) == 2


async def test_manual_check_ignores_threshold_and_regenerates(db):
    llm = FakeLLM(score=3, lang="en")
    pipeline = Pipeline(db, llm, [])
    job = make_job("manual", title="Anything at all", location="Berlin")
    evaluation, letter = await pipeline.check_manual(job)
    assert evaluation.score == 3
    assert letter.endswith("[en]")  # auto language: posting in English

    letter_de, lang = await pipeline.regenerate_letter(job.id, lang="de")
    assert lang == "de" and letter_de.endswith("[de]")
    short, lang = await pipeline.regenerate_letter(job.id, shorter=True)
    assert short.startswith("KURZ") and lang == "de"
    assert db.get_job(job.id)["cover_letter"] == short


def test_pick_language_and_clean_job():
    assert pick_language(make_eval(lang="en"), UserPrefs()) == "en"
    assert pick_language(make_eval(lang="en"), UserPrefs(auto_language=False)) == "de"
    assert pick_language(make_eval(lang="other"), UserPrefs()) == "de"

    job = make_job(description="")
    job.description_html = "<p>Kontakt:  hr@acme.de</p>" + "<p>x</p>" * 10
    cleaned = clean_job(job, 50)
    assert "<p>" not in cleaned.description_text
    assert cleaned.contact_email == "hr@acme.de"
    assert len(cleaned.description_text) <= 50 + len(" …[gekürzt]")


class RateLimitedCollector(StaticCollector):
    """Enriches the first job, then the source blocks us (like LinkedIn 429)."""

    name = "linkedin"

    async def enrich(self, job):
        from src.collectors.base import SourceBlocked
        if self.enriched:
            self.blocked = True
            raise SourceBlocked(self.name)
        self.enriched.append(job.id)
        return job


async def test_blocked_source_defers_jobs_and_others_continue(db):
    li_jobs = [make_job(f"li{i}", title="Werkstudent Python", source="linkedin") for i in range(3)]
    other = StaticCollector([make_job("ba1", title="Werkstudent Python Data", source="bundesagentur")])
    pipeline = Pipeline(db, FakeLLM(score=8), [RateLimitedCollector(li_jobs), other])
    cards = []

    async def notify(job, evaluation):
        cards.append(job.id)

    report = await pipeline.run_scan(notify)
    assert set(cards) == {li_jobs[0].id, other.jobs[0].id}
    assert any("linkedin: 2" in e for e in report.errors)
    # deferred jobs are not stored, so the next scan picks them up again
    assert db.get_job(li_jobs[1].id) is None and db.get_job(li_jobs[2].id) is None
