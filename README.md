# Simple Telegram AI Bot (Python)

A minimal AI-powered Telegram bot built with [python-telegram-bot](https://python-telegram-bot.org/)
and the [DeepSeek API](https://api.deepseek.com/). It uses long polling, so you do not
need a public server or webhook. The bot is private: only the admin and users
allowed by the admin can use it.

## Features

| Input | Reply |
| --- | --- |
| `/start` | Welcome message, or a request for an access ID if not allowed yet |
| `/help` | List of commands |
| `/ping` | `Pong!` |
| `/echo <text>` | Repeats `<text>` |
| `/id` | Your Telegram user ID, username and access status |
| `/allow <@username> [days]` (admin only) | Sends a random one-time access ID directly to that user's private chat; the code message is deleted after 10 minutes. Without `days` access is permanent; with `days` access expires after that many days. Access allows basic bot commands only |
| `/ai <@username> <days>` (admin only) | Enables AI replies for an already-allowed user for that many days |
| `/noai <@username>` (admin only) | Removes a user's AI replies (they keep basic commands) |
| `/users` (admin only) | Lists users who currently have access, with access and AI expiry |
| `/revoke <@username>` (admin only) | Removes a user's access (and their AI permission) |
| Plain text in a private chat | AI reply from DeepSeek (allowed users with AI enabled) |
| Access ID in a private chat (not allowed yet) | Grants access if the ID is valid for the user's username |
| Plain text in a private chat (allowed, AI not enabled) | Tells the user AI is not enabled for their account |
| Voice message in a private chat | Transcribes Khmer or English speech (`🎤 Heard (...)`), shows `⏳ Thinking...` with typing animation, then edits it into the AI reply (allowed users with AI enabled) |
| `@botname <text>` in a group | AI reply from DeepSeek (allowed users with AI enabled) |
| Reply to one of the bot's messages in a group | AI reply from DeepSeek (allowed users with AI enabled) |
| Voice message replying to the bot, or with a caption mentioning `@botname` | Transcribes Khmer or English speech and replies with AI (allowed users with AI enabled) |
| Other group messages / unauthorized group users | Ignored |
| Unknown `/command` in a private chat | Hint to use `/help` |

## 1. Create a bot with BotFather

1. Open Telegram and start a chat with [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the prompts.
3. Copy the HTTP API token BotFather gives you.

## 2. Set up and install

Requires Python 3.10 or newer. In PowerShell, from this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

In `.env`, paste your token, DeepSeek API key and admin account after `=`:

```dotenv
TELEGRAM_BOT_TOKEN=123456789:your-real-token-here
DEEPSEEK_API_KEY=sk-your-deepseek-key-here
DEEPSEEK_MODEL=deepseek-v4-pro
ADMIN_USERNAME=your_telegram_username
ADMIN_ID=
```

Get a DeepSeek API key from <https://platform.deepseek.com/api_keys>.
`DEEPSEEK_MODEL` and `DEEPSEEK_BASE_URL` are optional and default to
`deepseek-v4-pro` and `https://api.deepseek.com`.

`ADMIN_USERNAME` (without `@` is fine) is the single admin account. The first
time that account uses the bot, its numeric Telegram ID is saved as the one
admin ID. You can also set `ADMIN_ID` to your numeric ID (send `/id` to the bot
to see it); when set, `ADMIN_ID` overrides `ADMIN_USERNAME`.

Save and close Notepad. Never share the tokens or commit `.env`.

If PowerShell blocks `Activate.ps1`, skip activation and use the virtual
environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe bot.py
```

## 3. Run the bot

With the virtual environment activated:

```powershell
python bot.py
```

Open your bot in Telegram and send `/start`.

## Access control (private bot)

1. The admin (configured by `ADMIN_USERNAME` or `ADMIN_ID`) has full access.
2. The user opens the bot and sends `/start` once. The bot remembers their
   Telegram username and user ID so it can message them (Telegram does not let
   bots start a private chat with someone who has never opened the bot).
3. In a private chat with the bot, the admin sends `/allow @username` for
   permanent access, or `/allow @username <days>` for temporary access that
   expires after that many days (1 to 3650). Examples: `/allow @alice`,
   `/allow @alice 30`.
4. The bot generates a random access ID such as `ABCD-EFGH` and sends it
   **directly to that user's private chat** with the bot. The admin only gets a
   confirmation and never sees the code. The code is:
   - valid for **10 minutes**,
   - **one-time use only**,
   - tied to the Telegram username given in `/allow`.
5. The code message in the user's chat is **deleted automatically after 10
   minutes**. Pending deletions are saved, so they still run if the bot is
   restarted.
6. The user sends the access ID back to the bot. If the username matches and
   the ID has not expired or been used, that user is allowed. Without `days`
   access never expires; with `<days>` access expires that many days after the
   user sends the code.
7. If the ID is invalid, expired or belongs to another username, access is
   denied and the user cannot use the bot or the AI.
8. When temporary access expires, the user can no longer use the AI or any bot
   commands. They must be allowed again by the admin with a new access ID.
9. If the user has not started the bot yet, or the bot cannot message them,
   `/allow` tells the admin to ask the user to open the bot and send `/start`,
   and no code is kept.

### AI permission (separate from access)

Access and AI replies are two separate permissions:

- `/allow` only lets the user use basic bot commands (`/start`, `/help`,
  `/ping`, `/echo`, `/id`, and receiving access codes).
- AI replies are **off by default** for allowed users. The admin must enable
  them in a private chat with `/ai @username <days>` (for example
  `/ai @alice 30`). Days must be a whole number from 1 to 3650.
- The user must already have access with `/allow` before AI can be enabled.
- When the AI days run out, AI replies stop (the user is told to ask the admin)
  but the user keeps basic bot commands.
- `/noai @username` removes AI permission immediately; the user keeps basic
  commands.
- The admin always has AI replies without any limits.
- Revoking access with `/revoke` also removes AI permission.

Allowed users and pending IDs are saved in `data/access.json` (ignored by git).
Delete that file to reset access. Running `/allow` again for the same username
replaces any previous unused ID.

### Managing users

The admin can manage access in a private chat with the bot:

- `/users` lists every user who currently has access (username, Telegram ID,
  when they were allowed, when access expires and when AI expires or if AI is
  not enabled). Expired users are removed from the list automatically.
- `/revoke @username` removes that user's access (and AI permission) immediately.
  They can no longer use the bot until they are allowed again with a new access
  ID. The admin account itself can't be revoked.
- `/ai @username <days>` enables AI replies for an allowed user.
- `/noai @username` disables AI replies for a user.

### Voice messages (Khmer and English)

Users with access and AI enabled can send Telegram voice messages in Khmer or
English. The bot:

1. Downloads the voice message (OGG/Opus) from Telegram.
2. Converts it to FLAC using the bundled ffmpeg from `imageio-ffmpeg` (no system
   ffmpeg install is needed).
3. Sends it to Google's free speech recognition endpoint for both `km-KH`
   (Khmer) and `en-US` (English) and picks the right one automatically — if the
   Khmer attempt returns Khmer script, that transcript is used, otherwise the
   English transcript is used.
4. Replies with `🎤 Heard (Khmer): ...` or `🎤 Heard (English): ...`, then sends
   a waiting message `⏳ Thinking...` and keeps Telegram's typing animation
   alive (repeated `sendChatAction`) while it waits for DeepSeek.
5. Edits the `⏳ Thinking...` message into the AI reply as soon as it arrives.
   If the AI fails, the waiting message is edited into the error message. Long
   replies are split: the first part replaces the waiting message and the rest
   are sent as follow-up messages. The same typing animation also runs for text
   messages while the AI is thinking.

Voice messages require internet access. If the audio cannot be understood or
the speech service is unavailable, the bot replies with a friendly error.
`GOOGLE_SPEECH_API_KEY` and `FFMPEG_BINARY` are optional overrides.

Send any message in a private chat to get an AI reply. In a group, add the bot
and mention it (`@your_bot_name`) or reply to one of its messages. Press
`Ctrl+C` in the terminal to stop the bot.

## Run the tests

```powershell
python -m unittest discover -v
```

## Project files

- `bot.py` - bot code, commands, access checks, message deletion and AI handling
- `access.py` - admin, known users, allowed users and one-time access ID storage
- `ai.py` - DeepSeek API client
- `speech.py` - Khmer/English voice transcription (ffmpeg + Google Speech)
- `test_bot.py` - unit tests for handlers, access control, mentions and AI client
- `requirements.txt` - dependencies
- `.env.example` - template for your local `.env` file
