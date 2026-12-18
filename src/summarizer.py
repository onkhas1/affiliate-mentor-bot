from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import re
import httpx

from src.config import Settings
from src.scraper import RawPost


AD_MARKERS = (
    "erid:",
    "#реклама",
    "на правах рекламы",
    "ищем байера",
    "ищем медиабайера",
    "открыта вакансия",
    "вакансия",
    "регистрируйся по ссылке",
)

USEFUL_MARKERS = (
    "кейс",
    "связк",
    "roi",
    "cpl",
    "cpa",
    "убт",
    "tiktok",
    "shorts",
    "reels",
    "pwa",
    "tma",
    "трекер",
    "keitaro",
    "креатив",
    "преленд",
    "прокладк",
    "залив",
    "гембл",
    "дейтинг",
    "нутра",
    "арбитраж",
    "гео",
    "конверс",
)


@dataclass(frozen=True)
class DigestItem:
    """Processed post classification and summary."""

    is_useful: bool
    category: str
    vertical: str
    title: str
    summary: str
    takeaway: str
    used_fallback: bool = False
    error: str | None = None


def is_obvious_ad(text: str) -> bool:
    """Detect obvious ads or job postings before spending LLM tokens."""
    text_lower = text.lower()
    return any(marker in text_lower for marker in AD_MARKERS)


def parse_llm_json(content: str) -> dict:
    """Parse single JSON object from LLM response, stripping markdown fences."""
    cleaned = content.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def parse_llm_json_list(content: str) -> list[dict]:
    """Parse JSON array (or {'items': [...]}) from LLM batch response."""
    cleaned = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\[{].*?[\]}])\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        arr_start = cleaned.find("[")
        arr_end = cleaned.rfind("]")
        obj_start = cleaned.find("{")
        obj_end = cleaned.rfind("}")
        if arr_start != -1 and arr_end > arr_start and (obj_start == -1 or arr_start < obj_start):
            cleaned = cleaned[arr_start : arr_end + 1]
        elif obj_start != -1 and obj_end > obj_start:
            cleaned = cleaned[obj_start : obj_end + 1]

    parsed = json.loads(cleaned)
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        for key in ("items", "posts", "results", "data"):
            val = parsed.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    raise ValueError("Expected JSON array from LLM batch response")


def _detect_vertical(text_lower: str) -> str:
    if any(w in text_lower for w in ("гембл", "казино", "igaming", "беттинг", "слот", "pwa", "депозит", "ftd")):
        return "iGaming"
    if any(w in text_lower for w in ("дейтинг", "dating", "знакомств", "адалт", "onlyfans", "cpl")):
        return "Dating"
    if any(w in text_lower for w in ("нутра", "nutra", "похуд", "бад", "сустав", "аппрув", "товарк")):
        return "Nutra"
    return "Общее"


def _detect_category(text_lower: str) -> str:
    if "кейс" in text_lower or ("roi" in text_lower and ("спенд" in text_lower or "профит" in text_lower)):
        return "кейс"
    if "убт" in text_lower or "tiktok" in text_lower or "reels" in text_lower or "shorts" in text_lower:
        return "убт"
    if "связк" in text_lower or "воронка" in text_lower or "преленд" in text_lower:
        return "связка"
    if any(w in text_lower for w in ("сервис", "трекер", "антик", "прокси", "нейросет", "инструмент")):
        return "инструмент"
    return "новость"


def heuristic_summarize(post: RawPost, error: str | None = None) -> DigestItem:
    """Keyword-based fallback when LLM API is unavailable or rate-limited."""
    text_lower = post.text.lower()
    is_ad = is_obvious_ad(post.text)
    has_signal = any(marker in text_lower for marker in USEFUL_MARKERS)
    is_useful = (not is_ad) and (has_signal or len(post.text) >= 180)

    first_line = post.text.splitlines()[0].strip() if post.text.splitlines() else "Пост из канала"
    title = first_line[:90] + ("..." if len(first_line) > 90 else "")
    summary = post.text[:280].strip() + ("..." if len(post.text) > 280 else "")

    vertical = _detect_vertical(text_lower)
    category = _detect_category(text_lower)
    takeaway = "Открой оригинал, если интересна эта вертикаль — разбор собран без ИИ-фильтра."

    return DigestItem(
        is_useful=is_useful,
        category=category,
        vertical=vertical,
        title=title,
        summary=summary,
        takeaway=takeaway,
        used_fallback=True,
        error=error,
    )


