"""The run of tiff_only, with the BPS stub and a stand-in for tiffrun.step: geotiff.py needs GDAL, which this env lacks
(tests/test_geotiff.py checks it)."""
import dataclasses
import hashlib
import json
import logging
import shutil
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import download, intellect, l1crun, l1run, tiffplan, tiffrun
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, run_all, ver_dir
from tests.test_l1crun import S1, S2, make_l1cctx, shorten_cycle2, zips  # noqa: F401  (make_l1cctx is a fixture)
from tests.test_l1run import (FULL, NO_ROOM, P1, P2, SECRET, count, given_choices, make_l1ctx, told,  # noqa: F401
                              units_raise)  # (count is a fixture)
from tests.test_runner import FakeToken, srv  # noqa: F401  (srv is a fixture)
from tests.test_tiffplan import CASE1, esa, plan_of, tiff_cfg

NAME = "L1A_N0129_E11385_20260813_20261024_ESA"
OUTLINE = "POLYGON ((0 0, 1 0, 1 1, 0 0))"


class Step:
    """Keeps what it is asked and the report as it is then, writes the files, and answers as geotiff.py does: every
    product is drawn except those in skipped and that of the frame or stack unplaced, or with error none."""

    def __init__(self):
        self.asked, self.error, self.skipped, self.unplaced, self.typical = [], None, [], None, {}
        self.names, self.reports, self.share, self.rfi, self.angles_error = [], [], 1.0, {}, None
        self.angles_share = None  # None: as the first two files

    def __call__(self, ctx, request, name="TIFF"):
        self.asked.append(json.loads(json.dumps(request)))
        self.names.append(name)
        self.report = json.loads((ctx.out_dir / "run_report.json").read_text())
        self.reports.append(self.report)
        for kind, path in request["files"].items():
            Path(path).write_text(f"{kind} {len(self.asked)}")
        paths = [Path(p["path"]) for p in request["products"]]
        skipped = self.skipped + [{"id": p.name, "why": "it has no annotation"} for p in paths
                                  if p.parent.name == self.unplaced]
        error = self.angles_error if name == "TIFF_angles" else self.error
        if error:  # and the files stay, as when it is killed
            return {"ok": False, "error": error, "skipped": skipped}
        products = [{"id": i, "start": f"{i[15:19]}-{i[19:21]}-{i[21:23]}T10:00:00", "direction": "ascending",
                     "version": "4.3.2", "made_by": p["made_by"], "typical": self.typical.get(i, .2),
                     "rfi_corrected": self.rfi.get(i, True), "outline": OUTLINE} for p in request["products"]
                    if (i := Path(p["path"]).name) not in [s["id"] for s in skipped]]
        share = self.angles_share if name == "TIFF_angles" and self.angles_share is not None else self.share
        return {"ok": True, "share": share, "bands": ["HH"], "products": products, "skipped": skipped}


@pytest.fixture
def step(monkeypatch):
    s = Step()
    monkeypatch.setattr(tiffrun, "step", s)
    return s


@pytest.fixture
def esactx(tmp_path, srv, monkeypatch):  # noqa: F811
    """make(out, aoi, alone): the plan of ESA's products on the server, three dates of two passes: S3 until 13 Aug over
    the west of the area and S1 until 24 Oct over the east (alone: over all of it). A newer pass flies in the other
    direction."""
    monkeypatch.setattr(download, "BACKOFF", 0)

    def make(out="L1A", aoi=CASE1, alone=False, **kw):
        ptype, (x0, y0, x1, y1) = tiffplan.SOURCE[out][1], aoi.buffer(1).bounds
        mid = (x0 + x1) / 2
        west, east = box(x0, y0, mid + .1, y1), box(x0 if alone else mid - .1, y0, x1, y1)
        items = [esa(ptype, c, day=last + 3 * c - 9, swath=sw, mc=mc, geometry=fp)
                 for sw, mc, last, fp in (("S3", 4, -110, west), ("S1", 5, -38, east)) for c in (1, 2, 3)]
        items.append(esa(ptype, day=0, swath="S2", mc=6, direction="descending", geometry=west))
        for i in items:
            p = srv.product(i["id"])
            i["assets"]["product"] |= {"href": p["href"], "file:size": p["size"]}
        work = tmp_path / "workDir"
        return Context(cfg=tiff_cfg(aoi, out, **kw), plan=plan_of(items, aoi, out, **kw), in_dir=work / "inDir",
                       out_dir=work / "outDir", resources={}, bin_dir=tmp_path / "bps" / "bin", tag="04.50", cpu=8,
                       ram_mb=int(32 * 1024 * 0.9), token=FakeToken(), log=logging.getLogger("bpsrun.test"),
                       work_root=tmp_path / "bpswork")
    return make


def ids(ctx):
    """The products of ESA in the plan, oldest first."""
    return [u["product"]["id"] for u in ctx.plan["tiff"]["units"]]


def tiff(ctx, out):
    """A context of run_l1 or run_l1c with tiff_only, and what its plan then says about the files."""
    ctx.cfg = dataclasses.replace(ctx.cfg, desired_output=out, tiff_only=True)
    ctx.plan["tiff"] = {"level": "L0", "shares": [[f"ESA's {out}", 0.5], ["L0", 0.98]], "share": 0.98,
                        "grid": tiffplan.grid(ctx.cfg.aoi, out), "units": [], "newer": None}
    return ctx


@pytest.fixture
def l0ctx(tmp_path, stub_bin, monkeypatch):
    """make(out): L0 of P1 on 30 Oct and of P2 on 28 Oct. BPS makes P1 first; frames 17 and 18 lie over the area."""
    monkeypatch.setattr(l1run, "choose_aux", given_choices)

    def make(out="L1A"):
        ctx = make_l1ctx(tmp_path, stub_bin())
        for pid, newest in ((P1, 1), (P2, 0)):
            ps = ctx.plan["passes"][pid]
            ps["cycles"] = [ps["cycles"][newest]]
        return tiff(ctx, out)
    return make


UNITS = [f"{P2}_F017_C01", f"{P2}_F018_C01", f"{P1}_F017_C02", f"{P1}_F018_C02"]  # l0ctx's, oldest first
FROM_L0 = "N0915_W07965_20261028_20261030_BPS4.4.5"


def python(ctx, script):
    """The python of the chosen BPS version is this shell script."""
    p = ctx.bin_dir / "python"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"#!/bin/sh\n{script}\n")
    p.chmod(0o755)


def saved(ctx):
    return json.loads((ctx.out_dir / "run_report.json").read_text())


# --- the products, the files and the report

