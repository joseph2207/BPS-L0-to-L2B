"""Download each stack once, run L2A per stack and L2B per tile or block, write the report.
Every finished step leaves a .complete JSON marker so a rerun skips it."""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bpsrun import download, joborder, versions
from bpsrun.auth import Token
from bpsrun.config import Config
from bpsrun.plan import _write

RAM_SHARE = 0.9  # ram_mb given to BPS = container memory limit x RAM_SHARE (Task 12)
NEED_GB = {"L2A": 30, "FH": 30, "FD": 30, "AGB": 64}
L2A_TYPES = ("FP_FH__L2A", "FP_GN__L2A", "FP_FD__L2A")  # FD only in INTERFEROMETRIC
NEEDS = {"FH": "FP_FH__L2A", "FD": "FP_FD__L2A", "AGB": "FP_GN__L2A"}
L2B_GLOB = {"FH": "BIO_FP_FH__L2B_*", "FD": "BIO_FP_FD__L2B_*", "AGB": "BIO_FP_AGB_L2B_*"}
TILE_RE = re.compile(r"_T([NS]\d\d[EW]\d{3})_")


class RunError(Exception):
    """Message is shown to the user as is."""


@dataclass
class Context:
    cfg: Config
    plan: dict
    in_dir: Path
    out_dir: Path
    resources: dict[str, Path]
    bin_dir: Path
    tag: str
    cpu: int
    ram_mb: int
    token: Token
    log: logging.Logger
    work_root: Path = Path("/tmp/bpswork")


def ver_dir(ctx: Context) -> Path:
    return ctx.out_dir / f"v{ctx.cfg.bps_version}"


def run_processor(exe: Path, joborder: Path, work: Path, log_path: Path) -> int:
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        with open(log_path, "wb") as f:
            proc = subprocess.Popen([str(exe), "--working-dir", str(work), str(joborder)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                    env=versions.bps_env(exe.parent.parent))
            try:
                return proc.wait()
            except KeyboardInterrupt:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def explain(code: int, ram_mb: int, log_path: Path, need_gb: int = 30) -> str:
    if code in (137, -9):  # -9: killed by SIGKILL, which is what the OOM killer sends
        return (f"BPS ran out of memory (limit {ram_mb / RAM_SHARE / 1024:.0f} GB, "
                f"needs about {need_gb} GB); raise Docker's memory.")
    errors: deque[str] = deque(maxlen=5)
    try:
        with open(log_path, errors="replace") as f:
            errors.extend(line.rstrip() for line in f if "ERROR" in line)
    except OSError:
        pass
    head = "BPS reported a failure" if code == 128 else f"BPS exited with code {code}"
    return "\n".join([f"{head}; see {log_path}", *errors])


def _fresh(d: Path) -> None:
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)


def _marker(d: Path, inputs: list[str]) -> dict | None:
    """d's .complete if it was made from these inputs; a torn or stale marker counts as absent."""
    try:
        m = json.loads((d / ".complete").read_text())
    except (OSError, ValueError):
        return None
    return m if m.get("inputs") == inputs else None


def _sta(ctx: Context, sid: str) -> list[str]:
    return sorted(p["id"] for p in ctx.plan["stacks"][sid]["products"])


def _common(ctx: Context, out: Path) -> dict:
    v = {"VERSION": ctx.tag, "CPU_CORES": str(ctx.cpu), "RAM_MB": str(ctx.ram_mb),
         "OUTPUT_DIR": str(out), "BASELINE": ctx.cfg.baseline}
    v.update({f"PATH_{k}": str(ctx.in_dir / "AUX" / p["id"]) for k, p in ctx.plan["aux"].items()})
    return v


def _run(ctx: Context, kind: str, name: str, values: dict) -> str | None:
    """Write the JobOrder, run the processor; None on exit 0, else the user message."""
    vd = ver_dir(ctx)
    jo, log = vd / "joborders" / f"{name}.xml", vd / "logs" / f"{name}.log"
    jo.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    jo.write_text(joborder.render(kind, values), encoding="utf-8")
    ctx.log.info("Running %s (log: %s)", name, log)
    code = run_processor(ctx.bin_dir / versions.PROCESSORS[kind], jo, ctx.work_root / name, log)
    return None if code == 0 else explain(code, ctx.ram_mb, log, NEED_GB[kind])


