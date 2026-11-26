"""Abuse limits for a public deployment: rate limits and client IPs.

A server usually runs on a Unix socket on a machine you trust, so every limit
here is opt-in.  Behind a reverse proxy, ``--trusted-proxy`` names the proxy
addresses whose ``X-Forwarded-For`` header is believed; without it the header is
ignored entirely (a client could otherwise pick its own bucket).  Standard
library only; the ASGI middleware that uses these helpers lives in
:mod:`omnitax.server`.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

#: Identity used for peers that have no IP address, i.e. Unix sockets.
UNIX_CLIENT = "unix"

#: Methods limited by the rate limiter.
LIMITED_METHODS = frozenset({"POST", "GET"})


class RateLimiter:
    """In-memory sliding-window rate limiter, keyed by client identity."""

    def __init__(
        self,
        count: int,
        window: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if count < 1:
            raise ValueError("rate limit count must be >= 1")
        if window <= 0:
            raise ValueError("rate limit window must be > 0")
        self.count = count
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> int | None:
        """Record a request for ``key``.

        Returns ``None`` when the request is allowed, otherwise the number of
        seconds (rounded up, at least 1) to wait before retrying.
        """
        now = self._clock()
        cutoff = now - self.window
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.count:
            retry = self.window - (now - hits[0])
            return max(1, math.ceil(retry))
        hits.append(now)
        if len(self._hits) > 10_000:
            self._prune(cutoff)
        return None

    def _prune(self, cutoff: float) -> None:
        for key in [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]


def parse_rate_limit(text: str) -> tuple[int, float]:
    """Parse ``N/min`` or ``N/s`` into ``(count, window_seconds)``."""
    raw = text.strip().lower()
    count_text, _, unit = raw.partition("/")
    if not count_text.isdigit():
        raise ValueError(f"invalid rate limit {text!r}: expected N/min or N/s")
    count = int(count_text)
    if count < 1:
        raise ValueError("rate limit must allow at least one request")
    if unit in {"s", "sec", "second", "seconds"}:
        window = 1.0
    elif unit in {"min", "minute", "minutes"}:
        window = 60.0
    else:
        raise ValueError(f"invalid rate limit unit {unit!r}: use /min or /s")
    return count, window


def peer_identity(scope: dict) -> str:
    """The socket peer of an ASGI scope, as a string (``"unix"`` for UDS)."""
    client = scope.get("client")
    if not client or not client[0]:
        return UNIX_CLIENT
    return str(client[0])


def client_identity(scope: dict, trusted: frozenset[str] | set[str]) -> str:
    """The client address to rate limit, honouring ``X-Forwarded-For``.

    Only a trusted peer (an IP in ``trusted``, or ``"unix"`` when that is
    trusted) may set ``X-Forwarded-For``.  The rightmost address that is not
    itself a trusted proxy is used; the rest of the chain is ignored because a
    client controls everything to the left of the proxy that appended its
    address.
    """
    peer = peer_identity(scope)
    if peer not in trusted:
        return peer
    raw = None
    for key, value in scope.get("headers", ()):
        if key.lower() == b"x-forwarded-for":
            raw = value.decode("latin-1")
    if not raw:
        return peer
    for address in reversed([part.strip() for part in raw.split(",")]):
        if not address or address in trusted:
            continue
        return address
    return peer


#: Shortest accepted privileged token, in characters.
MIN_TOKEN_LENGTH = 16


def load_token_digests(path: str | Path) -> tuple[bytes, ...]:
    """Read bearer tokens from ``path``: one per line, blank lines and ``#`` comments ignored.

    Only the SHA-256 digests are kept in memory.  A token shorter than
    :data:`MIN_TOKEN_LENGTH` is refused (``ValueError``), as is a file with no
    token at all, so a typo cannot silently turn privileged access off or open
    it to a guessable secret.  Generate one with ``openssl rand -hex 32``.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"cannot read token file {path}: {error}") from error
    digests = []
    for line in text.splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(
                f"token in {path} is shorter than {MIN_TOKEN_LENGTH} characters "
                "(try: openssl rand -hex 32)"
            )
        digests.append(hashlib.sha256(token.encode("utf-8")).digest())
    if not digests:
        raise ValueError(f"token file {path} contains no token")
    return tuple(digests)


def bearer_token(scope: dict) -> str | None:
    """The token of an ``Authorization: Bearer <token>`` header, or ``None``."""
    supplied = None
    for key, value in scope.get("headers", ()):
        if key.lower() == b"authorization":
            supplied = value.decode("latin-1")
    if supplied is None:
        return None
    scheme, _, token = supplied.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def is_privileged(scope: dict, digests: tuple[bytes, ...]) -> bool:
    """Whether the request carries ``Authorization: Bearer <token>`` for a known token.

    Digests are compared in constant time, and every digest is always
    compared, so timing reveals neither a match nor its position.
    """
    token = bearer_token(scope)
    if not digests or token is None:
        return False
    candidate = hashlib.sha256(token.encode("utf-8")).digest()
    matched = False
    for digest in digests:
        matched |= hmac.compare_digest(candidate, digest)
    return matched


#: Response header that says whether the bearer token of the request is
#: accepted; sent only when the request carried one.
TOKEN_VALID_HEADER = "X-Token-Valid"
