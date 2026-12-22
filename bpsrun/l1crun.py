"""L1C: the start checks (AUX_PPS, FNF, memory), the STA_P run that stacks the SCS__1S of every date of a frame,
and the grouping of a pass's L1 results into stacks."""
from __future__ import annotations

import math
import shutil
from datetime import datetime
from pathlib import Path

from bpsrun import auxread, catalogue, frames
from bpsrun.l1cplan import stack_dates, stack_needs
from bpsrun.l1run import _marker, _stamp, first_readable, not_valid
from bpsrun.plan import _write
from bpsrun.preflight import PreflightError
from bpsrun.runner import RAM_SHARE, Context, RunError, _fresh, _run, ver_dir

OVERLAP_MIN = 0.7
NO_FNF = "Could not retrieve any FNF mask"


def pps_dates(plan: dict) -> dict[str, list[datetime]]:
    """Unit id (L1A stack or pass) to its dates."""
    dates = {sid: [p["start"] for p in s["products"]] for sid, s in plan["l1a"].items()}
    dates |= {pid: [e["raw0s"]["start"] for e in ps["cycles"]] for pid, ps in plan["passes"].items()}
    return {uid: sorted(map(catalogue._utc, d)) for uid, d in dates.items()}


def choose_pps(ctx: Context) -> dict[str, dict]:
    """Per unit, the AUX_PPS the BPS version can read, with its stacking flags."""
    kind, cache, out = "AUX_PPS___", {}, {}
    for uid, dates in sorted(pps_dates(ctx.plan).items()):
        cands = catalogue.rank_aux(ctx.plan["aux_candidates"][kind], ctx.cfg.baseline, dates)
        p, r = first_readable(ctx, cache, kind, cands)
        bad = [t for t in dates if not catalogue._utc(p["start"]) <= t <= catalogue._utc(p["end"])]
        out[uid] = {kind: p, **{k: r[k] for k in ("azf", "azf32", "skp", "skp32")},
                    "warnings": [not_valid(ctx, kind, p, bad[0])] if bad else []}
    return out


def check_fnf(ctx: Context) -> None:
    v, folder = ctx.cfg.bps_version, ctx.resources["FNF"]
    r = auxread.read_aux(ctx.bin_dir / "python", "FNF", folder, v)
    if not r["ok"]:
        ctx.log.info("FNF check: %s", r.get("error") or r.get("import_error"))
        raise PreflightError(f"BPS {v} finds no FNF product in {folder}. Put the unzipped FNF product folder "
                             "(BIO_AUX_FNF_<start>_<end>_...) inside it.")


def check_stack_memory(ctx: Context, pps: dict[str, dict]) -> None:
    """Refuses when the heaviest stack needs more memory than BPS gets."""
    needs = []
    for uid, c in pps.items():
        n, duration = stack_dates(ctx.plan, uid)
        needs.append((stack_needs(n, duration, **{k: c[k] for k in ("azf", "azf32", "skp", "skp32")})[0], uid, n))
    need, uid, n = max(needs)
    if need > ctx.ram_mb:
        raise RunError(f"Stacking {uid} ({n} dates) needs {need} MB of memory, but BPS gets {ctx.ram_mb} MB here "
                       f"(90% of the container's memory). Give the container at least "
                       f"{math.ceil(need / RAM_SHARE / 1024)} GB.")


