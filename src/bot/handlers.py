"""Telegram handlers. Dependencies (pipeline, db, settings) are injected by aiogram from
Dispatcher workflow data. Access control is applied in app.py (single allowed user)."""

import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message

from ..collectors.manual import ManualInputError, job_from_input
from ..config import Settings
from ..db import Database
from ..llm.service import LLMError
from ..models import JobEvaluation, JobPosting
from ..pipeline import Pipeline
from ..resume import SUPPORTED_EXTENSIONS, extract_text, resume_summary, update_resume
from .cards import HELP_TEXT, format_card, format_settings, format_stats
from .commands import CommandError, apply_keywords_command, apply_location_command
from .keyboards import JobAction, card_keyboard

log = logging.getLogger(__name__)
router = Router(name="main")
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
APPLY_REMINDER = ("Отмечено ✅. Если ещё не отправил заявку — перейди по ссылке в карточке и "
                  "подай отклик со своего аккаунта. Бот сам ничего не отправляет.")


class Input(StatesGroup):
    check = State()
    resume = State()


# ------------------------------------------------------------------ helpers
async def send_card(bot: Bot, chat_id: int, job: JobPosting, evaluation: JobEvaluation) -> None:
    await bot.send_message(chat_id, format_card(job, evaluation), reply_markup=card_keyboard(job.id),
                           link_preview_options=NO_PREVIEW)


async def send_letter(bot: Bot, chat_id: int, letter: str, lang: str) -> None:
    await bot.send_message(chat_id, f"📄 Anschreiben ({lang.upper()}) — скопируй текст ниже:")
    await bot.send_message(chat_id, letter, parse_mode=None)  # plain text: easy to copy


def _settings_text(db: Database, settings: Settings) -> str:
    resume = db.get_active_resume()
    return format_settings(db.get_prefs(), resume["id"] if resume else None,
                           settings.scan_cron_hour, settings.scan_cron_minute, settings.timezone)


# ----------------------------------------------------------------- commands
@router.message(CommandStart())
@router.message(Command("help"))
async def cmd_help(message: Message, db: Database, settings: Settings) -> None:
    await message.answer(f"{HELP_TEXT}\n\n<b>Текущие настройки</b>\n{_settings_text(db, settings)}",
                         link_preview_options=NO_PREVIEW)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Ок, отменено.")


@router.message(Command("keywords"))
async def cmd_keywords(message: Message, command: CommandObject, db: Database, settings: Settings) -> None:
    if command.args:
        try:
            db.save_prefs(apply_keywords_command(db.get_prefs(), command.args))
        except CommandError as exc:
            await message.answer(f"⚠️ {escape(str(exc))}")
            return
    await message.answer(_settings_text(db, settings))


@router.message(Command("location"))
async def cmd_location(message: Message, command: CommandObject, db: Database, settings: Settings) -> None:
    if command.args:
        try:
            db.save_prefs(apply_location_command(db.get_prefs(), command.args))
        except CommandError as exc:
            await message.answer(f"⚠️ {escape(str(exc))}")
            return
    await message.answer(_settings_text(db, settings))


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    await message.answer(format_stats(db.stats()))


@router.message(Command("scan"))
async def cmd_scan(message: Message, bot: Bot, pipeline: Pipeline) -> None:
    if pipeline.lock.locked():
        await message.answer("⏳ Поиск уже идёт, дождись сводки.")
        return
    status = await message.answer("🔎 Ищу вакансии… это может занять несколько минут.")

    async def notify(job: JobPosting, evaluation: JobEvaluation) -> None:
        await send_card(bot, message.chat.id, job, evaluation)

    try:
        report = await pipeline.run_scan(notify)
    except LLMError as exc:
        await status.edit_text(f"⚠️ {escape(str(exc))}")
        return
    await status.edit_text(f"✅ Поиск завершён\n\n{escape(report.summary_ru())}")


# -------------------------------------------------------------------- /check
async def _run_check(message: Message, bot: Bot, pipeline: Pipeline, raw: str) -> None:
    status = await message.answer("🧠 Загружаю и оцениваю вакансию…")
    try:
        job = await job_from_input(raw)
        evaluation, letter = await pipeline.check_manual(job)
    except (ManualInputError, LLMError) as exc:
        await status.edit_text(f"⚠️ {escape(str(exc))}")
        return
    await status.delete()
    await send_card(bot, message.chat.id, job, evaluation)
    lang = pipeline.db.get_job(job.id)["cover_letter_lang"] or "de"
    await send_letter(bot, message.chat.id, letter, lang)


