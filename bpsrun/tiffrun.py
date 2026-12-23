"""tiff_only: gets the products that the plan chose (ESA's are downloaded, BPS's are made by run_l1 or run_l1c), lets
geotiff.py draw them with the chosen BPS version's python, then names the files and writes the report (design
2026-12-22, sections 5.4 to 5.7)."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path

from bpsrun import catalogue, download, l1crun, l1run, versions
from bpsrun.plan import _write
from bpsrun.runner import Context, RunError, _fresh, _now, exit_code, explain, ver_dir
from bpsrun.tiffplan import FILES, SOURCE, needs_bps

TOO_LARGE = 100  # normal typical values are 0.04 to 0.9; a few of ESA's products hold about a million times more


def _start(name: str):
    return catalogue.parse_id(name, drift=True)["start"]


def _esas(ctx: Context) -> tuple[dict, dict[str, dict]]:
    """Downloads ESA's products: the report so far, and the products to draw by name."""
    plan, start, t, products = ctx.plan, _now(), time.monotonic(), {}
    download.cleanup_partial(ctx.in_dir / "ESA")
    for u in plan["tiff"]["units"]:
        if not download.done_dir(ctx.in_dir / "ESA", u["product"]["id"]):
            ctx.log.info("Downloading %s", u["product"]["id"])
        try:
            path = download.fetch(u["product"], ctx.in_dir / "ESA", ctx.token)
        except download.DownloadError as e:
            raise RunError(f"Could not download {e}. If ESA has replaced this product, run again with "
                           "refresh_plan=true.") from None
        products[path.name] = {"path": path, "made_by": "ESA", "pass": u["pass"], "dates": u["dates"]}
    return {"bps_version": None, "image": versions.load_manifest().get("image", {}), "inputs": ctx.cfg.public_dict(),
            "searched_at": plan["searched_at"],
            "inputs_fingerprint": hashlib.sha256(json.dumps(sorted(products)).encode()).hexdigest(),
            "left_out": plan["left_out"], "targets": [],
            "timings": {"start": start, "seconds": {"download": round(time.monotonic() - t, 1)}}}, products


def _made(ctx: Context) -> tuple[dict, dict[str, dict]]:
    """Runs BPS: its report, and the products to draw by name, the newest one of each frame or stack that is done."""
    out, products = ctx.cfg.desired_output, {}
    ptype = SOURCE[out][1]
    rep = (l1crun.run_l1c if out == "L1C" else l1run.run_l1)(dataclasses.replace(ctx, export=False))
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
    # a date that BPS could not make drops out of its stack, and the file can show an older one: a failure to name
    rep["targets"] += [{"id": d["date"], "kind": "L1", "status": "failed", "products": [], "message": d["why"]}
                       for t in rep["targets"] if t["status"] == "done" for d in t.get("dropped_dates", [])]
    return rep, products


def step(ctx: Context, request: dict) -> dict:
    """geotiff.py's answer to the request, or why it died without one."""
    work, log = ctx.work_root / "tiff", ver_dir(ctx) / "logs" / "TIFF.log"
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


