# Privacy Policy for SHR Get Chatbot

**Effective Date:** `30 December 2026`

**Last Updated:** `31 December 2026`

This Privacy Policy explains how **SHR Get Chatbot** (`@SHRGetChatbot`), part of the **SHR Ecosystem** (alongside `@SHRGetMediaBot` and `@SHRGetTranslationBot`), collects, processes, stores, and deletes information when you interact with it on Telegram.

## 1. Information the Bot Receives from Telegram

When an update arrives from Telegram, the bot may receive:

- **Account identifiers:** numeric Telegram user ID, first and last name, and optional `@username`
- **Chat metadata:** numeric chat ID, chat type (private, group, or supergroup), and forum topic ID (`message_thread_id`) when `is_topic_message` is true
- **Message content:** text, commands, captions, and replied-to messages needed to fulfill a trigger
- **Media metadata and files:** photos, image documents, voice notes, audio files, or stickers (only when explicitly triggered or sent in a supported context)
- **Membership events:** join and leave updates for welcome messages and chat-registry maintenance

The bot does not request your phone number, email address, contacts list, GPS location, or payment information.

## 2. How Messages and Conversation Context Are Processed

In private chats, normal text messages are sent to the configured AI provider with recent conversation context. In groups, the bot responds only when triggered (for example via `/ask`, `/detail`, `/summary`, `/roast`, `/specs`, `/codename`, `/whatis`, mention `@SHRGetChatbot`, wake word `SHR`, greetings, or a direct reply to the bot).

In group chats, user turns may be prefixed with `[Name]` so the AI model can keep track of multiple speakers accurately.

## 3. Temporary In-Memory Storage (RAM)

To support natural follow-up questions without writing full chat logs to disk:

- Up to **50 recent messages** per private chat, group, or forum topic are stored strictly in volatile RAM.
- This context clears automatically when the bot restarts or when an admin (or private-chat user) runs `/reset`.
- Duplicate-message anti-spam hashes (short truncated BLAKE2b digests) and per-user reaction/rate-limit timestamps are also kept strictly in RAM and expire automatically.

## 4. Persistent Local Feature Storage (SQLite `bot_data.db`)

For features that must survive restarts in v2.0, the bot stores minimal structured data locally on the bot host inside a SQLite WAL database (`bot_data.db`):

- **`group_settings`:** chat ID, anti-spam and anti-link toggles, warning limit (default 3), custom rules text, custom welcome text, card game toggle (default OFF), message counter, and next randomized spawn threshold.
- **`warnings`:** numeric warning counts keyed by `(chat_id, user_id)`.
- **`reminders`:** short unique ID, chat/topic ID, creator user ID and display name, reminder text (capped at 400 characters), due timestamp, and optional repeat interval.
- **`card_collections`:** chat ID, user ID, display name, collected character name, anime title, and image URL (no local image files are saved).
- **`user_cache`:** minimal `(chat_id, username_lower, user_id, full_name, updated_at)` mapping so group admins can run moderation commands using `@username`.

A separate local JSON file (`chats.json`) stores only numeric chat IDs and chat types for bot administration and availability checks.

## 5. Chat and Topic Isolation

AI conversation memory is isolated by `(chat_id, thread_id)`, where `thread_id` is applied **only** on real Telegram forum topics (`is_topic_message = True`). Regular reply chains inside standard non-forum groups share the main group context, and context from one chat is never shared with another chat.

## 6. How Replied-To Messages Are Used

When you reply to a message and run a command or trigger (such as `/ask`, `/detail`, `/summary`, `/roast`, `/transcript`, `/q`, `/speak`, or moderation commands), the bot reads that replied-to message solely to complete your request. For `/summary`, `/roast`, and replied `/detail` calls, automatic web search is explicitly disabled so replied text stays out of external search engines.

## 7. Image Understanding

When you explicitly trigger image analysis (JPEG, PNG, WebP, HEIC, or HEIF, maximum **5 MB**):

- Images are processed strictly one at a time through a FIFO in-memory queue.
- Temporary downloaded files are deleted immediately after processing finishes (or fails).
- The bot analyzes existing images only and does not generate new images.

## 8. Voice, Audio, and Music Processing

When you explicitly trigger voice or audio processing (maximum **5 MB**, including voice notes and audio files):

- Files are processed strictly one at a time via the FIFO queue.
- `/transcript` requests speech-to-text transcription; mentioning the bot or using `SHR` on a replied audio message sends the audio with your custom prompt (for example, summarizing audio or drafting lyrics from music).
- Temporary download files are deleted immediately after processing.

## 9. Text-to-Voice (`/speak`), Quote Stickers (`/q`), and Reactions

