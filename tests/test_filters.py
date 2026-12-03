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


# ---- rebalanced rules -------------------------------------------------------------------

@pytest.mark.parametrize("title", [
    "Werkstudent (m/w/d) Testautomatisierung",
    "Working Student Software Engineering (f/m/d)",
    "Studentische Hilfskraft Informatik (m/w/d)",
    "Werkstudierende (m/w/d) IT-Support",
    "HiWi Data Science",
    "Praktikum im Bereich Customer Analytics & Insights",
])
def test_student_it_titles_pass(title):
    job = make_job(title=title, description="Aufgaben siehe Titel.", location="Frankfurt am Main, Hessen")
    assert prefilter(job, PREFS) is None


def test_builtin_it_term_in_title_counts_as_keyword():
    # "Analytics" is not in the user's keyword list, but the title is clearly data/IT
    prefs = UserPrefs(keywords=["Python"])
    job = make_job(title="Praktikum Customer Analytics", description="Dashboards bauen.")
    assert prefilter(job, prefs) is None


def test_non_it_student_job_still_rejected():
    job = make_job(title="Werkstudent Molkereiprodukte (m/w/d)", description="Ware verräumen, Kasse.")
    assert prefilter(job, PREFS) == "no keyword match"


def test_intern_is_whole_word():
    job = make_job(title="International Account Manager", description="Python CRM tooling")
    assert prefilter(job, PREFS) == "role format not matched"
    assert prefilter(make_job(title="Software Engineering Intern"), PREFS) is None


@pytest.mark.parametrize("title", [
    "Werkstudent (m-w-d) - AI in Vertriebsprozessen im Mittelstand",
    "Werkstudent Sales (m/w/d) Gesundheitssoftware",
])
def test_student_it_title_overrides_soft_stop_word(title):
    assert prefilter(make_job(title=title, location="Frankfurt"), PREFS) is None


@pytest.mark.parametrize("title", [
    "Werkstudent Vertrieb (w/m/d)",           # student, but no IT in title
    "Senior Data Engineer (m/w/d)",           # IT, but not a student role
    "Lead Software Engineer Python",
])
def test_stop_word_still_applies_without_student_and_it(title):
    assert prefilter(make_job(title=title, location="Frankfurt"), PREFS).startswith("stop word")


def test_stop_word_matches_word_start_only():
    # "ADAC Reisevertrieb" is the employer unit, not a sales job
    job = make_job(title="Werkstudent im Content Management, ADAC Reisevertrieb", description="Python, CMS")
    assert prefilter(job, PREFS) is None


@pytest.mark.parametrize("location", ["Aschaffenburg, Bayern", "Ingelheim am Rhein", "Weiterstadt, Hessen",
                                      "Rhine-Main Metropolitan Area"])
def test_rhein_main_towns(location):
    assert prefilter(make_job(location=location), PREFS) is None


def test_remote_variants():
    assert prefilter(make_job(location="Deutschlandweit"), PREFS) is None
    assert prefilter(make_job(location="Mainz am Rhein, Rheinland_Pfalz (Remote möglich)"), PREFS) is None
    assert prefilter(make_job(location="München", description="Werkstudent Python"), PREFS) == \
        "location not matched"


def test_missing_location_goes_to_claude():
    assert prefilter(make_job(location=""), PREFS) is None
