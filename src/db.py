from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_channel(username: str) -> str:
    """Normalize Telegram channel username or t.me link to clean lowercase username."""
    clean = username.strip()
    for prefix in ("https://t.me/s/", "http://t.me/s/", "https://t.me/", "http://t.me/", "t.me/"):
        if clean.lower().startswith(prefix):
            clean = clean[len(prefix):]
            break
    clean = clean.lstrip("@").strip("/").split("/")[0].lower()
    return clean


class Database:
    """SQLite storage for multi-user state, lessons, mentor history, and shared post cache."""

    def __init__(self, db_path: str | Path = "data/digest.db") -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        """Create tables if they do not exist."""
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    chat_id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL DEFAULT '',
                    first_name TEXT NOT NULL DEFAULT '',
                    digest_enabled INTEGER NOT NULL DEFAULT 1,
                    current_lesson_id INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channels (
                    username TEXT PRIMARY KEY,
                    added_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    post_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    is_useful INTEGER NOT NULL DEFAULT 0,
                    category TEXT NOT NULL DEFAULT 'новость',
                    vertical TEXT NOT NULL DEFAULT 'Общее',
                    title TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    takeaway TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(channel, post_id)
                );

                CREATE TABLE IF NOT EXISTS user_sent_posts (
                    chat_id INTEGER NOT NULL,
                    post_id INTEGER NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY(chat_id, post_id)
                );

                CREATE TABLE IF NOT EXISTS user_favorites (
                    chat_id INTEGER NOT NULL,
                    post_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(chat_id, post_id)
                );

                CREATE TABLE IF NOT EXISTS user_lessons (
                    chat_id INTEGER NOT NULL,
                    lesson_id INTEGER NOT NULL,
                    completed_at TEXT NOT NULL,
                    PRIMARY KEY(chat_id, lesson_id)
                );

                CREATE TABLE IF NOT EXISTS mentor_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "current_lesson_id" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN current_lesson_id INTEGER NOT NULL DEFAULT 0")

    def upsert_user(self, chat_id: int, username: str = "", first_name: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (chat_id, username, first_name, digest_enabled, created_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name
                """,
                (chat_id, username, first_name, _utc_now_iso()),
            )

    def list_active_users(self) -> list[int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chat_id FROM users WHERE digest_enabled = 1 ORDER BY created_at ASC"
            ).fetchall()
            return [int(r["chat_id"]) for r in rows]

    def set_user_digest_enabled(self, chat_id: int, enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET digest_enabled = ? WHERE chat_id = ?",
                (1 if enabled else 0, chat_id),
            )

    def get_user_digest_enabled(self, chat_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT digest_enabled FROM users WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            return bool(row["digest_enabled"]) if row else True

    def seed_default_channels(self, channels: list[str]) -> None:
        """Insert default channels only if channels table is currently empty."""
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
            if count == 0:
                now = _utc_now_iso()
                for ch in channels:
                    norm = normalize_channel(ch)
                    if norm:
                        conn.execute(
                            "INSERT OR IGNORE INTO channels (username, added_at) VALUES (?, ?)",
                            (norm, now),
                        )

    def list_channels(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT username FROM channels ORDER BY added_at ASC").fetchall()
            return [row["username"] for row in rows]

    def add_channel(self, username: str) -> bool:
        norm = normalize_channel(username)
        if not norm:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO channels (username, added_at) VALUES (?, ?)",
                (norm, _utc_now_iso()),
            )
            return cur.rowcount > 0

    def remove_channel(self, username: str) -> bool:
        norm = normalize_channel(username)
        if not norm:
            return False
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM channels WHERE username = ?", (norm,))
            return cur.rowcount > 0

    def post_exists(self, channel: str, post_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM posts WHERE channel = ? AND post_id = ?",
                (channel, post_id),
            ).fetchone()
            return row is not None

    def save_post(
        self,
        *,
        channel: str,
        post_id: str,
        url: str,
        raw_text: str,
        published_at: str,
        is_useful: bool,
        category: str,
        vertical: str,
        title: str,
        summary: str,
        takeaway: str,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO posts (
                    channel, post_id, url, raw_text, published_at,
                    is_useful, category, vertical, title, summary, takeaway,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel,
                    post_id,
                    url,
                    raw_text,
                    published_at,
                    1 if is_useful else 0,
                    category,
                    vertical,
                    title,
                    summary,
                    takeaway,
                    _utc_now_iso(),
                ),
            )
            if cur.lastrowid:
                return int(cur.lastrowid)
            row = conn.execute(
                "SELECT id FROM posts WHERE channel = ? AND post_id = ?",
                (channel, post_id),
            ).fetchone()
            return int(row["id"]) if row else 0

    def get_post_by_id(self, post_db_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_db_id,)).fetchone()
            return dict(row) if row else None

    def get_unsent_useful_posts_for_user(self, chat_id: int, limit: int = 6) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM posts
                WHERE is_useful = 1
                  AND id NOT IN (
                      SELECT post_id FROM user_sent_posts WHERE chat_id = ?
                  )
                ORDER BY id DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_posts_sent_for_user(self, chat_id: int, post_ids: list[int]) -> None:
        if not post_ids:
            return
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO user_sent_posts (chat_id, post_id, sent_at) VALUES (?, ?, ?)",
                [(chat_id, pid, now) for pid in post_ids],
            )

    def add_user_favorite(self, chat_id: int, post_db_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO user_favorites (chat_id, post_id, created_at) VALUES (?, ?, ?)",
                (chat_id, post_db_id, _utc_now_iso()),
            )
            return cur.rowcount > 0

    def get_user_favorites(self, chat_id: int, limit: int = 15) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.* FROM posts p
                JOIN user_favorites uf ON uf.post_id = p.id
                WHERE uf.chat_id = ?
                ORDER BY uf.created_at DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def complete_lesson(self, chat_id: int, lesson_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO user_lessons (chat_id, lesson_id, completed_at) VALUES (?, ?, ?)",
                (chat_id, lesson_id, _utc_now_iso()),
            )
            return cur.rowcount > 0

    def get_completed_lessons(self, chat_id: int) -> set[int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT lesson_id FROM user_lessons WHERE chat_id = ?",
                (chat_id,),
            ).fetchall()
            return {int(r["lesson_id"]) for r in rows}

    def add_mentor_message(self, chat_id: int, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO mentor_history (chat_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (chat_id, role, content, _utc_now_iso()),
            )

    def get_mentor_history(self, chat_id: int, limit: int = 8) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content FROM mentor_history
                WHERE chat_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
            return [{"role": str(r["role"]), "content": str(r["content"])} for r in reversed(rows)]

    def clear_mentor_history(self, chat_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM mentor_history WHERE chat_id = ?", (chat_id,))

    def set_current_lesson(self, chat_id: int, lesson_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET current_lesson_id = ? WHERE chat_id = ?",
                (lesson_id, chat_id),
            )

    def get_current_lesson(self, chat_id: int) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT current_lesson_id FROM users WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            return int(row["current_lesson_id"]) if row else 0
