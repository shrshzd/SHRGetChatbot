"""Lightweight SQLite storage layer for SHR Get Chatbot v2.0.

Stores only structured operational data needed across restarts:
- Group moderation settings, rules, welcome text, and user warnings
- Lightweight username -> user_id cache for @username moderation targets
- On-disk reminders (with short unique IDs, creator ownership, and repeat support)
- Card collection game state (collected cards and group leaderboards)

Conversation chat histories remain strictly in temporary RAM inside bot.py.
"""

from __future__ import annotations

import random
import sqlite3
import string
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_DB_PATH = Path("bot_data.db")
DEFAULT_WARN_LIMIT = 3


def _generate_short_id(length: int = 4) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "R" + "".join(random.choices(alphabet, k=length))


@dataclass(slots=True)
class GroupSettings:
    chat_id: int
    antispam_enabled: bool = False
    antilink_enabled: bool = False
    warn_limit: int = DEFAULT_WARN_LIMIT
    rules_text: str = ""
    welcome_text: str = ""
    games_enabled: bool = False
    msg_count: int = 0
    next_spawn_in: int = 50


@dataclass(slots=True)
class ReminderRecord:
    reminder_id: str
    chat_id: int
    thread_id: int
    creator_user_id: int
    creator_name: str
    text: str
    due_ts: float
    repeat_seconds: int


