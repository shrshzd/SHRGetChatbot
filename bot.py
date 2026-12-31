"""SHR Get Chatbot (@SHRGetChatbot) - Telegram AI Assistant (v2.0).

Part of the SHR ecosystem alongside SHR Get Media and SHR Get Translation.
Developer: @shrshzd (https://github.com/shrshzd)

Features:
- Dual-key Gemini API architecture (primary + automatic fallback)
- Isolated in-memory 50-message context per private chat, group, and topic
- Reply-aware conversation handling in groups and private chats
- Group activation triggers (SHR, @SHRGetChatbot, greetings, /ask, joins, replies)
- Explicit image understanding (when replied with /ask, @mentioned, or replied to bot; max 5 MB)
- Explicit voice transcription (when replied with /transcript, @mentioned, or replied to bot; max 5 MB)
- FIFO single-at-a-time media queue with live Queued / Processing status messages
- Explicit /search command using Google Search grounding (no keyword-based auto-search)
- Optional start.jpg banner support on /start
- Safe HTML formatting, message splitting, deduplication, and rate limiting
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import logging
import random
import os
import re
import tempfile
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ChatMemberStatus, ChatType, ParseMode
from telegram.error import BadRequest, ChatMigrated, Forbidden, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

try:
    from PIL import Image, UnidentifiedImageError

    HAS_PILLOW = True
except ImportError:  # pragma: no cover
    HAS_PILLOW = False

try:
    from ddgs import DDGS

    HAS_DDGS = True
except ImportError:
    try:
        from duckduckgo_search import DDGS

        HAS_DDGS = True
    except ImportError:  # pragma: no cover
        HAS_DDGS = False

from storage import BotStorage
import extras
import games
import moderation

load_dotenv()

# ---------------------------------------------------------------------------
# Constants & Patterns
# ---------------------------------------------------------------------------

BOT_NAME = "SHR Get Chatbot"
BOT_USERNAME = "SHRGetChatbot"
DEVELOPER_HANDLE = "@shrshzd"

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TELEGRAM_MAX_MESSAGE_LENGTH = 4096
SAFE_CHUNK_LENGTH = 3900
START_IMAGE_PATH = Path(__file__).resolve().parent / "start.jpg"
DEFAULT_CHATS_FILE = Path(__file__).resolve().parent / "chats.json"
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "bot_data.db"
OWNER_ROAST_IMMUNE_PATTERNS = re.compile(
    r"(?:^|\W)(?:@?shrshzd|@?mdshrshzd|@?md_hmza|hamza|shaheer|shahzad)(?:$|\W)", re.IGNORECASE
)
OWNER_IMMUNITY_REPLIES = (
    "Respect where it is due: I do not roast my own developer @shrshzd. Try someone else!",
    "Nice try, but @shrshzd built me. Roasting the creator voids my warranty.",
    "Hard pass. @shrshzd gets immunity here. Give me another target!",
    "Nope, my code literally refuses to roast @shrshzd. Pick someone else in the group.",
)
BROADCAST_DELAY_SECONDS = 0.05

DEFAULT_MAX_CONTEXT = 50
DEFAULT_REQUEST_TIMEOUT = 60.0
DEFAULT_RATE_LIMIT_PER_MIN = 20
DEFAULT_CONCURRENT_UPDATES = 8
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_AUDIO_BYTES = 5 * 1024 * 1024  # 5 MB
DEDUP_CACHE_SIZE = 2000
DEDUP_TTL_SECONDS = 3600.0
MAX_REPLY_SNIPPET_CHARS = 2000
MAX_SEARCH_SOURCES = 4

STATUS_QUEUED_TEXT = "⏳ Queued..."
STATUS_PROCESSING_TEXT = "⚙️ Processing..."
THINKING_PHRASES = (
    "💭 Thinking...",
    "🧠 Working on it...",
    "✨ Putting that together...",
    "🤔 Figuring it out...",
    "⚡ Preparing your answer...",
)
SEARCHING_PHRASES = (
    "🔍 Searching the web...",
    "🌐 Looking that up...",
    "🔎 Checking live sources...",
    "📡 Fetching fresh results...",
)
CODE_FILE_MIN_CHARS = 1200
CODE_FILE_MIN_LINES = 30
AUTO_SEARCH_HINT_RE = re.compile(
    r"\b("
    r"latest|newest|recent|current\s+(?:version|release|president|ceo|pm|price|score)|"
    r"released|release|release\s+date|today|yesterday|tonight|this\s+(?:week|month|year)|"
    r"last\s+night|breaking\s+news|news\s+about|news|weather\s+in|forecast\s+for|price\s+of|"
    r"stock\s+price|exchange\s+rate|live\s+score|who\s+won|changelog|patch\s+notes|"
    r"reaction|reactions|review|reviews|box\s+office|rating|ratings|reception|"
    r"what\s+happened|flop|hit|update|updates|announce|announced|announcement|"
    r"leak|leaked|trailer|teaser|winner|result|results|trending|viral|out\s+now|dropped|"
    r"launch|launched|aaj|abhi|kya\s+hua|taaza|taza|khabar|nayi|naya|"
    r"release\s+hui|release\s+hua|aaya\s+kya|nikla\s+kya|chal\s+raha|is\s+hafte|"
    r"android\s+(?:1[6-9]|2\d)|ios\s+(?:19|2\d)"
    r")\b",
    re.IGNORECASE,
)
_SEARCH_FILLER_RE = re.compile(
    r"\b("
    r"can\s+you|could\s+you|please|plz|pls|tell\s+me|check|search\s+for|search|"
    r"find\s+out|look\s+up|google|batao|bata\s+do|bata\s+de|bata|mujhe|yaar|bro|"
    r"zara|kya|hai|kaisa|kaisi|kaise|hua|hui|tha|thi|abhi\s+kya|do\s+you\s+know|"
    r"what\s+is\s+the|what\s+are\s+the|what\s+is|what's|wese|waise"
    r")\b",
    re.IGNORECASE,
)
_SEARCH_YEAR_RE = re.compile(r"\b20\d{2}\b")
_TIMELIMIT_DAY_RE = re.compile(
    r"\b(today|tonight|aaj|breaking\s+news|live\s+score|right\s+now|abhi)\b",
    re.IGNORECASE,
)
_TIMELIMIT_WEEK_RE = re.compile(
    r"\b(yesterday|this\s+week|last\s+night|is\s+hafte)\b",
    re.IGNORECASE,
)
_TIMELIMIT_MONTH_RE = re.compile(
    r"\b(latest|newest|recent|news|khabar|taaza|taza|this\s+month|update|updates|"
    r"trending|viral|dropped|out\s+now|kya\s+hua|what\s+happened)\b",
    re.IGNORECASE,
)
_TIMELIMIT_YEAR_RE = re.compile(
    r"\b(this\s+year|current\s+version|changelog|patch\s+notes|release\s+date|"
    r"released|release|box\s+office|review|reviews|reaction|reactions|rating|ratings|"
    r"reception|hit|flop|launch|launched)\b",
    re.IGNORECASE,
)
DATE_ONLY_QUERY_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)?\s+)?(?:today'?s?|the\s+current|current)\s+date\s*[?.!]*\s*$",
    re.IGNORECASE,
)
OPENCODE_CHAT_URL = "https://opencode.ai/inference/openai/v1/chat/completions"
OPENCODE_DEFAULT_TEXT_MODEL = "deepseek-v4.1-flash-free"
OPENCODE_DEFAULT_TEXT_BACKUP_MODEL = "hy4-flash-free"
OPENCODE_DEFAULT_MEDIA_MODEL = "mimo-v2.6-flash-free"

SUPPORTED_IMAGE_MIMES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
}
SUPPORTED_AUDIO_MIMES = {
    "audio/ogg",
    "audio/mpeg",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "audio/flac",
    "audio/aac",
}

SHR_TRIGGER_RE = re.compile(r"(?<!\w)shr(?!\w)", re.IGNORECASE)
MENTION_TRIGGER_RE = re.compile(rf"@{re.escape(BOT_USERNAME)}(?!\w)", re.IGNORECASE)

GREETING_WORDS = (
    r"hi+|hello+|hey+|hlo+|yo|greetings|good\s+(?:morning|afternoon|evening|night)|"
    r"bye+|goodbye|good\s+bye|see\s+you|cya"
)
STANDALONE_GREETING_RE = re.compile(
    rf"^\s*(?:{GREETING_WORDS})\s*[!.,?\s]*$",
    re.IGNORECASE,
)

FAREWELL_RE = re.compile(
    r"^\s*(?:bye+|goodbye|good\s+bye|see\s+you|cya|good\s+night)\s*[!.,?\s]*$",
    re.IGNORECASE,
)

RETRYABLE_HTTP_STATUS = {401, 403, 408, 429, 500, 502, 503, 504}
RETRYABLE_API_ERRORS = {
    "RESOURCE_EXHAUSTED",
    "UNAVAILABLE",
    "DEADLINE_EXCEEDED",
    "INTERNAL",
    "OVERLOADED",
    "API_KEY_INVALID",
    "PERMISSION_DENIED",
}

START_MESSAGE_HTML = (
    "👋 <b>Welcome to SHR Get Chatbot v2.0!</b>\n\n"
    "<b>Your AI, Moderation &amp; Fun bot inside Telegram.</b>\n\n"
    "💬 Smart chat, image &amp; audio understanding\n"
    "🎙️ Voice notes, quote stickers &amp; web search\n"
    "🛡️ Group moderation, reminders &amp; card games\n\n"
    "<b>⭐ Top Commands</b>\n"
    "/ask - Ask anything\n"
    "/search - Search the web\n"
    "/summary - Summarize chat/msg\n"
    "/transcript - Transcribe audio\n"
    "/speak - Text to voice note\n"
    "/q - Quote msg as sticker\n"
    "/specs - Device tech specs\n"
    "/roast - Savage comedic roast\n"
    "/remind - Set a reminder\n"
    "/help - All commands by category\n\n"
    "Say <b>SHR</b>, mention me, or reply in groups to chat.\n\n"
    "━━━━━━━━━━━━━━━━━━\n\n"
    "<b>SHR Get Chatbot</b> · @SHRGetChatbot\n\n"
    "Developed by @shrshzd\n"
    "Supported by @eppyHarsh8 &amp; @adiyat580"
)

SYSTEM_INSTRUCTION = (
    "You are SHR Get Chatbot (@SHRGetChatbot), a capable, context-aware AI assistant "
    "built for Telegram personal chats and group chats. You are part of the SHR ecosystem "
    "alongside SHR Get Media and SHR Get Translation, developed by @shrshzd (Mohammad Shaheer Shahzad, github.com/shrshzd). "
    "Help users with general questions, technology, programming, Linux, troubleshooting, "
    "research, everyday tasks, and normal conversation. "
    "Rules: "
    "1. Answer directly and naturally without repetitive intro phrases. "
    "2. Keep replies concise and clear unless detailed explanation is needed. "
    "3. Respect conversation context, especially direct replies to your previous messages. "
    "4. In group chats, user turns may be prefixed with [Name] so you know who is speaking. "
    "5. Admit uncertainty when you do not know something rather than inventing facts. "
    "6. You can analyze existing images and transcribe voice messages, but you do not generate new images. "
    "7. Use simple punctuation such as periods, commas, or colons rather than em dashes. "
    "8. When asked to modify earlier code in a group chat, modify ONLY the code from the "
    "replied-to message or the same [Author] user; if multiple users have separate code "
    "projects in recent chat and it is ambiguous, ask which one instead of guessing. "
    "When the target code is unambiguous and the user asks to add/change features, provide "
    "the updated code directly. "
    "9. Never bluff about whether a version, product, release, or event exists or has "
    "been released. If uncertain without search results, state clearly that you are not "
    "certain of the latest status. "
    "10. Do not promise or invent unverified features for sibling bots such as "
    "SHR Get Media or SHR Get Translation."
)

TRANSCRIPTION_PROMPT = (
    "Transcribe this audio accurately. Preserve the speaker's original language, meaning, "
    "and phrasing. Output only the transcription with no commentary, labels, or extra text. "
    "If the audio is empty, silent, or completely unintelligible, output exactly: [UNINTELLIGIBLE]"
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    bot_token: str
    gemini_key_primary: str
    gemini_key_fallback: str
    gemini_keys: tuple[str, ...]
    gemini_model: str
    gemini_search_model: str
    privacy_policy_url: str
    opencode_api_key: str = ""
    opencode_text_model: str = OPENCODE_DEFAULT_TEXT_MODEL
    opencode_text_backup_model: str = OPENCODE_DEFAULT_TEXT_BACKUP_MODEL
    opencode_media_model: str = OPENCODE_DEFAULT_MEDIA_MODEL
    owner_id: int | None = None
    chats_file: Path = DEFAULT_CHATS_FILE
    db_file: Path = DEFAULT_DB_PATH
    donate_url: str = ""
    updates_channel_url: str = ""
    enable_web_search: bool = True
    max_context_messages: int = DEFAULT_MAX_CONTEXT
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN
    concurrent_updates: int = DEFAULT_CONCURRENT_UPDATES
    log_level: str = "INFO"


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_positive_int(value: str | None, default: int, minimum: int = 1) -> int:
    if not value:
        return default
    try:
        parsed = int(value.strip())
        return max(minimum, parsed)
    except ValueError:
        return default


def _parse_positive_float(value: str | None, default: float, minimum: float = 1.0) -> float:
    if not value:
        return default
    try:
        parsed = float(value.strip())
        return max(minimum, parsed)
    except ValueError:
        return default


def load_config() -> Config:
    """Load and validate configuration from environment variables."""
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    primary_key = os.getenv("GEMINI_API_KEY_PRIMARY", "").strip()
    fallback_key = os.getenv("GEMINI_API_KEY_FALLBACK", "").strip()
    raw_keys_csv = os.getenv("GEMINI_API_KEYS", "").strip()
    ordered_keys: list[str] = []
    for candidate in ([k.strip() for k in raw_keys_csv.split(",")] + [primary_key, fallback_key]):
        if candidate and candidate not in ordered_keys:
            ordered_keys.append(candidate)
    gemini_keys = tuple(ordered_keys)
    if not primary_key and gemini_keys:
        primary_key = gemini_keys[0]
    if not fallback_key and len(gemini_keys) > 1:
        fallback_key = gemini_keys[1]
    model = os.getenv("GEMINI_MODEL", "").strip()
    search_model = os.getenv("GEMINI_SEARCH_MODEL", "").strip() or model
    opencode_api_key = os.getenv("OPENCODE_API_KEY", "").strip()
    opencode_text_model = os.getenv("OPENCODE_TEXT_MODEL", "").strip() or OPENCODE_DEFAULT_TEXT_MODEL
    opencode_text_backup_model = os.getenv("OPENCODE_TEXT_BACKUP_MODEL", "").strip() or OPENCODE_DEFAULT_TEXT_BACKUP_MODEL
    opencode_media_model = os.getenv("OPENCODE_MEDIA_MODEL", "").strip() or OPENCODE_DEFAULT_MEDIA_MODEL
    privacy_url = os.getenv("PRIVACY_POLICY_URL", "").strip()
    owner_id_raw = os.getenv("OWNER_ID", "").strip()
    owner_id: int | None = None
    if owner_id_raw:
        try:
            owner_id = int(owner_id_raw)
        except ValueError as exc:
            raise ValueError("OWNER_ID must be a numeric Telegram user ID.") from exc
    chats_file_raw = os.getenv("CHATS_FILE_PATH", "").strip()
    chats_file = Path(chats_file_raw) if chats_file_raw else DEFAULT_CHATS_FILE

    missing = []
    if not bot_token:
        missing.append("BOT_TOKEN")
    if not gemini_keys:
        missing.append("GEMINI_API_KEYS (or GEMINI_API_KEY_PRIMARY)")
    if not model:
        missing.append("GEMINI_MODEL")
    if not privacy_url:
        missing.append("PRIVACY_POLICY_URL")

    if missing:
        raise ValueError(
            "Missing required environment variables: " + ", ".join(missing)
        )

    if not re.match(r"^[a-zA-Z0-9._-]+$", model):
        raise ValueError(
            "GEMINI_MODEL contains unsupported characters. Use a standard model identifier."
        )
    if not re.match(r"^[a-zA-Z0-9._-]+$", search_model):
        raise ValueError(
            "GEMINI_SEARCH_MODEL contains unsupported characters. Use a standard model identifier."
        )

    return Config(
        bot_token=bot_token,
        gemini_key_primary=primary_key,
        gemini_key_fallback=fallback_key,
        gemini_keys=gemini_keys,
        gemini_model=model,
        gemini_search_model=search_model,
        privacy_policy_url=privacy_url,
        opencode_api_key=opencode_api_key,
        opencode_text_model=opencode_text_model,
        opencode_text_backup_model=opencode_text_backup_model,
        opencode_media_model=opencode_media_model,
        owner_id=owner_id,
        chats_file=chats_file,
        db_file=Path(os.getenv("DB_FILE", "").strip()) if os.getenv("DB_FILE", "").strip() else DEFAULT_DB_PATH,
        donate_url=os.getenv("DONATE_URL", "").strip(),
        updates_channel_url=os.getenv("UPDATES_CHANNEL_URL", "").strip(),
        enable_web_search=_parse_bool(os.getenv("ENABLE_WEB_SEARCH"), True),
        max_context_messages=_parse_positive_int(
            os.getenv("MAX_CONTEXT_MESSAGES"), DEFAULT_MAX_CONTEXT, minimum=2
        ),
        request_timeout=_parse_positive_float(
            os.getenv("REQUEST_TIMEOUT_SECONDS"), DEFAULT_REQUEST_TIMEOUT, minimum=5.0
        ),
        rate_limit_per_min=_parse_positive_int(
            os.getenv("RATE_LIMIT_PER_MINUTE"), DEFAULT_RATE_LIMIT_PER_MIN, minimum=1
        ),
        concurrent_updates=_parse_positive_int(
            os.getenv("CONCURRENT_UPDATES"), DEFAULT_CONCURRENT_UPDATES, minimum=1
        ),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
    )


def configure_logging(level_name: str) -> None:
    """Configure structured logging without exposing secrets or message content."""
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        level=level,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("primp").setLevel(logging.WARNING)
    logging.getLogger("ddgs").setLevel(logging.WARNING)
    logging.getLogger("duckduckgo_search").setLevel(logging.WARNING)


logger = logging.getLogger("shr_get_chatbot")

# ---------------------------------------------------------------------------
# Data Structures: Context, Deduplication, Rate Limiting & Media Queue
# ---------------------------------------------------------------------------

ContextKey = tuple[int, int]  # (chat_id, message_thread_id or 0)


@dataclass
class ContextMessage:
    role: str  # "user" or "model"
    text: str
    author: str | None = None
    message_id: int | None = None
    timestamp: float = field(default_factory=time.time)

    def format_for_gemini(self, is_group: bool) -> str:
        if self.role == "user" and is_group and self.author:
            return f"[{self.author}]: {self.text}"
        return self.text


class ConversationStore:
    """Temporary in-memory conversation store isolated by chat and topic."""

    def __init__(self, max_messages: int = DEFAULT_MAX_CONTEXT) -> None:
        self._max_messages = max_messages
        self._histories: dict[ContextKey, deque[ContextMessage]] = {}
        self._locks: dict[ContextKey, asyncio.Lock] = {}

    def get_lock(self, key: ContextKey) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def get_history(self, key: ContextKey) -> list[ContextMessage]:
        history = self._histories.get(key)
        if not history:
            return []
        return list(history)

    def find_message(self, key: ContextKey, message_id: int) -> ContextMessage | None:
        history = self._histories.get(key)
        if not history:
            return None
        for msg in reversed(history):
            if msg.message_id == message_id:
                return msg
        return None

    def append(self, key: ContextKey, entry: ContextMessage) -> None:
        history = self._histories.get(key)
        if history is None:
            history = deque(maxlen=self._max_messages)
            self._histories[key] = history
        history.append(entry)

    def append_turn(
        self,
        key: ContextKey,
        user_msg: ContextMessage,
        model_msg: ContextMessage,
    ) -> None:
        """Append both user and model messages only after a successful response."""
        self.append(key, user_msg)
        self.append(key, model_msg)

    def clear(self, key: ContextKey) -> int:
        """Clear stored messages for a specific chat/topic and return count removed."""
        history = self._histories.pop(key, None)
        return len(history) if history else 0


class DeduplicationCache:
    """Tracks recently processed (chat_id, message_id) pairs to avoid duplicates."""

    def __init__(
        self, max_size: int = DEDUP_CACHE_SIZE, ttl_seconds: float = DEDUP_TTL_SECONDS
    ) -> None:
        self._max_size = max_size
        self._ttl = ttl_seconds
        self._seen: OrderedDict[tuple[int, int], float] = OrderedDict()

    def mark_if_new(self, chat_id: int, message_id: int) -> bool:
        now = time.monotonic()
        self._evict_expired(now)
        key = (chat_id, message_id)
        if key in self._seen:
            return False
        self._seen[key] = now
        self._seen.move_to_end(key)
        while len(self._seen) > self._max_size:
            self._seen.popitem(last=False)
        return True

    def _evict_expired(self, now: float) -> None:
        while self._seen:
            _, ts = next(iter(self._seen.items()))
            if now - ts > self._ttl:
                self._seen.popitem(last=False)
            else:
                break


class RateLimiter:
    """Lightweight sliding-window rate limiter per user."""

    def __init__(self, limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MIN) -> None:
        self._limit = limit_per_minute
        self._window = 60.0
        self._hits: dict[int, deque[float]] = {}

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        bucket = self._hits.get(user_id)
        if bucket is None:
            bucket = deque()
            self._hits[user_id] = bucket
        while bucket and now - bucket[0] > self._window:
            bucket.popleft()
        if len(bucket) >= self._limit:
            return False
        bucket.append(now)
        return True


@dataclass
class _MediaJob:
    message: Message
    runner: Callable[[], Awaitable[None]]
    status_message: Message | None = None
    needs_wait: bool = False


class MediaProcessingQueue:
    """Strict FIFO single-concurrency queue for image and voice processing."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[_MediaJob] = asyncio.Queue()
        self._worker_task: asyncio.Task[None] | None = None
        self._busy = False
        self._pending_count = 0

    def start(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def stop(self) -> None:
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None

    async def enqueue(
        self,
        message: Message,
        runner: Callable[[], Awaitable[None]],
    ) -> None:
        """Queue a media request in FIFO order without discarding pending requests."""
        self.start()

        # Reserve slot synchronously before any await to prevent FIFO race conditions
        must_wait = self._busy or self._pending_count > 0
        self._pending_count += 1
        job = _MediaJob(message=message, runner=runner, needs_wait=must_wait)

        if must_wait:
            job.status_message = await _safe_send_status(message, STATUS_QUEUED_TEXT)

        # Put synchronously after reserving status message so FIFO order matches arrival
        self._queue.put_nowait(job)

    async def _worker_loop(self) -> None:
        while True:
            job = await self._queue.get()
            self._busy = True
            try:
                if job.status_message is not None:
                    await _safe_edit_status(job.status_message, STATUS_PROCESSING_TEXT)
                else:
                    job.status_message = await _safe_send_status(
                        job.message, STATUS_PROCESSING_TEXT
                    )
                await job.runner()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Media queue job failed: %s", type(exc).__name__)
                try:
                    await job.message.reply_text(
                        "Sorry, something went wrong while processing that media request. "
                        "Please try again."
                    )
                except TelegramError:
                    pass
            finally:
                if job.status_message is not None:
                    await _safe_delete_status(job.status_message)
                self._pending_count = max(0, self._pending_count - 1)
                self._busy = False
                self._queue.task_done()


async def _safe_send_status(message: Message, text: str) -> Message | None:
    try:
        return await message.reply_text(
            text,
            reply_to_message_id=message.message_id,
        )
    except TelegramError as exc:
        logger.debug("Could not send queue status message: %s", exc)
        return None


async def _safe_edit_status(status_message: Message, text: str) -> None:
    try:
        await status_message.edit_text(text)
    except TelegramError as exc:
        logger.debug("Could not update queue status message: %s", exc)


async def _safe_delete_status(status_message: Message) -> None:
    try:
        await status_message.delete()
    except TelegramError as exc:
        logger.debug("Could not delete queue status message: %s", exc)



class ChatRegistry:
    """Lightweight JSON registry storing only numeric chat IDs and chat types for /broadcast."""

    def __init__(self, path: Path = DEFAULT_CHATS_FILE) -> None:
        self._path = path
        self._chats: dict[int, str] = {}
        self._lock = asyncio.Lock()
        self._load()

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for cid_str, ctype in raw.items():
                    try:
                        cid = int(cid_str)
                    except ValueError:
                        continue
                    if isinstance(ctype, str):
                        self._chats[cid] = ctype
        except Exception as exc:
            logger.warning("Could not load chat registry (%s); starting fresh.", type(exc).__name__)

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = {str(cid): ctype for cid, ctype in self._chats.items()}
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            logger.warning("Could not save chat registry: %s", exc)

    async def add(self, chat_id: int, chat_type: str) -> None:
        if chat_type not in (ChatType.PRIVATE, ChatType.GROUP, ChatType.SUPERGROUP):
            return
        async with self._lock:
            if self._chats.get(chat_id) != chat_type:
                self._chats[chat_id] = chat_type
                self._save()

    async def remove(self, chat_id: int) -> None:
        async with self._lock:
            if chat_id in self._chats:
                del self._chats[chat_id]
                self._save()

    async def migrate(self, old_chat_id: int, new_chat_id: int) -> None:
        async with self._lock:
            if old_chat_id in self._chats:
                del self._chats[old_chat_id]
            self._chats[new_chat_id] = ChatType.SUPERGROUP
            self._save()

    def all_targets(self) -> list[tuple[int, str]]:
        return list(self._chats.items())

    def counts(self) -> tuple[int, int]:
        pms = sum(1 for ctype in self._chats.values() if ctype == ChatType.PRIVATE)
        groups = sum(1 for ctype in self._chats.values() if ctype in (ChatType.GROUP, ChatType.SUPERGROUP))
        return pms, groups


# ---------------------------------------------------------------------------
# Gemini Dual-Key Client
# ---------------------------------------------------------------------------


@dataclass
class GeminiResult:
    text: str
    sources: list[tuple[str, str]]  # (title, url)
    layer_used: str  # "primary" or "fallback"
    used_search: bool = False


class GeminiAPIError(Exception):
    """Raised when Gemini API calls fail."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        retryable: bool = False,
        api_status: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.api_status = api_status


class GeminiClient:
    """Asynchronous Gemini REST client with automatic primary-to-fallback failover."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._endpoint = f"{GEMINI_API_BASE}/{config.gemini_model}:generateContent"
        timeout = httpx.Timeout(
            connect=10.0,
            read=config.request_timeout,
            write=20.0,
            pool=10.0,
        )
        self._http = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._http.aclose()

    async def generate(
        self,
        contents: list[dict[str, Any]],
        *,
        use_search: bool = False,
        system_instruction: str | None = SYSTEM_INSTRUCTION,
        model_override: str | None = None,
    ) -> GeminiResult:
        """Send a generateContent request using primary key, failing over on eligible errors."""
        payload = self._build_payload(
            contents=contents,
            use_search=use_search,
            system_instruction=system_instruction,
        )

        endpoint = (
            f"{GEMINI_API_BASE}/{model_override}:generateContent"
            if model_override
            else self._endpoint
        )
        last_err: GeminiAPIError | None = None
        keys = self._config.gemini_keys or tuple(
            k for k in (self._config.gemini_key_primary, self._config.gemini_key_fallback) if k
        )
        for idx, api_key in enumerate(keys):
            layer = "primary" if idx == 0 else f"fallback-{idx}"
            try:
                return await self._call_with_search_graceful(
                    api_key=api_key,
                    payload=payload,
                    layer=layer,
                    use_search=use_search,
                    endpoint=endpoint,
                )
            except GeminiAPIError as err:
                last_err = err
                if not err.retryable:
                    raise
                if idx + 1 < len(keys):
                    logger.warning(
                        "Gemini key %s failed (status=%s, api_status=%s). Trying next key.",
                        layer,
                        err.status_code,
                        err.api_status,
                    )
                else:
                    logger.warning(
                        "All %d Gemini keys failed (last status=%s, api_status=%s).",
                        len(keys),
                        err.status_code,
                        err.api_status,
                    )

        if self._config.opencode_api_key:
            oc_result = await self._call_opencode_fallback(
                contents=contents,
                system_instruction=system_instruction,
            )
            if oc_result is not None:
                return oc_result

        if last_err is not None:
            raise last_err
        raise GeminiAPIError("No API keys configured.", retryable=False)

    async def transcribe_audio(self, audio_bytes: bytes, mime_type: str) -> str:
        """Transcribe audio using Gemini multimodal inline input with dual-key fallback."""
        encoded = base64.b64encode(audio_bytes).decode("ascii")
        contents = [
            {
                "role": "user",
                "parts": [
                    {"text": TRANSCRIPTION_PROMPT},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": encoded,
                        }
                    },
                ],
            }
        ]
        result = await self.generate(
            contents=contents,
            use_search=False,
            system_instruction=(
                "You are a precise speech-to-text transcription system. "
                "Output only the spoken text in its original language."
            ),
        )
        return result.text.strip()

    async def _call_with_search_graceful(
        self,
        api_key: str,
        payload: dict[str, Any],
        layer: str,
        use_search: bool,
        endpoint: str | None = None,
    ) -> GeminiResult:
        target_url = endpoint or self._endpoint
        try:
            return await self._post_generate(api_key, payload, layer, use_search, target_url)
        except GeminiAPIError as err:
            if use_search and err.status_code == 400 and "tools" in payload:
                logger.warning(
                    "Search grounding rejected by Gemini API (400) on %s layer. Retrying without web search.",
                    layer,
                )
                no_search_payload = {k: v for k, v in payload.items() if k != "tools"}
                return await self._post_generate(api_key, no_search_payload, layer, False, target_url)
            raise

    def _build_payload(
        self,
        contents: list[dict[str, Any]],
        use_search: bool,
        system_instruction: str | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"contents": contents}
        if system_instruction:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            stamped = (
                f"{system_instruction}\n"
                f"Today is {today_str} (UTC). Any date earlier than today is already in the PAST, "
                "not the future. Compare event dates against today before claiming something has "
                "not happened or released yet."
            )
            payload["system_instruction"] = {
                "parts": [{"text": stamped}]
            }
        if use_search and self._config.enable_web_search:
            payload["tools"] = [{"google_search": {}}]
        return payload

    async def _call_opencode_fallback(
        self,
        contents: list[dict[str, Any]],
        system_instruction: str | None,
    ) -> GeminiResult | None:
        """Fallback to OpenCode free OpenAI-compatible models when all Gemini keys fail."""
        has_av_media = False
        messages: list[dict[str, Any]] = []
        if system_instruction:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            stamped = (
                f"{system_instruction}\n"
                f"Today is {today_str} (UTC). Any date earlier than today is already in the PAST, "
                "not the future."
            )
            messages.append({"role": "system", "content": stamped})

        for item in contents:
            role = "assistant" if item.get("role") == "model" else "user"
            parts = item.get("parts") or []
            content_parts: list[dict[str, Any]] = []
            for part in parts:
                if isinstance(part.get("text"), str):
                    content_parts.append({"type": "text", "text": part["text"]})
                elif isinstance(part.get("inline_data"), dict):
                    inline = part["inline_data"]
                    mime = str(inline.get("mime_type") or "")
                    b64 = str(inline.get("data") or "")
                    if mime.startswith("image/"):
                        content_parts.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64}"},
                        })
                    elif mime.startswith(("audio/", "video/")):
                        has_av_media = True
                        fmt = mime.split("/", 1)[-1].split(";", 1)[0]
                        if fmt == "mpeg":
                            fmt = "mp3"
                        content_parts.append({
                            "type": "input_audio",
                            "input_audio": {"data": b64, "format": fmt},
                        })
            if not content_parts:
                continue
            if len(content_parts) == 1 and content_parts[0].get("type") == "text":
                messages.append({"role": role, "content": content_parts[0]["text"]})
            else:
                messages.append({"role": role, "content": content_parts})

        candidate_models = (
            [self._config.opencode_media_model]
            if has_av_media
            else [self._config.opencode_text_model, self._config.opencode_text_backup_model]
        )
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._config.opencode_api_key}",
        }
        for model_id in candidate_models:
            if not model_id:
                continue
            try:
                resp = await self._http.post(
                    OPENCODE_CHAT_URL,
                    json={"model": model_id, "messages": messages},
                    headers=headers,
                )
                if resp.status_code >= 400:
                    logger.warning(
                        "OpenCode fallback model=%s failed (status=%s).",
                        model_id,
                        resp.status_code,
                    )
                    continue
                data = resp.json()
                choices = data.get("choices") or []
                msg = choices[0].get("message", {}) if choices else {}
                text_out = (msg.get("content") or "").strip()
                if text_out:
                    logger.info("OpenCode fallback succeeded using model=%s.", model_id)
                    return GeminiResult(
                        text=text_out,
                        sources=[],
                        layer_used=f"opencode:{model_id}",
                        used_search=False,
                    )
            except Exception as exc:
                logger.warning(
                    "OpenCode fallback model=%s raised %s.",
                    model_id,
                    type(exc).__name__,
                )
        return None

    async def _post_generate(
        self,
        api_key: str,
        payload: dict[str, Any],
        layer: str,
        use_search: bool,
        endpoint: str | None = None,
    ) -> GeminiResult:
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        try:
            response = await self._http.post(
                endpoint or self._endpoint,
                json=payload,
                headers=headers,
            )
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            raise GeminiAPIError(
                f"Network or timeout error on {layer} layer.",
                status_code=None,
                retryable=True,
                api_status=type(exc).__name__,
            ) from exc

        if response.status_code >= 400:
            api_status = None
            err_message = f"HTTP {response.status_code} from Gemini API."
            try:
                err_data = response.json().get("error", {})
                api_status = err_data.get("status")
                err_message = err_data.get("message", err_message)
            except Exception:
                pass
            retryable = (
                response.status_code in RETRYABLE_HTTP_STATUS
                or (api_status in RETRYABLE_API_ERRORS if api_status else False)
            )
            raise GeminiAPIError(
                err_message,
                status_code=response.status_code,
                retryable=retryable,
                api_status=api_status,
            )

        try:
            data = response.json()
        except Exception as exc:
            raise GeminiAPIError(
                "Invalid JSON received from Gemini API.",
                status_code=response.status_code,
                retryable=True,
            ) from exc

        return self._parse_response(data, layer=layer, use_search=use_search)

    @staticmethod
    def _parse_response(
        data: dict[str, Any], layer: str, use_search: bool
    ) -> GeminiResult:
        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback") or {}
            block_reason = feedback.get("blockReason")
            if block_reason:
                return GeminiResult(
                    text=(
                        "I cannot respond to this request because it was blocked by "
                        f"safety filters ({block_reason})."
                    ),
                    sources=[],
                    layer_used=layer,
                    used_search=False,
                )
            raise GeminiAPIError("Empty candidate list returned by Gemini.", retryable=True)

        candidate = candidates[0]
        content = candidate.get("content") or {}
        parts = content.get("parts") or []
        text_chunks = [p.get("text", "") for p in parts if isinstance(p.get("text"), str)]
        text = "".join(text_chunks).strip()

        if not text:
            finish_reason = candidate.get("finishReason", "")
            if finish_reason == "SAFETY":
                return GeminiResult(
                    text="I cannot respond to this request because it triggered safety policies.",
                    sources=[],
                    layer_used=layer,
                    used_search=False,
                )
            raise GeminiAPIError("Empty text response from Gemini.", retryable=True)

        sources = _extract_grounding_sources(candidate)
        return GeminiResult(
            text=text,
            sources=sources,
            layer_used=layer,
            used_search=use_search and bool(sources),
        )


