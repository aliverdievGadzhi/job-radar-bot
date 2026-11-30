from src.db import MIGRATIONS, Database
from src.models import UserPrefs
from tests.conftest import make_eval, make_job


def test_migration_sets_version_and_is_idempotent(tmp_path):
    path = tmp_path / "x.db"
    db = Database(path)
    assert db.schema_version() == len(MIGRATIONS)
    db.close()
    db2 = Database(path)  # second start must not fail
    assert db2.schema_version() == len(MIGRATIONS)
    tables = {r[0] for r in db2.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"seen_jobs", "user_settings", "resume_versions", "applications"} <= tables


def test_dedupe_by_id_and_normalized_url(db):
    job = make_job("1", url="https://example.org/jobs/1?utm_source=x")
    assert not db.is_seen(job)
    db.insert_job(job)
    assert db.is_seen(job)
    same_url_other_id = make_job("other", url="https://www.example.org/jobs/1/")
    assert db.is_seen(same_url_other_id)


def test_insert_is_ignore_on_conflict(db):
    job = make_job("1")
    db.insert_job(job, status="filtered", filter_reason="x")
    db.insert_job(job)
    assert db.get_job(job.id)["status"] == "filtered"


def test_evaluation_and_letter_roundtrip(db):
    job = make_job("1")
    db.insert_job(job)
    db.save_evaluation(job.id, make_eval(9))
    db.save_cover_letter(job.id, "Brief", "de")
    row = db.get_job(job.id)
    assert row["score"] == 9 and row["status"] == "scored"
    assert Database.row_to_evaluation(row).score == 9
    assert Database.row_to_posting(row).title == job.title


def test_prefs_default_and_roundtrip(db):
    assert db.get_prefs() == UserPrefs()
    db.save_prefs(UserPrefs(keywords=["Rust"], min_score=5))
    prefs = db.get_prefs()
    assert prefs.keywords == ["Rust"] and prefs.min_score == 5


def test_applications_flow_and_stats(db):
    a, b = make_job("a"), make_job("b")
    for j in (a, b):
        db.insert_job(j)
        db.mark_carded(j.id)
    db.set_application_status(a.id, "applied")
    db.set_application_status(b.id, "skipped")
    assert db.get_application(a.id)["applied_at"] is not None
    assert db.get_application(b.id)["applied_at"] is None
    assert db.get_job(a.id)["status"] == "notified"
    stats = db.stats()
    assert stats["cards"] == 2 and stats["applied"] == 1 and stats["skipped"] == 1


def test_resume_versions_single_active(db):
    v2 = db.add_resume_version("new resume", "text")
    active = db.get_active_resume()
    assert active["id"] == v2 and active["content"] == "new resume"
    assert db.conn.execute("SELECT COUNT(*) FROM resume_versions WHERE is_active = 1").fetchone()[0] == 1
