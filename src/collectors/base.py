import asyncio
import logging
import random
from abc import ABC, abstractmethod

import httpx

from ..models import JobPosting, UserPrefs

log = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.6; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]


def browser_headers() -> dict[str, str]:
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }


async def polite_sleep(min_s: float, max_s: float) -> None:
    """Non-blocking random pause between requests to the same site."""
    if max_s > 0:
        await asyncio.sleep(random.uniform(min_s, max_s))


class SourceBlocked(Exception):
    """Raised by `enrich` when the source stopped serving us for the rest of this scan.

    The pipeline leaves such jobs unseen, so the next scan retries them.
    """


class BaseCollector(ABC):
    """A source of job postings.

    `collect` must never raise: on network/parse errors it logs a warning, records it in
    `self.warnings` and returns whatever it collected so far.
    """

    name: str = "base"

    def __init__(self, client: httpx.AsyncClient | None = None, timeout: float = 20.0):
        self._client = client
        self._timeout = timeout
        self.warnings: list[str] = []
        self.blocked = False  # set when the source rate-limits us; reset at the start of each scan

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout, follow_redirects=True)
        return self._client

    def warn(self, msg: str) -> None:
        log.warning("[%s] %s", self.name, msg)
        self.warnings.append(f"{self.name}: {msg}")

    async def collect(self, prefs: UserPrefs) -> list[JobPosting]:
        self.warnings = []
        self.blocked = False
        try:
            return await self._collect(prefs)
        except Exception as exc:  # last-resort guard: one broken source must not stop the scan
            self.warn(f"unexpected error: {exc!r}")
            return []

    async def enrich(self, job: JobPosting) -> JobPosting:
        """Load extra details for an unseen job. Default: nothing to do."""
        return job

    @abstractmethod
    async def _collect(self, prefs: UserPrefs) -> list[JobPosting]: ...
