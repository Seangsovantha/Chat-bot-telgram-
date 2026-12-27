"""A simple AI-powered Telegram bot built with python-telegram-bot."""

from __future__ import annotations

import html
import logging
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from telegram import Message, Update
from telegram.constants import ChatAction
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from ai import AIConfig, AIError, DeepSeekClient

logger = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().with_name(".env")

MESSAGE_CHUNK_SIZE = 4000

WELCOME_TEXT = (
    "Hello, {name}! 👋\n\n"
    "I'm an AI assistant bot. Send me any message and I'll reply.\n"
    "In groups, mention me (@{username}) or reply to one of my messages.\n"
    "Use /help to see all commands."
)
HELP_TEXT = (
    "<b>Available commands</b>\n"
    "/start - Show the welcome message\n"
    "/help - Show this help message\n"
    "/ping - Check whether the bot is alive\n"
    "/echo &lt;text&gt; - Repeat the text you send\n\n"
    "Send me any text message to chat with AI. "
    "In groups, mention me (@{username}) or reply to my message."
)
ECHO_USAGE_TEXT = "Usage: /echo <text>\nExample: /echo Hello world"
AI_NOT_CONFIGURED_TEXT = (
    "AI is not configured yet. Add DEEPSEEK_API_KEY to .env and restart the bot."
)
AI_ERROR_TEXT = (
    "Sorry, I couldn't get an answer from the AI service right now. "
    "Please try again in a moment."
)


def get_token() -> str:
    """Return the bot token from the environment or raise a helpful error."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. "
            "Copy .env.example to .env and add your bot token from @BotFather."
        )
    return token


def bot_username(context: ContextTypes.DEFAULT_TYPE) -> str:
    return getattr(context.bot, "username", None) or ""


def build_ai_client() -> DeepSeekClient | None:
    config = AIConfig.from_env()
    if config is None:
        logger.warning("DEEPSEEK_API_KEY is not set. AI replies are disabled.")
        return None
    logger.info("AI replies enabled with model %s.", config.model)
    return DeepSeekClient(config)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    user = update.effective_user
    raw_name = user.first_name if user and user.first_name else "there"
    name = html.escape(raw_name, quote=False)
    username = html.escape(bot_username(context))
    await message.reply_html(WELCOME_TEXT.format(name=name, username=username))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    username = html.escape(bot_username(context))
    await message.reply_html(HELP_TEXT.format(username=username))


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


def has_bot_mention(text: str, username: str) -> bool:
    if not username:
        return False
    pattern = rf"(?<![\w@])@{re.escape(username)}\b"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def strip_bot_mention(text: str, username: str) -> str:
    if not username:
        return text.strip()
    pattern = rf"(?<![\w@])@{re.escape(username)}\b"
    cleaned = re.sub(pattern, "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def is_reply_to_bot(message: Message, bot_id: int | None) -> bool:
    reply = message.reply_to_message
    if reply is None or bot_id is None:
        return False
    return reply.from_user is not None and reply.from_user.id == bot_id


def split_message(text: str, limit: int = MESSAGE_CHUNK_SIZE) -> list[str]:
    chunks: list[str] = []
    remaining = text.strip()
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut <= limit // 2:
            cut = remaining.rfind(" ", 0, limit)
        if cut <= limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def send_long_text(
    message: Message, context: ContextTypes.DEFAULT_TYPE, text: str
) -> None:
    chunks = split_message(text)
    if not chunks:
        return
    await message.reply_text(chunks[0])
    for chunk in chunks[1:]:
        await context.bot.send_message(chat_id=message.chat_id, text=chunk)


async def ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None or message.text is None:
        return

    username = bot_username(context)
    is_private = message.chat.type == "private"
    if not is_private:
        bot_id = getattr(context.bot, "id", None)
        if not has_bot_mention(message.text, username) and not is_reply_to_bot(
            message, bot_id
        ):
            return

    ai_client = context.bot_data.get("ai_client")
    if ai_client is None:
        await message.reply_text(AI_NOT_CONFIGURED_TEXT)
        return

    prompt = message.text.strip()
    if not is_private:
        prompt = strip_bot_mention(prompt, username) or "Hello"

    try:
        await context.bot.send_chat_action(
            chat_id=message.chat_id, action=ChatAction.TYPING
        )
    except TelegramError:
        logger.debug("Could not send typing action", exc_info=True)

    try:
        answer = await ai_client.reply(prompt)
    except AIError as exc:
        logger.error("AI reply failed: %s", exc)
        await message.reply_text(AI_ERROR_TEXT)
        return

    await send_long_text(message, context, answer)


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    if message.chat.type != "private":
        return
    await message.reply_text(
        "Unknown command. Use /help to see the available commands."
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled error while processing an update", exc_info=context.error)


def build_application(
    token: str, ai_client: DeepSeekClient | None = None
) -> Application:
    application = (
        Application.builder()
        .token(token)
        .concurrent_updates(True)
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
    application.bot_data["ai_client"] = ai_client

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("echo", echo))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, ai_chat))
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

    application = build_application(token, build_ai_client())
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
