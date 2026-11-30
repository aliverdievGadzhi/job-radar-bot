import hashlib
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


def make_job_id(source: str, native_id: str) -> str:
    """Short, stable id that fits into Telegram callback_data (64 bytes)."""
    return hashlib.sha1(f"{source}:{native_id}".encode()).hexdigest()[:16]


class JobPosting(BaseModel):
    id: str
    source: str
    title: str
    company: str | None = None
    location: str | None = None
    url: str
    contact_email: str | None = None
    description_html: str | None = None
    description_text: str = ""
    published_at: datetime | None = None


class JobEvaluation(BaseModel):
    """Structured output of the Haiku scoring step."""

    score: int = Field(ge=1, le=10, description="Fit of the candidate for this job, 1 (bad) to 10 (perfect)")
    detected_language: Literal["de", "en", "other"] = Field(description="Language the posting is written in")
    role_type: Literal["Werkstudent", "Praktikum", "Junior", "Other"]
    summary_ru: str = Field(description="2-3 sentences in Russian: what the job is and why it fits or not")
    matching_skills: list[str] = Field(description="Requirements the resume clearly covers")
    missing_skills: list[str] = Field(description="Requirements not covered by the resume")


Language = Literal["de", "en"]


class UserPrefs(BaseModel):
    """Per-user search preferences, persisted as JSON in user_settings."""

    keywords: list[str] = [
        "Software", "Python", "Java", "Informatik", "Developer", "Entwickler",
        "Data", "IT", "Backend", "Machine Learning", "KI", "AI",
    ]
    stop_words: list[str] = [
        "Senior", "Lead", "Principal", "Head of", "Teamleiter", "Ausbildung",
        "Vertrieb", "Sales", "Minijob",
    ]
    locations: list[str] = ["Darmstadt", "Frankfurt", "Rhein-Main", "Remote"]
    role_formats: list[str] = ["Werkstudent", "Praktikum", "Junior"]
    min_score: int = 7
    auto_language: bool = True


class ScanReport(BaseModel):
    collected: int = 0
    duplicates: int = 0
    filtered: int = 0
    evaluated: int = 0
    cards_sent: int = 0
    errors: list[str] = []

    def summary_ru(self) -> str:
        lines = [
            f"Найдено вакансий: {self.collected}",
            f"Уже видели: {self.duplicates}",
            f"Отсеяно локально: {self.filtered}",
            f"Оценено Claude: {self.evaluated}",
            f"Отправлено карточек: {self.cards_sent}",
        ]
        if self.errors:
            lines.append("Предупреждения: " + "; ".join(self.errors[:5]))
        return "\n".join(lines)
