"""Wiring: bot, dispatcher, access control and the APScheduler daily scan."""

import logging
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from ..config import Settings
from ..db import Database
from ..llm.service import LLMError
from ..models import JobEvaluation, JobPosting
from ..pipeline import Pipeline
from .handlers import router, send_card

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand(command="scan", description="Поиск вакансий сейчас"),
    BotCommand(command="check", description="Оценить вакансию по ссылке/тексту"),
    BotCommand(command="keywords", description="Ключевые и стоп-слова"),
    BotCommand(command="location", description="Локации и форматы"),
    BotCommand(command="resume", description="Резюме: показать/обновить"),
    BotCommand(command="stats", description="Статистика"),
    BotCommand(command="help", description="Справка и настройки"),
]


def build_dispatcher(settings: Settings, db: Database, pipeline: Pipeline) -> Dispatcher:
    dp = Dispatcher()
    allowed = F.from_user.id == settings.allowed_telegram_user_id
    router.message.filter(allowed)
    router.callback_query.filter(allowed)
    dp.include_router(router)
    dp["db"] = db
    dp["pipeline"] = pipeline
    dp["settings"] = settings
    return dp


async def scheduled_scan(bot: Bot, pipeline: Pipeline, chat_id: int) -> None:
    if pipeline.lock.locked():
        log.info("Scheduled scan skipped: another scan is running")
        return

    async def notify(job: JobPosting, evaluation: JobEvaluation) -> None:
        await send_card(bot, chat_id, job, evaluation)

    try:
        report = await pipeline.run_scan(notify)
    except LLMError as exc:
        await bot.send_message(chat_id, f"⚠️ Плановый поиск не выполнен: {escape(str(exc))}")
        return
    await bot.send_message(chat_id, f"🗓 Плановый поиск завершён\n\n{escape(report.summary_ru())}")


def build_scheduler(settings: Settings, bot: Bot, pipeline: Pipeline) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    scheduler.add_job(
        scheduled_scan,
        CronTrigger(hour=settings.scan_cron_hour, minute=settings.scan_cron_minute, timezone=settings.timezone),
        args=[bot, pipeline, settings.allowed_telegram_user_id],
        id="daily_scan", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600,
    )
    return scheduler


async def run_bot(settings: Settings, db: Database, pipeline: Pipeline) -> None:
    bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = build_dispatcher(settings, db, pipeline)
    scheduler = build_scheduler(settings, bot, pipeline)
    scheduler.start()
    await bot.set_my_commands(COMMANDS)
    log.info("Bot started; daily scan at %02d:%02d %s", settings.scan_cron_hour,
             settings.scan_cron_minute, settings.timezone)
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()
