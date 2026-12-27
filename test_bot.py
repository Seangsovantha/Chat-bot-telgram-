import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

import ai
from ai import AIConfig, AIError, DeepSeekClient
from bot import (
    AI_ERROR_TEXT,
    AI_NOT_CONFIGURED_TEXT,
    ECHO_USAGE_TEXT,
    ai_chat,
    build_application,
    echo,
    get_token,
    has_bot_mention,
    help_command,
    ping,
    split_message,
    start,
    strip_bot_mention,
    unknown_command,
)


class FakeBot:
    def __init__(self, username: str = "store2234_bot", bot_id: int = 999) -> None:
        self.username = username
        self.id = bot_id
        self.chat_actions: list[tuple[int, str]] = []
        self.sent_messages: list[tuple[int, str]] = []

    async def send_chat_action(self, chat_id: int, action: str) -> None:
        self.chat_actions.append((chat_id, action))

    async def send_message(self, chat_id: int, text: str) -> None:
        self.sent_messages.append((chat_id, text))


class FakeMessage:
    def __init__(
        self,
        text: str | None = None,
        chat_type: str = "private",
        reply_to_message: object | None = None,
        chat_id: int = 42,
    ) -> None:
        self.text = text
        self.chat_id = chat_id
        self.chat = SimpleNamespace(type=chat_type, id=chat_id)
        self.reply_to_message = reply_to_message
        self.text_replies: list[str] = []
        self.html_replies: list[str] = []

    async def reply_text(self, text: str, **kwargs: object) -> None:
        self.text_replies.append(text)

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


def make_update(message: FakeMessage, first_name: str = "Sokha") -> SimpleNamespace:
    return SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(first_name=first_name),
    )


def make_context(
    ai_client: object | None = None, bot: FakeBot | None = None
) -> SimpleNamespace:
    return SimpleNamespace(
        bot=bot or FakeBot(),
        bot_data={"ai_client": ai_client},
        args=None,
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
        context = SimpleNamespace(args=["hello", "world"])
        await echo(make_update(message), context)
        self.assertEqual(message.text_replies, ["hello world"])

    async def test_echo_without_text_shows_usage(self) -> None:
        message = FakeMessage()
        await echo(make_update(message), SimpleNamespace(args=None))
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


class ApplicationTests(unittest.TestCase):
    def test_build_application_registers_handlers_and_ai_client(self) -> None:
        ai_client = FakeAI()
        application = build_application("123456:TEST", ai_client)
        self.assertEqual(len(application.handlers[0]), 6)
        self.assertIs(application.bot_data["ai_client"], ai_client)


if __name__ == "__main__":
    unittest.main()
