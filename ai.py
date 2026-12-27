"""DeepSeek AI client used to answer Telegram messages."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-pro"
DEFAULT_TIMEOUT = 120.0

SYSTEM_PROMPT = (
    "You are a friendly assistant chatting on Telegram. "
    "Reply in the same language the user writes in. "
    "Keep answers concise and easy to read on a phone. "
    "Use plain text only: no markdown, no code fences and no tables."
)


class AIError(RuntimeError):
    """Raised when the AI service cannot produce a reply."""


@dataclass(frozen=True)
class AIConfig:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL

    @classmethod
    def from_env(cls) -> AIConfig | None:
        api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            return None
        model = os.getenv("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL
        base_url = (
            os.getenv("DEEPSEEK_BASE_URL", "").strip() or DEFAULT_BASE_URL
        ).rstrip("/")
        return cls(api_key=api_key, model=model, base_url=base_url)


class DeepSeekClient:
    """Minimal async client for the OpenAI-compatible DeepSeek chat API."""

    def __init__(
        self,
        config: AIConfig,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        system_prompt: str = SYSTEM_PROMPT,
    ) -> None:
        self._config = config
        self._timeout = timeout
        self._system_prompt = system_prompt

    async def reply(self, text: str) -> str:
        payload = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": self._system_prompt},
                {"role": "user", "content": text},
            ],
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {self._config.api_key}"}

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    f"{self._config.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise AIError(f"AI request failed: {exc}") from exc

        if response.status_code != 200:
            logger.error(
                "DeepSeek API returned %s: %s",
                response.status_code,
                response.text[:500],
            )
            raise AIError(f"AI service returned HTTP {response.status_code}")

        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIError("Unexpected AI response format") from exc

        content = (content or "").strip()
        if not content:
            raise AIError("AI returned an empty reply")
        return content
