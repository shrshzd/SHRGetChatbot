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

import asyncio
import hashlib
import html
import io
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

# Curated SFW multi-universe character pool (anime, manga, manhwa, cartoons, comics, Indian shows)
FALLBACK_CHARACTERS: tuple[tuple[str, str], ...] = (
    # Existing anime classics
    ("Naruto Uzumaki", "Naruto"),
    ("Itachi Uchiha", "Naruto"),
    ("Kakashi Hatake", "Naruto"),
    ("Monkey D. Luffy", "One Piece"),
    ("Roronoa Zoro", "One Piece"),
    ("Levi Ackerman", "Attack on Titan"),
    ("Eren Yeager", "Attack on Titan"),
    ("Satoru Gojo", "Jujutsu Kaisen"),
    ("Tanjiro Kamado", "Demon Slayer"),
    ("Light Yagami", "Death Note"),
    ("L Lawliet", "Death Note"),
    ("Shigeo Kageyama", "Mob Psycho 100"),
    ("Izuku Midoriya", "My Hero Academia"),
    ("Spike Spiegel", "Cowboy Bebop"),
    ("Killua Zoldyck", "Hunter x Hunter"),
    ("Gon Freecss", "Hunter x Hunter"),

    # Komi Can't Communicate
    ("Shouko Komi", "Komi Can't Communicate"),
    ("Hitohito Tadano", "Komi Can't Communicate"),
    ("Najimi Osana", "Komi Can't Communicate"),

    # The Helpful Fox Senko-san
    ("Senko", "The Helpful Fox Senko-san"),
    ("Kuroto Nakano", "The Helpful Fox Senko-san"),
    ("Shiro", "The Helpful Fox Senko-san"),

    # That Time I Got Reincarnated as a Slime
    ("Rimuru Tempest", "That Time I Got Reincarnated as a Slime"),
    ("Veldora Tempest", "That Time I Got Reincarnated as a Slime"),
    ("Milim Nava", "That Time I Got Reincarnated as a Slime"),
    ("Benimaru", "That Time I Got Reincarnated as a Slime"),

    # Love Advice from the Great Duke of Hell
    ("Paul", "Love Advice from the Great Duke of Hell"),
    ("Astaroth", "Love Advice from the Great Duke of Hell"),
    ("Elena", "Love Advice from the Great Duke of Hell"),

    # The Greatest Estate Developer
    ("Lloyd Frontera", "The Greatest Estate Developer"),
    ("Javier Asrahan", "The Greatest Estate Developer"),
    ("Alicia Termina Magentano", "The Greatest Estate Developer"),

    # One Punch Man
    ("Saitama", "One-Punch Man"),
    ("Genos", "One-Punch Man"),
    ("Tatsumaki", "One-Punch Man"),
    ("Garou", "One-Punch Man"),
    ("King", "One-Punch Man"),

    # Dragon Ball (all series)
    ("Son Goku", "Dragon Ball"),
    ("Vegeta", "Dragon Ball"),
    ("Gohan", "Dragon Ball"),
    ("Piccolo", "Dragon Ball"),
    ("Future Trunks", "Dragon Ball"),
    ("Frieza", "Dragon Ball"),
    ("Broly", "Dragon Ball"),
    ("Beerus", "Dragon Ball"),

    # We Bare Bears
    ("Grizzly", "We Bare Bears"),
    ("Panda", "We Bare Bears"),
    ("Ice Bear", "We Bare Bears"),

    # The Powerpuff Girls (classic & PPGZ anime)
    ("Blossom", "The Powerpuff Girls"),
    ("Bubbles", "The Powerpuff Girls"),
    ("Buttercup", "The Powerpuff Girls"),
    ("Mojo Jojo", "The Powerpuff Girls"),
    ("Professor Utonium", "The Powerpuff Girls"),

    # Fullmetal Alchemist
    ("Edward Elric", "Fullmetal Alchemist"),
    ("Alphonse Elric", "Fullmetal Alchemist"),
    ("Roy Mustang", "Fullmetal Alchemist"),
    ("Winry Rockbell", "Fullmetal Alchemist"),

    # Dr. Stone
    ("Senku Ishigami", "Dr. Stone"),
    ("Taiju Oki", "Dr. Stone"),
    ("Chrome", "Dr. Stone"),
    ("Kohaku", "Dr. Stone"),

    # Uncle Grandpa
    ("Uncle Grandpa", "Uncle Grandpa"),
    ("Pizza Steve", "Uncle Grandpa"),
    ("Mr. Gus", "Uncle Grandpa"),
    ("Belly Bag", "Uncle Grandpa"),

    # Johnny Bravo
    ("Johnny Bravo", "Johnny Bravo"),
    ("Suzy", "Johnny Bravo"),
    ("Carl Chryniszzswics", "Johnny Bravo"),

    # Johnny Test
    ("Johnny Test", "Johnny Test"),
    ("Dukey", "Johnny Test"),
    ("Susan Test", "Johnny Test"),
    ("Mary Test", "Johnny Test"),

    # Courage the Cowardly Dog
    ("Courage", "Courage the Cowardly Dog"),
    ("Muriel Bagge", "Courage the Cowardly Dog"),
    ("Eustace Bagge", "Courage the Cowardly Dog"),

    # Cyberpunk: Edgerunners
    ("David Martinez", "Cyberpunk: Edgerunners"),
    ("Lucy", "Cyberpunk: Edgerunners"),
    ("Rebecca", "Cyberpunk: Edgerunners"),
    ("Maine", "Cyberpunk: Edgerunners"),

    # Frieren: Beyond Journey's End
    ("Frieren", "Frieren: Beyond Journey's End"),
    ("Fern", "Frieren: Beyond Journey's End"),
    ("Stark", "Frieren: Beyond Journey's End"),
    ("Himmel", "Frieren: Beyond Journey's End"),

    # The Misfit of Demon King Academy
    ("Anos Voldigoad", "The Misfit of Demon King Academy"),
    ("Misha Necron", "The Misfit of Demon King Academy"),
    ("Sasha Necron", "The Misfit of Demon King Academy"),

    # Solo Leveling
    ("Sung Jinwoo", "Solo Leveling"),
    ("Cha Hae-In", "Solo Leveling"),
    ("Igris", "Solo Leveling"),
    ("Beru", "Solo Leveling"),

    # Steven Universe
    ("Steven Universe", "Steven Universe"),
    ("Garnet", "Steven Universe"),
    ("Amethyst", "Steven Universe"),
    ("Pearl", "Steven Universe"),

    # The Jungle Book
    ("Mowgli", "The Jungle Book"),
    ("Baloo", "The Jungle Book"),
    ("Bagheera", "The Jungle Book"),
    ("Shere Khan", "The Jungle Book"),

    # Moon Knight
    ("Moon Knight", "Moon Knight"),
    ("Marc Spector", "Moon Knight"),
    ("Steven Grant", "Moon Knight"),
    ("Khonshu", "Moon Knight"),

    # Spider-Man (cartoons & anime)
    ("Spider-Man", "Spider-Man"),
    ("Peter Parker", "Spider-Man"),
    ("Miles Morales", "Spider-Man"),
    ("Spider-Gwen", "Spider-Man"),
    ("Venom", "Spider-Man"),

    # Avengers (cartoons & anime)
    ("Iron Man", "Avengers"),
    ("Captain America", "Avengers"),
    ("Thor", "Avengers"),
    ("Hulk", "Avengers"),
    ("Black Widow", "Avengers"),
    ("Hawkeye", "Avengers"),

    # DC (all shows)
    ("Batman", "DC"),
    ("Superman", "DC"),
    ("Wonder Woman", "DC"),
    ("The Flash", "DC"),
    ("Green Lantern", "DC"),
    ("Joker", "DC"),
    ("Robin", "DC"),

    # Ed, Edd n Eddy
    ("Ed", "Ed, Edd n Eddy"),
    ("Edd", "Ed, Edd n Eddy"),
    ("Eddy", "Ed, Edd n Eddy"),
    ("Plank", "Ed, Edd n Eddy"),

    # Pokemon (all series)
    ("Pikachu", "Pokemon"),
    ("Ash Ketchum", "Pokemon"),
    ("Charizard", "Pokemon"),
    ("Mewtwo", "Pokemon"),
    ("Greninja", "Pokemon"),
    ("Lucario", "Pokemon"),
    ("Eevee", "Pokemon"),

    # Beyblade (all series)
    ("Tyson Granger", "Beyblade"),
    ("Kai Hiwatari", "Beyblade"),
    ("Gingka Hagane", "Beyblade"),
    ("Ryuga", "Beyblade"),
    ("Valt Aoi", "Beyblade"),

    # Avatar: The Last Airbender
    ("Aang", "Avatar: The Last Airbender"),
    ("Katara", "Avatar: The Last Airbender"),
    ("Sokka", "Avatar: The Last Airbender"),
    ("Toph Beifong", "Avatar: The Last Airbender"),
    ("Zuko", "Avatar: The Last Airbender"),
    ("Iroh", "Avatar: The Last Airbender"),
    ("Appa", "Avatar: The Last Airbender"),

    # Doraemon
    ("Doraemon", "Doraemon"),
    ("Nobita Nobi", "Doraemon"),
    ("Shizuka Minamoto", "Doraemon"),
    ("Gian", "Doraemon"),
    ("Suneo", "Doraemon"),

    # Shinchan
    ("Shinchan Nohara", "Shinchan"),
    ("Shiro", "Shinchan"),
    ("Kazama", "Shinchan"),
    ("Himawari", "Shinchan"),

    # Dandadan
    ("Momo Ayase", "Dandadan"),
    ("Okarun", "Dandadan"),
    ("Turbo Granny", "Dandadan"),
    ("Seiko Ayase", "Dandadan"),

    # Transformers (all series)
    ("Optimus Prime", "Transformers"),
    ("Bumblebee", "Transformers"),
    ("Megatron", "Transformers"),
    ("Starscream", "Transformers"),
    ("Soundwave", "Transformers"),

    # Spy x Family
    ("Loid Forger", "Spy x Family"),
    ("Yor Forger", "Spy x Family"),
    ("Anya Forger", "Spy x Family"),
    ("Bond Forger", "Spy x Family"),

    # Zak Storm
    ("Zak Storm", "Zak Storm"),
    ("Calabrass", "Zak Storm"),
    ("Cece", "Zak Storm"),
    ("Clovis", "Zak Storm"),

    # Slugterra
    ("Eli Shane", "Slugterra"),
    ("Burpy", "Slugterra"),
    ("Trixie Sting", "Slugterra"),
    ("Pronto", "Slugterra"),

    # Reincarnated as a Sword
    ("Fran", "Reincarnated as a Sword"),
    ("Teacher", "Reincarnated as a Sword"),

    # So I'm a Spider, So What?
    ("Kumoko", "So I'm a Spider, So What?"),
    ("Shun", "So I'm a Spider, So What?"),

    # Chhota Bheem
    ("Chhota Bheem", "Chhota Bheem"),
    ("Raju", "Chhota Bheem"),
    ("Chutki", "Chhota Bheem"),
    ("Jaggu", "Chhota Bheem"),
    ("Kalia", "Chhota Bheem"),

    # Phineas and Ferb
    ("Phineas Flynn", "Phineas and Ferb"),
    ("Ferb Fletcher", "Phineas and Ferb"),
    ("Perry the Platypus", "Phineas and Ferb"),
    ("Dr. Doofenshmirtz", "Phineas and Ferb"),
    ("Candace Flynn", "Phineas and Ferb"),

    # Oggy and the Cockroaches
    ("Oggy", "Oggy and the Cockroaches"),
    ("Jack", "Oggy and the Cockroaches"),
    ("Joey", "Oggy and the Cockroaches"),
    ("Marky", "Oggy and the Cockroaches"),
    ("Dee Dee", "Oggy and the Cockroaches"),

    # Motu Patlu
    ("Motu", "Motu Patlu"),
    ("Patlu", "Motu Patlu"),
    ("Dr. Jhatka", "Motu Patlu"),
    ("Ghasitaram", "Motu Patlu"),
    ("John the Don", "Motu Patlu"),

    # Bocchi the Rock!
    ("Hitori Gotoh", "Bocchi the Rock!"),
    ("Nijika Ijichi", "Bocchi the Rock!"),
    ("Ryo Yamada", "Bocchi the Rock!"),
    ("Ikuyo Kita", "Bocchi the Rock!"),

    # Popeye
    ("Popeye", "Popeye"),
    ("Olive Oyl", "Popeye"),
    ("Bluto", "Popeye"),

    # SpongeBob SquarePants
    ("SpongeBob SquarePants", "SpongeBob SquarePants"),
    ("Patrick Star", "SpongeBob SquarePants"),
    ("Squidward Tentacles", "SpongeBob SquarePants"),
    ("Mr. Krabs", "SpongeBob SquarePants"),
    ("Sandy Cheeks", "SpongeBob SquarePants"),
    ("Plankton", "SpongeBob SquarePants"),

    # Power Rangers (all series)
    ("Jason Lee Scott", "Power Rangers"),
    ("Tommy Oliver", "Power Rangers"),
    ("Kimberly Hart", "Power Rangers"),
    ("Lord Zedd", "Power Rangers"),
    ("Zordon", "Power Rangers"),

    # Tom and Jerry
    ("Tom", "Tom and Jerry"),
    ("Jerry", "Tom and Jerry"),
    ("Spike", "Tom and Jerry"),

    # Zig & Sharko
    ("Zig", "Zig & Sharko"),
    ("Sharko", "Zig & Sharko"),
    ("Marina", "Zig & Sharko"),
    ("Bernie", "Zig & Sharko"),

    # Dexter's Laboratory
    ("Dexter", "Dexter's Laboratory"),
    ("Dee Dee", "Dexter's Laboratory"),
    ("Mandark", "Dexter's Laboratory"),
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


def get_active_spawn_claim_command(
    chat_id: int, reply_to_message_id: int | None
) -> str | None:
    """Return the active claim command if replying directly to the current card spawn."""
    if reply_to_message_id is None:
        return None
    spawn = _active_spawns.get(chat_id)
    if spawn is None or spawn.message_id != reply_to_message_id:
        return None
    return spawn.claim_command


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

# Deterministic card rarity tiers (zero DB migration required)
_RARITY_TIERS: tuple[tuple[int, str, str], ...] = (
    (93, "Legendary", "🟡"),
    (78, "Epic", "🟣"),
    (50, "Rare", "🔵"),
    (0, "Common", "⚪"),
)


def get_card_rarity(card_name: str) -> tuple[str, str]:
    """Return a consistent (rarity_label, badge_emoji) pair for a character name."""
    norm = _normalize_name(card_name)
    digest = hashlib.blake2b(norm.encode("utf-8"), digest_size=2).digest()
    bucket = int.from_bytes(digest, "big") % 100
    for threshold, label, badge in _RARITY_TIERS:
        if bucket >= threshold:
            return label, badge
    return "Common", "⚪"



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


_HTTP_HEADERS = {
    "User-Agent": "SHRGetChatbot/2.0 (+https://github.com/shrshzd/SHRGetChatbot)",
    "Accept": "application/json",
}
_IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SHRGetChatbot/2.0)",
    "Accept": "image/*,*/*;q=0.8",
}
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_CHARACTER_CACHE_LIMIT = 75
_character_cache: list[tuple[str, str, str]] = []


async def _fetch_random_jikan_character() -> tuple[str, str, str]:
    """Fetch a random popular SFW anime character from Jikan API with retry & RAM cache."""
    for attempt in range(2):
        try:
            page = random.randint(1, 15)
            async with httpx.AsyncClient(timeout=12.0, headers=_HTTP_HEADERS) as client:
                resp = await client.get(
                    JIKAN_CHARACTERS_URL,
                    params={"order_by": "favorites", "sort": "desc", "limit": 25, "page": page},
                )
            if resp.status_code == 200:
                items = resp.json().get("data") or []
                valid: list[tuple[str, str, str]] = []
                for item in items:
                    name = str(item.get("name") or "").strip()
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
                    _character_cache.extend(valid)
                    if len(_character_cache) > _CHARACTER_CACHE_LIMIT:
                        del _character_cache[: len(_character_cache) - _CHARACTER_CACHE_LIMIT]
                    return random.choice(valid)
            elif resp.status_code == 429 and attempt == 0:
                await asyncio.sleep(1.0)
                continue
            else:
                logger.warning("Jikan API returned status %s (attempt %s)", resp.status_code, attempt + 1)
        except Exception as exc:
            logger.warning("Jikan API fetch failed (attempt %s): %s", attempt + 1, exc)
            if attempt == 0:
                await asyncio.sleep(0.6)

    if _character_cache:
        return random.choice(_character_cache)

    name, show = random.choice(FALLBACK_CHARACTERS)
    img = await _fetch_curated_image(name, show)
    return name, show, img


_curated_image_cache: dict[str, str] = {}


async def _fetch_curated_image(name: str, show: str) -> str:
    """Try Jikan character search or Wikipedia summary thumbnail for curated characters."""
    cache_key = f"{name.lower()}|{show.lower()}"
    if cache_key in _curated_image_cache:
        return _curated_image_cache[cache_key]

    # 1. Try Jikan search (covers anime & manga)
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=_HTTP_HEADERS) as client:
            resp = await client.get(
                JIKAN_CHARACTERS_URL,
                params={"q": name, "limit": 3},
            )
        if resp.status_code == 200:
            items = resp.json().get("data") or []
            for item in items:
                img = (
                    ((item.get("images") or {}).get("jpg") or {}).get("image_url")
                    or ((item.get("images") or {}).get("webp") or {}).get("image_url")
                    or ""
                )
                if img and "questionmark" not in str(img).lower():
                    _curated_image_cache[cache_key] = str(img)
                    return str(img)
    except Exception as exc:
        logger.debug("Curated Jikan search failed for %s: %s", name, exc)

    # 2. Try Wikipedia REST summary thumbnail (covers cartoons, comics, Indian shows)
    for title in (f"{name} ({show})", name):
        try:
            slug = title.replace(" ", "_")
            url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=True, headers=_HTTP_HEADERS) as client:
                resp = await client.get(url)
            if resp.status_code == 200:
                thumb = ((resp.json().get("thumbnail") or {}).get("source")) or ""
                if thumb:
                    _curated_image_cache[cache_key] = str(thumb)
                    return str(thumb)
        except Exception as exc:
            logger.debug("Wikipedia thumbnail lookup failed for %s: %s", title, exc)

    _curated_image_cache[cache_key] = ""
    return ""


