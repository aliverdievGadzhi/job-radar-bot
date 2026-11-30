"""Manual input from /check: a URL (LinkedIn or any page) or pasted job description text."""

import hashlib
import re

import httpx
from bs4 import BeautifulSoup

from ..models import JobPosting, make_job_id
from ..text import extract_email, html_to_text, normalize_whitespace
from .base import browser_headers
from .linkedin import LinkedInPublicCollector, extract_linkedin_job_id

_URL_RE = re.compile(r"https?://\S+")


class ManualInputError(Exception):
    pass


def job_from_text(text: str) -> JobPosting:
    text = normalize_whitespace(text)
    if len(text) < 80:
        raise ManualInputError("Текст слишком короткий — вставь полное описание вакансии.")
    first_line = text.splitlines()[0][:120]
    digest = hashlib.sha1(text.encode()).hexdigest()
    return JobPosting(
        id=make_job_id("manual", digest),
        source="manual",
        title=first_line,
        url=f"manual://{digest[:16]}",
        contact_email=extract_email(text),
        description_text=text,
    )


async def job_from_url(url: str, client: httpx.AsyncClient | None = None) -> JobPosting:
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=20.0, follow_redirects=True)
    try:
        if "linkedin.com" in url and extract_linkedin_job_id(url):
            job = await LinkedInPublicCollector(client).fetch_by_url(url)
            if job is None:
                raise ManualInputError(
                    "LinkedIn не отдал описание (лимит/капча). Скопируй текст вакансии и пришли его в /check."
                )
            return job
        try:
            resp = await client.get(url, headers=browser_headers())
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ManualInputError(f"Не удалось загрузить страницу: {exc}") from exc
        soup = BeautifulSoup(resp.text, "html.parser")
        title_el = soup.find("h1") or soup.find("title")
        title = title_el.get_text(strip=True)[:150] if title_el else url
        main = soup.find("main") or soup.find("article") or soup.body or soup
        text = html_to_text(str(main))
        if len(text) < 200:
            raise ManualInputError("На странице почти нет текста (возможно, нужен JS). Пришли текст вакансии.")
        return JobPosting(
            id=make_job_id("manual", url),
            source="manual",
            title=title,
            url=url,
            contact_email=extract_email(text),
            description_text=text,
        )
    finally:
        if own_client:
            await client.aclose()


async def job_from_input(raw: str, client: httpx.AsyncClient | None = None) -> JobPosting:
    raw = raw.strip()
    match = _URL_RE.fullmatch(raw) or (_URL_RE.match(raw) if len(raw) < 500 else None)
    if match:
        return await job_from_url(match.group(0), client)
    return job_from_text(raw)
