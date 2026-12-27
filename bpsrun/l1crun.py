"""L1C: the start checks (AUX_PPS, FNF), the STA_P run that stacks the SCS__1S of every date of a frame, and the run:
unit by unit (l1run.run_units), if its stacks fit into the memory, an ESA L1A stack is downloaded and stacked, a pass
runs delivery 1's run_pass and then one STA per frame. Every finished stack and pass leaves a marker, so a rerun skips
it."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from datetime import datetime
from pathlib import Path

from bpsrun import auxread, catalogue, download, frames, l0plan, versions
from bpsrun.config import MAX_DATES, MIN_DATES
from bpsrun.l1cplan import stack_dates, stack_needs
from bpsrun.l1run import (_aux_ids, _download_failed, _failed, _marker, _pass_key, _stamp, check_l1_resources,
                          choose_aux, drop_cycles_without_tec, export, first_readable, guarded, not_valid, run_pass,
                          run_units, write_report)
from bpsrun.l1run import _download as _download_l0
from bpsrun.plan import _write
from bpsrun.preflight import PreflightError
from bpsrun.runner import RAM_SHARE, Context, _fresh, _now, _run, exit_code, ver_dir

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


def stack_memory(ctx: Context, uid: str, c: dict) -> str | None:
    """Why the heaviest stack of the unit with the AUX_PPS choice c needs more memory than BPS gets, else None."""
    n, duration = stack_dates(ctx.plan, uid)
    need = stack_needs(n, duration, **{k: c[k] for k in ("azf", "azf32", "skp", "skp32")})[0]
    if need <= ctx.ram_mb:
        return None
    return (f"Stacking {uid} ({n} dates) needs {need} MB of memory, but BPS gets {ctx.ram_mb} MB here "
            f"(90% of the container's memory). Give the container at least {math.ceil(need / RAM_SHARE / 1024)} GB.")


def _stack_want(ctx: Context, scs_names: list[str], aux: str) -> dict:
    """What a stack's marker must hold to count."""
    return _stamp(ctx, [*sorted(scs_names), aux])


def sta(ctx: Context, sid: str, swath: str, scs: list[Path], pps: dict, inputs: dict) -> dict:
    """One STA_P run over the SCS__1S of every date into ver_dir/L1C/<sid>, judged on what BPS wrote.
    pps is the stack's AUX_PPS choice."""
    aux = pps["AUX_PPS___"]["id"]
    out = ver_dir(ctx) / "L1C" / sid
    want = _stack_want(ctx, [p.name for p in scs], aux)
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
    try:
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
    finally:
        if not (out / ".complete").exists():  # what BPS half wrote takes room, and a rerun makes it anew
            shutil.rmtree(out, ignore_errors=True)
    ctx.log.info("STA %s: %s %s", sid, u["status"], u["message"])
    return u


def _scs(unit: dict) -> Path:
    return Path(next(p for p in unit["products"] if "_SCS__1S_" in Path(p).name))


def _scs_footprint(unit: dict):
    return frames.scs_footprint(_scs(unit))


def _sid(pid: str, unit: dict) -> str:
    """The stack of an L1 unit of the pass."""
    return f"{pid}_F{unit['inputs']['frame']['id']:03d}"


def overlapping(dates: list, footprint) -> list:
    """The dates that overlap one of them by OVERLAP_MIN: the one that most of them do, the first of equals. A date
    without a footprint overlaps, and says nothing about the others."""
    fps = [footprint(d) for d in dates]
    return max(([d for d, b in zip(dates, fps)
                 if b is None or a.intersection(b).area >= OVERLAP_MIN * min(a.area, b.area)]
                for a in fps if a is not None), key=len, default=dates)