def l2a(ctx: Context, stack_id: str) -> dict:
    """The marker records what BPS made; the status is judged against this run's output."""
    out = ver_dir(ctx) / "L2A" / stack_id
    if not (m := _marker(out, sta := _sta(ctx, stack_id))):
        s = ctx.plan["stacks"][stack_id]
        prev = s["prev_fd"]
        v = _common(ctx, out) | {
            "PATH_FNF": str(ctx.resources["FNF"]),
            "TYPE_STA1S": f"{s['swath']}_STA__1S",
            "LIST_OF_STA_FILES": [str(ctx.in_dir / "L1C" / stack_id / p["id"]) for p in s["products"]],
            "PREVIOUS_FD_INPUT": joborder.fd_input_block(
                str(ctx.in_dir / "L2A_PREV" / prev["id"]) if prev else None),
        }
        _fresh(out)
        if (err := _run(ctx, "L2A", f"L2A_{stack_id}", v)):
            ctx.log.info("L2A %s: failed %s", stack_id, err)
            return {"status": "failed", "products": {}, "message": err}
        types = L2A_TYPES if ctx.cfg.mission_phase == "INTERFEROMETRIC" else L2A_TYPES[:2]
        m = {"inputs": sta,
             "products": {t: str(p) for t in types if (p := next(out.glob(f"BIO_{t}_*"), None))}}
        _write(out / ".complete", m)
    need, found = NEEDS[ctx.cfg.desired_output], m["products"]
    if not found:
        r = {"status": "no_data", "products": {},
             "message": "BPS finished without output (no forest or no data here)."}
    elif need in found:
        r = {"status": "done", "products": found, "message": ""}
    else:
        r = {"status": "failed", "products": found, "message": f"BPS finished without {need}."}
    ctx.log.info("L2A %s: %s %s", stack_id, r["status"], r["message"])
    return r


def l2b(ctx: Context, target: dict, l2a_results: dict[str, dict]) -> dict:
    kind = ctx.cfg.desired_output
    out = ver_dir(ctx) / f"L2B_{kind}" / target["id"]
    r = {"id": target["id"], "kind": target["kind"], "status": "no_data", "products": [],
         "stacks": target["stacks"], "message": ""}
    need = NEEDS[kind]
    bad = [s for s in target["stacks"] if l2a_results[s]["status"] == "failed"]
    files = [l2a_results[s]["products"][need] for s in target["stacks"]
             if l2a_results[s]["status"] == "done"]  # no_data members add nothing
    if bad:
        r.update(status="failed", message=f"Stack(s) failed: {', '.join(bad)}")
    elif not files:
        r["message"] = f"No stack has a {need} product."
    elif (m := _marker(out, sorted(files))):
        return m["result"]
    else:
        v = _common(ctx, out)
        if kind == "AGB":
            v |= {"CENTRAL_TILE_ID": target["id"], "LIST_OF_L2A_GN_FILES": files,
                  "PATH_LCM": str(ctx.resources["LCM"]), "PATH_CAL_AB": str(ctx.resources["CAL_AB"])}
        else:
            v |= {"TILE_ID": target["id"], "LIST_OF_L2A_FILES": files}
        _fresh(out)
        err = _run(ctx, kind, f"L2B_{kind}_{target['id']}", v)
        paths = sorted(str(p) for p in out.glob(L2B_GLOB[kind]))
        if kind == "AGB":
            tiles = [(m[1] if (m := TILE_RE.search(Path(p).name)) else None) for p in paths]
            paths = [{"path": p, "tile": t, "in_aoi": t in target["aoi_tiles"]}
                     for p, t in zip(paths, tiles)]
        if err:
            r.update(status="failed", message=err)
        elif paths:
            r.update(status="done", products=paths)
        else:
            r["message"] = "BPS finished without output (no forest or no data here)."
        if r["status"] != "failed":
            _write(out / ".complete", {"inputs": sorted(files), "result": r})
    ctx.log.info("L2B %s %s: %s %s", kind, target["id"], r["status"], r["message"])
    return r


