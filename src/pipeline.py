"""Scan orchestration: collect → clean → dedupe → enrich → pre-filter → score → letter → notify.

The pipeline does not know about Telegram: front-ends pass a `notify` coroutine.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from .collectors.base import BaseCollector, SourceBlocked
from .db import Database
from .filters import prefilter, stop_word_reason
from .llm.service import LLM, LLMError
from .models import JobEvaluation, JobPosting, Language, ScanReport, UserPrefs
from .text import content_key, extract_email, html_to_text, normalize_whitespace, truncate

log = logging.getLogger(__name__)

Notify = Callable[[JobPosting, JobEvaluation], Awaitable[None]]


def clean_job(job: JobPosting, max_chars: int) -> JobPosting:
    text = job.description_text or html_to_text(job.description_html)
    text = truncate(normalize_whitespace(text), max_chars)
    return job.model_copy(update={
        "title": " ".join(job.title.split()),
        "description_text": text,
        "contact_email": job.contact_email or extract_email(text),
    })


def pick_language(evaluation: JobEvaluation, prefs: UserPrefs) -> Language:
    """German by default; English only if auto mode is on and the posting is in English."""
    if prefs.auto_language and evaluation.detected_language == "en":
        return "en"
    return "de"


class Pipeline:
    def __init__(self, db: Database, llm: LLM, collectors: list[BaseCollector],
                 max_description_chars: int = 6000, max_evaluations: int = 40, concurrency: int = 4):
        self.db = db
        self.llm = llm
        self.collectors = collectors
        self.max_description_chars = max_description_chars
        self.max_evaluations = max_evaluations
        self._sem = asyncio.Semaphore(concurrency)
        self.lock = asyncio.Lock()

    def resume(self) -> str:
        active = self.db.get_active_resume()
        if not active:
            raise LLMError("Нет активного резюме — загрузи его через /resume")
        return active["content"]

    # ------------------------------------------------------------------ scan
    async def run_scan(self, notify: Notify) -> ScanReport:
        async with self.lock:
            return await self._run_scan(notify)

    async def _run_scan(self, notify: Notify) -> ScanReport:
        report = ScanReport()
        prefs = self.db.get_prefs()
        resume = self.resume()

        results = await asyncio.gather(*(c.collect(prefs) for c in self.collectors))
        candidates: list[tuple[BaseCollector, JobPosting]] = []
        batch_ids: set[str] = set()
        batch_keys: set[str] = set()
        for collector, jobs in zip(self.collectors, results):
            report.collected += len(jobs)
            for job in jobs:
                if job.id in batch_ids or self.db.is_seen(job):
                    report.duplicates += 1
                    continue
                batch_ids.add(job.id)
                # same company + title under a new id/URL: re-post or the same job on another board
                key = content_key(job.company, job.title)
                original = self.db.find_duplicate(job)
                if original or (key and key in batch_keys):
                    self.db.insert_job(job, status="duplicate",
                                       filter_reason=f"duplicate of {original or 'a job in this scan'}")
                    report.duplicates += 1
                    continue
                if key:
                    batch_keys.add(key)
                candidates.append((collector, job))

        to_score: list[JobPosting] = []
        deferred: dict[str, int] = {}
        for collector, job in candidates:
            # cheap title-only check first, so we don't fetch details for obvious junk
            reason = stop_word_reason(job.title, prefs)
            if reason is None:
                try:
                    job = await collector.enrich(job)
                except SourceBlocked:
                    # source rate-limited us: leave the job unseen, the next scan retries it
                    deferred[collector.name] = deferred.get(collector.name, 0) + 1
                    continue
                job = clean_job(job, self.max_description_chars)
                reason = prefilter(job, prefs)
            if reason:
                self.db.insert_job(job, status="filtered", filter_reason=reason)
                report.filtered += 1
                continue
            if len(to_score) >= self.max_evaluations:
                # leave it unseen so the next scan can pick it up
                continue
            self.db.insert_job(job)
            to_score.append(job)
        # collection + enrich warnings ("source blocked", timeouts) go into the summary
        report.errors.extend(w for c in self.collectors for w in c.warnings)
        report.errors.extend(f"{name}: {n} вакансий отложено до следующего скана"
                             for name, n in deferred.items())

        async def handle(job: JobPosting) -> None:
            async with self._sem:
                try:
                    evaluation = await self.llm.evaluate(job, resume)
                except LLMError as exc:
                    log.warning("evaluation failed for %s: %s", job.id, exc)
                    self.db.set_job_status(job.id, "error")
                    report.errors.append(f"оценка '{job.title[:40]}': {exc}")
                    return
                report.evaluated += 1
                self.db.save_evaluation(job.id, evaluation)
                if evaluation.score < prefs.min_score:
                    return
                try:
                    lang = pick_language(evaluation, prefs)
                    letter = await self.llm.write_letter(job, resume, evaluation, lang)
                    self.db.save_cover_letter(job.id, letter, lang)
                except LLMError as exc:
                    log.warning("letter failed for %s: %s", job.id, exc)
                    report.errors.append(f"письмо '{job.title[:40]}': {exc}")
                try:
                    await notify(job, evaluation)
                    self.db.mark_carded(job.id)
                    report.cards_sent += 1
                except Exception as exc:  # telegram errors must not kill the scan
                    log.exception("notify failed for %s", job.id)
                    report.errors.append(f"telegram: {exc}")

        await asyncio.gather(*(handle(j) for j in to_score))
        log.info("Scan finished: %s", report.model_dump())
        return report

    # ---------------------------------------------------------------- manual
    async def check_manual(self, job: JobPosting) -> tuple[JobEvaluation, str]:
        """/check: always score and always write a letter, regardless of filters and min_score."""
        job = clean_job(job, self.max_description_chars)
        resume = self.resume()
        prefs = self.db.get_prefs()
        self.db.insert_job(job)
        evaluation = await self.llm.evaluate(job, resume)
        self.db.save_evaluation(job.id, evaluation)
        lang = pick_language(evaluation, prefs)
        letter = await self.llm.write_letter(job, resume, evaluation, lang)
        self.db.save_cover_letter(job.id, letter, lang)
        self.db.mark_carded(job.id)
        return evaluation, letter

    # --------------------------------------------------------- regeneration
    async def regenerate_letter(self, job_id: str, *, lang: Language | None = None,
                                shorter: bool = False) -> tuple[str, Language]:
        row = self.db.get_job(job_id)
        if not row:
            raise LLMError("Вакансия не найдена в базе")
        job = Database.row_to_posting(row)
        evaluation = Database.row_to_evaluation(row)
        if evaluation is None:
            raise LLMError("У вакансии нет оценки")
        resume = self.resume()
        current_lang: Language = row["cover_letter_lang"] or "de"
        if shorter and row["cover_letter"]:
            lang = lang or current_lang
            letter = await self.llm.shorten_letter(row["cover_letter"], resume, lang)
        else:
            lang = lang or current_lang
            letter = await self.llm.write_letter(job, resume, evaluation, lang)
        self.db.save_cover_letter(job_id, letter, lang)
        return letter, lang
