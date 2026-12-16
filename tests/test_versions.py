import subprocess
import sys
from pathlib import Path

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
    assert [tag_for(v) for v in ("4.4.2", "4.4.3", "4.4.4", "4.4.5")] == \
        ["04.42", "04.43", "04.44", "04.45"]


def test_buildcheck_ok(envs_root, tmp_path):
    r, out = run_buildcheck(envs_root, tmp_path)
    assert r.returncode == 0, r.stderr
    m = load_manifest(out)
    assert {v: e["tag"] for v, e in m["versions"].items()} == {
        "4.4.2": "04.42", "4.4.3": "04.43", "4.4.4": "04.44", "4.4.5": "04.45"}
    assert all(Path(e["bin"]).is_absolute() for e in m["versions"].values())
    assert len(m["image"]["lock_sha256"]) == 64


def test_buildcheck_catches_bad_env(tmp_path):
    exe = tmp_path / "envs" / "bps-4.4.5" / "bin" / "bps_l2a_processor"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\necho 'bps_l2a_processor, version 4.4.4'\n")
    exe.chmod(0o755)
    r, out = run_buildcheck(tmp_path / "envs", tmp_path)
    assert r.returncode != 0 and "4.4.5" in r.stderr + r.stdout
    assert not out.exists()


def test_bps_env_lets_bps_make_a_crs(envs_root):
    """Without the env's activation variables PROJ cannot open its database and BPS writes no GeoTIFF."""
    for env in sorted(envs_root.glob("bps-*")):
        r = subprocess.run([str(env / "bin" / "python"), "-I", "-c", CRS_CHECK],
                           env=bps_env(env), capture_output=True, text=True)
        assert r.returncode == 0, f"{env.name}: {r.stderr[-300:]}"
