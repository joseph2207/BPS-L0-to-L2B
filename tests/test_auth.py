import json
from urllib.parse import parse_qs

import pytest

from bpsrun import auth
from bpsrun.auth import AuthError, Token
from tests.fakeserver import serve

OFFLINE = "OFFLINE-SECRET-xyz"


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(auth, "RETRY_DELAY", 0)


def reply(h, status, body):
    data = json.dumps(body).encode()
    h.send_response(status)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def iam(calls, expires_in=3600, status=200, body=None):
    def handler(h):
        form = parse_qs(h.rfile.read(int(h.headers["Content-Length"])).decode())
        calls.append({k: v[0] for k, v in form.items()})
        n = len(calls)
        reply(h, status, body or {"access_token": f"A{n}", "expires_in": expires_in})
    return {("POST", "/token"): handler}


def test_exchange_posts_form():
    calls = []
    with serve(iam(calls)) as base:
        t = Token(OFFLINE, base + "/token")
        assert t.bearer() == "A1"
        assert t.bearer() == "A1"
    assert len(calls) == 1
    c = calls[0]
    assert c["grant_type"] == "refresh_token"
    assert c["client_id"] == "offline-token"
    assert c["scope"] == "offline_access openid"
    assert c["refresh_token"] == OFFLINE
    assert c["client_secret"] == auth.CLIENT_SECRET


def test_refresh_before_expiry():
    calls, now = [], [0.0]
    with serve(iam(calls, expires_in=100)) as base:
        t = Token(OFFLINE, base + "/token", clock=lambda: now[0])
        assert t.bearer() == "A1"
        now[0] = 30
        assert t.bearer() == "A1"
        now[0] = 50
        assert t.bearer() == "A2"
    assert len(calls) == 2


def test_invalidate_forces_exchange():
    calls = []
    with serve(iam(calls)) as base:
        t = Token(OFFLINE, base + "/token")
        t.bearer()
        t.invalidate()
        assert t.bearer() == "A2"


def test_invalid_token_message():
    calls = []
    with serve(iam(calls, status=400, body={"error": "invalid_grant"})) as base:
        with pytest.raises(AuthError) as e:
            Token(OFFLINE, base + "/token").bearer()
    msg = str(e.value)
    assert "invalid or expired" in msg
    assert "https://portal.maap.eo.esa.int" in msg
    assert "90 days" in msg
    assert OFFLINE not in msg
    assert len(calls) == 1  # 4xx is not retried


def test_retries_5xx_then_succeeds():
    n = [0]

    def handler(h):
        h.rfile.read(int(h.headers["Content-Length"]))
        n[0] += 1
        if n[0] < 3:
            reply(h, 503, {})
        else:
            reply(h, 200, {"access_token": "OK", "expires_in": 100})

    with serve({("POST", "/token"): handler}) as base:
        assert Token(OFFLINE, base + "/token").bearer() == "OK"
    assert n[0] == 3


def test_persistent_5xx_fails_without_token():
    calls = []
    with serve(iam(calls, status=500, body={})) as base:
        with pytest.raises(AuthError) as e:
            Token(OFFLINE, base + "/token").bearer()
    assert len(calls) == 3
    assert OFFLINE not in str(e.value)


def test_network_error_message():
    with serve({}) as base:
        url = base + "/token"
    with pytest.raises(AuthError) as e:
        Token(OFFLINE, url).bearer()
    assert "could not be reached" in str(e.value)
    assert OFFLINE not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_repr_hides_tokens():
    calls = []
    with serve(iam(calls)) as base:
        t = Token(OFFLINE, base + "/token")
        t.bearer()
    assert OFFLINE not in repr(t) and "A1" not in repr(t)


@pytest.mark.parametrize("status, message", [
    (429, "MAAP IAM returned HTTP 429. Try again later."),
    (503, "MAAP IAM returned HTTP 503. Try again later."),
    (None, "MAAP IAM could not be reached. Check your internet connection.")])
def test_a_login_that_does_not_answer(monkeypatch, status, message):
    calls, post = [], auth.requests.post
    monkeypatch.setattr(auth.requests, "post", lambda *a, **kw: (calls.append(1), post(*a, **kw))[1])
    with serve(iam([], status=status or 200, body={"x": 1})) as base:
        if status:
            with pytest.raises(auth.NoAnswer) as e:
                Token(OFFLINE, base + "/token").bearer()
    if not status:  # the server is gone: no connection
        with pytest.raises(auth.NoAnswer) as e:
            Token(OFFLINE, base + "/token").bearer()
    assert str(e.value) == message and len(calls) == 3


def test_a_refused_token_is_an_answer():
    calls = []
    with serve(iam(calls, status=400, body={"error": "invalid_grant"})) as base:
        with pytest.raises(AuthError) as e:
            Token(OFFLINE, base + "/token").bearer()
    assert not isinstance(e.value, auth.NoAnswer) and len(calls) == 1
