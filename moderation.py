"""Moderation ("Rose-lite") and Reminders module for SHR Get Chatbot v2.0.

Includes:
- /warn, /warns, /resetwarns (default warn limit: 3 -> auto BAN)
- /mute, /unmute, /ban, /dban, /unban, /kick, /del, /id
- 3-way target resolution (reply, numeric user_id, cached @username) + optional reason
- 4-5 rotating varied messages per moderation action
- /antispam on|off (duplicate/repeated messages only)
- /antilink on|off, /setrules, /rules, /setwelcome
- /remind, /remindlist, /delremind + background reminder loop
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import random
import re
import time
from collections import deque
from typing import Any

from telegram import ChatPermissions, Message, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from storage import BotStorage

logger = logging.getLogger("shr_get_chatbot.moderation")

# ---------------------------------------------------------------------------
# Rotating Varied Moderation Responses (4-5 options per action)
# ---------------------------------------------------------------------------

WARN_MESSAGES = (
    "{target} has been warned ({count}/{limit}).{reason}",
    "Warning issued to {target} ({count}/{limit}). Keep it clean!{reason}",
    "Careful, {target}. That is warning {count}/{limit}.{reason}",
    "Strike {count}/{limit} logged for {target}.{reason}",
    "Heads up {target}, warning {count}/{limit} recorded.{reason}",
)

AUTOBAN_MESSAGES = (
    "{target} hit {count}/{limit} warnings and has been banned.{reason}",
    "That is {count}/{limit} warnings. {target} has been shown the door (banned).{reason}",
    "Limit reached ({count}/{limit}): {target} is now banned.{reason}",
    "{target} ignored {limit} warnings and got banned.{reason}",
)

BAN_MESSAGES = (
    "{target} has been banned from the group.{reason}",
    "Done. {target} is banned.{reason}",
    "Ban hammer dropped on {target}.{reason}",
    "{target} has been removed permanently (banned).{reason}",
    "Bye {target}, you have been banned.{reason}",
)

UNBAN_MESSAGES = (
    "{target} has been unbanned.",
    "Ban lifted for {target}. Welcome back!",
    "Done. {target} can join the group again.",
    "{target} is off the ban list now.",
)

KICK_MESSAGES = (
    "{target} has been kicked from the group.{reason}",
    "Booted {target} out of the chat.{reason}",
    "{target} was removed (kicked). They can rejoin later if allowed.{reason}",
    "Done. {target} has been kicked.{reason}",
)

MUTE_MESSAGES = (
    "{target} has been muted{duration}.{reason}",
    "Quiet time for {target}{duration}.{reason}",
    "{target} is now muted{duration}.{reason}",
    "Done. {target} cannot send messages{duration}.{reason}",
)

UNMUTE_MESSAGES = (
    "{target} has been unmuted. Speak freely!",
    "Mute lifted for {target}.",
    "Done. {target} can chat again.",
    "{target} is back on the mic (unmuted).",
)

# ---------------------------------------------------------------------------
# Duplicate-Only Anti-Spam State (in RAM, lightweight)
# ---------------------------------------------------------------------------

_DUPLICATE_WINDOW_SECONDS = 45.0
_DUPLICATE_TRIGGER_COUNT = 3
_recent_msg_hashes: dict[tuple[int, int], deque[tuple[str, float]]] = {}

_LINK_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|t\.me/\S+|telegram\.me/\S+)",
    re.IGNORECASE,
)

# Duration parser for /mute and /remind (e.g., 10s, 5m, 2h, 1d, 1w)
_DURATION_TOKEN_RE = re.compile(r"^(\d+)([smhdw])$", re.IGNORECASE)
_DURATION_MULT = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}


def _get_storage(context: ContextTypes.DEFAULT_TYPE) -> BotStorage:
    return context.bot_data["state"].storage


def _get_owner_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    return context.bot_data["state"].config.owner_id


def _is_group(message: Message) -> bool:
    return message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


def _format_user_mention(user_id: int, display_name: str) -> str:
    safe_name = html.escape(display_name or str(user_id))
    return f'<a href="tg://user?id={user_id}">{safe_name}</a>'


def _reason_suffix(reason: str) -> str:
    clean = reason.strip()
    return f"\nReason: {html.escape(clean)}" if clean else ""


def parse_duration_seconds(token: str) -> int | None:
    """Parse a compact duration like 10m, 2h, 1d into seconds."""
    m = _DURATION_TOKEN_RE.match(token.strip())
    if not m:
        return None
    amount = int(m.group(1))
    unit = m.group(2).lower()
    if amount <= 0:
        return None
    return amount * _DURATION_MULT[unit]


def format_duration_human(seconds: int) -> str:
    if seconds % 86400 == 0:
        d = seconds // 86400
        return f"{d}d"
    if seconds % 3600 == 0:
        h = seconds // 3600
        return f"{h}h"
    if seconds % 60 == 0:
        m = seconds // 60
        return f"{m}m"
    return f"{seconds}s"


async def _is_admin(message: Message, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not _is_group(message):
        return False
    user = message.from_user
    if user is None:
        return False
    owner_id = _get_owner_id(context)
    if owner_id is not None and user.id == owner_id:
        return True
    if getattr(message, "sender_chat", None) and message.sender_chat.id == message.chat_id:
        return True
    try:
        member = await context.bot.get_chat_member(message.chat_id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


async def _require_group_admin(message: Message, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not _is_group(message):
        await message.reply_text("This command only works in group chats.")
        return False
    if not await _is_admin(message, context):
        await message.reply_text("Only group admins can use this command.")
        return False
    return True


async def _is_target_protected(chat_id: int, target_user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if target_user_id == context.bot.id:
        return True
    owner_id = _get_owner_id(context)
    if owner_id is not None and target_user_id == owner_id:
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, target_user_id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


def resolve_target_user(
    message: Message,
    args: list[str],
    storage: BotStorage,
) -> tuple[int | None, str, str, str | None]:
    """3-way target resolution: reply, numeric user_id, or cached @username.

    Returns: (user_id, display_name, remaining_args_text, error_message)
    """
    reply = message.reply_to_message
    if reply is not None and reply.from_user is not None:
        u = reply.from_user
        name = " ".join(p for p in (u.first_name or "", u.last_name or "") if p).strip() or u.username or str(u.id)
        return u.id, name, " ".join(args).strip(), None

    if not args:
        return None, "", "", "Reply to a user's message, pass their numeric user ID, or pass a cached @username."

    first = args[0].strip()
    rest = " ".join(args[1:]).strip()

    if first.isdigit():
        uid = int(first)
        return uid, str(uid), rest, None

    if first.startswith("@"):
        cached = storage.resolve_cached_username(message.chat_id, first)
        if cached is not None:
            uid, full_name = cached
            return uid, full_name or first, rest, None
        return (
            None,
            "",
            "",
            f"I have not seen {first} chat yet, so I cannot resolve their ID. Reply to their message or pass their numeric ID (use /id).",
        )

    return None, "", "", "Target not found. Reply to a user's message, pass a numeric user ID, or use a cached @username."


# ---------------------------------------------------------------------------
# /id
# ---------------------------------------------------------------------------

async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    lines = [f"<b>Chat ID:</b> <code>{message.chat_id}</code>"]
    if message.from_user:
        lines.append(f"<b>Your ID:</b> <code>{message.from_user.id}</code>")
    if message.reply_to_message and message.reply_to_message.from_user:
        ru = message.reply_to_message.from_user
        lines.append(f"<b>Replied User ID:</b> <code>{ru.id}</code>")
    if getattr(message, "is_topic_message", False) and message.message_thread_id:
        lines.append(f"<b>Topic ID:</b> <code>{message.message_thread_id}</code>")
    await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# Warnings: /warn, /warns, /resetwarns
# ---------------------------------------------------------------------------

async def cmd_warn(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, reason, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    if await _is_target_protected(message.chat_id, target_id, context):
        await message.reply_text("I cannot warn an admin, the bot, or the owner.")
        return

    settings = storage.get_group_settings(message.chat_id)
    limit = max(1, settings.warn_limit)
    count = storage.add_warning(message.chat_id, target_id)
    mention = _format_user_mention(target_id, target_name)

    if count >= limit:
        try:
            await context.bot.ban_chat_member(chat_id=message.chat_id, user_id=target_id)
            storage.reset_warnings(message.chat_id, target_id)
            text = random.choice(AUTOBAN_MESSAGES).format(
                target=mention, count=count, limit=limit, reason=_reason_suffix(reason)
            )
        except TelegramError as exc:
            text = f"Warning {count}/{limit} reached for {mention}, but I could not ban them ({html.escape(str(exc))})."
    else:
        text = random.choice(WARN_MESSAGES).format(
            target=mention, count=count, limit=limit, reason=_reason_suffix(reason)
        )

    await message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_warns(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not _is_group(message):
        return
    storage = _get_storage(context)
    args = context.args or []
    if message.reply_to_message or args:
        target_id, target_name, _, err = resolve_target_user(message, args, storage)
        if err or target_id is None:
            await message.reply_text(err or "Could not resolve target.")
            return
    elif message.from_user:
        target_id = message.from_user.id
        target_name = message.from_user.first_name or "You"
    else:
        return

    settings = storage.get_group_settings(message.chat_id)
    count = storage.get_warnings(message.chat_id, target_id)
    mention = _format_user_mention(target_id, target_name)
    await message.reply_text(
        f"{mention} has <b>{count}/{settings.warn_limit}</b> warnings.",
        parse_mode=ParseMode.HTML,
    )


async def cmd_resetwarns(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, _, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    storage.reset_warnings(message.chat_id, target_id)
    mention = _format_user_mention(target_id, target_name)
    await message.reply_text(f"Warnings cleared for {mention}.", parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# /ban, /dban, /unban, /kick, /mute, /unmute, /del
# ---------------------------------------------------------------------------

async def _do_ban(update: Update, context: ContextTypes.DEFAULT_TYPE, delete_replied: bool) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, reason, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    if await _is_target_protected(message.chat_id, target_id, context):
        await message.reply_text("I cannot ban an admin, the bot, or the owner.")
        return
    try:
        if delete_replied and message.reply_to_message is not None:
            try:
                await message.reply_to_message.delete()
            except TelegramError:
                pass
        await context.bot.ban_chat_member(chat_id=message.chat_id, user_id=target_id)
        mention = _format_user_mention(target_id, target_name)
        text = random.choice(BAN_MESSAGES).format(target=mention, reason=_reason_suffix(reason))
        await message.reply_text(text, parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        await message.reply_text(f"Could not ban user: {exc}")


async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _do_ban(update, context, delete_replied=False)


async def cmd_dban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _do_ban(update, context, delete_replied=True)


async def cmd_unban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, _, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    try:
        await context.bot.unban_chat_member(
            chat_id=message.chat_id, user_id=target_id, only_if_banned=True
        )
        mention = _format_user_mention(target_id, target_name)
        await message.reply_text(
            random.choice(UNBAN_MESSAGES).format(target=mention), parse_mode=ParseMode.HTML
        )
    except TelegramError as exc:
        await message.reply_text(f"Could not unban user: {exc}")


async def cmd_kick(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, reason, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    if await _is_target_protected(message.chat_id, target_id, context):
        await message.reply_text("I cannot kick an admin, the bot, or the owner.")
        return
    try:
        await context.bot.ban_chat_member(chat_id=message.chat_id, user_id=target_id)
        await context.bot.unban_chat_member(chat_id=message.chat_id, user_id=target_id)
        mention = _format_user_mention(target_id, target_name)
        text = random.choice(KICK_MESSAGES).format(target=mention, reason=_reason_suffix(reason))
        await message.reply_text(text, parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        await message.reply_text(f"Could not kick user: {exc}")


async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, rest, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return
    if await _is_target_protected(message.chat_id, target_id, context):
        await message.reply_text("I cannot mute an admin, the bot, or the owner.")
        return

    parts = rest.split()
    duration_sec: int | None = None
    reason = rest
    if parts:
        parsed = parse_duration_seconds(parts[0])
        if parsed is not None:
            duration_sec = parsed
            reason = " ".join(parts[1:]).strip()

    until_date = int(time.time()) + duration_sec if duration_sec else None
    dur_text = f" for {format_duration_human(duration_sec)}" if duration_sec else ""
    perms = ChatPermissions(can_send_messages=False)

    try:
        await context.bot.restrict_chat_member(
            chat_id=message.chat_id,
            user_id=target_id,
            permissions=perms,
            until_date=until_date,
        )
        mention = _format_user_mention(target_id, target_name)
        text = random.choice(MUTE_MESSAGES).format(
            target=mention, duration=dur_text, reason=_reason_suffix(reason)
        )
        await message.reply_text(text, parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        await message.reply_text(f"Could not mute user: {exc}")


async def cmd_unmute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    target_id, target_name, _, err = resolve_target_user(message, context.args or [], storage)
    if err or target_id is None:
        await message.reply_text(err or "Could not resolve target.")
        return

    perms = ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True,
    )
    try:
        await context.bot.restrict_chat_member(
            chat_id=message.chat_id, user_id=target_id, permissions=perms
        )
        mention = _format_user_mention(target_id, target_name)
        await message.reply_text(
            random.choice(UNMUTE_MESSAGES).format(target=mention), parse_mode=ParseMode.HTML
        )
    except TelegramError as exc:
        await message.reply_text(f"Could not unmute user: {exc}")


async def cmd_del(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    if message.reply_to_message is None:
        await message.reply_text("Reply to a message with /del to delete it.")
        return
    try:
        await message.reply_to_message.delete()
    except TelegramError as exc:
        await message.reply_text(f"Could not delete message: {exc}")
        return
    try:
        await message.delete()
    except TelegramError:
        pass


# ---------------------------------------------------------------------------
# Group Settings: /antispam, /antilink, /setrules, /rules, /setwelcome
# ---------------------------------------------------------------------------

async def _toggle_setting(
    update: Update, context: ContextTypes.DEFAULT_TYPE, field: str, label: str
) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    args = context.args or []
    if not args or args[0].lower() not in {"on", "off"}:
        settings = storage.get_group_settings(message.chat_id)
        current = "ON" if getattr(settings, field) else "OFF"
        await message.reply_text(
            f"{label} is currently <b>{current}</b>.\nUsage: <code>/{label.lower().replace('-', '').replace(' ', '')} on|off</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    val = args[0].lower() == "on"
    storage.update_group_setting(message.chat_id, field, val)
    await message.reply_text(f"{label} turned <b>{'ON' if val else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


async def cmd_antispam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _toggle_setting(update, context, "antispam_enabled", "Anti-Spam")


async def cmd_antilink(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _toggle_setting(update, context, "antilink_enabled", "Anti-Link")


async def cmd_setrules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    raw = re.sub(r"^/setrules(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    if not raw and message.reply_to_message:
        raw = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not raw:
        await message.reply_text("Usage: <code>/setrules &lt;group rules&gt;</code>", parse_mode=ParseMode.HTML)
        return
    storage.update_group_setting(message.chat_id, "rules_text", raw[:2000])
    await message.reply_text("Group rules updated!")


async def cmd_rules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not _is_group(message):
        return
    settings = _get_storage(context).get_group_settings(message.chat_id)
    if not settings.rules_text.strip():
        await message.reply_text("No rules set yet. Admins can set them with /setrules.")
        return
    await message.reply_text(
        f"<b>Group Rules</b>\n\n{html.escape(settings.rules_text)}",
        parse_mode=ParseMode.HTML,
    )


async def cmd_setwelcome(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await _require_group_admin(message, context):
        return
    storage = _get_storage(context)
    raw = re.sub(r"^/setwelcome(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    if not raw and message.reply_to_message:
        raw = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not raw:
        await message.reply_text(
            "Usage: <code>/setwelcome Welcome {name}!</code> (use <code>{name}</code> for the member's name)",
            parse_mode=ParseMode.HTML,
        )
        return
    storage.update_group_setting(message.chat_id, "welcome_text", raw[:1000])
    await message.reply_text("Custom welcome message saved!")


async def check_group_moderation(
    message: Message, context: ContextTypes.DEFAULT_TYPE, text: str
) -> bool:
    """Enforce duplicate-only anti-spam and anti-link rules. Returns True if message was deleted."""
    if not _is_group(message) or not message.from_user or message.from_user.is_bot:
        return False
    storage = _get_storage(context)
    settings = storage.get_group_settings(message.chat_id)
    if not (settings.antispam_enabled or settings.antilink_enabled):
        return False
    if await _is_admin(message, context):
        return False

    clean = (text or "").strip()
    if not clean:
        return False

    # Anti-Link check
    if settings.antilink_enabled and _LINK_RE.search(clean):
        try:
            await message.delete()
            mention = _format_user_mention(message.from_user.id, message.from_user.first_name or "User")
            await context.bot.send_message(
                chat_id=message.chat_id,
                text=f"{mention}, links are not allowed in this group.",
                parse_mode=ParseMode.HTML,
                message_thread_id=message.message_thread_id if getattr(message, "is_topic_message", False) else None,
            )
            return True
        except TelegramError:
            return False

    # Duplicate-only Anti-Spam check (repeated identical text only)
    if settings.antispam_enabled:
        norm = re.sub(r"\s+", " ", clean.lower())
        if len(norm) >= 2:
            digest = hashlib.blake2b(norm.encode("utf-8"), digest_size=8).hexdigest()
            key = (message.chat_id, message.from_user.id)
            now = time.monotonic()
            dq = _recent_msg_hashes.setdefault(key, deque(maxlen=10))
            while dq and now - dq[0][1] > _DUPLICATE_WINDOW_SECONDS:
                dq.popleft()
            dq.append((digest, now))
            dup_count = sum(1 for h, _ in dq if h == digest)
            if dup_count >= _DUPLICATE_TRIGGER_COUNT:
                try:
                    await message.delete()
                    mention = _format_user_mention(message.from_user.id, message.from_user.first_name or "User")
                    await context.bot.send_message(
                        chat_id=message.chat_id,
                        text=f"{mention}, please stop repeating the same message.",
                        parse_mode=ParseMode.HTML,
                        message_thread_id=message.message_thread_id if getattr(message, "is_topic_message", False) else None,
                    )
                    return True
                except TelegramError:
                    return False

    return False


# ---------------------------------------------------------------------------
# Reminders: /remind, /remindlist, /delremind + Background Loop
# ---------------------------------------------------------------------------

async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create a persistent on-disk reminder. Usage: /remind 10m drink water"""
    message = update.effective_message
    if not message or not message.from_user:
        return
    raw = re.sub(r"^/remind(?:@\w+)?\s*", "", message.text or "", count=1, flags=re.IGNORECASE).strip()
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        await message.reply_text(
            "Usage: <code>/remind 10m drink water</code>\nUnits: s, m, h, d, w",
            parse_mode=ParseMode.HTML,
        )
        return
    seconds = parse_duration_seconds(parts[0])
    if seconds is None:
        await message.reply_text(
            "Invalid time format. Try <code>10s</code>, <code>15m</code>, <code>2h</code>, <code>1d</code>, or <code>1w</code>.",
            parse_mode=ParseMode.HTML,
        )
        return
    if seconds > 365 * 86400:
        await message.reply_text("Maximum reminder time is 365 days.")
        return
    rem_text = parts[1].strip()[:400]
    storage = _get_storage(context)
    is_topic = bool(getattr(message, "is_topic_message", False))
    thread_id = (message.message_thread_id or 0) if is_topic else 0
    rec = storage.add_reminder(
        chat_id=message.chat_id,
        thread_id=thread_id,
        creator_user_id=message.from_user.id,
        creator_name=message.from_user.first_name or message.from_user.username or "User",
        text=rem_text,
        due_ts=time.time() + seconds,
    )
    await message.reply_text(
        f"Reminder set (ID: <code>{rec.reminder_id}</code>) in {format_duration_human(seconds)}:\n{html.escape(rem_text)}",
        parse_mode=ParseMode.HTML,
    )