def stacks_of_pass(pid: str, results: list[dict],
                   limits: tuple[int, int] = (MIN_DATES, MAX_DATES)) -> tuple[dict[str, list[dict]], list[dict]]:
    """run_pass's done L1 results grouped by frame into {stack id: units in cycle order}, without the dates that
    overlap the others too little, and the frames left out (also one none of whose dates was made) with why."""
    by_frame: dict[str, list[dict]] = {}
    for u in results:
        if u["kind"] == "L1" and "inputs" in u:  # download and framing failures have no frame
            units = by_frame.setdefault(_sid(pid, u), [])
            if u["status"] == "done":
                units.append(u)
    stacks, left = {}, []
    for sid, units in sorted(by_frame.items()):
        units.sort(key=lambda u: u["id"], reverse=True)  # of two halves the newer one stays
        fits = overlapping(units, _scs_footprint)
        if len(fits) >= limits[0]:
            stacks[sid] = fits[::-1]
            continue
        why = f"a stack needs {limits[0]} to {limits[1]} dates: {len(units)} could be made"
        if len(fits) < len(units):
            why += f", and no more than {len(fits)} of them overlap enough"
        left.append({"stack": sid, "reason": why})
    return stacks, left


def _done_stack(ctx: Context, sid: str, pps: dict) -> dict | None:
    """The marker of a stack from ESA's L1A, if it counts."""
    ids = [p["id"] for p in ctx.plan["l1a"][sid]["products"]]
    return _marker(ver_dir(ctx) / "L1C" / sid / ".complete", _stack_want(ctx, ids, pps[sid]["AUX_PPS___"]["id"]))


def _download_l1a(ctx: Context, sid: str) -> str | None:
    """Fetch an L1A stack's products; None when ready, else why it failed."""
    products, dest = ctx.plan["l1a"][sid]["products"], ctx.in_dir / "L1A" / sid
    download.cleanup_partial(dest)
    ctx.log.info("Downloading stack %s (%d products)", sid, len(products))
    try:
        for p in products:
            download.fetch(p, dest, ctx.token)
    except download.DownloadError as x:
        ctx.log.error("Stack %s: %s", sid, x)
        return f"Download failed: {x}"
    return None


def _l1a_stack(ctx: Context, sid: str, pps: dict, err: str | None, prefetch_next) -> dict:
    """run_units' make for a stack from ESA's L1A: {"results": [the stack]}."""
    s, dest = ctx.plan["l1a"][sid], ctx.in_dir / "L1A" / sid
    ids = [p["id"] for p in s["products"]]
    inputs = {"SCS__1S": ids, "from": "ESA's L1A"}
    t = {"id": sid, "kind": "L1C", "status": "failed", "products": [], "message": err,
         "inputs": inputs | {"AUX_PPS": pps[sid]["AUX_PPS___"]["id"]}}
    if (m := _done_stack(ctx, sid, pps)):
        t |= {"status": "done", "products": m["products"], "message": ""}
    elif not err:
        ctx.log.info("Stack %s starts from catalogue L1A (baseline %s), made by ESA's processing; stacking uses BPS %s.",
                     sid, s["baseline"], ctx.cfg.bps_version)
        prefetch_next()
        t = guarded(ctx, t, sta, ctx, sid, s["swath"], [dest / i for i in ids], pps[sid], inputs)
    if t["status"] == "done":
        shutil.rmtree(dest, ignore_errors=True)
    return {"results": [t | {"start": "L1A", "baseline": s["baseline"]}]}


def _pass_marker(ctx: Context, pid: str, choices: dict, pps: dict) -> tuple[Path, dict]:
    """The pass's L1C marker and what it must hold to count."""
    return (ver_dir(ctx) / "L1C" / f".pass_{pid}.complete",
            _pass_key(ctx, pid, choices)[1] | {"pps": pps[pid]["AUX_PPS___"]["id"]})


def _done_pass(ctx: Context, pid: str, choices: dict, pps: dict) -> dict | None:
    """The pass marker, if it counts and each of its stacks still is the one it lists (another run over the same
    outDir may have made one again)."""
    m = _marker(*_pass_marker(ctx, pid, choices, pps))
    if m and all(_marker(ver_dir(ctx) / "L1C" / r["id"] / ".complete", {"products": r["products"]})
                 for r in m["results"]):
        return m
    return None


