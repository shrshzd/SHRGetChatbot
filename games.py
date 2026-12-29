"""SFW Card Collection Game module (v1) for SHR Get Chatbot v2.0.

Idea: @eppyHarsh8
Features:
- /games on|off (admin-only, default OFF)
- Variable spawn interval (40-80 messages via SQLite storage)
- Free Jikan API (https://api.jikan.moe/v4/characters) + offline fallback list
- Randomly alternating claim command per spawn: /collect <name> or /guess <name>
- Fuzzy/partial name matching
- /collection and /top leaderboard
"""

from __future__ import annotations

import html
import logging
import random
import re
from dataclasses import dataclass
from typing import Any

import httpx
from telegram import Message, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from storage import BotStorage

logger = logging.getLogger("shr_get_chatbot.games")

JIKAN_CHARACTERS_URL = "https://api.jikan.moe/v4/characters"

# Small SFW offline fallback list if Jikan API is rate-limited or unreachable
FALLBACK_CHARACTERS: tuple[tuple[str, str], ...] = (
    ("Naruto Uzumaki", "Naruto"),
    ("Monkey D. Luffy", "One Piece"),
    ("Son Goku", "Dragon Ball"),
    ("Levi Ackerman", "Attack on Titan"),
    ("Satoru Gojo", "Jujutsu Kaisen"),
    ("Tanjiro Kamado", "Demon Slayer"),
    ("Eren Yeager", "Attack on Titan"),
    ("Light Yagami", "Death Note"),
    ("L Lawliet", "Death Note"),
    ("Roronoa Zoro", "One Piece"),
    ("Edward Elric", "Fullmetal Alchemist"),
    ("Itachi Uchiha", "Naruto"),
    ("Kakashi Hatake", "Naruto"),
    ("Saitama", "One-Punch Man"),
    ("Shigeo Kageyama", "Mob Psycho 100"),
    ("Izuku Midoriya", "My Hero Academia"),
    ("Spike Spiegel", "Cowboy Bebop"),
    ("Killua Zoldyck", "Hunter x Hunter"),
    ("Gon Freecss", "Hunter x Hunter"),
    ("Frieren", "Frieren: Beyond Journey's End"),
)


@dataclass
class ActiveSpawn:
    card_name: str
    anime_title: str
    image_url: str
    claim_command: str  # "collect" or "guess"
    message_id: int | None = None


# Active spawns per group chat (lightweight RAM dict)
_active_spawns: dict[int, ActiveSpawn] = {}


def _get_storage(context: ContextTypes.DEFAULT_TYPE) -> BotStorage:
    return context.bot_data["state"].storage


def _is_group(message: Message) -> bool:
    return message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


