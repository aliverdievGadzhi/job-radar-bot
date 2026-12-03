# CLAUDE.md — Job Radar & Anschreiben Assistant

Personal job-search assistant for the German market (Werkstudent / Praktikum / Junior, plus Remote).
It collects postings, scores them against the resume with Claude Haiku, drafts an *Anschreiben*
with Claude Sonnet and sends cards to a single Telegram user.

**Human-in-the-loop:** the bot NEVER submits applications. It sends a card with the link; the user
applies from their own account and taps "✅ Откликнулся" so the DB records it.

## Architecture

```
collectors (LinkedIn guest, Arbeitnow, Bundesagentur, manual /check)
        │  list[JobPosting]
        ▼
pipeline.run_scan
  1. clean text (BeautifulSoup, whitespace, length cap)          src/text.py
  2. dedupe by job id / normalized URL, then by company+title     src/db.py
     (content_key, 60 days, only vs. jobs that reached Claude)
  3. local pre-filter: stop words, role format, keywords, location (0 tokens)   src/filters.py
  4. score  → claude-haiku-5-5, structured output JobEvaluation  src/llm/service.py
  5. letter → claude-sonnet-5-5, only if score >= min_score      src/llm/service.py
  6. notify callback → Telegram card                             src/bot/
```

- `pipeline.py` knows nothing about Telegram: it receives a `notify` coroutine. This keeps the
  pipeline testable and lets other front-ends (CLI, web, multi-user) reuse it.
- Collectors share `BaseCollector` and return normalized `JobPosting`. A collector must never raise
  out of `collect()` — it logs a warning and returns what it has (graceful fallback).
- The LLM layer (`LLMService`) is the only place that talks to Anthropic. Tests replace it with a fake.

## Folder structure

```
src/
  config.py          pydantic-settings Settings (reads .env)
  models.py          JobPosting, JobEvaluation, UserPrefs, ScanReport
  db.py              ALL SQL lives here (Database class)
  text.py            HTML cleaning, URL normalization, email extraction
  filters.py         local pre-filter (no tokens)
  resume.py          resume loading/saving, PDF/TeX extraction
  pipeline.py        scan + manual check orchestration
  collectors/        base.py, linkedin.py, arbeitnow.py, bundesagentur.py, manual.py
  llm/               prompts.py, service.py
  bot/               app.py (dispatcher/scheduler wiring), handlers.py, cards.py, keyboards.py, commands.py
  main.py            entry point
tests/               pytest + pytest-asyncio, HTTP & Claude mocked
data/                resume.md, jobs.db (git-ignored)
```

## SQL schema (`src/db.py`)

Migrations are a list of SQL scripts applied in order; `PRAGMA user_version` stores the current
version. Every statement is idempotent (`CREATE TABLE IF NOT EXISTS`).

```sql
CREATE TABLE IF NOT EXISTS seen_jobs (
    job_id          TEXT PRIMARY KEY,         -- sha1(source:native_id)[:16]
    source          TEXT NOT NULL,
    url             TEXT NOT NULL,
    url_normalized  TEXT NOT NULL,
    title           TEXT NOT NULL,
    company         TEXT,
    location        TEXT,
    contact_email   TEXT,
    description_text TEXT,
    published_at    TEXT,
    first_seen_at   TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'new',   -- new | filtered | duplicate | scored | notified | error
    filter_reason   TEXT,
    score           INTEGER,
    evaluation_json TEXT,
    cover_letter    TEXT,
    cover_letter_lang TEXT,
    content_key     TEXT                      -- v2: normalized "company|title" (src/text.py)
);
CREATE INDEX IF NOT EXISTS idx_seen_jobs_url ON seen_jobs(url_normalized);
CREATE INDEX IF NOT EXISTS idx_seen_jobs_content_key ON seen_jobs(content_key, first_seen_at);

CREATE TABLE IF NOT EXISTS user_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                       -- JSON-encoded
);

CREATE TABLE IF NOT EXISTS resume_versions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    content    TEXT NOT NULL,
    source     TEXT NOT NULL,                 -- file | text | bootstrap
    created_at TEXT NOT NULL,
    is_active  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS applications (
    job_id       TEXT PRIMARY KEY REFERENCES seen_jobs(job_id),
    status       TEXT NOT NULL DEFAULT 'carded',  -- carded | applied | skipped
    card_sent_at TEXT,
    applied_at   TEXT,
    updated_at   TEXT NOT NULL
);
```

### DB rules

- SQL is written explicitly and lives only in `src/db.py`. No ORM, no SQL in handlers/pipeline.
- Always use `?` parameters — never f-strings for values.
- Timestamps are ISO-8601 UTC strings (`datetime.now(UTC).isoformat()`).
- A schema change = append a new script to `MIGRATIONS`; never edit an applied one.
- Settings are stored as JSON in `user_settings`; defaults live in `models.UserPrefs`.
- Future multi-user: add `user_id` to `user_settings`, `resume_versions`, `applications` in a new migration.

## Code standards

- Python 3.11+, type hints everywhere, `from __future__ import annotations` not required.
- Async I/O (`httpx.AsyncClient`, `AsyncAnthropic`); SQLite calls are short and synchronous.
- Pydantic v2 models for all data crossing module boundaries.
- `logging` (module-level `log = logging.getLogger(__name__)`), no `print`.
- Telegram messages use HTML parse mode; always `html.escape` user/job data.
- LLM prompts live in `src/llm/prompts.py`. Grounding rule: never invent facts absent from the resume.
- Models: `claude-haiku-5-5` (scoring), `claude-sonnet-5-5` (letters) — configurable in `.env`.

## Commands

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # fill in keys
python -m src.main            # run bot + scheduler
pytest -q                     # tests (no network, no API key needed)
docker compose up -d --build  # Docker
```
