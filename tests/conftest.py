import pytest

from src.db import Database
from src.models import JobEvaluation, JobPosting, make_job_id

RESUME = """# Test Student
## Profil
Informatik-Student an der TU Darmstadt. Python (NumPy), Java, SQL, Git.
## Projekte
### Algorithm Visualizer — Java, Python, JavaScript
"""


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    database.add_resume_version(RESUME, source="test")
    yield database
    database.close()


def make_job(native_id: str = "1", title: str = "Werkstudent Python Entwicklung (m/w/d)",
             location: str = "Darmstadt, Hessen", description: str = "Wir suchen Werkstudent mit Python und SQL.",
             source: str = "test", url: str | None = None) -> JobPosting:
    return JobPosting(
        id=make_job_id(source, native_id), source=source, title=title, company="ACME GmbH",
        location=location, url=url or f"https://example.org/jobs/{native_id}", description_text=description,
    )


def make_eval(score: int = 8, lang: str = "de") -> JobEvaluation:
    return JobEvaluation(
        score=score, detected_language=lang, role_type="Werkstudent",
        summary_ru="Позиция Werkstudent на Python. Хорошо подходит.",
        matching_skills=["Python", "SQL"], missing_skills=["Docker"],
    )


class FakeLLM:
    """Stand-in for ClaudeService — records calls, returns canned results."""

    def __init__(self, score: int = 8, lang: str = "de"):
        self.score = score
        self.lang = lang
        self.evaluated: list[str] = []
        self.letters: list[tuple[str, str]] = []

    async def evaluate(self, job, resume):
        assert "Test Student" in resume
        self.evaluated.append(job.id)
        return make_eval(self.score, self.lang)

    async def write_letter(self, job, resume, evaluation, lang):
        self.letters.append((job.id, lang))
        return f"Sehr geehrte Damen und Herren, ... [{lang}]"

    async def shorten_letter(self, letter, resume, lang):
        return f"KURZ: {letter[:20]} [{lang}]"