async def _is_admin(message: Message, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not _is_group(message) or not message.from_user:
        return False
    owner_id = context.bot_data["state"].config.owner_id
    if owner_id is not None and message.from_user.id == owner_id:
        return True
    try:
        member = await context.bot.get_chat_member(message.chat_id, message.from_user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


def _normalize_name(raw: str) -> str:
    return re.sub(r"[^a-z0-9\s]+", " ", (raw or "").lower()).strip()


def matches_character_name(guess: str, actual_name: str) -> bool:
    """Fuzzy/partial character name match (first name, last name, or >=3-char token)."""
    g = _normalize_name(guess)
    a = _normalize_name(actual_name)
    if not g or len(g) < 2:
        return False
    if g == a:
        return True
    actual_tokens = [t for t in a.split() if t]
    guess_tokens = [t for t in g.split() if t]
    if not actual_tokens or not guess_tokens:
        return False
    # Exact token match (e.g., "naruto", "luffy", "gojo", "zoro", "frieren")
    if all(gt in actual_tokens for gt in guess_tokens) and any(len(gt) >= 3 or len(actual_tokens) == 1 for gt in guess_tokens):
        return True
    # Substring match for longer single-word guesses
    if len(g) >= 4 and g in a:
        return True
    return False


async def _fetch_random_jikan_character() -> tuple[str, str, str]:
    """Fetch a random popular SFW anime character from Jikan API with offline fallback."""
    try:
        page = random.randint(1, 15)
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                JIKAN_CHARACTERS_URL,
                params={"order_by": "favorites", "sort": "desc", "limit": 25, "page": page},
            )
        if resp.status_code == 200:
            items = resp.json().get("data") or []
            valid: list[tuple[str, str, str]] = []
            for item in items:
                name = str(item.get("name") or "").strip()
                # Convert "Last, First" format if returned by Jikan
                if "," in name:
                    parts = [p.strip() for p in name.split(",", 1)]
                    if len(parts) == 2 and parts[0] and parts[1]:
                        name = f"{parts[1]} {parts[0]}"
                img = (
                    ((item.get("images") or {}).get("jpg") or {}).get("image_url")
                    or ((item.get("images") or {}).get("webp") or {}).get("image_url")
                    or ""
                )
                if name and img:
                    valid.append((name, "Anime", str(img)))
            if valid:
                return random.choice(valid)
    except Exception as exc:
        logger.debug("Jikan API fetch failed, using fallback list: %s", exc)

    name, anime = random.choice(FALLBACK_CHARACTERS)
    return name, anime, ""


async def maybe_spawn_card_on_message(
    message: Message, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Increment message counter and spawn a card when variable threshold (40-80) hits."""
    if not _is_group(message) or not message.from_user or message.from_user.is_bot:
        return
    storage = _get_storage(context)
    should_spawn, _ = storage.bump_game_counter(message.chat_id)
    if not should_spawn:
        return

    card_name, anime_title, image_url = await _fetch_random_jikan_character()
    claim_cmd = random.choice(("collect", "guess"))
    spawn = ActiveSpawn(
        card_name=card_name,
        anime_title=anime_title,
        image_url=image_url,
        claim_command=claim_cmd,
    )
    _active_spawns[message.chat_id] = spawn

    hint_first = card_name.split()[0]
    hint_text = f"{hint_first[0]}{'_' * max(1, len(hint_first) - 1)}" if len(hint_first) >= 2 else "?"
    caption = (
        f"<b>A new character appeared!</b>\n"
        f"Hint: <code>{html.escape(hint_text)}</code> ({html.escape(anime_title)})\n\n"
        f"Claim it first with:\n<code>/{claim_cmd} &lt;name&gt;</code>"
    )
    thread_id = message.message_thread_id if getattr(message, "is_topic_message", False) else None
    try:
        if image_url:
            sent = await context.bot.send_photo(
                chat_id=message.chat_id,
                photo=image_url,
                caption=caption,
                parse_mode=ParseMode.HTML,
                message_thread_id=thread_id,
            )
        else:
            sent = await context.bot.send_message(
                chat_id=message.chat_id,
                text=caption,
                parse_mode=ParseMode.HTML,
                message_thread_id=thread_id,
            )
        spawn.message_id = sent.message_id
    except TelegramError as exc:
        logger.warning("Failed to spawn card in chat %s: %s", message.chat_id, exc)
        _active_spawns.pop(message.chat_id, None)


async def cmd_games(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin-only toggle for card collection spawns (/games on|off, default OFF)."""
    message = update.effective_message
    if not message:
        return
    if not _is_group(message):
        await message.reply_text("Card games only work in group chats.")
        return
    if not await _is_admin(message, context):
        await message.reply_text("Only group admins can toggle /games.")
        return
    storage = _get_storage(context)
    args = context.args or []
    if not args or args[0].lower() not in {"on", "off"}:
        settings = storage.get_group_settings(message.chat_id)
        status = "ON" if settings.games_enabled else "OFF"
        await message.reply_text(
            f"Card games are currently <b>{status}</b>.\nUsage: <code>/games on|off</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    enabled = args[0].lower() == "on"
    storage.update_group_setting(message.chat_id, "games_enabled", enabled)
    if not enabled:
        _active_spawns.pop(message.chat_id, None)
    await message.reply_text(
        f"Card games turned <b>{'ON' if enabled else 'OFF'}</b>. "
        + ("Cards will spawn every 40-80 messages." if enabled else ""),
        parse_mode=ParseMode.HTML,
    )


async def _handle_claim(
    update: Update, context: ContextTypes.DEFAULT_TYPE, used_cmd: str
) -> None:
    message = update.effective_message
    if not message or not _is_group(message) or not message.from_user:
        return
    spawn = _active_spawns.get(message.chat_id)
    if spawn is None:
        await message.reply_text("No character is currently spawned. Keep chatting!")
        return
    if used_cmd != spawn.claim_command:
        await message.reply_text(
            f"Use <code>/{spawn.claim_command} &lt;name&gt;</code> for this spawn!",
            parse_mode=ParseMode.HTML,
        )
        return

    guess = " ".join(context.args or []).strip()
    if not guess:
        await message.reply_text(
            f"Usage: <code>/{used_cmd} &lt;character name&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    if not matches_character_name(guess, spawn.card_name):
        await message.reply_text("Not quite! Try again.")
        return

    # Claim atomically in single-threaded asyncio loop
    _active_spawns.pop(message.chat_id, None)
    storage = _get_storage(context)
    display_name = (
        " ".join(p for p in (message.from_user.first_name or "", message.from_user.last_name or "") if p).strip()
        or message.from_user.username
        or str(message.from_user.id)
    )
    storage.add_collected_card(
        chat_id=message.chat_id,
        user_id=message.from_user.id,
        display_name=display_name,
        card_name=spawn.card_name,
        anime_title=spawn.anime_title,
        image_url=spawn.image_url,
    )
    await message.reply_text(
        f"<b>{html.escape(display_name)}</b> claimed <b>{html.escape(spawn.card_name)}</b>! "
        "Check your cards with /collection.",
        parse_mode=ParseMode.HTML,
    )


async def cmd_collect(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_claim(update, context, "collect")


async def cmd_guess(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_claim(update, context, "guess")


async def cmd_collection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the user's collected cards in this group."""
    message = update.effective_message
    if not message or not _is_group(message) or not message.from_user:
        return
    storage = _get_storage(context)
    cards = storage.get_user_collection(message.chat_id, message.from_user.id)
    if not cards:
        await message.reply_text("Your collection is empty here. Claim a spawn when it appears!")
        return
    lines = [f"<b>{html.escape(message.from_user.first_name or 'Your')} Collection ({len(cards)}):</b>"]
    for idx, (card_name, anime_title) in enumerate(cards[:25], 1):
        lines.append(f"{idx}. {html.escape(card_name)}")
    if len(cards) > 25:
        lines.append(f"...and {len(cards) - 25} more.")
    await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def cmd_top(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the group card-collection leaderboard."""
    message = update.effective_message
    if not message or not _is_group(message):
        return
    storage = _get_storage(context)
    leaders = storage.get_group_leaderboard(message.chat_id, limit=10)
    if not leaders:
        await message.reply_text("No cards collected in this group yet!")
        return
    lines = ["<b>Top Collectors in This Group:</b>"]
    for idx, (name, count) in enumerate(leaders, 1):
        lines.append(f"{idx}. {html.escape(name)}: <b>{count}</b>")
    await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)