# SHR Get Chatbot

**Your smart all-in-one AI companion for Telegram.**  
Part of the **SHR Ecosystem** alongside [@SHRGetMediaBot](https://t.me/SHRGetMediaBot) and [@SHRGetTranslationBot](https://t.me/SHRGetTranslationBot).

[https://img.shields.io/badge/version-v2.0-10B981?style=flat-square]
[https://img.shields.io/badge/Python-3.11+-111827?style=flat-square&logo=python&logoColor=white]
[https://img.shields.io/badge/Telegram-Bot%20API-26A5E4?style=flat-square&logo=telegram&logoColor=white]
[https://img.shields.io/badge/Storage-SQLite%20WAL-003B57?style=flat-square&logo=sqlite&logoColor=white]

[Open Bot](https://t.me/SHRGetChatbot) | [Updates](https://t.me/SHRGetUpdates) | [Support](https://t.me/SHRGetSupport) | [Privacy Policy](PRIVACY_POLICY.md)

## Overview

**SHR Get Chatbot** (`@SHRGetChatbot`) brings AI chat, web search, voice generation, quote stickers, device-geek lookups, lightweight group moderation, reminders, and optional SFW anime card games into one clean, modular Python bot designed for low-RAM containers (256 MiB RAM).

## Features

- **AI Chat & Tools:** Context-aware replies (`/ask`, `/detail`), live web search (`/search`), chat and message summaries (`/summary`), voice/audio transcription (`/transcript`), image analysis, and comedic roasts (`/roast`).
- **Voice & Stickers:** Auto Hindi/English neural TTS voice notes (`/speak` via `edge-tts`, streamed in RAM) and dark-theme QuotLy-style stickers (`/q`).
- **Device & Tech Lookups:** Quick hardware specs (`/specs`), device codename lookup (`/codename`), and plain-English tech explainers (`/whatis`).
- **Smart Formatting:** Markdown-to-Telegram HTML converter with plain-text fallback and automatic file attachments for large code blocks.
- **Moderation & Anti-Spam:** Rose-lite group moderation (`/warn`, `/mute`, `/ban`, `/dban`, `/kick`, `/del`, `/id`), duplicate-only anti-spam (`/antispam`), link filtering (`/antilink`), custom rules (`/setrules`, `/rules`), and welcome messages (`/setwelcome`).
- **Reminders:** Persistent reminders with short IDs (`/remind`, `/remindlist`, `/delremind`) powered by a lightweight background worker.
- **Optional Card Games:** SFW anime character collection games (`/games on|off`, `/collect`, `/guess`, `/collection`, `/top`) using the free Jikan API with an offline fallback.
- **Interactive UI:** Compact `/start` card and category-based inline `/help` menu.

## Commands

### AI & Productivity

| Command | Description |
| :--- | :--- |
| `/ask <prompt>` | Ask anything (supports replies and images) |
| `/detail <topic>` | Get a deeper, detailed explanation |
| `/summary [count]` | Summarize a message or recent group chat |
| `/search <query>` | Search the web with grounded results |
| `/transcript` | Transcribe a replied voice or audio message |
| `/roast` | Savage comedic roast (owner-safe) |
| `/reset` | Clear conversation context (admin-only in groups) |
| `/resetdata [scope]` | Reset stored group data (`all`, `warns`, `settings`, `games`, `reminders`) |

### Voice, Stickers & Device Tech

| Command | Description |
| :--- | :--- |
| `/speak <text>` | Convert text to a Hindi or English voice note |
| `/q` / `/quote` | Turn a replied message into a dark-theme sticker |
| `/specs <device>` | Look up phone, tablet, or laptop specs |
| `/codename <name>` | Identify a device codename |
| `/whatis <term>` | Explain a tech or hardware term |

### Moderation & Anti-Spam (Groups)

| Command | Description |
| :--- | :--- |
| `/warn`, `/warns`, `/resetwarns` | Manage user warnings (default 3 warns = auto ban) |
| `/mute`, `/unmute` | Restrict or restore sending permissions |
| `/ban`, `/dban`, `/unban`, `/kick` | Remove or unban members |
| `/del` | Delete a replied message |
| `/id` | Show user and chat IDs |
| `/antispam on\|off` | Toggle duplicate-message anti-spam filter |
| `/antilink on\|off` | Toggle link filtering |
| `/setrules`, `/rules` | Configure and display group rules |
| `/setwelcome <text>` | Set a custom welcome message (`{name}` supported) |

### Reminders, Games & Utility

| Command | Description |
| :--- | :--- |
| `/remind <time> <text>` | Schedule a persistent reminder |
| `/remindlist` | List your active reminders |
| `/delremind <id>` | Delete a reminder by short ID |
| `/games on\|off` | Enable or disable card games in a group (default OFF) |
| `/collect <name>` / `/guess <name>` | Claim a spawned character card |
| `/collection`, `/top` | View your cards or the group leaderboard |
| `/start`, `/help`, `/ping`, `/privacy` | Core bot info, menu, status, and Privacy Policy |

## Project Structure

- `bot.py`: Core bot logic, AI pipeline, formatting & handlers
- `storage.py`: Thread-safe SQLite WAL storage layer (`bot_data.db`)
- `extras.py`: `/speak` TTS, `/q` QuotLy stickers & reactions
- `moderation.py`: Moderation, anti-spam, rules, welcome & reminders
- `games.py`: Optional SFW anime card collection games
- `commands.txt`: Top 20 commands for `@BotFather` `/setcommands`
- `env_example.txt`: Environment variable template
- `requirements.txt`: Python dependencies
- `PRIVACY_POLICY.md`: Full v2.0 Privacy Policy
- `README.md`: Project overview

## Quick Start

1. **Clone the repository**
   `git clone https://github.com/shrshzd/SHRGetChatbot.git && cd SHRGetChatbot`
2. **Install dependencies (Python 3.11+)**
   `pip install -r requirements.txt`
3. **Configure environment**
   `cp env_example.txt .env` (then add your bot token, AI API keys, and optional `DB_FILE`, `DONATE_URL`, `UPDATES_CHANNEL_URL`)
4. **Run the bot**
   `python bot.py`
5. **Set up `@BotFather` menu**
   Paste `commands.txt` into `@BotFather` -> `/setcommands`.

## SHR Ecosystem

- **Bot:** [@SHRGetChatbot](https://t.me/SHRGetChatbot)
- **Media Bot:** [@SHRGetMediaBot](https://t.me/SHRGetMediaBot)
- **Translation Bot:** [@SHRGetTranslationBot](https://t.me/SHRGetTranslationBot)
- **Updates Channel:** [@SHRGetUpdates](https://t.me/SHRGetUpdates)
- **Support Group:** [@SHRGetSupport](https://t.me/SHRGetSupport)

## Privacy & Data

Read the full [PRIVACY_POLICY.md](PRIVACY_POLICY.md) for details on what data is kept in RAM, what is stored in SQLite (`bot_data.db`), third-party services, and how to delete data with `/reset` and `/resetdata`.

## Credits

Developed by [Mohammad Shaheer Shahzad (@shrshzd)](https://github.com/shrshzd)  
Special thanks to [Adiyat (@adiyat580)](https://github.com/adiyat580) and `@eppyHarsh8` for their support and contributions.
