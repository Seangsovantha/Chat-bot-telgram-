# Simple Telegram Bot (Python)

A minimal Telegram echo bot built with [python-telegram-bot](https://python-telegram-bot.org/).
It uses long polling, so you do not need a public server or webhook.

## Features

| Input | Reply |
| --- | --- |
| `/start` | Welcome message |
| `/help` | List of commands |
| `/ping` | `Pong!` |
| `/echo <text>` | Repeats `<text>` |
| Any plain text | Repeats the same text |
| Unknown `/command` | Hint to use `/help` |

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

In `.env`, paste your token after `=`:

```dotenv
TELEGRAM_BOT_TOKEN=123456789:your-real-token-here
```

Save and close Notepad. Never share the token or commit `.env`.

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

Open your bot in Telegram and send `/start`. Press `Ctrl+C` in the terminal to
stop the bot.

## Run the tests

```powershell
python -m unittest discover -v
```

## Project files

- `bot.py` - bot code and command handlers
- `test_bot.py` - unit tests for the handlers and token loading
- `requirements.txt` - dependencies
- `.env.example` - template for your local `.env` file
