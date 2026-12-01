"""RedactionFilter keeps record structure so uvicorn's AccessFormatter still works."""
import logging

from uvicorn.logging import AccessFormatter

from ska.audit.logger import REDACTION_MARKER, RedactionFilter, install_log_filter

KEY = "ska_" + "A1b2C3d4E5f6G7h8I9j0Kl"


def _record(name, msg, args, **kw):
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, None, **kw)


def test_uvicorn_access_record_formats_and_redacts():
    args = ("127.0.0.1:5000", "GET", f"/search?api_key={KEY}", "1.1", 200)
    rec = _record("uvicorn.access", '%s - "%s %s HTTP/%s" %d', args)
    assert RedactionFilter().filter(rec) is True
    assert isinstance(rec.args, tuple) and len(rec.args) == 5
    out = AccessFormatter("%(client_addr)s - %(request_line)s %(status_code)s", use_colors=False).format(rec)
    assert KEY not in out
    assert REDACTION_MARKER in out
    assert "GET" in out and "200" in out


def test_other_records_keep_args_shape():
    rec = _record("app", "key=%s n=%d", (KEY, 3))
    RedactionFilter().filter(rec)
    assert rec.args == (REDACTION_MARKER, 3)
    assert rec.getMessage() == f"key={REDACTION_MARKER} n=3"

    rec = _record("app", "key=%(k)s", ({"k": KEY},))
    RedactionFilter().filter(rec)
    assert rec.getMessage() == f"key={REDACTION_MARKER}"

    rec = _record("app", f"plain {KEY}", None)
    RedactionFilter().filter(rec)
    assert rec.args is None and KEY not in rec.msg


def test_truncation_and_exception_redaction():
    rec = _record("app", "x" * 300, None)
    RedactionFilter().filter(rec)
    assert rec.msg == "[TRUNCATED 300 chars]"

    try:
        raise ValueError(KEY)
    except ValueError:
        import sys

        rec = _record("app", "boom", None)
        rec.exc_info = sys.exc_info()
    RedactionFilter().filter(rec)
    assert rec.exc_info is None and KEY not in rec.exc_text


def test_install_idempotent():
    install_log_filter()
    install_log_filter()
    root = logging.getLogger("")
    assert sum(isinstance(f, RedactionFilter) for f in root.filters) == 1
