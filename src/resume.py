"""Resume storage: data/resume.md is the working copy, resume_versions keeps history."""

import io
import logging
import re
from pathlib import Path

from pypdf import PdfReader

from .db import Database
from .text import normalize_whitespace

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".md", ".txt", ".tex", ".pdf"}

RESUME_TEMPLATE = """# Vorname Nachname

- **Ort:** Stadt, Deutschland
- **E-Mail:** name@example.com
- **GitHub:** https://github.com/username

## Profil
Kurzbeschreibung: Studium, Schwerpunkte, Ziele.

## Ausbildung
### Universität — Studiengang (Semester)
- Zeitraum, Schwerpunkte

## Projekte
### Projektname
- **Tech Stack:** ...
- Was wurde gebaut, welches Ergebnis?

## Kenntnisse
- **Programmiersprachen:** ...
- **Tools:** ...
- **Sprachen:** Deutsch (...), Englisch (...)
"""


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Неподдерживаемый формат: {ext}. Поддерживаются: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        text = data.decode("utf-8", errors="replace")
        if ext == ".tex":
            text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("%"))
    text = normalize_whitespace(text)
    if len(text) < 50:
        raise ValueError("Не удалось извлечь текст резюме (слишком короткий результат).")
    return text


def ensure_resume(db: Database, path: Path) -> str:
    """Make sure a resume exists on disk and as an active DB version; return its content."""
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(RESUME_TEMPLATE, encoding="utf-8")
        log.warning("Resume %s was empty — wrote a template, please fill it in", path)
    content = path.read_text(encoding="utf-8")
    active = db.get_active_resume()
    if active is None or active["content"] != content:
        db.add_resume_version(content, source="bootstrap")
    return content


def update_resume(db: Database, path: Path, content: str, source: str) -> int:
    content = content.strip() + "\n"
    version_id = db.add_resume_version(content, source=source)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return version_id


def resume_summary(content: str, limit: int = 1200) -> str:
    headings = re.findall(r"^#{1,3}\s+(.+)$", content, flags=re.M)
    head = ", ".join(headings[:8])
    preview = content if len(content) <= limit else content[:limit] + "…"
    return (f"Разделы: {head}\n\n" if head else "") + preview
