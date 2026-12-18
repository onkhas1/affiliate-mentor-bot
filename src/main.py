from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from src.bot import build_router, format_post_html, post_inline_keyboard, refresh_shared_posts
from src.config import DEFAULT_CHANNELS, load_settings
from src.db import Database


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("affiliate-digest-bot")


async def _health_handler(_request: web.Request) -> web.Response:
    return web.Response(text="ok")


async def start_health_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", _health_handler)
    app.router.add_get("/health", _health_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("Health server listening on 0.0.0.0:%s", port)
    return runner


async def scheduled_digest(bot: Bot, db: Database, settings) -> None:
    users = db.list_active_users()
    if not users:
        logger.info("Skipping scheduled digest: no active users yet")
        return

    warning = await refresh_shared_posts(db, settings, per_channel=4)
    for chat_id in users:
        posts = db.get_unsent_useful_posts_for_user(chat_id, limit=6)
        if not posts:
            continue
        sent_ids: list[int] = []
        for post in posts:
            try:
                await bot.send_message(
                    chat_id,
                    format_post_html(post),
                    reply_markup=post_inline_keyboard(post),
                    disable_web_page_preview=True,
                )
                sent_ids.append(int(post["id"]))
            except Exception as exc:
                logger.warning("Failed sending digest to chat_id=%s: %s", chat_id, exc)
                break
        if sent_ids:
            db.mark_posts_sent_for_user(chat_id, sent_ids)
        if warning and sent_ids:
            try:
                await bot.send_message(chat_id, f"⚠️ Часть постов собрана без ИИ ({warning}).")
            except Exception:
                pass


async def main() -> None:
    project_root = Path(__file__).resolve().parent.parent
    settings = load_settings(project_root / ".env")
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing in .env")

    db = Database(project_root / settings.db_path)
    db.init_db()
    db.seed_default_channels(DEFAULT_CHANNELS)

    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    await bot.set_my_commands(
        [
            BotCommand(command="menu", description="Главный экран"),
            BotCommand(command="learn", description="Продолжить курс"),
            BotCommand(command="digest", description="Свежий дайджест"),
            BotCommand(command="term", description="Найти термин (/term epc)"),
            BotCommand(command="reset", description="Сбросить диалог с ментором"),
        ]
    )

    dp = Dispatcher()
    dp.include_router(build_router(db, settings))

    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    scheduler.add_job(
        scheduled_digest,
        CronTrigger(hour=settings.digest_hour, minute=settings.digest_minute, timezone=settings.timezone),
        args=[bot, db, settings],
        id="daily_digest",
        replace_existing=True,
    )
    scheduler.start()
    health_runner = await start_health_server()
    logger.info("Affiliate Mentor Bot started (timezone=%s)", settings.timezone)

    try:
        await dp.start_polling(bot)
    finally:
        await health_runner.cleanup()
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
