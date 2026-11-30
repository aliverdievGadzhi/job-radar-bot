from src.text import extract_email, html_to_text, normalize_url, truncate


def test_html_to_text_strips_tags_scripts_and_blank_lines():
    html = """<div><h2>Deine Aufgaben</h2><script>alert(1)</script>
    <ul><li>Python   entwickeln</li><li>SQL</li></ul><p></p><p></p><p>Bewirb&nbsp;dich!<br>Jetzt</p></div>"""
    text = html_to_text(html)
    assert "alert" not in text
    assert "<" not in text
    assert "- Python entwickeln" in text
    assert "Bewirb dich!\nJetzt" in text
    assert "\n\n\n" not in text


def test_html_to_text_empty():
    assert html_to_text(None) == ""
    assert html_to_text("") == ""


def test_truncate_keeps_short_text_and_cuts_long():
    assert truncate("kurz", 100) == "kurz"
    long = "wort " * 1000
    cut = truncate(long, 300)
    assert len(cut) <= 300 + len(" …[gekürzt]")
    assert cut.endswith("[gekürzt]")


def test_normalize_url_removes_tracking_and_fragment():
    a = normalize_url("https://WWW.LinkedIn.com/jobs/view/123/?trk=abc&refId=x#top")
    b = normalize_url("https://linkedin.com/jobs/view/123")
    assert a == b


def test_extract_email():
    assert extract_email("Kontakt: jobs@acme.de oder Telefon") == "jobs@acme.de"
    assert extract_email("no mail here") is None
