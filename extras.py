"""Extras module for SHR Get Chatbot (@SHRGetChatbot) v2.1.1.

Includes:
- /speak [-m|-f] [-lang] <text> (or reply) via edge-tts neural voices (600-char cap, RAM only)
- /q or /quote QuotLy-style dark-theme 512px WebP sticker via Pillow (RAM only)
- Restricted emoji reactions via `SHR react ...` (10s cooldown + clean whitelist)
- Optional sticker reply to stickers (DM or reply-to-bot only)
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import random
import re
import shutil
import textwrap
import time
from datetime import datetime
from typing import Any

from telegram import Message, ReactionTypeEmoji, Update
from telegram.constants import ChatAction, ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

try:
    import edge_tts

    HAS_EDGE_TTS = True
except ImportError:  # pragma: no cover
    HAS_EDGE_TTS = False

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PILLOW = True
except ImportError:  # pragma: no cover
    HAS_PILLOW = False

logger = logging.getLogger("shr_get_chatbot.extras")

SPEAK_MAX_CHARS = 600
VOICE_EN_IN = "en-IN-NeerjaNeural"
VOICE_HI_IN = "hi-IN-SwaraNeural"

# Neural voice map: lang_key -> (female_voice, male_voice)
TTS_VOICES: dict[str, tuple[str, str]] = {
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    "bn": ("bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"),
    "en-in": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
    "en-us": ("en-US-AriaNeural", "en-US-GuyNeural"),
    "en-gb": ("en-GB-SoniaNeural", "en-GB-RyanNeural"),
    "ur": ("ur-PK-UzmaNeural", "ur-PK-AsadNeural"),
    "ar": ("ar-SA-ZariyahNeural", "ar-SA-HamedNeural"),
    "id": ("id-ID-GadisNeural", "id-ID-ArdiNeural"),
    "ja": ("ja-JP-NanamiNeural", "ja-JP-KeitaNeural"),
    "ko": ("ko-KR-SunHiNeural", "ko-KR-InJoonNeural"),
    "es": ("es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    "fr": ("fr-FR-DeniseNeural", "fr-FR-HenriNeural"),
}

_TTS_LANG_ALIASES: dict[str, str] = {
    "hi": "hi",
    "hindi": "hi",
    "bn": "bn",
    "bengali": "bn",
    "bangla": "bn",
    "en-in": "en-in",
    "in": "en-in",
    "en-us": "en-us",
    "us": "en-us",
    "en-gb": "en-gb",
    "en-uk": "en-gb",
    "gb": "en-gb",
    "uk": "en-gb",
    "ur": "ur",
    "urdu": "ur",
    "ar": "ar",
    "arabic": "ar",
    "id": "id",
    "indo": "id",
    "ja": "ja",
    "jp": "ja",
    "ko": "ko",
    "kr": "ko",
    "es": "es",
    "fr": "fr",
}

REACT_COOLDOWN_SECONDS = 10.0
ALLOWED_REACTION_EMOJIS = frozenset({
    "👍", "👎", "❤", "🔥", "🎉", "🤩", "👏", "😁", "🤔",
    "🤯", "👌", "🕊", "🤡", "💯", "🤣", "⚡", "🏆", "🙏",
    "😎", "👀", "💀", "🫡", "🤝", "❤️",
})

# Common Devanagari Unicode range for automatic Hindi vs English voice selection
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")
# Common Hinglish cues for more natural Indian voice selection
_HINGLISH_CUES_RE = re.compile(
    r"\b(kya|hai|nahi|nhi|bhai|yaar|aaj|kal|mera|tera|hum|tum|kaise|kaisa|accha|achha|batao|karo|shuru)\b",
    re.IGNORECASE,
)
_JAPANESE_RE = re.compile(r"[\u3040-\u30FF]")
_KOREAN_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF]")
_ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
_INDONESIAN_CUES_RE = re.compile(
    r"\b(apa|tidak|bisa|sudah|belum|kamu|saya|aku|yang|dengan|untuk|dari|ini|itu|saja|banget|gimana|kenapa|dong|mantap)\b",
    re.IGNORECASE,
)

# Optional curated emoji -> Telegram sticker file_id map.
# Telegram sticker file_ids are bot-specific, so leave empty or populate for your bot token.
EMOJI_STICKER_MAP: dict[str, str] = {}

# Curated SFW sticker packs for playful sticker-to-sticker replies (DM or reply-to-bot).
# Override via comma-separated SAFE_STICKER_PACK_NAMES in .env if desired.
DEFAULT_SAFE_STICKER_PACKS: tuple[str, ...] = (
    "kittysforlife_by_fStikBot",
    "pk_855927_by_Ctikerubot",
    "catosm_by_fStikBot",
    "vshvddvzhvzhazh_by_fStikBot",
    "itsvenc",
    "SojaoaursonedopilisKeMons",
    "LifeNowdays",
)
_env_packs = os.getenv("SAFE_STICKER_PACK_NAMES", "").strip()
SAFE_STICKER_PACKS: tuple[str, ...] = (
    tuple(x.strip() for x in _env_packs.split(",") if x.strip())
    if _env_packs
    else DEFAULT_SAFE_STICKER_PACKS
)

# RAM-only cache: pack_name -> list of (emoji, file_id)
_sticker_pack_cache: dict[str, list[tuple[str, str]]] = {}
_sticker_pack_failed_at: dict[str, float] = {}
_STICKER_PACK_RETRY_SECONDS = 600.0

_react_cooldowns: dict[int, float] = {}

_QUOTE_COLORS = (
    "#5CC8FF",
    "#FF8A65",
    "#81C784",
    "#BA68C8",
    "#FFD54F",
    "#4DD0E1",
    "#F06292",
    "#A1887F",
)


def parse_speak_args(raw_args: str) -> tuple[str, str | None, str]:
    """Parse leading voice flags (-m/-f and -lang) from /speak arguments.

    Returns (gender, lang_key_or_none, remaining_text).
    """
    gender = "female"
    lang: str | None = None
    tokens = raw_args.split()
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if not tok.startswith("-") or len(tok) < 2:
            break
        key = tok.lstrip("-").lower()
        if key in ("m", "male"):
            gender = "male"
            idx += 1
        elif key in ("f", "female"):
            gender = "female"
            idx += 1
        elif key in _TTS_LANG_ALIASES:
            lang = _TTS_LANG_ALIASES[key]
            idx += 1
        else:
            break
    remaining = " ".join(tokens[idx:]).strip()
    return gender, lang, remaining


def detect_tts_lang(text: str) -> str:
    """Auto-detect language/accent key from text script and common cues."""
    if _JAPANESE_RE.search(text):
        return "ja"
    if _KOREAN_RE.search(text):
        return "ko"
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _BENGALI_RE.search(text):
        return "bn"
    if _ARABIC_SCRIPT_RE.search(text):
        return "ur"
    if _INDONESIAN_CUES_RE.search(text):
        return "id"
    if _HINGLISH_CUES_RE.search(text):
        return "hi"
    return "en-in"


def pick_tts_voice(text: str, *, gender: str = "female", lang: str | None = None) -> str:
    """Choose a neural edge-tts voice matching gender and language/accent."""
    lang_key = lang if lang in TTS_VOICES else detect_tts_lang(text)
    female_voice, male_voice = TTS_VOICES[lang_key]
    return male_voice if gender == "male" else female_voice


def _load_font(size: int, bold: bool = False) -> Any:
    """Load a crisp TrueType font if available, falling back cleanly to Pillow default."""
    if not HAS_PILLOW:
        return None
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


async def _synthesize_edge_tts_mp3(text: str, voice: str) -> bytes:
    """Synthesize speech into an in-memory MP3 byte buffer using edge-tts."""
    communicate = edge_tts.Communicate(text=text, voice=voice)
    buf = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            buf.write(chunk["data"])
    return buf.getvalue()


async def _convert_mp3_to_ogg_opus(mp3_bytes: bytes) -> bytes | None:
    """Convert MP3 bytes to OGG Opus voice-note bytes via ffmpeg if installed."""
    if shutil.which("ffmpeg") is None:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-c:a",
            "libopus",
            "-b:a",
            "32k",
            "-f",
            "ogg",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(input=mp3_bytes), timeout=20.0)
        if proc.returncode == 0 and stdout:
            return stdout
    except Exception as exc:
        logger.debug("ffmpeg conversion failed, falling back to MP3: %s", exc)
    return None


async def cmd_speak(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Convert text (or a replied-to message) into spoken audio using edge-tts."""
    message = update.effective_message
    if not message:
        return

    if not HAS_EDGE_TTS:
        await message.reply_text(
            "Text-to-voice is not installed yet. Install <code>edge-tts</code> on the host to enable /speak.",
            parse_mode=ParseMode.HTML,
        )
        return

    raw_args = re.sub(r"^/speak(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    gender, lang, raw_text = parse_speak_args(raw_args)
    if not raw_text and message.reply_to_message:
        raw_text = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()

    if not raw_text:
        await message.reply_text(
            "Usage: <code>/speak hello everyone</code> (or reply with <code>/speak</code>).\n"
            "Flags: <code>-m</code> male, <code>-f</code> female, and accent tags "
            "<code>-hi -bn -en-in -en-us -en-gb -ur -ar -id -ja -ko -es -fr</code>.\n"
            "Example: <code>/speak -m -en-gb good morning</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    if len(raw_text) > SPEAK_MAX_CHARS:
        raw_text = raw_text[:SPEAK_MAX_CHARS].rstrip() + "..."

    voice = pick_tts_voice(raw_text, gender=gender, lang=lang)
    try:
        await context.bot.send_chat_action(
            chat_id=message.chat_id,
            action=ChatAction.RECORD_VOICE,
            message_thread_id=message.message_thread_id if getattr(message, "is_topic_message", False) else None,
        )
    except TelegramError:
        pass

    try:
        mp3_bytes = await _synthesize_edge_tts_mp3(raw_text, voice)
    except Exception as exc:
        logger.warning("edge-tts synthesis failed: %s", exc)
        await message.reply_text("Could not generate voice audio right now. Please try again.")
        return

    if not mp3_bytes:
        await message.reply_text("Generated audio was empty. Try shorter or clearer text.")
        return

    ogg_bytes = await _convert_mp3_to_ogg_opus(mp3_bytes)
    try:
        if ogg_bytes:
            buf = io.BytesIO(ogg_bytes)
            buf.name = "speech.ogg"
            await message.reply_voice(voice=buf, reply_to_message_id=message.message_id)
        else:
            buf = io.BytesIO(mp3_bytes)
            buf.name = "speech.mp3"
            await message.reply_audio(
                audio=buf,
                filename="speech.mp3",
                title="SHR Voice",
                performer="SHR Get Chatbot",
                reply_to_message_id=message.message_id,
            )
    except TelegramError as exc:
        logger.warning("Failed to send /speak audio: %s", exc)
        await message.reply_text("Could not send the audio clip right now.")


def render_quote_sticker_webp(
    *,
    author_name: str,
    text: str,
    avatar_bytes: bytes | None = None,
    reply_author: str | None = None,
    reply_snippet: str | None = None,
    timestamp_str: str | None = None,
) -> bytes:
    """Render a QuotLy-style dark-theme 512px WebP sticker purely in RAM."""
    if not HAS_PILLOW:
        raise RuntimeError("Pillow is required for /q quote stickers.")

    width = 512
    avatar_size = 56
    pad_x = 16
    bubble_x = pad_x + avatar_size + 12
    bubble_w = width - bubble_x - 16
    inner_pad = 16

    name_font = _load_font(20, bold=True)
    text_font = _load_font(21, bold=False)
    meta_font = _load_font(15, bold=False)
    avatar_font = _load_font(24, bold=True)

    clean_text = (text or "").strip()
    if len(clean_text) > 360:
        clean_text = clean_text[:357].rstrip() + "..."

    wrapped_lines: list[str] = []
    for para in clean_text.splitlines() or [""]:
        wrapped = textwrap.wrap(para, width=28, break_long_words=True) or [""]
        wrapped_lines.extend(wrapped)
    wrapped_lines = wrapped_lines[:14]

    line_h = 28
    reply_block_h = 0
    if reply_author and reply_snippet:
        reply_block_h = 46

    content_h = 30 + reply_block_h + (len(wrapped_lines) * line_h) + 28
    bubble_h = max(84, content_h + inner_pad)
    height = min(512, max(120, bubble_h + 24))

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Avatar color chosen deterministically from author name
    color_hex = _QUOTE_COLORS[sum(ord(c) for c in (author_name or "U")) % len(_QUOTE_COLORS)]
    avatar_y = height - 14 - avatar_size

    # Draw avatar circle (or user photo if downloaded)
    avatar_drawn = False
    if avatar_bytes:
        try:
            av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            av = av.resize((avatar_size, avatar_size), Image.Resampling.LANCZOS)
            mask = Image.new("L", (avatar_size, avatar_size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
            img.paste(av, (pad_x, avatar_y), mask)
            avatar_drawn = True
        except Exception:
            avatar_drawn = False

    if not avatar_drawn:
        draw.ellipse(
            (pad_x, avatar_y, pad_x + avatar_size, avatar_y + avatar_size),
            fill=color_hex,
        )
        initial = (author_name.strip()[:1] or "U").upper()
        bbox = draw.textbbox((0, 0), initial, font=avatar_font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            (pad_x + (avatar_size - tw) / 2, avatar_y + (avatar_size - th) / 2 - 2),
            initial,
            fill="#111318",
            font=avatar_font,
        )

    # Draw dark rounded quote bubble
    bubble_y = max(10, (height - bubble_h) // 2)
    draw.rounded_rectangle(
        (bubble_x, bubble_y, bubble_x + bubble_w, bubble_y + bubble_h),
        radius=20,
        fill=(24, 28, 36, 245),
        outline=(56, 64, 80, 255),
        width=2,
    )

    cur_x = bubble_x + inner_pad
    cur_y = bubble_y + 12

    # Author name
    display_author = (author_name or "User")[:30]
    draw.text((cur_x, cur_y), display_author, fill=color_hex, font=name_font)
    cur_y += 28

    # Optional reply snippet bar
    if reply_author and reply_snippet:
        bar_h = 38
        draw.rounded_rectangle(
            (cur_x, cur_y, cur_x + 4, cur_y + bar_h),
            radius=2,
            fill="#5CC8FF",
        )
        draw.text((cur_x + 10, cur_y), reply_author[:26], fill="#5CC8FF", font=meta_font)
        snip = reply_snippet.replace("\n", " ")[:36]
        draw.text((cur_x + 10, cur_y + 18), snip, fill="#A8B3C5", font=meta_font)
        cur_y += bar_h + 8

    # Body text
    for line in wrapped_lines:
        if cur_y + line_h > bubble_y + bubble_h - 24:
            break
        draw.text((cur_x, cur_y), line, fill="#F1F5F9", font=text_font)
        cur_y += line_h

    # Timestamp bottom-right
    ts = timestamp_str or datetime.now().strftime("%H:%M")
    ts_bbox = draw.textbbox((0, 0), ts, font=meta_font)
    ts_w = ts_bbox[2] - ts_bbox[0]
    draw.text(
        (bubble_x + bubble_w - inner_pad - ts_w, bubble_y + bubble_h - 24),
        ts,
        fill="#8A94A6",
        font=meta_font,
    )

    out = io.BytesIO()
    img.save(out, format="WEBP", quality=90)
    return out.getvalue()


async def _fetch_user_avatar_bytes(context: ContextTypes.DEFAULT_TYPE, user_id: int | None) -> bytes | None:
    if not user_id:
        return None
    try:
        photos = await context.bot.get_user_profile_photos(user_id=user_id, limit=1)
        if not photos.photos or not photos.photos[0]:
            return None
        smallest = photos.photos[0][0]
        tg_file = await context.bot.get_file(smallest.file_id)
        data = await tg_file.download_as_bytearray()
        return bytes(data) if data else None
    except Exception:
        return None


async def cmd_quote(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create a dark-theme QuotLy-style WebP sticker from a replied-to message (/q or /quote)."""
    message = update.effective_message
    if not message:
        return

    if not HAS_PILLOW:
        await message.reply_text("Pillow is required for /q quote stickers.")
        return

    target_msg = message.reply_to_message
    if target_msg is None:
        await message.reply_text("Reply to any text message with <code>/q</code> to turn it into a sticker.", parse_mode=ParseMode.HTML)
        return

    quote_text = (target_msg.text or target_msg.caption or "").strip()
    if not quote_text:
        await message.reply_text("That message has no text to quote.")
        return

    user = target_msg.from_user
    if user is not None:
        author_name = " ".join(p for p in (user.first_name or "", user.last_name or "") if p).strip() or user.username or "User"
        avatar_bytes = await _fetch_user_avatar_bytes(context, user.id)
    elif target_msg.sender_chat is not None:
        author_name = target_msg.sender_chat.title or "Channel"
        avatar_bytes = None
    else:
        author_name = "User"
        avatar_bytes = None

    reply_author = None
    reply_snippet = None
    inner_reply = target_msg.reply_to_message
    if inner_reply is not None and inner_reply.from_user is not None:
        reply_author = inner_reply.from_user.first_name or inner_reply.from_user.username or "User"
        reply_snippet = (inner_reply.text or inner_reply.caption or "").strip()[:40] or None

    ts = target_msg.date.strftime("%H:%M") if target_msg.date else None

    try:
        webp_bytes = render_quote_sticker_webp(
            author_name=author_name,
            text=quote_text,
            avatar_bytes=avatar_bytes,
            reply_author=reply_author,
            reply_snippet=reply_snippet,
            timestamp_str=ts,
        )
    except Exception as exc:
        logger.warning("Quote sticker render failed: %s", exc)
        await message.reply_text("Could not render quote sticker right now.")
        return

    buf = io.BytesIO(webp_bytes)
    buf.name = "quote.webp"
    try:
        await message.reply_sticker(sticker=buf, reply_to_message_id=target_msg.message_id)
    except TelegramError as exc:
        logger.warning("Failed to send quote sticker: %s", exc)
        await message.reply_text("Could not send sticker right now.")


def _extract_allowed_emoji(text: str) -> str | None:
    for emoji in ALLOWED_REACTION_EMOJIS:
        if emoji in text:
            return emoji
    return None


async def maybe_handle_react_trigger(
    message: Message, context: ContextTypes.DEFAULT_TYPE, text: str
) -> bool:
    """Handle `SHR react <emoji>` with a 10s per-user cooldown and whitelist."""
    match = re.match(r"^\s*shr\s+react(?:\s+(.+))?$", text, re.IGNORECASE)
    if not match:
        return False

    user_id = message.from_user.id if message.from_user else message.chat_id
    now = time.monotonic()
    last = _react_cooldowns.get(user_id, 0.0)
    if now - last < REACT_COOLDOWN_SECONDS:
        return True

    raw_arg = (match.group(1) or "").strip()
    emoji = _extract_allowed_emoji(raw_arg) or ("👍" if not raw_arg else None)
    if not emoji:
        await message.reply_text("That emoji is not in my allowed reaction list. Try 👍, 🔥, 🤣, ❤️, or 🎉.")
        return True

    target_msg = message.reply_to_message or message
    try:
        await context.bot.set_message_reaction(
            chat_id=target_msg.chat_id,
            message_id=target_msg.message_id,
            reaction=[ReactionTypeEmoji(emoji=emoji)],
        )
        _react_cooldowns[user_id] = now
    except TelegramError as exc:
        logger.debug("Reaction failed: %s", exc)
    return True


async def _load_safe_sticker_pack(
    context: ContextTypes.DEFAULT_TYPE, pack_name: str
) -> list[tuple[str, str]]:
    """Fetch and cache (emoji, file_id) pairs for one curated SFW pack in RAM."""
    if pack_name in _sticker_pack_cache:
        return _sticker_pack_cache[pack_name]

    now = time.monotonic()
    last_fail = _sticker_pack_failed_at.get(pack_name)
    if last_fail is not None and now - last_fail < _STICKER_PACK_RETRY_SECONDS:
        return []

    try:
        sticker_set = await context.bot.get_sticker_set(pack_name)
        entries = [
            ((s.emoji or "").strip(), s.file_id)
            for s in (sticker_set.stickers or [])
            if getattr(s, "file_id", None)
        ]
        if entries:
            _sticker_pack_cache[pack_name] = entries
            _sticker_pack_failed_at.pop(pack_name, None)
            return entries
    except TelegramError as exc:
        logger.debug("Could not fetch sticker pack %s: %s", pack_name, exc)
    except Exception as exc:
        logger.debug("Unexpected error loading sticker pack %s: %s", pack_name, exc)

    _sticker_pack_failed_at[pack_name] = now
    return []


async def _pick_safe_reply_sticker(
    context: ContextTypes.DEFAULT_TYPE, target_emoji: str
) -> str | None:
    """Pick an emoji-matched (or random) sticker from curated SFW packs."""
    if not SAFE_STICKER_PACKS:
        return None

    pack_order = list(SAFE_STICKER_PACKS)
    random.shuffle(pack_order)

    # First pass: try to load up to 3 uncached packs or check already cached packs for an emoji match
    all_entries: list[tuple[str, str]] = []
    loaded_new = 0
    for pack_name in pack_order:
        if pack_name in _sticker_pack_cache:
            entries = _sticker_pack_cache[pack_name]
        elif loaded_new < 3:
            entries = await _load_safe_sticker_pack(context, pack_name)
            loaded_new += 1
        else:
            continue
        all_entries.extend(entries)

    if not all_entries:
        return None

    if target_emoji:
        matches = [fid for em, fid in all_entries if em == target_emoji]
        if matches:
            return random.choice(matches)

    return random.choice([fid for _, fid in all_entries])


async def handle_sticker_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reply playfully to stickers in PM or when directly replying to the bot."""
    message = update.effective_message
    if not message or not message.sticker:
        return

    is_pm = message.chat.type == ChatType.PRIVATE
    reply_msg = message.reply_to_message
    is_reply_to_bot = bool(
        reply_msg is not None
        and reply_msg.from_user is not None
        and reply_msg.from_user.id == context.bot.id
    )
    if not (is_pm or is_reply_to_bot):
        return

    emoji = (message.sticker.emoji or "").strip()

    # 1. Manual emoji override map (if populated)
    mapped_id = EMOJI_STICKER_MAP.get(emoji)
    if mapped_id:
        try:
            await message.reply_sticker(sticker=mapped_id, reply_to_message_id=message.message_id)
            return
        except TelegramError:
            pass

    # 2. Curated SFW sticker packs (emoji match first, else random safe sticker)
    safe_id = await _pick_safe_reply_sticker(context, emoji)
    if safe_id:
        try:
            await message.reply_sticker(sticker=safe_id, reply_to_message_id=message.message_id)
            return
        except TelegramError:
            pass

    # 3. Fallback: react with the matching allowed emoji if valid
    react_emoji = emoji if emoji in ALLOWED_REACTION_EMOJIS else "👍"
    try:
        await context.bot.set_message_reaction(
            chat_id=message.chat_id,
            message_id=message.message_id,
            reaction=[ReactionTypeEmoji(emoji=react_emoji)],
        )
    except TelegramError:
        pass