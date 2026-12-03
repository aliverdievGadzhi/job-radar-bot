"""SQLite data layer. All SQL of the project lives in this file."""

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import JobEvaluation, JobPosting, UserPrefs
from .text import content_key, normalize_url

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # v1 — initial schema
    """
    CREATE TABLE IF NOT EXISTS seen_jobs (
        job_id            TEXT PRIMARY KEY,
        source            TEXT NOT NULL,
        url               TEXT NOT NULL,
        url_normalized    TEXT NOT NULL,
        title             TEXT NOT NULL,
        company           TEXT,
        location          TEXT,
        contact_email     TEXT,
        description_text  TEXT,
        published_at      TEXT,
        first_seen_at     TEXT NOT NULL,
        status            TEXT NOT NULL DEFAULT 'new',
        filter_reason     TEXT,
        score             INTEGER,
        evaluation_json   TEXT,
        cover_letter      TEXT,
        cover_letter_lang TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_seen_jobs_url ON seen_jobs(url_normalized);

    CREATE TABLE IF NOT EXISTS user_settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS resume_versions (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        content    TEXT NOT NULL,
        source     TEXT NOT NULL,
        created_at TEXT NOT NULL,
        is_active  INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS applications (
        job_id       TEXT PRIMARY KEY REFERENCES seen_jobs(job_id),
        status       TEXT NOT NULL DEFAULT 'carded',
        card_sent_at TEXT,
        applied_at   TEXT,
        updated_at   TEXT NOT NULL
    );
    """,
    # v2 — content key for cross-source / re-post dedupe (backfilled in Python by migrate())
    """
    ALTER TABLE seen_jobs ADD COLUMN content_key TEXT;
    CREATE INDEX IF NOT EXISTS idx_seen_jobs_content_key ON seen_jobs(content_key, first_seen_at);
    """,
]

