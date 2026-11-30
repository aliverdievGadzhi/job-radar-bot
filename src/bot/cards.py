"""Pure formatting functions (no aiogram imports) — easy to unit-test."""

from html import escape

from ..models import JobEvaluation, JobPosting, UserPrefs

STATUS_LABELS = {"applied": "✅ Отклик отправлен", "skipped": "⏭ Пропущено"}


def _list(items: list[str], limit: int = 8) -> str:
    return escape(", ".join(items[:limit])) if items else "—"


def format_card(job: JobPosting, evaluation: JobEvaluation, status: str | None = None) -> str:
    lines = [f"<b>[{evaluation.score}/10] {escape(job.title)}</b>"]
    meta = " · ".join(x for x in (
        f"🏢 {escape(job.company)}" if job.company else None,
        f"📍 {escape(job.location)}" if job.location else None,
    ) if x)
    if meta:
        lines.append(meta)
    lines.append(f"🧭 {escape(evaluation.role_type)} · 🌐 {evaluation.detected_language.upper()}"
                 f" · 🔎 {escape(job.source)}")
    lines.append("")
    lines.append(f"<i>{escape(evaluation.summary_ru)}</i>")
    lines.append("")
    lines.append(f"✅ <b>Совпадения:</b> {_list(evaluation.matching_skills)}")
    lines.append(f"⚠️ <b>Пробелы:</b> {_list(evaluation.missing_skills)}")
    lines.append("")
    if job.url.startswith("http"):
        lines.append(f'🔗 <a href="{escape(job.url, quote=True)}">Открыть вакансию</a>')
    if job.contact_email:
        email = escape(job.contact_email, quote=True)
        lines.append(f'✉️ <a href="mailto:{email}">{email}</a>')
    if status in STATUS_LABELS:
        lines.append("")
        lines.append(f"<b>{STATUS_LABELS[status]}</b>")
    return "\n".join(lines)


def format_settings(prefs: UserPrefs, resume_version: int | None, hour: int, minute: int, tz: str) -> str:
    return "\n".join([
        f"🔑 <b>Ключевые слова:</b> {_list(prefs.keywords, 50)}",
        f"🚫 <b>Стоп-слова:</b> {_list(prefs.stop_words, 50)}",
        f"📍 <b>Локации:</b> {_list(prefs.locations, 50)}",
        f"🧭 <b>Форматы:</b> {_list(prefs.role_formats, 50)}",
        f"🎯 <b>Порог оценки:</b> {prefs.min_score}/10",
        f"🌐 <b>Автовыбор языка письма:</b> {'вкл' if prefs.auto_language else 'выкл (всегда DE)'}",
        f"📄 <b>Резюме:</b> версия #{resume_version}" if resume_version else "📄 <b>Резюме:</b> не загружено",
        f"⏰ <b>Расписание:</b> ежедневно в {hour:02d}:{minute:02d} ({escape(tz)})",
    ])


HELP_TEXT = """<b>Job Radar & Anschreiben Assistant</b>
Я ищу вакансии, оцениваю их по твоему резюме и готовлю черновик Anschreiben.
<b>Отклик отправляешь ты сам</b> по ссылке в карточке, затем жмёшь «✅ Откликнулся».

/scan — поиск прямо сейчас
/check &lt;ссылка или текст&gt; — оценить конкретную вакансию
/keywords — ключевые слова и стоп-слова
  <code>add a, b</code> · <code>remove a</code> · <code>stop add x</code> · <code>stop remove x</code>
  <code>score 7</code> · <code>autolang on|off</code>
/location — локации и форматы
  <code>add Mainz</code> · <code>remove Remote</code> · <code>format add Junior</code> · <code>format remove Junior</code>
/resume — показать / обновить резюме (.md .txt .tex .pdf или текст)
/stats — статистика
/cancel — отменить ввод"""


def format_stats(stats: dict[str, int]) -> str:
    return "\n".join([
        "📊 <b>Статистика</b>",
        f"Просмотрено вакансий: {stats['seen']}",
        f"Отсеяно локально: {stats['filtered']}",
        f"Оценено Claude: {stats['scored']}",
        f"Карточек отправлено: {stats['cards']}",
        f"Откликнулся: {stats['applied']}",
        f"Пропущено: {stats['skipped']}",
    ])
