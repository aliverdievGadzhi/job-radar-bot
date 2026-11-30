import asyncio
import logging
import sys

import httpx

from .bot.app import run_bot
from .collectors.arbeitnow import ArbeitnowCollector
from .collectors.bundesagentur import BundesagenturCollector
from .collectors.linkedin import LinkedInPublicCollector
from .config import get_settings
from .db import Database
from .llm.service import ClaudeService
from .pipeline import Pipeline
from .resume import ensure_resume


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    missing = [name for name, value in (
        ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
        ("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token),
        ("ALLOWED_TELEGRAM_USER_ID", settings.allowed_telegram_user_id),
    ) if not value]
    if missing:
        sys.exit(f"Missing required settings in .env: {', '.join(missing)}")

    db = Database(settings.db_path)
    db.save_prefs(db.get_prefs())  # persist defaults (and any newly added fields) on start
    ensure_resume(db, settings.resume_path)

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as http:
        collectors = [
            LinkedInPublicCollector(http, max_pages=settings.linkedin_max_pages,
                                    max_jobs=settings.linkedin_max_jobs,
                                    delay=(settings.linkedin_min_delay, settings.linkedin_max_delay)),
            ArbeitnowCollector(http),
            BundesagenturCollector(http),
        ]
        llm = ClaudeService(settings.anthropic_api_key, settings.haiku_model, settings.sonnet_model)
        pipeline = Pipeline(db, llm, collectors, max_description_chars=settings.max_description_chars,
                            max_evaluations=settings.max_evaluations_per_scan)
        await run_bot(settings, db, pipeline)


if __name__ == "__main__":
    asyncio.run(main())
