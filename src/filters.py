"""Local pre-filter: cheap checks that run before any paid API call."""

import re

from .models import JobPosting, UserPrefs

ROLE_ALIASES: dict[str, list[str]] = {
    "werkstudent": ["werkstudent", "working student", "studentische", "student assistant", "studentjob",
                    "student job", "hiwi"],
    "praktikum": ["praktikum", "praktikant", "intern", "internship", "pflichtpraktikum"],
    "junior": ["junior", "entry level", "entry-level", "graduate", "berufseinsteiger", "absolvent",
               "trainee", "einsteiger"],
}

LOCATION_ALIASES: dict[str, list[str]] = {
    "rhein-main": ["rhein-main", "rhein main", "frankfurt", "darmstadt", "offenbach", "wiesbaden", "mainz",
                   "hanau", "rüsselsheim", "bad homburg", "eschborn", "langen", "neu-isenburg",
                   "dreieich", "oberursel", "bad vilbel", "hessen", "hesse"],
    "frankfurt": ["frankfurt"],
    "remote": ["remote", "homeoffice", "home office", "home-office", "work from home", "mobiles arbeiten"],
}


def _contains(haystack: str, needle: str) -> bool:
    """Case-insensitive match. Short needles (<=3 chars, e.g. 'IT', 'KI') must be whole words so
    'IT' does not match 'with'; longer ones match as substrings ('entwickler' in 'softwareentwickler')."""
    needle = needle.lower().strip()
    if not needle:
        return False
    if len(needle) <= 3:
        return re.search(rf"(?<![a-zäöüß]){re.escape(needle)}(?![a-zäöüß])", haystack) is not None
    return needle in haystack


def prefilter(job: JobPosting, prefs: UserPrefs) -> str | None:
    """Return a rejection reason, or None if the job should go to the LLM."""
    title = job.title.lower()
    full = f"{title}\n{job.description_text.lower()}"

    for word in prefs.stop_words:
        if _contains(title, word):
            return f"stop word: {word}"

    if prefs.role_formats:
        aliases = [a for fmt in prefs.role_formats for a in ROLE_ALIASES.get(fmt.lower(), [fmt.lower()])]
        # role format must be in the title or near the start of the description
        head = f"{title}\n{job.description_text[:600].lower()}"
        if not any(_contains(head, a) for a in aliases):
            return "role format not matched"

    if prefs.keywords and not any(_contains(full, kw) for kw in prefs.keywords):
        return "no keyword match"

    if prefs.locations:
        place = f"{(job.location or '').lower()}\n{title}"
        aliases = [a for loc in prefs.locations for a in LOCATION_ALIASES.get(loc.lower(), [loc.lower()])]
        remote_wanted = any(loc.lower() == "remote" for loc in prefs.locations)
        remote_in_text = remote_wanted and any(_contains(full, a) for a in LOCATION_ALIASES["remote"])
        if not any(_contains(place, a) for a in aliases) and not remote_in_text:
            return "location not matched"

    return None
