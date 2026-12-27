"""A simple AI-powered Telegram bot built with python-telegram-bot."""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from telegram import Bot, Message, Update, User
from telegram.constants import ChatAction, ParseMode
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from access import (
    MAX_ALLOW_DAYS,
    AccessControl,
    AllowedUser,
    AiGrantResult,
    RedeemResult,
    normalize_username,
)
from ai import AIConfig, AIError, DeepSeekClient
from speech import GoogleSpeechRecognizer, SpeechError, Transcript

logger = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().with_name(".env")

MESSAGE_CHUNK_SIZE = 4000

WELCOME_TEXT = (
    "Hello, {name}! 👋\n\n"
    "I'm an AI assistant bot. Use /help to see all commands.\n"
    "When AI is enabled for your account, send me any text or voice message "
    "(Khmer or English) and I'll reply.\n"
    "In groups, mention me (@{username}) or reply to one of my messages."
)
HELP_TEXT = (
    "<b>Available commands</b>\n"
    "/start - Show the welcome message\n"
    "/help - Show this help message\n"
    "/ping - Check whether the bot is alive\n"
    "/echo &lt;text&gt; - Repeat the text you send\n"
    "/id - Show your Telegram user ID\n\n"
    "Once the admin enables AI for your account, send me any text or voice "
    "message (Khmer or English) and I'll reply. "
    "In groups, mention me (@{username}) or reply to my message."
)
ADMIN_HELP_TEXT = (
    "\n\n<b>Admin only</b>\n"
    "/allow &lt;@username&gt; [days] - Send a one-time access ID to that user "
    "in their private chat (valid for {minutes} minutes). "
    "Optionally add a number of days for temporary access\n"
    "/ai &lt;@username&gt; &lt;days&gt; - Enable AI replies for a user who has access\n"
    "/noai &lt;@username&gt; - Remove a user's AI replies\n"
    "/users - List users who have access\n"
    "/revoke &lt;@username&gt; - Remove a user's access"
)
ECHO_USAGE_TEXT = "Usage: /echo <text>\nExample: /echo Hello world"
AI_NOT_CONFIGURED_TEXT = (
    "AI is not configured yet. Add DEEPSEEK_API_KEY to .env and restart the bot."
)
AI_ERROR_TEXT = (
    "Sorry, I couldn't get an answer from the AI service right now. "
    "Please try again in a moment."
)
VOICE_NOT_CONFIGURED_TEXT = (
    "Voice messages are not available right now. Please send text instead."
)
VOICE_ERROR_TEXT = (
    "Sorry, I couldn't understand the voice message. "
    "Please try again or send text instead."
)
VOICE_HEARD_TEXT = "🎤 Heard ({language}): {text}"
WAITING_REPLY_TEXT = "⏳ Thinking..."
TYPING_INTERVAL_SECONDS = 4.0
AI_NOT_ENABLED_TEXT = (
    "🔒 AI is not enabled for your account.\n"
    "Ask the admin to enable AI for your username."
)
AI_USAGE_TEXT = "Usage: /ai @username <days>\nExample: /ai @alice 30"
AI_INVALID_USERNAME_TEXT = (
    "That doesn't look like a valid Telegram username.\n" + AI_USAGE_TEXT
)
AI_INVALID_DAYS_TEXT = (
    "Days must be a whole number between 1 and {max_days}.\n" + AI_USAGE_TEXT
)
AI_ADMIN_ONLY_TEXT = "⛔ Only the admin can use /ai."
AI_PRIVATE_ONLY_TEXT = "Please use /ai in a private chat with me."
AI_NOT_ALLOWED_TEXT = (
    "@{username} doesn't have access yet.\n"
    "Use /allow @{username} first, then enable AI again."
)
AI_ADMIN_ACCOUNT_TEXT = "You are the admin and already have full AI access."
AI_ENABLED_TEXT = (
    "✅ AI enabled for @{username} for {days} days.\n"
    "Expires: {expires}"
)
NOAI_USAGE_TEXT = "Usage: /noai @username\nExample: /noai @alice"
NOAI_ADMIN_ONLY_TEXT = "⛔ Only the admin can use /noai."
NOAI_PRIVATE_ONLY_TEXT = "Please use /noai in a private chat with me."
NOAI_ADMIN_ACCOUNT_TEXT = "You can't remove AI access from the admin."
NOAI_NOT_FOUND_TEXT = "@{username} doesn't have AI enabled."
NOAI_DONE_TEXT = (
    "✅ AI disabled for @{username}. They keep access to basic commands."
)
ACCESS_REQUIRED_TEXT = (
    "🔒 This bot is private.\n\n"
    "Ask the admin to allow your Telegram username. "
    "Once you are allowed, I will send you a one-time access ID in this chat — "
    "send that ID back to me to activate access."
)
ACCESS_INVALID_TEXT = (
    "❌ Invalid access ID. Check the code and try again."
)
ACCESS_EXPIRED_TEXT = (
    "⌛ This access ID has expired. Access IDs are valid for {minutes} minutes.\n"
    "Ask the admin for a new one."
)
ACCESS_WRONG_USER_TEXT = (
    "❌ This access ID is not valid for your Telegram account.\n"
    "The ID must match the username the admin allowed."
)
ACCESS_GRANTED_TEXT = (
    "✅ Access granted, {name}! You can now use the bot.\n"
    "Send /help to see the commands."
)
ALLOW_USAGE_TEXT = (
    "Usage: /allow @username [days]\n"
    "Examples:\n"
    "/allow @alice - permanent access\n"
    "/allow @alice 30 - access for 30 days"
)
ALLOW_INVALID_USERNAME_TEXT = (
    "That doesn't look like a valid Telegram username.\n" + ALLOW_USAGE_TEXT
)
ALLOW_INVALID_DAYS_TEXT = (
    "Days must be a whole number between 1 and {max_days}.\n" + ALLOW_USAGE_TEXT
)
ALLOW_ADMIN_ONLY_TEXT = "⛔ Only the admin can use /allow."
ALLOW_PRIVATE_ONLY_TEXT = "Please use /allow in a private chat with me."
ALLOW_ALREADY_TEXT = "@{username} already has access."
ALLOW_ADMIN_ACCOUNT_TEXT = "You are the admin and already have full access."
ALLOW_NOT_STARTED_TEXT = (
    "I can't send a code to @{username} yet because they haven't opened this bot.\n"
    "Ask them to open the bot and send /start, then run /allow @{username} again."
)
ALLOW_SEND_FAILED_TEXT = (
    "❌ I couldn't send the access ID to @{username}. "
    "Ask them to open this bot, unblock it if needed, and send /start; "
    "then run /allow @{username} again."
)
ALLOW_SENT_TEXT = (
    "✅ Access ID for @{username} was sent to their private chat with this bot.\n"
    "One-time use only, valid for {minutes} minutes. "
    "The code message will be deleted after {minutes} minutes."
)
ALLOW_SENT_DAYS_TEXT = "\nAccess will last for {days} days, then it expires."
ALLOW_SENT_PERMANENT_TEXT = "\nAccess will not expire."
USERS_ADMIN_ONLY_TEXT = "⛔ Only the admin can use /users."
USERS_EMPTY_TEXT = (
    "No users have access yet.\nUse /allow @username to allow someone."
)
USERS_HEADER_TEXT = "👥 Users with access: {count}\n"
USERS_MORE_TEXT = "\n... and {count} more."
REVOKE_USAGE_TEXT = "Usage: /revoke @username\nExample: /revoke @alice"
REVOKE_ADMIN_ONLY_TEXT = "⛔ Only the admin can use /revoke."
REVOKE_PRIVATE_ONLY_TEXT = "Please use /revoke in a private chat with me."
REVOKE_ADMIN_ACCOUNT_TEXT = "You can't revoke the admin's access."
REVOKE_NOT_FOUND_TEXT = "@{username} doesn't have access."
REVOKE_DONE_TEXT = "✅ Removed access for @{username}. They can no longer use the bot."
CODE_DM_TEXT = (
    "🎟 The admin allowed you to use this bot.\n\n"
    "Your one-time access ID: <code>{code}</code>\n\n"
    "Send this ID to me in this chat within {minutes} minutes to activate access. "
    "This message will be deleted after {minutes} minutes.{validity}"
)
CODE_DM_DAYS_TEXT = "\n\nAccess will be valid for {days} days."
CODE_DM_PERMANENT_TEXT = "\n\nAccess does not expire."


