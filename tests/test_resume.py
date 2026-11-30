import pytest

from src import resume as resume_mod
from src.resume import RESUME_TEMPLATE, ensure_resume, extract_text, update_resume

LONG = "# Name\n\n## Projekte\n" + "Python Projekt mit Tests. " * 10


def test_update_resume_writes_file_and_version(db, tmp_path):
    path = tmp_path / "resume.md"
    version = update_resume(db, path, LONG, source="text")
    assert path.read_text(encoding="utf-8").strip() == LONG.strip()
    assert db.get_active_resume()["id"] == version


def test_ensure_resume_creates_template_for_empty_file(db, tmp_path):
    path = tmp_path / "resume.md"
    path.write_text("", encoding="utf-8")
    content = ensure_resume(db, path)
    assert content == RESUME_TEMPLATE
    assert db.get_active_resume()["content"] == RESUME_TEMPLATE


def test_ensure_resume_does_not_duplicate_versions(db, tmp_path):
    path = tmp_path / "resume.md"
    path.write_text(LONG, encoding="utf-8")
    ensure_resume(db, path)
    first = db.get_active_resume()["id"]
    ensure_resume(db, path)
    assert db.get_active_resume()["id"] == first


def test_extract_text_md_and_tex():
    assert "Python" in extract_text("cv.md", LONG.encode())
    tex = ("% comment line\n\\section{Projekte}\n" + "Java und Python Projekt. " * 5).encode()
    out = extract_text("cv.tex", tex)
    assert "comment line" not in out and "Projekte" in out


def test_extract_text_pdf(monkeypatch):
    class FakePage:
        def extract_text(self):
            return LONG

    class FakeReader:
        def __init__(self, _):
            self.pages = [FakePage()]

    monkeypatch.setattr(resume_mod, "PdfReader", FakeReader)
    assert "Python Projekt" in extract_text("cv.pdf", b"%PDF-fake")


def test_extract_text_rejects_bad_input():
    with pytest.raises(ValueError):
        extract_text("cv.docx", b"x")
    with pytest.raises(ValueError):
        extract_text("cv.txt", b"too short")
