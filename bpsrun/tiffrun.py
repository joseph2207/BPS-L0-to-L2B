"""tiff_only: gets the products that the plan chose (ESA's are downloaded, BPS's are made by run_l1 or run_l1c), lets
geotiff.py draw them with the chosen BPS version's python, then names the files and writes the report (design
2026-12-22, sections 5.4 to 5.7, and 2026-12-26, 4.4 and 4.5)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path

from bpsrun import catalogue, download, l1crun, l1run, versions
from bpsrun.plan import _write
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, _fresh, _now, exit_code, explain, ver_dir
from bpsrun.tiffplan import FILES, SOURCE, needs_bps

WHOLE = .99  # below this share of the area with data a file is partial
TOO_LARGE = 100  # normal typical values are 0.04 to 0.9; a few of ESA's products hold about a million times more


def _failed(uid: str, kind: str, message: str) -> dict:
    return {"id": uid, "kind": kind, "status": "failed", "products": [], "message": message}


def _start(name: str):
    return catalogue.parse_id(name, drift=True)["start"]


def _esas(ctx: Context, units: list[dict]) -> tuple[dict[str, dict], list[dict]]:
    """Downloads ESA's products of these units: those to draw by name, and the failed units with "why"."""
    products, failed = {}, []
    for u in units:
        pid = u["product"]["id"]
        if not download.done_dir(ctx.in_dir / "ESA", pid):
            if ctx.full:
                failed.append({"why": l1run.NOT_TRIED["disk"]} | u)  # a second try keeps the first reason
                continue
            ctx.log.info("Downloading %s", pid)
        try:
            path = download.fetch(u["product"], ctx.in_dir / "ESA", ctx.token)
            products[path.name] = {"path": path, "made_by": "ESA", "pass": u["pass"], "dates": u["dates"]}
        except download.DownloadError as e:
            ctx.log.warning("Could not download %s", e)
            failed.append(u | {"why": str(e)})
        except Exception as e:
            failed.append(u | {"why": f"{pid}: {l1run.unexpected(ctx, pid, e)}"})
    return products, failed


def _made(ctx: Context) -> tuple[dict, dict[str, dict]]:
    """Runs BPS: its report, and the products to draw by name, the newest one of each frame or stack that is done."""
    out, products = ctx.cfg.desired_output, {}
    ptype = SOURCE[out][1]
    rep = (l1crun.run_l1c if out == "L1C" else l1run.run_l1)(ctx)
    for t in rep["targets"]:
        if t["status"] != "done":
            continue
        found = [p for p in map(Path, t["products"]) if f"_{ptype}_" in p.name]  # sorted: the newest date comes last
        if found:
            products[found[-1].name] = {
                "path": found[-1], "made_by": "this job from ESA's L1A" if t.get("start") == "L1A" else "this job",
                "pass": t["id"].rsplit("_F", 1)[0], "dates": [f"{_start(p.name):%Y-%m-%d}" for p in found]}
        else:
            t |= {"status": "failed", "products": [], "message": f"BPS finished without {t['id'][:2]}_{ptype}."}
    return rep, products


def step(ctx: Context, request: dict, name: str = "TIFF") -> dict:
    """geotiff.py's answer to the request, or why it died without one."""
    work, log = ctx.work_root / "tiff", ver_dir(ctx) / "logs" / f"{name}.log"
    _fresh(work)
    (work / "request.json").write_text(json.dumps(request))
    log.parent.mkdir(parents=True, exist_ok=True)
    ctx.log.info("Running the TIFF step, which can take some minutes (log: %s)", log)
    with open(log, "wb") as f:
        p = subprocess.run([str(ctx.bin_dir / "python"), "-I", str(Path(__file__).resolve().with_name("geotiff.py")),
                            str(work / "request.json")], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=f,
                           env=versions.bps_env(ctx.bin_dir.parent))
    shutil.rmtree(work, ignore_errors=True)
    try:
        return json.loads(p.stdout.splitlines()[-1])
    except (IndexError, ValueError):
        return {"ok": False, "skipped": [], "error": explain(p.returncode, ctx.ram_mb, log, 4, who="The TIFF step")}