@pytest.mark.parametrize("keep", [False, True])
def test_esas_products_are_downloaded_and_drawn(esactx, srv, step, keep):  # noqa: F811
    ctx = esactx(keep_l1c=keep)
    ctx.plan["left_out"] = [{"pass": "S2_G01_M06_T030", "l0_frame": 1, "cycle": 1, "reason": "no AUX_ORB yet"}]
    old, new = ids(ctx)
    rep = run_all(ctx)
    assert srv.hits == [old, new] and [i[4:23] for i in srv.hits] == ["S3_SCS__1S_20260813", "S1_SCS__1S_20261024"]
    t, folder = ctx.plan["tiff"], ver_dir(ctx) / "TIFF"
    assert step.asked == [{
        "level": "L1A", "area": CASE1.wkt, "grid": t["grid"],
        "products": [{"path": str(ctx.in_dir / "ESA" / i), "made_by": "ESA"} for i in (old, new)],
        "left_out": [], "tags": {"BPS_VERSION": "bps_version=4.5.0 was not used: ESA made these products"},
        "files": {k: str(folder / f"{NAME}_{k}.part") for k in ("abs", "phase")}, "threads": 4}]
    files = [folder / f"{NAME}_{k}.tiff" for k in ("abs", "phase")]
    assert sorted(folder.iterdir()) == files and [f.read_text() for f in files] == ["abs 1", "phase 1"]
    assert rep["targets"] == [{"id": NAME, "kind": "TIFF", "status": "done", "products": [str(f) for f in files],
                               "message": "100.0% of the area has data."}]
    assert rep["tiff"] == {
        "level": "ESA's L1A", "shares": t["shares"], "share_on_paper": t["share"], "share_with_data": 1.0,
        "partial": False,
        "bps_version_used": False, "newer": t["newer"],
        "products": [{"id": i, "pass": pid, "date": day, "direction": "ascending", "bps_version": "4.3.2",
                      "made_by": "ESA", "typical": .2, "rfi_corrected": True, "outline": OUTLINE} for i, pid, day in (
                          (new, "S1_G01_M05_T030", "2026-10-24"), (old, "S3_G01_M04_T030", "2026-08-13"))]}
    assert t["newer"]["pass"] == "S2_G01_M06_T030"
    assert set(rep) == {"bps_version", "image", "inputs", "searched_at", "inputs_fingerprint", "left_out", "targets",
                        "tiff", "timings", "exit_code"}
    assert (rep["bps_version"], rep["exit_code"], len(rep["inputs_fingerprint"])) == (None, 0, 64)
    assert (rep["left_out"], rep["searched_at"]) == (ctx.plan["left_out"], ctx.plan["searched_at"])
    assert set(rep["timings"]) == {"start", "end", "seconds"} and set(rep["timings"]["seconds"]) == {"download", "tiff"}
    assert saved(ctx) == rep
    assert any((ctx.in_dir / "ESA").iterdir()) == keep
    assert not [p for p in ctx.out_dir.rglob("*") if p.is_file() and SECRET.encode() in p.read_bytes()]


def test_one_product_of_esa_in_the_south_west(esactx, step):
    rep = run_all(esactx(aoi=box(-70.2, -9.4, -69.8, -9.1), alone=True))
    assert rep["targets"][0]["id"] == "L1A_S0925_W07000_20261024_20261024_ESA"
    assert step.asked[0]["tags"] == {"BPS_VERSION": "bps_version=4.5.0 was not used: ESA made this product"}


def test_esas_stacks_are_named_with_all_their_dates(esactx, srv, step):  # noqa: F811
    ctx = esactx("L1C")
    rep = run_all(ctx)
    assert srv.hits == ids(ctx) and all("_STA__1S_" in i for i in srv.hits)  # the newest date of each stack only
    assert rep["targets"][0]["id"] == NAME.replace("L1A", "L1C")
    assert [(p["date"], p["dates"]) for p in rep["tiff"]["products"]] == [
        ("2026-10-24", ["2026-10-18", "2026-10-21", "2026-10-24"]),
        ("2026-08-13", ["2026-08-07", "2026-08-10", "2026-08-13"])]


@pytest.mark.parametrize("cpu, ram_mb, threads", [(8, 28800, 4), (2, 28800, 2), (8, 4600, 3), (8, 1000, 1)])
def test_a_small_machine_draws_with_fewer_threads(esactx, step, cpu, ram_mb, threads):
    run_all(dataclasses.replace(esactx(), cpu=cpu, ram_mb=ram_mb))
    assert step.asked[0]["threads"] == threads


def test_products_made_from_l0_are_drawn(l0ctx, step):
    ctx = l0ctx()
    ctx.export = True
    rep = run_all(ctx)
    (request,), t = step.asked, rep["tiff"]
    assert [Path(p["path"]).parent.name for p in request["products"]] == UNITS
    assert all("_SCS__1S_" in p["path"] and Path(p["path"]).is_dir() for p in request["products"])
    assert {p["made_by"] for p in request["products"]} == {"this job"}
    assert request["tags"] == {"BPS_VERSION": "4.4.5"} and request["left_out"] == []
    assert [(x["id"], x["status"]) for x in rep["targets"]] == [(f"L1A_{FROM_L0}", "done")] and rep["exit_code"] == 0
    assert sorted(u["id"] for u in rep["made"]) == sorted(UNITS)
    assert all(len(u["products"]) == 3 and u["inputs"]["RAW_0S"] for u in rep["made"])
    assert (rep["bps_version"], t["bps_version_used"], t["level"], t["share_on_paper"]) == ("4.4.5", True, "L0", .98)
    assert [(p["pass"], p["date"], p["made_by"]) for p in t["products"]] == [
        (P1, "2026-10-30", "this job")] * 2 + [(P2, "2026-10-28", "this job")] * 2
    assert set(rep["passes"]) == {P1, P2} and rep["aux"] and rep["tag"] == "04.45"  # what run_l1 reports stays
    assert set(rep["timings"]["seconds"]) == {"aux", "download", "passes", "tiff"} and saved(ctx) == rep
    assert not (ctx.out_dir / "products").exists()


def test_l1b_gives_one_file(l0ctx, step):
    ctx = l0ctx("L1B")
    rep = run_all(ctx)
    assert list(step.asked[0]["files"]) == ["abs"]
    assert rep["targets"][0]["products"] == [str(ver_dir(ctx) / "TIFF" / f"L1B_{FROM_L0}_abs.tiff")]
    assert [("_DGM__1S_" in p["path"], Path(p["path"]).parent.name) for p in step.asked[0]["products"]] == [
        (True, u) for u in UNITS]


def test_a_frame_without_its_l1b_product_counts_as_failed(l0ctx, step, monkeypatch):
    real = l1run.run_l1

    def without_dgm(ctx):
        rep = real(ctx)
        u = rep["targets"][0]
        u["products"] = [p for p in u["products"] if "_DGM__1S_" not in p]
        return rep
    monkeypatch.setattr(l1run, "run_l1", without_dgm)
    rep = run_all(l0ctx("L1B"))
    bad = f"{P1}_F017_C02"
    tiff_, failed = rep["targets"]
    assert (failed["id"], failed["status"], failed["message"]) == (bad, "failed", "BPS finished without S3_DGM__1S.")
    assert tiff_["message"] == "100.0% of the area has data. The file is partial: what failed is listed below."
    assert tiff_["status"] == "done" and tiff_["id"].endswith("_BPS4.4.5_partial")
    assert len(step.asked[0]["products"]) == 3 and rep["exit_code"] == 2
    assert step.asked[0]["left_out"] == [f"{bad}: BPS finished without S3_DGM__1S."]
    assert bad not in [u["id"] for u in rep["made"]]


