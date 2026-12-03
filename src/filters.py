"""Local pre-filter: cheap checks that run before any paid API call.

Goal: drop only obvious junk (non-IT jobs, Senior/Lead roles, far-away cities without Remote) and let
borderline student IT jobs through to Claude, which is far better at judging them.
"""

import re

from .models import JobPosting, UserPrefs

ROLE_ALIASES: dict[str, list[str]] = {
    "werkstudent": ["werkstudent", "werkstudierend", "working student", "workingstudent", "working-student",
                    "studentische", "studentisch", "student assistant", "studentjob", "student job",
                    "studierende", "student*in", "student/in", "hiwi"],
    "praktikum": ["praktikum", "praktika", "praktikant", "intern", "internship", "pflichtpraktikum"],
    "junior": ["junior", "entry level", "entry-level", "graduate", "berufseinsteiger", "absolvent",
               "trainee", "einsteiger"],
}
# matched as whole words only: "intern" must not match "international" / "internal" / "interne"
WHOLE_WORD_ALIASES = {"intern"}

LOCATION_ALIASES: dict[str, list[str]] = {
    "rhein-main": ["rhein-main", "rhein main", "rhine-main", "frankfurt", "darmstadt", "offenbach", "wiesbaden",
                   "mainz", "hanau", "rüsselsheim", "bad homburg", "eschborn", "langen", "neu-isenburg",
                   "dreieich", "oberursel", "bad vilbel", "hessen", "hesse",
                   # Rhein-Main towns outside Hessen
                   "aschaffenburg", "alzenau", "ingelheim", "bingen", "worms"],
    "frankfurt": ["frankfurt"],
    "remote": ["remote", "homeoffice", "home office", "home-office", "work from home", "mobiles arbeiten"],
}
# count as Remote only in the location field ("bundesweit tätig" in a description says nothing)
REMOTE_LOCATION_ONLY = ["deutschlandweit", "bundesweit"]

# Built-in IT vocabulary, checked in the title only (on top of the user's own keywords), so that
# "Praktikum Customer Analytics" or "Werkstudent Testautomatisierung" reach Claude even when the
# user's keyword list misses the term. Short terms are whole-word matches (see _contains).
IT_TITLE_TERMS = [
    "software", "informatik", "informatics", "computer science", "entwickler", "softwareentwicklung",
    "anwendungsentwicklung", "webentwicklung", "developer",
    "programmier", "programming", "coding", "data", "datenbank", "datenanalyse", "analytics", "analyst", "cloud", "devops",
    "saas", "backend", "back-end", "frontend", "front-end", "fullstack", "full stack", "full-stack", "web", "cyber",
    "testautomat", "test automation", "qa", "quality engineer", "sap", "erp", "crm", "ki", "ai", "ml",
    "machine learning", "deep learning", "python", "java", "sql", "javascript", "typescript", "linux",
    "it", "ux", "digitalisierung", "automatisierung", "automation", "robotik", "robotics", "embedded",
    "algorithm", "algorithmen", "bioinformatik", "wirtschaftsinformatik",
]


def _contains(haystack: str, needle: str, whole_word: bool = False) -> bool:
    """Case-insensitive match. Short needles (<=3 chars, e.g. 'IT', 'KI') must be whole words so
    'IT' does not match 'with'; longer ones match as substrings ('entwickler' in 'softwareentwickler')."""
    needle = needle.lower().strip()
    if not needle:
        return False
    if whole_word or len(needle) <= 3:
        return re.search(rf"(?<![a-zäöüß]){re.escape(needle)}(?![a-zäöüß])", haystack) is not None
    return needle in haystack


def _starts_word(haystack: str, needle: str) -> bool:
    """Needle at the start of a word: 'vertrieb' hits 'Vertriebsmanager' but not 'ADAC Reisevertrieb',
    'lead' hits 'Lead Engineer' but not 'Pipeline' or 'Mislead'."""
    needle = needle.lower().strip()
    return bool(needle) and re.search(rf"(?<![a-zäöüß]){re.escape(needle)}", haystack) is not None


def _role_aliases(prefs: UserPrefs) -> list[str]:
    return [a for fmt in prefs.role_formats for a in ROLE_ALIASES.get(fmt.lower(), [fmt.lower()])]


def _has_role(text: str, aliases: list[str]) -> bool:
    return any(_contains(text, a, whole_word=a in WHOLE_WORD_ALIASES) for a in aliases)


def _has_it_term(text: str, prefs: UserPrefs) -> bool:
    return any(_contains(text, t) for t in (*prefs.keywords, *IT_TITLE_TERMS))


def stop_word_reason(title: str, prefs: UserPrefs) -> str | None:
    """Stop words (word start, title only). Needs no description, so the pipeline runs it before
    fetching details. A student-format IT title overrides them: "Werkstudent AI in
    Vertriebsprozessen" is worth a look, "Werkstudent Vertrieb" is not."""
    title = title.lower()
    roles = _role_aliases(prefs)
    for word in prefs.stop_words:
        if _starts_word(title, word):
            if roles and _has_role(title, roles) and _has_it_term(title, prefs):
                continue
            return f"stop word: {word}"
    return None


def prefilter(job: JobPosting, prefs: UserPrefs) -> str | None:
    """Return a rejection reason, or None if the job should go to the LLM."""
    title = job.title.lower()
    full = f"{title}\n{job.description_text.lower()}"
    roles = _role_aliases(prefs)

    # 1. stop words
    if reason := stop_word_reason(job.title, prefs):
        return reason

    # 2. role format in the title or near the start of the description
    if roles:
        head = f"{title}\n{job.description_text[:600].lower()}"
        if not _has_role(head, roles):
            return "role format not matched"

    # 3. IT relevance: user keywords anywhere, or a built-in IT term in the title
    if prefs.keywords and not any(_contains(full, kw) for kw in prefs.keywords) \
            and not any(_contains(title, t) for t in IT_TITLE_TERMS):
        return "no keyword match"

    # 4. location: wanted place in location/title, or Remote. Unknown location -> let Claude decide.
    if prefs.locations and (job.location or "").strip():
        place = f"{job.location.lower()}\n{title}"
        aliases = [a for loc in prefs.locations for a in LOCATION_ALIASES.get(loc.lower(), [loc.lower()])]
        remote_wanted = any(loc.lower() == "remote" for loc in prefs.locations)
        remote_in_text = remote_wanted and (
            any(_contains(full, a) for a in LOCATION_ALIASES["remote"])
            or any(_contains(place, a) for a in REMOTE_LOCATION_ONLY))
        if not any(_contains(place, a) for a in aliases) and not remote_in_text:
            return "location not matched"

    return None