def _get(ctx: Context, bps: bool) -> tuple[dict, dict[str, dict], list[str]]:
    """ESA's products and, with bps, BPS's: one report, the products to draw by name, and the stacks left out that are
    no failure. What fails on one side leaves the other as it is."""
    plan, out, start, t = ctx.plan, ctx.cfg.desired_output, _now(), time.monotonic()
    download.cleanup_partial(ctx.in_dir / "ESA")
    units, spare = [u for u in plan["tiff"]["units"] if u["product"]], plan["tiff"].get("spare", [])
    esas, failed = _esas(ctx, units)
    seconds = time.monotonic() - t
    rep, made = None, {}
    why = plan.get("no_bps") or (l1run.NOT_TRIED["disk"] if bps and ctx.full else None)
    if bps and not why:
        try:
            rep, made = _made(ctx)
        except Exception as e:  # what stops BPS as a whole must not cost ESA's products
            if not units and not spare:
                raise
            why = str(e) if isinstance(e, (RunError, PreflightError)) else l1run.unexpected(ctx, "BPS", e)
    bps_fingerprint = rep and rep["inputs_fingerprint"]
    rep = rep or {"bps_version": None, "image": versions.load_manifest().get("image", {}),
                  "inputs": ctx.cfg.public_dict(), "searched_at": plan["searched_at"], "left_out": plan["left_out"],
                  "targets": []}
    if why:
        ctx.log.info("BPS: %s", why)
        rep["targets"].append(_failed("BPS", out, why))
    # a planned stack that is not in the file is a failure; the others are only named in the files
    planned, known = plan.get("starts", {}), {t["id"] for t in rep["targets"]}
    left = {x["stack"]: x["reason"] for i in rep.get("passes", {}).values() for x in i.get("left_out", [])}
    rep["targets"] += [_failed(sid, out, left.get(sid, "BPS found this frame on no date of the raw data."))
                       for sid in planned if not known & {"BPS", sid, sid.rsplit("_F", 1)[0]}]
    # L1C: a date that dropped out of a stack that was made does not count. starts knows no stack of a pass without L1A
    done = {t["id"] for t in rep["targets"] if t["status"] == "done"}
    short = any(t["status"] == "failed" for t in rep["targets"]) and (
        out != "L1C" or not done or bool(set(planned) - done))
    if spare and short and not ctx.full:
        ctx.log.info("BPS did not make everything, so ESA's other images of the area are used as well.")
        t = time.monotonic()
        more, lost = _esas(ctx, spare)
        esas, failed, seconds = esas | more, failed + lost, seconds + time.monotonic() - t
    if failed and not ctx.full:  # once more, some time later
        t = time.monotonic()
        more, failed = _esas(ctx, failed)
        esas |= more
        seconds += time.monotonic() - t
    rep["targets"] += [
        _failed(u["product"]["id"], out, u["why"] if u["why"] == l1run.NOT_TRIED["disk"] else
                f"Could not download {u['why'].rstrip('.')}."
                + " If ESA has replaced this product, run again with refresh_plan=true." * ("HTTP 404" in u["why"]))
        for u in failed]
    if esas or not bps_fingerprint:  # with one maker alone, as that maker's run has it
        ids = [*([bps_fingerprint] if bps_fingerprint else []), *sorted(esas)]
        rep["inputs_fingerprint"] = hashlib.sha256(json.dumps(ids).encode()).hexdigest()
    rep["timings"] = {"start": start,
                      "seconds": rep.get("timings", {}).get("seconds", {}) | {"download": round(seconds, 1)}}
    products = made | esas
    return (rep, {n: products[n] for n in sorted(products, key=lambda n: (_start(n), n))},  # the newest is drawn on top
            [f"{sid}: {why}" for sid, why in left.items() if sid not in planned])


