import asyncio
import json
import os
import re
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from telegram.error import TelegramError

import ai
import speech
from access import CODE_ALPHABET, MAX_ALLOW_DAYS, AccessControl, AllowedUser
from ai import AIConfig, AIError, DeepSeekClient
from speech import (
    GoogleSpeechRecognizer,
    SpeechError,
    Transcript,
    convert_to_flac,
    find_ffmpeg,
    has_khmer_text,
    parse_google_response,
    select_transcript,
)
from bot import (
    ACCESS_EXPIRED_TEXT,
    ACCESS_GRANTED_TEXT,
    ACCESS_INVALID_TEXT,
    ACCESS_REQUIRED_TEXT,
    ACCESS_WRONG_USER_TEXT,
    AI_ADMIN_ACCOUNT_TEXT,
    AI_ADMIN_ONLY_TEXT,
    AI_ENABLED_TEXT,
    AI_ERROR_TEXT,
    AI_INVALID_DAYS_TEXT,
    AI_INVALID_USERNAME_TEXT,
    AI_NOT_ALLOWED_TEXT,
    AI_NOT_CONFIGURED_TEXT,
    AI_NOT_ENABLED_TEXT,
    AI_PRIVATE_ONLY_TEXT,
    AI_USAGE_TEXT,
    ALLOW_ADMIN_ACCOUNT_TEXT,
    ALLOW_ADMIN_ONLY_TEXT,
    ALLOW_ALREADY_TEXT,
    ALLOW_INVALID_DAYS_TEXT,
    ALLOW_INVALID_USERNAME_TEXT,
    ALLOW_NOT_STARTED_TEXT,
    ALLOW_PRIVATE_ONLY_TEXT,
    ALLOW_SEND_FAILED_TEXT,
    ALLOW_SENT_DAYS_TEXT,
    ALLOW_SENT_PERMANENT_TEXT,
    ALLOW_SENT_TEXT,
    ALLOW_USAGE_TEXT,
    CODE_DM_DAYS_TEXT,
    CODE_DM_PERMANENT_TEXT,
    CODE_DM_TEXT,
    ECHO_USAGE_TEXT,
    NOAI_ADMIN_ACCOUNT_TEXT,
    NOAI_ADMIN_ONLY_TEXT,
    NOAI_DONE_TEXT,
    NOAI_NOT_FOUND_TEXT,
    NOAI_PRIVATE_ONLY_TEXT,
    NOAI_USAGE_TEXT,
    REVOKE_ADMIN_ACCOUNT_TEXT,
    REVOKE_ADMIN_ONLY_TEXT,
    REVOKE_DONE_TEXT,
    REVOKE_NOT_FOUND_TEXT,
    REVOKE_PRIVATE_ONLY_TEXT,
    REVOKE_USAGE_TEXT,
    USERS_ADMIN_ONLY_TEXT,
    USERS_EMPTY_TEXT,
    USERS_HEADER_TEXT,
    VOICE_ERROR_TEXT,
    VOICE_HEARD_TEXT,
    VOICE_NOT_CONFIGURED_TEXT,
    WAITING_REPLY_TEXT,
    DeletionScheduler,
    TypingIndicator,
    ai_chat,
    ai_command,
    allow_command,
    build_application,
    build_code_dm_text,
    deliver_text,
    echo,
    format_allowed_users,
    get_token,
    has_bot_mention,
    help_command,
    list_users_command,
    noai_command,
    ping,
    restore_scheduled_deletions,
    revoke_command,
    show_id,
    split_message,
    start,
    strip_bot_mention,
    track_user,
    unknown_command,
    voice_chat,
)

ADMIN_ID = 100


class FakeSentMessage:
    def __init__(self, message_id: int, text: str = "") -> None:
        self.message_id = message_id
        self.text = text
        self.edits: list[str] = []
        self.deleted = False

    async def edit_text(self, text: str, **kwargs: object) -> FakeSentMessage:
        self.text = text
        self.edits.append(text)
        return self

    async def delete(self) -> bool:
        self.deleted = True
        return True


class FakeFile:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def download_as_bytearray(self) -> bytearray:
        return bytearray(self._data)


class FakeBot:
    def __init__(self, username: str = "store2234_bot", bot_id: int = 999) -> None:
        self.username = username
        self.id = bot_id
        self.chat_actions: list[tuple[int, str]] = []
        self.sent_messages: list[tuple[int, str]] = []
        self.sent_html: list[tuple[int, str, str | None]] = []
        self.deleted_messages: list[tuple[int, int]] = []
        self.fail_send_to: int | None = None
        self.files: dict[str, bytes] = {}
        self.file_requests: list[str] = []
        self.fail_get_file = False
        self._next_message_id = 5000

    async def send_chat_action(self, chat_id: int, action: str) -> None:
        self.chat_actions.append((chat_id, action))

    async def send_message(
        self, chat_id: int, text: str, parse_mode: str | None = None
    ) -> FakeSentMessage:
        if self.fail_send_to is not None and chat_id == self.fail_send_to:
            raise TelegramError("Forbidden: bot can't initiate conversation")
        self.sent_messages.append((chat_id, text))
        self.sent_html.append((chat_id, text, parse_mode))
        self._next_message_id += 1
        return FakeSentMessage(self._next_message_id, text)

    async def delete_message(self, chat_id: int, message_id: int) -> bool:
        self.deleted_messages.append((chat_id, message_id))
        return True

    async def get_file(self, file_id: str) -> FakeFile:
        self.file_requests.append(file_id)
        if self.fail_get_file:
            raise TelegramError("Bad Request: file is too big")
        return FakeFile(self.files.get(file_id, b""))


class FakeScheduler:
    def __init__(self) -> None:
        self.scheduled: list[tuple[int, int, float]] = []

    def schedule(self, chat_id: int, message_id: int, delay: float) -> None:
        self.scheduled.append((chat_id, message_id, delay))


class FakeMessage:
    def __init__(
        self,
        text: str | None = None,
        chat_type: str = "private",
        reply_to_message: object | None = None,
        chat_id: int = 42,
        voice: object | None = None,
        caption: str | None = None,
    ) -> None:
        self.text = text
        self.chat_id = chat_id
        self.chat = SimpleNamespace(type=chat_type, id=chat_id)
        self.reply_to_message = reply_to_message
        self.voice = voice
        self.caption = caption
        self.text_replies: list[str] = []
        self.html_replies: list[str] = []
        self.reply_objects: list[FakeSentMessage] = []

    async def reply_text(self, text: str, **kwargs: object) -> FakeSentMessage:
        self.text_replies.append(text)
        sent = FakeSentMessage(7000 + len(self.reply_objects), text)
        self.reply_objects.append(sent)
        return sent

    async def reply_html(self, text: str, **kwargs: object) -> None:
        self.html_replies.append(text)


class FakeAI:
    def __init__(
        self, reply_text: str = "AI answer", error: Exception | None = None
    ) -> None:
        self.reply_text = reply_text
        self.error = error
        self.prompts: list[str] = []

    async def reply(self, text: str) -> str:
        self.prompts.append(text)
        if self.error is not None:
            raise self.error
        return self.reply_text


class FakeSpeech:
    def __init__(
        self,
        transcript: Transcript | None = None,
        error: Exception | None = None,
    ) -> None:
        self.transcript = transcript or Transcript(
            text="Hello there", language="English", language_code="en-US", confidence=0.9
        )
        self.error = error
        self.audio_calls: list[bytes] = []

    async def transcribe(self, audio: bytes) -> Transcript:
        self.audio_calls.append(audio)
        if self.error is not None:
            raise self.error
        return self.transcript


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_access(
    *,
    admin_id: int | None = ADMIN_ID,
    admin_username: str | None = None,
    clock: Callable[[], float] | None = None,
    path: Path | None = None,
) -> AccessControl:
    return AccessControl(
        path,
        admin_id=admin_id,
        admin_username=admin_username,
        clock=clock if clock is not None else FakeClock(),
    )


def make_update(
    message: FakeMessage,
    first_name: str = "Sokha",
    user_id: int = ADMIN_ID,
    username: str | None = "sokha",
) -> SimpleNamespace:
    return SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(
            id=user_id,
            username=username,
            first_name=first_name,
        ),
    )


def make_context(
    ai_client: object | None = None,
    bot: FakeBot | None = None,
    access: AccessControl | None = None,
    args: list[str] | None = None,
    scheduler: FakeScheduler | None = None,
    speech: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        bot=bot or FakeBot(),
        bot_data={
            "ai_client": ai_client,
            "access": access if access is not None else make_access(),
            "speech": speech,
            "deletion_scheduler": (
                scheduler if scheduler is not None else FakeScheduler()
            ),
        },
        args=args,
    )


class TokenTests(unittest.TestCase):
    def test_missing_token_raises_helpful_error(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "TELEGRAM_BOT_TOKEN"):
                get_token()

    def test_token_is_stripped(self) -> None:
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": " 123:abc "}, clear=True):
            self.assertEqual(get_token(), "123:abc")


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_ping_replies_pong(self) -> None:
        message = FakeMessage()
        await ping(make_update(message), make_context())
        self.assertEqual(message.text_replies, ["Pong!"])

    async def test_start_escapes_html_in_user_name(self) -> None:
        message = FakeMessage()
        await start(make_update(message, "<Sokha & Co>"), make_context())
        self.assertEqual(len(message.html_replies), 1)
        self.assertIn("Hello, &lt;Sokha &amp; Co&gt;!", message.html_replies[0])
        self.assertIn("@store2234_bot", message.html_replies[0])
        self.assertNotIn("<Sokha", message.html_replies[0])

    async def test_help_lists_commands(self) -> None:
        message = FakeMessage()
        await help_command(make_update(message), make_context())
        self.assertEqual(len(message.html_replies), 1)
        for command in ("/start", "/help", "/ping", "/echo"):
            self.assertIn(command, message.html_replies[0])
        self.assertIn("@store2234_bot", message.html_replies[0])

    async def test_echo_joins_words(self) -> None:
        message = FakeMessage()
        await echo(make_update(message), make_context(args=["hello", "world"]))
        self.assertEqual(message.text_replies, ["hello world"])

    async def test_echo_without_text_shows_usage(self) -> None:
        message = FakeMessage()
        await echo(make_update(message), make_context(args=[]))
        self.assertEqual(message.text_replies, [ECHO_USAGE_TEXT])

    async def test_unknown_command_points_to_help_in_private_chat(self) -> None:
        message = FakeMessage(text="/unknown")
        await unknown_command(make_update(message), make_context())
        self.assertEqual(len(message.text_replies), 1)
        self.assertIn("/help", message.text_replies[0])

    async def test_unknown_command_is_ignored_in_groups(self) -> None:
        message = FakeMessage(text="/unknown", chat_type="group")
        await unknown_command(make_update(message), make_context())
        self.assertEqual(message.text_replies, [])


