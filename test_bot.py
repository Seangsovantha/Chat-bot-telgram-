import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import (
    ECHO_USAGE_TEXT,
    build_application,
    echo,
    echo_plain_text,
    get_token,
    help_command,
    ping,
    start,
    unknown_command,
)


class FakeMessage:
    def __init__(self, text: str | None = None) -> None:
        self.text = text
        self.text_replies: list[str] = []
        self.html_replies: list[str] = []

    async def reply_text(self, text: str, **kwargs: object) -> None:
        self.text_replies.append(text)

    async def reply_html(self, text: str, **kwargs: object) -> None:
        self.html_replies.append(text)


def make_update(message: FakeMessage, first_name: str = "Sokha") -> SimpleNamespace:
    return SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(first_name=first_name),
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
        await ping(make_update(message), SimpleNamespace())
        self.assertEqual(message.text_replies, ["Pong!"])

    async def test_start_escapes_html_in_user_name(self) -> None:
        message = FakeMessage()
        await start(make_update(message, "<Sokha & Co>"), SimpleNamespace())
        self.assertEqual(len(message.html_replies), 1)
        self.assertIn("Hello, &lt;Sokha &amp; Co&gt;!", message.html_replies[0])
        self.assertNotIn("<Sokha", message.html_replies[0])

    async def test_help_lists_commands(self) -> None:
        message = FakeMessage()
        await help_command(make_update(message), SimpleNamespace())
        self.assertEqual(len(message.html_replies), 1)
        for command in ("/start", "/help", "/ping", "/echo"):
            self.assertIn(command, message.html_replies[0])

    async def test_echo_joins_words(self) -> None:
        message = FakeMessage()
        context = SimpleNamespace(args=["hello", "world"])
        await echo(make_update(message), context)
        self.assertEqual(message.text_replies, ["hello world"])

    async def test_echo_without_text_shows_usage(self) -> None:
        message = FakeMessage()
        await echo(make_update(message), SimpleNamespace(args=None))
        self.assertEqual(message.text_replies, [ECHO_USAGE_TEXT])

    async def test_plain_text_is_echoed_unchanged(self) -> None:
        message = FakeMessage(text="  Hello <b>world</b>!  ")
        await echo_plain_text(make_update(message), SimpleNamespace())
        self.assertEqual(message.text_replies, ["  Hello <b>world</b>!  "])

    async def test_unknown_command_points_to_help(self) -> None:
        message = FakeMessage(text="/unknown")
        await unknown_command(make_update(message), SimpleNamespace())
        self.assertEqual(len(message.text_replies), 1)
        self.assertIn("/help", message.text_replies[0])


class ApplicationTests(unittest.TestCase):
    def test_build_application_registers_handlers(self) -> None:
        application = build_application("123456:TEST")
        self.assertEqual(len(application.handlers[0]), 6)


if __name__ == "__main__":
    unittest.main()
