# Simple Telegram AI Bot (Python)

A minimal AI-powered Telegram bot built with [python-telegram-bot](https://python-telegram-bot.org/)
and the [DeepSeek API](https://api.deepseek.com/). It uses long polling, so you do not
need a public server or webhook.

## Features

| Input | Reply |
| --- | --- |
| `/start` | Welcome message |
| `/help` | List of commands |
| `/ping` | `Pong!` |
| `/echo <text>` | Repeats `<text>` |
| Plain text in a private chat | AI reply from DeepSeek |
| `@botname <text>` in a group | AI reply from DeepSeek |
| Reply to one of the bot's messages in a group | AI reply from DeepSeek |
| Other group messages | Ignored |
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

In `.env`, paste your token and DeepSeek API key after `=`:

```dotenv
TELEGRAM_BOT_TOKEN=123456789:your-real-token-here
DEEPSEEK_API_KEY=sk-your-deepseek-key-here
DEEPSEEK_MODEL=deepseek-v4-pro
```

Get a DeepSeek API key from <https://platform.deepseek.com/api_keys>.
`DEEPSEEK_MODEL` and `DEEPSEEK_BASE_URL` are optional and default to
`deepseek-v4-pro` and `https://api.deepseek.com`.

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

Open your bot in Telegram and send `/start`. Send any message in a private chat
to get an AI reply. In a group, add the bot and mention it (`@your_bot_name`) or
reply to one of its messages. Press `Ctrl+C` in the terminal to stop the bot.

## Run the tests

```powershell
python -m unittest discover -v
```

## Project files

- `bot.py` - bot code, commands and AI message handling
- `ai.py` - DeepSeek API client
- `test_bot.py` - unit tests for the handlers, mention logic and AI client
- `requirements.txt` - dependencies
- `.env.example` - template for your local `.env` file