def _post_key(post: RawPost) -> str:
    return f"{post.channel}:{post.post_id}"


async def _call_batch_llm(
    client: httpx.AsyncClient,
    batch: list[RawPost],
    settings: Settings,
    model: str,
) -> httpx.Response:
    posts_block = "\n\n".join(
        f"--- POST id=\"{_post_key(p)}\" channel=\"@{p.channel}\" ---\n{p.text[:1400]}"
        for p in batch
    )
    prompt = (
        "Ты редактор дайджеста по арбитражу трафика (affiliate marketing) для медиабайера.\n"
        "Проанализируй КАЖДЫЙ пост ниже и верни СТРОГО JSON-массив объектов (без лишнего текста):\n"
        "[\n"
        "  {\n"
        '    "id": "точное значение id из POST",\n'
        '    "is_useful": true/false,\n'
        '    "category": "кейс" | "связка" | "убт" | "инструмент" | "новость",\n'
        '    "vertical": "iGaming" | "Dating" | "Nutra" | "Общее",\n'
        '    "title": "короткий заголовок до 80 символов",\n'
        '    "summary": "выжимка сути в 2-3 предложениях на русском с цифрами (ГЕО, ROI, спенд, выплата), если они есть",\n'
        '    "takeaway": "1 конкретный практический вывод для байера"\n'
        "  }\n"
        "]\n\n"
        "Ставь is_useful=false для: прямой рекламы партнёрок/сервисов, вакансий, сплетен/шоу, мемов, прогревов на курсы, пустых анонсов.\n\n"
        f"{posts_block}"
    )
    return await client.post(
        f"{settings.llm_base_url}/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}],
        },
    )


async def summarize_posts_batch(
    posts: list[RawPost],
    settings: Settings,
    batch_size: int = 5,
) -> dict[str, DigestItem]:
    """Summarize posts in batches via LLM with 429 retry and fallback to heuristic."""
    results: dict[str, DigestItem] = {}
    if not posts:
        return results

    if not settings.llm_api_key:
        for p in posts:
            results[_post_key(p)] = heuristic_summarize(p, error="LLM_API_KEY не задан")
        return results

    async with httpx.AsyncClient(timeout=30.0) as client:
        for i in range(0, len(posts), batch_size):
            batch = posts[i : i + batch_size]
            try:
                resp = await _call_batch_llm(client, batch, settings, settings.llm_model)
                if resp.status_code == 429:
                    retry_after = min(float(resp.headers.get("Retry-After", "3")), 6.0)
                    await asyncio.sleep(retry_after)
                    fallback_model = (
                        "openai/gpt-oss-20b"
                        if settings.llm_model == "openai/gpt-oss-120b"
                        else settings.llm_model
                    )
                    resp = await _call_batch_llm(client, batch, settings, fallback_model)

                if resp.status_code in (401, 402, 429):
                    err = f"LLM API HTTP {resp.status_code}"
                    for p in batch:
                        results[_post_key(p)] = heuristic_summarize(p, error=err)
                    continue

                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                items = parse_llm_json_list(content)
                by_id = {str(item.get("id", "")).strip(): item for item in items}

                for idx, p in enumerate(batch):
                    key = _post_key(p)
                    parsed = by_id.get(key)
                    if parsed is None and idx < len(items):
                        parsed = items[idx]
                    if parsed is None:
                        results[key] = heuristic_summarize(p, error="LLM missed item")
                        continue
                    results[key] = DigestItem(
                        is_useful=bool(parsed.get("is_useful", False)),
                        category=str(parsed.get("category", "новость")),
                        vertical=str(parsed.get("vertical", "Общее")),
                        title=str(parsed.get("title", "Без заголовка"))[:100],
                        summary=str(parsed.get("summary", ""))[:600],
                        takeaway=str(parsed.get("takeaway", ""))[:300],
                        used_fallback=False,
                        error=None,
                    )
            except Exception as exc:
                err = f"LLM fallback: {type(exc).__name__}"
                for p in batch:
                    results[_post_key(p)] = heuristic_summarize(p, error=err)

    return results


async def summarize_post(post: RawPost, settings: Settings) -> DigestItem:
    """Summarize a single post (wrapper around summarize_posts_batch)."""
    batch_res = await summarize_posts_batch([post], settings, batch_size=1)
    return batch_res[_post_key(post)]
