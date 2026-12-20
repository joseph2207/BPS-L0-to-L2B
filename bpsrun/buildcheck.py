"""Build-time fixes and checks of every BPS env; writes the version manifest only if all pass.
The fixes (bpsrun.bpsfixes) are applied first, so the checks run on the code the image ships."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from . import bpsfixes
from .joborder import KINDS, bps_parse, render, sample_values
from .versions import PROCESSORS, bps_env, tag_for

# BPS's own CRS helper: fails when PROJ cannot open its database (every GeoTIFF write needs it)
CRS_CHECK = ("from bps.transcoder.utils.gdal_utils import get_wgs84_wkt; "
             "get_wgs84_wkt(4979); get_wgs84_wkt(4326)")
# kind -> module whose EXPECTED_PROCESSOR_VERSION the version's translator checks
TRANSLATE = {**{k: f"bps.{p}.core.translate_job_order" for k, p in (
    ("L2A", "l2a_processor"), ("FH", "l2b_fh_processor"), ("FD", "l2b_fd_processor"),
    ("AGB", "l2b_agb_processor"), ("L1F", "l1_framing_processor"))},
    "L1": "bps.l1_processor.processor_interface.translate_job_order"}


def check_env(env: Path, version: str) -> None:
    """Raise RuntimeError naming the version on the first failed check."""
    tag = tag_for(version)
    py = env / "bin" / "python"
    for kind in KINDS:
        exe = env / "bin" / PROCESSORS[kind]
        try:
            r = subprocess.run([str(exe), "--version"], capture_output=True, text=True)
        except OSError as e:
            raise RuntimeError(f"{version}: cannot run {exe.name}: {e}") from None
        out = r.stdout.strip()
        if r.returncode or not out.endswith(f"version {version}"):
            raise RuntimeError(f"{version}: {exe.name} --version gave {out!r} "
                               f"(exit {r.returncode}), expected 'version {version}'")
        # BPS 4.4.x rejects a JobOrder whose Processor_Version is not its tag; 4.5.0 checks no version ("-")
        code = (f"import {TRANSLATE[kind]} as m; "
                "print(getattr(m, 'EXPECTED_PROCESSOR_VERSION', '-'))")
        r = subprocess.run([str(py), "-I", "-c", code], capture_output=True, text=True)
        got = r.stdout.strip()
        if r.returncode or got not in (tag, "-"):
            raise RuntimeError(f"{version}: {kind} EXPECTED_PROCESSOR_VERSION is {got!r}, "
                               f"expected {tag!r} {r.stderr.strip()[-200:]}")
        err = bps_parse(py, kind, render(kind, sample_values(kind, tag)))
        if err:
            raise RuntimeError(f"{version}: BPS {kind} parser rejects our JobOrder: {err}")
    r = subprocess.run([str(py), "-I", "-c", CRS_CHECK], capture_output=True, text=True,
                       env=bps_env(env))
    if r.returncode:
        raise RuntimeError(f"{version}: BPS cannot make a CRS with the runner's env "
                           f"(PROJ database): {r.stderr.strip()[-300:]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--envs-root", type=Path, required=True)
    ap.add_argument("--locks", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--image-tag", default="dev")
    ap.add_argument("--commit", default="unknown")
    a = ap.parse_args(argv)
    envs = sorted(a.envs_root.glob("bps-*"))
    if not envs:
        print(f"FAIL: no bps-* envs in {a.envs_root}", file=sys.stderr)
        return 1
    versions = {}
    for env in envs:
        v = env.name[4:]
        try:
            fixes = bpsfixes.apply(env, v)
            check_env(env, v)
        except RuntimeError as e:
            print(f"FAIL: {e}", file=sys.stderr)
            return 1
        print(f"ok {v}: --version, tag, JobOrder parsers, CRS (PROJ database)"
              + (f"; fixes: {', '.join(fixes)}" if fixes else ""))
        versions[v] = {"tag": tag_for(v), "bin": str((env / "bin").resolve()), "fixes": fixes}
    h = hashlib.sha256()
    for f in sorted(a.locks.glob("*.lock")):
        h.update(f.read_bytes())
    a.out.write_text(json.dumps({"versions": versions, "image": {
        "tag": a.image_tag, "commit": a.commit, "lock_sha256": h.hexdigest()}}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
