"""Private access control for the Telegram bot."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

DEFAULT_ACCESS_FILE = Path(__file__).resolve().with_name("data") / "access.json"

ACCESS_ID_TTL_SECONDS = 600.0
ACCESS_ID_LENGTH = 8
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_ALLOW_DAYS = 3650
SECONDS_PER_DAY = 86400.0

_USERNAME_RE = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9_]{5,32}$")
_NON_CODE_RE = re.compile(r"[^A-Z0-9]")

AllowStatus = Literal["created", "already_allowed", "admin_account"]
RedeemStatus = Literal["ok", "invalid", "expired", "wrong_user"]
AiGrantStatus = Literal["enabled", "not_allowed", "admin_account"]


def normalize_username(value: str) -> str:
    return value.strip().lstrip("@").strip().lower()


def normalize_code(value: str) -> str:
    return _NON_CODE_RE.sub("", value.upper())


def is_valid_username(value: str) -> bool:
    return _USERNAME_RE.fullmatch(normalize_username(value)) is not None


@dataclass(frozen=True)
class AccessId:
    code: str
    username: str
    expires_at: float
    days: int | None = None

    @property
    def display_code(self) -> str:
        return f"{self.code[:4]}-{self.code[4:]}"


@dataclass(frozen=True)
class AllowResult:
    status: AllowStatus
    username: str
    access_id: AccessId | None = None


@dataclass(frozen=True)
class RedeemResult:
    status: RedeemStatus
    username: str | None = None


@dataclass(frozen=True)
class DeletionJob:
    chat_id: int
    message_id: int
    delete_at: float


@dataclass(frozen=True)
class AllowedUser:
    user_id: int
    username: str
    allowed_at: float | None = None
    expires_at: float | None = None
    ai_expires_at: float | None = None


@dataclass(frozen=True)
class AiGrantResult:
    status: AiGrantStatus
    username: str
    days: int | None = None
    expires_at: float | None = None


def _clean_entries(value: object) -> dict[str, dict[str, object]]:
    if not isinstance(value, dict):
        return {}
    entries: dict[str, dict[str, object]] = {}
    for key, entry in value.items():
        if isinstance(key, str) and isinstance(entry, dict):
            entries[key] = {str(item_key): item_value for item_key, item_value in entry.items()}
    return entries


class AccessControl:
    """Stores allowed users, one-time access IDs and the single admin ID."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        admin_id: int | None = None,
        admin_username: str | None = None,
        ttl_seconds: float = ACCESS_ID_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._admin_username = normalize_username(admin_username or "") or None

        stored = self._load()
        stored_admin = stored[0]
        self._users = stored[1]
        self._allowed = stored[2]
        self._pending = stored[3]
        self._deletions = stored[4]
        self._ai_allowed = stored[5]
        self._admin_id = admin_id if admin_id is not None else stored_admin
        if self._admin_id is not None and stored_admin != self._admin_id:
            self._save()
        if self._purge_expired(self._clock()):
            self._save()

    def now(self) -> float:
        return self._clock()

    @classmethod
    def from_env(cls, path: Path | None = None) -> AccessControl:
        raw_admin_id = os.getenv("ADMIN_ID", "").strip()
        admin_id: int | None = None
        if raw_admin_id:
            try:
                admin_id = int(raw_admin_id)
            except ValueError:
                logger.warning("ADMIN_ID must be a numeric Telegram user ID; ignoring it.")

        admin_username = os.getenv("ADMIN_USERNAME", "").strip() or None
        resolved_path = Path(path) if path is not None else DEFAULT_ACCESS_FILE
        return cls(
            resolved_path,
            admin_id=admin_id,
            admin_username=admin_username,
        )

    @property
    def admin_id(self) -> int | None:
        return self._admin_id

    @property
    def admin_username(self) -> str | None:
        return self._admin_username

    def is_admin(self, user_id: int, username: str | None) -> bool:
        if self._admin_id is not None:
            return user_id == self._admin_id
        if self._admin_username and username:
            if normalize_username(username) == self._admin_username:
                self._admin_id = user_id
                self._save()
                logger.info(
                    "Bound the single admin ID %s to @%s.",
                    user_id,
                    self._admin_username,
                )
                return True
        return False

    def is_allowed(self, user_id: int) -> bool:
        entry = self._allowed.get(str(user_id))
        if entry is None:
            return False
        expires_at = entry.get("expires_at")
        if isinstance(expires_at, (int, float)) and expires_at <= self._clock():
            return False
        return True

    def has_access(self, user_id: int, username: str | None) -> bool:
        return self.is_admin(user_id, username) or self.is_allowed(user_id)

    def is_ai_allowed(self, user_id: int) -> bool:
        if not self.is_allowed(user_id):
            return False
        entry = self._ai_allowed.get(str(user_id))
        if entry is None:
            return False
        expires_at = entry.get("expires_at")
        if isinstance(expires_at, (int, float)) and expires_at <= self._clock():
            return False
        return True

    def has_ai_access(self, user_id: int, username: str | None) -> bool:
        return self.is_admin(user_id, username) or self.is_ai_allowed(user_id)

    def ai_expiry(self, user_id: int) -> float | None:
        entry = self._ai_allowed.get(str(user_id))
        if entry is None:
            return None
        expires_at = entry.get("expires_at")
        return float(expires_at) if isinstance(expires_at, (int, float)) else None

    def grant_ai_username(
        self, target_username: str, *, days: int, granted_by: int
    ) -> AiGrantResult:
        username = normalize_username(target_username)
        if not _USERNAME_RE.fullmatch(username):
            raise ValueError("Invalid Telegram username")
        if (
            isinstance(days, bool)
            or not isinstance(days, int)
            or not 1 <= days <= MAX_ALLOW_DAYS
        ):
            raise ValueError("Invalid number of days")

        now = self._clock()
        if self._purge_expired(now):
            self._save()

        if self._admin_username and username == self._admin_username:
            return AiGrantResult(status="admin_account", username=username)

        target_id: int | None = None
        for key, entry in self._allowed.items():
            if normalize_username(str(entry.get("username", ""))) != username:
                continue
            try:
                target_id = int(key)
            except ValueError:
                continue
            break

        if target_id is None:
            return AiGrantResult(status="not_allowed", username=username)
        if self._admin_id is not None and target_id == self._admin_id:
            return AiGrantResult(status="admin_account", username=username)

        expires_at = now + days * SECONDS_PER_DAY
        self._ai_allowed[str(target_id)] = {
            "username": username,
            "enabled_at": now,
            "expires_at": expires_at,
            "days": days,
            "granted_by": granted_by,
        }
        self._save()
        return AiGrantResult(
            status="enabled",
            username=username,
            days=days,
            expires_at=expires_at,
        )

    def revoke_ai_username(self, target_username: str) -> bool:
        target = normalize_username(target_username)
        if not target:
            return False
        removed = False
        for key, entry in list(self._ai_allowed.items()):
            if normalize_username(str(entry.get("username", ""))) != target:
                continue
            self._ai_allowed.pop(key, None)
            removed = True
        if removed:
            self._save()
        return removed

    def remember_user(
        self, user_id: int, username: str, *, private_chat: bool
    ) -> None:
        normalized = normalize_username(username)
        if not normalized:
            return
        key = str(user_id)
        current = self._users.get(key)
        already_private = current is not None and current.get("private") is True
        if (
            current is not None
            and current.get("username") == normalized
            and (already_private or not private_chat)
        ):
            return
        self._users[key] = {
            "username": normalized,
            "private": already_private or private_chat,
            "seen_at": self._clock(),
        }
        self._save()

    def find_private_user_id(self, username: str) -> int | None:
        target = normalize_username(username)
        if not target:
            return None
        for key, entry in self._users.items():
            if (
                entry.get("private") is True
                and normalize_username(str(entry.get("username", ""))) == target
            ):
                try:
                    return int(key)
                except ValueError:
                    continue
        return None

    def has_pending(self, username: str) -> bool:
        target = normalize_username(username)
        return any(
            normalize_username(str(entry.get("username", ""))) == target
            for entry in self._pending.values()
        )

    def list_allowed(self) -> list[AllowedUser]:
        if self._purge_expired(self._clock()):
            self._save()
        users: list[AllowedUser] = []
        for key, entry in self._allowed.items():
            try:
                user_id = int(key)
            except ValueError:
                continue
            allowed_at = entry.get("allowed_at")
            expires_at = entry.get("expires_at")
            users.append(
                AllowedUser(
                    user_id=user_id,
                    username=normalize_username(str(entry.get("username", ""))),
                    allowed_at=(
                        float(allowed_at)
                        if isinstance(allowed_at, (int, float))
                        else None
                    ),
                    expires_at=(
                        float(expires_at)
                        if isinstance(expires_at, (int, float))
                        else None
                    ),
                    ai_expires_at=self.ai_expiry(user_id),
                )
            )
        users.sort(key=lambda user: user.username)
        return users

    def revoke_username(self, target_username: str) -> AllowedUser | None:
        target = normalize_username(target_username)
        if not target:
            return None
        removed: AllowedUser | None = None
        for key, entry in list(self._allowed.items()):
            if normalize_username(str(entry.get("username", ""))) != target:
                continue
            try:
                user_id = int(key)
            except ValueError:
                user_id = 0
            allowed_at = entry.get("allowed_at")
            expires_at = entry.get("expires_at")
            removed = AllowedUser(
                user_id=user_id,
                username=target,
                allowed_at=(
                    float(allowed_at)
                    if isinstance(allowed_at, (int, float))
                    else None
                ),
                expires_at=(
                    float(expires_at)
                    if isinstance(expires_at, (int, float))
                    else None
                ),
            )
            self._allowed.pop(key, None)
            self._ai_allowed.pop(key, None)
        if removed is not None:
            self._save()
        return removed

    def cancel_pending(self, code: str) -> None:
        if self._pending.pop(normalize_code(code), None) is not None:
            self._save()

    def add_deletion(self, *, chat_id: int, message_id: int, delete_at: float) -> None:
        self._deletions[f"{chat_id}:{message_id}"] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "delete_at": delete_at,
        }
        self._save()

    def remove_deletion(self, chat_id: int, message_id: int) -> None:
        if self._deletions.pop(f"{chat_id}:{message_id}", None) is not None:
            self._save()

    def pending_deletions(self) -> list[DeletionJob]:
        jobs: list[DeletionJob] = []
        for entry in self._deletions.values():
            chat_id = entry.get("chat_id")
            message_id = entry.get("message_id")
            delete_at = entry.get("delete_at")
            if (
                isinstance(chat_id, int)
                and isinstance(message_id, int)
                and isinstance(delete_at, (int, float))
            ):
                jobs.append(
                    DeletionJob(
                        chat_id=chat_id,
                        message_id=message_id,
                        delete_at=float(delete_at),
                    )
                )
        return jobs

    def allow_username(
        self,
        target_username: str,
        *,
        created_by: int,
        days: int | None = None,
    ) -> AllowResult:
        username = normalize_username(target_username)
        if not _USERNAME_RE.fullmatch(username):
            raise ValueError("Invalid Telegram username")
        if days is not None and (
            isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_ALLOW_DAYS
        ):
            raise ValueError("Invalid number of days")

        now = self._clock()
        if self._purge_expired(now):
            self._save()

        if self._admin_username and username == self._admin_username:
            return AllowResult(status="admin_account", username=username)

        for entry in self._allowed.values():
            if normalize_username(str(entry.get("username", ""))) == username:
                return AllowResult(status="already_allowed", username=username)

        self._pending = {
            code: entry
            for code, entry in self._pending.items()
            if normalize_username(str(entry.get("username", ""))) != username
        }
        code = self._generate_code()
        expires_at = now + self.ttl_seconds
        self._pending[code] = {
            "username": username,
            "created_at": now,
            "expires_at": expires_at,
            "created_by": created_by,
            "days": days,
        }
        self._save()
        return AllowResult(
            status="created",
            username=username,
            access_id=AccessId(
                code=code, username=username, expires_at=expires_at, days=days
            ),
        )

    def redeem(
        self, code_input: str, *, user_id: int, username: str | None
    ) -> RedeemResult:
        code = normalize_code(code_input)
        entry = self._pending.get(code)
        if len(code) != ACCESS_ID_LENGTH or entry is None:
            return RedeemResult(status="invalid")

        target_username = normalize_username(str(entry.get("username", "")))
        now = self._clock()
        if self._entry_expiry(entry) <= now:
            self._pending.pop(code, None)
            self._save()
            return RedeemResult(status="expired", username=target_username or None)

        sender_username = normalize_username(username or "")
        if not sender_username or sender_username != target_username:
            return RedeemResult(status="wrong_user", username=target_username or None)

        self._pending.pop(code, None)
        days = entry.get("days")
        entry_data: dict[str, object] = {
            "username": sender_username,
            "allowed_at": now,
        }
        if isinstance(days, int) and not isinstance(days, bool) and days > 0:
            entry_data["days"] = days
            entry_data["expires_at"] = now + days * SECONDS_PER_DAY
        self._allowed[str(user_id)] = entry_data
        self._save()
        return RedeemResult(status="ok", username=sender_username)

    def _generate_code(self) -> str:
        for _ in range(100):
            code = "".join(
                secrets.choice(CODE_ALPHABET) for _ in range(ACCESS_ID_LENGTH)
            )
            if code not in self._pending:
                return code
        raise RuntimeError("Unable to generate a unique access ID")

    @staticmethod
    def _entry_expiry(entry: dict[str, object]) -> float:
        value = entry.get("expires_at")
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

    def _purge_expired(self, now: float) -> bool:
        changed = False
        expired_codes = [
            code
            for code, entry in self._pending.items()
            if self._entry_expiry(entry) <= now
        ]
        for code in expired_codes:
            self._pending.pop(code, None)
            changed = True
        for key, entry in list(self._allowed.items()):
            expires_at = entry.get("expires_at")
            if isinstance(expires_at, (int, float)) and expires_at <= now:
                self._allowed.pop(key, None)
                changed = True
        for key, entry in list(self._ai_allowed.items()):
            expires_at = entry.get("expires_at")
            expired = isinstance(expires_at, (int, float)) and expires_at <= now
            if expired or key not in self._allowed:
                self._ai_allowed.pop(key, None)
                changed = True
        return changed

    def _load(
        self,
    ) -> tuple[
        int | None,
        dict[str, dict[str, object]],
        dict[str, dict[str, object]],
        dict[str, dict[str, object]],
        dict[str, dict[str, object]],
        dict[str, dict[str, object]],
    ]:
        empty: tuple[
            int | None,
            dict[str, dict[str, object]],
            dict[str, dict[str, object]],
            dict[str, dict[str, object]],
            dict[str, dict[str, object]],
            dict[str, dict[str, object]],
        ] = (None, {}, {}, {}, {}, {})
        if self.path is None or not self.path.exists():
            return empty
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Could not read %s; starting with empty access data.", self.path)
            return empty
        if not isinstance(raw, dict):
            return empty
        admin_id = raw.get("admin_id")
        return (
            admin_id if isinstance(admin_id, int) else None,
            _clean_entries(raw.get("users")),
            _clean_entries(raw.get("allowed")),
            _clean_entries(raw.get("pending")),
            _clean_entries(raw.get("deletions")),
            _clean_entries(raw.get("ai_allowed")),
        )

    def _save(self) -> None:
        if self.path is None:
            return
        payload = {
            "admin_id": self._admin_id,
            "users": self._users,
            "allowed": self._allowed,
            "ai_allowed": self._ai_allowed,
            "pending": self._pending,
            "deletions": self._deletions,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.path.with_name(f"{self.path.name}.tmp")
            temp_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            temp_path.replace(self.path)
        except OSError:
            logger.exception("Failed to save access data to %s", self.path)