class MentionTests(unittest.TestCase):
    def test_has_bot_mention_is_case_insensitive(self) -> None:
        self.assertTrue(has_bot_mention("Hey @Store2234_bot help", "store2234_bot"))
        self.assertTrue(has_bot_mention("@store2234_bot", "store2234_bot"))

    def test_has_bot_mention_rejects_other_usernames(self) -> None:
        self.assertFalse(has_bot_mention("@store2234_bot2 hi", "store2234_bot"))
        self.assertFalse(has_bot_mention("mail me at a@store2234_bot", "store2234_bot"))
        self.assertFalse(has_bot_mention("hello", "store2234_bot"))

    def test_strip_bot_mention_removes_mention_and_trims(self) -> None:
        self.assertEqual(
            strip_bot_mention("@store2234_bot  what is Python?", "store2234_bot"),
            "what is Python?",
        )
        self.assertEqual(strip_bot_mention("@store2234_bot", "store2234_bot"), "")


class AIChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_message_gets_ai_reply(self) -> None:
        message = FakeMessage(text="  Hi there  ")
        ai_client = FakeAI(reply_text="Hello!")
        bot = FakeBot()
        await ai_chat(make_update(message), make_context(ai_client, bot))
        self.assertEqual(ai_client.prompts, ["Hi there"])
        self.assertEqual(message.text_replies, ["Hello!"])
        self.assertEqual(bot.chat_actions, [(42, "typing")])

    async def test_group_message_without_mention_is_ignored(self) -> None:
        message = FakeMessage(text="hello everyone", chat_type="group")
        ai_client = FakeAI()
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, [])
        self.assertEqual(message.text_replies, [])

    async def test_group_mention_triggers_ai_and_strips_mention(self) -> None:
        message = FakeMessage(
            text="@store2234_bot What is 2+2?", chat_type="group"
        )
        ai_client = FakeAI(reply_text="4")
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, ["What is 2+2?"])
        self.assertEqual(message.text_replies, ["4"])

    async def test_group_mention_of_other_user_is_ignored(self) -> None:
        message = FakeMessage(text="@someone_else hello", chat_type="group")
        ai_client = FakeAI()
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, [])

    async def test_empty_group_mention_uses_default_prompt(self) -> None:
        message = FakeMessage(text="@store2234_bot", chat_type="group")
        ai_client = FakeAI()
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, ["Hello"])

    async def test_reply_to_bot_message_triggers_ai(self) -> None:
        reply = SimpleNamespace(from_user=SimpleNamespace(id=999))
        message = FakeMessage(
            text="tell me more", chat_type="group", reply_to_message=reply
        )
        ai_client = FakeAI()
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, ["tell me more"])

    async def test_reply_to_other_user_is_ignored(self) -> None:
        reply = SimpleNamespace(from_user=SimpleNamespace(id=555))
        message = FakeMessage(
            text="tell me more", chat_type="group", reply_to_message=reply
        )
        ai_client = FakeAI()
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(ai_client.prompts, [])

    async def test_missing_ai_client_replies_not_configured(self) -> None:
        message = FakeMessage(text="Hello")
        await ai_chat(make_update(message), make_context(None))
        self.assertEqual(message.text_replies, [AI_NOT_CONFIGURED_TEXT])

    async def test_ai_error_replies_friendly_message(self) -> None:
        message = FakeMessage(text="Hello")
        ai_client = FakeAI(error=AIError("boom"))
        await ai_chat(make_update(message), make_context(ai_client))
        self.assertEqual(message.text_replies, [AI_ERROR_TEXT])

    async def test_long_ai_reply_is_split_into_chunks(self) -> None:
        message = FakeMessage(text="Tell me a long story")
        ai_client = FakeAI(reply_text="a" * 4500)
        bot = FakeBot()
        await ai_chat(make_update(message), make_context(ai_client, bot))
        self.assertEqual(len(message.text_replies), 1)
        self.assertEqual(len(message.text_replies[0]), 4000)
        self.assertEqual(bot.sent_messages, [(42, "a" * 500)])


