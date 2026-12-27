"""A simple Telegram echo bot built with python-telegram-bot."""

from __future__ import annotations

import html
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.error import InvalidToken
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logger = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().with_name(".env")

WELCOME_TEXT = (
    "Hello, {name}! 👋\n\n"
    "I'm a simple echo bot. Send me any text and I'll send it back.\n"
    "Use /help to see all commands."
)
HELP_TEXT = (
    "<b>Available commands</b>\n"
    "/start - Show the welcome message\n"
    "/help - Show this help message\n"
    "/ping - Check whether the bot is alive\n"
    "/echo &lt;text&gt; - Repeat the text you send\n\n"
    "You can also send any plain text message and I'll echo it back."
)
ECHO_USAGE_TEXT = "Usage: /echo <text>\nExample: /echo Hello world"


def get_token() -> str:
    """Return the bot token from the environment or raise a helpful error."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. "
            "Copy .env.example to .env and add your bot token from @BotFather."
        )
    return token


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    user = update.effective_user
    raw_name = user.first_name if user and user.first_name else "there"
    name = html.escape(raw_name, quote=False)
    await message.reply_html(WELCOME_TEXT.format(name=name))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    await message.reply_html(HELP_TEXT)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    await message.reply_text("Pong!")


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    text = " ".join(context.args or [])
    if not text:
        await message.reply_text(ECHO_USAGE_TEXT)
        return
    await message.reply_text(text)


async def echo_plain_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None or message.text is None:
        return
    await message.reply_text(message.text)


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    await message.reply_text(
        "Unknown command. Use /help to see the available commands."
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled error while processing an update", exc_info=context.error)


def build_application(token: str) -> Application:
    application = (
        Application.builder()
        .token(token)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .pool_timeout(10.0)
        .get_updates_connect_timeout(30.0)
        .get_updates_read_timeout(35.0)
        .get_updates_write_timeout(30.0)
        .get_updates_pool_timeout(10.0)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("echo", echo))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, echo_plain_text)
    )
    application.add_handler(MessageHandler(filters.COMMAND, unknown_command))
    application.add_error_handler(error_handler)
    return application


def configure_logging() -> None:
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    configure_logging()
    load_dotenv(ENV_FILE)

    try:
        token = get_token()
    except RuntimeError as exc:
        logger.error("%s", exc)
        sys.exit(1)

    application = build_application(token)
    logger.info("Bot is starting. Press Ctrl+C to stop.")
    try:
        application.run_polling(allowed_updates=Update.ALL_TYPES)
    except InvalidToken:
        logger.error(
            "Telegram rejected TELEGRAM_BOT_TOKEN. Check the token in .env."
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
