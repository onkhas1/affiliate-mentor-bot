from __future__ import annotations

import asyncio
import html
import random
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardRemove,
)

from src.config import Settings
from src.curriculum import (
    LESSONS,
    MODULES,
    SIMULATOR_CASES,
    get_lesson,
    get_next_lesson_id,
    render_progress_bar,
)
from src.db import Database, normalize_channel
from src.knowledge import CASE_EXAMPLES, GLOSSARY, search_term
from src.mentor import ask_mentor, format_mentor_html, start_interview_prompt
from src.scraper import RawPost, fetch_channel_posts
from src.summarizer import is_obvious_ad, summarize_posts_batch


def dashboard_text(db: Database, chat_id: int) -> str:
    completed = db.get_completed_lessons(chat_id)
    done = len(completed)
    total = len(LESSONS)
    bar = render_progress_bar(done, total, width=14)
    return (
        "<b>AFFILIATE MENTOR // BASE</b>\n\n"
        f"Прогресс курса: <b>{done}/{total}</b>\n"
        f"<code>{bar}</code>\n\n"
        "<blockquote>Напиши любой вопрос прямо в чат — ИИ-ментор разберёт связку, "
        "посчитает метрики или подготовит к собесу в команду.</blockquote>"
    )


def dashboard_keyboard(db: Database, chat_id: int) -> InlineKeyboardMarkup:
    completed = db.get_completed_lessons(chat_id)
    next_id = get_next_lesson_id(completed)
    label = f"Курс · Урок {next_id}/{len(LESSONS)}" if len(completed) < len(LESSONS) else "Курс пройден · Повторить"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"lesson:{next_id}")],
            [
                InlineKeyboardButton(text="Модули курса", callback_data="modules"),
                InlineKeyboardButton(text="Симулятор", callback_data="sim_rand"),
            ],
            [
                InlineKeyboardButton(text="Собес с тимлидом", callback_data="interview"),
                InlineKeyboardButton(text="Дайджест", callback_data="digest"),
            ],
            [
                InlineKeyboardButton(text="Словарь и связки", callback_data="ref"),
                InlineKeyboardButton(text="Избранное", callback_data="favs"),
            ],
            [InlineKeyboardButton(text="Каналы и настройки", callback_data="settings")],
        ]
    )


