"""Quick checks before any download: resources, memory, CPU, writable dirs."""
import errno
import math
import os
import re
from pathlib import Path


L1_RESOURCES = ("DEM", "GMF", "IRI")


class PreflightError(Exception):
    pass


def _l1_resources(roots):
    """DEM, GMF and IRI of the first root with a DEM folder, else of the first root with any of them."""
    first = {}
    for root in roots:
        try:
            dirs = {p.name.upper(): p for p in Path(root).iterdir() if p.is_dir() and p.name.upper() in L1_RESOURCES}
        except OSError:
            continue
        if "DEM" in dirs:
            return dirs
        if dirs and not first:
            first = dirs
    return first


def find_resources(kind, roots):
    if kind == "L1":
        return _l1_resources(roots)
    names = ["FNF", "LCM", "CAL_AB"] if kind == "AGB" else ["FNF"]
    for root in roots:
        try:  # names in any case: Intellect keeps them in the work folder as fnf, lcm, cal_ab
            dirs = {p.name.upper(): p for p in Path(root).iterdir() if p.is_dir()}
        except OSError:
            continue
        if all(n in dirs for n in names):
            found = {n: dirs[n] if n == "FNF" else _aux_product(dirs[n], n) for n in names}
            return found | _l1_resources(roots) if kind == "L1C" else found
    layout = "\n".join(f"  bps-resources/{n}" for n in names)
    raise PreflightError(
        "Resource folders not found. Looked in: " + ", ".join(str(r) for r in roots)
        + f"\nExpected layout (folder names in upper or lower case):\n{layout}\n"
        "Mount it with: -v /path/to/bps-resources:/home/worker/resources:ro")


def _aux_product(folder, name):
    """BPS takes LCM and CAL_AB as the AUX product folder itself (BIO_AUX_..._CAL_AB_<start>_<end>_...),
    not the folder that holds it. With several, the one valid until the latest date."""
    pat = re.compile(rf"BIO_AUX_.*{name}_(\d{{8}}T\d{{6}})_(\d{{8}}T\d{{6}})_")
    try:
        found = sorted((m[2], m[1], p.name, p) for p in folder.iterdir() if p.is_dir() and (m := pat.match(p.name)))
    except OSError:
        found = []
    if not found:
        raise PreflightError(f"No {name} product in {folder}.\nPut the unzipped AUX product folder "
                             f"(BIO_AUX_..._{name}_<start>_<end>_...) inside it.")
    return found[-1][3]


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def memory_gb(root=Path("/")):
    root = Path(root)
    total = None
    meminfo = _read(root / "proc/meminfo")
    for line in (meminfo or "").splitlines():
        if line.startswith("MemTotal:"):
            total = int(line.split()[1]) * 1024
    limits = [total] if total else []
    for f in ("sys/fs/cgroup/memory.max", "sys/fs/cgroup/memory/memory.limit_in_bytes"):
        v = _read(root / f)
        if v and v.isdigit():
            n = int(v)
            # v1 reports a huge number when unlimited
            if total is None or n <= total:
                limits.append(n)
    if not limits:
        raise PreflightError("Cannot determine available memory")
    return min(limits) / 2**30


def cpus(root=Path("/")):
    n = len(os.sched_getaffinity(0))
    v = _read(Path(root) / "sys/fs/cgroup/cpu.max")
    if v:
        quota, period = v.split()[:2]
        if quota != "max":
            n = min(n, math.ceil(int(quota) / int(period)))
    return max(1, n)


SLACK = 0.95  # the container sees a little less than Docker's memory setting


def check_memory(kind, gb):
    if gb < 20 * SLACK:
        raise PreflightError(
            f"Docker has only {gb:.1f} GB of memory; BPS needs at least 20 GB.\n"
            "Mac: Docker Desktop > Settings > Resources > Memory.\n"
            "Windows: set memory= in %UserProfile%\\.wslconfig, then run: wsl --shutdown")
    if kind in ("L1", "L1C"):
        return []
    ref = 64 if kind == "AGB" else 30
    if gb < ref * SLACK:
        return [f"Memory is {gb:.1f} GB; {ref} GB is recommended for {kind}. The run continues."]
    return []


def check_writable(*dirs):
    for d in dirs:
        d = Path(d)
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".write_probe"
            probe.write_text("")
            probe.unlink()
        except OSError as e:
            if e.errno == errno.EROFS:
                hint = "Remove :ro from the my-run mount (-v ...:/home/worker/workDir)."
            else:
                hint = ('On Linux add --user "$(id -u):$(id -g)" to docker run '
                        "(with podman: --user 0:0), "
                        "and create my-run yourself before you start the container.")
            raise PreflightError(f"Folder {d} is not writable ({e.strerror}). {hint}") from None