class AccessControlTests(unittest.TestCase):
    def test_admin_is_a_single_configured_numeric_id(self) -> None:
        access = make_access(admin_id=500)
        self.assertTrue(access.is_admin(500, "anyone"))
        self.assertFalse(access.is_admin(501, "anyone"))
        self.assertFalse(access.has_access(501, "alice_1"))
        self.assertTrue(access.has_access(500, None))

    def test_admin_claimed_from_username_and_saved_as_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            access = make_access(
                admin_id=None, admin_username="@ASSKA_COM", path=path
            )
            self.assertIsNone(access.admin_id)
            self.assertFalse(access.is_admin(200, "someone"))
            self.assertTrue(access.is_admin(555, "asska_com"))
            self.assertEqual(access.admin_id, 555)

            reloaded = make_access(
                admin_id=None, admin_username="@ASSKA_COM", path=path
            )
            self.assertEqual(reloaded.admin_id, 555)
            self.assertTrue(reloaded.is_admin(555, None))
            self.assertFalse(reloaded.is_admin(777, "asska_com"))

    def test_from_env_reads_admin_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            env = {"ADMIN_USERNAME": "@ASSKA_COM", "ADMIN_ID": ""}
            with patch.dict(os.environ, env, clear=True):
                access = AccessControl.from_env(path)
            self.assertEqual(access.admin_username, "asska_com")
            self.assertIsNone(access.admin_id)

            env = {"ADMIN_USERNAME": "ignored_user", "ADMIN_ID": "12345"}
            with patch.dict(os.environ, env, clear=True):
                access = AccessControl.from_env(path)
            self.assertEqual(access.admin_id, 12345)

    def test_allow_generates_single_use_random_id(self) -> None:
        access = make_access()
        result = access.allow_username("@Alice_01", created_by=ADMIN_ID)
        self.assertEqual(result.status, "created")
        self.assertEqual(result.username, "alice_01")
        assert result.access_id is not None
        code = result.access_id.code
        self.assertEqual(len(code), 8)
        self.assertTrue(all(char in CODE_ALPHABET for char in code))
        self.assertEqual(result.access_id.display_code, f"{code[:4]}-{code[4:]}")

        redeem = access.redeem(
            result.access_id.display_code.lower(),
            user_id=200,
            username="Alice_01",
        )
        self.assertEqual(redeem.status, "ok")
        self.assertTrue(access.is_allowed(200))
        again = access.redeem(code, user_id=200, username="Alice_01")
        self.assertEqual(again.status, "invalid")

    def test_allow_rejects_invalid_username(self) -> None:
        access = make_access()
        for bad in ("bad name", "@", "123456", "ab"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    access.allow_username(bad, created_by=ADMIN_ID)

    def test_allow_reports_admin_and_already_allowed(self) -> None:
        access = make_access(admin_username="asska_com")
        self.assertEqual(
            access.allow_username("@ASSKA_COM", created_by=ADMIN_ID).status,
            "admin_account",
        )
        first = access.allow_username("@alice_1", created_by=ADMIN_ID)
        assert first.access_id is not None
        self.assertEqual(
            access.redeem(
                first.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )
        again = access.allow_username("alice_1", created_by=ADMIN_ID)
        self.assertEqual(again.status, "already_allowed")

    def test_wrong_username_cannot_redeem_code(self) -> None:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        wrong = access.redeem(
            result.access_id.code, user_id=300, username="bob_1"
        )
        self.assertEqual(wrong.status, "wrong_user")
        self.assertFalse(access.is_allowed(300))
        no_username = access.redeem(
            result.access_id.code, user_id=300, username=None
        )
        self.assertEqual(no_username.status, "wrong_user")
        ok = access.redeem(
            result.access_id.code, user_id=300, username="alice_1"
        )
        self.assertEqual(ok.status, "ok")

    def test_code_expires_after_ten_minutes(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        just_before = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert just_before.access_id is not None
        clock.now += 599.0
        self.assertEqual(
            access.redeem(
                just_before.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )

        clock.now += 1.0
        late = access.allow_username("bob_1", created_by=ADMIN_ID)
        assert late.access_id is not None
        clock.now += 600.0
        expired = access.redeem(
            late.access_id.code, user_id=300, username="bob_1"
        )
        self.assertEqual(expired.status, "expired")
        self.assertFalse(access.is_allowed(300))
        clock.now += 1.0
        self.assertEqual(
            access.redeem(late.access_id.code, user_id=300, username="bob_1").status,
            "invalid",
        )

    def test_new_allow_replaces_previous_pending_code(self) -> None:
        access = make_access()
        first = access.allow_username("alice_1", created_by=ADMIN_ID)
        second = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert first.access_id is not None and second.access_id is not None
        self.assertNotEqual(first.access_id.code, second.access_id.code)
        self.assertEqual(
            access.redeem(
                first.access_id.code, user_id=200, username="alice_1"
            ).status,
            "invalid",
        )
        self.assertEqual(
            access.redeem(
                second.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )

    def test_allowed_users_and_pending_ids_persist_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            clock = FakeClock(1000.0)
            access = make_access(clock=clock, path=path)
            alice = access.allow_username("alice_1", created_by=ADMIN_ID)
            assert alice.access_id is not None
            self.assertEqual(
                access.redeem(
                    alice.access_id.code, user_id=200, username="alice_1"
                ).status,
                "ok",
            )
            bob = access.allow_username("bob_1", created_by=ADMIN_ID)
            assert bob.access_id is not None

            reloaded = make_access(clock=clock, path=path)
            self.assertTrue(reloaded.is_allowed(200))
            self.assertEqual(
                reloaded.redeem(
                    bob.access_id.code, user_id=300, username="bob_1"
                ).status,
                "ok",
            )

    def test_remember_user_requires_private_chat_for_dm_lookup(self) -> None:
        access = make_access()
        access.remember_user(200, "@Alice_1", private_chat=False)
        self.assertIsNone(access.find_private_user_id("alice_1"))
        access.remember_user(200, "alice_1", private_chat=True)
        self.assertEqual(access.find_private_user_id("@ALICE_1"), 200)
        self.assertIsNone(access.find_private_user_id("bob_1"))

    def test_remembered_users_persist_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            access = make_access(path=path)
            access.remember_user(200, "alice_1", private_chat=True)
            reloaded = make_access(path=path)
            self.assertEqual(reloaded.find_private_user_id("alice_1"), 200)

    def test_dm_deletions_persist_and_can_be_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            clock = FakeClock(1000.0)
            access = make_access(clock=clock, path=path)
            access.add_deletion(chat_id=200, message_id=55, delete_at=1600.0)
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("deletions", stored)

            reloaded = make_access(clock=clock, path=path)
            jobs = reloaded.pending_deletions()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].chat_id, 200)
            self.assertEqual(jobs[0].message_id, 55)
            self.assertEqual(jobs[0].delete_at, 1600.0)

            reloaded.remove_deletion(200, 55)
            self.assertEqual(make_access(clock=clock, path=path).pending_deletions(), [])

    def test_cancel_pending_and_has_pending(self) -> None:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        self.assertTrue(access.has_pending("ALICE_1"))
        access.cancel_pending(result.access_id.code)
        self.assertFalse(access.has_pending("alice_1"))
        self.assertEqual(
            access.redeem(
                result.access_id.code, user_id=200, username="alice_1"
            ).status,
            "invalid",
        )

    def test_list_allowed_returns_sorted_users(self) -> None:
        access = make_access()
        for user_id, username in ((300, "bob_1"), (200, "alice_1")):
            access._allowed[str(user_id)] = {
                "username": username,
                "allowed_at": 1234.0,
            }
        users = access.list_allowed()
        self.assertEqual([(u.user_id, u.username) for u in users], [(200, "alice_1"), (300, "bob_1")])
        self.assertEqual(users[0].allowed_at, 1234.0)

    def test_allow_with_days_expires_after_redeem(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        result = access.allow_username(
            "alice_1", created_by=ADMIN_ID, days=7
        )
        assert result.access_id is not None
        self.assertEqual(result.access_id.days, 7)
        self.assertEqual(
            access.redeem(
                result.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )
        users = access.list_allowed()
        self.assertEqual(users[0].expires_at, 1000.0 + 7 * 86400.0)
        clock.now += 7 * 86400.0 - 1
        self.assertTrue(access.is_allowed(200))
        self.assertTrue(access.has_access(200, "alice_1"))
        clock.now += 1
        self.assertFalse(access.is_allowed(200))
        self.assertFalse(access.has_access(200, "alice_1"))
        self.assertEqual(access.list_allowed(), [])

    def test_allow_rejects_invalid_days(self) -> None:
        access = make_access()
        for bad in (0, -1, MAX_ALLOW_DAYS + 1, True, 1.5):
            with self.subTest(days=bad):
                with self.assertRaises(ValueError):
                    access.allow_username(
                        "alice_1", created_by=ADMIN_ID, days=bad  # type: ignore[arg-type]
                    )

    def test_permanent_access_has_no_expiry(self) -> None:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        self.assertIsNone(result.access_id.days)
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        self.assertIsNone(access.list_allowed()[0].expires_at)

    def test_expired_temporary_user_can_be_allowed_again(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        first = access.allow_username(
            "alice_1", created_by=ADMIN_ID, days=1
        )
        assert first.access_id is not None
        access.redeem(first.access_id.code, user_id=200, username="alice_1")
        clock.now += 86400.0
        self.assertFalse(access.is_allowed(200))
        second = access.allow_username(
            "alice_1", created_by=ADMIN_ID, days=2
        )
        self.assertEqual(second.status, "created")
        assert second.access_id is not None
        self.assertEqual(
            access.redeem(
                second.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )
        self.assertEqual(
            access.list_allowed()[0].expires_at, clock.now + 2 * 86400.0
        )

    def test_expired_temporary_user_does_not_block_permanent_allow(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        first = access.allow_username(
            "alice_1", created_by=ADMIN_ID, days=1
        )
        assert first.access_id is not None
        access.redeem(first.access_id.code, user_id=200, username="alice_1")
        clock.now += 86401.0
        second = access.allow_username("alice_1", created_by=ADMIN_ID)
        self.assertEqual(second.status, "created")
        assert second.access_id is not None
        access.redeem(second.access_id.code, user_id=200, username="alice_1")
        self.assertIsNone(access.list_allowed()[0].expires_at)

    def test_revoke_username_removes_access_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            access = make_access(path=path)
            result = access.allow_username("alice_1", created_by=ADMIN_ID)
            assert result.access_id is not None
            access.redeem(result.access_id.code, user_id=200, username="alice_1")
            bob = access.allow_username("bob_1", created_by=ADMIN_ID)
            assert bob.access_id is not None
            access.redeem(bob.access_id.code, user_id=300, username="bob_1")

            removed = access.revoke_username(" @Alice_1 ")
            self.assertIsNotNone(removed)
            assert removed is not None
            self.assertEqual((removed.user_id, removed.username), (200, "alice_1"))
            self.assertFalse(access.is_allowed(200))
            self.assertTrue(access.is_allowed(300))

            reloaded = make_access(path=path)
            self.assertFalse(reloaded.is_allowed(200))
            self.assertTrue(reloaded.is_allowed(300))
            self.assertIsNone(access.revoke_username("nobody_here"))


class AiPermissionAccessTests(unittest.TestCase):
    def test_ai_permission_requires_access(self) -> None:
        access = make_access()
        self.assertFalse(access.has_ai_access(200, "alice_1"))
        result = access.grant_ai_username(
            "alice_1", days=30, granted_by=ADMIN_ID
        )
        self.assertEqual(result.status, "not_allowed")
        self.assertFalse(access.is_ai_allowed(200))

    def test_ai_permission_granted_to_allowed_user_and_expires(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        allowed = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert allowed.access_id is not None
        access.redeem(allowed.access_id.code, user_id=200, username="alice_1")
        self.assertFalse(access.has_ai_access(200, "alice_1"))

        result = access.grant_ai_username(
            "@ALICE_1", days=3, granted_by=ADMIN_ID
        )
        self.assertEqual(result.status, "enabled")
        self.assertEqual(result.username, "alice_1")
        self.assertEqual(result.days, 3)
        self.assertEqual(result.expires_at, 1000.0 + 3 * 86400.0)
        self.assertTrue(access.is_ai_allowed(200))
        self.assertTrue(access.has_ai_access(200, "alice_1"))
        self.assertEqual(access.ai_expiry(200), 1000.0 + 3 * 86400.0)
        self.assertEqual(
            access.list_allowed()[0].ai_expires_at, 1000.0 + 3 * 86400.0
        )

        clock.now += 3 * 86400.0 - 1
        self.assertTrue(access.has_ai_access(200, "alice_1"))
        clock.now += 1
        self.assertFalse(access.is_ai_allowed(200))
        self.assertFalse(access.has_ai_access(200, "alice_1"))
        self.assertTrue(access.is_allowed(200))
        self.assertIsNone(access.list_allowed()[0].ai_expires_at)

    def test_admin_always_has_ai_access(self) -> None:
        access = make_access()
        self.assertTrue(access.has_ai_access(ADMIN_ID, "sokha"))
        self.assertFalse(access.has_ai_access(200, "alice_1"))

    def test_grant_ai_rejects_admin_account_and_bad_input(self) -> None:
        access = make_access(admin_username="asska_com")
        self.assertEqual(
            access.grant_ai_username(
                "asska_com", days=5, granted_by=ADMIN_ID
            ).status,
            "admin_account",
        )
        with self.assertRaises(ValueError):
            access.grant_ai_username("bad name", days=5, granted_by=ADMIN_ID)
        for bad_days in (0, -1, MAX_ALLOW_DAYS + 1, True, 1.5):
            with self.subTest(days=bad_days):
                with self.assertRaises(ValueError):
                    access.grant_ai_username(
                        "alice_1",
                        days=bad_days,  # type: ignore[arg-type]
                        granted_by=ADMIN_ID,
                    )

    def test_revoke_ai_and_access_removes_ai_permission(self) -> None:
        access = make_access()
        allowed = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert allowed.access_id is not None
        access.redeem(allowed.access_id.code, user_id=200, username="alice_1")
        access.grant_ai_username("alice_1", days=5, granted_by=ADMIN_ID)
        self.assertTrue(access.revoke_ai_username("@Alice_1"))
        self.assertFalse(access.has_ai_access(200, "alice_1"))
        self.assertTrue(access.is_allowed(200))
        self.assertFalse(access.revoke_ai_username("alice_1"))

        access.grant_ai_username("alice_1", days=5, granted_by=ADMIN_ID)
        access.revoke_username("alice_1")
        self.assertFalse(access.is_allowed(200))
        self.assertFalse(access.is_ai_allowed(200))
        self.assertFalse(access.revoke_ai_username("alice_1"))

    def test_ai_permission_persists_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            clock = FakeClock(1000.0)
            access = make_access(clock=clock, path=path)
            allowed = access.allow_username("alice_1", created_by=ADMIN_ID)
            assert allowed.access_id is not None
            access.redeem(allowed.access_id.code, user_id=200, username="alice_1")
            access.grant_ai_username("alice_1", days=10, granted_by=ADMIN_ID)

            reloaded = make_access(clock=clock, path=path)
            self.assertTrue(reloaded.is_ai_allowed(200))
            self.assertEqual(reloaded.ai_expiry(200), 1000.0 + 10 * 86400.0)
            clock.now += 10 * 86400.0
            expired = make_access(clock=clock, path=path)
            self.assertFalse(expired.is_ai_allowed(200))
            self.assertTrue(expired.is_allowed(200))


class AccessHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_unauthorized_start_asks_for_access_id(self) -> None:
        message = FakeMessage()
        await start(
            make_update(message, user_id=200, username="alice_1"), make_context()
        )
        self.assertEqual(message.html_replies, [ACCESS_REQUIRED_TEXT])
        self.assertEqual(message.text_replies, [])

    async def test_unauthorized_private_text_is_denied(self) -> None:
        message = FakeMessage(text="Hello AI")
        ai_client = FakeAI()
        await ai_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(ai_client=ai_client),
        )
        self.assertEqual(ai_client.prompts, [])
        self.assertEqual(message.text_replies, [ACCESS_INVALID_TEXT])

    async def test_valid_access_id_grants_access_then_ai_replies(self) -> None:
        access = make_access()
        generated = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert generated.access_id is not None
        ai_client = FakeAI(reply_text="Hi Alice")
        context = make_context(ai_client=ai_client, access=access)
        message = FakeMessage(text=generated.access_id.display_code)
        await ai_chat(
            make_update(message, user_id=200, username="alice_1"), context
        )
        self.assertEqual(
            message.html_replies, [ACCESS_GRANTED_TEXT.format(name="Sokha")]
        )
        self.assertTrue(access.is_allowed(200))

        blocked = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(blocked, user_id=200, username="alice_1"), context
        )
        self.assertEqual(blocked.text_replies, [AI_NOT_ENABLED_TEXT])
        self.assertEqual(ai_client.prompts, [])

        access.grant_ai_username("alice_1", days=30, granted_by=ADMIN_ID)
        next_message = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(next_message, user_id=200, username="alice_1"), context
        )
        self.assertEqual(ai_client.prompts, ["Hello AI"])
        self.assertEqual(next_message.text_replies, ["Hi Alice"])

    async def test_expired_access_id_is_denied(self) -> None:
        clock = FakeClock()
        access = make_access(clock=clock)
        generated = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert generated.access_id is not None
        clock.now += 601.0
        message = FakeMessage(text=generated.access_id.code)
        await ai_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(access=access),
        )
        self.assertEqual(
            message.text_replies, [ACCESS_EXPIRED_TEXT.format(minutes=10)]
        )
        self.assertFalse(access.is_allowed(200))

    async def test_code_for_another_username_is_denied(self) -> None:
        access = make_access()
        generated = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert generated.access_id is not None
        message = FakeMessage(text=generated.access_id.code)
        await ai_chat(
            make_update(message, user_id=300, username="bob_1"),
            make_context(access=access),
        )
        self.assertEqual(message.text_replies, [ACCESS_WRONG_USER_TEXT])

    async def test_unauthorized_private_commands_are_blocked(self) -> None:
        ping_message = FakeMessage()
        await ping(
            make_update(ping_message, user_id=200, username="alice_1"),
            make_context(),
        )
        self.assertEqual(ping_message.html_replies, [ACCESS_REQUIRED_TEXT])
        self.assertEqual(ping_message.text_replies, [])

        help_message = FakeMessage()
        await help_command(
            make_update(help_message, user_id=200, username="alice_1"),
            make_context(),
        )
        self.assertEqual(help_message.html_replies, [ACCESS_REQUIRED_TEXT])

    async def test_unauthorized_group_commands_and_mentions_are_ignored(self) -> None:
        help_message = FakeMessage(text="/help", chat_type="group")
        await help_command(
            make_update(help_message, user_id=200, username="alice_1"),
            make_context(),
        )
        self.assertEqual(help_message.html_replies, [])

        mention = FakeMessage(text="@store2234_bot hello", chat_type="group")
        ai_client = FakeAI()
        await ai_chat(
            make_update(mention, user_id=200, username="alice_1"),
            make_context(ai_client=ai_client),
        )
        self.assertEqual(ai_client.prompts, [])
        self.assertEqual(mention.text_replies, [])
        self.assertEqual(mention.html_replies, [])

    async def test_admin_allow_sends_code_to_user_and_schedules_deletion(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=True)
        bot = FakeBot()
        scheduler = FakeScheduler()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(
                bot=bot, access=access, args=["@alice_1"], scheduler=scheduler
            ),
        )
        self.assertEqual(len(bot.sent_html), 1)
        chat_id, dm_text, parse_mode = bot.sent_html[0]
        self.assertEqual(chat_id, 200)
        self.assertEqual(parse_mode, "HTML")
        match = re.search(r"<code>([A-Z0-9-]+)</code>", dm_text)
        self.assertIsNotNone(match)
        assert match is not None
        display_code = match.group(1)
        code = display_code.replace("-", "")
        self.assertEqual(
            dm_text,
            CODE_DM_TEXT.format(
                code=display_code,
                minutes=10,
                validity=CODE_DM_PERMANENT_TEXT,
            ),
        )
        self.assertEqual(scheduler.scheduled, [(200, 5001, 600.0)])
        deletions = access.pending_deletions()
        self.assertEqual(len(deletions), 1)
        self.assertEqual((deletions[0].chat_id, deletions[0].message_id), (200, 5001))
        self.assertEqual(deletions[0].delete_at, 1600.0)
        self.assertEqual(
            access.redeem(code, user_id=200, username="alice_1").status,
            "ok",
        )

    async def test_admin_allow_confirms_to_admin_without_showing_code(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=True)
        bot = FakeBot()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(bot=bot, access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            message.text_replies,
            [
                ALLOW_SENT_TEXT.format(username="alice_1", minutes=10)
                + ALLOW_SENT_PERMANENT_TEXT
            ],
        )
        dm_text = bot.sent_html[0][1]
        code = re.search(r"<code>([A-Z0-9-]+)</code>", dm_text)
        assert code is not None
        self.assertNotIn(code.group(1), message.text_replies[0])

    async def test_admin_allow_with_days_sends_expiring_access(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        access.remember_user(200, "alice_1", private_chat=True)
        bot = FakeBot()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(bot=bot, access=access, args=["@alice_1", "30"]),
        )
        dm_text = bot.sent_html[0][1]
        display_code = re.search(r"<code>([A-Z0-9-]+)</code>", dm_text).group(1)  # type: ignore[union-attr]
        self.assertEqual(
            dm_text,
            CODE_DM_TEXT.format(
                code=display_code,
                minutes=10,
                validity=CODE_DM_DAYS_TEXT.format(days=30),
            ),
        )
        self.assertEqual(
            message.text_replies,
            [
                ALLOW_SENT_TEXT.format(username="alice_1", minutes=10)
                + ALLOW_SENT_DAYS_TEXT.format(days=30)
            ],
        )
        code = display_code.replace("-", "")
        self.assertEqual(
            access.redeem(code, user_id=200, username="alice_1").status, "ok"
        )
        self.assertTrue(access.is_allowed(200))
        self.assertEqual(
            access.list_allowed()[0].expires_at, 1000.0 + 30 * 86400.0
        )
        clock.now += 30 * 86400.0 - 1
        self.assertTrue(access.is_allowed(200))
        clock.now += 1
        self.assertFalse(access.is_allowed(200))

    async def test_admin_allow_with_invalid_days_is_rejected(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=True)
        for bad_days in ("0", "-5", "abc", "1.5", str(MAX_ALLOW_DAYS + 1)):
            with self.subTest(days=bad_days):
                bot = FakeBot()
                message = FakeMessage()
                await allow_command(
                    make_update(message),
                    make_context(
                        bot=bot, access=access, args=["@alice_1", bad_days]
                    ),
                )
                self.assertEqual(
                    message.text_replies,
                    [ALLOW_INVALID_DAYS_TEXT.format(max_days=MAX_ALLOW_DAYS)],
                )
                self.assertEqual(bot.sent_html, [])

    async def test_admin_allow_with_too_many_args_shows_usage(self) -> None:
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(args=["@alice_1", "5", "extra"]),
        )
        self.assertEqual(message.text_replies, [ALLOW_USAGE_TEXT])

    async def test_admin_allow_when_user_has_not_started_bot(self) -> None:
        access = make_access()
        bot = FakeBot()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(bot=bot, access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            message.text_replies,
            [ALLOW_NOT_STARTED_TEXT.format(username="alice_1")],
        )
        self.assertEqual(bot.sent_html, [])
        self.assertFalse(access.has_pending("alice_1"))

    async def test_admin_allow_when_user_only_seen_in_group(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=False)
        bot = FakeBot()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(bot=bot, access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            message.text_replies,
            [ALLOW_NOT_STARTED_TEXT.format(username="alice_1")],
        )
        self.assertEqual(bot.sent_html, [])
        self.assertFalse(access.has_pending("alice_1"))

    async def test_admin_allow_when_dm_fails_cancels_pending_code(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=True)
        bot = FakeBot()
        bot.fail_send_to = 200
        scheduler = FakeScheduler()
        message = FakeMessage()
        await allow_command(
            make_update(message),
            make_context(
                bot=bot, access=access, args=["@alice_1"], scheduler=scheduler
            ),
        )
        self.assertEqual(
            message.text_replies,
            [ALLOW_SEND_FAILED_TEXT.format(username="alice_1")],
        )
        self.assertFalse(access.has_pending("alice_1"))
        self.assertEqual(scheduler.scheduled, [])
        self.assertEqual(access.pending_deletions(), [])

    async def test_temporary_access_expires_and_blocks_ai_and_commands(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        access.remember_user(200, "alice_1", private_chat=True)
        ai_client = FakeAI(reply_text="Hi")
        bot = FakeBot()
        context = make_context(
            ai_client=ai_client,
            bot=bot,
            access=access,
            args=["@alice_1", "2"],
        )
        await allow_command(make_update(FakeMessage()), context)
        dm_text = bot.sent_html[0][1]
        code = re.search(r"<code>([A-Z0-9-]+)</code>", dm_text).group(1)  # type: ignore[union-attr]
        code = code.replace("-", "")
        await ai_chat(
            make_update(FakeMessage(text=code), user_id=200, username="alice_1"),
            context,
        )
        self.assertTrue(access.is_allowed(200))
        access.grant_ai_username("alice_1", days=5, granted_by=ADMIN_ID)

        chat = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(chat, user_id=200, username="alice_1"), context
        )
        self.assertEqual(ai_client.prompts, ["Hello AI"])

        clock.now += 2 * 86400.0 + 1
        self.assertFalse(access.has_access(200, "alice_1"))

        expired_chat = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(expired_chat, user_id=200, username="alice_1"), context
        )
        self.assertEqual(ai_client.prompts, ["Hello AI"])
        self.assertEqual(expired_chat.text_replies, [ACCESS_INVALID_TEXT])

        expired_ping = FakeMessage()
        await ping(
            make_update(expired_ping, user_id=200, username="alice_1"), context
        )
        self.assertEqual(expired_ping.html_replies, [ACCESS_REQUIRED_TEXT])

        expired_start = FakeMessage()
        await start(
            make_update(expired_start, user_id=200, username="alice_1"), context
        )
        self.assertEqual(expired_start.html_replies, [ACCESS_REQUIRED_TEXT])

    async def test_allowed_user_redeems_code_from_dm(self) -> None:
        access = make_access()
        access.remember_user(200, "alice_1", private_chat=True)
        bot = FakeBot()
        context = make_context(bot=bot, access=access, args=["@alice_1"])
        await allow_command(make_update(FakeMessage()), context)
        dm_text = bot.sent_html[0][1]
        code = re.search(r"<code>([A-Z0-9-]+)</code>", dm_text)
        assert code is not None
        redeem_message = FakeMessage(text=code.group(1))
        await ai_chat(
            make_update(redeem_message, user_id=200, username="alice_1"),
            context,
        )
        self.assertEqual(
            redeem_message.html_replies,
            [ACCESS_GRANTED_TEXT.format(name="Sokha")],
        )
        self.assertTrue(access.is_allowed(200))

    async def test_non_admin_cannot_use_allow(self) -> None:
        access = make_access()
        message = FakeMessage()
        await allow_command(
            make_update(message, user_id=200, username="alice_1"),
            make_context(access=access, args=["@bob_1"]),
        )
        self.assertEqual(message.text_replies, [ALLOW_ADMIN_ONLY_TEXT])

    async def test_admin_allow_requires_private_chat(self) -> None:
        message = FakeMessage(chat_type="group")
        await allow_command(
            make_update(message),
            make_context(args=["@alice_1"]),
        )
        self.assertEqual(message.text_replies, [ALLOW_PRIVATE_ONLY_TEXT])

    async def test_admin_allow_usage_and_invalid_username(self) -> None:
        usage_message = FakeMessage()
        await allow_command(
            make_update(usage_message), make_context(args=[])
        )
        self.assertEqual(usage_message.text_replies, [ALLOW_USAGE_TEXT])

        invalid_message = FakeMessage()
        await allow_command(
            make_update(invalid_message), make_context(args=["bad name"])
        )
        self.assertEqual(
            invalid_message.text_replies, [ALLOW_INVALID_USERNAME_TEXT]
        )

    async def test_admin_allow_reports_already_allowed_and_admin_account(self) -> None:
        access = make_access(admin_username="asska_com")
        generated = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert generated.access_id is not None
        self.assertEqual(
            access.redeem(
                generated.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )

        already = FakeMessage()
        await allow_command(
            make_update(already),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            already.text_replies,
            [ALLOW_ALREADY_TEXT.format(username="alice_1")],
        )

        admin_account = FakeMessage()
        await allow_command(
            make_update(admin_account),
            make_context(access=access, args=["@ASSKA_COM"]),
        )
        self.assertEqual(
            admin_account.text_replies, [ALLOW_ADMIN_ACCOUNT_TEXT]
        )

    async def test_admin_is_claimed_by_username_on_first_use(self) -> None:
        access = AccessControl(
            None,
            admin_id=None,
            admin_username="asska_com",
            clock=FakeClock(),
        )
        admin_message = FakeMessage()
        await start(
            make_update(admin_message, user_id=777, username="asska_com"),
            make_context(access=access),
        )
        self.assertEqual(access.admin_id, 777)
        self.assertTrue(admin_message.html_replies)
        self.assertIn("Hello", admin_message.html_replies[0])

        other_message = FakeMessage()
        await start(
            make_update(other_message, user_id=888, username="other_user"),
            make_context(access=access),
        )
        self.assertEqual(other_message.html_replies, [ACCESS_REQUIRED_TEXT])

    async def test_show_id_reports_user_id_and_status(self) -> None:
        access = make_access()
        admin_message = FakeMessage()
        await show_id(
            make_update(admin_message), make_context(access=access)
        )
        self.assertIn(str(ADMIN_ID), admin_message.text_replies[0])
        self.assertIn("@sokha", admin_message.text_replies[0])
        self.assertIn("Status: admin", admin_message.text_replies[0])

        user_message = FakeMessage()
        await show_id(
            make_update(user_message, user_id=200, username="alice_1"),
            make_context(access=access),
        )
        self.assertIn("Your Telegram ID: 200", user_message.text_replies[0])
        self.assertIn("Status: not allowed", user_message.text_replies[0])

    async def test_help_shows_admin_commands_only_to_admin(self) -> None:
        admin_message = FakeMessage()
        await help_command(make_update(admin_message), make_context())
        self.assertIn("/allow", admin_message.html_replies[0])

        access = make_access()
        generated = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert generated.access_id is not None
        self.assertEqual(
            access.redeem(
                generated.access_id.code, user_id=200, username="alice_1"
            ).status,
            "ok",
        )
        user_message = FakeMessage()
        await help_command(
            make_update(user_message, user_id=200, username="alice_1"),
            make_context(access=access),
        )
        self.assertIn("/help", user_message.html_replies[0])
        self.assertNotIn("/allow", user_message.html_replies[0])


class UserManagementHandlerTests(unittest.IsolatedAsyncioTestCase):
    def make_access_with_user(self) -> AccessControl:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        return access

    async def test_admin_can_list_users_with_access(self) -> None:
        access = self.make_access_with_user()
        message = FakeMessage()
        await list_users_command(
            make_update(message), make_context(access=access)
        )
        reply = message.text_replies[0]
        self.assertTrue(reply.startswith(USERS_HEADER_TEXT.format(count=1)))
        self.assertIn("@alice_1", reply)
        self.assertIn("200", reply)

    async def test_list_users_when_empty(self) -> None:
        message = FakeMessage()
        await list_users_command(make_update(message), make_context())
        self.assertEqual(message.text_replies, [USERS_EMPTY_TEXT])

    async def test_non_admin_cannot_list_users(self) -> None:
        message = FakeMessage()
        await list_users_command(
            make_update(message, user_id=200, username="alice_1"),
            make_context(),
        )
        self.assertEqual(message.text_replies, [USERS_ADMIN_ONLY_TEXT])

    def test_format_allowed_users(self) -> None:
        access = self.make_access_with_user()
        rendered = format_allowed_users(access.list_allowed())
        self.assertIn("Users with access: 1", rendered)
        self.assertIn("1. @alice_1 (ID: 200)", rendered)
        self.assertNotIn("expires", rendered)

    def test_format_allowed_users_shows_expiry(self) -> None:
        rendered = format_allowed_users(
            [
                AllowedUser(
                    user_id=200,
                    username="alice_1",
                    allowed_at=1000.0,
                    expires_at=1000.0 + 30 * 86400.0,
                )
            ]
        )
        self.assertIn("@alice_1 (ID: 200)", rendered)
        self.assertIn("expires", rendered)

    def test_expired_temporary_user_is_removed_from_users_list(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        result = access.allow_username(
            "alice_1", created_by=ADMIN_ID, days=1
        )
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        self.assertEqual(len(access.list_allowed()), 1)
        clock.now += 86401.0
        self.assertEqual(access.list_allowed(), [])

    async def test_admin_can_revoke_user(self) -> None:
        access = self.make_access_with_user()
        message = FakeMessage()
        await revoke_command(
            make_update(message),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            message.text_replies,
            [REVOKE_DONE_TEXT.format(username="alice_1")],
        )
        self.assertFalse(access.is_allowed(200))

    async def test_revoke_unknown_user(self) -> None:
        message = FakeMessage()
        await revoke_command(
            make_update(message), make_context(args=["@ghost_user"])
        )
        self.assertEqual(
            message.text_replies,
            [REVOKE_NOT_FOUND_TEXT.format(username="ghost_user")],
        )

    async def test_revoke_usage(self) -> None:
        message = FakeMessage()
        await revoke_command(make_update(message), make_context(args=[]))
        self.assertEqual(message.text_replies, [REVOKE_USAGE_TEXT])

    async def test_revoke_admin_account_is_blocked(self) -> None:
        access = make_access(admin_username="asska_com")
        message = FakeMessage()
        await revoke_command(
            make_update(message, username="asska_com"),
            make_context(access=access, args=["@ASSKA_COM"]),
        )
        self.assertEqual(message.text_replies, [REVOKE_ADMIN_ACCOUNT_TEXT])

    async def test_non_admin_cannot_revoke(self) -> None:
        access = self.make_access_with_user()
        message = FakeMessage()
        await revoke_command(
            make_update(message, user_id=200, username="alice_1"),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(message.text_replies, [REVOKE_ADMIN_ONLY_TEXT])
        self.assertTrue(access.is_allowed(200))

    async def test_revoke_requires_private_chat(self) -> None:
        access = self.make_access_with_user()
        message = FakeMessage(chat_type="group")
        await revoke_command(
            make_update(message),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(message.text_replies, [REVOKE_PRIVATE_ONLY_TEXT])
        self.assertTrue(access.is_allowed(200))

    async def test_revoked_user_is_blocked_again(self) -> None:
        access = self.make_access_with_user()
        context = make_context(
            ai_client=FakeAI(), access=access, args=["@alice_1"]
        )
        await revoke_command(make_update(FakeMessage()), context)
        blocked = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(blocked, user_id=200, username="alice_1"), context
        )
        self.assertEqual(blocked.text_replies, [ACCESS_INVALID_TEXT])

    async def test_help_mentions_users_and_revoke_for_admin(self) -> None:
        message = FakeMessage()
        await help_command(make_update(message), make_context())
        self.assertIn("/users", message.html_replies[0])
        self.assertIn("/revoke", message.html_replies[0])


class AiPermissionHandlerTests(unittest.IsolatedAsyncioTestCase):
    def make_access_with_alice(self) -> AccessControl:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        return access

    async def test_admin_enables_ai_for_allowed_user(self) -> None:
        access = self.make_access_with_alice()
        message = FakeMessage()
        await ai_command(
            make_update(message),
            make_context(access=access, args=["@alice_1", "30"]),
        )
        self.assertEqual(len(message.text_replies), 1)
        reply = message.text_replies[0]
        self.assertIn("AI enabled for @alice_1 for 30 days.", reply)
        self.assertIn("Expires:", reply)
        self.assertTrue(access.is_ai_allowed(200))
        self.assertEqual(access.ai_expiry(200), 1000.0 + 30 * 86400.0)

    async def test_ai_command_rejects_user_without_access(self) -> None:
        message = FakeMessage()
        await ai_command(
            make_update(message),
            make_context(args=["@bob_1", "5"]),
        )
        self.assertEqual(
            message.text_replies,
            [AI_NOT_ALLOWED_TEXT.format(username="bob_1")],
        )

    async def test_ai_command_validates_usage_and_days(self) -> None:
        access = self.make_access_with_alice()
        for args in ([], ["@alice_1"], ["@alice_1", "5", "extra"]):
            with self.subTest(args=args):
                message = FakeMessage()
                await ai_command(
                    make_update(message), make_context(access=access, args=args)
                )
                self.assertEqual(message.text_replies, [AI_USAGE_TEXT])
        for bad_days in ("0", "-3", "abc", "1.5", str(MAX_ALLOW_DAYS + 1)):
            with self.subTest(days=bad_days):
                message = FakeMessage()
                await ai_command(
                    make_update(message),
                    make_context(access=access, args=["@alice_1", bad_days]),
                )
                self.assertEqual(
                    message.text_replies,
                    [AI_INVALID_DAYS_TEXT.format(max_days=MAX_ALLOW_DAYS)],
                )
        self.assertFalse(access.is_ai_allowed(200))

    async def test_ai_command_rejects_invalid_username(self) -> None:
        message = FakeMessage()
        await ai_command(
            make_update(message), make_context(args=["bad name", "5"])
        )
        self.assertEqual(message.text_replies, [AI_INVALID_USERNAME_TEXT])

    async def test_ai_command_is_admin_and_private_only(self) -> None:
        access = self.make_access_with_alice()
        non_admin = FakeMessage()
        await ai_command(
            make_update(non_admin, user_id=200, username="alice_1"),
            make_context(access=access, args=["@alice_1", "5"]),
        )
        self.assertEqual(non_admin.text_replies, [AI_ADMIN_ONLY_TEXT])
        self.assertFalse(access.is_ai_allowed(200))

        group_admin = FakeMessage(chat_type="group")
        await ai_command(
            make_update(group_admin),
            make_context(access=access, args=["@alice_1", "5"]),
        )
        self.assertEqual(group_admin.text_replies, [AI_PRIVATE_ONLY_TEXT])

    async def test_ai_command_on_admin_account(self) -> None:
        access = make_access(admin_username="asska_com")
        message = FakeMessage()
        await ai_command(
            make_update(message, username="asska_com"),
            make_context(access=access, args=["@ASSKA_COM", "5"]),
        )
        self.assertEqual(message.text_replies, [AI_ADMIN_ACCOUNT_TEXT])

    async def test_noai_command_removes_ai_but_keeps_access(self) -> None:
        access = self.make_access_with_alice()
        access.grant_ai_username("alice_1", days=10, granted_by=ADMIN_ID)
        message = FakeMessage()
        await noai_command(
            make_update(message),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(
            message.text_replies,
            [NOAI_DONE_TEXT.format(username="alice_1")],
        )
        self.assertFalse(access.is_ai_allowed(200))
        self.assertTrue(access.is_allowed(200))

    async def test_noai_command_errors(self) -> None:
        access = make_access(admin_username="asska_com")
        not_found = FakeMessage()
        await noai_command(
            make_update(not_found),
            make_context(access=access, args=["@ghost_user"]),
        )
        self.assertEqual(
            not_found.text_replies,
            [NOAI_NOT_FOUND_TEXT.format(username="ghost_user")],
        )

        admin_account = FakeMessage()
        await noai_command(
            make_update(admin_account, username="asska_com"),
            make_context(access=access, args=["@asska_com"]),
        )
        self.assertEqual(admin_account.text_replies, [NOAI_ADMIN_ACCOUNT_TEXT])

        usage = FakeMessage()
        await noai_command(
            make_update(usage), make_context(access=access, args=[])
        )
        self.assertEqual(usage.text_replies, [NOAI_USAGE_TEXT])

    async def test_noai_command_is_admin_and_private_only(self) -> None:
        access = self.make_access_with_alice()
        non_admin = FakeMessage()
        await noai_command(
            make_update(non_admin, user_id=200, username="alice_1"),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(non_admin.text_replies, [NOAI_ADMIN_ONLY_TEXT])

        group_admin = FakeMessage(chat_type="group")
        await noai_command(
            make_update(group_admin),
            make_context(access=access, args=["@alice_1"]),
        )
        self.assertEqual(group_admin.text_replies, [NOAI_PRIVATE_ONLY_TEXT])

    async def test_allowed_user_without_ai_is_told_ai_disabled(self) -> None:
        access = self.make_access_with_alice()
        ai_client = FakeAI()
        message = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(ai_client=ai_client, access=access),
        )
        self.assertEqual(message.text_replies, [AI_NOT_ENABLED_TEXT])
        self.assertEqual(ai_client.prompts, [])

    async def test_allowed_user_without_ai_in_group(self) -> None:
        access = self.make_access_with_alice()
        ai_client = FakeAI()
        plain = FakeMessage(text="hello everyone", chat_type="group")
        await ai_chat(
            make_update(plain, user_id=200, username="alice_1"),
            make_context(ai_client=ai_client, access=access),
        )
        self.assertEqual(plain.text_replies, [])

        mention = FakeMessage(
            text="@store2234_bot hello", chat_type="group"
        )
        await ai_chat(
            make_update(mention, user_id=200, username="alice_1"),
            make_context(ai_client=ai_client, access=access),
        )
        self.assertEqual(mention.text_replies, [AI_NOT_ENABLED_TEXT])
        self.assertEqual(ai_client.prompts, [])

    async def test_ai_permission_expiry_keeps_basic_commands(self) -> None:
        clock = FakeClock(1000.0)
        access = make_access(clock=clock)
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        access.grant_ai_username("alice_1", days=2, granted_by=ADMIN_ID)
        ai_client = FakeAI(reply_text="Hi")
        context = make_context(ai_client=ai_client, access=access)

        working = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(working, user_id=200, username="alice_1"), context
        )
        self.assertEqual(working.text_replies, ["Hi"])

        clock.now += 2 * 86400.0
        expired = FakeMessage(text="Hello AI")
        await ai_chat(
            make_update(expired, user_id=200, username="alice_1"), context
        )
        self.assertEqual(expired.text_replies, [AI_NOT_ENABLED_TEXT])
        self.assertEqual(ai_client.prompts, ["Hello AI"])

        ping_message = FakeMessage()
        await ping(
            make_update(ping_message, user_id=200, username="alice_1"), context
        )
        self.assertEqual(ping_message.text_replies, ["Pong!"])

        start_message = FakeMessage()
        await start(
            make_update(start_message, user_id=200, username="alice_1"), context
        )
        self.assertEqual(len(start_message.html_replies), 1)
        self.assertIn("Hello, Sokha!", start_message.html_replies[0])

    async def test_users_list_shows_ai_status(self) -> None:
        access = self.make_access_with_alice()
        message = FakeMessage()
        await list_users_command(
            make_update(message), make_context(access=access)
        )
        self.assertIn("AI not enabled", message.text_replies[0])

        access.grant_ai_username("alice_1", days=7, granted_by=ADMIN_ID)
        granted = FakeMessage()
        await list_users_command(
            make_update(granted), make_context(access=access)
        )
        self.assertIn("AI expires", granted.text_replies[0])

    async def test_id_shows_ai_status(self) -> None:
        access = self.make_access_with_alice()
        alice_message = FakeMessage()
        await show_id(
            make_update(alice_message, user_id=200, username="alice_1"),
            make_context(access=access),
        )
        self.assertIn("AI: not enabled", alice_message.text_replies[0])

        access.grant_ai_username("alice_1", days=7, granted_by=ADMIN_ID)
        granted_message = FakeMessage()
        await show_id(
            make_update(granted_message, user_id=200, username="alice_1"),
            make_context(access=access),
        )
        self.assertIn("AI: enabled until", granted_message.text_replies[0])

        admin_message = FakeMessage()
        await show_id(make_update(admin_message), make_context(access=access))
        self.assertIn("AI: enabled (admin)", admin_message.text_replies[0])


class SplitMessageTests(unittest.TestCase):
    def test_short_text_is_returned_unchanged(self) -> None:
        self.assertEqual(split_message("  hello  "), ["hello"])

    def test_blank_text_returns_no_chunks(self) -> None:
        self.assertEqual(split_message("   "), [])

    def test_long_text_splits_on_newlines(self) -> None:
        text = "\n".join(f"line{i}" for i in range(1000))
        chunks = split_message(text, limit=100)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 100 for chunk in chunks))
        self.assertEqual("\n".join(chunks), text)


class AIConfigTests(unittest.TestCase):
    def test_missing_api_key_returns_none(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(AIConfig.from_env())

    def test_defaults_are_used_for_model_and_base_url(self) -> None:
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": " sk-test "}, clear=True):
            config = AIConfig.from_env()
        assert config is not None
        self.assertEqual(config.api_key, "sk-test")
        self.assertEqual(config.model, "deepseek-v4-pro")
        self.assertEqual(config.base_url, "https://api.deepseek.com")

    def test_env_overrides_are_applied(self) -> None:
        env = {
            "DEEPSEEK_API_KEY": "sk-test",
            "DEEPSEEK_MODEL": "deepseek-flash",
            "DEEPSEEK_BASE_URL": "https://example.com/v1/",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AIConfig.from_env()
        assert config is not None
        self.assertEqual(config.model, "deepseek-flash")
        self.assertEqual(config.base_url, "https://example.com/v1")


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: object | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> object:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeAsyncClient:
    def __init__(
        self, response: FakeResponse | None = None, error: Exception | None = None
    ) -> None:
        self.response = response
        self.error = error
        self.post_calls: list[tuple[str, dict[str, object]]] = []

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def post(self, url: str, **kwargs: object) -> FakeResponse:
        self.post_calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


class DeepSeekClientTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self) -> DeepSeekClient:
        return DeepSeekClient(AIConfig(api_key="sk-test", model="deepseek-v4-pro"))

    async def test_successful_reply_returns_content(self) -> None:
        fake = FakeAsyncClient(
            response=FakeResponse(
                payload={"choices": [{"message": {"content": " Hello! "}}]}
            )
        )
        with patch.object(ai.httpx, "AsyncClient", return_value=fake):
            result = await self.make_client().reply("Hi")
        self.assertEqual(result, "Hello!")
        url, kwargs = fake.post_calls[0]
        self.assertEqual(url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(kwargs["json"]["model"], "deepseek-v4-pro")
        self.assertEqual(
            kwargs["json"]["messages"][-1], {"role": "user", "content": "Hi"}
        )

    async def test_http_error_raises_ai_error(self) -> None:
        fake = FakeAsyncClient(
            response=FakeResponse(status_code=401, text="Unauthorized")
        )
        with patch.object(ai.httpx, "AsyncClient", return_value=fake):
            with self.assertRaisesRegex(AIError, "HTTP 401"):
                await self.make_client().reply("Hi")

    async def test_network_error_raises_ai_error(self) -> None:
        fake = FakeAsyncClient(error=httpx.ConnectError("connection refused"))
        with patch.object(ai.httpx, "AsyncClient", return_value=fake):
            with self.assertRaisesRegex(AIError, "AI request failed"):
                await self.make_client().reply("Hi")

    async def test_empty_content_raises_ai_error(self) -> None:
        fake = FakeAsyncClient(
            response=FakeResponse(payload={"choices": [{"message": {"content": ""}}]})
        )
        with patch.object(ai.httpx, "AsyncClient", return_value=fake):
            with self.assertRaisesRegex(AIError, "empty reply"):
                await self.make_client().reply("Hi")


class UserTrackingTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_and_group_messages_record_username(self) -> None:
        access = make_access()

        class TrackingUpdate:
            def __init__(
                self,
                username: str,
                chat_type: str,
                user_id: int = 200,
            ) -> None:
                self.effective_user = SimpleNamespace(id=user_id, username=username)
                self.effective_message = SimpleNamespace(
                    chat=SimpleNamespace(type=chat_type)
                )

        await track_user(
            TrackingUpdate("alice_1", "private"), make_context(access=access)
        )
        self.assertEqual(access.find_private_user_id("alice_1"), 200)

        await track_user(
            TrackingUpdate("bob_1", "supergroup", user_id=300),
            make_context(access=access),
        )
        self.assertIsNone(access.find_private_user_id("bob_1"))

    async def test_users_without_username_are_ignored(self) -> None:
        access = make_access()
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=200, username=None),
            effective_message=SimpleNamespace(chat=SimpleNamespace(type="private")),
        )
        await track_user(update, make_context(access=access))  # type: ignore[arg-type]
        self.assertIsNone(access.find_private_user_id(""))


class DeletionSchedulerTests(unittest.IsolatedAsyncioTestCase):
    async def test_scheduled_deletion_removes_message_and_record(self) -> None:
        access = make_access()
        bot = FakeBot()
        access.add_deletion(chat_id=200, message_id=77, delete_at=1000.0)
        scheduler = DeletionScheduler(bot, access)
        scheduler.schedule(chat_id=200, message_id=77, delay=0.01)
        await asyncio.sleep(0.08)
        self.assertEqual(bot.deleted_messages, [(200, 77)])
        self.assertEqual(access.pending_deletions(), [])

    async def test_failed_deletion_still_clears_record(self) -> None:
        access = make_access()

        class FailingBot(FakeBot):
            async def delete_message(self, chat_id: int, message_id: int) -> bool:
                raise TelegramError("message to delete not found")

        access.add_deletion(chat_id=200, message_id=78, delete_at=1000.0)
        scheduler = DeletionScheduler(FailingBot(), access)
        scheduler.schedule(chat_id=200, message_id=78, delay=0.01)
        await asyncio.sleep(0.08)
        self.assertEqual(access.pending_deletions(), [])

    async def test_shutdown_cancels_tasks_and_keeps_record(self) -> None:
        access = make_access()
        bot = FakeBot()
        access.add_deletion(chat_id=200, message_id=79, delete_at=1600.0)
        scheduler = DeletionScheduler(bot, access)
        scheduler.schedule(chat_id=200, message_id=79, delay=600.0)
        await asyncio.sleep(0.01)
        await scheduler.shutdown()
        self.assertEqual(bot.deleted_messages, [])
        self.assertEqual(len(access.pending_deletions()), 1)

    async def test_restore_schedules_pending_deletions(self) -> None:
        access = make_access()
        access.add_deletion(chat_id=200, message_id=80, delete_at=1600.0)
        access.add_deletion(chat_id=300, message_id=81, delete_at=900.0)
        scheduler = FakeScheduler()
        application = SimpleNamespace(
            bot_data={"access": access, "deletion_scheduler": scheduler}
        )
        await restore_scheduled_deletions(application)  # type: ignore[arg-type]
        self.assertEqual(
            scheduler.scheduled, [(200, 80, 600.0), (300, 81, 0.0)]
        )


class SpeechUtilityTests(unittest.TestCase):
    def test_has_khmer_text(self) -> None:
        self.assertTrue(has_khmer_text("សូមស្វាគមន៍"))
        self.assertTrue(has_khmer_text("Hello សូម"))
        self.assertFalse(has_khmer_text("Hello there"))

    def test_parse_google_response_picks_best_alternative(self) -> None:
        body = (
            '{"result":[]}\n'
            '{"result":[{"alternative":['
            '{"transcript":"hello world","confidence":0.91},'
            '{"transcript":"hello word","confidence":0.40}'
            '],"final":true}],"result_index":0}\n'
        )
        self.assertEqual(parse_google_response(body), ("hello world", 0.91))

    def test_parse_google_response_defaults_missing_confidence(self) -> None:
        body = (
            '{"result":[{"alternative":[{"transcript":"just text"}],'
            '"final":true}],"result_index":0}'
        )
        result = parse_google_response(body)
        assert result is not None
        self.assertEqual(result[0], "just text")
        self.assertEqual(result[1], 0.5)

    def test_parse_google_response_handles_empty_and_invalid(self) -> None:
        self.assertIsNone(parse_google_response(""))
        self.assertIsNone(parse_google_response('{"result":[]}'))
        self.assertIsNone(parse_google_response("not json"))
        self.assertIsNone(parse_google_response('{"result":[{"alternative":[]}]}'))

    def test_select_transcript_prefers_khmer_script(self) -> None:
        result = select_transcript(
            {
                "km-KH": ("សូមស្វាគមន៍", 0.8),
                "en-US": ("some english", 0.95),
            }
        )
        assert result is not None
        self.assertEqual(result.language, "Khmer")
        self.assertEqual(result.language_code, "km-KH")
        self.assertEqual(result.text, "សូមស្វាគមន៍")

    def test_select_transcript_prefers_english_when_no_khmer_script(self) -> None:
        result = select_transcript(
            {
                "km-KH": ("hello how are you", 0.97),
                "en-US": ("hello how are you today", 0.93),
            }
        )
        assert result is not None
        self.assertEqual(result.language, "English")
        self.assertEqual(result.language_code, "en-US")
        self.assertEqual(result.text, "hello how are you today")

    def test_select_transcript_fallbacks_and_empty(self) -> None:
        khmer_only = select_transcript({"km-KH": ("hello", 0.8)})
        assert khmer_only is not None
        self.assertEqual(khmer_only.text, "hello")
        self.assertIsNone(select_transcript({}))
        self.assertIsNone(select_transcript({"km-KH": ("", 0.0)}))

    def test_convert_to_flac_produces_flac(self) -> None:
        import io
        import wave

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\x00\x00" * 1600)
        flac = convert_to_flac(buffer.getvalue(), find_ffmpeg())
        self.assertTrue(flac.startswith(b"fLaC"))
        self.assertGreater(len(flac), 1000)

    def test_convert_to_flac_rejects_empty_and_invalid_audio(self) -> None:
        ffmpeg = find_ffmpeg()
        with self.assertRaisesRegex(SpeechError, "Empty audio"):
            convert_to_flac(b"", ffmpeg)
        with self.assertRaises(SpeechError):
            convert_to_flac(b"not audio at all", ffmpeg)


class FakeSpeechResponse:
    def __init__(self, status_code: int = 200, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


class FakeSpeechAsyncClient:
    def __init__(
        self,
        responses: dict[str, FakeSpeechResponse] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.responses = responses or {}
        self.error = error
        self.post_calls: list[tuple[str, dict[str, object]]] = []

    async def __aenter__(self) -> "FakeSpeechAsyncClient":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def post(self, url: str, **kwargs: object) -> FakeSpeechResponse:
        self.post_calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        language = None
        for pair in url.split("?", 1)[1].split("&"):
            key, _, value = pair.partition("=")
            if key == "lang":
                language = value
        return self.responses.get(
            language or "", FakeSpeechResponse(status_code=500, text="")
        )


def google_body(transcript: str, confidence: float = 0.9) -> str:
    return (
        '{"result":[]}\n'
        '{"result":[{"alternative":[{"transcript":"'
        + transcript
        + '","confidence":'
        + str(confidence)
        + '}],"final":true}],"result_index":0}\n'
    )


class GoogleSpeechRecognizerTests(unittest.IsolatedAsyncioTestCase):
    def make_recognizer(self) -> GoogleSpeechRecognizer:
        return GoogleSpeechRecognizer(api_key="test-key", ffmpeg_path="ffmpeg")

    async def test_transcribe_khmer_audio(self) -> None:
        fake = FakeSpeechAsyncClient(
            {
                "km-KH": FakeSpeechResponse(
                    text=google_body("សូមស្វាគមន៍", 0.9)
                ),
                "en-US": FakeSpeechResponse(text=google_body("Sonia solo", 0.1)),
            }
        )
        with patch.object(
            speech, "convert_to_flac", return_value=b"flac-bytes"
        ) as convert, patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            result = await self.make_recognizer().transcribe(b"ogg-bytes")

        self.assertEqual(result.language, "Khmer")
        self.assertEqual(result.text, "សូមស្វាគមន៍")
        convert.assert_called_once_with(b"ogg-bytes", "ffmpeg")
        self.assertEqual(len(fake.post_calls), 2)
        for url, kwargs in fake.post_calls:
            self.assertIn("lang=", url)
            self.assertIn("key=test-key", url)
            self.assertEqual(
                kwargs["headers"], {"Content-Type": "audio/x-flac; rate=16000"}
            )
            self.assertEqual(kwargs["content"], b"flac-bytes")

    async def test_transcribe_english_audio(self) -> None:
        fake = FakeSpeechAsyncClient(
            {
                "km-KH": FakeSpeechResponse(
                    text=google_body("hello how are you", 0.97)
                ),
                "en-US": FakeSpeechResponse(
                    text=google_body("hello how are you today", 0.93)
                ),
            }
        )
        with patch.object(speech, "convert_to_flac", return_value=b"flac"), patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            result = await self.make_recognizer().transcribe(b"ogg")
        self.assertEqual(result.language, "English")
        self.assertEqual(result.text, "hello how are you today")

    async def test_one_language_failure_still_returns_other(self) -> None:
        fake = FakeSpeechAsyncClient(
            {
                "km-KH": FakeSpeechResponse(status_code=500, text="error"),
                "en-US": FakeSpeechResponse(text=google_body("hello world", 0.9)),
            }
        )
        with patch.object(speech, "convert_to_flac", return_value=b"flac"), patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            result = await self.make_recognizer().transcribe(b"ogg")
        self.assertEqual(result.text, "hello world")

    async def test_all_requests_failing_raises_speech_error(self) -> None:
        fake = FakeSpeechAsyncClient(
            {
                "km-KH": FakeSpeechResponse(status_code=503, text=""),
                "en-US": FakeSpeechResponse(status_code=503, text=""),
            }
        )
        with patch.object(speech, "convert_to_flac", return_value=b"flac"), patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            with self.assertRaisesRegex(SpeechError, "HTTP 503"):
                await self.make_recognizer().transcribe(b"ogg")

    async def test_no_speech_recognized_raises_speech_error(self) -> None:
        fake = FakeSpeechAsyncClient(
            {
                "km-KH": FakeSpeechResponse(text='{"result":[]}'),
                "en-US": FakeSpeechResponse(text='{"result":[]}'),
            }
        )
        with patch.object(speech, "convert_to_flac", return_value=b"flac"), patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            with self.assertRaisesRegex(SpeechError, "Could not understand"):
                await self.make_recognizer().transcribe(b"ogg")

    async def test_network_error_raises_speech_error(self) -> None:
        fake = FakeSpeechAsyncClient(error=httpx.ConnectError("boom"))
        with patch.object(speech, "convert_to_flac", return_value=b"flac"), patch.object(
            speech.httpx, "AsyncClient", return_value=fake
        ):
            with self.assertRaisesRegex(SpeechError, "request failed"):
                await self.make_recognizer().transcribe(b"ogg")

    async def test_empty_audio_raises_without_conversion(self) -> None:
        with patch.object(speech, "convert_to_flac") as convert:
            with self.assertRaisesRegex(SpeechError, "Empty audio"):
                await self.make_recognizer().transcribe(b"")
        convert.assert_not_called()


class VoiceHandlerTests(unittest.IsolatedAsyncioTestCase):
    def make_voice_access(self) -> AccessControl:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        access.grant_ai_username("alice_1", days=10, granted_by=ADMIN_ID)
        return access

    def make_voice_message(self, **kwargs: object) -> FakeMessage:
        return FakeMessage(voice=SimpleNamespace(file_id="voice-1"), **kwargs)

    def make_voice_bot(self, bot: FakeBot) -> FakeBot:
        bot.files["voice-1"] = b"ogg-audio"
        return bot

    async def test_private_voice_gets_transcript_and_ai_reply(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        transcript = Transcript(
            text="សូមស្វាគមន៍", language="Khmer", language_code="km-KH", confidence=0.9
        )
        speech_service = FakeSpeech(transcript)
        ai_client = FakeAI(reply_text="សូមស្វាគមន៍ដែរ")
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=access,
                speech=speech_service,
            ),
        )
        self.assertEqual(bot.file_requests, ["voice-1"])
        self.assertEqual(speech_service.audio_calls, [b"ogg-audio"])
        self.assertEqual(
            message.text_replies,
            [
                VOICE_HEARD_TEXT.format(language="Khmer", text="សូមស្វាគមន៍"),
                WAITING_REPLY_TEXT,
            ],
        )
        waiting = message.reply_objects[-1]
        self.assertEqual(waiting.text, "សូមស្វាគមន៍ដែរ")
        self.assertEqual(waiting.edits, ["សូមស្វាគមន៍ដែរ"])
        self.assertEqual(ai_client.prompts, ["សូមស្វាគមន៍"])
        self.assertTrue(bot.chat_actions)
        self.assertTrue(all(action == (42, "typing") for action in bot.chat_actions))
        self.assertGreaterEqual(len(bot.chat_actions), 2)

    async def test_english_voice_transcript_is_sent_to_ai(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        transcript = Transcript(
            text="Hello how are you today",
            language="English",
            language_code="en-US",
            confidence=0.9,
        )
        ai_client = FakeAI(reply_text="I am fine")
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=access,
                speech=FakeSpeech(transcript),
            ),
        )
        self.assertEqual(
            message.text_replies[0],
            VOICE_HEARD_TEXT.format(
                language="English", text="Hello how are you today"
            ),
        )
        self.assertEqual(message.reply_objects[-1].edits, ["I am fine"])
        self.assertEqual(ai_client.prompts, ["Hello how are you today"])

    async def test_unauthorized_private_voice_asks_for_access(self) -> None:
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=300, username="bob_1"),
            make_context(bot=bot, speech=FakeSpeech()),
        )
        self.assertEqual(message.html_replies, [ACCESS_REQUIRED_TEXT])
        self.assertEqual(bot.file_requests, [])

    async def test_allowed_user_without_ai_cannot_use_voice(self) -> None:
        access = make_access()
        result = access.allow_username("alice_1", created_by=ADMIN_ID)
        assert result.access_id is not None
        access.redeem(result.access_id.code, user_id=200, username="alice_1")
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(bot=bot, access=access, speech=FakeSpeech()),
        )
        self.assertEqual(message.text_replies, [AI_NOT_ENABLED_TEXT])
        self.assertEqual(bot.file_requests, [])

    async def test_voice_not_configured(self) -> None:
        access = self.make_voice_access()
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(ai_client=FakeAI(), access=access, speech=None),
        )
        self.assertEqual(message.text_replies, [VOICE_NOT_CONFIGURED_TEXT])

    async def test_voice_ai_client_missing(self) -> None:
        access = self.make_voice_access()
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(ai_client=None, access=access, speech=FakeSpeech()),
        )
        self.assertEqual(message.text_replies, [AI_NOT_CONFIGURED_TEXT])

    async def test_group_voice_without_mention_is_ignored(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message(chat_type="group")
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=FakeAI(), bot=bot, access=access, speech=FakeSpeech()
            ),
        )
        self.assertEqual(message.text_replies, [])
        self.assertEqual(bot.file_requests, [])

    async def test_group_voice_reply_to_bot_is_processed(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        reply = SimpleNamespace(from_user=SimpleNamespace(id=999))
        message = self.make_voice_message(
            chat_type="group", reply_to_message=reply
        )
        ai_client = FakeAI(reply_text="Answer")
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(ai_client.prompts, ["Hello there"])
        self.assertEqual(message.reply_objects[-1].edits, ["Answer"])

    async def test_group_voice_caption_mention_is_processed(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message(
            chat_type="group", caption="@store2234_bot please listen"
        )
        ai_client = FakeAI(reply_text="Answer")
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(ai_client.prompts, ["Hello there"])

    async def test_transcription_error_replies_friendly_message(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        ai_client = FakeAI()
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=access,
                speech=FakeSpeech(error=SpeechError("nope")),
            ),
        )
        self.assertEqual(message.text_replies, [VOICE_ERROR_TEXT])
        self.assertEqual(ai_client.prompts, [])

    async def test_download_error_replies_friendly_message(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        bot.fail_get_file = True
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=FakeAI(),
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(message.text_replies, [VOICE_ERROR_TEXT])

    async def test_ai_error_after_transcript(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=FakeAI(error=AIError("boom")),
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(
            message.text_replies,
            [
                VOICE_HEARD_TEXT.format(language="English", text="Hello there"),
                WAITING_REPLY_TEXT,
            ],
        )
        self.assertEqual(message.reply_objects[-1].edits, [AI_ERROR_TEXT])

    async def test_admin_can_use_voice_without_ai_grant(self) -> None:
        bot = self.make_voice_bot(FakeBot())
        ai_client = FakeAI(reply_text="Admin answer")
        message = self.make_voice_message()
        await voice_chat(
            make_update(message),
            make_context(
                ai_client=ai_client,
                bot=bot,
                access=make_access(),
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(message.text_replies, [
            VOICE_HEARD_TEXT.format(language="English", text="Hello there"),
            WAITING_REPLY_TEXT,
        ])
        self.assertEqual(message.reply_objects[-1].edits, ["Admin answer"])

    async def test_voice_waiting_message_edited_with_long_answer(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=FakeAI(reply_text="a" * 4500),
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        waiting = message.reply_objects[-1]
        self.assertEqual(waiting.edits, ["a" * 4000])
        self.assertEqual(bot.sent_messages, [(42, "a" * 500)])

    async def test_voice_waiting_message_sent_before_ai_reply(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        order: list[str] = []

        class RecordingAI:
            async def reply(self, text: str) -> str:
                awaiting = message.reply_objects[-1]
                order.append(f"ai-called-after:{awaiting.text}")
                return "Final answer"

        message = self.make_voice_message()
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=RecordingAI(),
                bot=bot,
                access=access,
                speech=FakeSpeech(),
            ),
        )
        self.assertEqual(order, [f"ai-called-after:{WAITING_REPLY_TEXT}"])
        self.assertEqual(message.reply_objects[-1].text, "Final answer")

    async def test_voice_typing_action_repeats_while_waiting(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        message = self.make_voice_message()

        class SlowAI:
            async def reply(self, text: str) -> str:
                await asyncio.sleep(0.06)
                return "Slow answer"

        with patch("bot.TYPING_INTERVAL_SECONDS", 0.01):
            await voice_chat(
                make_update(message, user_id=200, username="alice_1"),
                make_context(
                    ai_client=SlowAI(),
                    bot=bot,
                    access=access,
                    speech=FakeSpeech(),
                ),
            )
        self.assertGreaterEqual(len(bot.chat_actions), 3)
        self.assertEqual(message.reply_objects[-1].text, "Slow answer")

    async def test_invalid_audio_in_real_speech_returns_error(self) -> None:
        access = self.make_voice_access()
        bot = self.make_voice_bot(FakeBot())
        bot.files["voice-1"] = b"not audio"
        message = self.make_voice_message()
        recognizer = GoogleSpeechRecognizer(api_key="test", ffmpeg_path=find_ffmpeg())
        await voice_chat(
            make_update(message, user_id=200, username="alice_1"),
            make_context(
                ai_client=FakeAI(),
                bot=bot,
                access=access,
                speech=recognizer,
            ),
        )
        self.assertEqual(message.text_replies, [VOICE_ERROR_TEXT])


class TypingIndicatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_first_action_immediately(self) -> None:
        bot = FakeBot()
        async with TypingIndicator(bot, 42, interval=60.0):
            self.assertEqual(bot.chat_actions, [(42, "typing")])
        self.assertEqual(bot.chat_actions, [(42, "typing")])

    async def test_repeats_action_until_exit(self) -> None:
        bot = FakeBot()
        async with TypingIndicator(bot, 42, interval=0.01):
            await asyncio.sleep(0.045)
        self.assertGreaterEqual(len(bot.chat_actions), 3)
        self.assertTrue(
            all(action == (42, "typing") for action in bot.chat_actions)
        )
        count_after_exit = len(bot.chat_actions)
        await asyncio.sleep(0.03)
        self.assertEqual(len(bot.chat_actions), count_after_exit)

    async def test_errors_are_ignored(self) -> None:
        class FailingBot(FakeBot):
            async def send_chat_action(self, chat_id: int, action: str) -> None:
                raise TelegramError("Too Many Requests")

        bot = FailingBot()
        async with TypingIndicator(bot, 42, interval=0.01):
            await asyncio.sleep(0.03)


class DeliverTextTests(unittest.IsolatedAsyncioTestCase):
    async def test_edits_waiting_message_with_first_chunk(self) -> None:
        message = FakeMessage()
        waiting = FakeSentMessage(1, WAITING_REPLY_TEXT)
        bot = FakeBot()
        await deliver_text(
            message, make_context(bot=bot), "a" * 4500, waiting=waiting
        )
        self.assertEqual(waiting.edits, ["a" * 4000])
        self.assertEqual(bot.sent_messages, [(42, "a" * 500)])

    async def test_falls_back_to_reply_when_edit_fails(self) -> None:
        class EditFailingMessage:
            async def edit_text(self, text: str, **kwargs: object) -> None:
                raise TelegramError("message to edit not found")

        message = FakeMessage()
        await deliver_text(
            message,
            make_context(),
            "Answer",
            waiting=EditFailingMessage(),  # type: ignore[arg-type]
        )
        self.assertEqual(message.text_replies, ["Answer"])

    async def test_empty_text_deletes_waiting_message(self) -> None:
        message = FakeMessage()
        waiting = FakeSentMessage(1, WAITING_REPLY_TEXT)
        await deliver_text(message, make_context(), "   ", waiting=waiting)
        self.assertTrue(waiting.deleted)
        self.assertEqual(message.text_replies, [])


class ApplicationTests(unittest.TestCase):
    def test_build_application_registers_handlers_and_services(self) -> None:
        ai_client = FakeAI()
        access = make_access()
        speech_recognizer = FakeSpeech()
        application = build_application(
            "123456:TEST", ai_client, access, speech_recognizer
        )
        self.assertEqual(len(application.handlers[0]), 13)
        self.assertEqual(len(application.handlers[-1]), 1)
        self.assertIs(application.bot_data["ai_client"], ai_client)
        self.assertIs(application.bot_data["access"], access)
        self.assertIs(application.bot_data["speech"], speech_recognizer)
        self.assertIsInstance(
            application.bot_data["deletion_scheduler"], DeletionScheduler
        )


if __name__ == "__main__":
    unittest.main()