async def cmd_remindlist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.from_user:
        return
    storage = _get_storage(context)
    items = storage.list_user_reminders(message.from_user.id, chat_id=message.chat_id)
    if not items:
        await message.reply_text("You have no active reminders in this chat.")
        return
    now = time.time()
    lines = ["<b>Your Active Reminders:</b>"]
    for rec in items[:15]:
        left = max(1, int(rec.due_ts - now))
        lines.append(
            f"• <code>{rec.reminder_id}</code> (in {format_duration_human(left)}): {html.escape(rec.text)}"
        )
    lines.append("\nDelete one with <code>/delremind ID</code>")
    await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def cmd_delremind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.from_user:
        return
    args = context.args or []
    if not args:
        await message.reply_text("Usage: <code>/delremind ID</code>", parse_mode=ParseMode.HTML)
        return
    rid = args[0].strip().upper()
    storage = _get_storage(context)
    status = storage.delete_reminder_by_creator(rid, message.from_user.id)
    if status == "deleted":
        await message.reply_text(f"Reminder <code>{html.escape(rid)}</code> deleted.", parse_mode=ParseMode.HTML)
    elif status == "forbidden":
        await message.reply_text("Only the person who created this reminder can delete it.")
    else:
        await message.reply_text(f"Reminder <code>{html.escape(rid)}</code> not found.", parse_mode=ParseMode.HTML)


async def reminder_worker_loop(application: Any, storage: BotStorage, stop_event: asyncio.Event) -> None:
    """Poll SQLite every 20 seconds and fire due reminders."""
    while not stop_event.is_set():
        try:
            due = storage.pop_due_reminders(time.time())
            for rec in due:
                mention = _format_user_mention(rec.creator_user_id, rec.creator_name)
                msg_text = f"<b>Reminder</b> for {mention}:\n{html.escape(rec.text)}"
                try:
                    await application.bot.send_message(
                        chat_id=rec.chat_id,
                        text=msg_text,
                        parse_mode=ParseMode.HTML,
                        message_thread_id=rec.thread_id if rec.thread_id else None,
                    )
                except TelegramError as exc:
                    logger.warning("Failed to deliver reminder %s: %s", rec.reminder_id, exc)
        except Exception as exc:
            logger.debug("Reminder loop error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass