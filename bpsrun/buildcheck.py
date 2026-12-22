"""Build-time fixes and checks of every BPS env; writes the version manifest only if all pass.
The fixes (bpsrun.bpsfixes) are applied first, so the checks run on the code the image ships."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
import subprocess
import sys
from pathlib import Path

from . import bpsfixes
from . import auxread
from .joborder import KINDS, bps_parse, render, sample_values
from .l1cplan import stack_needs
from .versions import PROCESSORS, bps_env, tag_for

# BPS's own CRS helper: fails when PROJ cannot open its database (every GeoTIFF write needs it)
CRS_CHECK = ("from bps.transcoder.utils.gdal_utils import get_wgs84_wkt; "
             "get_wgs84_wkt(4979); get_wgs84_wkt(4326)")
# BPS's own stacking checks must accept exactly our forecast (argv[1]: JSON cases) and refuse 1 MB less
STACK_CHECK = """
import json, sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from bps.stack_processor.utils import memorycheck as mc


def accepts(check, *args):
    try:
        check(*args)
    except (mc.InsufficientMemoryAllocationError, mc.InsufficientDiskSpaceAllocationError):
        return False
    return True


bad = []
for n, d, azf, azf32, skp, skp32, ram, disk in json.loads(sys.argv[1]):
    stop = datetime(2026, 9, 15, 22, 13, 22) + timedelta(seconds=d)
    name = f"BIO_S1_SCS__1S_20260915T221322_{stop:%Y%m%dT%H%M%S}_T_G01_M05_C01_T029_F001_01_E2RNTI"
    pps = NS(azimuth_spectral_filtering=NS(azimuth_spectral_filtering_flag=azf, use_32bit_flag=azf32),
             skp_phase_calibration=NS(skp_phase_estimation_flag=skp, use_32bit_flag=skp32))

    def jo(r, s):
        return NS(input_stack=[Path(name)] * n, device_resources=NS(available_ram=r, available_space=s))

    got = (accepts(mc.raise_if_memory_allocated_is_insufficient, jo(ram, disk), pps),
           accepts(mc.raise_if_memory_allocated_is_insufficient, jo(ram - 1, disk), pps),
           accepts(mc.raise_if_disk_memory_allocated_is_insufficient, jo(ram, disk)),
           accepts(mc.raise_if_disk_memory_allocated_is_insufficient, jo(ram, disk - 1)))
    if got != (True, False, True, False):
        bad.append([n, d, azf, azf32, skp, skp32, ram, disk])
if bad:
    sys.exit(f"{len(bad)} cases, first [n, s, azf, azf32, skp, skp32, ram, disk] = {bad[0]}")
"""
# kind -> module whose EXPECTED_PROCESSOR_VERSION the version's translator checks
TRANSLATE = {**{k: f"bps.{p}.core.translate_job_order" for k, p in (
    ("L2A", "l2a_processor"), ("FH", "l2b_fh_processor"), ("FD", "l2b_fd_processor"),
    ("AGB", "l2b_agb_processor"), ("L1F", "l1_framing_processor"))},
    "L1": "bps.l1_processor.processor_interface.translate_job_order",
    "STA": "bps.stack_processor.interface.external.translate_job_order"}
# set by today's glib and libxml2 activation; today's runs work without them
IGNORED_VARS = {"IFS", "XDG_DATA_DIRS", "XML_CATALOG_FILES"}


def activate_vars(env: Path) -> set[str]:
    """Names exported by the env's conda activation scripts (the name may be quoted)."""
    names = set()
    for f in (env / "etc" / "conda" / "activate.d").glob("*.sh"):
        names.update(re.findall(r"^\s*export\s+[\"']?([A-Za-z_][A-Za-z0-9_]*)", f.read_text(errors="replace"), re.M))
    return names


def unexpected_vars(env: Path) -> set[str]:
    """Activation variables bps_env does not set (and that are not known to be harmless).
    bps_env runs on an empty base, so the ambient environment of the build cannot count as ours."""
    ours = set(bps_env(env, base={}))
    return {v for v in activate_vars(env) - ours - IGNORED_VARS
            if not v.startswith("_CONDA_") and not v.endswith("_CONDA_BACKUP")}