def _pass(ctx: Context, pid: str, choices: dict, pps: dict, err: str | None, prefetch_next) -> dict:
    """run_units' make for a pass, run_pass and then one STA per frame: {"results": what failed before the stacks, then
    the stacks, "info"}."""
    if (m := _done_pass(ctx, pid, choices, pps)):
        return {"results": m["results"], "info": m["info"]}
    l1 = ver_dir(ctx) / "L1"
    r = _download_failed(pid, err) if err else run_pass(ctx, pid, choices, on_l1=prefetch_next)
    if any(u["status"] == "done" and not all(Path(p).is_dir() for p in u["products"]) for u in r["results"]):
        # zipped by an earlier L1 run over this outDir, or a deletion after stacking was cut short
        ctx.log.info("Pass %s: L1 products of an earlier run are gone, so they are made again.", pid)
        _pass_key(ctx, pid, choices)[0].unlink(missing_ok=True)
        for u in r["results"]:
            shutil.rmtree(l1 / u["id"], ignore_errors=True)
        r = run_pass(ctx, pid, choices, on_l1=prefetch_next)

    dates: dict[str, list[dict]] = {}
    for u in r["results"]:
        if "inputs" in u:  # download and framing failures are not L1 dates
            dates.setdefault(_sid(pid, u), []).append(u)
    stacks, left = stacks_of_pass(pid, r["results"], ctx.cfg.date_limits)
    lost = {x["stack"]: x["reason"] for x in left if any(u["status"] == "failed" for u in dates[x["stack"]])}
    not_made = [x for x in left if x["stack"] not in lost]
    for x in not_made:
        ctx.log.info("Frame %s of %s: left out, %s.", x["stack"].rsplit("_F", 1)[1], pid, x["reason"])
    info = r["info"] | {"left_out": r["info"].get("left_out", []) + not_made}
    targets = [u for u in r["results"] if u["status"] == "failed"]
    for sid in sorted([*stacks, *lost]):
        units = stacks.get(sid) or [u for u in dates[sid] if u["status"] == "done"]
        inputs = {"SCS__1S": [u["id"] for u in units], "from": "made from L0"}
        t = {"id": sid, "kind": "L1C", "status": "failed", "products": [], "message": lost.get(sid), "inputs": inputs}
        if sid in lost:
            ctx.log.info("STA %s: failed %s", sid, lost[sid])
        else:
            s = ctx.plan["starts"].get(sid, {})
            why = s["why"] if s.get("start") == "L0" else "force_l0" if ctx.cfg.force_l0 else "no L1A in the catalogue"
            ctx.log.info("Stack %s is made from L0 with BPS %s (%s).", sid, ctx.cfg.bps_version, why)
            prefetch_next()
            t = guarded(ctx, t, sta, ctx, sid, ctx.plan["passes"][pid]["swath"], [_scs(u) for u in units], pps[pid],
                        inputs)
        too_little = f"It overlaps the other dates by less than {OVERLAP_MIN} (ESA's rule)."
        targets.append(t | {"start": "L0", "dropped_dates": [{"date": u["id"], "why": u["message"] or too_little}
                                                             for u in dates[sid] if u not in units]})
    again = any(t["status"] == "failed" for t in targets)  # the next run goes on from the L1 products
    if not again:
        path, want = _pass_marker(ctx, pid, choices, pps)
        again = guarded(ctx, _failed(pid, ""), _write, path, want | {"results": targets, "info": info})
    if ctx.export or not again:  # the service has no next run
        _pass_key(ctx, pid, choices)[0].unlink(missing_ok=True)  # it would tell an L1 run the products are there
        for d in l1.glob(f"{pid}_F*") if ctx.export else [l1 / u["id"] for u in r["results"]]:
            shutil.rmtree(d, ignore_errors=True)
    return {"results": targets, "info": info}


