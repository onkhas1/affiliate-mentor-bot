from __future__ import annotations

from dataclasses import dataclass
from bs4 import BeautifulSoup
import httpx


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class RawPost:
    """Single scraped post from a public Telegram channel."""

    channel: str
    post_id: str
    url: str
    text: str
    published_at: str


def parse_telegram_html(html: str, channel: str, limit: int = 8) -> list[RawPost]:
    """Parse posts from public Telegram web preview HTML (`t.me/s/<channel>`)."""
    soup = BeautifulSoup(html, "html.parser")
    messages = soup.select("div.tgme_widget_message")
    posts: list[RawPost] = []

    for msg in messages:
        data_post = msg.get("data-post")
        if not data_post or "/" not in str(data_post):
            continue
        post_id = str(data_post).split("/")[-1].strip()
        if not post_id:
            continue

        text_el = msg.select_one(".tgme_widget_message_text")
        if not text_el:
            continue
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text(" ", strip=True)
        # Clean spaces around newlines
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        clean_text = "\n".join(lines)
        if not clean_text:
            continue

        time_el = msg.select_one("time[datetime]")
        published_at = str(time_el.get("datetime", "")) if time_el else ""

        posts.append(
            RawPost(
                channel=channel,
                post_id=post_id,
                url=f"https://t.me/{channel}/{post_id}",
                text=clean_text,
                published_at=published_at,
            )
        )

    if limit > 0 and len(posts) > limit:
        return posts[-limit:]
    return posts


async def fetch_channel_posts(channel: str, limit: int = 8) -> list[RawPost]:
    """Fetch and parse latest posts from `https://t.me/s/<channel>`."""
    url = f"https://t.me/s/{channel}"
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return parse_telegram_html(resp.text, channel=channel, limit=limit)