def build_code_dm_text(display_code: str, minutes: int, days: int | None) -> str:
    validity = (
        CODE_DM_DAYS_TEXT.format(days=days) if days else CODE_DM_PERMANENT_TEXT
    )
    return CODE_DM_TEXT.format(code=display_code, minutes=minutes, validity=validity)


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


def build_speech_recognizer() -> GoogleSpeechRecognizer | None:
    try:
        recognizer = GoogleSpeechRecognizer()
    except SpeechError as exc:
        logger.warning("Voice recognition disabled: %s", exc)
        return None
    logger.info("Voice recognition enabled for Khmer and English.")
    return recognizer


def get_access(context: ContextTypes.DEFAULT_TYPE) -> AccessControl:
    return context.bot_data["access"]


def ttl_minutes(access: AccessControl) -> int:
    return max(1, round(access.ttl_seconds / 60))


class DeletionScheduler:
    """Deletes bot messages after a delay and remembers them across restarts."""

    def __init__(self, bot: Bot, access: AccessControl) -> None:
        self._bot = bot
        self._access = access
        self._tasks: dict[tuple[int, int], asyncio.Task[None]] = {}

    def schedule(self, chat_id: int, message_id: int, delay: float) -> None:
        key = (chat_id, message_id)
        existing = self._tasks.pop(key, None)
        if existing is not None and not existing.done():
            existing.cancel()
        task = asyncio.create_task(
            self._delete_later(chat_id, message_id, delay),
            name=f"delete-message-{chat_id}-{message_id}",
        )
        self._tasks[key] = task
        task.add_done_callback(lambda done: self._forget(key, done))

    def _forget(self, key: tuple[int, int], task: asyncio.Task[None]) -> None:
        if self._tasks.get(key) is task:
            self._tasks.pop(key, None)

    async def _delete_later(
        self, chat_id: int, message_id: int, delay: float
    ) -> None:
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            await self._bot.delete_message(
                chat_id=chat_id, message_id=message_id
            )
        except TelegramError:
            logger.debug(
                "Could not delete message %s in chat %s",
                message_id,
                chat_id,
                exc_info=True,
            )
        self._access.remove_deletion(chat_id, message_id)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def schedule_code_deletion(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    message_id: int,
    delay: float,
) -> None:
    access = get_access(context)
    access.add_deletion(
        chat_id=chat_id,
        message_id=message_id,
        delete_at=access.now() + delay,
    )
    scheduler = context.bot_data.get("deletion_scheduler")
    if scheduler is not None:
        scheduler.schedule(chat_id=chat_id, message_id=message_id, delay=delay)