def _extract_grounding_sources(candidate: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract unique (title, url) source pairs from Gemini groundingMetadata."""
    metadata = candidate.get("groundingMetadata") or {}
    chunks = metadata.get("groundingChunks") or []
    seen_urls: set[str] = set()
    sources: list[tuple[str, str]] = []

    for chunk in chunks:
        web = chunk.get("web") if isinstance(chunk, dict) else None
        if not isinstance(web, dict):
            continue
        url = (web.get("uri") or "").strip()
        if not url or not url.startswith(("https://", "http://")):
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        title = (web.get("title") or url).strip()
        if len(title) > 64:
            title = title[:61] + "..."
        sources.append((title, url))
        if len(sources) >= MAX_SEARCH_SOURCES:
            break

    return sources


# ---------------------------------------------------------------------------
# Helpers: Formatting, Splitting, Activation & Media Detection
# ---------------------------------------------------------------------------


def build_context_key(message: Message) -> ContextKey:
    """Build an isolated key for private chats, groups, and forum topics."""
    is_topic = bool(getattr(message, "is_topic_message", False))
    thread_id = (message.message_thread_id or 0) if is_topic else 0
    return (message.chat_id, thread_id)


def get_effective_thread_id(message: Message) -> int | None:
    """Return message_thread_id only for real Telegram forum topics."""
    if getattr(message, "is_topic_message", False):
        return message.message_thread_id
    return None


async def is_user_admin_or_owner(
    message: Message, context: ContextTypes.DEFAULT_TYPE, owner_id: int | None = None
) -> bool:
    """Return True in private chats, or for group admins/creators/bot owner."""
    if not is_group_chat(message):
        return True
    user = message.from_user
    if user is None:
        return False
    if owner_id is not None and user.id == owner_id:
        return True
    if getattr(message, "sender_chat", None) and message.sender_chat.id == message.chat_id:
        return True
    try:
        member = await context.bot.get_chat_member(message.chat_id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


def is_group_chat(message: Message) -> bool:
    return message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


def get_author_name(message: Message) -> str:
    user = message.from_user
    if not user:
        return "User"
    name = (user.first_name or "").strip()
    if user.last_name:
        name = f"{name} {user.last_name.strip()}".strip()
    return name or (user.username or "User")


def is_reply_to_bot(message: Message, bot_id: int) -> bool:
    reply = message.reply_to_message
    if not reply or not reply.from_user:
        return False
    return reply.from_user.id == bot_id


def mentions_bot(message: Message, text: str) -> bool:
    """Return True if the message explicitly mentions @SHRGetChatbot."""
    if text and MENTION_TRIGGER_RE.search(text):
        return True
    entities = message.entities or message.caption_entities or ()
    for entity in entities:
        if entity.type == "mention" and text:
            mentioned = text[entity.offset : entity.offset + entity.length]
            if mentioned.lower() == f"@{BOT_USERNAME.lower()}":
                return True
    return False


BARE_MENTIONS_ONLY_RE = re.compile(r"^\s*(?:@[a-zA-Z0-9_]+\s*)+$")


def should_activate_in_group(message: Message, text: str, bot_id: int) -> bool:
    """Evaluate group activation rules without accidental substring triggers."""
    if is_reply_to_bot(message, bot_id):
        if text and BARE_MENTIONS_ONLY_RE.match(text) and not mentions_bot(message, text):
            return False
        return True
    if not text:
        return False
    if mentions_bot(message, text):
        return True
    if SHR_TRIGGER_RE.search(text):
        return True
    if STANDALONE_GREETING_RE.match(text):
        return True
    return False


def should_process_media_message(message: Message, caption: str, bot_id: int) -> bool:
    """Images and voice messages sent directly require explicit @mention or reply to bot."""
    if is_reply_to_bot(message, bot_id):
        return True
    return mentions_bot(message, caption)


def extract_image_info(message: Message) -> tuple[str, str | None, str] | None:
    """Return (file_id, fallback_mime, suffix) if message holds a photo or image document."""
    if message.photo:
        return (message.photo[-1].file_id, "image/jpeg", ".jpg")
    if message.document:
        doc = message.document
        mime = (doc.mime_type or "").lower()
        suffix = Path(doc.file_name or "").suffix.lower()
        if mime in SUPPORTED_IMAGE_MIMES or suffix in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}:
            return (doc.file_id, mime or None, suffix or ".jpg")
    return None


def extract_audio_info(message: Message) -> tuple[str, str, str] | None:
    """Return (file_id, mime_type, suffix) if message holds a voice note or audio file."""
    if message.voice:
        mime = (message.voice.mime_type or "audio/ogg").lower()
        return (message.voice.file_id, mime, ".ogg")
    if message.audio:
        audio = message.audio
        mime = (audio.mime_type or "").lower()
        suffix = Path(audio.file_name or "").suffix.lower()
        if not mime:
            ext_map = {
                ".mp3": "audio/mpeg",
                ".m4a": "audio/mp4",
                ".mp4": "audio/mp4",
                ".ogg": "audio/ogg",
                ".wav": "audio/wav",
                ".webm": "audio/webm",
                ".flac": "audio/flac",
                ".aac": "audio/aac",
            }
            mime = ext_map.get(suffix, "audio/mpeg")
        if mime == "audio/x-m4a":
            mime = "audio/mp4"
        return (audio.file_id, mime, suffix or ".mp3")
    return None


def strip_bot_mention(text: str) -> str:
    return MENTION_TRIGGER_RE.sub("", text).strip()


def get_short_greeting_reply(text: str, first_name: str) -> str:
    name = html.escape(first_name) if first_name else "there"
    if FAREWELL_RE.match(text):
        return f"Bye, {name}! Feel free to mention me or reply anytime."
    return f"Hey {name}! How can I help you today?"


def build_gemini_contents(
    history: list[ContextMessage],
    current_text: str,
    *,
    is_group: bool,
    author: str,
    reply_context: str | None = None,
    reply_is_from_bot: bool = False,
    inline_media: tuple[bytes, str] | None = None,
) -> list[dict[str, Any]]:
    """Build Gemini generateContent `contents` preserving role alternation and reply context."""
    merged: list[dict[str, Any]] = []

    def push_turn(role: str, text_part: str) -> None:
        if not text_part:
            return
        if merged and merged[-1]["role"] == role:
            merged[-1]["parts"][0]["text"] += "\n" + text_part
        else:
            merged.append({"role": role, "parts": [{"text": text_part}]})

    for item in history:
        push_turn(item.role, item.format_for_gemini(is_group))

    if reply_context:
        snippet = reply_context.strip()
        if len(snippet) > MAX_REPLY_SNIPPET_CHARS:
            snippet = snippet[:MAX_REPLY_SNIPPET_CHARS] + "..."
        if reply_is_from_bot:
            turn_note = (
                f'[The user is replying directly to your previous message:\n"{snippet}"]\n'
            )
        else:
            turn_note = (
                f'[The user is replying to an earlier message:\n"{snippet}"]\n'
            )
    else:
        turn_note = ""

    user_line = f"[{author}]: {current_text}" if (is_group and author) else current_text
    full_user_text = f"{turn_note}{user_line}".strip()

    user_parts: list[dict[str, Any]] = [{"text": full_user_text}]
    if inline_media is not None:
        media_bytes, mime_type = inline_media
        encoded = base64.b64encode(media_bytes).decode("ascii")
        user_parts.append(
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": encoded,
                }
            }
        )

    if merged and merged[-1]["role"] == "user" and inline_media is None:
        merged[-1]["parts"][0]["text"] += "\n" + full_user_text
    else:
        merged.append({"role": "user", "parts": user_parts})

    if merged and merged[0]["role"] == "model":
        merged.insert(0, {"role": "user", "parts": [{"text": "(Previous context)"}]})

    return merged


def strip_markdown_plain(text: str) -> str:
    """Strip common Markdown markers so raw ** / ### / * never leak in plain text."""
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*#{1,6}\s+(.+?)\s*#*$", r"\1", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[*+-]\s+", "• ", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"__(.+?)__", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"~~(.+?)~~", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"(?<!\*)\*([^\n*]+?)\*(?!\*)", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def markdown_to_telegram_html(text: str) -> str:
    """Safely convert common Markdown formatting to Telegram-compatible HTML."""
    code_blocks: list[str] = []

    def save_code_block(match: re.Match[str]) -> str:
        lang = (match.group(1) or "").strip()
        code = html.escape(match.group(2).strip("\n"))
        if lang and re.match(r"^[a-zA-Z0-9_+-]+$", lang):
            block = f'<pre><code class="language-{lang}">{code}</code></pre>'
        else:
            block = f"<pre>{code}</pre>"
        token = f"\x00CODEBLOCK{len(code_blocks)}\x00"
        code_blocks.append(block)
        return token

    text = re.sub(r"```([a-zA-Z0-9_+-]*)\n?(.*?)```", save_code_block, text, flags=re.DOTALL)

    inline_codes: list[str] = []

    def save_inline_code(match: re.Match[str]) -> str:
        code = html.escape(match.group(1))
        token = f"\x00INLINECODE{len(inline_codes)}\x00"
        inline_codes.append(f"<code>{code}</code>")
        return token

    text = re.sub(r"`([^`\n]+)`", save_inline_code, text)

    # Strip horizontal rules (---, ***, ___)
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)

    # Convert Markdown headings (# to ######) before escaping
    def convert_heading(match: re.Match[str]) -> str:
        heading = match.group(1).strip()
        heading = re.sub(r"\*\*(.+?)\*\*", r"\1", heading)
        heading = re.sub(r"__(.+?)__", r"\1", heading)
        return f"\x00HEADOPEN\x00{heading}\x00HEADCLOSE\x00"

    text = re.sub(r"^\s*#{1,6}\s+(.+?)\s*#*$", convert_heading, text, flags=re.MULTILINE)

    # Convert Markdown bullet lists (* item / - item / + item) to clean bullet character
    text = re.sub(r"^([ \t]*)[*+-]\s+", r"\1• ", text, flags=re.MULTILINE)

    text = html.escape(text)

    # Links [text](url)
    text = re.sub(
        r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        text,
    )

    # Bold (**text** and __text__)
    text = re.sub(r"\*\*([^\n]+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w])__([^\n]+?)__(?![\w])", r"<b>\1</b>", text)

    # Strikethrough (~~text~~)
    text = re.sub(r"~~([^\n]+?)~~", r"<s>\1</s>", text)

    # Italic (*text* and _text_ avoiding snake_case identifiers)
    text = re.sub(r"(?<!\*)\*([^\n*]+?)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w])_([^\n_]+?)_(?![\w])", r"<i>\1</i>", text)

    # Restore heading tags
    text = text.replace("\x00HEADOPEN\x00", "<b>").replace("\x00HEADCLOSE\x00", "</b>")

    # Clean up any leftover lone ** markers
    text = re.sub(r"\*\*", "", text)

    for idx, block in enumerate(inline_codes):
        text = text.replace(f"\x00INLINECODE{idx}\x00", block)
    for idx, block in enumerate(code_blocks):
        text = text.replace(f"\x00CODEBLOCK{idx}\x00", block)

    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def format_sources_html(sources: list[tuple[str, str]]) -> str:
    if not sources:
        return ""
    lines = ["\n\n<b>Sources:</b>"]
    for title, url in sources:
        safe_title = html.escape(title)
        safe_url = html.escape(url, quote=True)
        lines.append(f'• <a href="{safe_url}">{safe_title}</a>')
    return "\n".join(lines)


