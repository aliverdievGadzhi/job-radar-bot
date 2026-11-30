from src.bot.cards import format_card, format_settings, format_stats
from src.bot.commands import CommandError, apply_keywords_command, apply_location_command
from src.bot.keyboards import JobAction, card_keyboard
from src.models import UserPrefs
from tests.conftest import make_eval, make_job

import pytest


def test_card_contains_all_parts_and_escapes_html():
    job = make_job(title="Werkstudent <Python> & Data")
    job.contact_email = "hr@acme.de"
    text = format_card(job, make_eval(8))
    assert "[8/10]" in text
    assert "&lt;Python&gt; &amp; Data" in text
    assert "ACME GmbH" in text and "Darmstadt" in text
    assert 'href="https://example.org/jobs/1"' in text
    assert 'href="mailto:hr@acme.de"' in text
    assert "Совпадения" in text and "Python, SQL" in text
    assert "Пробелы" in text and "Docker" in text


def test_card_manual_job_has_no_fake_link_and_shows_status():
    job = make_job(url="manual://abc")
    text = format_card(job, make_eval(), status="applied")
    assert "manual://" not in text
    assert "Отклик отправлен" in text


def test_keyboard_callback_fits_telegram_limit():
    kb = card_keyboard("0123456789abcdef")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert len(datas) == 5
    assert all(len(d.encode()) <= 64 for d in datas)
    assert JobAction.unpack(datas[0]).action == "letter"
    assert len([b for row in card_keyboard("x", done=True).inline_keyboard for b in row]) == 3


def test_settings_and_stats_text():
    text = format_settings(UserPrefs(), 3, 9, 0, "Europe/Berlin")
    assert "Darmstadt" in text and "версия #3" in text and "09:00" in text
    assert "Откликнулся: 1" in format_stats(dict(seen=5, filtered=1, scored=3, cards=2, applied=1, skipped=0))


def test_keywords_commands():
    p = UserPrefs(keywords=["Python"], stop_words=["Senior"])
    p = apply_keywords_command(p, "add SQL, python, Docker")
    assert p.keywords == ["Python", "SQL", "Docker"]
    p = apply_keywords_command(p, "remove sql")
    assert p.keywords == ["Python", "Docker"]
    p = apply_keywords_command(p, "stop add Lead, Vertrieb")
    assert p.stop_words == ["Senior", "Lead", "Vertrieb"]
    p = apply_keywords_command(p, "stop remove senior")
    assert "Senior" not in p.stop_words
    assert apply_keywords_command(p, "score 6").min_score == 6
    assert apply_keywords_command(p, "autolang off").auto_language is False
    for bad in ["score 11", "foo bar", "add", "stop add"]:
        with pytest.raises(CommandError):
            apply_keywords_command(p, bad)


def test_location_commands():
    p = apply_location_command(UserPrefs(), "add Mainz")
    assert "Mainz" in p.locations
    p = apply_location_command(p, "remove remote")
    assert "Remote" not in p.locations
    p = apply_location_command(p, "format add Trainee")
    assert p.role_formats[-1] == "Trainee"
    with pytest.raises(CommandError):
        apply_location_command(p, "format")