async def track_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if user is None or not user.username:
        return
    is_private = message is not None and message.chat.type == "private"
    get_access(context).remember_user(
        user.id, user.username, private_chat=is_private
    )


async def restore_scheduled_deletions(application: Application) -> None:
    access: AccessControl | None = application.bot_data.get("access")
    scheduler: DeletionScheduler | None = application.bot_data.get(
        "deletion_scheduler"
    )
    if access is None or scheduler is None:
        return
    now = access.now()
    for job in access.pending_deletions():
        scheduler.schedule(
            chat_id=job.chat_id,
            message_id=job.message_id,
            delay=max(0.0, job.delete_at - now),
        )


async def shutdown_deletion_scheduler(application: Application) -> None:
    scheduler: DeletionScheduler | None = application.bot_data.get(
        "deletion_scheduler"
    )
    if scheduler is not None:
        await scheduler.shutdown()


async def ensure_access(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return False
    access = get_access(context)
    if access.has_access(user.id, user.username):
        return True
    if message.chat.type == "private":
        await message.reply_html(ACCESS_REQUIRED_TEXT)
    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.has_access(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_html(ACCESS_REQUIRED_TEXT)
        return
    raw_name = user.first_name if user.first_name else "there"
    name = html.escape(raw_name, quote=False)
    username = html.escape(bot_username(context))
    await message.reply_html(WELCOME_TEXT.format(name=name, username=username))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    if not await ensure_access(update, context):
        return
    access = get_access(context)
    username = html.escape(bot_username(context))
    text = HELP_TEXT.format(username=username)
    if access.is_admin(user.id, user.username):
        text += ADMIN_HELP_TEXT.format(minutes=ttl_minutes(access))
    await message.reply_html(text)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    if not await ensure_access(update, context):
        return
    await message.reply_text("Pong!")


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    if not await ensure_access(update, context):
        return
    text = " ".join(context.args or [])
    if not text:
        await message.reply_text(ECHO_USAGE_TEXT)
        return
    await message.reply_text(text)


async def show_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if access.is_admin(user.id, user.username):
        status = "admin"
        ai_status = "enabled (admin)"
    elif access.is_allowed(user.id):
        status = "allowed"
        ai_expiry = access.ai_expiry(user.id)
        if access.is_ai_allowed(user.id):
            ai_status = (
                f"enabled until {_format_time(ai_expiry)}"
                if ai_expiry is not None
                else "enabled"
            )
        else:
            ai_status = "not enabled"
    else:
        status = "not allowed"
        ai_status = "not enabled"
    username = f"@{user.username}" if user.username else "not set"
    await message.reply_text(
        f"Your Telegram ID: {user.id}\n"
        f"Username: {username}\n"
        f"Status: {status}\n"
        f"AI: {ai_status}"
    )


async def allow_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.is_admin(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_text(ALLOW_ADMIN_ONLY_TEXT)
        return
    if message.chat.type != "private":
        await message.reply_text(ALLOW_PRIVATE_ONLY_TEXT)
        return
    args = context.args or []
    if len(args) not in (1, 2):
        await message.reply_text(ALLOW_USAGE_TEXT)
        return
    days: int | None = None
    if len(args) == 2:
        try:
            days = int(args[1])
        except ValueError:
            days = None
        if days is None or not 1 <= days <= MAX_ALLOW_DAYS:
            await message.reply_text(
                ALLOW_INVALID_DAYS_TEXT.format(max_days=MAX_ALLOW_DAYS)
            )
            return
    try:
        result = access.allow_username(args[0], created_by=user.id, days=days)
    except ValueError:
        await message.reply_text(ALLOW_INVALID_USERNAME_TEXT)
        return
    if result.status == "admin_account":
        await message.reply_text(ALLOW_ADMIN_ACCOUNT_TEXT)
        return
    if result.status == "already_allowed":
        await message.reply_text(
            ALLOW_ALREADY_TEXT.format(
                username=html.escape(result.username, quote=False)
            )
        )
        return
    if result.access_id is None:
        return
    safe_username = html.escape(result.username, quote=False)
    minutes = ttl_minutes(access)
    target_id = access.find_private_user_id(result.username)
    if target_id is None:
        access.cancel_pending(result.access_id.code)
        await message.reply_text(
            ALLOW_NOT_STARTED_TEXT.format(username=safe_username)
        )
        return

    try:
        sent = await context.bot.send_message(
            chat_id=target_id,
            text=build_code_dm_text(
                html.escape(result.access_id.display_code), minutes, days
            ),
            parse_mode=ParseMode.HTML,
        )
    except TelegramError as exc:
        logger.warning(
            "Could not send access ID to @%s: %s", result.username, exc
        )
        access.cancel_pending(result.access_id.code)
        await message.reply_text(
            ALLOW_SEND_FAILED_TEXT.format(username=safe_username)
        )
        return

    delay = max(0.0, result.access_id.expires_at - access.now())
    schedule_code_deletion(context, target_id, sent.message_id, delay)
    confirmation = ALLOW_SENT_TEXT.format(
        username=safe_username, minutes=minutes
    )
    confirmation += (
        ALLOW_SENT_DAYS_TEXT.format(days=days)
        if days
        else ALLOW_SENT_PERMANENT_TEXT
    )
    await message.reply_text(confirmation)


def _format_time(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _ai_status_label(user: AllowedUser) -> str:
    if user.ai_expires_at is None:
        return "AI not enabled"
    return f"AI expires {_format_time(user.ai_expires_at)}"


def format_allowed_users(users: list[AllowedUser], limit: int = 50) -> str:
    if not users:
        return USERS_EMPTY_TEXT
    lines = [USERS_HEADER_TEXT.format(count=len(users))]
    for index, user in enumerate(users[:limit], start=1):
        line = f"{index}. @{user.username} (ID: {user.user_id})"
        details: list[str] = []
        if user.allowed_at is not None:
            details.append(f"since {_format_time(user.allowed_at)}")
        if user.expires_at is not None:
            details.append(f"access expires {_format_time(user.expires_at)}")
        else:
            details.append("access permanent")
        details.append(_ai_status_label(user))
        line += f" — {', '.join(details)}"
        lines.append(line)
    if len(users) > limit:
        lines.append(USERS_MORE_TEXT.format(count=len(users) - limit))
    return "\n".join(lines)


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.is_admin(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_text(AI_ADMIN_ONLY_TEXT)
        return
    if message.chat.type != "private":
        await message.reply_text(AI_PRIVATE_ONLY_TEXT)
        return
    args = context.args or []
    if len(args) != 2:
        await message.reply_text(AI_USAGE_TEXT)
        return
    try:
        days = int(args[1])
    except ValueError:
        days = None
    if days is None or not 1 <= days <= MAX_ALLOW_DAYS:
        await message.reply_text(
            AI_INVALID_DAYS_TEXT.format(max_days=MAX_ALLOW_DAYS)
        )
        return
    try:
        result: AiGrantResult = access.grant_ai_username(
            args[0], days=days, granted_by=user.id
        )
    except ValueError:
        await message.reply_text(AI_INVALID_USERNAME_TEXT)
        return
    if result.status == "admin_account":
        await message.reply_text(AI_ADMIN_ACCOUNT_TEXT)
        return
    safe_username = html.escape(result.username, quote=False)
    if result.status == "not_allowed":
        await message.reply_text(
            AI_NOT_ALLOWED_TEXT.format(username=safe_username)
        )
        return
    if result.expires_at is None:
        return
    logger.info(
        "AI enabled for @%s for %s days", result.username, result.days
    )
    await message.reply_text(
        AI_ENABLED_TEXT.format(
            username=safe_username,
            days=result.days,
            expires=_format_time(result.expires_at),
        )
    )


async def noai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.is_admin(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_text(NOAI_ADMIN_ONLY_TEXT)
        return
    if message.chat.type != "private":
        await message.reply_text(NOAI_PRIVATE_ONLY_TEXT)
        return
    args = context.args or []
    if len(args) != 1:
        await message.reply_text(NOAI_USAGE_TEXT)
        return
    target = normalize_username(args[0])
    if access.admin_username and target == access.admin_username:
        await message.reply_text(NOAI_ADMIN_ACCOUNT_TEXT)
        return
    if not access.revoke_ai_username(target):
        await message.reply_text(
            NOAI_NOT_FOUND_TEXT.format(
                username=html.escape(target, quote=False)
            )
        )
        return
    logger.info("AI disabled for @%s", target)
    await message.reply_text(
        NOAI_DONE_TEXT.format(username=html.escape(target, quote=False))
    )


async def list_users_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.is_admin(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_text(USERS_ADMIN_ONLY_TEXT)
        return
    await message.reply_text(format_allowed_users(access.list_allowed()))


async def revoke_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return
    access = get_access(context)
    if not access.is_admin(user.id, user.username):
        if message.chat.type == "private":
            await message.reply_text(REVOKE_ADMIN_ONLY_TEXT)
        return
    if message.chat.type != "private":
        await message.reply_text(REVOKE_PRIVATE_ONLY_TEXT)
        return
    args = context.args or []
    if len(args) != 1:
        await message.reply_text(REVOKE_USAGE_TEXT)
        return
    target = normalize_username(args[0])
    if access.admin_username and target == access.admin_username:
        await message.reply_text(REVOKE_ADMIN_ACCOUNT_TEXT)
        return
    removed = access.revoke_username(target)
    if removed is None:
        await message.reply_text(
            REVOKE_NOT_FOUND_TEXT.format(
                username=html.escape(target, quote=False)
            )
        )
        return
    logger.info("Admin revoked access for @%s", removed.username)
    await message.reply_text(
        REVOKE_DONE_TEXT.format(username=html.escape(removed.username, quote=False))
    )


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


class TypingIndicator:
    """Keeps Telegram's typing animation alive while a slow task runs."""

    def __init__(
        self,
        bot: Bot,
        chat_id: int,
        action: str = ChatAction.TYPING,
        interval: float | None = None,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._action = action
        self._interval = (
            TYPING_INTERVAL_SECONDS if interval is None else interval
        )
        self._task: asyncio.Task[None] | None = None

    async def _send(self) -> None:
        try:
            await self._bot.send_chat_action(
                chat_id=self._chat_id, action=self._action
            )
        except TelegramError:
            logger.debug("Could not send chat action", exc_info=True)

    async def _keep_sending(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await self._send()

    async def __aenter__(self) -> TypingIndicator:
        await self._send()
        self._task = asyncio.create_task(
            self._keep_sending(), name=f"chat-action-{self._chat_id}"
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def send_waiting_message(message: Message) -> Message:
    return await message.reply_text(WAITING_REPLY_TEXT)


async def deliver_text(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    waiting: Message | None = None,
) -> None:
    chunks = split_message(text)
    if not chunks:
        if waiting is not None:
            try:
                await waiting.delete()
            except TelegramError:
                logger.debug("Could not delete waiting message", exc_info=True)
        return
    if waiting is not None:
        try:
            await waiting.edit_text(chunks[0])
        except TelegramError:
            logger.debug("Could not edit waiting message", exc_info=True)
            await message.reply_text(chunks[0])
    else:
        await message.reply_text(chunks[0])
    for chunk in chunks[1:]:
        await context.bot.send_message(chat_id=message.chat_id, text=chunk)


async def send_long_text(
    message: Message, context: ContextTypes.DEFAULT_TYPE, text: str
) -> None:
    await deliver_text(message, context, text)


async def send_redeem_result(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    result: RedeemResult,
    user: User,
) -> None:
    if result.status == "ok":
        raw_name = user.first_name if user.first_name else "there"
        name = html.escape(raw_name, quote=False)
        await message.reply_html(ACCESS_GRANTED_TEXT.format(name=name))
        logger.info("Access granted to user %s (@%s)", user.id, user.username or "-")
    elif result.status == "expired":
        await message.reply_text(
            ACCESS_EXPIRED_TEXT.format(minutes=ttl_minutes(get_access(context)))
        )
    elif result.status == "wrong_user":
        await message.reply_text(ACCESS_WRONG_USER_TEXT)
    else:
        await message.reply_text(ACCESS_INVALID_TEXT)


async def ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or message.text is None or user is None:
        return

    access = get_access(context)
    is_private = message.chat.type == "private"

    if not access.has_access(user.id, user.username):
        if is_private:
            result = access.redeem(
                message.text, user_id=user.id, username=user.username
            )
            await send_redeem_result(message, context, result, user)
        return

    username = bot_username(context)
    if not is_private:
        bot_id = getattr(context.bot, "id", None)
        if not has_bot_mention(message.text, username) and not is_reply_to_bot(
            message, bot_id
        ):
            return

    if not access.has_ai_access(user.id, user.username):
        await message.reply_text(AI_NOT_ENABLED_TEXT)
        return

    ai_client = context.bot_data.get("ai_client")
    if ai_client is None:
        await message.reply_text(AI_NOT_CONFIGURED_TEXT)
        return

    prompt = message.text.strip()
    if not is_private:
        prompt = strip_bot_mention(prompt, username) or "Hello"

    async with TypingIndicator(context.bot, message.chat_id):
        try:
            answer = await ai_client.reply(prompt)
        except AIError as exc:
            logger.error("AI reply failed: %s", exc)
            await message.reply_text(AI_ERROR_TEXT)
            return

        await send_long_text(message, context, answer)


async def voice_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if message is None or message.voice is None or user is None:
        return

    access = get_access(context)
    is_private = message.chat.type == "private"
    if not access.has_access(user.id, user.username):
        if is_private:
            await message.reply_html(ACCESS_REQUIRED_TEXT)
        return

    username = bot_username(context)
    if not is_private:
        bot_id = getattr(context.bot, "id", None)
        caption = message.caption or ""
        if not has_bot_mention(caption, username) and not is_reply_to_bot(
            message, bot_id
        ):
            return

    if not access.has_ai_access(user.id, user.username):
        await message.reply_text(AI_NOT_ENABLED_TEXT)
        return

    speech = context.bot_data.get("speech")
    if speech is None:
        await message.reply_text(VOICE_NOT_CONFIGURED_TEXT)
        return

    ai_client = context.bot_data.get("ai_client")
    if ai_client is None:
        await message.reply_text(AI_NOT_CONFIGURED_TEXT)
        return

    async with TypingIndicator(context.bot, message.chat_id):
        try:
            voice_file = await context.bot.get_file(message.voice.file_id)
            audio = bytes(await voice_file.download_as_bytearray())
        except TelegramError as exc:
            logger.error("Could not download voice message: %s", exc)
            await message.reply_text(VOICE_ERROR_TEXT)
            return

        try:
            transcript: Transcript = await speech.transcribe(audio)
        except SpeechError as exc:
            logger.error("Voice transcription failed: %s", exc)
            await message.reply_text(VOICE_ERROR_TEXT)
            return

    await message.reply_text(
        VOICE_HEARD_TEXT.format(
            language=transcript.language, text=transcript.text
        )
    )

    async with TypingIndicator(context.bot, message.chat_id):
        waiting = await send_waiting_message(message)
        try:
            answer = await ai_client.reply(transcript.text)
        except AIError as exc:
            logger.error("AI reply failed: %s", exc)
            await deliver_text(message, context, AI_ERROR_TEXT, waiting=waiting)
            return

        await deliver_text(message, context, answer, waiting=waiting)


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None:
        return
    if not await ensure_access(update, context):
        return
    if message.chat.type != "private":
        return
    await message.reply_text(
        "Unknown command. Use /help to see the available commands."
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled error while processing an update", exc_info=context.error)


def build_application(
    token: str,
    ai_client: DeepSeekClient | None = None,
    access_control: AccessControl | None = None,
    speech_recognizer: GoogleSpeechRecognizer | None = None,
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
        .post_init(restore_scheduled_deletions)
        .post_shutdown(shutdown_deletion_scheduler)
        .build()
    )
    access = access_control or AccessControl()
    application.bot_data["ai_client"] = ai_client
    application.bot_data["access"] = access
    application.bot_data["speech"] = (
        speech_recognizer
        if speech_recognizer is not None
        else build_speech_recognizer()
    )
    application.bot_data["deletion_scheduler"] = DeletionScheduler(
        application.bot, access
    )

    application.add_handler(
        TypeHandler(Update, track_user), group=-1
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("echo", echo))
    application.add_handler(CommandHandler("id", show_id))
    application.add_handler(CommandHandler("allow", allow_command))
    application.add_handler(CommandHandler("ai", ai_command))
    application.add_handler(CommandHandler("noai", noai_command))
    application.add_handler(CommandHandler("users", list_users_command))
    application.add_handler(CommandHandler("revoke", revoke_command))
    application.add_handler(MessageHandler(filters.VOICE, voice_chat))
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

    access_control = AccessControl.from_env()
    if access_control.admin_id is not None:
        logger.info("Admin ID configured: %s", access_control.admin_id)
    elif access_control.admin_username:
        logger.info(
            "Admin username configured: @%s (admin ID is saved on first use).",
            access_control.admin_username,
        )
    else:
        logger.warning(
            "No admin configured. Set ADMIN_USERNAME or ADMIN_ID in .env."
        )

    application = build_application(token, build_ai_client(), access_control)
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