def test_the_newest_date_of_each_stack_is_drawn(make_l1cctx, stub_bin, step):  # noqa: F811
    ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
    ctx.export = True  # zips and deletes each stack at once in a run without tiff_only
    rep = run_all(ctx)
    assert all(Path(p["path"]).is_dir() for p in step.asked[0]["products"]) and not zips(ctx)
    drawn = [Path(p["path"]).name for p in step.asked[0]["products"]]
    assert len(drawn) == 6 and all("_STA__1S_" in n and "_C03_" in n for n in drawn)
    assert drawn == sorted(drawn, key=lambda n: n[15:])
    p1, p2 = (["2026-10-27", "2026-10-30", "2026-11-02"], ["2026-10-28", "2026-10-31", "2026-11-03"])
    esas = "this job from ESA's L1A"
    assert sorted((p["pass"], p["date"], p["dates"], p["made_by"]) for p in rep["tiff"]["products"]) == sorted(
        [(s.rsplit("_F", 1)[0], p1[-1], p1, esas) for s in (S1, S2)]
        + [(pid, days[-1], days, "this job") for pid, days in ((P1, p1), (P2, p2)) for _ in (17, 18)])
    assert rep["targets"][0]["id"] == "L1C_N0915_W07965_20261102_20261103_BPS4.4.5"
    assert len(rep["targets"]) == 1 and len(rep["made"]) == 6 and rep["exit_code"] == 0


def test_frames_that_make_no_stack_are_named_in_the_files(make_l1cctx, stub_bin, step):  # noqa: F811
    ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
    ctx.plan |= {"l1a": {}, "starts": {}, "passes": {P2: ctx.plan["passes"][P2]}}
    shorten_cycle2(ctx, P2)
    run_all(ctx)
    assert step.asked[0]["left_out"] == [f"{P2}_F019: L0 has 2 dates of it and a stack needs 3 to 7"]


# --- when something fails

def test_a_product_that_cannot_be_placed_is_named(esactx, step):
    ctx = esactx()
    old, new = ids(ctx)
    step.skipped = [{"id": old, "why": "its latitude and longitude tables are empty"}]
    rep = run_all(ctx)
    tiff_, bad = rep["targets"]
    name = "L1A_N0129_E11385_20261024_20261024_ESA_partial"  # the dates of what the files hold
    assert (tiff_["id"], tiff_["status"]) == (name, "done")
    assert tiff_["products"] == [str(p) for p in sorted((ver_dir(ctx) / "TIFF").iterdir())]
    assert bad == {"id": old, "kind": "L1A", "status": "failed", "products": [],
                   "message": "It cannot be placed on the map: its latitude and longitude tables are empty"}
    assert [p["id"] for p in rep["tiff"]["products"]] == [new] and rep["exit_code"] == 2
    assert rep["tiff"]["partial"] and all(download.done_dir(ctx.in_dir / "ESA", i) for i in (old, new))
    assert tiff_["message"] == "100.0% of the area has data. The files are partial: what failed is listed below."


@pytest.mark.parametrize("bad, n, units", [(f"{P2}_F018_C01", 3, sorted(UNITS)), (S1, 4, [S1, S2])])
def test_a_product_of_bps_that_cannot_be_placed_is_delivered(
        l0ctx, make_l1cctx, stub_bin, step, bad, n, units):  # noqa: F811
    ctx = l0ctx()
    if bad == S1:  # the stacks from ESA's L1A alone
        ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
        ctx.plan["passes"] = {}
    ctx.export, step.unplaced = True, bad
    rep = run_all(ctx)
    tiff_, product, unit = rep["targets"]
    assert (tiff_["kind"], tiff_["status"], len(tiff_["products"])) == ("TIFF", "done", 2)
    assert tiff_["id"].endswith("_partial")
    assert (product["status"], product["message"]) == ("failed", "It cannot be placed on the map: it has no annotation")
    names = [Path(p).name for p in unit["products"]]
    assert (unit["id"], unit["status"]) == (bad, "done") and product["id"] in names
    assert zips(ctx) == sorted(f"{i}.zip" for i in names) and len(names) == n
    assert sorted(u["id"] for u in rep["made"]) == [u for u in units if u != bad]
    assert rep["exit_code"] == 2 and saved(ctx) == rep
    assert intellect.export_outputs(ctx.out_dir)[0] == 2 + n  # the files, and the zips of that frame or stack


@pytest.mark.parametrize("bad", [f"{P1}_F018_C02", f"{P2}_F018_C01"])  # in the first and in the last pass
def test_a_failure_leaves_a_hole(l0ctx, step, monkeypatch, bad):
    monkeypatch.setenv("STUB_FAIL", bad)
    ctx = l0ctx()
    rep = run_all(ctx)
    why = f"BPS reported a failure; see {ver_dir(ctx) / 'logs' / f'L1_{bad}.log'}"
    assert [Path(p["path"]).parent.name for p in step.asked[0]["products"]] == [u for u in UNITS if u != bad]
    assert step.asked[0]["left_out"] == [f"{bad}: {why}"]
    tiff_, failed = rep["targets"]
    assert (tiff_["id"], tiff_["status"], failed["id"]) == (f"L1A_{FROM_L0}_partial", "done", bad)
    assert failed["message"] == f"{why}\nstub: failing on request"
    assert len(rep["made"]) == 3 and rep["exit_code"] == 2


def test_a_full_disk_stops_bps_and_what_is_ready_is_drawn(l0ctx, step, monkeypatch):
    ctx = l0ctx()
    units_raise(monkeypatch, FULL, f"{P1}_F018_C02")
    rep = run_all(ctx)
    ready = f"{P1}_F017_C02"
    assert [Path(p["path"]).parent.name for p in step.asked[0]["products"]] == [ready]
    assert told(rep["targets"][1:]) == {f"{P1}_F018_C02": "The disk is full.",
                                        P2: "Not tried, because the disk is full."}
    assert [u["id"] for u in rep["made"]] == [ready] and rep["exit_code"] == 2
    assert ctx.full  # which __main__ looks at


def test_a_date_that_drops_out_of_its_stack_is_named(make_l1cctx, stub_bin, step, monkeypatch):  # noqa: F811
    bad = f"{P2}_F017_C04"  # the newest date
    monkeypatch.setenv("STUB_FAIL", bad)
    ctx = tiff(make_l1cctx(stub_bin(), 4), "L1C")
    ctx.plan |= {"l1a": {}, "starts": {}}
    rep = run_all(ctx)
    why = f"BPS reported a failure; see {ver_dir(ctx) / 'logs' / f'L1_{bad}.log'}"
    assert step.asked[0]["left_out"] == [f"{bad}: {why}"]
    tiff_, failed = rep["targets"]
    assert (tiff_["status"], len(tiff_["products"])) == ("done", 2) and tiff_["id"].endswith("_partial")
    assert failed == {"id": bad, "kind": "L1", "status": "failed", "products": [],
                      "message": f"{why}\nstub: failing on request", "inputs": failed["inputs"]}
    assert failed["inputs"]["frame"]["id"] == 17
    assert sorted((p["pass"], p["date"]) for p in rep["tiff"]["products"]) == [
        (P1, "2026-11-05"), (P1, "2026-11-05"), (P2, "2026-11-03"), (P2, "2026-11-06")]
    assert len(rep["made"]) == 4 and rep["exit_code"] == 2


def test_no_product_over_the_area(l0ctx, step, monkeypatch):
    monkeypatch.setenv("STUB_FAR_FRAMES", "17,18")  # BPS puts both frames beside the area
    ctx = l0ctx()
    rep = run_all(ctx)
    assert rep["targets"] == [{"id": "L1A_N0915_W07965_BPS4.4.5", "kind": "TIFF", "status": "failed", "products": [],
                               "message": "BPS made no product over the area of interest."}]
    assert not step.asked and (rep["tiff"]["share_with_data"], rep["tiff"]["products"]) == (None, [])
    assert rep["exit_code"] == 1 and saved(ctx) == rep


def test_a_run_from_dates_that_make_no_stack_still_is_bpss(make_l1cctx, stub_bin, step):  # noqa: F811
    ctx = tiff(make_l1cctx(stub_bin(), 2), "L1C")  # a stack needs 3 dates
    ctx.plan |= {"l1a": {}, "starts": {}}
    rep = run_all(ctx)
    assert ctx.plan["passes"] == {} and rep["tiff"]["bps_version_used"] is True and rep["exit_code"] == 1
    assert (rep["targets"][0]["id"], rep["targets"][0]["message"]) == (
        "L1C_N0915_W07965_BPS4.4.5", "BPS made no product over the area of interest.")


@pytest.mark.parametrize("why", ["No space left on device", "No pixel of the area has data."])
def test_bps_products_are_delivered_when_the_tiff_step_fails(l0ctx, step, why):
    step.error = why
    ctx = l0ctx()
    ctx.export = True
    rep = run_all(ctx)
    tiff_, *units = rep["targets"]
    assert tiff_ == {"id": f"L1A_{FROM_L0}", "kind": "TIFF", "status": "failed", "products": [], "message": why}
    assert not list((ver_dir(ctx) / "TIFF").iterdir())
    assert sorted((u["id"], u["status"]) for u in units) == sorted((u, "done") for u in UNITS) and "made" not in rep
    assert zips(ctx) == sorted(f"{Path(p).name}.zip" for u in units for p in u["products"]) and len(zips(ctx)) == 12
    assert rep["exit_code"] == 2 and rep["tiff"]["share_with_data"] is None and saved(ctx) == rep


def test_a_full_disk_while_bps_products_are_zipped_loses_nothing(l0ctx, step, monkeypatch):
    step.error = "No pixel of the area has data."
    ctx = l0ctx()
    ctx.export = True
    real = intellect.export_product

    def export(prod, out_dir):
        if len(zips(ctx)) == 5:
            raise OSError(28, "No space left on device")
        return real(prod, out_dir)
    monkeypatch.setattr(intellect, "export_product", export)
    rep = run_all(ctx)
    assert ctx.full and rep["exit_code"] == 2 and saved(ctx) == rep
    assert rep["targets"][0]["message"] == step.error and len(zips(ctx)) == 5
    assert intellect.export_outputs(ctx.out_dir)[0] == 12  # as __main__ does once it has made room


def test_esas_products_are_not_delivered_when_the_tiff_step_fails(esactx, step):
    ctx = esactx()
    old, new = ids(ctx)
    ctx.export = True
    step.error, step.skipped = "No pixel of the area has data.", [{"id": old, "why": "it has no annotation"}]
    rep = run_all(ctx)
    assert [(t["id"], t["status"], t["message"]) for t in rep["targets"]] == [
        (NAME, "failed", "No pixel of the area has data."),
        (old, "failed", "It cannot be placed on the map: it has no annotation")]
    assert rep["exit_code"] == 1 and "made" not in rep and not (ctx.out_dir / "products").exists()
    assert all(download.done_dir(ctx.in_dir / "ESA", i) for i in (old, new))  # running again needs no download


def test_a_second_run_over_the_same_folder(esactx, step):
    ctx = esactx()
    first = [Path(p) for p in run_all(ctx)["targets"][0]["products"]]
    ctx.cfg = dataclasses.replace(ctx.cfg, bps_version="4.4.5")
    left = ver_dir(ctx) / "TIFF" / "L1A_of_a_stopped_run_abs.part"
    left.parent.mkdir(parents=True)
    left.write_text("half")
    rep = run_all(ctx)
    second = [ver_dir(ctx) / "TIFF" / p.name for p in first]
    assert not left.exists() and rep["targets"][0]["products"] == [str(p) for p in second]
    assert intellect.export_outputs(ctx.out_dir)[0] == 2
    assert {p.name: p.read_text() for p in (ctx.out_dir / "products").iterdir()} == {
        f"{NAME}_abs.tiff": "abs 2", f"{NAME}_phase.tiff": "phase 2"}
    assert [p.read_text() for p in first] == ["abs 1", "phase 1"]


def test_a_second_area_over_the_same_folder_gets_its_own_frames(l0ctx, step, count, monkeypatch):  # noqa: F811
    def run(aoi, lat):
        """The frames drawn over this area, and the L1 runs so far. BPS's new products lie at this latitude."""
        monkeypatch.setenv("STUB_FOOTPRINT", f"{lat} -79.7 {lat} -79.6 {lat + .1} -79.6 {lat + .1} -79.7")
        ctx = l0ctx()  # with its L0, which a finished pass deletes
        del ctx.plan["passes"][P2]
        ctx.cfg = dataclasses.replace(ctx.cfg, aoi=aoi)
        run_all(ctx)
        paths = [Path(p["path"]) for p in step.asked[-1]["products"]]
        assert all(p.is_dir() for p in paths)
        return [p.parent.name for p in paths], count().count("L1")
    first, second = box(-79.8, 9.0, -79.5, 9.3), box(-79.8, 10.5, -79.5, 11.2)  # frame 18 ends near the second
    south, north = ([f"{P1}_F{n:03d}_C02" for n in pair] for pair in ((17, 18), (19, 20)))
    assert run(first, 9.1) == (south, 2)
    monkeypatch.setenv("STUB_FAIL", north[1])
    assert run(second, 10.8) == (north[:1], 4)  # the marker of the first area stays, so its products must too
    monkeypatch.delenv("STUB_FAIL")
    assert run(first, 9.1) == (south, 4)
    assert run(second, 10.8) == (north, 5)
    assert run(first, 9.1) == (south, 5) and count().count("L1F") == 1


@pytest.mark.parametrize("gone", ["", "/BIO_S3_SCS__1S_*"])  # by a plain L1 run of another area, or by hand
def test_a_frame_whose_products_are_gone_is_made_again(l0ctx, step, count, gone):  # noqa: F811
    run_all(l0ctx())
    ctx = l0ctx()  # with its L0, which a finished pass deletes
    shutil.rmtree(next((ver_dir(ctx) / "L1").glob(UNITS[1] + gone)))
    rep = run_all(ctx)
    paths = [Path(p["path"]) for p in step.asked[1]["products"]]
    assert [p.parent.name for p in paths] == UNITS and all(p.is_dir() for p in paths)
    assert count().count("L1") == 4 + 1 and count().count("L1F") == 2 and rep["exit_code"] == 0


def test_only_the_downloads_of_this_run_are_deleted(esactx, step):
    ctx = esactx()
    kept = ctx.in_dir / "ESA" / "BIO_kept_by_an_earlier_run"  # with keep_l1c=true
    kept.mkdir(parents=True)
    kept.with_name(f"{kept.name}.complete").write_text("")
    kept.with_name("BIO_of_a_killed_run.zip.part").write_text("half")
    run_all(ctx)
    assert sorted(p.name for p in kept.parent.iterdir()) == [kept.name, f"{kept.name}.complete"]


def test_the_files_get_their_names_before_the_report_says_done(esactx, step, monkeypatch):
    ctx, real, seen = esactx(), Path.replace, []

    def replace(path, target):
        if path.suffix == ".part" and path.parent.name == "TIFF":
            seen.append(saved(ctx)["targets"][0]["status"])
        return real(path, target)
    monkeypatch.setattr(Path, "replace", replace)
    run_all(ctx)
    assert seen == ["failed", "failed"] and saved(ctx)["targets"][0]["status"] == "done"


