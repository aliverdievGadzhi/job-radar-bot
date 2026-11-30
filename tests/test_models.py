import pytest
from pydantic import ValidationError

from src.models import JobEvaluation, ScanReport, make_job_id


def _payload(**over):
    data = dict(score=8, detected_language="de", role_type="Werkstudent", summary_ru="Текст.",
                matching_skills=["Python"], missing_skills=[])
    data.update(over)
    return data


def test_job_evaluation_valid():
    ev = JobEvaluation.model_validate(_payload())
    assert ev.score == 8 and ev.role_type == "Werkstudent"


@pytest.mark.parametrize("bad", [{"score": 0}, {"score": 11}, {"detected_language": "fr"},
                                 {"role_type": "Senior"}, {"matching_skills": "Python"}])
def test_job_evaluation_rejects_invalid(bad):
    with pytest.raises(ValidationError):
        JobEvaluation.model_validate(_payload(**bad))


def test_job_evaluation_from_json():
    ev = JobEvaluation.model_validate_json(JobEvaluation.model_validate(_payload()).model_dump_json())
    assert ev.matching_skills == ["Python"]


def test_job_id_is_short_and_stable():
    assert make_job_id("linkedin", "123") == make_job_id("linkedin", "123")
    assert make_job_id("linkedin", "123") != make_job_id("arbeitnow", "123")
    assert len(make_job_id("x", "y" * 500)) == 16


def test_scan_report_summary():
    text = ScanReport(collected=10, filtered=4, evaluated=6, cards_sent=2).summary_ru()
    assert "Найдено вакансий: 10" in text and "Отправлено карточек: 2" in text
