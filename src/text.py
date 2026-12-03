import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
               "tr", "table", "header", "footer", "blockquote", "pre"]
_TRACKING_PARAMS = {"refid", "trackingid", "trk", "position", "pagenum", "ebp", "eid", "utm_source",
                    "utm_medium", "utm_campaign", "utm_content", "utm_term"}


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    # newline only after block elements, so inline tags (<b>, <a>) stay within their sentence
    for block in soup.find_all(_BLOCK_TAGS):
        if block.name == "li":
            block.insert(0, "- ")
        block.append("\n")
    text = soup.get_text()
    return normalize_whitespace(text)


def normalize_whitespace(text: str) -> str:
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # avoid cutting mid-word
    space = cut.rfind(" ")
    if space > limit * 0.8:
        cut = cut[:space]
    return cut.rstrip() + " …[gekürzt]"


def normalize_url(url: str) -> str:
    """Lower-case host, drop fragment, tracking params and trailing slash."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() not in _TRACKING_PARAMS]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", parts.netloc.lower().removeprefix("www."),
                       path, urlencode(sorted(query)), ""))


def extract_email(text: str) -> str | None:
    for match in _EMAIL_RE.findall(text or ""):
        if not match.lower().endswith((".png", ".jpg", ".gif")) and "example" not in match.lower():
            return match
    return None


# "(m/w/d)", "(w/m/x)", "(f/m/nb)", "m/f/d", "(all genders)", "(gn)" …
_GENDER_RE = re.compile(
    r"\(?\b[mwfdxn]{1,2}\s*[/|,]\s*[mwfdxn]{1,2}(?:\s*[/|,]\s*[a-z*]{1,3})*\b\)?"
    r"|\((?:all|alle)\s+(?:genders?|geschlechter)\)|\(gn\)|\(\*\)"
)
# Werkstudent:in, Praktikant*in, Entwickler/-in, Werkstudent_in
_GENDER_SUFFIX_RE = re.compile(r"(?<=[a-zäöüß])(?::|\*|_|/-?)in(?:nen)?\b")
_LEGAL_FORMS = {"gmbh", "mbh", "ag", "eg", "se", "kg", "kgaa", "ohg", "ug", "co", "haftungsbeschränkt", "ev",
                "e", "v", "inc", "ltd", "llc", "plc", "sa", "sas", "bv", "b", "nv", "gbr", "zwnl", "und", "the"}


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^0-9a-zäöüß]+", " ", text).split()


def normalize_title(title: str) -> str:
    t = _GENDER_SUFFIX_RE.sub("", title.lower())
    t = _GENDER_RE.sub(" ", t)
    return " ".join(_tokens(t))


def normalize_company(company: str | None) -> str:
    return " ".join(w for w in _tokens((company or "").lower()) if w not in _LEGAL_FORMS)


def content_key(company: str | None, title: str) -> str | None:
    """Source-independent identity of a posting: normalized company + title.

    Catches re-posts with a new id/URL (Bundesagentur re-publishes with a new Referenznummer) and the
    same job on several boards. None when the company is unknown: a bare title like "Werkstudent"
    is too generic to treat as a duplicate.
    """
    c, t = normalize_company(company), normalize_title(title)
    return f"{c}|{t}" if c and t else None
