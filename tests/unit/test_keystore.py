"""Unit tests for the SQLite Key_Store (Requirements 7.1, 7.2, 7.4, 7.5, 7.8)."""
import re
import sqlite3

import pytest

from ska.auth.keystore import DuplicateKeyNameError, KeyNotFoundError, KeyStore
from ska.errors import ConfigurationError


def test_create_lookup_and_key_format(tmp_path):
    store = KeyStore(tmp_path / "keys.db")
    rec, raw = store.create("hr_key", "hr")
    assert re.fullmatch(r"ska_[A-Za-z0-9_-]{22}", raw)
    assert rec.status == "active" and rec.team == "hr" and rec.key_hash != raw
    assert store.lookup(raw) == rec
    assert store.lookup("ska_wrong") is None


def test_table_layout_wal_and_salted_hash_only(tmp_path):
    path = tmp_path / "keys.db"
    store = KeyStore(path)
    _, raw = store.create("k", "finance")
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    cols = [r[1] for r in conn.execute("PRAGMA table_info(keys)")]
    assert cols == ["name", "key_hash", "team", "status", "created_at"]
    stored = conn.execute("SELECT key_hash FROM keys").fetchone()[0]
    conn.close()
    assert stored != __import__("hashlib").sha256(raw.encode()).hexdigest()  # salted
    assert raw not in path.read_bytes().decode("latin-1")


def test_duplicate_name_rejected_and_unknown_revoke(tmp_path):
    store = KeyStore(tmp_path / "keys.db")
    store.create("a", "hr")
    with pytest.raises(DuplicateKeyNameError):
        store.create("a", "finance")
    with pytest.raises(KeyNotFoundError):
        store.revoke("missing")
    assert len(store.list_keys()) == 1


def test_revocation_by_other_connection_seen_on_next_lookup(tmp_path):
    path = tmp_path / "keys.db"
    reader = KeyStore(path)
    _, raw = KeyStore(path).create("k", "general")
    assert reader.lookup(raw).status == "active"
    assert KeyStore(path).revoke("k").status == "revoked"
    assert reader.lookup(raw).status == "revoked"


def test_persists_across_reopening(tmp_path):
    path = tmp_path / "sub" / "keys.db"
    _, raw = KeyStore(path).create("k", "finance")
    KeyStore(path).create("j", "hr")
    reopened = KeyStore(path)
    assert reopened.lookup(raw).name == "k"
    assert sorted(r.name for r in reopened.list_keys()) == ["j", "k"]


def test_corrupt_database_fails_closed(tmp_path):
    path = tmp_path / "keys.db"
    path.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(ConfigurationError):
        KeyStore(path)