@router.message(Command("check"))
async def cmd_check(message: Message, command: CommandObject, state: FSMContext, bot: Bot,
                    pipeline: Pipeline) -> None:
    if command.args:
        await _run_check(message, bot, pipeline, command.args)
        return
    await state.set_state(Input.check)
    await message.answer("Пришли ссылку на вакансию (LinkedIn или любую другую) или вставь текст описания.")


@router.message(Input.check, F.text)
async def on_check_input(message: Message, state: FSMContext, bot: Bot, pipeline: Pipeline) -> None:
    await state.clear()
    await _run_check(message, bot, pipeline, message.text)


# ------------------------------------------------------------------- /resume
@router.message(Command("resume"))
async def cmd_resume(message: Message, command: CommandObject, state: FSMContext, db: Database,
                     settings: Settings) -> None:
    if command.args and len(command.args) > 200:
        version = update_resume(db, settings.resume_path, command.args, source="text")
        await message.answer(f"✅ Резюме обновлено (версия #{version}).")
        return
    active = db.get_active_resume()
    if active:
        await message.answer(
            f"📄 <b>Резюме, версия #{active['id']}</b> ({escape(active['created_at'])}, {escape(active['source'])})"
            f"\n\n<pre>{escape(resume_summary(active['content']))}</pre>"
        )
    await state.set_state(Input.resume)
    await message.answer("Чтобы обновить — пришли файл (.md, .txt, .tex, .pdf) или текст резюме. /cancel — отмена.")


@router.message(Input.resume, F.text)
async def on_resume_text(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if len(message.text) < 200:
        await message.answer("Текст слишком короткий для резюме. Пришли полный текст или /cancel.")
        return
    await state.clear()
    version = update_resume(db, settings.resume_path, message.text, source="text")
    await message.answer(f"✅ Резюме обновлено (версия #{version}).")


@router.message(F.document)
async def on_document(message: Message, state: FSMContext, bot: Bot, db: Database, settings: Settings) -> None:
    in_resume_mode = await state.get_state() == Input.resume.state
    caption_cmd = (message.caption or "").strip().startswith("/resume")
    if not (in_resume_mode or caption_cmd):
        await message.answer("Чтобы обновить резюме, сначала отправь /resume, затем файл.")
        return
    doc = message.document
    name = doc.file_name or "resume.txt"
    if not any(name.lower().endswith(ext) for ext in SUPPORTED_EXTENSIONS):
        await message.answer(f"⚠️ Поддерживаются: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
        return
    buffer = await bot.download(doc)
    try:
        text = extract_text(name, buffer.read())
    except ValueError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}")
        return
    await state.clear()
    version = update_resume(db, settings.resume_path, text, source=f"file:{name}")
    await message.answer(f"✅ Резюме обновлено из <code>{escape(name)}</code> (версия #{version}).")


# ---------------------------------------------------------------- callbacks
@router.callback_query(JobAction.filter())
async def on_job_action(query: CallbackQuery, callback_data: JobAction, bot: Bot, pipeline: Pipeline,
                        db: Database) -> None:
    job_id, action = callback_data.job_id, callback_data.action
    row = db.get_job(job_id)
    if row is None:
        await query.answer("Вакансия не найдена в базе", show_alert=True)
        return
    chat_id = query.message.chat.id

    if action in ("applied", "skip"):
        status = "applied" if action == "applied" else "skipped"
        db.set_application_status(job_id, status)
        evaluation = Database.row_to_evaluation(row)
        if evaluation and query.message:
            await query.message.edit_text(
                format_card(Database.row_to_posting(row), evaluation, status=status),
                reply_markup=card_keyboard(job_id, done=True), link_preview_options=NO_PREVIEW)
        await query.answer("Отмечено" if status == "applied" else "Пропущено")
        if status == "applied":
            await bot.send_message(chat_id, APPLY_REMINDER)
        return

    if action == "letter" and row["cover_letter"]:
        await query.answer()
        await send_letter(bot, chat_id, row["cover_letter"], row["cover_letter_lang"] or "de")
        return

    await query.answer("✍️ Генерирую письмо…")
    try:
        if action == "lang":
            new_lang = "en" if (row["cover_letter_lang"] or "de") == "de" else "de"
            letter, lang = await pipeline.regenerate_letter(job_id, lang=new_lang)
        elif action == "short":
            letter, lang = await pipeline.regenerate_letter(job_id, shorter=True)
        else:  # letter not generated yet (e.g. earlier failure)
            letter, lang = await pipeline.regenerate_letter(job_id)
    except LLMError as exc:
        await bot.send_message(chat_id, f"⚠️ {escape(str(exc))}")
        return
    await send_letter(bot, chat_id, letter, lang)
