&lt;div align=&quot;center&quot;&gt;

# SHR Get Chatbot

**Your smart all-in-one AI companion for Telegram.**

Part of the **SHR Ecosystem** alongside [@SHRGetMediaBot](https://t.me/SHRGetMediaBot) and [@SHRGetTranslationBot](https://t.me/SHRGetTranslationBot).

[Open Bot](https://t.me/SHRGetChatbot) · [Updates](https://t.me/SHRGetUpdates) · [Support](https://t.me/SHRGetSupport) · [Privacy Policy](PRIVACY_POLICY.md)

&lt;/div&gt;

## Overview

**SHR Get Chatbot** (`@SHRGetChatbot`) brings AI chat, web search, voice generation, quote stickers, device-geek lookups, lightweight group moderation, reminders, and optional SFW anime card games into one clean, modular Python bot designed for low-RAM containers (256 MiB RAM).

## Features

* **AI Chat & Tools:** Context-aware replies (`/ask`, `/detail`), live web search (`/search`), chat and message summaries (`/summary`), voice/audio transcription (`/transcript`), image analysis, and comedic roasts (`/roast`).

* **Voice & Stickers:** Multi-accent male and female neural TTS voice notes (`/speak` via `edge-tts`, streamed in RAM), dark-theme QuotLy-style stickers (`/q`), and curated SFW sticker replies.

* **Device & Tech Lookups:** Quick hardware specs (`/specs`), device codename lookup (`/codename`), and plain-English tech explainers (`/whatis`).

* **Smart Formatting:** Markdown-to-Telegram HTML converter with plain-text fallback and automatic file attachments for large code blocks.

* **Moderation & Anti-Spam:** Rose-lite group moderation (`/warn`, `/mute`, `/ban`, `/dban`, `/kick`, `/del`, `/id`), duplicate-only anti-spam (`/antispam`), link filtering (`/antilink`), custom rules (`/setrules`, `/rules`), and welcome messages (`/setwelcome`).

* **Reminders:** Persistent reminders with short IDs (`/remind`, `/remindlist`, `/delremind`) powered by a lightweight background worker.

* **Optional Card Games:** SFW character collection games (`/games on|off`, `/collect`, `/guess`, `/collection`, `/top`) with rarity tiers (`Common`, `Rare`, `Epic`, `Legendary`), 225 curated characters across 59 shows, Jikan API + Wikipedia thumbnail fallback, and spawn-reply guard.

* **Interactive UI:** Compact `/start` card and category-based inline `/help` menu.

## Commands

&lt;details&gt;
&lt;summary&gt;&lt;strong&gt;AI &amp; Productivity&lt;/strong&gt;&lt;/summary&gt;

| Command | Description | 
| ----- | ----- | 
| `/ask <prompt>` | Ask anything (supports replies and images) | 
| `/detail <topic>` | Get a deeper, detailed explanation | 
| `/summary [count]` | Summarize a message or recent group chat | 
| `/search <query>` | Search the web with grounded results | 
| `/transcript` | Transcribe a replied voice or audio message | 
| `/roast` | Savage comedic roast (owner-safe) | 
| `/reset` | Clear conversation context (admin-only in groups) | 
| `/resetdata [scope]` | Reset stored group data (`all`, `warns`, `settings`, `games`, `reminders`) | 

&lt;/details&gt;

&lt;details&gt;
&lt;summary&gt;&lt;strong&gt;Voice, Stickers &amp; Device Tech&lt;/strong&gt;&lt;/summary&gt;

| Command | Description | 
| ----- | ----- | 
| \`/speak \[-m | \-f\] \[-lang\] \` | 
| `/q` / `/quote` | Turn a replied message into a dark-theme sticker | 
| `/specs <device>` | Look up phone, tablet, or laptop specs | 
| `/codename <name>` | Identify a device codename | 
| `/whatis <term>` | Explain a tech or hardware term | 

&lt;/details&gt;

&lt;details&gt;
&lt;summary&gt;&lt;strong&gt;Moderation &amp; Anti-Spam (Groups)&lt;/strong&gt;&lt;/summary&gt;

| Command | Description | 
| ----- | ----- | 
| `/warn`, `/warns`, `/resetwarns` | Manage user warnings (default 3 warns = auto ban) | 
| `/mute`, `/unmute` | Restrict or restore sending permissions | 
| `/ban`, `/dban`, `/unban`, `/kick` | Remove or unban members | 
| `/del` | Delete a replied message | 
| `/id` | Show user and chat IDs | 
| \`/antispam on | off\` | 
| \`/antilink on | off\` | 
| `/setrules`, `/rules` | Configure and display group rules | 
| `/setwelcome <text>` | Set a custom welcome message (`{name}` supported) | 

&lt;/details&gt;

&lt;details&gt;
&lt;summary&gt;&lt;strong&gt;Reminders, Games &amp; Utility&lt;/strong&gt;&lt;/summary&gt;

| Command | Description | 
| ----- | ----- | 
| `/remind <time> <text>` | Schedule a persistent reminder | 
| `/remindlist` | List your active reminders | 
| `/delremind <id>` | Delete a reminder by short ID | 
| \`/games on | off\` | 
| `/collect <name>` / `/guess <name>` | Claim a spawned character card | 
| `/collection`, `/top` | View your cards or the group leaderboard | 
| `/start`, `/help`, `/ping`, `/privacy` | Core bot info, menu, status, and Privacy Policy | 

&lt;/details&gt;

## Project Structure

```
SHRGetChatbot/
├── bot.py              # Core bot logic, AI pipeline, formatting & handlers
├── storage.py          # Thread-safe SQLite WAL storage layer (bot_data.db)
├── extras.py           # /speak TTS, /q QuotLy stickers & reactions
├── moderation.py       # Moderation, anti-spam, rules, welcome & reminders
├── games.py            # Optional SFW anime card collection games
├── commands.txt        # Top 20 commands for @BotFather /setcommands
├── env_example.txt     # Environment variable template
├── requirements.txt    # Python dependencies
├── PRIVACY_POLICY.md   # Full Privacy Policy
└── README.md           # Project overview


```

## Quick Start

### 1. Clone the repository

```
git clone https://github.com/shrshzd/SHRGetChatbot.git
cd SHRGetChatbot


```

### 2. Install dependencies

Requires **Python 3.11+**.

```
pip install -r requirements.txt


```

### 3. Configure environment variables

Copy `env_example.txt` to `.env` and fill in your Telegram bot token, AI API keys, and optional settings:

```
cp env_example.txt .env


```

Optional v2.0 variables:

```
DB_FILE=bot_data.db
DONATE_URL=
UPDATES_CHANNEL_URL=https://t.me/SHRGetUpdates


```

### 4. Run the bot

```
python bot.py


```

### 5. Set up `@BotFather` menu

Paste the contents of `commands.txt` into `@BotFather` -> `/setcommands`.

## SHR Ecosystem

* **Bot:** [@SHRGetChatbot](https://t.me/SHRGetChatbot)

* **Media Bot:** [@SHRGetMediaBot](https://t.me/SHRGetMediaBot)

* **Translation Bot:** [@SHRGetTranslationBot](https://t.me/SHRGetTranslationBot)

* **Updates Channel:** [@SHRGetUpdates](https://t.me/SHRGetUpdates)

* **Support Group:** [@SHRGetSupport](https://t.me/SHRGetSupport)

## Privacy & Data

Read the full [PRIVACY_POLICY.md](PRIVACY_POLICY.md) for details on what data is kept in RAM, what is stored in SQLite (`bot_data.db`), third-party services, and how to delete data with `/reset` and `/resetdata`.

## Credits

Developed by [Mohammad Shaheer Shahzad (@shrshzd)](https://github.com/shrshzd)

Special thanks to [Adiyat (@adiyat580)](https://github.com/adiyat580) and `@eppyHarsh8` for their support and contributions.