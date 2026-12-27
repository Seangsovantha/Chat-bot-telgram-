"""Voice transcription for Telegram voice messages (Khmer and English)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import tempfile
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

GOOGLE_SPEECH_ENDPOINT = "https://www.google.com/speech-api/v2/recognize"
DEFAULT_GOOGLE_KEY = "AIzaSyBOti4mM-6x9WDnZIjIeyEU21OpBXqWBgw"
FLAC_SAMPLE_RATE = 16000
CONVERT_TIMEOUT_SECONDS = 60.0

KHMER_LANGUAGE = ("km-KH", "Khmer")
ENGLISH_LANGUAGE = ("en-US", "English")
DEFAULT_LANGUAGES = (KHMER_LANGUAGE, ENGLISH_LANGUAGE)


class SpeechError(RuntimeError):
    """Raised when a voice message cannot be converted or understood."""


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str
    language_code: str
    confidence: float


def has_khmer_text(text: str) -> bool:
    return any("\u1780" <= char <= "\u17ff" for char in text)


def find_ffmpeg() -> str:
    override = os.getenv("FFMPEG_BINARY", "").strip()
    if override:
        path = Path(override)
        if not path.is_file():
            raise SpeechError(f"FFMPEG_BINARY does not exist: {override}")
        return str(path)
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on local install
        raise SpeechError(f"ffmpeg is not available: {exc}") from exc


def convert_to_flac(audio: bytes, ffmpeg_path: str) -> bytes:
    """Convert Telegram voice audio (OGG/Opus) to 16 kHz mono FLAC."""
    if not audio:
        raise SpeechError("Empty audio data")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory(prefix="tgvoice-") as temp_dir:
        source = Path(temp_dir) / "voice.ogg"
        target = Path(temp_dir) / "voice.flac"
        source.write_bytes(audio)
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-vn",
            "-ar",
            str(FLAC_SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "flac",
            str(target),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=CONVERT_TIMEOUT_SECONDS,
                creationflags=creationflags,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SpeechError(f"Audio conversion failed: {exc}") from exc
        if result.returncode != 0 or not target.exists():
            detail = (result.stderr or "").strip()[:300]
            raise SpeechError(f"Audio conversion failed: {detail or 'ffmpeg error'}")
        return target.read_bytes()


def parse_google_response(body: str) -> tuple[str, float] | None:
    """Parse Google's newline-delimited JSON response into (text, confidence)."""
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        results = payload.get("result")
        if not isinstance(results, list) or not results:
            continue
        first = results[0]
        if not isinstance(first, dict):
            continue
        alternatives = first.get("alternative")
        if not isinstance(alternatives, list):
            continue
        best_text = ""
        best_confidence = -1.0
        for alternative in alternatives:
            if not isinstance(alternative, dict):
                continue
            text = str(alternative.get("transcript", "")).strip()
            if not text:
                continue
            raw_confidence = alternative.get("confidence", 0.5)
            confidence = (
                float(raw_confidence)
                if isinstance(raw_confidence, (int, float))
                else 0.5
            )
            if confidence > best_confidence:
                best_text, best_confidence = text, confidence
        if best_text:
            return best_text, max(best_confidence, 0.0)
    return None


def select_transcript(results: Mapping[str, tuple[str, float]]) -> Transcript | None:
    """Choose the Khmer or English transcript for the recognized audio."""
    khmer = results.get(KHMER_LANGUAGE[0])
    english = results.get(ENGLISH_LANGUAGE[0])
    if khmer is not None and not khmer[0].strip():
        khmer = None
    if english is not None and not english[0].strip():
        english = None

    if khmer and has_khmer_text(khmer[0]):
        return Transcript(
            text=khmer[0],
            language=KHMER_LANGUAGE[1],
            language_code=KHMER_LANGUAGE[0],
            confidence=khmer[1],
        )
    if english:
        return Transcript(
            text=english[0],
            language=ENGLISH_LANGUAGE[1],
            language_code=ENGLISH_LANGUAGE[0],
            confidence=english[1],
        )
    if khmer:
        return Transcript(
            text=khmer[0],
            language=KHMER_LANGUAGE[1],
            language_code=KHMER_LANGUAGE[0],
            confidence=khmer[1],
        )
    candidates = [
        (code, text, confidence)
        for code, (text, confidence) in results.items()
        if text
    ]
    if not candidates:
        return None
    code, text, confidence = max(candidates, key=lambda item: item[2])
    return Transcript(
        text=text, language=code, language_code=code, confidence=confidence
    )


class GoogleSpeechRecognizer:
    """Transcribes voice messages in Khmer and English using Google Speech."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        endpoint: str = GOOGLE_SPEECH_ENDPOINT,
        timeout: float = 60.0,
        ffmpeg_path: str | None = None,
        languages: tuple[tuple[str, str], ...] = DEFAULT_LANGUAGES,
    ) -> None:
        self._api_key = (
            (api_key or "").strip()
            or os.getenv("GOOGLE_SPEECH_API_KEY", "").strip()
            or DEFAULT_GOOGLE_KEY
        )
        self._endpoint = endpoint
        self._timeout = timeout
        self._ffmpeg_path = ffmpeg_path or find_ffmpeg()
        self._languages = languages

    async def transcribe(self, audio: bytes) -> Transcript:
        if not audio:
            raise SpeechError("Empty audio data")
        flac = await asyncio.to_thread(convert_to_flac, audio, self._ffmpeg_path)

        results: dict[str, tuple[str, float]] = {}
        errors: list[str] = []
        for code, _ in self._languages:
            try:
                outcome = await self._recognize(flac, code)
            except SpeechError as exc:
                logger.warning("Speech recognition failed for %s: %s", code, exc)
                errors.append(str(exc))
                continue
            if outcome is not None:
                results[code] = outcome

        transcript = select_transcript(results)
        if transcript is None:
            if errors and not results:
                raise SpeechError("; ".join(errors))
            raise SpeechError("Could not understand the voice message")
        return transcript

    async def _recognize(
        self, flac: bytes, language_code: str
    ) -> tuple[str, float] | None:
        query = urllib.parse.urlencode(
            {
                "client": "chromium",
                "lang": language_code,
                "key": self._api_key,
                "pFilter": "0",
            }
        )
        url = f"{self._endpoint}?{query}"
        headers = {"Content-Type": f"audio/x-flac; rate={FLAC_SAMPLE_RATE}"}
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, headers=headers, content=flac)
        except httpx.HTTPError as exc:
            raise SpeechError(f"Speech recognition request failed: {exc}") from exc
        if response.status_code != 200:
            raise SpeechError(
                f"Speech recognition returned HTTP {response.status_code}"
            )
        return parse_google_response(response.text)
