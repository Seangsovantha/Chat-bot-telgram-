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
| `/allow <@username>` (admin only) | Generates a random one-time access ID valid for 10 minutes |
| Plain text in a private chat | AI reply from DeepSeek (allowed users) |
| Access ID in a private chat (not allowed yet) | Grants access if the ID is valid for the user's username |
| `@botname <text>` in a group | AI reply from DeepSeek (allowed users) |
| Reply to one of the bot's messages in a group | AI reply from DeepSeek (allowed users) |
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
2. In a private chat with the bot, the admin sends `/allow @username`.
3. The bot generates a random access ID such as `ABCD-EFGH` that is
   - valid for **10 minutes**,
   - **one-time use only**,
   - tied to the Telegram username given in `/allow`.
4. The user opens the bot, sends `/start`, then sends the access ID. If the
   username matches, the ID is accepted and that user is permanently allowed.
5. If the ID is invalid, expired or belongs to another username, access is
   denied and the user cannot use the bot or the AI.
6. Allowed users are saved in `data/access.json` (ignored by git). Delete that
   file to reset access. Running `/allow` again for the same username replaces
   any previous unused ID.

Send any message in a private chat to get an AI reply. In a group, add the bot
and mention it (`@your_bot_name`) or reply to one of its messages. Press
`Ctrl+C` in the terminal to stop the bot.

## Run the tests

```powershell
python -m unittest discover -v
```

## Project files

- `bot.py` - bot code, commands, access checks and AI message handling
- `access.py` - admin, allowed users and one-time access ID storage
- `ai.py` - DeepSeek API client
- `test_bot.py` - unit tests for handlers, access control, mentions and AI client
- `requirements.txt` - dependencies
- `.env.example` - template for your local `.env` file
