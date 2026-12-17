# Copyright 2026 TIER IV, inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Sign-in of the clients of a network listener: the users of a site, their sessions and the sign-in limit.

A users file names the users of a site with a salted scrypt hash of each password. A user who signs
in holds a session, a random token kept in a cookie of the listener; a session ends when it is signed
out, unused for SESSION_IDLE_S or older than SESSION_MAX_S, and with the daemon. Sessions exist on an
encrypted listener only, since the password and the cookie cross the network.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

USERS_KEY = "users"
SCHEME = "scrypt"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 1 << 14, 8, 1
SALT_BYTES = 16
KEY_BYTES = 32
# Bounds of the cost a stored hash may ask for.
MAX_SCRYPT_N, MAX_SCRYPT_R, MAX_SCRYPT_P = 1 << 17, 16, 4
# Memory a hash of that cost takes, 128 * n * r bytes, with room for the blocks of p.
MAX_MEMORY = 2 * 128 * MAX_SCRYPT_N * MAX_SCRYPT_R

COOKIE = "asd_session"
SESSION_IDLE_S = 30 * 60.0
SESSION_MAX_S = 12 * 3600.0
MAX_SESSIONS = 64

# Failed sign-ins of one client address within the window before it is refused for the rest of it.
MAX_FAILURES = 5
FAILURE_WINDOW_S = 5 * 60.0

MAX_NAME_CHARS = 64
MAX_PASSWORD_CHARS = 256


class AuthConfigError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    """Record of a password for the users file: ``scrypt$<n>$<r>$<p>$<salt>$<key>``."""
    salt = secrets.token_bytes(SALT_BYTES)
    key = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_BYTES)
    return "$".join((SCHEME, str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P), _b64(salt), _b64(key)))


@dataclass(frozen=True)
class PasswordRecord:
    n: int
    r: int
    p: int
    salt: bytes
    key: bytes

    @classmethod
    def parse(cls, text: Any) -> "PasswordRecord":
        parts = text.split("$") if isinstance(text, str) else []
        if len(parts) != 6 or parts[0] != SCHEME:
            raise AuthConfigError(f"a password record reads {SCHEME}$<n>$<r>$<p>$<salt>$<key>")
        try:
            n, r, p = (int(part) for part in parts[1:4])
            salt, key = (base64.b64decode(part, validate=True) for part in parts[4:])
        except ValueError as exc:
            raise AuthConfigError(f"malformed password record: {exc}") from exc
        if not (1 < n <= MAX_SCRYPT_N and n & (n - 1) == 0 and 0 < r <= MAX_SCRYPT_R and 0 < p <= MAX_SCRYPT_P):
            raise AuthConfigError("password record asks for a cost outside the accepted range")
        if not salt or not key:
            raise AuthConfigError("password record without a salt or a key")
        return cls(n, r, p, salt, key)

    def matches(self, password: str) -> bool:
        key = hashlib.scrypt(
            password.encode(), salt=self.salt, n=self.n, r=self.r, p=self.p, maxmem=MAX_MEMORY, dklen=len(self.key)
        )
        return hmac.compare_digest(key, self.key)


def load_users(path: Path) -> dict[str, PasswordRecord]:
    """Users of a users file: ``users: {<name>: <password record>}``."""
    import yaml

    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise AuthConfigError(f"cannot read users file {path}: {exc}") from exc
    users = content.get(USERS_KEY) if isinstance(content, dict) else None
    if not isinstance(users, dict) or not users:
        raise AuthConfigError(f"users file {path}: {USERS_KEY} must map user names to password records")
    records = {}
    for name, record in users.items():
        if not isinstance(name, str) or not name or len(name) > MAX_NAME_CHARS:
            raise AuthConfigError(f"users file {path}: invalid user name {name!r}")
        try:
            records[name] = PasswordRecord.parse(record)
        except AuthConfigError as exc:
            raise AuthConfigError(f"users file {path}: user {name!r}: {exc}") from exc
    return records


@dataclass
class Session:
    user: str
    created: float
    used: float


class Sessions:
    """Signed-in users of one daemon, by session token."""

    def __init__(self, users: Mapping[str, PasswordRecord]) -> None:
        self._users = dict(users)
        self._sessions: dict[str, Session] = {}
        # Client address -> times of its failed sign-ins within the window.
        self._failures: dict[str, list[float]] = {}
        # A record no password matches, checked for an unknown user so that both take the same time.
        self._nobody = PasswordRecord.parse(hash_password(secrets.token_urlsafe()))

    def _expired(self, session: Session, now: float) -> bool:
        return now - session.used > SESSION_IDLE_S or now - session.created > SESSION_MAX_S

    def user_of(self, token: Optional[str]) -> Optional[str]:
        """User of a live session, which the call keeps in use; None for any other token."""
        session = self._sessions.get(token or "")
        if session is None:
            return None
        now = time.monotonic()
        if self._expired(session, now):
            del self._sessions[token]
            return None
        session.used = now
        return session.user

    def blocked(self, client: str) -> bool:
        now = time.monotonic()
        recent = [at for at in self._failures.get(client, []) if now - at < FAILURE_WINDOW_S]
        if recent:
            self._failures[client] = recent
        else:
            self._failures.pop(client, None)
        return len(recent) >= MAX_FAILURES

    def sign_in(self, client: str, user: str, password: str) -> Optional[str]:
        """Token of a new session of ``user``; None when the name or the password is not the site's.

        Blocking: the hash takes tens of milliseconds, so the caller runs it off the event loop.
        """
        known = self._users.get(user)
        matched = (known or self._nobody).matches(password[:MAX_PASSWORD_CHARS])
        if known is None or not matched:
            self._failures.setdefault(client, []).append(time.monotonic())
            return None
        self._failures.pop(client, None)
        now = time.monotonic()
        for token in [token for token, session in self._sessions.items() if self._expired(session, now)]:
            del self._sessions[token]
        while len(self._sessions) >= MAX_SESSIONS:
            del self._sessions[min(self._sessions, key=lambda token: self._sessions[token].used)]
        token = secrets.token_urlsafe(32)
        self._sessions[token] = Session(user, now, now)
        return token

    def sign_out(self, token: Optional[str]) -> None:
        self._sessions.pop(token or "", None)


def cookie_token(header: str) -> Optional[str]:
    """Session token of a Cookie header."""
    for part in header.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name == COOKIE:
            return value
    return None


def session_cookie(token: Optional[str]) -> tuple[str, str]:
    """Set-Cookie header keeping ``token`` on its listener, or dropping the session when None."""
    life = f"Max-Age={int(SESSION_MAX_S)}" if token else "Max-Age=0"
    return ("Set-Cookie", f"{COOKIE}={token or ''}; Path=/; {life}; HttpOnly; Secure; SameSite=Strict")