- **Text-to-Voice (`/speak`):** Accepts up to **600 characters** (typed or from a replied message) and sends only that text to Microsoft Edge's online neural speech service via `edge-tts` using automatic language/accent detection or optional gender/accent flags (`-m`/`-f` and supported language tags). Audio is built in RAM (`io.BytesIO`) and optionally converted to OGG Opus via `ffmpeg` pipes if installed; no audio file is saved to disk.
- **Quote Stickers (`/q` / `/quote`):** Renders dark-theme 512px WebP quote stickers purely in RAM using Pillow (`io.BytesIO`). If the quoted user has a public Telegram profile photo, the bot fetches the smallest thumbnail in memory solely to draw the circular avatar and discards it immediately after rendering.
- **Emoji Reactions (`SHR react <emoji>`):** Applies reactions from a restricted clean emoji whitelist using Telegram's Bot API with a 10-second per-user cooldown kept in RAM.
- **Sticker Replies:** Works only in private chats or direct replies to the bot.

## 10. Group Moderation, Warnings, and Duplicate Anti-Spam

When admins enable or use Rose-lite moderation features in a group:

- Moderation actions (`/warn`, `/mute`, `/unmute`, `/ban`, `/dban`, `/unban`, `/kick`, `/del`) act on target users resolved via reply, numeric user ID, or the local `user_cache` table.
- Warning counts are stored numerically in `warnings` (default limit: 3 warnings trigger an automatic ban and reset the count).
- **`/antispam on`** checks **repeated identical text messages only** by storing short truncated in-memory BLAKE2b hashes (up to 10 recent entries per user within a 45-second window). Fast normal chatting with varied messages is not stored or flagged.
- **`/antilink on`** inspects messages in memory for URL patterns and deletes matching messages from non-admin members.
- Custom rules (`/setrules`) and welcome messages (`/setwelcome`) are stored per group in `group_settings`.

## 11. Persistent Reminders (`/remind`)

When you run `/remind <duration> <text>`, the bot stores your reminder in the local `reminders` table in `bot_data.db`. A lightweight background loop checks every 20 seconds for due reminders, delivers them to the originating chat/topic, and removes one-time reminders after delivery. Only the reminder's creator can delete it using `/delremind <ID>` (unless a group admin clears the group's reminders via `/resetdata reminders`).

## 12. SFW Card Collection Game (`/games`)

Card collection spawns are **disabled by default** in every group until an admin runs `/games on`. While enabled:

- Each non-bot group text message increments an integer counter (`msg_count`) inside `group_settings`.
- Every **40 to 80 messages** (randomized interval), the bot queries the public **Jikan API** (`https://api.jikan.moe/v4/characters`) for SFW character metadata and image URLs, with a curated built-in character list and optional **Wikipedia REST summary thumbnail** lookup as fallback. **No user personal data is sent to Jikan or Wikipedia.**
- When a user claims a card with `/collect` or `/guess`, only the card name, anime title, image URL, user ID, and display name are saved in `card_collections` for `/collection` and `/top`.

## 13. Third-Party Services

Depending on which feature you use, limited data may be transmitted to:

- **Google Gemini API:** Processes prompts, conversation context, images, and audio across configured `GEMINI_API_KEYS` with automatic failover.
- **OpenCode API (Optional Fallback):** Used **only** if all configured Gemini keys fail and `OPENCODE_API_KEY` is set (`deepseek-v4.1-flash-free`, `hy4-flash-free`, `mimo-v2.6-flash-free`).
- **DuckDuckGo Search (`ddgs`):** Receives sanitized search queries (not full chat history) during `/search` fallback or eligible auto-search queries.
- **Microsoft Edge Neural TTS (`edge-tts`):** Receives only the text passed to `/speak` (max 600 characters).
- **Jikan API & Wikipedia REST API:** Public read-only endpoints used for SFW character metadata and thumbnail fallbacks only when `/games on` triggers a spawn.

Each third-party service handles data under its own privacy policy and terms.

## 14. Operational Logs and Data Security

Standard Python logging records startup status, provider/key counts, error types, and delivery failures for stability and troubleshooting. API keys, tokens, and full raw secrets are never logged. Access to host storage files (`bot_data.db`, `.env`, `chats.json`) is restricted to the bot operator, and secrets are excluded from source control via `.gitignore`.

## 15. Data Retention and Deletion Controls

- **Temporary RAM context & anti-spam hashes:** Cleared on bot restart or `/reset` (admin-only in groups).
- **Temporary downloaded media:** Deleted immediately after each queued job completes.
- **In-memory generated media (`/speak`, `/q`):** Never written to disk.
- **Your reminders:** Delete any reminder you created with `/delremind <ID>`.
- **Group SQLite data:** Group admins can wipe saved data by scope using `/resetdata [all|warns|settings|games|reminders]`.
- **Stopping use:** You may stop messaging the bot or remove it from a group at any time.

## 16. Children's Privacy

SHR Get Chatbot is a general-purpose utility and group assistant and is not intended to knowingly collect personal information from children under 13 (or the applicable minimum age in your jurisdiction).

## 17. Changes to This Policy and Contact

This policy may be updated as features, storage mechanisms, or third-party integrations change. The **Last Updated** date at the top reflects the latest revision, and the current version is always accessible via `/privacy`.

For privacy questions, bug reports, or deletion requests:

- **Developer:** [Mohammad Shaheer Shahzad (@shrshzd)](https://t.me/shrshzd)
- **Support Group:** [@SHRGetSupport](https://t.me/SHRGetSupport)
- **Updates Channel:** [@SHRGetUpdates](https://t.me/SHRGetUpdates)