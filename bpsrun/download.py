"""Download one MAAP product zip and leave it extracted as dest/<id> + dest/<id>.complete."""
import shutil
import time
import zipfile
import zlib
from pathlib import Path

import requests

from bpsrun.auth import AuthError, NoAnswer

BACKOFF = 2
ATTEMPTS = 5
CHUNK = 8 * 1024 * 1024


class DownloadError(Exception):
    pass


class Refused(DownloadError):
    """The catalogue refused the download: token rejected twice, HTTP 403 or an HTML login page."""


class _Retry(Exception):
    pass


def done_dir(dest: Path, product_id: str) -> Path | None:
    return dest / product_id if (dest / f"{product_id}.complete").exists() else None


def _rm(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def remove(dest: Path, product_id: str) -> None:
    _rm(dest / product_id)
    _rm(dest / f"{product_id}.complete")


def cleanup_partial(dest: Path) -> None:
    if not dest.is_dir():
        return
    for p in dest.iterdir():
        if p.name.endswith((".part", ".tmp")):
            _rm(p)
        elif p.is_dir() and not (dest / f"{p.name}.complete").exists():
            _rm(p)


def _attempt(p, dest, token, part, tmp):
    """One download+check+extract. Raises _Retry on a check failure, DownloadError on a 401 repeat handled by caller."""
    pid = p["id"]
    try:
        bearer = token.bearer()
    except NoAnswer as e:
        raise _Retry(str(e)) from None
    except AuthError as e:
        raise DownloadError(f"{pid}: {e}") from None
    try:
        r = requests.get(p["href"], headers={"Authorization": f"Bearer {bearer}"}, stream=True, timeout=(30, 300))
    except requests.RequestException as e:
        raise _Retry(f"network error ({type(e).__name__})") from None
    with r:
        if r.status_code == 401:
            token.invalidate()
            raise _Retry("401")
        if r.status_code != 200:
            raise _Retry(f"HTTP {r.status_code}")
        if "text/html" in r.headers.get("Content-Type", "").lower():
            raise _Retry("got an HTML login page instead of a zip")
        n = 0
        try:
            with part.open("wb") as f:
                for chunk in r.iter_content(CHUNK):
                    f.write(chunk)
                    n += len(chunk)
        except requests.RequestException as e:
            raise _Retry(f"network error ({type(e).__name__})") from None
    if p.get("size") is not None and n != p["size"]:
        raise _Retry(f"size {n} does not match expected {p['size']}")
    try:
        with zipfile.ZipFile(part) as z:
            if z.testzip() is not None:
                raise _Retry("corrupt zip")
            _rm(tmp)
            z.extractall(tmp)  # py3.12 strips '..' and absolute paths; tmp keeps it contained anyway
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise _Retry("not a valid zip") from None
    kids = list(tmp.iterdir())
    src = kids[0] if len(kids) == 1 and kids[0].is_dir() else tmp
    final = dest / pid
    _rm(final)
    src.rename(final)
    _rm(tmp)
    (dest / f"{pid}.complete").write_text("")
    part.unlink(missing_ok=True)
    return final


def fetch(p, dest: Path, token) -> Path:
    pid = p["id"]
    if (d := done_dir(dest, pid)):
        return d
    dest.mkdir(parents=True, exist_ok=True)
    part, tmp = dest / f"{pid}.zip.part", dest / f"{pid}.tmp"
    prev_401 = False
    why = ""
    for n in range(ATTEMPTS):
        try:
            return _attempt(p, dest, token, part, tmp)
        except _Retry as e:
            why = str(e)
            if why == "401":
                if prev_401:
                    raise Refused(f"{pid}: the access token was rejected twice (HTTP 401)") from None
                prev_401 = True
            else:
                prev_401 = False
            _rm(part)
            _rm(tmp)
            if n < ATTEMPTS - 1:
                time.sleep(BACKOFF * 2 ** n)
        except BaseException:
            _rm(part)
            _rm(tmp)
            raise
    msg = f"{pid}: download failed after {ATTEMPTS} attempts: {why}"
    raise (Refused if why == "HTTP 403" or "login page" in why else DownloadError)(msg) from None