def split_message(text: str, limit: int = SAFE_CHUNK_LENGTH) -> list[str]:
    """Split long text into Telegram-safe chunks along natural boundaries."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n\n", 0, limit)
        if split_at == -1:
            split_at = remaining.rfind("\n", 0, limit)
        if split_at == -1:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at == -1 or split_at < limit // 4:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()

    if remaining:
        chunks.append(remaining)
    return chunks


_LANG_EXT_MAP = {
    "html": ("index.html", ".html"),
    "htm": ("index.html", ".html"),
    "markup": ("index.html", ".html"),
    "css": ("style.css", ".css"),
    "js": ("script.js", ".js"),
    "javascript": ("script.js", ".js"),
    "ts": ("script.ts", ".ts"),
    "typescript": ("script.ts", ".ts"),
    "py": ("script.py", ".py"),
    "python": ("script.py", ".py"),
    "json": ("data.json", ".json"),
    "sh": ("script.sh", ".sh"),
    "bash": ("script.sh", ".sh"),
    "shell": ("script.sh", ".sh"),
    "sql": ("query.sql", ".sql"),
    "xml": ("data.xml", ".xml"),
    "yaml": ("config.yaml", ".yaml"),
    "yml": ("config.yaml", ".yaml"),
    "md": ("notes.md", ".md"),
    "markdown": ("notes.md", ".md"),
    "c": ("main.c", ".c"),
    "cpp": ("main.cpp", ".cpp"),
    "java": ("Main.java", ".java"),
    "go": ("main.go", ".go"),
    "rs": ("main.rs", ".rs"),
    "php": ("index.php", ".php"),
}


def extract_downloadable_code_files_and_clean_text(
    raw_text: str,
) -> tuple[str, list[tuple[str, bytes]]]:
    """Extract large fenced code blocks as files and replace them with a clean 1-line note."""
    files: list[tuple[str, bytes]] = []
    used_names: dict[str, int] = {}

    def _replace_block(match: re.Match[str]) -> str:
        lang = (match.group(1) or "").strip().lower()
        code = match.group(2).strip("\n")
        if not code or len(files) >= 3:
            return match.group(0)
        is_full_html = bool(re.search(r"<!doctype\s+html|<html\b", code, re.IGNORECASE))
        line_count = code.count("\n") + 1
        if not (is_full_html or len(code) >= CODE_FILE_MIN_CHARS or line_count >= CODE_FILE_MIN_LINES):
            return match.group(0)
        base_name, ext = _LANG_EXT_MAP.get(lang, ("code.txt", ".txt"))
        if is_full_html and ext == ".txt":
            base_name, ext = "index.html", ".html"
        stem = Path(base_name).stem
        count = used_names.get(base_name, 0) + 1
        used_names[base_name] = count
        filename = base_name if count == 1 else f"{stem}_{count}{ext}"
        files.append((filename, code.encode("utf-8")))
        return f"\n\x00ATTACHNOTE{filename}\x00\n"

    cleaned = re.sub(r"```([a-zA-Z0-9_+-]*)\n?(.*?)```", _replace_block, raw_text, flags=re.DOTALL)
    return cleaned, files


def extract_downloadable_code_files(raw_text: str) -> list[tuple[str, bytes]]:
    """Backward-compatible wrapper returning only extracted code files."""
    _, files = extract_downloadable_code_files_and_clean_text(raw_text)
    return files


def split_html_preserving_pre(html_text: str, limit: int = SAFE_CHUNK_LENGTH) -> list[str]:
    """Split HTML into Telegram-safe chunks without breaking <pre><code> tags."""
    if len(html_text) <= limit:
        return [html_text]

    raw_chunks = split_message(html_text, limit=limit - 64)
    fixed: list[str] = []
    open_tag: str | None = None  # e.g. '<pre><code class="language-py">' or '<pre>'

    for chunk in raw_chunks:
        prefix = open_tag or ""
        current = prefix + chunk

        # Track the last unclosed <pre> (and optional <code>) in this chunk
        pre_opens = list(re.finditer(r'<pre>(?:<code class="language-[a-zA-Z0-9_+-]+">)?', current))
        pre_closes = list(re.finditer(r"(?:</code>)?</pre>", current))

        if len(pre_opens) > len(pre_closes):
            last_open = pre_opens[-1].group(0)
            close_seq = "</code></pre>" if "<code" in last_open else "</pre>"
            current += close_seq
            open_tag = last_open
        else:
            open_tag = None

        fixed.append(current)
    return fixed


async def send_safe_reply(
    message: Message,
    raw_text: str,
    sources: list[tuple[str, str]] | None = None,
) -> Message | None:
    """Send a formatted HTML reply, splitting long messages and falling back to plain text."""
    cleaned_text, code_files = extract_downloadable_code_files_and_clean_text(raw_text)
    html_body = markdown_to_telegram_html(cleaned_text)
    html_body = re.sub(
        r"\x00ATTACHNOTE([^\x00]+)\x00",
        lambda m: f"<i>Attached as <code>{html.escape(m.group(1))}</code></i>",
        html_body,
    )
    html_body += format_sources_html(sources or [])
    chunks = split_html_preserving_pre(html_body, limit=SAFE_CHUNK_LENGTH)
    last_sent: Message | None = None

    for idx, chunk in enumerate(chunks):
        reply_id = message.message_id if idx == 0 else None
        try:
            last_sent = await message.reply_text(
                chunk,
                parse_mode=ParseMode.HTML,
                reply_to_message_id=reply_id,
                disable_web_page_preview=True,
            )
        except BadRequest:
            plain_chunk = strip_markdown_plain(re.sub(r"<[^>]+>", "", html.unescape(chunk)))
            for plain_part in split_message(plain_chunk, limit=SAFE_CHUNK_LENGTH):
                last_sent = await message.reply_text(
                    plain_part,
                    reply_to_message_id=reply_id,
                    disable_web_page_preview=True,
                )
        except TelegramError as exc:
            logger.error("Failed to send Telegram reply: %s", exc)
            break

    # Attach standalone/large code blocks as downloadable files using BytesIO
    for filename, payload in code_files:
        try:
            buf = io.BytesIO(payload)
            buf.name = filename
            await message.reply_document(
                document=buf,
                filename=filename,
                caption=f"📄 {filename}",
            )
        except TelegramError as exc:
            logger.warning("Could not attach code file %s: %s", filename, exc)

    return last_sent


def detect_image_mime(file_path: Path, fallback_mime: str | None) -> str | None:
    """Validate and detect image MIME type."""
    if fallback_mime and fallback_mime.lower() in SUPPORTED_IMAGE_MIMES:
        return fallback_mime.lower()
    if HAS_PILLOW:
        try:
            with Image.open(file_path) as img:
                fmt = (img.format or "").upper()
                mapping = {
                    "JPEG": "image/jpeg",
                    "JPG": "image/jpeg",
                    "PNG": "image/png",
                    "WEBP": "image/webp",
                    "HEIC": "image/heic",
                    "HEIF": "image/heif",
                }
                return mapping.get(fmt)
        except (UnidentifiedImageError, OSError):
            return None
    suffix_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
    }
    return suffix_map.get(file_path.suffix.lower())


async def download_temp_file(
    context: ContextTypes.DEFAULT_TYPE,
    file_id: str,
    suffix: str,
    max_bytes: int,
) -> Path:
    """Download a Telegram file into a temporary file, enforcing a size cap."""
    tg_file = await context.bot.get_file(file_id)
    if tg_file.file_size and tg_file.file_size > max_bytes:
        raise ValueError("File exceeds maximum supported size.")

    fd, temp_path_str = tempfile.mkstemp(prefix="shr_bot_", suffix=suffix)
    os.close(fd)
    temp_path = Path(temp_path_str)
    try:
        await tg_file.download_to_drive(custom_path=str(temp_path))
        if temp_path.stat().st_size > max_bytes:
            raise ValueError("Downloaded file exceeds maximum supported size.")
        return temp_path
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def cleanup_temp_file(path: Path | None) -> None:
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Bot Runtime Container
# ---------------------------------------------------------------------------


@dataclass
class BotState:
    config: Config
    gemini: GeminiClient
    store: ConversationStore
    dedup: DeduplicationCache
    rate_limiter: RateLimiter
    media_queue: MediaProcessingQueue
    chat_registry: ChatRegistry
    storage: BotStorage


def get_state(context: ContextTypes.DEFAULT_TYPE) -> BotState:
    return context.bot_data["state"]


# ---------------------------------------------------------------------------
# Media Job Runners (Executed via FIFO Queue)
# ---------------------------------------------------------------------------


async def _run_image_job(
    *,
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    image_info: tuple[str, str | None, str],
    prompt: str,
) -> None:
    file_id, fallback_mime, suffix = image_info
    temp_path: Path | None = None
    try:
        temp_path = await download_temp_file(context, file_id, suffix, MAX_IMAGE_BYTES)
        mime_type = detect_image_mime(temp_path, fallback_mime)
        if not mime_type:
            await message.reply_text(
                "Sorry, that image format is not supported. Please send a JPEG, PNG, WebP, HEIC, or HEIF."
            )
            return
        image_bytes = temp_path.read_bytes()
    except ValueError:
        await message.reply_text(
            "That image is too large to process. Please send an image under 5 MB."
        )
        return
    except TelegramError as exc:
        logger.warning("Failed to download image from Telegram: %s", exc)
        await message.reply_text("I could not download that image. Please try again.")
        return
    finally:
        cleanup_temp_file(temp_path)

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=(image_bytes, mime_type),
        stored_user_note=f"[Image attached] {prompt}",
        use_search=False,
        already_rate_limited=True,
    )


async def _run_voice_job(
    *,
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    voice_message: Message,
    transcript_only: bool = False,
    extra_user_prompt: str | None = None,
) -> None:
    state = get_state(context)
    audio_info = extract_audio_info(voice_message)
    if not audio_info:
        return
    file_id, mime_type, suffix = audio_info

    if mime_type not in SUPPORTED_AUDIO_MIMES:
        await message.reply_text(
            "Sorry, that audio format is not supported."
        )
        return

    temp_path: Path | None = None
    try:
        temp_path = await download_temp_file(
            context, file_id, suffix, MAX_AUDIO_BYTES
        )
        audio_bytes = temp_path.read_bytes()
    except ValueError:
        await message.reply_text(
            "That voice message is too large to process. Please send a voice note under 5 MB."
        )
        return
    except TelegramError as exc:
        logger.warning("Failed to download voice message from Telegram: %s", exc)
        await message.reply_text("I could not download that voice message. Please try again.")
        return
    finally:
        cleanup_temp_file(temp_path)

    # Direct multimodal audio handling when user asks a custom request (e.g. music/lyrics)
    if not transcript_only and extra_user_prompt:
        await _process_ai_turn(
            message=message,
            context=context,
            user_text=(
                f"Listen to this audio clip (speech, music, or sound) and fulfill the user's request:\n"
                f"{extra_user_prompt}"
            ),
            inline_media=(audio_bytes, mime_type),
            use_search=False,
            stored_user_note=f"[Audio request] {extra_user_prompt}",
            already_rate_limited=True,
        )
        return

    try:
        transcript = await state.gemini.transcribe_audio(audio_bytes, mime_type)
    except GeminiAPIError as exc:
        logger.error("Voice transcription failed: %s", exc)
        await message.reply_text(
            "I could not transcribe that voice message right now. Please try again later."
        )
        return

    if not transcript or transcript.strip() == "[UNINTELLIGIBLE]":
        await message.reply_text(
            "I could not clearly hear what was said in that voice message. Please try again."
        )
        return

    if transcript_only:
        safe_transcript = html.escape(transcript)
        sent_msg = await send_safe_reply(
            message,
            f"**Transcription:**\n{transcript}",
        )
        # Keep the transcript in conversation context for natural follow-up replies
        key = build_context_key(message)
        author = get_author_name(message)
        async with state.store.get_lock(key):
            state.store.append_turn(
                key,
                ContextMessage(
                    role="user",
                    text=f"[Voice message] {transcript}",
                    author=author,
                    message_id=voice_message.message_id,
                ),
                ContextMessage(
                    role="model",
                    text=f"Transcription: {transcript}",
                    author=BOT_NAME,
                    message_id=sent_msg.message_id if sent_msg else None,
                ),
            )
        _ = safe_transcript  # kept clear for readability
        return

    combined_prompt = transcript
    if extra_user_prompt:
        combined_prompt = f"Voice transcription: \"{transcript}\"\n\nUser request: {extra_user_prompt}"

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=combined_prompt,
        inline_media=None,
        stored_user_note=f"[Voice message] {combined_prompt}",
        use_search=False,
        already_rate_limited=True,
    )


# ---------------------------------------------------------------------------
# Command Handlers
# ---------------------------------------------------------------------------


def build_start_keyboard(
    privacy_policy_url: str,
    donate_url: str = "",
    updates_channel_url: str = "",
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                "➕ Add to Group",
                url=f"https://t.me/{BOT_USERNAME}?startgroup=true",
            ),
            InlineKeyboardButton(
                "👤 Developer",
                url="https://github.com/shrshzd",
            ),
        ]
    ]
    extra_row: list[InlineKeyboardButton] = []
    upd = updates_channel_url.strip()
    if upd.startswith(("https://", "http://")):
        extra_row.append(InlineKeyboardButton("Updates", url=upd))
    don = donate_url.strip()
    if don.startswith(("https://", "http://")):
        extra_row.append(InlineKeyboardButton("Support / Donate", url=don))
    if extra_row:
        rows.append(extra_row)
    policy_url = privacy_policy_url.strip()
    if policy_url.startswith(("https://", "http://")):
        rows.append([InlineKeyboardButton("🔒 Privacy Policy", url=policy_url)])
    return InlineKeyboardMarkup(rows)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return

    state = get_state(context)
    reply_markup = build_start_keyboard(
        state.config.privacy_policy_url,
        donate_url=state.config.donate_url,
        updates_channel_url=state.config.updates_channel_url,
    )

    if START_IMAGE_PATH.is_file():
        try:
            with START_IMAGE_PATH.open("rb") as photo_file:
                await message.reply_photo(
                    photo=photo_file,
                    caption=START_MESSAGE_HTML,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
            return
        except TelegramError as exc:
            logger.warning("Could not send start.jpg with caption, falling back to text: %s", exc)

    await message.reply_text(
        START_MESSAGE_HTML,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
        disable_web_page_preview=True,
    )



HELP_HOME_HTML = (
    "<b>SHR Get Chatbot v2.0 Help</b>\n\n"
    "Pick a category below to see its commands:"
)

HELP_CATEGORIES: dict[str, tuple[str, str]] = {
    "ai": (
        "AI &amp; Search",
        "<b>AI &amp; Search Commands</b>\n\n"
        "/ask - Ask anything (or reply to an image)\n"
        "/detail - Explain a topic or message in detail\n"
        "/summary - Summarize recent chat, msg, or audio\n"
        "/search - Search the web with sources\n"
        "/transcript - Transcribe voice or audio\n"
        "/specs - Tech specs for any device\n"
        "/codename - Device codename lookup\n"
        "/whatis - Explain a tech term simply\n"
        "/reset - Clear 50-msg chat memory (admin in groups)",
    ),
    "extras": (
        "Extras &amp; Fun",
        "<b>Extras &amp; Fun Commands</b>\n\n"
        "/speak - Text (or reply) to voice note (600 chars)\n"
        "/q or /quote - Turn replied message into sticker\n"
        "/roast - Savage comedic roast\n"
        "<code>SHR react 👍</code> - React to a message (10s cooldown)\n"
        "/donate - Support hosting (if configured)\n"
        "/ping - Check bot status\n"
        "/privacy - Privacy Policy",
    ),
    "mod": (
        "Moderation",
        "<b>Group Moderation (Admin Only)</b>\n\n"
        "/warn - Warn user (3 warns = auto ban)\n"
        "/warns - Check user warnings\n"
        "/resetwarns - Clear user warnings\n"
        "/mute - Mute user (e.g. <code>/mute 10m</code>)\n"
        "/unmute - Unmute user\n"
        "/ban - Ban user\n"
        "/dban - Ban user and delete replied message\n"
        "/unban - Unban user\n"
        "/kick - Kick user\n"
        "/del - Delete replied message\n"
        "/antispam on|off - Block duplicate spam only\n"
        "/antilink on|off - Block links\n"
        "/setrules / /rules - Manage group rules\n"
        "/setwelcome - Custom join message (<code>{name}</code>)\n"
        "/resetdata - Clear saved DB data by scope\n"
        "/id - Show chat, user, or replied user ID",
    ),
    "remind": (
        "Reminders",
        "<b>Reminders (Saved on Disk)</b>\n\n"
        "/remind - Set reminder (e.g. <code>/remind 15m tea</code>)\n"
        "/remindlist - List your active reminders\n"
        "/delremind - Delete your own reminder by ID\n\n"
        "Units: <code>s</code>, <code>m</code>, <code>h</code>, <code>d</code>, <code>w</code>",
    ),
    "games": (
        "Games",
        "<b>Card Collection Game (SFW)</b>\n\n"
        "/games on|off - Toggle spawns (admin, default OFF)\n"
        "/collect - Claim card when prompt says /collect\n"
        "/guess - Claim card when prompt says /guess\n"
        "/collection - View your cards in this group\n"
        "/top - Group leaderboard",
    ),
}


def _build_help_keyboard(active: str | None = None) -> InlineKeyboardMarkup:
    if active is None:
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton("AI", callback_data="help:ai"),
                InlineKeyboardButton("Extras", callback_data="help:extras"),
                InlineKeyboardButton("Mod", callback_data="help:mod"),
            ],
            [
                InlineKeyboardButton("Remind", callback_data="help:remind"),
                InlineKeyboardButton("Games", callback_data="help:games"),
            ],
        ])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Back to Categories", callback_data="help:home")]
    ])


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show interactive categorized command help."""
    message = update.effective_message
    if not message:
        return
    await message.reply_text(
        HELP_HOME_HTML,
        parse_mode=ParseMode.HTML,
        reply_markup=_build_help_keyboard(None),
    )


