import io
import zipfile
import zlib

import pytest

from bpsrun import download
from bpsrun.auth import AuthError, NoAnswer
from bpsrun.download import DownloadError, cleanup_partial, done_dir, fetch, remove
from tests.fakeserver import serve

SECRET = "TOKEN-SECRET-abc"


class FakeToken:
    def __init__(self):
        self.invalidated = 0

    def bearer(self):
        return SECRET

    def invalidate(self):
        self.invalidated += 1


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(download, "BACKOFF", 0)


def make_zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return b.getvalue()


def send(h, status=200, body=b"", ctype="application/zip"):
    h.send_response(status)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def prod(base, data, pid="P1"):
    return {"id": pid, "href": base + "/f.zip", "size": len(data), "collection": "c", "start": "s"}


def test_ok_and_cached(tmp_path):
    data = make_zip({"a/x.txt": "hi"})
    hits = []
    auth = []

    def h(r):
        hits.append(1)
        auth.append(r.headers["Authorization"])
        send(r, body=data)

    with serve({("GET", "/f.zip"): h}) as base:
        p = prod(base, data)
        out = fetch(p, tmp_path, FakeToken())
        assert out == tmp_path / "P1"
        assert (out / "x.txt").read_text() == "hi"
        assert (tmp_path / "P1.complete").exists()
        assert not (tmp_path / "P1.zip.part").exists()
        assert fetch(p, tmp_path, FakeToken()) == out
    assert len(hits) == 1 and auth == [f"Bearer {SECRET}"]
    remove(tmp_path, "P1")
    assert done_dir(tmp_path, "P1") is None and not (tmp_path / "P1").exists()


def test_401_refresh(tmp_path):
    data = make_zip({"x": "1"})
    n = []

    def h(r):
        n.append(1)
        send(r, 401, b"no") if len(n) == 1 else send(r, body=data)

    t = FakeToken()
    with serve({("GET", "/f.zip"): h}) as base:
        fetch(prod(base, data), tmp_path, t)
    assert t.invalidated == 1


def test_double_401(tmp_path):
    t = FakeToken()
    with serve({("GET", "/f.zip"): lambda r: send(r, 401, b"no")}) as base:
        with pytest.raises(DownloadError, match="token") as e:
            fetch(prod(base, b"x"), tmp_path, t)
    assert SECRET not in str(e.value) and t.invalidated == 2


def test_html_200_rejected(tmp_path):
    with serve({("GET", "/f.zip"): lambda r: send(r, body=b"<html>", ctype="text/html; charset=utf-8")}) as base:
        with pytest.raises(DownloadError, match="login page"):
            fetch(prod(base, b"<html>"), tmp_path, FakeToken())
    assert list(tmp_path.iterdir()) == []


def fetch_from(handler, dest):
    with serve({("GET", "/f.zip"): handler}) as base:
        return fetch(prod(base, b"x"), dest, FakeToken())


def always(status, body=b"no", ctype="text/plain"):
    return lambda r: send(r, status, body, ctype)


def test_403_is_refused(tmp_path):
    with pytest.raises(download.Refused, match="HTTP 403"):
        fetch_from(always(403), tmp_path)


def test_login_page_is_refused(tmp_path):
    with pytest.raises(download.Refused, match="login page"):
        fetch_from(always(200, b"<html>", "text/html"), tmp_path)


def test_double_401_is_refused(tmp_path):
    with pytest.raises(download.Refused, match="rejected twice"):
        fetch_from(always(401), tmp_path)


def test_404_is_not_refused(tmp_path):
    with pytest.raises(DownloadError) as e:
        fetch_from(always(404), tmp_path)
    assert not isinstance(e.value, download.Refused)


def test_truncated(tmp_path):
    data = make_zip({"x": "1"})
    n = []

    def h(r):
        n.append(1)
        send(r, body=data[:-5])

    with serve({("GET", "/f.zip"): h}) as base:
        with pytest.raises(DownloadError, match="P1") as e:
            fetch(prod(base, data), tmp_path, FakeToken())
    assert len(n) == 5 and SECRET not in str(e.value)
    assert list(tmp_path.iterdir()) == []