def run_tiff(ctx: Context) -> dict:
    """The products, then the files; writes and returns the report, which says failed until the files exist."""
    cfg, tf, out, folder = ctx.cfg, ctx.plan["tiff"], ctx.cfg.desired_output, ver_dir(ctx) / "TIFF"
    bps = needs_bps(ctx.plan)  # asked before the run, which takes the dates that it cannot use out of the plan
    for part in folder.glob("*.part"):  # of a run that was stopped
        part.unlink()
    base, products = _made(ctx) if bps else _esas(ctx)
    products = {n: products[n] for n in sorted(products, key=lambda n: (_start(n), n))}  # the newest is drawn on top
    done, failed = ([t for t in base["targets"] if t["status"] == s] for s in ("done", "failed"))
    contents, t0 = ("abs", "phase")[:FILES[out][1]], time.monotonic()
    lat, lon = (round(50 * (tf["grid"][a] + tf["grid"][b])) for a, b in (("south", "north"), ("west", "east")))
    centre = f"{'S' if lat < 0 else 'N'}{abs(lat):04d}_{'W' if lon < 0 else 'E'}{abs(lon):05d}"

    def report(a: dict) -> dict:
        """The report with this answer of geotiff.py."""
        ok, drawn, shown = a["ok"], a.get("products", []), []
        days = [f"{_start(n):%Y%m%d}" for n in ([q["id"] for q in drawn] or products)]
        name = "_".join([out, centre, *days[:1], *days[-1:], f"BPS{cfg.bps_version}" if bps else "ESA"])
        for q in reversed(drawn):  # from top to bottom
            p = products[q["id"]]
            shown.append({"id": q["id"], "pass": p["pass"], "date": p["dates"][-1]}
                         | ({"dates": p["dates"]} if out == "L1C" else {})
                         | {"direction": q["direction"], "bps_version": q["version"], "made_by": q["made_by"],
                            "typical": q["typical"], "outline": q["outline"]})
        unplaced = {s["id"] for s in a["skipped"]}
        used = [t for t in done if ok and not unplaced.intersection(Path(p).name for p in t["products"])]
        rep = base | {
            "targets": [{"id": name, "kind": "TIFF", "status": "done" if ok else "failed",
                         "products": [str(folder / f"{name}_{c}.tiff") for c in contents] if ok else [],
                         "message": f"{a['share']:.1%} of the area has data." if ok else a["error"]},
                        *({"id": s["id"], "kind": out, "status": "failed", "products": [],
                           "message": f"It cannot be placed on the map: {s['why']}"} for s in a["skipped"]),
                        *(t for t in base["targets"] if t not in used)],  # what no file holds is a result too
            "tiff": {"level": tf["level"], "shares": tf["shares"], "share_on_paper": tf["share"],
                     "share_with_data": a["share"] if ok else None, "bps_version_used": bps, "newer": tf["newer"],
                     "products": shown},
            "timings": base["timings"] | {"end": _now(), "seconds": base["timings"]["seconds"]
                                          | {"tiff": round(time.monotonic() - t0, 1)}}}
        if bps and ok:
            rep["made"] = used
        return rep | {"exit_code": exit_code(rep)}

    rep = report({"ok": False, "skipped": [], "error": "The files were not finished."})
    _write(ctx.out_dir / "run_report.json", rep)
    parts = {c: folder / f"{rep['targets'][0]['id']}_{c}.part" for c in contents}
    a = {"ok": False, "skipped": [], "error": "BPS made no product over the area of interest."}
    if products:
        these = "this product" if len(products) == 1 else "these products"
        no_stack = [x for i in base.get("passes", {}).values() for x in i.get("left_out", [])]
        request = {
            "level": out, "area": cfg.aoi.wkt, "grid": tf["grid"],
            "products": [{"path": str(p["path"]), "made_by": p["made_by"]} for p in products.values()],
            "left_out": [*(t["id"] + ": " + t["message"].partition("\n")[0] for t in failed),
                         *(f"{x['stack']}: {x['reason']}" for x in no_stack)],
            "tags": {"BPS_VERSION": cfg.bps_version if bps else
                     f"bps_version={cfg.bps_version} was not used: ESA made {these}"},
            "files": {c: str(p) for c, p in parts.items()}, "threads": max(1, min(4, ctx.cpu, ctx.ram_mb // 1500))}
        try:
            folder.mkdir(parents=True, exist_ok=True)
            a = step(ctx, request)
        except OSError as e:  # a full disk, for example: hours of BPS must not be lost for it
            a["error"] = f"The TIFF step could not run: {e}"
    rep = report(a)
    for c, part in parts.items():
        if a["ok"]:
            part.replace(folder / f"{rep['targets'][0]['id']}_{c}.tiff")
        else:
            part.unlink(missing_ok=True)  # geotiff.py removes them itself, unless it is killed
    _write(ctx.out_dir / "run_report.json", rep)
    for t in rep["targets"]:  # what BPS made and no file holds is delivered as it is
        l1crun._export(ctx, t)
    if a["ok"] and not bps and not cfg.keep_l1c:
        for name in products:
            download.remove(ctx.in_dir / "ESA", name)
    for p in rep["tiff"]["products"]:
        if (p["typical"] or 0) > TOO_LARGE:
            ctx.log.warning("%s holds values far too large (typical absolute value %.0f, normal values are 0.04 to "
                            "0.9). It is delivered as it is.", p["id"], p["typical"])
    return rep
