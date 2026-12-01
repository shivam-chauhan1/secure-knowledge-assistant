"""Authenticator: resolve a raw API_Key to a Team, failing closed."""
from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass

from ska.auth.keystore import STATUS_ACTIVE, KeyStore
from ska.auth.policy import AccessPolicy

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequestContext:
    """Per-request identity placed in the ASGI scope; never shared or mutated."""

    request_id: str
    team: str
    key_name: str


@dataclass(frozen=True)
class Identity:
    team: str
    key_name: str


class Authenticator:
    """Looks the key up in the Key_Store on every call (no caching), so a
    revocation is seen on the next request (Requirement 8.8)."""

    def __init__(self, key_store: KeyStore, policy: AccessPolicy) -> None:
        self._store = key_store
        self._policy = policy

    def authenticate(self, raw_key: str | None) -> Identity | None:
        """Return the caller's Identity, or None for every kind of failure."""
        if not raw_key:
            return None
        try:
            record = self._store.lookup(raw_key)
            if record is None:
                return None
            expected = self._store.hash_key(raw_key)
            if not hmac.compare_digest(record.key_hash.encode("ascii"), expected.encode("ascii")):
                return None
        except Exception:  # fail closed on any store problem; never log the key
            _log.error("key store lookup failed during authentication")
            return None
        if record.status != STATUS_ACTIVE:
            return None
        if not self._policy.is_defined(record.team):
            return None
        return Identity(team=record.team, key_name=record.name)