def sta(ctx: Context, sid: str, swath: str, scs: list[Path], pps: dict, inputs: dict) -> dict:
    """One STA_P run over the SCS__1S of every date into ver_dir/L1C/<sid>, judged on what BPS wrote.
    pps is the stack's AUX_PPS choice."""
    aux = pps["AUX_PPS___"]["id"]
    out = ver_dir(ctx) / "L1C" / sid
    want = _stamp(ctx, [*sorted(p.name for p in scs), aux])
    u = {"id": sid, "kind": "L1C", "status": "done", "products": [], "message": "",
         "inputs": inputs | {"AUX_PPS": aux}}
    if (m := _marker(out / ".complete", want)):
        return u | {"products": m["products"]}
    # made again (new dates, AUX_PPS or tag): the zips of its earlier products are stale
    for p in (_marker(out / ".complete", {}) or {}).get("products", []):
        (ctx.out_dir / "products" / f"{Path(p).name}.zip").unlink(missing_ok=True)
    scs = sorted(scs, key=lambda p: (catalogue.parse_id(p.name)["start"], p.name))
    disk = next(p for p in (ctx.work_root, *ctx.work_root.parents) if p.exists())
    v = {"VERSION": ctx.tag, "CPU_CORES": str(ctx.cpu), "RAM_MB": str(ctx.ram_mb), "OUTPUT_DIR": str(out),
         "BASELINE": catalogue.parse_id(scs[0].name)["baseline"],
         "DISK_MB": str(shutil.disk_usage(disk).free // 2**20), "MISSION_PHASE": ctx.cfg.mission_phase,
         "SWATH": swath, "PATH_FNF": str(ctx.resources["FNF"]), "LIST_OF_SCS_FILES": [str(p) for p in scs],
         "PATH_AUX_PPS": str(ctx.in_dir / "AUX" / aux),
         **{f"TYPE_{k}": f"{swath}_{t}" for k, t in
            (("SCS1S", "SCS__1S"), ("STA__1S", "STA__1S"), ("STA__1M", "STA__1M"))}}
    _fresh(out)
    log = ver_dir(ctx) / "logs" / f"STA_{sid}.log"
    err = _run(ctx, "STA", f"STA_{sid}", v)
    dates = list(out.glob(f"BIO_{swath}_STA__1S_*"))
    masks = list(out.glob(f"BIO_{swath}_STA__1M_*"))
    if not err:
        if len(dates) != len(scs):
            err = f"BPS wrote {len(dates)} {swath}_STA__1S for {len(scs)} dates."
        elif not masks:
            err = f"BPS finished without {swath}_STA__1M."
        elif NO_FNF in log.read_text(errors="replace"):
            err = f"BPS stacked without the FNF mask; see {log}."
    if err:
        u.update(status="failed", message=err)
    else:
        u["products"] = sorted(str(p) for p in dates + masks)
        _write(out / ".complete", want | {"products": u["products"]})
    ctx.log.info("STA %s: %s %s", sid, u["status"], u["message"])
    return u


def _scs_footprint(unit: dict):
    return frames.scs_footprint(Path(next(p for p in unit["products"] if "_SCS__1S_" in Path(p).name)))


def stacks_of_pass(pid: str, results: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """run_pass's done L1 results grouped by frame into {stack id: units in cycle order}, and the frames left
    out (also one none of whose dates was made) with why."""
    by_frame: dict[str, list[dict]] = {}
    for u in results:
        if u["kind"] == "L1" and "inputs" in u:  # download and framing failures have no frame
            units = by_frame.setdefault(f"{pid}_F{u['inputs']['frame']['id']:03d}", [])
            if u["status"] == "done":
                units.append(u)
    stacks, left = {}, []
    for sid, units in sorted(by_frame.items()):
        units.sort(key=lambda u: u["id"])
        why = None
        if len(units) < 2:
            why = f"a stack needs 2 to 8 dates: {len(units)} could be made"
        else:
            first = _scs_footprint(units[0])
            for u in units[1:]:
                fp = _scs_footprint(u)
                if first is None or fp is None:  # an unreadable footprint counts as overlapping
                    continue
                overlap = first.intersection(fp).area / min(first.area, fp.area)
                if overlap < OVERLAP_MIN:
                    why = (f"date {u['id'].rsplit('_', 1)[1]} overlaps the first date by {overlap:.2f}, "
                           f"less than {OVERLAP_MIN} (ESA's rule)")
                    break
        if why:
            left.append({"stack": sid, "reason": why})
        else:
            stacks[sid] = units
    return stacks, left