def test_the_report_says_failed_until_the_files_exist(l0ctx, step, monkeypatch):
    bad = f"{P2}_F018_C01"
    monkeypatch.setenv("STUB_FAIL", bad)
    run_all(l0ctx())
    tiff_, *units = step.report["targets"]
    assert tiff_ == {"id": f"L1A_{FROM_L0}", "kind": "TIFF", "status": "failed", "products": [],
                     "message": "The files were not finished."}
    assert {u["id"]: u["status"] for u in units} == dict.fromkeys(UNITS, "done") | {bad: "failed"}
    assert step.report["exit_code"] == 2 and step.report["tiff"]["share_with_data"] is None


@pytest.mark.parametrize("normal", [.9, 100.0, None])  # None: the product has no value at all
def test_values_far_too_large_give_a_warning(esactx, step, caplog, normal):
    ctx = esactx()
    old, new = ids(ctx)
    step.typical = {old: normal, new: 251234.5}
    rep = run_all(ctx)
    assert [r.getMessage() for r in caplog.records if r.levelname == "WARNING"] == [
        f"{new} holds values far too large (typical absolute value 251234, normal values are 0.04 to 0.9). "
        "It is delivered as it is."]
    assert [p["typical"] for p in rep["tiff"]["products"]] == [251234.5, normal] and rep["exit_code"] == 0


# --- the TIFF step itself

def test_the_step_runs_geotiff_with_the_python_of_the_chosen_bps(esactx):
    ctx, request = esactx(), {"level": "L1A", "tags": {"BPS_VERSION": "4.5.0"}}
    python(ctx, """echo "$PROJ_DATA" "$@" >&2; cat "$3" >&2; echo "GDAL says something"; echo '{"ok": true}'""")
    assert tiffrun.step(ctx, request) == {"ok": True}
    said, asked = (ver_dir(ctx) / "logs" / "TIFF.log").read_text().splitlines()
    proj, i, script, path = said.split()
    assert (Path(proj), i) == (ctx.bin_dir.parent / "share" / "proj", "-I")
    assert Path(script) == Path(tiffrun.__file__).with_name("geotiff.py")
    assert Path(path).parent == ctx.work_root / "tiff" and json.loads(asked) == request
    assert not (ctx.work_root / "tiff").exists()
    tiffrun.step(ctx, request, "TIFF_angles")
    assert (ver_dir(ctx) / "logs" / "TIFF_angles.log").is_file()


@pytest.mark.parametrize("script, why", [
    ("echo first; echo out of luck >&2; exit 3", "The TIFF step exited with code 3; see {}\nout of luck"),
    ("kill -9 $$", "The TIFF step ran out of memory (limit 32 GB, needs about 4 GB); raise Docker's memory."),
    ("printf '\\377\\n'", "The TIFF step exited with code 0; see {}"),
    ("true", "The TIFF step exited with code 0; see {}")])
def test_a_step_that_dies_is_explained(esactx, script, why):
    ctx = esactx()
    python(ctx, script)
    rep = run_all(ctx)
    assert [(t["id"], t["status"], t["message"]) for t in rep["targets"]] == [
        (NAME, "failed", why.format(ver_dir(ctx) / "logs" / "TIFF.log"))]
    assert rep["exit_code"] == 1


@pytest.mark.parametrize("script, why", [
    (f'echo half > "{{}}/L1A_{FROM_L0}_abs.part"; kill -9 $$', "The TIFF step ran out of memory (limit 32 GB, needs"),
    (None, "The TIFF step could not run: [Errno 2] No such file or directory: ")])
def test_bps_products_are_delivered_whatever_happens_to_the_step(l0ctx, script, why):
    ctx = l0ctx()
    ctx.export = True
    if script:
        python(ctx, script.format(ver_dir(ctx) / "TIFF"))
    else:
        (ctx.bin_dir / "python").unlink(missing_ok=True)
    rep = run_all(ctx)
    assert rep["targets"][0]["status"] == "failed" and rep["targets"][0]["message"].startswith(why)
    assert len(zips(ctx)) == 12 and rep["exit_code"] == 2 and not list((ver_dir(ctx) / "TIFF").iterdir())


# --- ESA's products and BPS's in one run

@pytest.fixture
def mixedctx(l0ctx, esactx):
    """make(out, **cfg): l0ctx's two passes, and two products of ESA of August and October."""
    def make(out="L1A", **kw):
        ctx, tf = l0ctx(out), esactx(out).plan["tiff"]
        ctx.plan["tiff"] |= {"units": tf["units"], "level": f"ESA's {out} and L0"}
        ctx.cfg = dataclasses.replace(ctx.cfg, **kw)
        ctx.token = FakeToken()
        return ctx
    return make


MIXED = "L1A_N0915_W07965_20260813_20261030_ESA_BPS4.4.5"
REPLACED = "If ESA has replaced this product, run again with refresh_plan=true."


def names(step):
    """The products of the last request: ESA's by their name, BPS's by the folder of their unit."""
    return [Path(p["path"]).name if p["made_by"] == "ESA" else Path(p["path"]).parent.name
            for p in step.asked[-1]["products"]]


def sha(ids):
    return hashlib.sha256(json.dumps(ids).encode()).hexdigest()


def stop_bps(monkeypatch, error):
    def stop(ctx):
        raise error
    monkeypatch.setattr(l1run, "choose_aux", stop)


STOPS = [PreflightError("Too little memory."), RunError("No readable AUX_INS."), ValueError("out of the units")]


def test_products_of_esa_and_of_bps_make_one_file(mixedctx, step, monkeypatch):
    ctx, real, bps = mixedctx(), l1run.run_l1, []

    def run_l1(c):
        rep = real(c)
        bps.append(rep["inputs_fingerprint"])
        return rep
    monkeypatch.setattr(l1run, "run_l1", run_l1)
    rep = run_all(ctx)
    old, new = ids(ctx)
    assert names(step) == [old, new, *UNITS]  # oldest first
    assert step.asked[0]["tags"] == {"BPS_VERSION": "4.4.5 for what this job made. ESA made the other products"}
    (t,) = rep["targets"]
    assert (t["id"], t["status"], rep["exit_code"]) == (MIXED, "done", 0)
    assert [p["made_by"] for p in rep["tiff"]["products"]] == ["this job"] * 4 + ["ESA"] * 2
    assert len(rep["made"]) == 4 and rep["bps_version"] == "4.4.5" and rep["tiff"]["partial"] is False
    assert rep["tiff"]["bps_version_used"] is True and rep["inputs_fingerprint"] == sha([bps[0], *sorted([old, new])])
    assert not list((ctx.in_dir / "ESA").iterdir()) and saved(ctx) == rep


def test_one_maker_alone_keeps_its_fingerprint(l0ctx, esactx, step, monkeypatch):
    ctx = esactx()
    assert run_all(ctx)["inputs_fingerprint"] == sha(sorted(ids(ctx)))
    real, bps = l1run.run_l1, []

    def run_l1(c):
        rep = real(c)
        bps.append(rep["inputs_fingerprint"])
        return rep
    monkeypatch.setattr(l1run, "run_l1", run_l1)
    assert run_all(l0ctx())["inputs_fingerprint"] == bps[0]


