import pytest

from src.filters import prefilter
from src.models import UserPrefs
from tests.conftest import make_job

PREFS = UserPrefs()


def test_good_job_passes():
    assert prefilter(make_job(), PREFS) is None


@pytest.mark.parametrize("title", ["Senior Python Developer", "Head of Data", "Ausbildung Fachinformatiker"])
def test_stop_words_in_title(title):
    assert prefilter(make_job(title=title), PREFS).startswith("stop word")


def test_role_format_required():
    job = make_job(title="Python Developer (m/w/d)", description="Festanstellung, Python, SQL")
    assert prefilter(job, PREFS) == "role format not matched"


def test_role_format_alias_english():
    job = make_job(title="Working Student Software Engineering")
    assert prefilter(job, PREFS) is None


def test_keyword_required():
    job = make_job(title="Werkstudent Buchhaltung", description="Rechnungen prüfen, Excel")
    assert prefilter(job, PREFS) == "no keyword match"


def test_short_keyword_is_whole_word():
    prefs = UserPrefs(keywords=["IT"])
    job = make_job(title="Werkstudent Marketing", description="Arbeit with Kunden")
    assert prefilter(job, prefs) == "no keyword match"
    job2 = make_job(title="Werkstudent IT-Support", description="")
    assert prefilter(job2, prefs) is None


def test_location_alias_and_remote():
    assert prefilter(make_job(location="Wiesbaden, Hessen"), PREFS) is None  # Rhein-Main alias
    assert prefilter(make_job(location="Hamburg"), PREFS) == "location not matched"
    remote = make_job(location="Hamburg", description="Werkstudent Python, 100% Remote möglich")
    assert prefilter(remote, PREFS) is None


def test_empty_lists_disable_checks():
    prefs = UserPrefs(keywords=[], locations=[], role_formats=[], stop_words=[])
    assert prefilter(make_job(title="Anything", location="Berlin", description=""), prefs) is None