def test_corrupt_zip(tmp_path):
    data = bytearray(make_zip({"x": "hello world" * 50}))
    data[40] ^= 0xFF  # inside the stored payload, size unchanged
    with serve({("GET", "/f.zip"): lambda r: send(r, body=bytes(data))}) as base:
        with pytest.raises(DownloadError):
            fetch(prod(base, data), tmp_path, FakeToken())
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("files", [{"other/file": "1"}, {"file": "1"}])
def test_zip_layouts(tmp_path, files):
    data = make_zip(files)
    with serve({("GET", "/f.zip"): lambda r: send(r, body=data)}) as base:
        out = fetch(prod(base, data), tmp_path / "d", FakeToken())
    assert (out / "file").read_text() == "1"
    assert not (tmp_path / "d" / "P1.tmp").exists()


def test_zip_dotdot(tmp_path):
    data = make_zip({"../evil": "x", "ok": "y"})
    dest = tmp_path / "d"
    with serve({("GET", "/f.zip"): lambda r: send(r, body=data)}) as base:
        out = fetch(prod(base, data), dest, FakeToken())
    assert not (tmp_path / "evil").exists()
    assert {p.name for p in tmp_path.iterdir()} == {"d"}
    assert {p.name for p in out.rglob("*") if p.is_file()} == {"evil", "ok"}


def test_cleanup_partial(tmp_path):
    (tmp_path / "A.zip.part").write_text("x")
    (tmp_path / "B.tmp").mkdir()
    (tmp_path / "B.tmp" / "f").write_text("x")
    (tmp_path / "C").mkdir()
    (tmp_path / "D").mkdir()
    (tmp_path / "D.complete").write_text("")
    cleanup_partial(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["D", "D.complete"]
    cleanup_partial(tmp_path / "missing")


class FailingToken(FakeToken):
    """bearer() raises the errors in turn, then answers."""

    def __init__(self, *errors):
        super().__init__()
        self.errors, self.calls = list(errors), 0

    def bearer(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return SECRET


def test_a_login_that_does_not_answer_is_tried_like_a_network_error(tmp_path):
    data = make_zip({"x": "1"})
    busy = NoAnswer("MAAP IAM returned HTTP 503. Try again later.")
    with serve({("GET", "/f.zip"): lambda r: send(r, body=data)}) as base:
        assert (fetch(prod(base, data), tmp_path / "a", FailingToken(busy, busy)) / "x").read_text() == "1"
        with pytest.raises(DownloadError) as e:
            fetch(prod(base, data), tmp_path / "b", FailingToken(*[busy] * 5))
    assert str(e.value) == "P1: download failed after 5 attempts: MAAP IAM returned HTTP 503. Try again later."
    assert not isinstance(e.value, download.Refused) and list((tmp_path / "b").iterdir()) == []


def test_an_expired_token_fails_at_once(tmp_path):
    token = FailingToken(AuthError("Your MAAP token is invalid or expired (HTTP 400). Get a new token."))
    with pytest.raises(DownloadError) as e:
        fetch(prod("http://127.0.0.1:9", b"x"), tmp_path, token)
    assert str(e.value) == "P1: Your MAAP token is invalid or expired (HTTP 400). Get a new token."
    assert token.calls == 1


@pytest.mark.parametrize("error", [zlib.error, EOFError])
def test_a_damaged_zip_is_downloaded_again(tmp_path, monkeypatch, error):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("x", "hello world " * 50)
    data = b.getvalue()
    first = data
    if error is zlib.error:
        first = data[:31] + b"\xff" + data[32:]  # the first deflated byte: an invalid block type
        with pytest.raises(zlib.error):
            zipfile.ZipFile(io.BytesIO(first)).testzip()
    else:
        test, errors = zipfile.ZipFile.testzip, [EOFError()]

        def cut(z):
            if errors:
                raise errors.pop()
            return test(z)
        monkeypatch.setattr(zipfile.ZipFile, "testzip", cut)
    replies = [first, data]
    with serve({("GET", "/f.zip"): lambda r: send(r, body=replies.pop(0))}) as base:
        out = fetch(prod(base, data), tmp_path, FakeToken())
    assert (out / "x").read_text() == "hello world " * 50 and not replies
