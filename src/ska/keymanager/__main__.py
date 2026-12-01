"""Key_Manager command-line tool: ``python -m ska.keymanager <command>``.

Commands: ``create --name N --team T``, ``list``, ``revoke --name N`` and
``create-test-keys``. The raw key is printed once, on creation. ``list`` shows
only name, Team, status and created_at.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Sequence, TextIO

from ska.auth.keystore import DuplicateKeyNameError, KeyNotFoundError, KeyStore
from ska.auth.policy import AccessPolicy
from ska.config import load_config
from ska.errors import ConfigurationError

TEST_KEYS: tuple[tuple[str, str], ...] = (
    ("hr_key", "hr"),
    ("finance_key", "finance"),
    ("general_key", "general"),
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ska.keymanager", description="Manage API keys.")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a key bound to a Team")
    create.add_argument("--name", required=True)
    create.add_argument("--team", required=True)
    sub.add_parser("list", help="list keys (name, team, status, created_at)")
    revoke = sub.add_parser("revoke", help="revoke a key by name")
    revoke.add_argument("--name", required=True)
    sub.add_parser("create-test-keys", help="create hr_key, finance_key and general_key")
    return parser


def _undefined_team_error(policy: AccessPolicy, team: str) -> str:
    return f"error: team '{team}' is not defined; defined teams: {', '.join(policy.teams())}"


def _create(store: KeyStore, policy: AccessPolicy, name: str, team: str, out: TextIO, err: TextIO) -> int:
    if not policy.is_defined(team):
        print(_undefined_team_error(policy, team), file=err)
        return EXIT_ERROR
    try:
        _, raw = store.create(name, team)
    except DuplicateKeyNameError:
        print(f"error: key name already exists: {name}", file=err)
        return EXIT_ERROR
    print(f"name: {name}", file=out)
    print(f"team: {team}", file=out)
    print(f"key: {raw}", file=out)
    print("Store this key now. It is shown only once.", file=out)
    return EXIT_OK


def _list(store: KeyStore, out: TextIO) -> int:
    for rec in store.list_keys():
        print(f"{rec.name}\t{rec.team}\t{rec.status}\t{rec.created_at}", file=out)
    return EXIT_OK


def _revoke(store: KeyStore, name: str, out: TextIO, err: TextIO) -> int:
    try:
        store.revoke(name)
    except KeyNotFoundError:
        print(f"error: no such key: {name}", file=err)
        return EXIT_ERROR
    print(f"revoked: {name}", file=out)
    return EXIT_OK


def _create_test_keys(store: KeyStore, policy: AccessPolicy, out: TextIO, err: TextIO) -> int:
    missing = [team for _, team in TEST_KEYS if not policy.is_defined(team)]
    if missing:
        print(_undefined_team_error(policy, missing[0]), file=err)
        return EXIT_ERROR
    existing = {rec.name for rec in store.list_keys()}
    status = EXIT_OK
    for name, team in TEST_KEYS:
        if name in existing:
            print(f"skipped: key name already exists: {name}", file=err)
            status = EXIT_ERROR
            continue
        _, raw = store.create(name, team)
        print(f"name: {name}\tteam: {team}\tkey: {raw}", file=out)
    return status


def main(
    argv: Sequence[str] | None = None,
    env: dict[str, str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = _build_parser().parse_args(argv)
    # The CLI needs no LLM, so do not require provider credentials.
    cfg_env = dict(os.environ if env is None else env)
    cfg_env["LLM_PROVIDER"] = "fake"
    try:
        config = load_config(cfg_env)
        store = KeyStore(config.key_store_path)
    except ConfigurationError as exc:
        print(f"error: {exc}", file=err)
        return EXIT_ERROR
    policy = config.access_policy
    try:
        if args.command == "create":
            return _create(store, policy, args.name, args.team, out, err)
        if args.command == "list":
            return _list(store, out)
        if args.command == "revoke":
            return _revoke(store, args.name, out, err)
        return _create_test_keys(store, policy, out, err)
    except ConfigurationError as exc:
        print(f"error: {exc}", file=err)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
