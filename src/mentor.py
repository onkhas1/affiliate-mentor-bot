from __future__ import annotations

import asyncio
import html
import re
import httpx

from src.config import Settings
from src.db import Database


MENTOR_SYSTEM_PROMPT = (
    "Ты — опытный Team Lead медиабаинга и перформанс-маркетинга. Обучаешь пользователя арбитражу трафика "
    "на русском языке, на «ты», чётко, по делу, без воды.\n\n"
    "КРИТИЧЕСКИ ВАЖНО ПО ФОРМАТУ:\n"
    "- НИКОГДА не используй Markdown-таблицы (никаких `|---|` и палок `|`).\n"
    "- НИКОГДА не используй заголовки с решётками (`###`, `##`, `#`).\n"
    "- Пиши короткими абзацами с воздухом, списки оформляй через `• `, ключевые слова и цифры выделяй `**жирным**`.\n"
    "- Отвечай компактно (5–10 строк), сразу с формулами (CTR, CPC, CR, EPC, ROI, Reg2Dep) и 1–2 конкретными шагами.\n"
    "- Напоминай про безопасность: гемблу на РФ не льём (только бурж), в РФ соблюдаем закон о рекламе."
)


def format_mentor_html(text: str) -> str:
    """Convert LLM Markdown output into clean, readable Telegram HTML."""
    cleaned_lines: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        # Drop Markdown table separator rows like |---|---|
        if re.match(r"^\|?[\s:\-|]+\|[\s:\-|]*$", stripped) and "-" in stripped:
            continue
        # Convert table rows "| a | b |" into neat bullet lines "a · b"
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [c.strip() for c in stripped.strip("|").split("|") if c.strip()]
            if cells:
                cleaned_lines.append("• " + " · ".join(cells))
            continue
        # Convert ### Heading -> **Heading**
        heading_match = re.match(r"^#{1,6}\s+(.+)$", stripped)
        if heading_match:
            cleaned_lines.append(f"**{heading_match.group(1).strip()}**")
            continue
        # Convert "- item" or "* item" -> "• item"
        bullet_match = re.match(r"^[-*]\s+(.+)$", stripped)
        if bullet_match:
            cleaned_lines.append(f"• {bullet_match.group(1)}")
            continue
        cleaned_lines.append(raw_line)

    joined = "\n".join(cleaned_lines)
    escaped = html.escape(joined)
    # Convert `code`
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    # Convert **bold**
    escaped = re.sub(r"\*\*([^\*\n]+?)\*\*", r"<b>\1</b>", escaped)
    # Strip any stray single * or ** left over
    escaped = escaped.replace("**", "")
    # Collapse excessive blank lines
    escaped = re.sub(r"\n{3,}", "\n\n", escaped).strip()
    return escaped


async def _call_mentor_llm(messages: list[dict[str, str]], settings: Settings) -> str:
    if not settings.llm_api_key:
        return "ИИ-ментор временно недоступен: не задан LLM_API_KEY."

    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }

    async def _post(model: str) -> httpx.Response:
        async with httpx.AsyncClient(timeout=30.0) as client:
            return await client.post(
                f"{settings.llm_base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "temperature": 0.4,
                    "max_tokens": 700,
                    "messages": messages,
                },
            )

    resp = await _post(settings.llm_model)
    if resp.status_code == 429:
        retry_after = min(float(resp.headers.get("Retry-After", "3")), 6.0)
        await asyncio.sleep(retry_after)
        fallback_model = (
            "openai/gpt-oss-20b"
            if settings.llm_model == "openai/gpt-oss-120b"
            else settings.llm_model
        )
        resp = await _post(fallback_model)

    if resp.status_code != 200:
        return f"Не удалось получить ответ от ИИ (HTTP {resp.status_code}). Попробуй повторить запрос через пару секунд."

    data = resp.json()
    return str(data["choices"][0]["message"]["content"]).strip()


async def ask_mentor(
    chat_id: int,
    user_text: str,
    db: Database,
    settings: Settings,
    current_lesson: dict[str, object] | None = None,
) -> str:
    """Send user question to live AI mentor with conversation memory and optional lesson context."""
    system_prompt = MENTOR_SYSTEM_PROMPT
    if current_lesson is not None:
        system_prompt += (
            f"\n\nКонтекст: ученик сейчас читает Урок {current_lesson['id']} («{current_lesson['title']}»). "
            "Если он отвечает на заметку/практику урока или уточняет тему урока — коротко оцени его выбор, "
            "подскажи 1 следующий шаг и напомни нажать кнопку «Пройти проверку →»."
        )

    history = db.get_mentor_history(chat_id, limit=6)
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    reply = await _call_mentor_llm(messages, settings)
    db.add_mentor_message(chat_id, "user", user_text)
    db.add_mentor_message(chat_id, "assistant", reply)
    return reply


async def start_interview_prompt(chat_id: int, db: Database, settings: Settings) -> str:
    """Reset mentor memory and start a 5-question Team Lead mock interview."""
    db.clear_mentor_history(chat_id)
    starter = (
        "Проведи со мной жёсткое, но справедливое собеседование на позицию Junior Media Buyer / Помощника байера в арбитражную команду. "
        "Всего 5 вопросов, задавай строго ПО ОДНОМУ вопросу за раз, жди мой ответ, кратко оценивай его и задавай следующий. "
        "Начни прямо сейчас с Вопроса 1."
    )
    return await ask_mentor(chat_id, starter, db, settings)