@pytest.mark.parametrize("again", [False, True])
def test_a_product_that_cannot_be_downloaded_is_tried_again_and_left_out(mixedctx, srv, step, again,  # noqa: F811
                                                                         monkeypatch):
    ctx = mixedctx()
    old, new = ids(ctx)
    route = srv.routes.pop(("GET", f"/{new}.zip"))
    if again:
        real = l1run.run_l1

        def back(c):
            srv.routes["GET", f"/{new}.zip"] = route
            return real(c)
        monkeypatch.setattr(l1run, "run_l1", back)
    rep = run_all(ctx)
    assert names(step) == [old, *[new] * again, *UNITS]
    t, *failed = rep["targets"]
    if again:
        assert (t["id"], t["status"], failed, rep["exit_code"]) == (MIXED, "done", [], 0)
        return
    why = f"Could not download {new}: download failed after 5 attempts: HTTP 404. {REPLACED}"
    assert (t["id"], t["status"], rep["exit_code"]) == (f"{MIXED}_partial", "done", 2)
    assert failed == [{"id": new, "kind": "L1A", "status": "failed", "products": [], "message": why}]
    assert step.asked[0]["left_out"] == [f"{new}: {why}"]
    assert all(Path(p).name.startswith(t["id"]) for p in t["products"]) and len(t["products"]) == 2
    assert download.done_dir(ctx.in_dir / "ESA", old)  # a rerun continues from here


USED_AS_WELL = "BPS did not make everything, so ESA's other images of the area are used as well."


@pytest.fixture
def sparectx(mixedctx):
    """mixedctx, whose plan has ESA's two products only as spare: BPS is to make everything."""
    def make(out="L1A"):
        ctx = mixedctx(out)
        ctx.plan["tiff"] |= {"spare": ctx.plan["tiff"]["units"], "units": []}
        return ctx
    return make


def spares(ctx):
    return [u["product"]["id"] for u in ctx.plan["tiff"]["spare"]]


@pytest.mark.parametrize("fail, made", [(f"{P1}_F017_C02<", [UNITS[0], UNITS[1], UNITS[3]]), ("L1_", [])])
def test_esas_other_images_fill_in_where_bps_does_not_make_all(sparectx, step, monkeypatch, caplog, fail, made):
    caplog.set_level("INFO")
    monkeypatch.setenv("STUB_FAIL", fail)
    ctx = sparectx()
    old, new = spares(ctx)
    rep = run_all(ctx)
    assert names(step) == [old, new, *made] and USED_AS_WELL in caplog.messages
    assert rep["targets"][0]["status"] == "done" and rep["targets"][0]["id"].endswith("_partial")
    assert rep["exit_code"] == 2
    assert all(download.done_dir(ctx.in_dir / "ESA", i) for i in (old, new))  # kept for a rerun
    monkeypatch.delenv("STUB_FAIL")
    again = sparectx()  # the rerun: BPS makes all, and the downloads of the failed run go
    assert run_all(again)["exit_code"] == 0 and names(step) == UNITS
    assert not list((again.in_dir / "ESA").iterdir())


def test_no_spare_download_when_bps_makes_all(sparectx, srv, step, caplog):  # noqa: F811
    caplog.set_level("INFO")
    ctx = sparectx()
    assert run_all(ctx)["exit_code"] == 0
    assert srv.hits == [] and names(step) == UNITS and USED_AS_WELL not in caplog.messages


def test_esas_other_images_fill_in_where_all_of_bpss_lie_beside_the_area(sparectx, step, monkeypatch):
    monkeypatch.setenv("STUB_FAR_FRAMES", "17,18")
    ctx = sparectx()
    rep = run_all(ctx)
    assert names(step) == spares(ctx) and len(rep["targets"]) == 1 and rep["exit_code"] == 0


@pytest.mark.parametrize("error", STOPS)
def test_esas_other_images_are_delivered_when_bps_cannot_start(sparectx, step, monkeypatch, error):
    stop_bps(monkeypatch, error)
    ctx = sparectx()
    rep = run_all(ctx)
    assert names(step) == spares(ctx) and [t["id"] for t in rep["targets"][1:]] == ["BPS"] and rep["exit_code"] == 2


def test_no_spare_download_on_a_full_disk(sparectx, srv, step, monkeypatch):  # noqa: F811
    units_raise(monkeypatch, FULL, f"{P1}_F017_C02")
    ctx = sparectx()
    rep = run_all(ctx)
    assert ctx.full and srv.hits == [] and not {t["id"] for t in rep["targets"]} & set(spares(ctx))


def test_nothing_at_all_where_the_spare_cannot_be_downloaded_either(sparectx, srv, step, monkeypatch):  # noqa: F811
    monkeypatch.setenv("STUB_FAIL", "L1_")
    ctx = sparectx()
    for i in spares(ctx):
        del srv.routes["GET", f"/{i}.zip"]
    rep = run_all(ctx)
    assert rep["targets"][0]["message"] == "No product could be downloaded or made." and rep["exit_code"] == 1
    assert {t["id"] for t in rep["targets"]} >= set(spares(ctx))


ONE_DATE = f"{P2}_F017_C04"  # it drops out of its stack


@pytest.mark.parametrize("fail, frames, used", [
    (ONE_DATE, [17], False), (ONE_DATE, [17, 99], True),  # no date of the raw data holds frame 99
    (ONE_DATE, [], False), ("L1_", [], True), (f"L1/{P1}_F", [], True)])  # []: passes that ESA's L1A does not know
def test_a_stack_takes_the_spare_only_when_it_is_not_made(make_l1cctx, stub_bin, esactx, step,  # noqa: F811
                                                          monkeypatch, fail, frames, used):
    monkeypatch.setenv("STUB_FAIL", fail)
    ctx, tf = tiff(make_l1cctx(stub_bin(), 4), "L1C"), esactx("L1C").plan["tiff"]
    ctx.token = FakeToken()
    ctx.plan |= {"l1a": {}, "starts": {f"{P2}_F{f:03d}": {"start": "L0", "why": "x"} for f in frames}}
    ctx.plan["tiff"] |= {"spare": tf["units"]}
    rep = run_all(ctx)
    assert any(t["status"] == "failed" and t["kind"] == "L1" for t in rep["targets"])
    esas = [i for i in names(step) if i.startswith("BIO_")]  # BPS's are named after their unit
    assert esas == ([u["product"]["id"] for u in tf["units"]] if used else [])


@pytest.mark.parametrize("why, hint", [("HTTP 404", f" {REPLACED}"), ("the access token has expired", ""),
                                       ("HTTP 500", "")])
def test_only_a_404_says_that_esa_may_have_replaced_the_product(esactx, step, monkeypatch, why, hint):
    def fetch(p, dest, token):
        raise download.DownloadError(f"{p['id']}: {why}")
    monkeypatch.setattr(download, "fetch", fetch)
    ctx = esactx()
    old, new = ids(ctx)
    assert [t["message"] for t in run_all(ctx)["targets"][1:]] == [
        f"Could not download {i}: {why}.{hint}" for i in (old, new)]


@pytest.mark.parametrize("error", [*STOPS, "no_bps"])
def test_esas_part_is_delivered_when_bps_cannot_start(mixedctx, step, monkeypatch, error):
    ctx = mixedctx()
    if error == "no_bps":
        error = "Docker has only 4 GB."
        ctx.plan |= {"passes": {}, "l1a": {}, "no_bps": error}
        why = error
    else:
        stop_bps(monkeypatch, error)
        why = f"ValueError: {error}" if isinstance(error, ValueError) else str(error)
    rep = run_all(ctx)
    t, failed = rep["targets"]
    assert (t["id"], t["status"], rep["exit_code"]) == (
        "L1A_N0915_W07965_20260813_20261024_ESA_partial", "done", 2)
    assert failed == {"id": "BPS", "kind": "L1A", "status": "failed", "products": [], "message": why}
    assert names(step) == ids(ctx) and saved(ctx) == rep and rep["tiff"]["bps_version_used"] is False


