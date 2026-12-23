"""L1 from L0. At the start of a run: choose the AUX_INS and AUX_PP1 file of each RAW_0S with the chosen
BPS version's own readers, and check the resource folders that AUX_PP1 asks for. Then pass by pass: download,
framing, frame choice, L1 per frame and date, real footprints, export, cleanup (spec 6.4). Every finished step
leaves a marker that records its inputs, the BPS version and its tag, so a rerun skips it."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shapely import wkt

from bpsrun import auxread, catalogue, download, frames, intellect, joborder, l0plan, versions
from bpsrun.plan import _write
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, _fresh, _now, _run, exit_code, ver_dir

KINDS = ("AUX_INS___", "AUX_PP1___")
L1_TYPES = ("SCS__1S", "SCS__1M", "DGM__1S")
WGS84 = "Height model set to 'WGS84'"  # BPS's warning when it falls back from the DEM to the ellipsoid
L0_REFUSED = ("MAAP refused the download of {pid} ({why}). This MAAP account cannot download Biomass L0 products: "
              "ask ESA MAAP support for L0 access.")


def _raws(plan: dict) -> dict[str, dict]:
    return {e["raw0s"]["id"]: e["raw0s"] for ps in plan["passes"].values() for e in ps["cycles"]}


def aux_verdict(ctx: Context, cache: dict, kind: str, p: dict) -> dict:
    """What the version's reader says about the AUX file p, downloaded into inDir/AUX; an unreadable one is deleted.
    cache (by id) makes each file downloaded and read once."""
    if p["id"] not in cache:
        dest, v = ctx.in_dir / "AUX", ctx.cfg.bps_version
        try:
            download.fetch(p, dest, ctx.token)
        except download.DownloadError as e:
            raise RunError(f"Could not download the AUX files: {e}") from None
        r = auxread.read_aux(ctx.bin_dir / "python", kind, dest / p["id"], v, ctx.resources.get("DEM"))
        if not r["ok"]:
            ctx.log.warning("BPS %s cannot read %s (%s), so the next %s file is tried.", v, p["id"], r["error"], kind)
            download.remove(dest, p["id"])
        cache[p["id"]] = r
    return cache[p["id"]]


def first_readable(ctx: Context, cache: dict, kind: str, cands: list[dict]) -> tuple[dict, dict]:
    """The first of cands that the version can read, and its verdict."""
    for p in cands:
        r = aux_verdict(ctx, cache, kind, p)
        if r["ok"]:
            return p, r
    raise RunError(f"BPS {ctx.cfg.bps_version} cannot read any {kind} file in the catalogue ({len(cands)} tried, see "
                   "run.log): ask the image maintainer for a BPS version that can.")


def not_valid(ctx: Context, kind: str, p: dict, t) -> str:
    """Warns that the file chosen is not valid at t."""
    msg = (f"{p['id']} is not valid on {t.date()}; it is the best {kind} file BPS {ctx.cfg.bps_version} can read "
           "(chosen baseline first, then validity), so it is used.")
    ctx.log.warning(msg)
    return msg


def choose_aux(ctx: Context) -> dict[str, dict]:
    cache: dict[str, dict] = {}
    out = {}
    for rid, raw in sorted(_raws(ctx.plan).items()):
        times = [catalogue._utc(raw["start"]), catalogue._utc(raw["end"])]
        c = {"warnings": []}
        for kind in KINDS:
            cands = catalogue.rank_aux(ctx.plan["aux_candidates"][kind], ctx.cfg.baseline, times)
            p, r = first_readable(ctx, cache, kind, cands)
            c[kind] = p
            if not all(catalogue._utc(p["start"]) <= t <= catalogue._utc(p["end"]) for t in times):
                c["warnings"].append(not_valid(ctx, kind, p, times[0]))
            if kind == "AUX_PP1___":
                c.update({k: r[k] for k in ("iono", "dem", "dem_missing")})
        out[rid] = c
    return out


def check_l1_resources(choices: dict, resources: dict) -> None:
    problems = []
    for c in choices.values():
        pid = c["AUX_PP1___"]["id"]
        if c["dem_missing"]:
            problems.append(f"DEM folder not found: {c['dem_missing']} (asked for by AUX_PP1 {pid})")
        if c["iono"]:
            problems += [f"{n} folder not found in the resources (AUX_PP1 {pid} turns the ionospheric calibration on)"
                         for n in ("GMF", "IRI") if n not in resources]
    if problems:
        raise PreflightError("\n".join(dict.fromkeys(problems)))


def drop_cycles_without_tec(plan: dict, choices: dict) -> list[dict]:
    """Takes the cycles AUX_PP1 cannot calibrate out of the plan; the rows say which and why."""
    rows = []
    for pid, ps in plan["passes"].items():
        keep = []
        ps.setdefault("all_cycles", ps["cycles"])  # the plan's entries, which the pass marker's inputs follow
        for e in ps["cycles"]:
            if choices[e["raw0s"]["id"]]["iono"] and not e["tec"]:
                rows.append({"pass": pid, "l0_frame": e["l0_frame"], "cycle": e.get("cycle"),
                             "reason": "no AUX_TEC, which AUX_PP1 needs for the ionospheric calibration"})
            else:
                keep.append(e)
        ps["cycles"] = keep
    return rows


def _stamp(ctx: Context, inputs: list, **more) -> dict:
    """What every marker holds: its inputs, the BPS version and its tag."""
    return {"inputs": inputs, "version": ctx.cfg.bps_version, "tag": ctx.tag, **more}


def _marker(path: Path, want: dict) -> dict | None:
    """The marker at path if it holds every value of want; a torn, stale or other version's marker counts as absent.
    So does a pass marker with skipped frames or an area when want has none."""
    try:
        m = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    want = {"skip": None, "area": None, **want}
    return m if isinstance(m, dict) and all(m.get(k) == v for k, v in want.items()) else None


def _aux_ids(entries: list[dict], choices: dict) -> list[str]:
    return sorted({choices[e["raw0s"]["id"]][k]["id"] for e in entries for k in KINDS})


def _pass_key(ctx: Context, pid: str, choices: dict) -> tuple[Path, dict]:
    """The pass marker and what it must hold to count (l0plan._done reads its inputs, version, tag and area)."""
    ps = ctx.plan["passes"][pid]
    skip = {"skip": sorted(ps["skip"])} if ps.get("skip") else {}  # none: delivery 1's marker
    # tiff_only makes the frames of this area only, with date limits of its own; without it: the markers of before
    area = {"area": ctx.cfg.aoi.wkt} if ctx.cfg.tiff_only else {}
    return (ver_dir(ctx) / "L1" / f".pass_{pid}.complete",
            _stamp(ctx, sorted(l0plan._l0_products(ps.get("all_cycles", ps["cycles"]))),
                   aux=_aux_ids(ps["cycles"], choices), **skip, **area))


def _gone(ctx: Context, products: list[str]) -> bool:
    """Whether products that tiff_only needs were deleted since, by hand or by a plain L1 run of another area."""
    return ctx.cfg.tiff_only and not all(Path(p).is_dir() for p in products)


def _pass_done(ctx: Context, pid: str, choices: dict) -> dict | None:
    """The pass marker, if it counts. One in which an L1C run left frames out does not count for an L1 run."""
    m = _marker(*_pass_key(ctx, pid, choices))
    if m and _gone(ctx, [p for u in m["results"] for p in u["products"]]):
        return None
    return m if m and (ctx.cfg.desired_output == "L1C" or not m["info"].get("left_out")) else None


def _failed(uid: str, message: str) -> dict:
    return {"id": uid, "kind": "L1", "status": "failed", "products": [], "message": message}


def _download_failed(pid: str, message: str) -> dict:
    return {"results": [_failed(pid, message)],
            "info": {"frames_found": 0, "frames_processed": 0, "dropped": [], "framing": []}}


def _download(ctx: Context, pid: str, choices: dict) -> str | None:
    """Fetch a pass's RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC; None when ready, else why it failed.
    MAAP refusing an L0 product stops the run: the account cannot download L0."""
    if _pass_done(ctx, pid, choices):
        return None
    entries, dest = ctx.plan["passes"][pid]["cycles"], ctx.in_dir / "L0" / pid
    download.cleanup_partial(dest)
    ids = l0plan._l0_products(entries)
    if not all(download.done_dir(dest, i) for i in ids):  # run_pass checks again what the prefetch fetched
        ctx.log.info("Downloading pass %s (%d products)", pid, len(ids))
    try:
        for e in entries:
            for p in (e["raw0s"], e["raw0m"]):
                try:
                    download.fetch(p, dest, ctx.token)
                except download.Refused as x:
                    raise RunError(L0_REFUSED.format(pid=p["id"], why=str(x).removeprefix(f"{p['id']}: "))) from None
            for p in (e["orb"], e["att"], *e["tec"]):
                download.fetch(p, dest, ctx.token)
    except download.DownloadError as x:
        ctx.log.error("Pass %s: %s", pid, x)
        return f"Download failed: {x}"
    return None


def _values(ctx: Context, sw: str, l0: Path, e: dict, out: Path) -> dict:
    """The JobOrder values framing and L1 share (runner._common reads the L2 plan's AUX, which L1 plans lack)."""
    return {"VERSION": ctx.tag, "CPU_CORES": str(ctx.cpu), "RAM_MB": str(ctx.ram_mb), "OUTPUT_DIR": str(out),
            "BASELINE": e["baseline"], "TYPE_RAW0S": f"{sw}_RAW__0S", "PATH_RAW0S": str(l0 / e["raw0s"]["id"]),
            "TYPE_RAW0M": f"{sw}_RAW__0M", "PATH_RAW0M": str(l0 / e["raw0m"]["id"]),
            "PATH_AUX_ORB": str(l0 / e["orb"]["id"])}


def _framing(ctx: Context, sw: str, l0: Path, e: dict) -> str | None:
    """BPS framing of one RAW_0S into ver_dir/framing/<id>; None when its frame files are there, else why not."""
    rid = e["raw0s"]["id"]
    out = ver_dir(ctx) / "framing" / rid
    want = _stamp(ctx, sorted([rid, e["raw0m"]["id"], e["orb"]["id"]]))
    if _marker(out / ".complete", want):
        return None
    try:
        start, stop = frames.read_valid_time(l0 / rid)  # ESA's JOBuilder frames the RAW_0S validity
    except (ET.ParseError, ValueError) as x:
        return f"Could not read the validity time of {rid}: {x}"
    _fresh(out)
    if (err := _run(ctx, "L1F", f"L1F_{rid}", _values(ctx, sw, l0, e, out) | {"START_TIME": start, "STOP_TIME": stop})):
        return err
    _write(out / ".complete", want)
    return None


def _unit(ctx: Context, pid: str, sw: str, l0: Path, r: dict, choices: dict) -> dict:
    """BPS L1 of one frame and date into ver_dir/L1/<unit id>, judged on what BPS wrote."""
    e, fr = r["entry"], r["frame"]
    c = choices[e["raw0s"]["id"]]
    uid = f"{pid}_F{fr:03d}_C{r['cycle']:02d}"
    out = ver_dir(ctx) / "L1" / uid
    inputs = {"RAW_0S": e["raw0s"]["id"], "RAW_0M": e["raw0m"]["id"], "AUX_ORB": e["orb"]["id"],
              "AUX_ATT": e["att"]["id"], "AUX_TEC": [t["id"] for t in e["tec"]],
              "AUX_INS": c["AUX_INS___"]["id"], "AUX_PP1": c["AUX_PP1___"]["id"],
              "frame": {"id": fr, "status": r["status"], "start": r["start"], "stop": r["stop"]}}
    # every input id, then the frame's id, status, start and stop
    want = _stamp(ctx, [*(v for v in inputs.values() if isinstance(v, str)), *inputs["AUX_TEC"],
                        *inputs["frame"].values()])
    u = {"id": uid, "kind": "L1", "status": "done", "products": [], "message": "", "inputs": inputs}
    if (m := _marker(out / ".complete", want)) and not _gone(ctx, m["products"]):
        return u | {"products": m["products"]}
    res, aux = ctx.resources, ctx.in_dir / "AUX"
    v = _values(ctx, sw, l0, e, out) | {
        "START_TIME": r["start"], "STOP_TIME": r["stop"], "FRAME_ID": f"{fr:03d}", "FRAME_STATUS": r["status"],
        # BPS takes the DEM database root and finds the folder AUX_PP1 names under it, as choose_aux did
        "CFG_FILES": joborder.cfg_files_block({"DEM": str(res["DEM"]) if c["dem"] else None,
                                               **{n: str(res[n]) if c["iono"] else None for n in ("GMF", "IRI")}}),
        "PATH_AUX_ATT": str(l0 / inputs["AUX_ATT"]),
        "AUX_TEC_INPUT": joborder.aux_tec_block([str(l0 / t) for t in inputs["AUX_TEC"]]),
        "PATH_AUX_INS": str(aux / inputs["AUX_INS"]), "PATH_AUX_PP1": str(aux / inputs["AUX_PP1"]),
        **{f"TYPE_{t}": f"{sw}_{t}" for t in L1_TYPES}}
    _fresh(out)
    log = ver_dir(ctx) / "logs" / f"L1_{uid}.log"
    if (err := _run(ctx, "L1", f"L1_{uid}", v)):
        u.update(status="failed", message=err)
    elif not next(out.glob(f"BIO_{sw}_SCS__1S_*"), None):
        u.update(status="failed", message=f"BPS finished without {sw}_SCS__1S.")
    elif WGS84 in log.read_text(errors="replace"):
        u.update(status="failed",
                 message=f"BPS processed this frame on the WGS84 ellipsoid instead of the DEM; see {log}.")
    else:
        u["products"] = sorted(str(p) for t in L1_TYPES for p in out.glob(f"BIO_{sw}_{t}_*"))
        _write(out / ".complete", want | {"products": u["products"]})
    ctx.log.info("L1 %s: %s %s", uid, u["status"], u["message"])
    return u


def run_pass(ctx: Context, pid: str, choices: dict, on_l1=None) -> dict:
    """One pass: download, framing of every RAW_0S, frame choice (frames in the plan's "skip" are left to ESA's L1A,
    those in "known" are judged on ESA's footprint), L1 per frame and date, real footprints, export of each frame's
    products when L1 is the output, then its L0 is deleted and its marker written, unless a result failed
    (a rerun retries those).
    on_l1() is called after each L1 run while nothing in the pass has failed."""
    path, want = _pass_key(ctx, pid, choices)
    if (m := _pass_done(ctx, pid, choices)):
        return {"results": m["results"], "info": m["info"]}
    if (err := _download(ctx, pid, choices)):
        return _download_failed(pid, err)
    ps, vd, aoi = ctx.plan["passes"][pid], ver_dir(ctx), ctx.cfg.aoi
    sw, l0 = ps["swath"], ctx.in_dir / "L0" / pid
    results, records, notes, dropped = [], [], [], []
    for e in ps["cycles"]:
        rid = e["raw0s"]["id"]
        if (err := _framing(ctx, sw, l0, e)):
            results.append(_failed(f"{pid}_L0F{e['l0_frame']:03d}_C{e['cycle']:02d}", err))
            ctx.log.info("Framing %s: failed %s", rid, err)
            continue
        recs = [r for f in sorted((vd / "framing" / rid).glob("*.EOF")) if (r := frames.read_eof(f))]
        if not recs:
            notes.append({"raw0s": rid, "note": "framing found no frame in this L0 product"})
            ctx.log.info("Framing %s: framing found no frame in this L0 product", rid)
        records += [r | {"swath": sw, "cycle": e["cycle"], "entry": e} for r in recs]

    by_frame: dict[int, list[dict]] = {}
    for (_, fr, _), r in sorted(frames.one_record_per_frame(records).items()):
        by_frame.setdefault(fr, []).append(r)

    def estimate(r, margin_s=5.0):
        e = r["entry"]
        return frames.frame_footprint(wkt.loads(e["footprint_wkt"]), catalogue._utc(e["raw0s"]["start"]),
                                      catalogue._utc(e["raw0s"]["end"]), r, margin_s)
    skip, known = ps.get("skip", {}), {int(f): wkt.loads(w) for f, w in ps.get("known", {}).items()}
    kept, covered = [], []
    for fr, rs in by_frame.items():
        if str(fr) in skip:
            covered.append(fr)
            ctx.log.info("%s frame %03d: covered by ESA's L1A stack %s", pid, fr, skip[str(fr)])
        elif fr in known:
            if known[fr].intersects(aoi):
                kept.append(fr)
            else:
                ctx.log.info("%s frame %03d: outside the area (ESA's L1A footprint)", pid, fr)
        elif any(estimate(r).intersects(aoi) for r in rs):
            kept.append(fr)
        else:
            ctx.log.info("%s frame %03d: outside the area (estimated)", pid, fr)

    def near(r):  # the margin-free estimate came within about 2 km of BPS's footprints on a real MAAP run
        f = estimate(r, 0.0)
        return f.distance(aoi), -f.intersection(aoi).area

    scs = f"BIO_{sw}_SCS__1S_"

    def misses(units):  # dropped only on positive evidence: a done date without a readable footprint keeps its frame
        real = [frames.scs_footprint(Path(next(p for p in u["products"] if Path(p).name.startswith(scs))))
                for u in units if u["status"] == "done"]
        return bool(real) and all(fp is not None and not fp.intersects(aoi) for fp in real)

    statuses = [u["status"] for u in results]  # framing failures so far

    def unit(r):
        u = _unit(ctx, pid, sw, l0, r, choices)
        statuses.append(u["status"])
        if on_l1 and "failed" not in statuses:
            on_l1()
        return u

    left_out, (least, most) = [], ctx.cfg.date_limits
    for fr in kept:
        rs = by_frame[fr]
        if ctx.cfg.desired_output == "L1C" and len(rs) < least:  # no L1 run for a frame that cannot be stacked
            why = f"L0 has {len(rs)} date{'' if len(rs) == 1 else 's'} of it and a stack needs {least} to {most}"
            left_out.append({"stack": f"{pid}_F{fr:03d}", "reason": why})
            ctx.log.info("Frame %03d of %s: left out, %s.", fr, pid, why)
            continue
        # the date nearest the area first: when BPS's footprint of it misses the area, the other dates (a few km of
        # orbit drift apart) miss it too, so they are not processed
        probe = min(rs, key=near)
        units = [unit(probe)]
        if fr in known:  # ESA's footprint has decided: every date, whatever BPS's footprints say
            units = [units[0] if r is probe else unit(r) for r in rs]
            why = None
        elif len(rs) > 1 and misses(units):
            why = f"the L1 footprint of {units[0]['id']} is outside the area, so its other dates were not processed"
        else:
            units = [units[0] if r is probe else unit(r) for r in rs]
            why = "its L1 footprint is outside the area" if misses(units) else None
        if why:
            if not ctx.cfg.tiff_only:  # with it, the files of another area over this outDir may be drawn from them
                for u in units:
                    shutil.rmtree(vd / "L1" / u["id"], ignore_errors=True)
            dropped.append({"frame": fr, "why": why})
            ctx.log.info("%s frame %03d: dropped, %s", pid, fr, why)
        else:
            results += units
            # for L1C the stack step needs the products as folders
            if ctx.export and ctx.cfg.desired_output == "L1":  # as soon as they are final: a later error keeps them
                for prod in [Path(p) for u in units if u["status"] == "done" for p in u["products"]]:
                    if prod.is_dir():  # an earlier run of this pass may have exported it
                        intellect.export_product(prod, ctx.out_dir)
    info = {"frames_found": len(by_frame), "frames_processed": len(kept) - len(left_out), "dropped": dropped,
            "framing": notes}
    if left_out:
        info["left_out"] = left_out
    if covered:
        info["covered"] = covered
    if not any(u["status"] == "failed" for u in results):
        shutil.rmtree(l0, ignore_errors=True)
        _write(path, want | {"results": results, "info": info})
    return {"results": results, "info": info}


def run_l1(ctx: Context) -> dict:
    """The AUX choice and resource checks, then the first pass as a gate, then the others while the next pass
    downloads; writes and returns the report."""
    cfg, plan = ctx.cfg, ctx.plan
    manifest = versions.load_manifest()
    start, secs, t = _now(), {}, time.monotonic()
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    download.cleanup_partial(ctx.in_dir / "AUX")
    choices = choose_aux(ctx)
    check_l1_resources(choices, ctx.resources)
    dropped = drop_cycles_without_tec(plan, choices)
    for x in dropped:
        ctx.log.info("Left out: %s L0 frame %s cycle %s: %s", x["pass"], x["l0_frame"], x["cycle"], x["reason"])
    left_out = plan["left_out"] + dropped
    secs["aux"], t = round(time.monotonic() - t, 1), time.monotonic()

    order = sorted(pid for pid, ps in plan["passes"].items() if ps["cycles"])  # a pass may have lost every cycle
    res = {}
    if order:
        first, rest = order[0], order[1:]
        if (err := _download(ctx, first, choices)):  # first-pass gate
            raise RunError(f"Could not download the first pass {first}, so the run stops. {err}")
        # ponytail: today's non-daemon prefetch worker (runner.run_all); each pass downloads into its own folder,
        # so the prefetch never touches the L0 that the current pass deletes. A first pass that fails after its
        # first L1 run makes the job wait for that download before it ends.
        ex, futs = ThreadPoolExecutor(max_workers=1), {}

        def prefetch(i: int) -> None:  # starts the download of rest[i], once
            if i < len(rest) and i not in futs:
                futs[i] = ex.submit(_download, ctx, rest[i], choices)
        try:
            # the gate still stops the run on any failure, but the next pass downloads once BPS has made an L1
            # product of the first pass with nothing failed so far
            res[first] = run_pass(ctx, first, choices, on_l1=lambda: prefetch(0))
            if (bad := [u for u in res[first]["results"] if u["status"] == "failed"]):
                raise RunError(f"BPS {cfg.bps_version} could not process the first pass {first}, so the run stops. "
                               f"{bad[0]['message']}")
            for i, pid in enumerate(rest):
                prefetch(i)
                err = futs[i].result()
                prefetch(i + 1)
                res[pid] = _download_failed(pid, err) if err else run_pass(ctx, pid, choices)
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    secs["passes"] = round(time.monotonic() - t, 1)

    entries = [e for ps in plan["passes"].values() for e in ps["cycles"]]
    ids = sorted(set(l0plan._l0_products(entries)).union(_aux_ids(entries, choices)))
    rep = {"bps_version": cfg.bps_version, "tag": ctx.tag, "image": manifest.get("image", {}),
           "bps_fixes": manifest["versions"].get(cfg.bps_version, {}).get("fixes", []),
           "inputs": cfg.public_dict(), "searched_at": plan["searched_at"],
           "inputs_fingerprint": hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
           "aux": {rid: {"AUX_INS": c["AUX_INS___"]["id"], "AUX_PP1": c["AUX_PP1___"]["id"], "iono": c["iono"],
                         "warnings": c["warnings"]} for rid, c in choices.items()},
           "left_out": left_out, "passes": {pid: p["info"] for pid, p in res.items()},
           "targets": [u for p in res.values() for u in p["results"]],
           "timings": {"start": start, "end": _now(), "seconds": secs}}
    rep["exit_code"] = exit_code(rep)
    (ctx.out_dir / "run_report.json").write_text(json.dumps(rep, indent=2))
    return rep