def back_menu_keyboard(*extra_rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    rows = list(extra_rows)
    rows.append([InlineKeyboardButton(text="← Меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def safe_edit(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    disable_web_page_preview: bool = True,
) -> None:
    try:
        await message.edit_text(
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        await message.answer(
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )


def format_post_html(post: dict[str, Any]) -> str:
    vertical = html.escape(str(post.get("vertical", "Общее")))
    category = html.escape(str(post.get("category", "новость")))
    channel = html.escape(str(post.get("channel", "")))
    title = html.escape(str(post.get("title", "Без заголовка")))
    summary = html.escape(str(post.get("summary", "")))
    takeaway = html.escape(str(post.get("takeaway", "")))

    return (
        f"<code>[{vertical} · {category}]</code> @{channel}\n"
        f"<b>{title}</b>\n\n"
        f"{summary}\n\n"
        f"<blockquote><b>Вывод:</b> {takeaway}</blockquote>"
    )


def post_inline_keyboard(post: dict[str, Any]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Оригинал", url=str(post["url"])),
                InlineKeyboardButton(text="В базу", callback_data=f"fav:{post['id']}"),
            ]
        ]
    )


async def refresh_shared_posts(db: Database, settings: Settings, per_channel: int = 4) -> str | None:
    channels = db.list_channels()
    if not channels:
        return None

    scraped_groups = await asyncio.gather(
        *(fetch_channel_posts(ch, limit=per_channel) for ch in channels),
        return_exceptions=True,
    )

    unseen: list[RawPost] = []
    for group in scraped_groups:
        if isinstance(group, Exception):
            continue
        for raw in group:
            if not db.post_exists(raw.channel, raw.post_id):
                unseen.append(raw)

    if not unseen:
        return None

    to_summarize: list[RawPost] = []
    for raw in unseen:
        if is_obvious_ad(raw.text):
            db.save_post(
                channel=raw.channel,
                post_id=raw.post_id,
                url=raw.url,
                raw_text=raw.text,
                published_at=raw.published_at,
                is_useful=False,
                category="новость",
                vertical="Общее",
                title="Реклама / вакансия",
                summary="",
                takeaway="",
            )
        else:
            to_summarize.append(raw)

    if not to_summarize:
        return None

    summaries = await summarize_posts_batch(to_summarize, settings, batch_size=5)
    warning: str | None = None

    for raw in to_summarize:
        key = f"{raw.channel}:{raw.post_id}"
        item = summaries[key]
        if item.used_fallback and item.error and warning is None:
            warning = item.error
        db.save_post(
            channel=raw.channel,
            post_id=raw.post_id,
            url=raw.url,
            raw_text=raw.text,
            published_at=raw.published_at,
            is_useful=item.is_useful,
            category=item.category,
            vertical=item.vertical,
            title=item.title,
            summary=item.summary,
            takeaway=item.takeaway,
        )

    return warning


async def run_digest_cycle(
    db: Database,
    settings: Settings,
    chat_id: int,
    max_send: int = 6,
) -> tuple[list[dict[str, Any]], str | None]:
    warning = await refresh_shared_posts(db, settings, per_channel=4)
    unsent = db.get_unsent_useful_posts_for_user(chat_id, limit=max_send)
    return unsent, warning


def build_router(db: Database, settings: Settings) -> Router:
    router = Router()

    def _register_user(message: Message) -> int | None:
        if not message.chat:
            return None
        username = message.from_user.username if message.from_user and message.from_user.username else ""
        first_name = message.from_user.first_name if message.from_user and message.from_user.first_name else ""
        db.upsert_user(message.chat.id, username=username, first_name=first_name)
        return message.chat.id

    async def send_digest_to_chat(chat_id: int, bot: Any) -> None:
        await bot.send_message(chat_id, "⏳ Собираю свежие посты из каналов...")
        posts, warning = await run_digest_cycle(db, settings, chat_id, max_send=6)
        if not posts:
            msg = "Новых полезных постов пока нет — всё актуальное ты уже видел."
            if warning:
                msg += f"\n\nПримечание: {html.escape(warning)}"
            await bot.send_message(chat_id, msg, reply_markup=back_menu_keyboard())
            return

        sent_ids: list[int] = []
        for post in posts:
            await bot.send_message(
                chat_id,
                format_post_html(post),
                reply_markup=post_inline_keyboard(post),
                disable_web_page_preview=True,
            )
            sent_ids.append(int(post["id"]))
        db.mark_posts_sent_for_user(chat_id, sent_ids)

        footer = "Дайджест доставлен."
        if warning:
            footer += f" Часть постов без ИИ ({html.escape(warning)})."
        await bot.send_message(chat_id, footer, reply_markup=back_menu_keyboard())

    # --- Commands ---

    @router.message(Command("start"))
    async def cmd_start(message: Message) -> None:
        chat_id = _register_user(message)
        if chat_id is None:
            return
        # Remove legacy bottom reply keyboard cleanly
        rm_msg = await message.answer("Инициализация...", reply_markup=ReplyKeyboardRemove())
        try:
            await rm_msg.delete()
        except Exception:
            pass

        completed = db.get_completed_lessons(chat_id)
        next_id = get_next_lesson_id(completed)
        done = len(completed)
        cta_label = (
            f"Начать обучение · Урок 1/{len(LESSONS)}"
            if done == 0
            else f"Продолжить обучение · Урок {next_id}/{len(LESSONS)}"
        )
        welcome_text = (
            "<b>Привет! Это твой личный ментор по арбитражу трафика.</b>\n\n"
            "Здесь нет воды и скучных лекций — всё устроено так, чтобы ты реально научился лить в плюс:\n\n"
            "• <b>14 коротких уроков</b> — по 5 минут в день с проверкой после каждого шага.\n"
            "• <b>Симулятор байера и собес с тимлидом</b> — чтобы набить руку на реальных цифрах.\n"
            "• <b>Живой ИИ-ментор в этом чате</b> — пиши любой вопрос обычным текстом, разберём вместе.\n"
            "• <b>Дайджест каналов</b> — свежие кейсы и связки без рекламы.\n\n"
            f"Твой прогресс: <b>{done}/{len(LESSONS)}</b>\n"
            "Жми кнопку ниже, чтобы стартовать с первого урока, или открой главное меню."
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=cta_label, callback_data=f"lesson:{next_id}")],
                [InlineKeyboardButton(text="Открыть главное меню", callback_data="menu")],
            ]
        )
        await message.answer(welcome_text, reply_markup=kb)

    @router.message(Command("menu"))
    async def cmd_menu(message: Message) -> None:
        chat_id = _register_user(message)
        if chat_id is None:
            return
        await message.answer(
            dashboard_text(db, chat_id),
            reply_markup=dashboard_keyboard(db, chat_id),
        )

    @router.message(Command("learn"))
    async def cmd_learn(message: Message) -> None:
        chat_id = _register_user(message)
        if chat_id is None:
            return
        next_id = get_next_lesson_id(db.get_completed_lessons(chat_id))
        await _send_lesson_message(message, db, chat_id, next_id, edit=False)

    @router.message(Command("digest"))
    async def cmd_digest(message: Message) -> None:
        chat_id = _register_user(message)
        if chat_id is not None and message.bot:
            await send_digest_to_chat(chat_id, message.bot)

    @router.message(Command("reset"))
    async def cmd_reset(message: Message) -> None:
        if message.chat:
            db.clear_mentor_history(message.chat.id)
        await message.answer(
            "Контекст диалога с ментором очищен. Можешь задать новый вопрос в чат.",
            reply_markup=back_menu_keyboard(),
        )

    @router.message(Command("term"))
    async def cmd_term(message: Message, command: CommandObject) -> None:
        query = (command.args or "").strip()
        if not query:
            await message.answer(
                "Напиши термин после команды, например: <code>/term epc</code>",
                reply_markup=back_menu_keyboard(),
            )
            return
        results = search_term(query)
        if not results:
            await message.answer(
                f"По запросу «{html.escape(query)}» ничего не нашёл. Можешь спросить меня прямо в чате без команды.",
                reply_markup=back_menu_keyboard(),
            )
            return
        lines = []
        for item in results[:4]:
            lines.append(
                f"<b>{html.escape(item['term'])}</b> <code>{html.escape(item['section'])}</code>\n"
                f"{html.escape(item['short'])}\n"
                f"<blockquote>Пример: {html.escape(item['example'])}</blockquote>"
            )
        await message.answer("\n\n".join(lines), reply_markup=back_menu_keyboard())

    @router.message(Command("add"))
    async def cmd_add(message: Message, command: CommandObject) -> None:
        norm = normalize_channel(command.args or "")
        if not norm:
            await message.answer("Формат: <code>/add @channel</code>", reply_markup=back_menu_keyboard())
            return
        added = db.add_channel(norm)
        await message.answer(
            f"Канал @{html.escape(norm)} добавлен." if added else f"Канал @{html.escape(norm)} уже в списке.",
            reply_markup=back_menu_keyboard(),
        )

    @router.message(Command("remove"))
    async def cmd_remove(message: Message, command: CommandObject) -> None:
        norm = normalize_channel(command.args or "")
        if not norm:
            await message.answer("Формат: <code>/remove @channel</code>", reply_markup=back_menu_keyboard())
            return
        removed = db.remove_channel(norm)
        await message.answer(
            f"Канал @{html.escape(norm)} удалён." if removed else f"Канал @{html.escape(norm)} не найден.",
            reply_markup=back_menu_keyboard(),
        )

    @router.message(Command("mute"))
    async def cmd_mute(message: Message) -> None:
        if message.chat:
            db.set_user_digest_enabled(message.chat.id, False)
        await message.answer("Автодайджест поставлен на паузу.", reply_markup=back_menu_keyboard())

    @router.message(Command("unmute"))
    async def cmd_unmute(message: Message) -> None:
        if message.chat:
            db.set_user_digest_enabled(message.chat.id, True)
        await message.answer("Автодайджест снова включён.", reply_markup=back_menu_keyboard())

    # --- Dashboard & Navigation Callbacks ---

    @router.callback_query(F.data == "menu")
    async def cb_menu(callback: CallbackQuery) -> None:
        if callback.message:
            await safe_edit(
                callback.message,
                dashboard_text(db, callback.message.chat.id),
                dashboard_keyboard(db, callback.message.chat.id),
            )
        await callback.answer()

    @router.callback_query(F.data == "modules")
    async def cb_modules(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        completed = db.get_completed_lessons(callback.message.chat.id)
        lines = ["<b>ПРОГРАММА КУРСА // 14 УРОКОВ</b>\n"]
        buttons: list[list[InlineKeyboardButton]] = []
        for mod in MODULES:
            lesson_ids: list[int] = list(mod["lessons"])  # type: ignore[arg-type]
            done_in_mod = sum(1 for lid in lesson_ids if lid in completed)
            lines.append(f"<b>Модуль {int(mod['idx']) + 1}.</b> {html.escape(str(mod['title']))} ({done_in_mod}/{len(lesson_ids)})")
            buttons.append([
                InlineKeyboardButton(
                    text=f"Модуль {int(mod['idx']) + 1} · {mod['title']} ({done_in_mod}/{len(lesson_ids)})",
                    callback_data=f"mod:{mod['idx']}",
                )
            ])
        await safe_edit(callback.message, "\n".join(lines), back_menu_keyboard(*buttons))
        await callback.answer()

    @router.callback_query(F.data.startswith("mod:"))
    async def cb_module_detail(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        mod_idx = int(str(callback.data).split(":", 1)[1])
        mod = MODULES[mod_idx]
        completed = db.get_completed_lessons(callback.message.chat.id)
        lesson_ids: list[int] = list(mod["lessons"])  # type: ignore[arg-type]
        buttons: list[list[InlineKeyboardButton]] = []
        for lid in lesson_ids:
            lesson = get_lesson(lid)
            if not lesson:
                continue
            mark = "✓" if lid in completed else "•"
            buttons.append([
                InlineKeyboardButton(
                    text=f"{mark} Урок {lid}. {lesson['title']}",
                    callback_data=f"lesson:{lid}",
                )
            ])
        buttons.append([InlineKeyboardButton(text="← К модулям", callback_data="modules")])
        await safe_edit(
            callback.message,
            f"<b>Модуль {mod_idx + 1} // {html.escape(str(mod['title']))}</b>\nВыбери урок:",
            back_menu_keyboard(*buttons),
        )
        await callback.answer()

    async def _send_lesson_message(
        message: Message,
        database: Database,
        chat_id: int,
        lesson_id: int,
        edit: bool = True,
    ) -> None:
        lesson = get_lesson(lesson_id)
        if not lesson:
            return
        database.set_current_lesson(chat_id, lesson_id)
        completed = database.get_completed_lessons(chat_id)
        status = "Пройден ✓" if lesson_id in completed else "В процессе"
        text = (
            f"<code>УРОК {lesson_id}/{len(LESSONS)} · {status}</code>\n"
            f"<b>{html.escape(str(lesson['title']))}</b>\n\n"
            f"{lesson['body']}\n\n"
            f"<blockquote><b>На заметку:</b> {html.escape(str(lesson['practice']))}\n\n"
            "Прочитал? Жми «Пройти проверку →» ниже. Если есть вопрос по уроку — просто напиши в чат.</blockquote>"
        )
        kb = back_menu_keyboard(
            [InlineKeyboardButton(text="Пройти проверку →", callback_data=f"lcheck:{lesson_id}")],
            [InlineKeyboardButton(text="← К модулям", callback_data="modules")],
        )
        if edit:
            await safe_edit(message, text, kb)
        else:
            await message.answer(text, reply_markup=kb)

    @router.callback_query(F.data.startswith("lesson:"))
    async def cb_lesson(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        lesson_id = int(str(callback.data).split(":", 1)[1])
        await _send_lesson_message(callback.message, db, callback.message.chat.id, lesson_id, edit=True)
        await callback.answer()

    @router.callback_query(F.data.startswith("lcheck:"))
    async def cb_lesson_check(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        lesson_id = int(str(callback.data).split(":", 1)[1])
        lesson = get_lesson(lesson_id)
        if not lesson:
            await callback.answer("Урок не найден")
            return
        options: list[str] = list(lesson["check_options"])  # type: ignore[arg-type]
        buttons = [
            [InlineKeyboardButton(text=opt, callback_data=f"lans:{lesson_id}:{idx}")]
            for idx, opt in enumerate(options)
        ]
        buttons.append([InlineKeyboardButton(text="← К уроку", callback_data=f"lesson:{lesson_id}")])
        text = (
            f"<code>ПРОВЕРКА · УРОК {lesson_id}</code>\n\n"
            f"<b>{html.escape(str(lesson['check_q']))}</b>"
        )
        await safe_edit(callback.message, text, back_menu_keyboard(*buttons))
        await callback.answer()

    @router.callback_query(F.data.startswith("lans:"))
    async def cb_lesson_answer(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        _, lid_s, opt_s = str(callback.data).split(":")
        lesson_id, opt_idx = int(lid_s), int(opt_s)
        lesson = get_lesson(lesson_id)
        if not lesson:
            return
        is_right = opt_idx == int(lesson["check_correct"])  # type: ignore[arg-type]
        if is_right:
            db.complete_lesson(callback.message.chat.id, lesson_id)
            header = "✅ <b>Верно. Урок засчитан.</b>"
            next_id = lesson_id + 1 if lesson_id < len(LESSONS) else None
            nav_row = (
                [InlineKeyboardButton(text=f"Следующий урок ({next_id}/{len(LESSONS)}) →", callback_data=f"lesson:{next_id}")]
                if next_id
                else [InlineKeyboardButton(text="В симулятор →", callback_data="sim_rand")]
            )
        else:
            header = "❌ <b>Неверно. Попробуй ещё раз.</b>"
            nav_row = [InlineKeyboardButton(text="Повторить проверку", callback_data=f"lcheck:{lesson_id}")]

        text = f"{header}\n\n{html.escape(str(lesson['check_explain']))}"
        await safe_edit(callback.message, text, back_menu_keyboard(nav_row))
        await callback.answer()

    # --- Buyer Simulator ---

    @router.callback_query(F.data == "sim_rand")
    async def cb_sim_random(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        case = random.choice(SIMULATOR_CASES)
        options: list[str] = list(case["options"])  # type: ignore[arg-type]
        buttons = [
            [InlineKeyboardButton(text=opt, callback_data=f"simans:{case['id']}:{idx}")]
            for idx, opt in enumerate(options)
        ]
        text = (
            f"<code>СИМУЛЯТОР БАЙЕРА // КЕЙС #{case['id']}</code>\n"
            f"<b>{html.escape(str(case['title']))}</b>\n\n"
            f"{html.escape(str(case['scenario']))}\n\n"
            "<b>Твоё решение?</b>"
        )
        await safe_edit(callback.message, text, back_menu_keyboard(*buttons))
        await callback.answer()

    @router.callback_query(F.data.startswith("simans:"))
    async def cb_sim_answer(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        _, cid_s, opt_s = str(callback.data).split(":")
        cid, opt_idx = int(cid_s), int(opt_s)
        case = next((c for c in SIMULATOR_CASES if int(c["id"]) == cid), None)  # type: ignore[arg-type]
        if not case:
            return
        is_right = opt_idx == int(case["correct"])  # type: ignore[arg-type]
        header = "✅ <b>Грамотное решение.</b>" if is_right else "❌ <b>Так ты сольёшь бюджет.</b>"
        text = f"{header}\n\n{html.escape(str(case['explain']))}"
        await safe_edit(
            callback.message,
            text,
            back_menu_keyboard([InlineKeyboardButton(text="Следующий кейс →", callback_data="sim_rand")]),
        )
        await callback.answer()

    # --- Team Lead Mock Interview ---

    @router.callback_query(F.data == "interview")
    async def cb_interview(callback: CallbackQuery) -> None:
        if not callback.message or not callback.message.bot:
            return
        await callback.answer("Запускаю собеседование...")
        db.set_current_lesson(callback.message.chat.id, 0)
        await callback.message.bot.send_chat_action(callback.message.chat.id, "typing")
        reply = await start_interview_prompt(callback.message.chat.id, db, settings)
        formatted = format_mentor_html(reply)
        text = (
            f"<code>СОБЕСЕДОВАНИЕ // TEAM LEAD</code>\n\n{formatted}\n\n"
            "<i>Отвечай обычным сообщением в чат. Сбросить диалог: /reset</i>"
        )
        try:
            await callback.message.answer(text, reply_markup=back_menu_keyboard())
        except TelegramBadRequest:
            await callback.message.answer(html.escape(reply), reply_markup=back_menu_keyboard())

    # --- Digest, Reference, Favorites, Settings ---

    @router.callback_query(F.data == "digest")
    async def cb_digest(callback: CallbackQuery) -> None:
        await callback.answer()
        if callback.message and callback.message.bot:
            await send_digest_to_chat(callback.message.chat.id, callback.message.bot)

    @router.callback_query(F.data == "ref")
    async def cb_reference(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        buttons: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton(text=f"Словарь · {sec}", callback_data=f"gloss:{sec}")]
            for sec in GLOSSARY.keys()
        ]
        buttons.append([
            InlineKeyboardButton(text="Воронка: Dating", callback_data="case:dating"),
            InlineKeyboardButton(text="iGaming", callback_data="case:igaming"),
            InlineKeyboardButton(text="Nutra", callback_data="case:nutra"),
        ])
        await safe_edit(
            callback.message,
            "<b>БАЗА ЗНАНИЙ // СЛОВАРЬ И ВОРОНКИ</b>\n\nВыбери раздел (или ищи напрямую: <code>/term epc</code>):",
            back_menu_keyboard(*buttons),
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("gloss:"))
    async def cb_glossary_section(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        section = str(callback.data).split(":", 1)[1]
        items = GLOSSARY.get(section, [])
        if not items:
            await callback.answer("Раздел не найден")
            return
        chunks = [f"<b>СЛОВАРЬ // {html.escape(section.upper())}</b>\n"]
        for item in items:
            chunks.append(
                f"<b>{html.escape(item['term'])}</b>\n"
                f"{html.escape(item['short'])}\n"
                f"<i>Пример:</i> {html.escape(item['example'])}"
            )
        await safe_edit(
            callback.message,
            "\n\n".join(chunks),
            back_menu_keyboard([InlineKeyboardButton(text="← К базе знаний", callback_data="ref")]),
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("case:"))
    async def cb_case_detail(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        key = str(callback.data).split(":", 1)[1]
        case = CASE_EXAMPLES.get(key)
        if not case:
            await callback.answer("Кейс не найден")
            return
        text = (
            f"<b>ВОРОНКА // {html.escape(case['title'])}</b>\n\n"
            f"{html.escape(case['funnel'])}\n\n"
            f"<blockquote>{html.escape(case['math'])}</blockquote>"
        )
        await safe_edit(
            callback.message,
            text,
            back_menu_keyboard([InlineKeyboardButton(text="← К базе знаний", callback_data="ref")]),
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("fav:"))
    async def cb_favorite(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        post_id = int(str(callback.data).split(":", 1)[1])
        post = db.get_post_by_id(post_id)
        if not post:
            await callback.answer("Пост не найден")
            return
        added = db.add_user_favorite(callback.message.chat.id, post_id)
        await callback.answer("Сохранено в избранное" if added else "Уже в избранном")

    @router.callback_query(F.data == "favs")
    async def cb_favorites(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        favs = db.get_user_favorites(callback.message.chat.id, limit=15)
        if not favs:
            text = "<b>ИЗБРАННОЕ</b>\n\nПока пусто. Нажимай «В базу» под полезными постами из дайджеста."
        else:
            lines = ["<b>ИЗБРАННОЕ</b>\n"]
            for f_post in favs:
                lines.append(
                    f"• <code>[{html.escape(f_post['vertical'])}]</code> "
                    f"<a href=\"{html.escape(f_post['url'])}\">{html.escape(f_post['title'])}</a>"
                )
            text = "\n".join(lines)
        await safe_edit(callback.message, text, back_menu_keyboard())
        await callback.answer()

    @router.callback_query(F.data == "settings")
    async def cb_settings(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        chat_id = callback.message.chat.id
        channels = db.list_channels()
        enabled = db.get_user_digest_enabled(chat_id)
        ch_list = "\n".join(f"• @{html.escape(c)}" for c in channels) if channels else "Список пуст."
        toggle_label = "Поставить автодайджест на паузу" if enabled else "Включить автодайджест"
        text = (
            "<b>КАНАЛЫ И НАСТРОЙКИ</b>\n\n"
            f"Автодайджест ({settings.digest_hour:02d}:{settings.digest_minute:02d}): "
            f"<b>{'включён' if enabled else 'на паузе'}</b>\n\n"
            f"<b>Каналы:</b>\n{ch_list}\n\n"
            "Добавить: <code>/add @channel</code>\nУбрать: <code>/remove @channel</code>\n"
            "Сбросить память ментора: /reset"
        )
        await safe_edit(
            callback.message,
            text,
            back_menu_keyboard([InlineKeyboardButton(text=toggle_label, callback_data="toggle_digest")]),
        )
        await callback.answer()

    @router.callback_query(F.data == "toggle_digest")
    async def cb_toggle_digest(callback: CallbackQuery) -> None:
        if not callback.message:
            return
        chat_id = callback.message.chat.id
        current = db.get_user_digest_enabled(chat_id)
        db.set_user_digest_enabled(chat_id, not current)
        await cb_settings(callback)

    # --- Live AI Mentor for any plain text ---

    @router.message(F.text & ~F.text.startswith("/"))
    async def handle_mentor_text(message: Message) -> None:
        chat_id = _register_user(message)
        if chat_id is None or not message.text or not message.bot:
            return
        await message.bot.send_chat_action(chat_id, "typing")
        cur_lesson_id = db.get_current_lesson(chat_id)
        cur_lesson = get_lesson(cur_lesson_id) if cur_lesson_id > 0 else None
        reply = await ask_mentor(chat_id, message.text, db, settings, current_lesson=cur_lesson)
        formatted = format_mentor_html(reply)

        extra_rows: list[list[InlineKeyboardButton]] = []
        if cur_lesson is not None and cur_lesson_id not in db.get_completed_lessons(chat_id):
            extra_rows.append([
                InlineKeyboardButton(
                    text=f"Пройти проверку урока {cur_lesson_id} →",
                    callback_data=f"lcheck:{cur_lesson_id}",
                )
            ])
        kb = back_menu_keyboard(*extra_rows)

        try:
            await message.answer(formatted, reply_markup=kb)
        except TelegramBadRequest:
            await message.answer(html.escape(reply), reply_markup=kb)

    return router
