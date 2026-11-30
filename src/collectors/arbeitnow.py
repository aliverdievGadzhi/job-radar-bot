"""Arbeitnow public job board API (Germany-focused, JSON)."""

from datetime import UTC, datetime

import httpx

from ..models import JobPosting, UserPrefs, make_job_id
from ..text import extract_email, html_to_text
from .base import BaseCollector, polite_sleep

API_URL = "https://www.arbeitnow.com/api/job-board-api"


def parse_arbeitnow(payload: dict) -> list[JobPosting]:
    jobs = []
    for item in payload.get("data", []):
        slug = item.get("slug") or item.get("url")
        if not slug or not item.get("title"):
            continue
        desc_html = item.get("description") or ""
        desc_text = html_to_text(desc_html)
        tags = item.get("tags", []) + item.get("job_types", [])
        if tags:
            desc_text = f"{desc_text}\n\nTags: {', '.join(tags)}"
        location = item.get("location") or ""
        if item.get("remote"):
            location = f"{location} (Remote)".strip()
        created = item.get("created_at")
        jobs.append(
            JobPosting(
                id=make_job_id("arbeitnow", slug),
                source="arbeitnow",
                title=item["title"],
                company=item.get("company_name"),
                location=location or None,
                url=item.get("url") or f"https://www.arbeitnow.com/jobs/{slug}",
                contact_email=extract_email(desc_text),
                description_html=desc_html,
                description_text=desc_text,
                published_at=datetime.fromtimestamp(created, UTC) if isinstance(created, int | float) else None,
            )
        )
    return jobs


class ArbeitnowCollector(BaseCollector):
    name = "arbeitnow"

    def __init__(self, client: httpx.AsyncClient | None = None, max_pages: int = 3):
        super().__init__(client)
        self.max_pages = max_pages

    async def _collect(self, prefs: UserPrefs) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for page in range(1, self.max_pages + 1):
            try:
                resp = await self.client().get(API_URL, params={"page": page})
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                self.warn(f"page {page} failed: {exc!r}")
                break
            batch = parse_arbeitnow(payload)
            jobs.extend(batch)
            if not batch or not payload.get("links", {}).get("next"):
                break
            await polite_sleep(0.5, 1.5)
        return jobs