class BotStorage:
    """Thread-safe SQLite wrapper optimized for low-RAM containers."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self._db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS user_cache (
                chat_id INTEGER NOT NULL,
                username_lower TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (chat_id, username_lower)
            );

            CREATE TABLE IF NOT EXISTS group_settings (
                chat_id INTEGER PRIMARY KEY,
                antispam_enabled INTEGER NOT NULL DEFAULT 0,
                antilink_enabled INTEGER NOT NULL DEFAULT 0,
                warn_limit INTEGER NOT NULL DEFAULT 3,
                rules_text TEXT NOT NULL DEFAULT '',
                welcome_text TEXT NOT NULL DEFAULT '',
                games_enabled INTEGER NOT NULL DEFAULT 0,
                msg_count INTEGER NOT NULL DEFAULT 0,
                next_spawn_in INTEGER NOT NULL DEFAULT 50
            );

            CREATE TABLE IF NOT EXISTS warnings (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id TEXT PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                thread_id INTEGER NOT NULL DEFAULT 0,
                creator_user_id INTEGER NOT NULL,
                creator_name TEXT NOT NULL,
                text TEXT NOT NULL,
                due_ts REAL NOT NULL,
                repeat_seconds INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(due_ts);
            CREATE INDEX IF NOT EXISTS idx_reminders_creator ON reminders(creator_user_id);

            CREATE TABLE IF NOT EXISTS card_collections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL,
                card_name TEXT NOT NULL,
                anime_title TEXT NOT NULL DEFAULT '',
                image_url TEXT NOT NULL DEFAULT '',
                collected_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cards_chat_user ON card_collections(chat_id, user_id);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Username cache (for @username moderation target resolution)
    # ------------------------------------------------------------------
    def cache_user(
        self,
        chat_id: int,
        user_id: int,
        username: str | None,
        full_name: str,
    ) -> None:
        if not username:
            return
        uname = username.lstrip("@").strip().lower()
        if not uname:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_cache(chat_id, username_lower, user_id, full_name, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, username_lower) DO UPDATE SET
                    user_id = excluded.user_id,
                    full_name = excluded.full_name,
                    updated_at = excluded.updated_at
                """,
                (chat_id, uname, user_id, full_name, time.time()),
            )
            self._conn.commit()

    def resolve_cached_username(self, chat_id: int, username: str) -> tuple[int, str] | None:
        uname = username.lstrip("@").strip().lower()
        if not uname:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT user_id, full_name FROM user_cache WHERE chat_id = ? AND username_lower = ?",
                (chat_id, uname),
            ).fetchone()
            if row is not None:
                return (int(row["user_id"]), str(row["full_name"]))
            # Fallback: check if seen in another chat
            row = self._conn.execute(
                """
                SELECT user_id, full_name FROM user_cache
                WHERE username_lower = ?
                ORDER BY updated_at DESC LIMIT 1
                """,
                (uname,),
            ).fetchone()
            if row is not None:
                return (int(row["user_id"]), str(row["full_name"]))
        return None

    # ------------------------------------------------------------------
    # Group settings (moderation & games)
    # ------------------------------------------------------------------
    def get_group_settings(self, chat_id: int) -> GroupSettings:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM group_settings WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            if row is None:
                return GroupSettings(chat_id=chat_id)
            return GroupSettings(
                chat_id=chat_id,
                antispam_enabled=bool(row["antispam_enabled"]),
                antilink_enabled=bool(row["antilink_enabled"]),
                warn_limit=int(row["warn_limit"]),
                rules_text=str(row["rules_text"]),
                welcome_text=str(row["welcome_text"]),
                games_enabled=bool(row["games_enabled"]),
                msg_count=int(row["msg_count"]),
                next_spawn_in=int(row["next_spawn_in"]),
            )

    def update_group_setting(self, chat_id: int, field: str, value: Any) -> None:
        allowed = {
            "antispam_enabled",
            "antilink_enabled",
            "warn_limit",
            "rules_text",
            "welcome_text",
            "games_enabled",
            "msg_count",
            "next_spawn_in",
        }
        if field not in allowed:
            raise ValueError(f"Invalid group setting field: {field}")
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO group_settings(chat_id) VALUES (?)",
                (chat_id,),
            )
            self._conn.execute(
                f"UPDATE group_settings SET {field} = ? WHERE chat_id = ?",
                (value, chat_id),
            )
            self._conn.commit()

    def bump_game_counter(self, chat_id: int) -> tuple[bool, int]:
        """Increment group message counter; return (should_spawn, new_count)."""
        with self._lock:
            settings = self.get_group_settings(chat_id)
            if not settings.games_enabled:
                return (False, settings.msg_count)
            new_count = settings.msg_count + 1
            if new_count >= settings.next_spawn_in:
                next_interval = random.randint(40, 80)
                self._conn.execute(
                    """
                    UPDATE group_settings
                    SET msg_count = 0, next_spawn_in = ?
                    WHERE chat_id = ?
                    """,
                    (next_interval, chat_id),
                )
                self._conn.commit()
                return (True, 0)
            self._conn.execute(
                "UPDATE group_settings SET msg_count = ? WHERE chat_id = ?",
                (new_count, chat_id),
            )
            self._conn.commit()
            return (False, new_count)

    # ------------------------------------------------------------------
    # Warnings
    # ------------------------------------------------------------------
    def add_warning(self, chat_id: int, user_id: int) -> int:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO warnings(chat_id, user_id, count)
                VALUES (?, ?, 1)
                ON CONFLICT(chat_id, user_id) DO UPDATE SET count = count + 1
                """,
                (chat_id, user_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT count FROM warnings WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id),
            ).fetchone()
            return int(row["count"]) if row else 1

    def get_warnings(self, chat_id: int, user_id: int) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT count FROM warnings WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id),
            ).fetchone()
            return int(row["count"]) if row else 0

    def reset_warnings(self, chat_id: int, user_id: int) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM warnings WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id),
            )
            self._conn.commit()
            return cur.rowcount

    # ------------------------------------------------------------------
    # On-disk reminders (unique short ID + creator ownership + repeat)
    # ------------------------------------------------------------------
    def add_reminder(
        self,
        *,
        chat_id: int,
        thread_id: int,
        creator_user_id: int,
        creator_name: str,
        text: str,
        due_ts: float,
        repeat_seconds: int = 0,
    ) -> ReminderRecord:
        with self._lock:
            reminder_id = _generate_short_id(4)
            while self._conn.execute(
                "SELECT 1 FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone():
                reminder_id = _generate_short_id(5)
            self._conn.execute(
                """
                INSERT INTO reminders(
                    id, chat_id, thread_id, creator_user_id, creator_name, text, due_ts, repeat_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reminder_id,
                    chat_id,
                    thread_id,
                    creator_user_id,
                    creator_name,
                    text,
                    due_ts,
                    repeat_seconds,
                ),
            )
            self._conn.commit()
            return ReminderRecord(
                reminder_id=reminder_id,
                chat_id=chat_id,
                thread_id=thread_id,
                creator_user_id=creator_user_id,
                creator_name=creator_name,
                text=text,
                due_ts=due_ts,
                repeat_seconds=repeat_seconds,
            )

    def list_user_reminders(self, creator_user_id: int, chat_id: int | None = None) -> list[ReminderRecord]:
        with self._lock:
            if chat_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM reminders WHERE creator_user_id = ? ORDER BY due_ts ASC",
                    (creator_user_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE creator_user_id = ? AND chat_id = ?
                    ORDER BY due_ts ASC
                    """,
                    (creator_user_id, chat_id),
                ).fetchall()
            return [
                ReminderRecord(
                    reminder_id=str(r["id"]),
                    chat_id=int(r["chat_id"]),
                    thread_id=int(r["thread_id"]),
                    creator_user_id=int(r["creator_user_id"]),
                    creator_name=str(r["creator_name"]),
                    text=str(r["text"]),
                    due_ts=float(r["due_ts"]),
                    repeat_seconds=int(r["repeat_seconds"]),
                )
                for r in rows
            ]

    def delete_reminder_by_creator(self, reminder_id: str, requester_user_id: int) -> str:
        """Return 'deleted', 'forbidden', or 'not_found'."""
        rid = reminder_id.strip().upper()
        with self._lock:
            row = self._conn.execute(
                "SELECT creator_user_id FROM reminders WHERE id = ?",
                (rid,),
            ).fetchone()
            if row is None:
                return "not_found"
            if int(row["creator_user_id"]) != requester_user_id:
                return "forbidden"
            self._conn.execute("DELETE FROM reminders WHERE id = ?", (rid,))
            self._conn.commit()
            return "deleted"

    def pop_due_reminders(self, now_ts: float | None = None) -> list[ReminderRecord]:
        ts = time.time() if now_ts is None else now_ts
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reminders WHERE due_ts <= ? ORDER BY due_ts ASC",
                (ts,),
            ).fetchall()
            due: list[ReminderRecord] = []
            for r in rows:
                rec = ReminderRecord(
                    reminder_id=str(r["id"]),
                    chat_id=int(r["chat_id"]),
                    thread_id=int(r["thread_id"]),
                    creator_user_id=int(r["creator_user_id"]),
                    creator_name=str(r["creator_name"]),
                    text=str(r["text"]),
                    due_ts=float(r["due_ts"]),
                    repeat_seconds=int(r["repeat_seconds"]),
                )
                due.append(rec)
                if rec.repeat_seconds > 0:
                    next_due = rec.due_ts + rec.repeat_seconds
                    while next_due <= ts:
                        next_due += rec.repeat_seconds
                    self._conn.execute(
                        "UPDATE reminders SET due_ts = ? WHERE id = ?",
                        (next_due, rec.reminder_id),
                    )
                else:
                    self._conn.execute("DELETE FROM reminders WHERE id = ?", (rec.reminder_id,))
            if due:
                self._conn.commit()
            return due

    # ------------------------------------------------------------------
    # Games: card collections & group leaderboard
    # ------------------------------------------------------------------
    def add_collected_card(
        self,
        *,
        chat_id: int,
        user_id: int,
        display_name: str,
        card_name: str,
        anime_title: str,
        image_url: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO card_collections(
                    chat_id, user_id, display_name, card_name, anime_title, image_url, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (chat_id, user_id, display_name, card_name, anime_title, image_url, time.time()),
            )
            self._conn.commit()

    def get_user_collection(self, chat_id: int, user_id: int) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT card_name, anime_title FROM card_collections
                WHERE chat_id = ? AND user_id = ?
                ORDER BY collected_at DESC
                """,
                (chat_id, user_id),
            ).fetchall()
            return [(str(r["card_name"]), str(r["anime_title"])) for r in rows]

    def get_group_leaderboard(self, chat_id: int, limit: int = 10) -> list[tuple[str, int]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT display_name, COUNT(*) AS total
                FROM card_collections
                WHERE chat_id = ?
                GROUP BY user_id
                ORDER BY total DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
            return [(str(r["display_name"]), int(r["total"])) for r in rows]

    # ------------------------------------------------------------------
    # Admin /resetdata helper
    # ------------------------------------------------------------------
    def clear_group_data(self, chat_id: int, scope: str = "all") -> dict[str, int]:
        """Clear stored disk data for a chat. Scopes: all, warns, settings, games, reminders."""
        scope = scope.strip().lower()
        removed: dict[str, int] = {}
        with self._lock:
            if scope in ("all", "warns"):
                removed["warns"] = self._conn.execute(
                    "DELETE FROM warnings WHERE chat_id = ?", (chat_id,)
                ).rowcount
            if scope in ("all", "settings"):
                removed["settings"] = self._conn.execute(
                    "DELETE FROM group_settings WHERE chat_id = ?", (chat_id,)
                ).rowcount
            if scope in ("all", "games"):
                removed["games"] = self._conn.execute(
                    "DELETE FROM card_collections WHERE chat_id = ?", (chat_id,)
                ).rowcount
            if scope in ("all", "reminders"):
                removed["reminders"] = self._conn.execute(
                    "DELETE FROM reminders WHERE chat_id = ?", (chat_id,)
                ).rowcount
            self._conn.commit()
        return removed