@pytest.mark.parametrize("error", STOPS)
def test_without_esas_part_what_stops_bps_stops_the_job(l0ctx, step, monkeypatch, error):
    ctx = l0ctx()
    stop_bps(monkeypatch, error)
    with pytest.raises(type(error)):
        run_all(ctx)
    assert not step.asked


@pytest.mark.parametrize("first", [False, True])
def test_a_full_disk_during_a_download_leaves_bps_out(mixedctx, step, count, monkeypatch, first):  # noqa: F811
    ctx = mixedctx()
    old, new = ids(ctx)
    real, tried = download.fetch, []

    def fetch(p, dest, token):
        tried.append(p["id"])
        if p["id"] == (old if first else new):
            raise FULL
        return real(p, dest, token)
    monkeypatch.setattr(download, "fetch", fetch)
    rep = run_all(ctx)
    full = f"Could not download {old if first else new}: The disk is full."
    want = {"BPS": NO_ROOM, old: full, new: NO_ROOM} if first else {"BPS": NO_ROOM, new: full}
    assert {t["id"]: t["message"] for t in rep["targets"][1 - first:] if t["status"] == "failed" and t["kind"] != "TIFF"
            } == want
    assert tried == ([old] if first else [old, new]) and count() == [] and ctx.full
    assert rep["exit_code"] == (1 if first else 2)
    if not first:
        assert names(step) == [old]


def test_what_is_downloaded_is_drawn_although_the_disk_is_full(esactx, step, monkeypatch):
    ctx = esactx()
    old, new = ids(ctx)
    run_all(dataclasses.replace(ctx, cfg=dataclasses.replace(ctx.cfg, keep_l1c=True)))
    download.remove(ctx.in_dir / "ESA", old)
    real = download.fetch

    def fetch(p, dest, token):
        if p["id"] == old:
            raise FULL
        return real(p, dest, token)
    monkeypatch.setattr(download, "fetch", fetch)
    run_all(ctx)
    assert names(step) == [new]


def test_nothing_at_all(mixedctx, srv, step, monkeypatch):  # noqa: F811
    stop_bps(monkeypatch, PreflightError("Too little memory."))
    ctx = mixedctx()
    old, new = ids(ctx)
    for k in [k for k in srv.routes if k[1].endswith(".zip")]:
        del srv.routes[k]
    rep = run_all(ctx)
    assert [(t["id"], t["status"]) for t in rep["targets"][1:]] == [("BPS", "failed"), (old, "failed"), (new, "failed")]
    t = rep["targets"][0]
    assert (t["status"], t["message"], t["products"]) == ("failed", "No product could be downloaded or made.", [])
    assert rep["exit_code"] == 1 and not step.asked and saved(ctx) == rep and rep["tiff"]["partial"] is False


@pytest.mark.parametrize("out, share, message", [
    ("L1A", .985, "98.5% of the area has data. The files are partial: there is no data for the rest."),
    ("L1B", .985, "98.5% of the area has data. The file is partial: there is no data for the rest."),
    ("L1A", .99, "99.0% of the area has data.")])
def test_less_than_the_whole_area_is_partial(esactx, step, out, share, message):
    ctx, step.share = esactx(out), share
    rep = run_all(ctx)
    t = rep["targets"][0]
    assert t["message"] == message and rep["exit_code"] == 0 and rep["tiff"]["partial"] is (share < .99)
    assert t["id"].endswith("_ESA_partial" if share < .99 else "_ESA")
    assert not list((ctx.in_dir / "ESA").iterdir())  # nothing failed, so nothing is kept for a rerun


@pytest.mark.parametrize("planned", [True, False])
def test_a_planned_stack_without_enough_dates_counts_as_failed(make_l1cctx, stub_bin, step, planned):  # noqa: F811
    ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
    sid = f"{P2}_F019"
    ctx.plan |= {"l1a": {}, "starts": {sid: {"start": "L0", "why": "x"}} if planned else {},
                 "passes": {P2: ctx.plan["passes"][P2]}}
    shorten_cycle2(ctx, P2)
    rep = run_all(ctx)
    why = "L0 has 2 dates of it and a stack needs 3 to 7"
    assert step.asked[0]["left_out"] == [f"{sid}: {why}"]
    failed = [t for t in rep["targets"] if t["status"] == "failed"]
    assert failed == ([{"id": sid, "kind": "L1C", "status": "failed", "products": [], "message": why}]
                      if planned else [])
    assert rep["tiff"]["partial"] is planned and rep["exit_code"] == (2 if planned else 0)


def test_every_planned_stack_that_is_not_in_the_file_is_listed_once(make_l1cctx, stub_bin, step, monkeypatch):  # noqa: F811
    real = l1crun._download_l0

    def download_l0(c, pid, choices):
        return "Download failed: x" if pid == P1 else real(c, pid, choices)
    monkeypatch.setattr(l1crun, "_download_l0", download_l0)
    ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
    made, few, none, of_failed = f"{P2}_F017", f"{P2}_F019", f"{P2}_F099", f"{P1}_F017"
    ctx.plan |= {"l1a": {}, "starts": {s: {"start": "L0", "why": "x"} for s in (made, few, none, of_failed)}}
    shorten_cycle2(ctx, P2)
    rep = run_all(ctx)
    failed = [(t["id"], t["message"]) for t in rep["targets"] if t["status"] == "failed"]
    assert sorted(failed) == [(P1, "Download failed: x"), (few, "L0 has 2 dates of it and a stack needs 3 to 7"),
                              (none, "BPS found this frame on no date of the raw data.")]
    assert rep["tiff"]["partial"] and rep["exit_code"] == 2
    assert not [x for x in step.asked[0]["left_out"] if x.startswith(made)]


def test_the_planned_stacks_are_not_listed_again_when_bps_as_a_whole_failed(make_l1cctx, stub_bin, step):  # noqa: F811
    ctx = tiff(make_l1cctx(stub_bin(), 3), "L1C")
    ctx.plan |= {"passes": {}, "l1a": {}, "no_bps": "no", "starts": {f"{P2}_F017": {"start": "L0", "why": "x"}}}
    assert [t["id"] for t in run_all(ctx)["targets"][1:]] == ["BPS"]


def test_the_third_file_is_made_after_the_other_two(esactx, step):
    ctx = esactx(tiff_angles=True)
    ctx.cfg = dataclasses.replace(ctx.cfg, tiff_angles=True)
    old, new = ids(ctx)
    step.skipped = [{"id": old, "why": "it has no annotation"}]
    rep = run_all(ctx)
    folder, name = ver_dir(ctx) / "TIFF", rep["targets"][0]["id"]
    first, second = step.asked
    assert step.names == ["TIFF", "TIFF_angles"]
    assert second == first | {"files": {"angles": str(folder / f"{name}_angles.part")},
                              "products": first["products"][1:], "left_out": [f"{old}: it has no annotation"]}
    assert step.reports[1]["targets"][0]["products"] == [str(folder / f"{name}_{c}.tiff") for c in ("abs", "phase")]
    files = [folder / f"{name}_{c}.tiff" for c in ("abs", "phase", "angles")]
    assert rep["targets"][0]["products"] == [str(f) for f in files] and sorted(folder.iterdir()) == sorted(files)
    assert saved(ctx) == rep and rep["exit_code"] == 2