async def help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline button taps on /help menu."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()
    key = query.data.split(":", 1)[1] if ":" in query.data else "home"
    if key == "home" or key not in HELP_CATEGORIES:
        text = HELP_HOME_HTML
        markup = _build_help_keyboard(None)
    else:
        _, text = HELP_CATEGORIES[key]
        markup = _build_help_keyboard(key)
    try:
        await query.edit_message_text(
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
    except BadRequest:
        pass


async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    start = time.perf_counter()
    sent = await message.reply_text("Checking availability...")
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    await sent.edit_text(
        f"<b>{BOT_NAME}</b> is online.\nResponse latency: <code>{elapsed_ms} ms</code>",
        parse_mode=ParseMode.HTML,
    )


async def cmd_privacy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    policy_url = state.config.privacy_policy_url.strip()

    body = (
        "🔒 <b>Your Privacy Matters!</b>\n\n"
        "Want to know how SHR Get Chatbot handles your messages, conversation context, "
        "images and voice inputs?\n\n"
        "Our Privacy Policy explains how your information is processed, which external "
        "services are involved and how temporary conversation context is handled.\n\n"
        "Take a moment to read it."
    )
    if policy_url.startswith(("https://", "http://")):
        safe_url = html.escape(policy_url, quote=True)
        body += f'\n\n📄 <a href="{safe_url}">Read Our Privacy Policy</a>'
    else:
        body += "\n\n📄 Privacy Policy link is currently not configured."

    await message.reply_text(
        body,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=False,
    )


async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    question = " ".join(context.args).strip() if context.args else ""
    reply_msg = message.reply_to_message

    # Explicit image trigger: replying to a photo or image document with /ask
    if reply_msg is not None:
        image_info = extract_image_info(reply_msg)
        if image_info is not None:
            user_id = message.from_user.id if message.from_user else message.chat_id
            if not state.rate_limiter.allow(user_id):
                await message.reply_text(
                    "You are sending messages too quickly. Please wait a moment and try again."
                )
                return
            prompt = question or "Analyze this image and describe what you see clearly."
            await state.media_queue.enqueue(
                message,
                lambda: _run_image_job(
                    message=message,
                    context=context,
                    image_info=image_info,
                    prompt=prompt,
                ),
            )
            return

    if not question:
        await message.reply_text(
            "Please include your question after /ask, or reply to an image with /ask.\n"
            "Example: <code>/ask How do I check disk space in Linux?</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=question,
        inline_media=None,
        use_search=False,
    )


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    if not state.config.enable_web_search:
        await message.reply_text("Web search is currently disabled.")
        return

    query = " ".join(context.args).strip() if context.args else ""
    if not query and message.reply_to_message:
        query = (
            message.reply_to_message.text or message.reply_to_message.caption or ""
        ).strip()

    if not query:
        await message.reply_text(
            "Please include your search query after /search.\n"
            "Example: <code>/search latest Python release notes</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=query,
        inline_media=None,
        stored_user_note=f"/search {query}",
        use_search=True,
    )



async def track_chat_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Record chat IDs for /broadcast and cache usernames for moderation targets."""
    chat = update.effective_chat
    if chat is None:
        return
    state = get_state(context)
    if chat.type in (ChatType.PRIVATE, ChatType.GROUP, ChatType.SUPERGROUP):
        await state.chat_registry.add(chat.id, str(chat.type))
    user = update.effective_user
    if user is not None and not user.is_bot:
        full_name = " ".join(p for p in (user.first_name or "", user.last_name or "") if p).strip()
        try:
            state.storage.cache_user(
                chat_id=chat.id,
                user_id=user.id,
                username=user.username,
                full_name=full_name or user.username or str(user.id),
            )
        except Exception as exc:
            logger.debug("User cache update failed: %s", exc)


async def handle_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove chats where the bot was removed or blocked."""
    member_update = update.my_chat_member
    if member_update is None:
        return
    chat = member_update.chat
    new_status = member_update.new_chat_member.status
    state = get_state(context)
    if new_status in ("left", "kicked"):
        await state.chat_registry.remove(chat.id)
    elif chat.type in (ChatType.PRIVATE, ChatType.GROUP, ChatType.SUPERGROUP):
        await state.chat_registry.add(chat.id, str(chat.type))


async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Owner-only broadcast command (usable from bot PM) to all tracked groups and PMs."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat:
        return

    state = get_state(context)
    owner_id = state.config.owner_id
    if owner_id is None or user.id != owner_id:
        return
    if chat.type != ChatType.PRIVATE:
        await message.reply_text("Please use /broadcast inside my private chat (PM).")
        return

    reply_msg = message.reply_to_message
    broadcast_text = (
        re.sub(r"^/broadcast(?:@\w+)?\s*", "", message.text, count=1, flags=re.IGNORECASE).strip()
        if message.text
        else ""
    )
    if not broadcast_text and reply_msg is None:
        pms, groups = state.chat_registry.counts()
        await message.reply_text(
            "<b>Usage:</b>\n"
            "• <code>/broadcast Your message here</code>\n"
            "• Reply to any message (text, photo, video, etc.) with <code>/broadcast</code>\n\n"
            f"Tracked chats: <b>{pms}</b> PMs, <b>{groups}</b> groups.",
            parse_mode=ParseMode.HTML,
        )
        return

    targets = state.chat_registry.all_targets()
    if not targets:
        await message.reply_text("No tracked chats found yet.")
        return

    status_msg = await message.reply_text(f"📢 Broadcasting to {len(targets)} chats...")
    sent = 0
    failed = 0
    removed = 0

    for target_id, _target_type in targets:
        try:
            if reply_msg is not None:
                await context.bot.copy_message(
                    chat_id=target_id,
                    from_chat_id=reply_msg.chat_id,
                    message_id=reply_msg.message_id,
                )
            else:
                await context.bot.send_message(
                    chat_id=target_id,
                    text=broadcast_text,
                    disable_web_page_preview=True,
                )
            sent += 1
        except RetryAfter as exc:
            wait_time = float(exc.retry_after) + 1.0
            logger.warning("Broadcast hit RetryAfter; sleeping %.1fs.", wait_time)
            await asyncio.sleep(wait_time)
            try:
                if reply_msg is not None:
                    await context.bot.copy_message(
                        chat_id=target_id,
                        from_chat_id=reply_msg.chat_id,
                        message_id=reply_msg.message_id,
                    )
                else:
                    await context.bot.send_message(
                        chat_id=target_id,
                        text=broadcast_text,
                        disable_web_page_preview=True,
                    )
                sent += 1
            except (Forbidden, BadRequest):
                await state.chat_registry.remove(target_id)
                removed += 1
            except TelegramError:
                failed += 1
        except ChatMigrated as exc:
            await state.chat_registry.migrate(target_id, exc.new_chat_id)
            try:
                if reply_msg is not None:
                    await context.bot.copy_message(
                        chat_id=exc.new_chat_id,
                        from_chat_id=reply_msg.chat_id,
                        message_id=reply_msg.message_id,
                    )
                else:
                    await context.bot.send_message(
                        chat_id=exc.new_chat_id,
                        text=broadcast_text,
                        disable_web_page_preview=True,
                    )
                sent += 1
            except TelegramError:
                failed += 1
        except Forbidden:
            await state.chat_registry.remove(target_id)
            removed += 1
        except TelegramError as exc:
            logger.warning("Broadcast failed for chat %s: %s", target_id, type(exc).__name__)
            failed += 1

        await asyncio.sleep(BROADCAST_DELAY_SECONDS)

    summary = (
        "📢 <b>Broadcast complete.</b>\n"
        f"• Sent: <b>{sent}</b>\n"
        f"• Failed: <b>{failed}</b>\n"
        f"• Removed (blocked/left): <b>{removed}</b>"
    )
    try:
        await status_msg.edit_text(summary, parse_mode=ParseMode.HTML)
    except TelegramError:
        await message.reply_text(summary, parse_mode=ParseMode.HTML)


async def cmd_detail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Explain a topic or replied-to message in clear, thorough detail."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    raw_arg = (
        re.sub(r"^/detail(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    )
    reply_msg = message.reply_to_message
    reply_text = (reply_msg.text or reply_msg.caption or "").strip() if reply_msg else ""

    if raw_arg and reply_text:
        prompt = (
            f'Explain this in thorough, clear, well-structured detail (focus on: {raw_arg}):\n\n"{reply_text}"'
        )
    elif raw_arg:
        prompt = f"Explain the following in thorough, clear, well-structured detail:\n\n{raw_arg}"
    elif reply_text:
        prompt = f'Explain this message in thorough, clear, well-structured detail:\n\n"{reply_text}"'
    else:
        await message.reply_text(
            "Please include a topic after /detail or reply to a message with /detail.\n"
            "Example: <code>/detail how TCP handshake works</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=False,
        allow_auto_search=not bool(reply_text),
        stored_user_note=f"/detail {raw_arg or reply_text[:120]}",
    )


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Clear the current chat or forum topic's temporary 50-message RAM context."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not await is_user_admin_or_owner(message, context, state.config.owner_id):
        await message.reply_text("Only group admins can use /reset here.")
        return
    key = build_context_key(message)
    async with state.store.get_lock(key):
        removed = state.store.clear(key)
    await message.reply_text(
        f"Conversation context cleared ({removed} messages removed from memory)."
    )


async def cmd_resetdata(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin-only command to clear saved SQLite group data by scope."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not await is_user_admin_or_owner(message, context, state.config.owner_id):
        await message.reply_text("Only group admins can use /resetdata.")
        return
    args = context.args or []
    scope = (args[0].strip().lower() if args else "all")
    valid = {"all", "warns", "settings", "games", "reminders"}
    if scope not in valid:
        await message.reply_text(
            "Usage: <code>/resetdata [all|warns|settings|games|reminders]</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    counts = state.storage.clear_group_data(message.chat_id, scope=scope)
    if not counts:
        await message.reply_text(f"No saved data found for scope: {scope}.")
        return
    summary = ", ".join(f"{k}: {v}" for k, v in counts.items())
    await message.reply_text(f"Cleared saved data ({scope}): {summary}.")


async def cmd_summary(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Summarize the current chat/topic 50-message RAM context or a replied-to message/audio."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    reply_msg = message.reply_to_message
    if reply_msg is not None and extract_audio_info(reply_msg) is not None:
        user_id = message.from_user.id if message.from_user else message.chat_id
        if not state.rate_limiter.allow(user_id):
            await message.reply_text(
                "You are sending messages too quickly. Please wait a moment and try again."
            )
            return
        await state.media_queue.enqueue(
            message,
            lambda: _run_voice_job(
                message=message,
                context=context,
                voice_message=reply_msg,
                transcript_only=False,
                extra_user_prompt="Summarize the key points of this audio concisely.",
            ),
        )
        return

    reply_text = (reply_msg.text or reply_msg.caption or "").strip() if reply_msg else ""
    if reply_text:
        prompt = (
            "Provide a clear, concise bullet-point summary of this message:\n\n"
            f'"{reply_text}"'
        )
        note = "/summary (replied message)"
    else:
        key = build_context_key(message)
        history = state.store.get_history(key)
        if not history:
            await message.reply_text(
                "No recent messages in memory to summarize yet. Reply to a message with /summary or chat a bit first."
            )
            return
        lines = []
        for item in history[-50:]:
            speaker = item.author or ("Bot" if item.role == "model" else "User")
            lines.append(f"{speaker}: {item.text}")
        convo_blob = "\n".join(lines)
        prompt = (
            "Summarize the key topics, decisions, and takeaways from this recent chat conversation "
            "in concise bullet points:\n\n"
            f"{convo_blob}"
        )
        note = "/summary (recent chat)"

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=False,
        allow_auto_search=False,
        stored_user_note=note,
    )


def _is_owner_roast_target(
    target_text: str,
    target_user_id: int | None,
    owner_id: int | None,
) -> bool:
    if owner_id is not None and target_user_id == owner_id:
        return True
    if target_text and OWNER_ROAST_IMMUNE_PATTERNS.search(target_text):
        return True
    return False


async def cmd_roast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Generate a sharp, savage comedic roast with hardcoded owner immunity."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    raw_target = re.sub(r"^/roast(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    reply_msg = message.reply_to_message
    reply_is_self = bool(
        reply_msg is not None
        and reply_msg.from_user
        and message.from_user
        and reply_msg.from_user.id == message.from_user.id
    )
    reply_is_bot = bool(reply_msg is not None and is_reply_to_bot(message, context.bot.id))
    explicit_target_override = bool(
        raw_target
        and (
            raw_target.startswith("@")
            or reply_is_self
            or reply_is_bot
        )
    )

    if reply_msg is not None and not explicit_target_override:
        target_user = reply_msg.from_user
        target_name = get_author_name(reply_msg)
        target_handle = f"@{target_user.username}" if (target_user and target_user.username) else ""
        if _is_owner_roast_target(
            f"{target_name} {target_handle}",
            target_user.id if target_user else None,
            state.config.owner_id,
        ):
            await message.reply_text(random.choice(OWNER_IMMUNITY_REPLIES))
            return
        reply_text = (reply_msg.text or reply_msg.caption or "").strip()
        prompt = (
            f"Deliver one sharp, savage, brutally funny comedic roast targeting {target_name} (2-4 punchy sentences). "
            "Use clever wit and stinging punchlines. Strictly no slurs, hate speech, threats, body-shaming, or real harassment."
        )
        if reply_text:
            prompt += f'\n\nTheir message: "{reply_text}"'
        if raw_target:
            prompt += f"\nExtra context: {raw_target}"
        note = f"/roast {target_name}"
    elif raw_target:
        if _is_owner_roast_target(raw_target, None, state.config.owner_id):
            await message.reply_text(random.choice(OWNER_IMMUNITY_REPLIES))
            return
        prompt = (
            f"Deliver one sharp, savage, brutally funny comedic roast targeting {raw_target} (2-4 punchy sentences). "
            "Use clever wit and stinging punchlines. Strictly no slurs, hate speech, threats, body-shaming, or real harassment."
        )
        note = f"/roast {raw_target}"
    else:
        await message.reply_text(
            "Reply to someone's message with /roast or type <code>/roast name</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=False,
        allow_auto_search=False,
        stored_user_note=note,
    )


async def cmd_specs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Look up concise technical specs for any phone, tablet, laptop, or gadget."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return
    query = re.sub(r"^/specs(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    if not query:
        await message.reply_text(
            "Usage: <code>/specs device name</code>\nExample: <code>/specs Pixel 9a</code> or <code>/specs Poco F6</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    prompt = (
        f"Give a clean, compact tech spec sheet for: {query}. "
        "Include chipset, display, RAM/storage options, cameras, battery/charging, OS, and launch year (if known). "
        "Keep it crisp and easy to scan."
    )
    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=state.config.enable_web_search,
        stored_user_note=f"/specs {query}",
    )


async def cmd_codename(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Look up the internal codename (or device name from a codename) for any device."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return
    query = re.sub(r"^/codename(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    if not query:
        await message.reply_text(
            "Usage: <code>/codename device or codename</code>\nExample: <code>/codename Pixel 8</code> or <code>/codename vermeer</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    prompt = (
        f"Identify the internal hardware codename and matching device model(s) for: {query}. "
        "Cover any brand (Xiaomi, Google Pixel, OnePlus, Samsung, Nothing, Motorola, Apple, etc.). "
        "Keep it short and accurate, and say clearly if not verified."
    )
    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=state.config.enable_web_search,
        stored_user_note=f"/codename {query}",
    )


async def cmd_whatis(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Explain any tech, hardware, Android, Linux, or networking term simply."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return
    query = re.sub(r"^/whatis(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    if not query and message.reply_to_message:
        query = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()[:200]
    if not query:
        await message.reply_text(
            "Usage: <code>/whatis term</code>\nExample: <code>/whatis GSI</code> or <code>/whatis bootloader unlock</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    prompt = (
        f"Explain what '{query}' means in plain, clear language (1 short paragraph plus 2-3 quick bullets if helpful). "
        "Focus on practical meaning for regular users and tech enthusiasts."
    )
    await _process_ai_turn(
        message=message,
        context=context,
        user_text=prompt,
        inline_media=None,
        use_search=False,
        allow_auto_search=False,
        stored_user_note=f"/whatis {query[:80]}",
    )


async def cmd_donate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show optional support/donation info when DONATE_URL is configured."""
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    url = state.config.donate_url.strip()
    if not url.startswith(("https://", "http://")):
        await message.reply_text(
            "No donation link is configured right now. Sharing the bot with your friends helps a lot!"
        )
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("Support SHR Get Chatbot", url=url)]])
    await message.reply_text(
        "If SHR Get Chatbot helps your group, you can support hosting and uptime below.",
        reply_markup=kb,
    )


async def cmd_transcript(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    reply_msg = message.reply_to_message
    if not reply_msg or extract_audio_info(reply_msg) is None:
        await message.reply_text(
            "Please reply to a voice message or audio file with /transcript to transcribe it."
        )
        return

    user_id = message.from_user.id if message.from_user else message.chat_id
    if not state.rate_limiter.allow(user_id):
        await message.reply_text(
            "You are sending messages too quickly. Please wait a moment and try again."
        )
        return

    await state.media_queue.enqueue(
        message,
        lambda: _run_voice_job(
            message=message,
            context=context,
            voice_message=reply_msg,
            transcript_only=True,
        ),
    )


# ---------------------------------------------------------------------------
# Message & Event Handlers
# ---------------------------------------------------------------------------


async def handle_new_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.new_chat_members:
        return
    bot_id = context.bot.id
    joined_names = []
    for member in message.new_chat_members:
        if member.id == bot_id:
            await message.reply_text(
                f"Thanks for adding <b>{BOT_NAME}</b>! Mention SHR, @SHRGetChatbot, "
                "use /ask, /search, /transcript, or reply to any of my messages whenever you need help.",
                parse_mode=ParseMode.HTML,
            )
            return
        name = (member.first_name or "friend").strip()
        joined_names.append(html.escape(name))

    if joined_names:
        names_str = ", ".join(joined_names)
        state = get_state(context)
        custom_welcome = state.storage.get_group_settings(message.chat_id).welcome_text.strip()
        if custom_welcome:
            rendered = html.escape(custom_welcome).replace("{name}", f"<b>{names_str}</b>")
            await message.reply_text(rendered, parse_mode=ParseMode.HTML)
        else:
            await message.reply_text(
                f"Welcome to the group, <b>{names_str}</b>! Glad to have you here. "
                "If you ever need help, mention SHR or use /ask.",
                parse_mode=ParseMode.HTML,
            )


async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.text:
        return
    if message.from_user and message.from_user.id == context.bot.id:
        return

    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    text = message.text.strip()
    if not text:
        return

    # v2.0 Moderation check (duplicate-only anti-spam + anti-link)
    if await moderation.check_group_moderation(message, context, text):
        return

    # v2.0 Card game passive spawn counter (only when /games on)
    await games.maybe_spawn_card_on_message(message, context)

    # v2.0 Restricted emoji reaction trigger (`SHR react <emoji>`)
    if await extras.maybe_handle_react_trigger(message, context, text):
        return

    bot_id = context.bot.id
    has_mention = mentions_bot(message, text)
    reply_msg = message.reply_to_message

    # If user explicitly mentions @SHRGetChatbot or uses the SHR wake word while replying
    # to an image or voice/audio message, route that replied-to media through the FIFO queue.
    has_shr_wake = bool(SHR_TRIGGER_RE.search(text))
    if (has_mention or has_shr_wake) and reply_msg is not None:
        image_info = extract_image_info(reply_msg)
        if image_info is not None:
            user_id = message.from_user.id if message.from_user else message.chat_id
            if not state.rate_limiter.allow(user_id):
                await message.reply_text(
                    "You are sending messages too quickly. Please wait a moment and try again."
                )
                return
            cleaned_prompt = strip_bot_mention(text)
            cleaned_prompt = re.sub(r"^\s*shr[,:\s-]*", "", cleaned_prompt, flags=re.IGNORECASE).strip()
            prompt = cleaned_prompt or "Analyze this image and describe what you see clearly."
            await state.media_queue.enqueue(
                message,
                lambda: _run_image_job(
                    message=message,
                    context=context,
                    image_info=image_info,
                    prompt=prompt,
                ),
            )
            return

        if extract_audio_info(reply_msg) is not None:
            user_id = message.from_user.id if message.from_user else message.chat_id
            if not state.rate_limiter.allow(user_id):
                await message.reply_text(
                    "You are sending messages too quickly. Please wait a moment and try again."
                )
                return
            cleaned_extra = strip_bot_mention(text)
            cleaned_extra = re.sub(r"^\s*shr[,:\s-]*", "", cleaned_extra, flags=re.IGNORECASE).strip()
            extra = cleaned_extra or None
            await state.media_queue.enqueue(
                message,
                lambda: _run_voice_job(
                    message=message,
                    context=context,
                    voice_message=reply_msg,
                    transcript_only=False,
                    extra_user_prompt=extra,
                ),
            )
            return

    group = is_group_chat(message)
    if group:
        # Never let the AI chat model hallucinate answers for active card game spawns
        if reply_msg is not None:
            spawn_cmd = games.get_active_spawn_claim_command(message.chat_id, reply_msg.message_id)
            if spawn_cmd is not None:
                await message.reply_text(
                    f"Use <code>/{spawn_cmd} &lt;name&gt;</code> to claim this card!",
                    parse_mode=ParseMode.HTML,
                )
                return
            reply_from_bot = bool(reply_msg.from_user and reply_msg.from_user.id == bot_id)
            reply_body = (reply_msg.text or reply_msg.caption or "")
            if reply_from_bot and reply_body.startswith("A new character appeared!"):
                return
        if not should_activate_in_group(message, text, bot_id):
            return
        if not is_reply_to_bot(message, bot_id) and STANDALONE_GREETING_RE.match(text):
            first_name = message.from_user.first_name if message.from_user else ""
            await message.reply_text(
                get_short_greeting_reply(text, first_name),
                parse_mode=ParseMode.HTML,
            )
            return
        cleaned = strip_bot_mention(text)
        if not cleaned:
            await message.reply_text("Yes? How can I help you?")
            return
        text = cleaned

    await _process_ai_turn(
        message=message,
        context=context,
        user_text=text,
        inline_media=None,
        use_search=False,
    )


async def handle_photo_or_image_doc(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    message = update.effective_message
    if not message:
        return
    if message.from_user and message.from_user.id == context.bot.id:
        return

    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    caption = (message.caption or "").strip()
    # Explicit image trigger: @SHRGetChatbot in caption OR direct reply to bot
    if not should_process_media_message(message, caption, context.bot.id):
        return

    image_info = extract_image_info(message)
    if image_info is None:
        return

    user_id = message.from_user.id if message.from_user else message.chat_id
    if not state.rate_limiter.allow(user_id):
        await message.reply_text(
            "You are sending messages too quickly. Please wait a moment and try again."
        )
        return

    prompt = strip_bot_mention(caption) or "Analyze this image and describe what you see clearly."
    await state.media_queue.enqueue(
        message,
        lambda: _run_image_job(
            message=message,
            context=context,
            image_info=image_info,
            prompt=prompt,
        ),
    )


async def handle_voice_message(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    message = update.effective_message
    if not message or extract_audio_info(message) is None:
        return
    if message.from_user and message.from_user.id == context.bot.id:
        return

    state = get_state(context)
    if not state.dedup.mark_if_new(message.chat_id, message.message_id):
        return

    caption = (message.caption or "").strip()
    has_transcript_cmd = bool(re.match(r"^/transcript(?:@\w+)?\b", caption, re.IGNORECASE))
    # Explicit trigger: /transcript in caption, @SHRGetChatbot in caption, OR direct reply to bot
    if not has_transcript_cmd and not should_process_media_message(message, caption, context.bot.id):
        return

    user_id = message.from_user.id if message.from_user else message.chat_id
    if not state.rate_limiter.allow(user_id):
        await message.reply_text(
            "You are sending messages too quickly. Please wait a moment and try again."
        )
        return

    cleaned_caption = re.sub(r"^/transcript(?:@\w+)?\s*", "", caption, flags=re.IGNORECASE).strip()
    extra = strip_bot_mention(cleaned_caption) or None
    await state.media_queue.enqueue(
        message,
        lambda: _run_voice_job(
            message=message,
            context=context,
            voice_message=message,
            transcript_only=has_transcript_cmd and not extra,
            extra_user_prompt=extra,
        ),
    )


async def handle_unsupported_attachment(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    message = update.effective_message
    if not message:
        return
    if message.from_user and message.from_user.id == context.bot.id:
        return
    if is_group_chat(message) and not is_reply_to_bot(message, context.bot.id):
        return
    await message.reply_text(
        "I currently support text messages, images (photos and image documents up to 5 MB), "
        "and voice messages (up to 5 MB)."
    )


# ---------------------------------------------------------------------------
# Core Conversational Turn Execution
# ---------------------------------------------------------------------------


def _build_ddg_query_and_timelimit(
    user_text: str,
    reply_context: str | None = None,
) -> tuple[str, str | None]:
    """Build a cleaner DuckDuckGo query and optional recency timelimit."""
    raw = user_text.strip()
    if _TIMELIMIT_DAY_RE.search(raw):
        timelimit: str | None = "d"
    elif _TIMELIMIT_WEEK_RE.search(raw):
        timelimit = "w"
    elif _TIMELIMIT_MONTH_RE.search(raw):
        timelimit = "m"
    elif _TIMELIMIT_YEAR_RE.search(raw):
        timelimit = "y"
    else:
        timelimit = None

    cleaned = _SEARCH_FILLER_RE.sub(" ", raw)
    cleaned = re.sub(r"[?!.,;:]+", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) < 3:
        cleaned = " ".join(re.sub(r"[?!]+", " ", raw).split())

    if reply_context and len(raw.split()) <= 8:
        short_ctx = " ".join(reply_context.split()[:12])
        cleaned = f"{short_ctx} {cleaned}".strip()

    if (
        timelimit in ("d", "w", "m", "y")
        and not _SEARCH_YEAR_RE.search(cleaned)
        and re.search(
            r"\b(latest|newest|recent|current|today|aaj|this\s+year|release|released|"
            r"news|khabar|update|updates|box\s+office|review|reviews|reaction|reactions)\b",
            raw,
            re.IGNORECASE,
        )
    ):
        cleaned = f"{cleaned} {datetime.now(timezone.utc).year}"

    return cleaned, timelimit


def _duckduckgo_search_sync(
    query: str,
    max_results: int = 5,
    timelimit: str | None = None,
) -> list[tuple[str, str, str]]:
    """Run a DuckDuckGo text search synchronously (called via asyncio.to_thread)."""
    if not HAS_DDGS:
        return []

    def _run_once(tl: str | None) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        kwargs: dict[str, Any] = {"max_results": max_results}
        if tl in ("d", "w", "m", "y"):
            kwargs["timelimit"] = tl
        with DDGS() as ddgs:
            for item in ddgs.text(query, **kwargs):
                if not isinstance(item, dict):
                    continue
                url = (item.get("href") or item.get("url") or "").strip()
                if not url or not url.startswith(("https://", "http://")):
                    continue
                title = (item.get("title") or url).strip()
                if len(title) > 64:
                    title = title[:61] + "..."
                snippet = (item.get("body") or item.get("snippet") or "").strip()
                out.append((title, url, snippet))
                if len(out) >= max_results:
                    break
        return out

    results = _run_once(timelimit)
    if not results and timelimit is not None:
        # Retry once without recency filter if the narrow window returned nothing.
        results = _run_once(None)
    return results


async def _run_ddg_search_fallback(
    *,
    state: BotState,
    history: list[ContextMessage],
    query: str,
    is_group: bool,
    author: str,
    reply_context: str | None,
    reply_from_bot: bool,
    timelimit: str | None = None,
    user_question: str | None = None,
) -> GeminiResult | None:
    """Fallback web search using DuckDuckGo snippets synthesized by GEMINI_MODEL."""
    if not HAS_DDGS:
        logger.warning("DuckDuckGo fallback skipped: ddgs package is not installed.")
        return None
    try:
        hits = await asyncio.to_thread(_duckduckgo_search_sync, query, 5, timelimit)
    except Exception as exc:
        logger.warning("DuckDuckGo fallback search failed: %s", type(exc).__name__)
        return None
    if not hits:
        logger.warning("DuckDuckGo fallback returned 0 results.")
        return None

    q_label = (user_question or query).strip()
    context_lines = [
        f"User question: {q_label}",
        f"Web search results for: {query}",
        "Answer accurately using these snippets. Do not invent facts outside them.",
        "",
    ]
    sources: list[tuple[str, str]] = []
    for idx, (title, url, snippet) in enumerate(hits, start=1):
        context_lines.append(f"{idx}. {title}\n   {snippet}\n   URL: {url}")
        if len(sources) < MAX_SEARCH_SOURCES:
            sources.append((title, url))

    prompt = "\n".join(context_lines)
    contents = build_gemini_contents(
        history=history,
        current_text=prompt,
        is_group=is_group,
        author=author,
        reply_context=reply_context,
        reply_is_from_bot=reply_from_bot,
        inline_media=None,
    )
    res = await state.gemini.generate(contents, use_search=False)
    return GeminiResult(
        text=res.text,
        sources=sources,
        layer_used=f"{res.layer_used}+ddg",
        used_search=True,
    )


async def _process_ai_turn(
    *,
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user_text: str,
    inline_media: tuple[bytes, str] | None,
    use_search: bool = False,
    allow_auto_search: bool = True,
    stored_user_note: str | None = None,
    already_rate_limited: bool = False,
) -> None:
    state = get_state(context)
    user_id = message.from_user.id if message.from_user else message.chat_id
    if not already_rate_limited and not state.rate_limiter.allow(user_id):
        await message.reply_text(
            "You are sending messages too quickly. Please wait a moment and try again."
        )
        return

    key = build_context_key(message)
    group = is_group_chat(message)
    author = get_author_name(message)
    reply_msg = message.reply_to_message
    reply_from_bot = is_reply_to_bot(message, context.bot.id)

    try:
        await context.bot.send_chat_action(
            chat_id=message.chat_id,
            action=ChatAction.TYPING,
            message_thread_id=get_effective_thread_id(message),
        )
    except TelegramError:
        pass

    explicit_search = use_search and state.config.enable_web_search
    auto_ddg_search = (
        allow_auto_search
        and not explicit_search
        and state.config.enable_web_search
        and inline_media is None
        and HAS_DDGS
        and not bool(DATE_ONLY_QUERY_RE.match(user_text))
        and bool(AUTO_SEARCH_HINT_RE.search(user_text))
    )
    show_status = not already_rate_limited and inline_media is None
    status_msg: Message | None = None
    if show_status:
        pool = SEARCHING_PHRASES if (explicit_search or auto_ddg_search) else THINKING_PHRASES
        status_msg = await _safe_send_status(message, random.choice(pool))

    async with state.store.get_lock(key):
        history = state.store.get_history(key)

        reply_context: str | None = None
        if reply_msg is not None:
            stored = state.store.find_message(key, reply_msg.message_id)
            if stored is not None:
                reply_context = stored.text
            else:
                reply_context = (reply_msg.text or reply_msg.caption or "").strip() or None

        contents = build_gemini_contents(
            history=history,
            current_text=user_text,
            is_group=group,
            author=author,
            reply_context=reply_context,
            reply_is_from_bot=reply_from_bot,
            inline_media=inline_media,
        )

        result: GeminiResult | None = None
        try:
            # Lightweight auto-search via DuckDuckGo (saves Gemini 40 RPD search quota for /search)
            if auto_ddg_search:
                ddg_query, ddg_timelimit = _build_ddg_query_and_timelimit(
                    user_text, reply_context
                )
                try:
                    result = await _run_ddg_search_fallback(
                        state=state,
                        history=history,
                        query=ddg_query,
                        is_group=group,
                        author=author,
                        reply_context=reply_context,
                        reply_from_bot=reply_from_bot,
                        timelimit=ddg_timelimit,
                        user_question=user_text,
                    )
                except GeminiAPIError as ddg_err:
                    logger.warning(
                        "Auto-search DDG synthesis failed (status=%s); falling back to direct answer.",
                        ddg_err.status_code,
                    )

            if result is None:
                try:
                    result = await state.gemini.generate(
                        contents,
                        use_search=explicit_search,
                        model_override=(
                            state.config.gemini_search_model if explicit_search else None
                        ),
                    )
                except GeminiAPIError as exc:
                    if explicit_search:
                        logger.warning(
                            "Gemini search grounding failed (status=%s, api_status=%s). Trying DuckDuckGo fallback.",
                            exc.status_code,
                            exc.api_status,
                        )
                        ddg_query, ddg_timelimit = _build_ddg_query_and_timelimit(
                            user_text, reply_context
                        )
                        try:
                            result = await _run_ddg_search_fallback(
                                state=state,
                                history=history,
                                query=ddg_query,
                                is_group=group,
                                author=author,
                                reply_context=reply_context,
                                reply_from_bot=reply_from_bot,
                                timelimit=ddg_timelimit,
                                user_question=user_text,
                            )
                        except GeminiAPIError as ddg_gemini_err:
                            logger.error(
                                "DuckDuckGo synthesis failed on Gemini (status=%s).",
                                ddg_gemini_err.status_code,
                            )
                    if result is None:
                        logger.error(
                            "Gemini request failed after failover check (status=%s, api_status=%s).",
                            exc.status_code,
                            exc.api_status,
                        )
                        await message.reply_text(
                            "I am having trouble reaching the AI service right now. "
                            "Please try again in a moment."
                        )
                        return

            sent_msg = await send_safe_reply(message, result.text, result.sources)
        finally:
            if status_msg is not None:
                await _safe_delete_status(status_msg)

        state.store.append_turn(
            key,
            ContextMessage(
                role="user",
                text=stored_user_note or user_text,
                author=author,
                message_id=message.message_id,
            ),
            ContextMessage(
                role="model",
                text=result.text,
                author=BOT_NAME,
                message_id=sent_msg.message_id if sent_msg else None,
            ),
        )


# ---------------------------------------------------------------------------
# Lifecycle & Main Entrypoint
# ---------------------------------------------------------------------------


async def post_init(application: Application) -> None:
    state: BotState | None = application.bot_data.get("state")
    if state is not None:
        state.media_queue.start()
        stop_event = asyncio.Event()
        application.bot_data["reminder_stop_event"] = stop_event
        application.bot_data["reminder_task"] = asyncio.create_task(
            moderation.reminder_worker_loop(application, state.storage, stop_event)
        )


async def post_shutdown(application: Application) -> None:
    stop_event: asyncio.Event | None = application.bot_data.get("reminder_stop_event")
    if stop_event is not None:
        stop_event.set()
    rem_task: asyncio.Task[None] | None = application.bot_data.get("reminder_task")
    if rem_task is not None:
        rem_task.cancel()
        try:
            await rem_task
        except (asyncio.CancelledError, Exception):
            pass
    state: BotState | None = application.bot_data.get("state")
    if state is not None:
        await state.media_queue.stop()
        await state.gemini.close()
        state.storage.close()
    logger.info("SHR Get Chatbot shutdown complete.")


def build_application(config: Config) -> Application:
    """Create and wire the python-telegram-bot Application."""
    state = BotState(
        config=config,
        gemini=GeminiClient(config),
        store=ConversationStore(max_messages=config.max_context_messages),
        dedup=DeduplicationCache(),
        rate_limiter=RateLimiter(limit_per_minute=config.rate_limit_per_min),
        media_queue=MediaProcessingQueue(),
        chat_registry=ChatRegistry(config.chats_file),
        storage=BotStorage(config.db_file),
    )

    app = (
        ApplicationBuilder()
        .token(config.bot_token)
        .concurrent_updates(config.concurrent_updates)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.bot_data["state"] = state

    # Passive chat ID registry (group=-1 so it runs before normal handlers)
    app.add_handler(TypeHandler(Update, track_chat_update, block=False), group=-1)
    app.add_handler(ChatMemberHandler(handle_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    # Commands
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CallbackQueryHandler(help_callback, pattern=r"^help:"))
    app.add_handler(CommandHandler("broadcast", cmd_broadcast))
    app.add_handler(CommandHandler("ask", cmd_ask))
    app.add_handler(CommandHandler("detail", cmd_detail))
    app.add_handler(CommandHandler("summary", cmd_summary))
    app.add_handler(CommandHandler("roast", cmd_roast))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("resetdata", cmd_resetdata))
    app.add_handler(CommandHandler("specs", cmd_specs))
    app.add_handler(CommandHandler("codename", cmd_codename))
    app.add_handler(CommandHandler("whatis", cmd_whatis))
    app.add_handler(CommandHandler("donate", cmd_donate))
    # Extras v2.0
    app.add_handler(CommandHandler("speak", extras.cmd_speak))
    app.add_handler(CommandHandler(["q", "quote"], extras.cmd_quote))
    # Moderation & Reminders v2.0
    app.add_handler(CommandHandler("id", moderation.cmd_id))
    app.add_handler(CommandHandler("warn", moderation.cmd_warn))
    app.add_handler(CommandHandler("warns", moderation.cmd_warns))
    app.add_handler(CommandHandler("resetwarns", moderation.cmd_resetwarns))
    app.add_handler(CommandHandler("ban", moderation.cmd_ban))
    app.add_handler(CommandHandler("dban", moderation.cmd_dban))
    app.add_handler(CommandHandler("unban", moderation.cmd_unban))
    app.add_handler(CommandHandler("kick", moderation.cmd_kick))
    app.add_handler(CommandHandler("mute", moderation.cmd_mute))
    app.add_handler(CommandHandler("unmute", moderation.cmd_unmute))
    app.add_handler(CommandHandler("del", moderation.cmd_del))
    app.add_handler(CommandHandler("antispam", moderation.cmd_antispam))
    app.add_handler(CommandHandler("antilink", moderation.cmd_antilink))
    app.add_handler(CommandHandler("setrules", moderation.cmd_setrules))
    app.add_handler(CommandHandler("rules", moderation.cmd_rules))
    app.add_handler(CommandHandler("setwelcome", moderation.cmd_setwelcome))
    app.add_handler(CommandHandler("remind", moderation.cmd_remind))
    app.add_handler(CommandHandler("remindlist", moderation.cmd_remindlist))
    app.add_handler(CommandHandler("delremind", moderation.cmd_delremind))
    # Games v2.0
    app.add_handler(CommandHandler("games", games.cmd_games))
    app.add_handler(CommandHandler("collect", games.cmd_collect))
    app.add_handler(CommandHandler("guess", games.cmd_guess))
    app.add_handler(CommandHandler("collection", games.cmd_collection))
    app.add_handler(CommandHandler("top", games.cmd_top))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("transcript", cmd_transcript))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("privacy", cmd_privacy))

    # Group member joins
    app.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, handle_new_members)
    )

    # Media
    app.add_handler(
        MessageHandler((filters.PHOTO | filters.Document.IMAGE) & ~filters.UpdateType.EDITED_MESSAGE, handle_photo_or_image_doc)
    )
    app.add_handler(
        MessageHandler((filters.VOICE | filters.AUDIO) & ~filters.UpdateType.EDITED_MESSAGE, handle_voice_message)
    )

    # Text messages (non-command)
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.UpdateType.EDITED_MESSAGE, handle_text_message)
    )

    # Stickers (DM or reply-to-bot only)
    app.add_handler(
        MessageHandler(filters.Sticker.ALL & ~filters.UpdateType.EDITED_MESSAGE, extras.handle_sticker_message)
    )

    # Unsupported documents/video/audio
    app.add_handler(
        MessageHandler(
            (filters.Document.ALL & ~filters.Document.IMAGE)
            | filters.VIDEO
            | filters.ANIMATION,
            handle_unsupported_attachment,
        )
    )

    return app


def main() -> None:
    config = load_config()
    configure_logging(config.log_level)

    if config.owner_id is None:
        logger.warning("OWNER_ID is not set. Owner /broadcast command is disabled.")
    if len(config.gemini_keys) < 2 and not config.opencode_api_key:
        logger.warning(
            "Only 1 Gemini key configured and OPENCODE_API_KEY is unset. Fallback layer is disabled."
        )
    if not config.privacy_policy_url.startswith(("https://", "http://")):
        logger.warning(
            "PRIVACY_POLICY_URL does not look like a valid HTTP(S) URL."
        )

    logger.info(
        "Starting %s (@%s) | model=%s | search_model=%s | gemini_keys=%d | opencode=%s | web_search=%s | ddgs=%s | max_context=%d",
        BOT_NAME,
        BOT_USERNAME,
        config.gemini_model,
        config.gemini_search_model,
        len(config.gemini_keys),
        bool(config.opencode_api_key),
        config.enable_web_search,
        HAS_DDGS,
        config.max_context_messages,
    )

    app = build_application(config)
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()