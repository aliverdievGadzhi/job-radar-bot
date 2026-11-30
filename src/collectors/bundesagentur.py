"""Bundesagentur für Arbeit — open Jobsuche REST API (public client id `jobboerse-jobsuche`).

Search: /pc/v6/jobs (no full description). Details: /pc/v4/jobdetails/{base64(refnr)}
→ `stellenangebotsBeschreibung`. Both verified against the live API (2026-11).
"""

import base64
from datetime import datetime

import httpx

from ..models import JobPosting, UserPrefs, make_job_id
from ..text import extract_email, normalize_whitespace
from .base import BaseCollector, polite_sleep

BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
SEARCH_URL = f"{BASE}/pc/v6/jobs"
DETAIL_API = f"{BASE}/pc/v4/jobdetails/{{b64}}"
DETAIL_PAGE = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
API_HEADERS = {"X-API-Key": "jobboerse-jobsuche"}

# BA expects real place names; "Rhein-Main" is a region, so search around Frankfurt with a wider radius.
LOCATION_MAP = {"rhein-main": ("Frankfurt am Main", 50)}
DEFAULT_RADIUS_KM = 25


def _refnr_from_url(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def parse_ba_jobs(payload: dict) -> list[JobPosting]:
    jobs = []
    for item in payload.get("ergebnisliste", []) or []:
        refnr = item.get("referenznummer")
        title = item.get("stellenangebotsTitel") or item.get("hauptberuf")
        if not refnr or not title:
            continue
        addr = ((item.get("stellenlokationen") or [{}])[0] or {}).get("adresse") or {}
        location = ", ".join(x for x in (addr.get("ort"), (addr.get("region") or "").title()) if x) or None
        if item.get("homeofficemoeglich"):
            location = f"{location or ''} (Remote möglich)".strip()
        published = None
        if item.get("datumErsteVeroeffentlichung"):
            try:
                published = datetime.fromisoformat(item["datumErsteVeroeffentlichung"])
            except ValueError:
                pass
        # Search results carry no description; keep structured fields as fallback text.
        berufe = ", ".join(item.get("alleBerufe") or [])
        fallback = "\n".join(x for x in (title, berufe, item.get("firma"), location) if x)
        jobs.append(
            JobPosting(
                id=make_job_id("bundesagentur", refnr),
                source="bundesagentur",
                title=title,
                company=item.get("firma"),
                location=location,
                url=DETAIL_PAGE.format(refnr=refnr),
                description_text=fallback,
                published_at=published,
            )
        )
    return jobs


class BundesagenturCollector(BaseCollector):
    name = "bundesagentur"

    def __init__(self, client: httpx.AsyncClient | None = None, page_size: int = 25, max_days: int = 7):
        super().__init__(client, timeout=15.0)
        self.page_size = page_size
        self.max_days = max_days

    async def _collect(self, prefs: UserPrefs) -> list[JobPosting]:
        found: dict[str, JobPosting] = {}
        places = [loc for loc in prefs.locations if loc.lower() != "remote"] or ["Deutschland"]
        for query in prefs.role_formats or ["Werkstudent"]:
            for place in places:
                wo, radius = LOCATION_MAP.get(place.lower(), (place, DEFAULT_RADIUS_KM))
                params = {"was": query, "wo": wo, "umkreis": radius,
                          "veroeffentlichtseit": self.max_days, "page": 1, "size": self.page_size}
                try:
                    resp = await self.client().get(SEARCH_URL, params=params, headers=API_HEADERS)
                    resp.raise_for_status()
                    for job in parse_ba_jobs(resp.json()):
                        found.setdefault(job.id, job)
                except httpx.TimeoutException:
                    self.warn(f"timeout for '{query}' in {wo}")
                except (httpx.HTTPError, ValueError) as exc:
                    self.warn(f"'{query}' in {wo} failed: {exc!r}")
                await polite_sleep(0.3, 1.0)
        return list(found.values())

    async def enrich(self, job: JobPosting) -> JobPosting:
        """Fetch the full description (best effort — keeps the fallback text on failure)."""
        b64 = base64.b64encode(_refnr_from_url(job.url).encode()).decode()
        try:
            resp = await self.client().get(DETAIL_API.format(b64=b64), headers=API_HEADERS)
            resp.raise_for_status()
            text = normalize_whitespace(resp.json().get("stellenangebotsBeschreibung") or "")
        except (httpx.HTTPError, ValueError) as exc:
            self.warn(f"detail failed: {exc!r}")
            return job
        if len(text) < 50:
            return job
        text = f"{job.title}\n{text}"
        return job.model_copy(update={"description_text": text, "contact_email": extract_email(text)})