def bps_elf_files(env: Path) -> list[Path]:
    """ELF files of the env's bps-* packages."""
    found = []
    for meta in sorted((env / "conda-meta").glob("bps-*.json")):
        for rel in json.loads(meta.read_text()).get("files", []):
            f = env / rel
            if f.is_file() and not f.is_symlink() and f.open("rb").read(4) == b"\x7fELF":
                found.append(f)
    return found


def ldd_env(env: Path, f: Path) -> dict[str, str]:
    """Environment to run ldd on f in. The env's python has DT_RPATH $ORIGIN/../lib, which the loader also
    searches for the dependencies of the libraries python loads (e.g. conda's libgomp for the framing
    libraries, whose own RPATH is $ORIGIN only), so shared libraries get <env>/lib; executables do not."""
    e = bps_env(env)
    if ".so" in f.name:
        e["LD_LIBRARY_PATH"] += f":{env}/lib"
    return e


def check_env(env: Path, version: str) -> None:
    """Raise RuntimeError naming the version on the first failed check."""
    tag = tag_for(version)
    py = env / "bin" / "python"
    for kind in PROCESSORS:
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
        if kind not in KINDS:
            continue  # the stack processor has no JobOrder kind yet
        err = bps_parse(py, kind, render(kind, sample_values(kind, tag)))
        if err:
            raise RuntimeError(f"{version}: BPS {kind} parser rejects our JobOrder: {err}")
    r = subprocess.run([str(py), "-I", "-c", "import bps.l1_framing_processor.orbit.loader"],
                       capture_output=True, text=True, env=bps_env(env))
    if r.returncode:
        raise RuntimeError(f"{version}: framing libraries do not load: {r.stderr.strip()[-300:]}")
    for f in bps_elf_files(env):
        r = subprocess.run(["ldd", str(f)], capture_output=True, text=True, env=ldd_env(env, f))
        if "not found" in r.stdout:
            missing = [ln.strip() for ln in r.stdout.splitlines() if "not found" in ln]
            raise RuntimeError(f"{version}: {f.relative_to(env)} has missing libraries: {missing}")
    if extra := unexpected_vars(env):
        raise RuntimeError(f"{version}: activation sets variables the runner does not: {sorted(extra)}")
    for kind in ("AUX_INS___", "AUX_PP1___", "AUX_PPS___", "FNF"):
        r = auxread.read_aux(py, kind, env / "no-such-product", version)
        if "import_error" in r:
            raise RuntimeError(f"{version}: no {kind} reader: {r['import_error']}")
    cases = [[n, d, *flags, *stack_needs(n, d, *flags)]
             for n, d in ((2, 20), (3, 21), (7, 21), (8, 33))
             for flags in itertools.product((False, True), repeat=4)]
    r = subprocess.run([str(py), "-I", "-c", STACK_CHECK, json.dumps(cases)], capture_output=True, text=True,
                       env=bps_env(env))
    if r.returncode:
        raise RuntimeError(f"{version}: stack forecast differs from BPS: {r.stderr.strip()[-300:]}")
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
    ap.add_argument("--image-name", default="ghcr.io/joseph2207/bps-l0-l2b")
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
        print(f"ok {v}: 7 processors, tags, JobOrder parsers, framing libraries, ldd, activation, AUX and FNF readers, stack forecast, CRS"
              + (f"; fixes: {', '.join(fixes)}" if fixes else ""))
        versions[v] = {"tag": tag_for(v), "bin": str((env / "bin").resolve()), "fixes": fixes,
                          "processors": sorted(PROCESSORS.values())}
    h = hashlib.sha256()
    for f in sorted(a.locks.glob("*.lock")):
        h.update(f.read_bytes())
    a.out.write_text(json.dumps({"versions": versions, "image": {
        "name": a.image_name, "tag": a.image_tag, "commit": a.commit, "lock_sha256": h.hexdigest()}}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