def _download(ctx: Context, sid: str) -> str | None:
    """Fetch a stack's L1C and previous FD; None when ready, else why it failed."""
    if _marker(ver_dir(ctx) / "L2A" / sid, _sta(ctx, sid)):
        return None
    s, dest = ctx.plan["stacks"][sid], ctx.in_dir / "L1C" / sid
    download.cleanup_partial(dest)
    ctx.log.info("Downloading stack %s (%d products)", sid, len(s["products"]))
    try:
        for p in s["products"]:
            download.fetch(p, dest, ctx.token)
        if s["prev_fd"]:
            download.fetch(s["prev_fd"], ctx.in_dir / "L2A_PREV", ctx.token)
    except download.DownloadError as e:
        ctx.log.error("Stack %s: %s", sid, e)
        return f"Download failed: {e}"
    return None


def _stack(ctx: Context, sid: str, err: str | None) -> dict:
    r = {"status": "failed", "products": {}, "message": err} if err else l2a(ctx, sid)
    if r["status"] != "failed" and not ctx.cfg.keep_l1c:
        shutil.rmtree(ctx.in_dir / "L1C" / sid, ignore_errors=True)
    return r


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_all(ctx: Context) -> dict:
    cfg, plan = ctx.cfg, ctx.plan
    image = versions.load_manifest().get("image", {})
    start, secs, t = _now(), {}, time.monotonic()
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    download.cleanup_partial(ctx.in_dir / "AUX")
    download.cleanup_partial(ctx.in_dir / "L2A_PREV")
    try:
        for p in plan["aux"].values():
            download.fetch(p, ctx.in_dir / "AUX", ctx.token)
    except download.DownloadError as e:
        raise RunError(f"Could not download the AUX files: {e}") from None
    secs["aux"], t = round(time.monotonic() - t, 1), time.monotonic()

    order = sorted(plan["stacks"])
    err = _download(ctx, order[0])
    res = {order[0]: _stack(ctx, order[0], err)}
    if res[order[0]]["status"] == "failed":  # first-stack gate
        what = "Could not download" if err else f"BPS {cfg.bps_version} could not process"
        raise RunError(f"{what} the first stack {order[0]}, so the run stops. "
                       f"{res[order[0]]['message']}")
    # ponytail: non-daemon worker; on Ctrl-C the process exits only after the
    # in-flight download ends (docker stop's SIGKILL cuts it; .part is cleaned on rerun)
    ex = ThreadPoolExecutor(max_workers=1)
    try:
        rest = order[1:]
        nxt = ex.submit(_download, ctx, rest[0]) if rest else None
        for i, sid in enumerate(rest):
            err = nxt.result()
            nxt = ex.submit(_download, ctx, rest[i + 1]) if i + 1 < len(rest) else None
            res[sid] = _stack(ctx, sid, err)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    secs["stacks"], t = round(time.monotonic() - t, 1), time.monotonic()

    targets = [l2b(ctx, tg, res) for tg in plan["targets"]]
    secs["l2b"] = round(time.monotonic() - t, 1)
    rep = {"bps_version": cfg.bps_version, "tag": ctx.tag, "image": image,
           "inputs": cfg.public_dict(), "aux": {k: p["id"] for k, p in plan["aux"].items()},
           "stacks": res, "targets": targets,
           "timings": {"start": start, "end": _now(), "seconds": secs}}
    rep["exit_code"] = exit_code(rep)
    (ctx.out_dir / "run_report.json").write_text(json.dumps(rep, indent=2))
    return rep


def exit_code(report: dict) -> int:
    st = [t["status"] for t in report["targets"]]
    if "failed" not in st:
        return 0
    return 2 if "done" in st else 1