async def _pick_spawn_character() -> tuple[str, str, str]:
    """Mix curated multi-universe shows (55%) with random Jikan anime characters (45%).

    Retries up to 4 curated characters to ensure spawns almost always have a real image,
    falling back to random Jikan characters if none return an image URL.
    """
    if random.random() < 0.55:
        candidates = random.sample(FALLBACK_CHARACTERS, k=min(4, len(FALLBACK_CHARACTERS)))
        for name, show in candidates:
            img = await _fetch_curated_image(name, show)
            if img:
                return name, show, img
    return await _fetch_random_jikan_character()


async def _download_image_bytes(image_url: str) -> bytes | None:
    """Download card image bytes into RAM so Telegram does not fail on hotlink blocks."""
    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=_IMAGE_HEADERS,
        ) as client:
            resp = await client.get(image_url)
        if resp.status_code == 200 and resp.content and len(resp.content) <= _MAX_IMAGE_BYTES:
            ctype = (resp.headers.get("content-type") or "").lower()
            if not ctype or ctype.startswith("image/"):
                return resp.content
    except Exception as exc:
        logger.debug("Card image download failed (%s): %s", image_url, exc)
    return None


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

    card_name, anime_title, image_url = await _pick_spawn_character()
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
    rarity_label, rarity_badge = get_card_rarity(card_name)
    caption = (
        f"<b>A new character appeared!</b>\n"
        f"Rarity: {rarity_badge} <b>{rarity_label}</b>\n"
        f"Hint: <code>{html.escape(hint_text)}</code> ({html.escape(anime_title)})\n\n"
        f"Claim it first with:\n<code>/{claim_cmd} &lt;name&gt;</code>"
    )
    thread_id = message.message_thread_id if getattr(message, "is_topic_message", False) else None
    sent = None
    try:
        if image_url:
            img_bytes = await _download_image_bytes(image_url)
            if img_bytes:
                buf = io.BytesIO(img_bytes)
                buf.name = "card.jpg"
                try:
                    sent = await context.bot.send_photo(
                        chat_id=message.chat_id,
                        photo=buf,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        message_thread_id=thread_id,
                    )
                except TelegramError as exc:
                    logger.debug("send_photo(bytes) failed: %s", exc)
            if sent is None:
                try:
                    sent = await context.bot.send_photo(
                        chat_id=message.chat_id,
                        photo=image_url,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        message_thread_id=thread_id,
                    )
                except TelegramError as exc:
                    logger.debug("send_photo(url) failed: %s", exc)
        if sent is None:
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
    rarity_label, rarity_badge = get_card_rarity(spawn.card_name)
    await message.reply_text(
        f"<b>{html.escape(display_name)}</b> claimed {rarity_badge} <b>{html.escape(spawn.card_name)}</b> "
        f"(<i>{rarity_label}</i>)! Check your cards with /collection.",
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
        rarity_label, rarity_badge = get_card_rarity(card_name)
        lines.append(f"{idx}. {rarity_badge} {html.escape(card_name)} <i>({rarity_label})</i>")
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