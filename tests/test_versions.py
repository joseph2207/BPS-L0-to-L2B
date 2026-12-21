from pathlib import Path
import subprocess
import sys
from pathlib import Path

from bpsrun.bpsfixes import FIXES
from bpsrun.buildcheck import CRS_CHECK
from bpsrun.versions import bps_env, load_manifest, tag_for

REPO = Path(__file__).resolve().parent.parent


def run_buildcheck(envs, tmp_path):
    out = tmp_path / "versions.json"
    r = subprocess.run([sys.executable, "-m", "bpsrun.buildcheck", "--envs-root", str(envs),
                        "--locks", str(REPO / "locks"), "--out", str(out)],
                       capture_output=True, text=True, cwd=REPO)
    return r, out


def test_tag_rule():
    assert [tag_for(v) for v in ("4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0")] == \
        ["04.42", "04.43", "04.44", "04.45", "04.50"]


def test_buildcheck_ok(envs_root, tmp_path):
    r, out = run_buildcheck(envs_root, tmp_path)
    assert r.returncode == 0, r.stderr
    m = load_manifest(out)
    assert {v: e["tag"] for v, e in m["versions"].items()} == {
        "4.4.2": "04.42", "4.4.3": "04.43", "4.4.4": "04.44", "4.4.5": "04.45", "4.5.0": "04.50"}
    assert all(Path(e["bin"]).is_absolute() for e in m["versions"].values())
    fixed = ["L2B FH quick-look mask (from BPS 4.5.0)", "L2B FD quick-look masks (from BPS 4.5.0)",
             "L1 framing orbit times (from BPS 4.5.0)", "L1 product orbit times (from BPS 4.5.0)",
             "stack calibration Doppler time (from BPS 4.5.0)"]
    assert {v: e["fixes"] for v, e in m["versions"].items()} == {
        "4.4.2": fixed, "4.4.3": fixed, "4.4.4": fixed, "4.4.5": fixed, "4.5.0": []}
    assert len(m["image"]["lock_sha256"]) == 64


def test_buildcheck_catches_bad_env(tmp_path):
    env = tmp_path / "envs" / "bps-4.4.5"
    for _, _, rel, _, new, places in FIXES:  # BPS code with the fixes already in, so the version check runs
        f = env / "lib" / "python3.12" / "site-packages" / "bps" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join([new] * places))
    exe = env / "bin" / "bps_l2a_processor"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\necho 'bps_l2a_processor, version 4.4.4'\n")
    exe.chmod(0o755)
    r, out = run_buildcheck(tmp_path / "envs", tmp_path)
    assert r.returncode != 0 and "4.4.5: bps_l2a_processor --version gave" in r.stderr
    assert not out.exists()


def test_bps_env_lets_bps_make_a_crs(envs_root):
    """Without the env's activation variables PROJ cannot open its database and BPS writes no GeoTIFF."""
    for env in sorted(envs_root.glob("bps-*")):
        r = subprocess.run([str(env / "bin" / "python"), "-I", "-c", CRS_CHECK],
                           env=bps_env(env), capture_output=True, text=True)
        assert r.returncode == 0, f"{env.name}: {r.stderr[-300:]}"


def test_bps_env_puts_the_framing_libraries_first(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/x")
    assert bps_env(Path("/e"))["LD_LIBRARY_PATH"] == "/e/lib/bps-l1-framing-processor-libs:/x"
    monkeypatch.delenv("LD_LIBRARY_PATH")
    assert bps_env(Path("/e"))["LD_LIBRARY_PATH"] == "/e/lib/bps-l1-framing-processor-libs"