def run_l1c(ctx: Context) -> dict:
    """The start checks, then the L1A stacks and the passes (run_units); writes and returns the report."""
    cfg, plan = ctx.cfg, ctx.plan
    manifest = versions.load_manifest()
    start, secs, t = _now(), {}, time.monotonic()
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    download.cleanup_partial(ctx.in_dir / "AUX")
    choices, dropped = {}, []
    if plan["passes"]:
        choices = choose_aux(ctx)
        check_l1_resources(choices, ctx.resources)
        dropped = drop_cycles_without_tec(plan, choices)
        for x in dropped:
            ctx.log.info("Left out: %s L0 frame %s cycle %s: %s", x["pass"], x["l0_frame"], x["cycle"], x["reason"])
        least, most = cfg.date_limits
        for pid, ps in list(plan["passes"].items()):  # may have lost cycles
            if (n := len({e["cycle"] for e in ps["cycles"]})) < least:
                ctx.log.info("Pass %s left out: L0 has %d date%s of it, and a stack needs %d to %d.",
                             pid, n, "" if n == 1 else "s", least, most)
                del plan["passes"][pid]
    pps = choose_pps(ctx)
    check_fnf(ctx)
    left_out = plan["left_out"] + dropped
    secs["aux"], t = round(time.monotonic() - t, 1), time.monotonic()

    def fetch(uid: str) -> str | None:
        l1a = uid in plan["l1a"]
        if (_done_stack(ctx, uid, pps) if l1a else _done_pass(ctx, uid, choices, pps)):
            return None
        if (why := stack_memory(ctx, uid, pps[uid])):
            return why
        return _download_l1a(ctx, uid) if l1a else _download_l0(ctx, uid, choices)

    def make(uid: str, err: str | None, prefetch_next) -> dict:
        u = (_l1a_stack(ctx, uid, pps, err, prefetch_next) if uid in plan["l1a"]
             else _pass(ctx, uid, choices, pps, err, prefetch_next))
        if not cfg.tiff_only:  # its files are drawn from the folders
            export(ctx, [p for t in u["results"] for p in t["products"]])
        return u
    # the stacks first: each shows within minutes whether BPS can stack here, a pass takes hours
    units = run_units(ctx, [*sorted(plan["l1a"]), *sorted(plan["passes"])], fetch, make, stacks=plan["l1a"])
    results = [t for u in units.values() for t in u["results"]]
    infos = {uid: u["info"] for uid, u in units.items() if "info" in u}
    secs["units"] = round(time.monotonic() - t, 1)

    entries = [e for ps in plan["passes"].values() for e in ps["cycles"]]
    ids = sorted(set(l0plan._l0_products(entries)).union(
        _aux_ids(entries, choices), (p["id"] for s in plan["l1a"].values() for p in s["products"]),
        (c["AUX_PPS___"]["id"] for c in pps.values())))
    rep = {"bps_version": cfg.bps_version, "tag": ctx.tag, "image": manifest.get("image", {}),
           "bps_fixes": manifest["versions"].get(cfg.bps_version, {}).get("fixes", []),
           "inputs": cfg.public_dict(), "searched_at": plan["searched_at"],
           "inputs_fingerprint": hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
           "aux": {rid: {"AUX_INS": c["AUX_INS___"]["id"], "AUX_PP1": c["AUX_PP1___"]["id"], "iono": c["iono"],
                         "warnings": c["warnings"]} for rid, c in choices.items()},
           "aux_pps": {uid: {"AUX_PPS": c["AUX_PPS___"]["id"], "warnings": c["warnings"]} for uid, c in pps.items()},
           "starts": plan["starts"], "skipped": plan["skipped"], "left_out": left_out, "passes": infos,
           "targets": results, "timings": {"start": start, "end": _now(), "seconds": secs}}
    rep["exit_code"] = exit_code(rep)
    write_report(ctx, rep)
    return rep