# Rows that already reached Claude (or are about to in this scan). Filtered rows don't count:
# re-filtering costs nothing and rules may have changed since.
_DUPLICATE_STATUSES = ("new", "scored", "notified")
DUPLICATE_WINDOW_DAYS = 60


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.migrate()

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ schema
    def migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
            log.info("Applying DB migration v%d", i)
            self.conn.executescript(script)
            self.conn.execute(f"PRAGMA user_version = {i}")  # int from enumerate, safe
        self.conn.commit()
        self._backfill_content_keys()

    def _backfill_content_keys(self) -> None:
        rows = self.conn.execute(
            "SELECT job_id, company, title FROM seen_jobs WHERE content_key IS NULL AND company IS NOT NULL"
        ).fetchall()
        updates = [(key, r["job_id"]) for r in rows if (key := content_key(r["company"], r["title"]))]
        if updates:
            self.conn.executemany("UPDATE seen_jobs SET content_key = ? WHERE job_id = ?", updates)
            self.conn.commit()
            log.info("Backfilled content_key for %d jobs", len(updates))

    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    # --------------------------------------------------------------- seen_jobs
    def is_seen(self, job: JobPosting) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM seen_jobs WHERE job_id = ? OR url_normalized = ? LIMIT 1",
            (job.id, normalize_url(job.url)),
        ).fetchone()
        return row is not None

    def find_duplicate(self, job: JobPosting, days: int = DUPLICATE_WINDOW_DAYS) -> str | None:
        """job_id of an earlier posting with the same company + title within `days`, else None."""
        key = content_key(job.company, job.title)
        if key is None:
            return None
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        row = self.conn.execute(
            f"""
            SELECT job_id FROM seen_jobs
            WHERE content_key = ? AND job_id != ? AND first_seen_at >= ?
              AND status IN ({",".join("?" * len(_DUPLICATE_STATUSES))})
            ORDER BY first_seen_at LIMIT 1
            """,
            (key, job.id, cutoff, *_DUPLICATE_STATUSES),
        ).fetchone()
        return row["job_id"] if row else None

    def insert_job(self, job: JobPosting, status: str = "new", filter_reason: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO seen_jobs
                (job_id, source, url, url_normalized, title, company, location, contact_email,
                 description_text, published_at, first_seen_at, status, filter_reason, content_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.id, job.source, job.url, normalize_url(job.url), job.title, job.company,
                job.location, job.contact_email, job.description_text,
                job.published_at.isoformat() if job.published_at else None,
                _now(), status, filter_reason, content_key(job.company, job.title),
            ),
        )
        self.conn.commit()

    def set_job_status(self, job_id: str, status: str) -> None:
        self.conn.execute("UPDATE seen_jobs SET status = ? WHERE job_id = ?", (status, job_id))
        self.conn.commit()

    def save_evaluation(self, job_id: str, evaluation: JobEvaluation) -> None:
        self.conn.execute(
            "UPDATE seen_jobs SET status = 'scored', score = ?, evaluation_json = ? WHERE job_id = ?",
            (evaluation.score, evaluation.model_dump_json(), job_id),
        )
        self.conn.commit()

    def save_cover_letter(self, job_id: str, letter: str, lang: str) -> None:
        self.conn.execute(
            "UPDATE seen_jobs SET cover_letter = ?, cover_letter_lang = ? WHERE job_id = ?",
            (letter, lang, job_id),
        )
        self.conn.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM seen_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def row_to_posting(row: dict[str, Any]) -> JobPosting:
        return JobPosting(
            id=row["job_id"], source=row["source"], title=row["title"], company=row["company"],
            location=row["location"], url=row["url"], contact_email=row["contact_email"],
            description_text=row["description_text"] or "", published_at=row["published_at"],
        )

    @staticmethod
    def row_to_evaluation(row: dict[str, Any]) -> JobEvaluation | None:
        raw = row.get("evaluation_json")
        return JobEvaluation.model_validate_json(raw) if raw else None

    # ----------------------------------------------------------- user_settings
    def get_prefs(self) -> UserPrefs:
        rows = self.conn.execute("SELECT key, value FROM user_settings").fetchall()
        data = {r["key"]: json.loads(r["value"]) for r in rows}
        return UserPrefs(**{k: v for k, v in data.items() if k in UserPrefs.model_fields})

    def save_prefs(self, prefs: UserPrefs) -> None:
        for key, value in prefs.model_dump().items():
            self.conn.execute(
                """
                INSERT INTO user_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, json.dumps(value, ensure_ascii=False)),
            )
        self.conn.commit()

    # --------------------------------------------------------- resume_versions
    def add_resume_version(self, content: str, source: str) -> int:
        self.conn.execute("UPDATE resume_versions SET is_active = 0 WHERE is_active = 1")
        cur = self.conn.execute(
            "INSERT INTO resume_versions (content, source, created_at, is_active) VALUES (?, ?, ?, 1)",
            (content, source, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_active_resume(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT id, content, source, created_at FROM resume_versions WHERE is_active = 1"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------ applications
    def mark_carded(self, job_id: str) -> None:
        now = _now()
        self.conn.execute(
            """
            INSERT INTO applications (job_id, status, card_sent_at, updated_at)
            VALUES (?, 'carded', ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET card_sent_at = excluded.card_sent_at,
                                              updated_at = excluded.updated_at
            """,
            (job_id, now, now),
        )
        self.conn.execute("UPDATE seen_jobs SET status = 'notified' WHERE job_id = ?", (job_id,))
        self.conn.commit()

    def set_application_status(self, job_id: str, status: str) -> None:
        if status not in {"applied", "skipped", "carded"}:
            raise ValueError(f"unknown application status: {status}")
        now = _now()
        self.conn.execute(
            """
            INSERT INTO applications (job_id, status, applied_at, updated_at)
            VALUES (?, ?, CASE WHEN ? = 'applied' THEN ? END, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                status = excluded.status,
                applied_at = COALESCE(excluded.applied_at, applications.applied_at),
                updated_at = excluded.updated_at
            """,
            (job_id, status, status, now, now),
        )
        self.conn.commit()

    def get_application(self, job_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM applications WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------- stats
    def stats(self) -> dict[str, int]:
        q = self.conn.execute
        return {
            "seen": q("SELECT COUNT(*) FROM seen_jobs").fetchone()[0],
            "filtered": q("SELECT COUNT(*) FROM seen_jobs WHERE status = 'filtered'").fetchone()[0],
            "scored": q("SELECT COUNT(*) FROM seen_jobs WHERE score IS NOT NULL").fetchone()[0],
            "cards": q("SELECT COUNT(*) FROM applications WHERE card_sent_at IS NOT NULL").fetchone()[0],
            "applied": q("SELECT COUNT(*) FROM applications WHERE status = 'applied'").fetchone()[0],
            "skipped": q("SELECT COUNT(*) FROM applications WHERE status = 'skipped'").fetchone()[0],
        }
