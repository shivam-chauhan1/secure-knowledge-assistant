import asyncio

from ska.audit.logger import AuditLogger, AuditWriteError, parse
from ska.auth.authenticator import Authenticator
from ska.auth.keystore import KeyStore
from ska.auth.middleware import AUDIT_KEY, CONTEXT_KEY, AuthMiddleware
from ska.auth.policy import AccessPolicy
from ska.constants import INTERNAL_ERROR_BODY_BYTES, UNAUTHORIZED_BODY_BYTES

POLICY = AccessPolicy.from_mapping({"hr": ["hr", "all"], "general": ["all"]})


async def _app(scope, receive, send):
    ctx = scope[CONTEXT_KEY]
    d = scope[AUDIT_KEY]
    d.tool, d.query, d.outcome = "ask", "q", "answered"
    body = ctx.team.encode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


def _call(mw, path="/ask", headers=(), query=b""):
    out = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        out.append(m)

    scope = {"type": "http", "path": path, "headers": list(headers), "query_string": query}
    asyncio.run(mw(scope, receive, send))
    return out[0]["status"], dict(out[0]["headers"]), b"".join(m.get("body", b"") for m in out[1:])


class _Lines:
    def __init__(self):
        self.lines = []

    def write(self, s):
        self.lines.append(s)

    def flush(self):
        pass


def _setup(tmp_path):
    store = KeyStore(tmp_path / "k.db")
    stream = _Lines()
    mw = AuthMiddleware(_app, Authenticator(store, POLICY), AuditLogger(None, stream))
    return store, stream, mw


def test_auth_flow_and_audit(tmp_path):
    store, stream, mw = _setup(tmp_path)
    _, raw = store.create("k1", "hr")
    _, raw_bad = store.create("k2", "ghost")

    status, hdrs, body = _call(mw, headers=[(b"x-api-key", raw.encode())])
    assert (status, body) == (200, b"hr") and hdrs[b"x-request-id"]

    for h, q in [([], b""), ([], f"api_key={raw}".encode()), ([(b"x-api-key", b"ska_nope")], b""),
                 ([(b"x-api-key", raw_bad.encode())], b"")]:
        status, hdrs, body = _call(mw, headers=h, query=q)
        assert status == 401 and body == UNAUTHORIZED_BODY_BYTES and b"x-request-id" in hdrs

    store.revoke("k1")
    assert _call(mw, headers=[(b"x-api-key", raw.encode())])[0] == 401

    entries = [parse(x) for x in stream.lines]
    assert len(entries) == 6
    assert entries[0].team == "hr" and entries[0].outcome == "answered"
    assert all(e.team == "unauthenticated" and e.outcome == "unauthorized" for e in entries[1:])


def test_public_path_not_audited_and_audit_failure(tmp_path):
    store, stream, mw = _setup(tmp_path)
    async def health(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    pub = AuthMiddleware(health, Authenticator(store, POLICY), AuditLogger(None, stream))
    status, hdrs, _ = _call(pub, path="/health")
    assert status == 200 and b"x-request-id" in hdrs and stream.lines == []
    _, raw = store.create("k1", "hr")

    class Failing:
        def log(self, entry):
            raise AuditWriteError("x")

    mw2 = AuthMiddleware(_app, Authenticator(store, POLICY), Failing())
    status, _, body = _call(mw2, headers=[(b"x-api-key", raw.encode())])
    assert status == 500 and body == INTERNAL_ERROR_BODY_BYTES
