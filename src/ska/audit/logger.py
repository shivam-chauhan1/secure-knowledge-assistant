"""Audit_Logger: one JSON line per call, key redaction and a log redaction filter."""
from __future__ import annotations

import json
import logging
import re
import sys
import threading
from dataclasses import fields
from pathlib import Path
from typing import IO

from ska.model import AuditEntry

REDACTION_MARKER = "[REDACTED_API_KEY]"
# API_Key format: "ska_" + base64url(16 random bytes) = 22 characters.
API_KEY_PATTERN = re.compile(r"ska_[A-Za-z0-9_-]{8,}")

# Stable key order; this is also the field whitelist (Requirement 20.6).
AUDIT_FIELDS: tuple[str, ...] = tuple(f.name for f in fields(AuditEntry))

MAX_LOG_FIELD_CHARS = 200
_TRUNCATION_TEMPLATE = "[TRUNCATED %d chars]"


class AuditWriteError(Exception):
    """The Audit_Log could not be written."""


def redact_keys(text: str) -> str:
    """Replace every API_Key-format string with the fixed marker."""
    return API_KEY_PATTERN.sub(REDACTION_MARKER, text)


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return redact_keys(value)
    return value


def serialize(entry: AuditEntry) -> str:
    """Serialise an AuditEntry to one JSON line (no trailing newline)."""
    payload: dict[str, object] = {}
    for name in AUDIT_FIELDS:
        value = getattr(entry, name)
        if name == "result_refs":
            payload[name] = [[redact_keys(str(d)), redact_keys(str(s))] for d, s in value]
        elif name == "duration_ms" or name == "num_results":
            payload[name] = int(value)
        else:
            payload[name] = _redact_value(value)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def parse(line: str) -> AuditEntry:
    """Parse a line produced by `serialize` back into an AuditEntry."""
    data = json.loads(line)
    kwargs = {name: data[name] for name in AUDIT_FIELDS}
    kwargs["result_refs"] = tuple((str(d), str(s)) for d, s in data["result_refs"])
    return AuditEntry(**kwargs)


# ---------------------------------------------------------------- file locking
try:  # pragma: no cover - platform specific
    import fcntl

    def _lock_file(fh: IO[bytes]) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)

    def _unlock_file(fh: IO[bytes]) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

except ImportError:  # Windows host: portable fallback
    try:
        import msvcrt

        def _lock_file(fh: IO[bytes]) -> None:
            fh.seek(0)
            # Blocks (retrying for ~10 s) until the first byte can be locked.
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)

        def _unlock_file(fh: IO[bytes]) -> None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

    except ImportError:  # no advisory locking available; in-process lock only

        def _lock_file(fh: IO[bytes]) -> None:
            return None

        def _unlock_file(fh: IO[bytes]) -> None:
            return None


class AuditLogger:
    """Appends one JSON line per Audit_Entry to the Audit_Log.

    Appends are serialised by an in-process lock plus an advisory file lock on a
    sibling ``.lock`` file, so two services can share one log file.
    If ``path`` is None, lines go to ``stream`` (default stdout).
    """

    def __init__(self, path: Path | str | None, stream: IO[str] | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._stream = stream
        self._lock = threading.Lock()

    def log(self, entry: AuditEntry) -> None:
        try:
            line = serialize(entry) + "\n"
        except Exception as exc:
            raise AuditWriteError("audit entry could not be serialised") from exc
        try:
            with self._lock:
                if self._path is None:
                    out = self._stream if self._stream is not None else sys.stdout
                    out.write(line)
                    out.flush()
                else:
                    self._append(line)
        except AuditWriteError:
            raise
        except Exception as exc:
            raise AuditWriteError("audit log could not be written") from exc

    def _append(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
        lock_path = self._path.with_name(self._path.name + ".lock")  # type: ignore[union-attr]
        with open(lock_path, "a+b") as lock_fh:
            if lock_fh.tell() == 0 and lock_path.stat().st_size == 0:
                lock_fh.write(b"\0")
                lock_fh.flush()
            _lock_file(lock_fh)
            try:
                with open(self._path, "ab") as fh:  # type: ignore[arg-type]
                    fh.write(line.encode("utf-8"))
                    fh.flush()
            finally:
                _unlock_file(lock_fh)


# ------------------------------------------------------------ logging filter
def redact_text(text: str) -> str:
    """Redact API_Key-format strings and replace long free text."""
    text = redact_keys(text)
    if len(text) > MAX_LOG_FIELD_CHARS:
        return _TRUNCATION_TEMPLATE % len(text)
    return text


class RedactionFilter(logging.Filter):
    """Redacts API_Key-format strings and long free text in every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Keep the record's structure (msg/args shape): handlers such as
        # uvicorn's AccessFormatter unpack record.args themselves.
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        else:
            record.msg = redact_text(str(record.msg))
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(redact_text(a) if isinstance(a, str) else a for a in args)
        elif isinstance(args, dict):
            record.args = {
                k: redact_text(v) if isinstance(v, str) else v for k, v in args.items()
            }
        if record.exc_info:
            try:
                exc_text = logging.Formatter().formatException(record.exc_info)
            except Exception:
                exc_text = ""
            record.exc_text = redact_text(exc_text) if exc_text else None
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_text(record.stack_info)
        return True


_FILTERED_LOGGERS = ("", "uvicorn", "uvicorn.error", "uvicorn.access")


def install_log_filter() -> RedactionFilter:
    """Install the redaction filter on the root and uvicorn loggers (idempotent).

    The filter is also attached to each handler of those loggers, because
    logger-level filters do not apply to records propagated from child loggers.
    """
    flt = RedactionFilter()
    for name in _FILTERED_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactionFilter) for f in logger.filters):
            logger.addFilter(flt)
        for handler in logger.handlers:
            if not any(isinstance(f, RedactionFilter) for f in handler.filters):
                handler.addFilter(flt)
    return flt