def run_tiff(ctx: Context) -> dict:
    """The products, then the files; writes and returns the report, which says failed until the files exist."""
    cfg, tf, out, folder = ctx.cfg, ctx.plan["tiff"], ctx.cfg.desired_output, ver_dir(ctx) / "TIFF"
    bps = needs_bps(ctx.plan)  # asked before the run, which takes the dates that it cannot use out of the plan
    for part in folder.glob("*.part"):  # of a run that was stopped
        part.unlink()
    base, products, no_stack = _get(ctx, bps)
    done, failed = ([t for t in base["targets"] if t["status"] == s] for s in ("done", "failed"))
    contents, t0 = ("abs", "phase")[:FILES[out][1]], time.monotonic()
    lat, lon = (round(50 * (tf["grid"][a] + tf["grid"][b])) for a, b in (("south", "north"), ("west", "east")))
    centre = f"{'S' if lat < 0 else 'N'}{abs(lat):04d}_{'W' if lon < 0 else 'E'}{abs(lon):05d}"

    def report(a: dict) -> dict:
        """The report with this answer of geotiff.py."""
        ok, drawn, shown = a["ok"], a.get("products", []), []
        names = [q["id"] for q in drawn] or list(products)
        makers = {products[n]["made_by"] == "ESA" for n in names} or {not bps}  # True: ESA, False: this job
        partial = ok and bool(a["share"] < WHOLE or failed or a["skipped"])
        name = "_".join([out, centre, *(f"{_start(n):%Y%m%d}" for n in names[:1] + names[-1:]),
                         *["ESA"] * (True in makers), *[f"BPS{cfg.bps_version}"] * (False in makers),
                         *["partial"] * partial])
        message = f"{a['share']:.1%} of the area has data." if ok else a["error"]
        if partial:
            message += (f" {'The file is' if len(contents) == 1 else 'The files are'} partial: "
                        + ("what failed is listed below." if failed or a["skipped"] else
                           "there is no data for the rest."))
        for q in reversed(drawn):  # from top to bottom
            p = products[q["id"]]
            shown.append({"id": q["id"], "pass": p["pass"], "date": p["dates"][-1]}
                         | ({"dates": p["dates"]} if out == "L1C" else {})
                         | {"direction": q["direction"], "bps_version": q["version"], "made_by": q["made_by"],
                            "typical": q["typical"], "rfi_corrected": q["rfi_corrected"], "outline": q["outline"]})
        unplaced = {s["id"] for s in a["skipped"]}
        used = [t for t in done if ok and not unplaced.intersection(Path(p).name for p in t["products"])]
        rep = base | {
            "targets": [{"id": name, "kind": "TIFF", "status": "done" if ok else "failed",
                         "products": [str(folder / f"{name}_{c}.tiff") for c in contents] if ok else [],
                         "message": message},
                        *(_failed(s["id"], out, f"It cannot be placed on the map: {s['why']}") for s in a["skipped"]),
                        *(t for t in base["targets"] if t not in used)],  # what no file holds is a result too
            "tiff": {"level": tf["level"], "shares": tf["shares"], "share_on_paper": tf["share"],
                     "share_with_data": a["share"] if ok else None, "partial": partial,
                     "bps_version_used": False in makers, "newer": tf["newer"], "products": shown},
            "timings": base["timings"] | {"end": _now(), "seconds": base["timings"]["seconds"]
                                          | {"tiff": round(time.monotonic() - t0, 1)}}}
        if bps and ok:
            rep["made"] = used
        return rep | {"exit_code": exit_code(rep)}

    def draw(request: dict, name: str) -> dict:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return step(ctx, request, name)
        except OSError as e:  # a full disk, for example: hours of BPS must not be lost for it
            return {"ok": False, "skipped": [], "error": f"The TIFF step could not run: {e}"}

    rep = report({"ok": False, "skipped": [], "error": "The files were not finished."})
    _write(ctx.out_dir / "run_report.json", rep)
    parts = {c: folder / f"{rep['targets'][0]['id']}_{c}.part" for c in contents}
    esas_planned = any(u["product"] for u in tf["units"] + tf.get("spare", []))
    a = {"ok": False, "skipped": [], "error": "No product could be downloaded or made." if esas_planned else
         "BPS made no product over the area of interest."}
    if products:
        by_esa = [p["made_by"] == "ESA" for p in products.values()]
        request = {
            "level": out, "area": cfg.aoi.wkt, "grid": tf["grid"],
            "products": [{"path": str(p["path"]), "made_by": p["made_by"]} for p in products.values()],
            "left_out": [*(t["id"] + ": " + t["message"].partition("\n")[0] for t in failed), *no_stack],
            "tags": {"BPS_VERSION": cfg.bps_version if not any(by_esa) else
                     f"{cfg.bps_version} for what this job made. ESA made the other products" if not all(by_esa) else
                     f"bps_version={cfg.bps_version} was not used: ESA made "
                     + ("this product" if len(by_esa) == 1 else "these products")},
            "files": {c: str(p) for c, p in parts.items()}, "threads": max(1, min(4, ctx.cpu, ctx.ram_mb // 1500))}
        a = draw(request, "TIFF")
    rep = report(a)
    if a["ok"]:  # a third file of an earlier run could show other products or another area
        for old in folder.glob(f"{rep['targets'][0]['id']}_angles*.tiff"):
            old.unlink()
    for c, part in parts.items():
        if a["ok"]:
            part.replace(folder / f"{rep['targets'][0]['id']}_{c}.tiff")
        else:
            part.unlink(missing_ok=True)  # geotiff.py removes them itself, unless it is killed
    _write(ctx.out_dir / "run_report.json", rep)
    if a["ok"] and cfg.tiff_angles:  # once the other two files are safe
        name, drawn = rep["targets"][0]["id"], {q["id"] for q in a["products"]}
        part = folder / f"{name}_angles.part"
        b = draw(request | {
            "products": [p for p in request["products"] if Path(p["path"]).name in drawn],
            "left_out": request["left_out"] + [f"{s['id']}: {s['why']}" for s in a["skipped"]],  # as in their tags
            "files": {"angles": str(part)}}, "TIFF_angles")
        if b["ok"]:
            partial = b["share"] < WHOLE <= a["share"] or b["share"] < a["share"] - .01
            third = folder / f"{name}_angles{'_partial' * partial}.tiff"
            part.replace(third)
            rep["targets"][0]["products"].append(str(third))
            if partial:
                said = f"The file with the angles is partial: it has data in only {b['share']:.1%} of the area."
                rep["targets"][0]["message"] += f" {said}"
                ctx.log.warning(said)
        else:
            part.unlink(missing_ok=True)
            rep["targets"].insert(1, _failed(f"{name}_angles", "TIFF", b["error"]))
        rep["timings"]["end"], rep["timings"]["seconds"]["tiff"] = _now(), round(time.monotonic() - t0, 1)
        rep["exit_code"] = exit_code(rep)
        _write(ctx.out_dir / "run_report.json", rep)
    # what BPS made and no file holds is delivered as it is
    l1run.export(ctx, [p for t in rep["targets"] for p in t["products"]])
    if not cfg.keep_l1c and all(t["status"] != "failed" for t in rep["targets"]):  # else a rerun needs them
        for u in tf["units"] + tf.get("spare", []):  # an earlier run that failed may have downloaded spare ones
            if u["product"]:
                download.remove(ctx.in_dir / "ESA", u["product"]["id"])
    if a["ok"]:
        if raw := [p["id"] for p in a["products"] if p["rfi_corrected"] is False]:  # None: the product does not say
            ctx.log.info("Without BPS's correction of radio interference: %s", ", ".join(raw))
        if a["share"] < tf["share"] - .01:
            ctx.log.warning("Only %.1f%% of the area has data, but the plan said %.1f%%.%s", 100 * a["share"],
                            100 * tf["share"],
                            "" if failed or a["skipped"] else " Very steep mountains can leave holes.")
    for p in rep["tiff"]["products"]:
        if (p["typical"] or 0) > TOO_LARGE:
            ctx.log.warning("%s holds values far too large (typical absolute value %.0f, normal values are 0.04 to "
                            "0.9). It is delivered as it is.", p["id"], p["typical"])
    return rep
