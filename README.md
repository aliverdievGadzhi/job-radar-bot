# Job Radar & Anschreiben Assistant

A personal Telegram bot that finds relevant job postings on the German market (Werkstudent,
Praktikum, Working Student, Junior, Remote), scores them against your resume with Claude, and
drafts a personalised German *Anschreiben* (cover letter) for the good ones.

**You stay in control:** the bot never applies anywhere. It sends you a card with the link, you
apply from your own account, and you tap **✅ Applied** so the database keeps track.

## Features

- **Sources:** LinkedIn public (guest) job search, [Arbeitnow](https://www.arbeitnow.com/api/job-board-api),
  the open [Bundesagentur für Arbeit Jobsuche API](https://jobsuche.api.bund.dev/), plus manual `/check`
  with any link or pasted job text.
- **Zero-token pre-filter:** dedupe in SQLite, stop words, role format, keywords and location
  are checked locally before any paid API call.
- **Two-model pipeline:** `claude-haiku-5-5` scores every candidate with a strict Pydantic schema;
  `claude-sonnet-5-5` writes letters only for jobs scoring at or above your threshold (default 7).
- **Grounded letters:** the model may use only facts from your resume (details below).
- **Telegram UX:** cards with score, role type, Russian summary, matching skills and gaps, link and
  `mailto:`. Buttons: show letter · EN/DE switch · shorter version · applied · skip.
- **Daily schedule** via APScheduler (default 09:00 Europe/Berlin) and `/scan` on demand.
- **Statistics:** jobs seen, cards sent, applications made.

## Pipeline

```mermaid
flowchart TD
    A[Scheduler 09:00 / scan] --> B[Collectors]
    B1[LinkedIn guest API] --> B
    B2[Arbeitnow API] --> B
    B3[Bundesagentur API] --> B
    M[check: link or text] --> H
    B --> C{Already in seen_jobs?}
    C -- yes --> X1[skip · 0 tokens]
    C -- no --> D{Stop word in title?}
    D -- yes --> X2[filtered · 0 tokens]
    D -- no --> E[Fetch details + clean HTML + truncate]
    E --> F{Role format, keywords, location}
    F -- no match --> X2
    F -- match --> H[Claude Haiku: JobEvaluation 1-10]
    H --> I{score >= min_score?}
    I -- no --> X3[stored, no card]
    I -- yes --> J[Claude Sonnet: Anschreiben DE/EN]
    J --> K[Telegram card]
    K --> L[You apply on the website yourself]
    L --> N[Tap Applied: applications.status = applied]
```

## Human-in-the-loop

Automatic mass applications hurt your reputation with recruiters and break the terms of most job
boards. This project deliberately stops one step before applying:

1. The bot finds, ranks and explains the job.
2. It prepares a draft letter that you read, edit and copy.
3. **You** open the link, apply with your own account, and confirm in the bot.

The bot needs no LinkedIn login or cookies. It only reads public pages, with randomised delays and
small per-run limits. If LinkedIn rate-limits it (429/999/403/captcha), the bot stops sending
LinkedIn requests for the rest of the run, keeps what it already collected, and the other sources
continue. Jobs whose details could not be loaded stay unseen and are retried on the next scan.

## Grounding: keeping the model honest

Both system prompts contain hard rules:

- Use **only** facts from the resume. Never invent skills, technologies, employers, projects,
  grades, certificates, dates or numbers.
- If the job asks for something the resume lacks, don't claim it. Point to the closest real
  foundation (coursework, own projects, related skills) and a willingness to learn it quickly.
- Never inflate skill levels.

The Haiku screener also lists `missing_skills`. These are passed to Sonnet explicitly as
*"gaps, do NOT claim these"*, so each letter knows which requirements it must not claim.

## Token economics: Haiku + Sonnet

| Stage | Cost | Runs for |
|---|---|---|
| Dedupe + local pre-filter | 0 tokens | every collected posting |
| Haiku scoring (structured output, low effort) | ≈ $0.10 / $0.50 per MTok | postings that pass the filter, capped by `MAX_EVALUATIONS_PER_SCAN` |
| Sonnet letter | ≈ $2 / $10 per MTok | only postings with `score >= min_score`, or `/check` |

The resume sits in a cached system prompt, so repeated calls within a scan reuse it. Descriptions
are cleaned and truncated (`MAX_DESCRIPTION_CHARS`) before they are sent. Letters are stored in
SQLite, so "Show Anschreiben" never calls the API again. Sonnet calls enable server-side refusal
fallback (`fallbacks: "default"`).

## Telegram commands

| Command | What it does |
|---|---|
| `/start`, `/help` | Help and current settings |
| `/scan` | Search now; reports found / filtered / scored / cards sent |
| `/check <url or text>` | Score one job and always write a letter |
| `/keywords` | `add a, b` · `remove a` · `stop add x` · `stop remove x` · `score 7` · `autolang on\|off` |
| `/location` | `add Mainz` · `remove Remote` · `format add Junior` · `format remove Junior` |
| `/resume` | Show the resume version; send `.md/.txt/.tex/.pdf` or text to save a new version |
| `/stats` | Counts from SQLite |
| `/cancel` | Cancel the current input |

## Setup (Python)

Requires Python 3.11+.

```bash
git clone <your-repo> job-radar-bot && cd job-radar-bot
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # set ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN, ALLOWED_TELEGRAM_USER_ID
# put your resume into data/resume.md (a template is created if it is empty)
python -m src.main
```

- Create a bot with [@BotFather](https://t.me/BotFather) to get `TELEGRAM_BOT_TOKEN`.
- Get your numeric user id from [@userinfobot](https://t.me/userinfobot). The bot ignores everyone else.

## Setup (Docker)

```bash
cp .env.example .env   # fill in
docker compose up -d --build
docker compose logs -f
```

`./data` is mounted into the container, so `jobs.db` and `resume.md` survive rebuilds.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | required |
| `TELEGRAM_BOT_TOKEN` | — | required |
| `ALLOWED_TELEGRAM_USER_ID` | — | required; the only user the bot answers |
| `SCAN_CRON_HOUR` / `SCAN_CRON_MINUTE` | `9` / `0` | daily scan time |
| `TIMEZONE` | `Europe/Berlin` | |
| `DB_PATH` | `data/jobs.db` | SQLite file, schema migrated on start |
| `RESUME_PATH` | `data/resume.md` | |
| `HAIKU_MODEL` / `SONNET_MODEL` | `claude-haiku-5-5` / `claude-sonnet-5-5` | optional |
| `MAX_EVALUATIONS_PER_SCAN` | `40` | budget guard for Haiku calls |
| `LINKEDIN_MAX_PAGES` / `LINKEDIN_MAX_JOBS` | `2` / `40` | keep LinkedIn traffic small |
| `LINKEDIN_MIN_DELAY` / `LINKEDIN_MAX_DELAY` | `3.5` / `6.5` | random pause (seconds) between LinkedIn requests |
| `MAX_DESCRIPTION_CHARS` | `6000` | truncation before the LLM |

## Tests

```bash
pytest -q
```

The tests need no network access and no API key. HTTP is mocked with `httpx.MockTransport` and
Claude with a fake client. They cover HTML cleaning, the pre-filter, SQLite dedupe and migrations,
Pydantic schemas, resume updates, card formatting, the collectors (including 429/timeout
fallbacks) and the full scan pipeline.

## Project layout

```
src/
  config.py  models.py  db.py  text.py  filters.py  resume.py  pipeline.py  main.py
  collectors/  base.py linkedin.py arbeitnow.py bundesagentur.py manual.py
  llm/         prompts.py service.py
  bot/         app.py handlers.py cards.py keyboards.py commands.py
tests/
```

See [CLAUDE.md](CLAUDE.md) for the architecture, the SQL schema and the coding rules.

## Extending

- **New source:** subclass `BaseCollector`, implement `_collect` (and optionally `enrich`), then
  add it to the list in `src/main.py`.
- **Multi-user / BYOK:** the pipeline gets its DB, LLM and `notify` callback by injection. Add a
  `user_id` column in a new migration and build one `ClaudeService` per user key.