def test_no_third_file_without_the_first_two(mixedctx, step):
    step.error = "No pixel of the area has data."
    ctx = mixedctx(tiff_angles=True)
    ctx.export = True
    rep = run_all(ctx)
    units = [t for t in rep["targets"] if t["id"] in UNITS]
    assert sorted((u["id"], u["status"]) for u in units) == sorted((u, "done") for u in UNITS) and len(zips(ctx)) == 12
    assert all(download.done_dir(ctx.in_dir / "ESA", i) for i in ids(ctx))
    assert rep["exit_code"] == 2 and step.names == ["TIFF"] and rep["tiff"]["partial"] is False


@pytest.mark.parametrize("how", ["answer", "OSError"])
def test_a_failed_third_file_leaves_the_first_two(mixedctx, step, monkeypatch, how):
    why = "GDAL could not write the files."
    if how == "answer":
        step.angles_error = why
    else:
        def fail(ctx, request, name="TIFF"):
            if name == "TIFF_angles":
                Path(request["files"]["angles"]).write_text("half")
                raise OSError("boom")
            return step(ctx, request, name)
        monkeypatch.setattr(tiffrun, "step", fail)
        why = "The TIFF step could not run: boom"
    ctx = mixedctx(tiff_angles=True)
    rep = run_all(ctx)
    t, failed = rep["targets"]
    assert (t["id"], t["status"], len(t["products"]), rep["exit_code"]) == (MIXED, "done", 2, 2)
    assert failed == {"id": f"{MIXED}_angles", "kind": "TIFF", "status": "failed", "products": [], "message": why}
    assert sorted(str(p) for p in (ver_dir(ctx) / "TIFF").iterdir()) == t["products"] and saved(ctx) == rep
    assert all(download.done_dir(ctx.in_dir / "ESA", i) for i in ids(ctx))


@pytest.mark.parametrize("first, third, partial", [
    (1.0, .524, True), (.995, .988, True), (1.0, .99, False), (.95, .95, False), (.95, .945, False), (.95, .93, True)])
def test_a_third_file_with_less_data_says_so_in_its_name(esactx, step, caplog, first, third, partial):
    ctx = esactx(tiff_angles=True)
    ctx.cfg = dataclasses.replace(ctx.cfg, tiff_angles=True)
    step.share, step.angles_share = first, third
    rep = run_all(ctx)
    t, folder = rep["targets"][0], ver_dir(ctx) / "TIFF"
    last = folder / f"{t['id']}_angles{'_partial' * partial}.tiff"
    said = f"The file with the angles is partial: it has data in only {third:.1%} of the area."
    assert t["products"][2] == str(last) and sorted(folder.iterdir()) == sorted(map(Path, t["products"]))
    assert t["message"].endswith(f" {said}") is partial
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith("The file ")] == [said] * partial
    assert rep["exit_code"] == 0 and rep["tiff"]["partial"] is (first < .99) and saved(ctx) == rep


def test_a_third_file_of_an_earlier_run_goes(esactx, step):
    ctx = esactx()
    folder = ver_dir(ctx) / "TIFF"
    folder.mkdir(parents=True)
    for kind in ("angles", "angles_partial"):
        (folder / f"{NAME}_{kind}.tiff").write_text("of an earlier run")
    step.error = "No pixel of the area has data."
    run_all(ctx)
    assert len(list(folder.iterdir())) == 2  # no new files, so they stay with those of their run
    step.error = None
    rep = run_all(ctx)
    assert sorted(folder.iterdir()) == sorted(map(Path, rep["targets"][0]["products"]))


def no_report_from_bps(monkeypatch, code):
    """The first write of run_report.json, which is BPS's, fails."""
    real, failed = Path.write_text, []

    def write_text(path, *args, **kw):
        if path.name.startswith("run_report.json") and not failed:
            failed.append(path)
            raise OSError(code, "cannot write")
        return real(path, *args, **kw)
    monkeypatch.setattr(Path, "write_text", write_text)


@pytest.mark.parametrize("code", [28, 5])
@pytest.mark.parametrize("out", ["L1A", "L1C"])
def test_bps_products_are_drawn_when_bpss_report_cannot_be_written(
        l0ctx, make_l1cctx, stub_bin, step, monkeypatch, out, code):  # noqa: F811
    ctx = l0ctx() if out == "L1A" else tiff(make_l1cctx(stub_bin(), 3), "L1C")
    if out == "L1C":
        ctx.plan |= {"l1a": {}, "starts": {}}
    no_report_from_bps(monkeypatch, code)
    rep = run_all(ctx)
    assert rep["targets"][0]["status"] == "done" and rep["made"] and rep["exit_code"] == 0
    assert step.asked[0]["products"] and ctx.full is (code == 28) and saved(ctx) == rep


def test_without_tiff_only_a_report_that_cannot_be_written_stops_the_run(tmp_path, stub_bin, monkeypatch):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    ctx = make_l1ctx(tmp_path, stub_bin())
    no_report_from_bps(monkeypatch, 5)
    with pytest.raises(OSError, match="cannot write"):
        l1run.run_l1(ctx)


def test_a_download_that_is_not_tried_again_keeps_its_first_reason(esactx, step, monkeypatch):
    ctx = esactx()
    old, new = ids(ctx)
    tried = []

    def fetch(p, dest, token):
        tried.append(p["id"])
        if len(tried) > 2:
            raise FULL
        raise download.DownloadError(f"{p['id']}: HTTP 404")
    monkeypatch.setattr(download, "fetch", fetch)
    rep = run_all(ctx)
    assert tried == [old, new, old]
    assert told(rep["targets"][1:]) == {old: f"Could not download {old}: The disk is full.",
                                        new: f"Could not download {new}: HTTP 404. {REPLACED}"}


@pytest.mark.parametrize("share, raw, said", [
    (.921, True, ["Without BPS's correction of radio interference: {}, {}",
                  "Only 92.1% of the area has data, but the plan said 97.4%. Very steep mountains can leave holes."]),
    (.965, False, [])])
def test_what_the_log_says_of_the_files(esactx, step, caplog, share, raw, said):
    ctx = esactx()
    old, new = ids(ctx)
    ctx.plan["tiff"]["share"], step.share = .974, share
    step.rfi = {old: False, new: False} if raw else {old: None}
    caplog.set_level(logging.INFO)
    run_all(ctx)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith(("Without BPS", "Only "))]
    assert lines == [x.format(old, new) for x in said]


@pytest.mark.parametrize("how", ["failed", "skipped"])
def test_no_mountains_are_blamed_when_a_product_is_missing(esactx, srv, step, caplog, how):  # noqa: F811
    ctx = esactx()
    old, new = ids(ctx)
    ctx.plan["tiff"]["share"], step.share = .974, .921
    if how == "failed":
        del srv.routes["GET", f"/{old}.zip"]
    else:
        step.skipped = [{"id": old, "why": "it has no annotation"}]
    run_all(ctx)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Only ")]
    assert lines == ["Only 92.1% of the area has data, but the plan said 97.4%."]


def test_the_name_says_who_made_what_the_files_hold(mixedctx, step):
    ctx = mixedctx()
    step.skipped = [{"id": i, "why": "it has no annotation"} for i in ids(ctx)]
    t = run_all(ctx)["targets"][0]
    assert t["id"] == f"L1A_{FROM_L0}_partial"
