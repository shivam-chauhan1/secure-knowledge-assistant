"""Persistent API_Key store backed by SQLite (WAL mode).

Table ``keys(name PRIMARY KEY, key_hash, team, status, created_at)`` holds one
row per key. A key is stored only as ``SHA-256(salt || raw_key)``; the single
random salt is created with the store and kept in the ``meta`` table, so a
lookup is one indexed query on ``key_hash``. Every lookup reads SQLite, so a
revocation by another process (the Key_Manager) is seen on the next request.
A corrupt or unreadable database raises ``ConfigurationError`` (fail closed).
"""
from __future__ import annotations

import datetime
import hashlib
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from ska.errors import ConfigurationError
from ska.model import KeyRecord

KEY_PREFIX = "ska_"
KEY_RANDOM_BYTES = 16  # 128 bits (Requirement 7.1)
STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    name TEXT PRIMARY KEY,
    key_hash TEXT NOT NULL,
    team TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_keys_key_hash ON keys(key_hash);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_COLUMNS = "name, key_hash, team, status, created_at"


class DuplicateKeyNameError(Exception):
    """A key with this name already exists."""

    def __init__(self, name: str) -> None:
        super().__init__(f"key name already exists: {name}")
        self.name = name


class KeyNotFoundError(Exception):
    """No key with this name exists."""

    def __init__(self, name: str) -> None:
        super().__init__(f"no such key: {name}")
        self.name = name


def generate_key() -> str:
    """Return a new API_Key: ``ska_`` + base64url of 16 random bytes."""
    return KEY_PREFIX + secrets.token_urlsafe(KEY_RANDOM_BYTES)


def _record(row: tuple) -> KeyRecord:
    return KeyRecord(name=row[0], key_hash=row[1], team=row[2], status=row[3], created_at=row[4])


class KeyStore:
    """SQLite Key_Store safe for several processes (WAL, one short connection per call)."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = Path(path)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(_SCHEMA)
                conn.execute(
                    "INSERT OR IGNORE INTO meta(key, value) VALUES ('salt', ?)",
                    (secrets.token_hex(16),),
                )
                conn.commit()
                self._salt = self._read_salt(conn)
                conn.execute("SELECT count(*) FROM keys").fetchone()
        except (sqlite3.Error, OSError) as exc:
            raise ConfigurationError("key store database is unreadable or invalid") from exc

    # -- internals -------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=10.0)

    @staticmethod
    def _read_salt(conn: sqlite3.Connection) -> bytes:
        row = conn.execute("SELECT value FROM meta WHERE key = 'salt'").fetchone()
        if row is None:
            raise ConfigurationError("key store salt is missing")
        return bytes.fromhex(row[0])

    def hash_key(self, raw_key: str) -> str:
        """Return the hex salted SHA-256 digest of a raw API_Key."""
        return hashlib.sha256(self._salt + raw_key.encode("utf-8")).hexdigest()

    def _guard(self, exc: Exception) -> ConfigurationError:
        return ConfigurationError("key store database is unreadable or invalid")

    # -- operations ------------------------------------------------------

    def create(self, name: str, team: str) -> tuple[KeyRecord, str]:
        """Create a key; return ``(record, plaintext)``. The plaintext is never stored."""
        raw = generate_key()
        rec = KeyRecord(
            name=name,
            key_hash=self.hash_key(raw),
            team=team,
            status=STATUS_ACTIVE,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        try:
            with closing(self._connect()) as conn:
                try:
                    conn.execute(
                        f"INSERT INTO keys({_COLUMNS}) VALUES (?, ?, ?, ?, ?)",
                        (rec.name, rec.key_hash, rec.team, rec.status, rec.created_at),
                    )
                except sqlite3.IntegrityError as exc:
                    if conn.execute("SELECT 1 FROM keys WHERE name = ?", (name,)).fetchone():
                        raise DuplicateKeyNameError(name) from exc
                    raise
                conn.commit()
        except sqlite3.Error as exc:
            raise self._guard(exc) from exc
        return rec, raw

    def lookup(self, raw_key: str) -> KeyRecord | None:
        """Return the record whose salted hash matches ``raw_key``, else None."""
        try:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    f"SELECT {_COLUMNS} FROM keys WHERE key_hash = ?",
                    (self.hash_key(raw_key),),
                ).fetchone()
        except sqlite3.Error as exc:
            raise self._guard(exc) from exc
        return _record(row) if row else None

    def list_keys(self) -> list[KeyRecord]:
        """Return all records (hash included; callers must not display it)."""
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM keys ORDER BY created_at, name"
                ).fetchall()
        except sqlite3.Error as exc:
            raise self._guard(exc) from exc
        return [_record(r) for r in rows]

    def revoke(self, name: str) -> KeyRecord:
        """Mark the named key revoked (idempotent) and return the updated record."""
        try:
            with closing(self._connect()) as conn:
                cur = conn.execute("UPDATE keys SET status = ? WHERE name = ?", (STATUS_REVOKED, name))
                if cur.rowcount == 0:
                    raise KeyNotFoundError(name)
                conn.commit()
                row = conn.execute(f"SELECT {_COLUMNS} FROM keys WHERE name = ?", (name,)).fetchone()
        except sqlite3.Error as exc:
            raise self._guard(exc) from exc
        return _record(row)
