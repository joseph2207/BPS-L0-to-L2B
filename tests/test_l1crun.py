import dataclasses
import json
import logging
import re
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from itertools import groupby
from operator import itemgetter
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import download, intellect, l0plan, l1crun, l1run, runner
from bpsrun.config import Config
from bpsrun.l1crun import check_fnf, choose_pps, pps_dates, run_l1c, sta, stacks_of_pass
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, exit_code, ver_dir
from bpsrun.versions import tag_for
from tests.catitems import level_id
from tests.test_l1run import (INS_NEW, given_choices, P1, P2, PASSES, PP1_NEW, SECRET, VALID, aux_p, count, l1_entry,  # noqa: F401
                              make_l1ctx, prepare_l0, product, raw_id, FULL, NO_ROOM, told, units_raise)

SID = f"{P1}_F017"
PPS = {"AUX_PPS___": {"id": "BIO_AUX_PPS___20260101T000000_20270101T000000_01_E00A"}}
PPS_NEW = {"AUX_PPS___": {"id": "BIO_AUX_PPS___20260101T000000_20270101T000000_01_E00B"}}
FNF_MSG = "BPS stacked without the FNF mask; see {}."


def scs_product(root, cycle, frame=17, baseline="01", lon=-79.7):
    """An SCS__1S folder as the stub's L1 writes it, with a 0.1 degree square footprint from lon."""
    t = datetime(2026, 10, 27, 10) + timedelta(days=3 * (cycle - 1))
    s = t.strftime("%Y%m%dT%H%M%S")
    name = level_id(ptype="SCS__1S", start=s, stop=s, cycle=cycle, frame=frame, baseline=baseline, gen="E005AA")
    d = root / name
    (d / "annotation").mkdir(parents=True)
    (d / "data.txt").write_text("SCS__1S")
    fp = f"9.1 {lon} 9.1 {lon + .1} 9.2 {lon + .1} 9.2 {lon}"
    (d / "annotation" / f"{name.lower()}_annot.xml").write_text(
        f"<main><sarImage><footprint>{fp}</footprint></sarImage></main>")
    return d


@pytest.fixture
def stactx(tmp_path, stub_bin):
    ctx = make_l1ctx(tmp_path, stub_bin())
    fnf = tmp_path / "res" / "fnf"
    fnf.mkdir()
    ctx.resources = {"FNF": fnf}
    ctx.cfg = dataclasses.replace(ctx.cfg, desired_output="L1C")
    return ctx


@pytest.fixture
def scs(tmp_path):
    return [scs_product(tmp_path / "scs", c, baseline="02" if c == 1 else "01") for c in (1, 2, 3)]


def run(ctx, scs, pps=PPS):
    return sta(ctx, SID, "S3", scs, pps, {"from": "made from L0"})


def test_sta_stacks_every_date_and_keeps_its_products(stactx, scs, count):
    r = run(stactx, scs)
    assert r["status"] == "done", r["message"]
    assert count() == ["STA"]
    assert r == {"id": SID, "kind": "L1C", "status": "done", "products": r["products"], "message": "",
                 "inputs": {"from": "made from L0", "AUX_PPS": PPS["AUX_PPS___"]["id"]}}
    assert r["products"] == sorted(r["products"])
    assert sorted(Path(p).name.split("_")[4] for p in r["products"]) == ["1M", "1S", "1S", "1S"]
    assert all(Path(p).parent == ver_dir(stactx) / "L1C" / SID and Path(p).is_dir() for p in r["products"])


def test_sta_joborder_declares_memory_disk_and_the_first_baseline(stactx, scs):
    run(stactx, scs[::-1])
    root = ET.parse(ver_dir(stactx) / "joborders" / f"STA_{SID}.xml").getroot()
    assert root.findtext(".//Amount_of_RAM") == str(stactx.ram_mb)
    assert int(root.findtext(".//Disk_Space")) > 0
    assert root.findtext(".//Baseline") == "02"
    names = [e.text for e in root.iter("File_Name")]
    assert [n for n in names if "_SCS__1S_" in n] == [str(p) for p in scs]
    assert str(stactx.resources["FNF"]) in [*names, *(e.text for e in root.iter("Cfg_File_Name"))]
    assert str(stactx.in_dir / "AUX" / PPS["AUX_PPS___"]["id"]) in names


def test_fewer_outputs_than_dates_fail_the_stack(stactx, scs, monkeypatch):
    monkeypatch.setenv("STUB_STA_SHORT", "1")
    r = run(stactx, scs)
    assert (r["status"], r["message"], r["products"]) == ("failed", "BPS wrote 2 S3_STA__1S for 3 dates.", [])
    assert not (ver_dir(stactx) / "L1C" / SID / ".complete").exists()


def test_what_a_failed_stack_wrote_does_not_stay(stactx, scs, monkeypatch):
    monkeypatch.setenv("STUB_STA_SHORT", "1")
    assert run(stactx, scs)["status"] == "failed" and not (ver_dir(stactx) / "L1C" / SID).exists()


def test_stacking_without_fnf_fails(stactx, scs, monkeypatch):
    monkeypatch.setenv("STUB_NO_FNF", "1")
    r = run(stactx, scs)
    log = ver_dir(stactx) / "logs" / f"STA_{SID}.log"
    assert (r["status"], r["message"]) == ("failed", FNF_MSG.format(log))


def test_a_done_stack_is_skipped_on_rerun(stactx, scs, count):
    first = run(stactx, scs)
    assert run(stactx, scs) == first and count() == ["STA"]


def test_a_stack_made_again_removes_its_old_zips(stactx, scs):
    old = [intellect.export_product(Path(p), stactx.out_dir) for p in run(stactx, scs)["products"]]
    assert len(old) == 4 and all(z.is_file() for z in old)
    r = run(stactx, scs, PPS_NEW)
    assert r["status"] == "done" and all(Path(p).is_dir() for p in r["products"])
    assert not [z for z in old if z.exists()]


def test_stacks_of_pass_groups_by_frame_and_applies_esas_overlap(tmp_path):
    def unit(frame, cycle, status="done", **kw):
        d = scs_product(tmp_path, cycle, frame, **kw)
        return {"id": f"{P1}_F{frame:03d}_C{cycle:02d}", "kind": "L1", "status": status,
                "products": [str(d)] if status == "done" else [], "inputs": {"frame": {"id": frame}}}
    good = [unit(17, c) for c in (1, 2, 3)]
    beside = [unit(19, 1), unit(19, 2), unit(19, 3, lon=-79.65)]
    unreadable = [unit(20, 1), unit(20, 2, lon=float("nan"))]
    halves = [unit(22, 1), unit(22, 2), unit(22, 3, lon=-79.65), unit(22, 4, lon=-79.65)]
    results = [good[2], good[0], good[1], unit(18, 1), *beside, *unreadable,
               unit(21, 1, "failed"), *halves,
               {"id": f"{P1}_L0F004_C01", "kind": "L1", "status": "failed", "products": [], "message": "framing"}]
    stacks, left = stacks_of_pass(P1, results)
    assert stacks == {SID: good, f"{P1}_F019": beside[:2], f"{P1}_F020": unreadable, f"{P1}_F022": halves[2:]}
    assert left == [
        {"stack": f"{P1}_F018", "reason": "a stack needs 2 to 8 dates: 1 could be made"},
        {"stack": f"{P1}_F021", "reason": "a stack needs 2 to 8 dates: 0 could be made"}]


@pytest.mark.parametrize("footprints, kept", [
    ([(0, 10), (4, 14), (2, 12)], [0, 1, 2]),  # the first two overlap by 0.6, and both overlap the third by 0.8
    ([(0, 10), (4, 14)], [0]), ([(0, 10), (3, 13)], [0, 1]),  # 0.6 and 0.7
    ([(0, 10), (0, 2)], [0, 1]),  # the whole of the smaller one
    ([(0, 10), (5, 15), (5, 15)], [1, 2]),
    ([None, (0, 10), (4, 14)], [0, 1]), ([None, None], [0, 1]), ([], [])])  # None: no readable footprint
def test_the_dates_that_overlap_one_of_them_stay(footprints, kept):
    dates = list(enumerate(x and box(x[0], 0, x[1], 1) for x in footprints))
    assert [i for i, _ in l1crun.overlapping(dates, itemgetter(1))] == kept


# --- start checks ---

STACK, PASS = "S1_G01_M05_T029_F002", "S3_G01_M05_T030"
PPS_B, PPS_A = aux_p("AUX_PPS___", "E00B"), aux_p("AUX_PPS___", "E00A")
FLAGS = {"azf": True, "azf32": False, "skp": True, "skp32": False}
OK_PPS = {"ok": True, **FLAGS}


def day(cycle):
    return datetime(2026, 10, 27, 10, tzinfo=timezone.utc) + timedelta(days=3 * (cycle - 1))


def l1a_stack(seconds=21):
    s = lambda d: d.strftime("%Y%m%dT%H%M%S")  # noqa: E731
    return {"products": [{"id": level_id(ptype="SCS__1S", start=s(day(c)), stop=s(day(c) + timedelta(seconds=seconds)),
                                         cycle=c), "start": day(c).isoformat()} for c in range(1, 8)]}


def l0_pass():
    return {"cycles": [{"cycle": c, "raw0s": {"start": day(c).isoformat()}} for c in range(1, 8)]}


@pytest.fixture
def pctx(tmp_path):
    plan = {"l1a": {STACK: l1a_stack()}, "passes": {}, "aux_candidates": {"AUX_PPS___": [PPS_A, PPS_B]}}
    cfg = Config(aoi=box(-61, 5, -59, 6), bps_version="4.4.4", mission_phase="TOMOGRAPHIC", desired_output="L1C",
                 token="SECRET123", baseline="01", global_coverage=1)
    return Context(cfg=cfg, plan=plan, in_dir=tmp_path / "in", out_dir=tmp_path / "out",
                   resources={"FNF": tmp_path / "fnf"}, bin_dir=tmp_path / "bin", tag="t", cpu=1, ram_mb=1,
                   token=None, log=logging.getLogger("t"), work_root=tmp_path / "w")


@pytest.mark.parametrize("ram_mb, refused", [(44837, False), (44836, True)])
def test_memory_below_the_largest_forecast_is_refused(pctx, ram_mb, refused):
    pctx.ram_mb = ram_mb
    why = l1crun.stack_memory(pctx, STACK, FLAGS)
    assert re.search(r"needs 44837 MB .* at least 49 GB", why) if refused else why is None


def test_a_pass_counts_33_s_frames(pctx):
    pctx.plan["passes"][PASS] = l0_pass()
    pctx.ram_mb = 60000
    assert l1crun.stack_memory(pctx, STACK, FLAGS) is None
    assert l1crun.stack_memory(pctx, PASS, FLAGS) == (
        f"Stacking {PASS} (7 dates) needs 69600 MB of memory, but BPS gets 60000 MB here (90% of the container's "
        "memory). Give the container at least 76 GB.")


def test_pps_dates_are_product_starts_and_raw0s_starts(pctx):
    pctx.plan["passes"][PASS] = l0_pass()
    dates = [day(c) for c in range(1, 8)]
    assert pps_dates(pctx.plan) == {STACK: dates, PASS: dates}


def test_aux_pps_is_chosen_per_unit_with_its_flags(pctx, fake_fetch, answers, caplog):
    answers.default = OK_PPS | {"skp32": True}
    late = aux_p("AUX_PPS___", "E00C", "2026-11-01T00:00:00+00:00")
    pctx.plan["passes"][PASS] = l0_pass()
    pctx.plan["aux_candidates"]["AUX_PPS___"] = [late]
    ch = choose_pps(pctx)
    msg = (f"{late['id']} is not valid on 2026-10-27; it is the best AUX_PPS___ file BPS 4.4.4 can read "
           "(chosen baseline first, then validity), so it is used.")
    want = {"AUX_PPS___": late, **FLAGS, "skp32": True, "warnings": [msg]}
    assert ch == {STACK: want, PASS: want}
    assert answers.calls[late["id"]] == 1 and msg in caplog.text


def test_an_unreadable_aux_pps_falls_back_to_the_next(pctx, fake_fetch, answers):
    answers.default = OK_PPS
    answers[PPS_B["id"]] = {"ok": False, "error": "schema"}
    assert choose_pps(pctx)[STACK] == {"AUX_PPS___": PPS_A, **FLAGS, "warnings": []}
    assert not (pctx.in_dir / "AUX" / PPS_B["id"]).exists() and (pctx.in_dir / "AUX" / PPS_A["id"]).is_dir()


def test_no_readable_aux_pps_stops_the_run(pctx, fake_fetch, answers):
    answers.default = {"ok": False, "error": "x"}
    with pytest.raises(RunError, match=r"BPS 4.4.4 cannot read any AUX_PPS___ file in the catalogue \(2 tried"):
        choose_pps(pctx)


def test_missing_fnf_product_stops_at_the_start(pctx, answers):
    check_fnf(pctx)
    folder = pctx.resources["FNF"]
    answers[folder.name] = {"ok": False, "error": f"BPS finds no FNF product in {folder}"}
    with pytest.raises(PreflightError) as e:
        check_fnf(pctx)
    assert str(e.value) == (f"BPS 4.4.4 finds no FNF product in {folder}. Put the unzipped FNF product folder "
                            "(BIO_AUX_FNF_<start>_<end>_...) inside it.")


# --- the L1C run (in-image: the BPS stub) ---

S1, S2 = "S2_G01_M05_T040_F010", "S2_G01_M05_T041_F010"  # L1A stacks
NO_STACK = "Not tried, because BPS made nothing of the first two stacks from ESA's L1A."
PASS_STACKS = [f"{p}_F{f:03d}" for p in (P1, P2) for f in (17, 18)]
L1A_RUN = ["STA"]
PASS_RUN = ["L1F", "L1F", "L1", "L1", "L1", "L1", "STA", "STA"]


def esa_stack(track, dates=3):
    s = lambda d: d.strftime("%Y%m%dT%H%M%S")  # noqa: E731
    products = [product(level_id(swath="S2", ptype="SCS__1S", start=s(day(c)), stop=s(day(c) + timedelta(seconds=21)),
                                 cycle=c, track=track, frame=10), day(c).isoformat()) | {"cycle": c, "baseline": "01"}
                for c in range(1, dates + 1)]
    return {"swath": "S2", "coverage": 1, "major": 5, "track": track, "frame": 10, "baseline": "01",
            "products": products}


@pytest.fixture
def make_l1cctx(tmp_path, monkeypatch, answers):
    """make(bin_dir, cycles): two L1A stacks of 3 dates and delivery 1's passes P1 and P2. download.fetch makes the
    folder it would have extracted, so a rerun can fetch again what a run deleted."""
    def fetch(p, dest, token):
        d = dest / p["id"]
        d.mkdir(parents=True, exist_ok=True)
        if "_RAW__0S_" in p["id"]:
            (d / "annotation.xml").write_text(VALID.format(p["start"], p["end"]))
        (dest / f"{p['id']}.complete").write_text("")
        return d
    monkeypatch.setattr(download, "fetch", fetch)
    answers.default = OK_PPS

    def make(bin_dir, cycles=2):
        ctx = make_l1ctx(tmp_path, bin_dir)
        for pid, (track, t0) in PASSES.items():
            ctx.plan["passes"][pid] |= {"cycles": [l1_entry(track, t0, c) for c in range(1, cycles + 1)],
                                        "skip": {}, "known": {}}
        l1a = {S1: esa_stack(40), S2: esa_stack(41)}
        ctx.plan |= {"l1a": l1a, "skipped": [],
                     "starts": {s: {"start": "L1A", "baseline": "01", "why": "L1A baseline 01 is in full"} for s in l1a},
                     "aux_candidates": {"AUX_PPS___": [PPS_A], "AUX_INS___": [INS_NEW], "AUX_PP1___": [PP1_NEW]}}
        for sid, stack in l1a.items():
            for p in stack["products"]:
                fetch(p, ctx.in_dir / "L1A" / sid, None)
        prepare_l0(ctx)
        fnf = tmp_path / "res" / "fnf"
        fnf.mkdir(exist_ok=True)
        ctx.resources["FNF"] = fnf
        ctx.cfg = dataclasses.replace(ctx.cfg, desired_output="L1C")
        ctx.ram_mb = 10**6  # 3 dates of 33 s frames need more than make_l1ctx's 32 GB
        return ctx
    return make


@pytest.fixture
def l1cctx(make_l1cctx, stub_bin):
    return make_l1cctx(stub_bin())


def done(rep):
    return {t["id"]: t["status"] for t in rep["targets"]}


def zips(ctx):
    return sorted(p.name for p in (ctx.out_dir / "products").glob("*.zip"))


def only(ctx, *units):
    """The plan's units are these alone."""
    for kind in ("l1a", "passes"):
        ctx.plan[kind] = {uid: u for uid, u in ctx.plan[kind].items() if uid in units}
    return ctx


def failed_run(ctx, name):
    """The first line of the reason when BPS fails in this run."""
    return f"BPS reported a failure; see {ver_dir(ctx) / 'logs' / name}.log"


def test_the_stacks_run_before_the_passes(l1cctx, count, caplog):
    caplog.set_level("INFO")
    rep = run_l1c(l1cctx)
    assert count() == L1A_RUN * 2 + PASS_RUN * 2
    assert done(rep) == dict.fromkeys([S1, S2, *PASS_STACKS], "done")
    assert (f"Stack {S1} starts from catalogue L1A (baseline 01), made by ESA's processing; stacking uses BPS 4.4.5."
            in caplog.text)
    assert f"Stack {PASS_STACKS[0]} is made from L0 with BPS 4.4.5 (no L1A in the catalogue)." in caplog.text


@pytest.mark.parametrize("fail, log, lost", [
    (S1, f"STA_{S1}", {}), (f"L1C/{P1}_F017<", f"STA_{P1}_F017", {}),
    (f"{P1}_F017_C01", f"L1_{P1}_F017_C01", {f"{P1}_F017": "a stack needs 2 to 8 dates: 1 could be made"})])
def test_stacks_come_first_and_a_failure_leaves_the_others(l1cctx, monkeypatch, caplog, fail, log, lost):
    caplog.set_level("INFO")
    monkeypatch.setenv("STUB_FAIL", fail)
    l1cctx.export = True
    rep = run_l1c(l1cctx)
    tracks = [t for r in caplog.records if (t := re.match(r"Running \S+_T(\d{3})_", r.getMessage()))]
    assert [t for t, _ in groupby(t[1] for t in tracks)] == ["040", "041", "030", "031"]
    assert told(rep["targets"]) == dict.fromkeys([S1, S2, *PASS_STACKS], "done") | lost | {
        log.partition("_")[2]: failed_run(l1cctx, log)}
    assert zips(l1cctx) == sorted(f"{Path(p).name}.zip" for t in rep["targets"] for p in t["products"])
    assert len(zips(l1cctx)) == 2 * 4 + 4 * 3 - (4 if fail == S1 else 3) and rep["exit_code"] == 2


def test_two_stacks_without_a_result_end_bps(l1cctx, count, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", "_T04")  # both stacks from ESA's L1A
    rep = run_l1c(l1cctx)
    assert count() == ["STA", "STA"] and rep["exit_code"] == 1
    assert told(rep["targets"]) == {s: failed_run(l1cctx, f"STA_{s}") for s in (S1, S2)} | {P1: NO_STACK, P2: NO_STACK}
    assert sorted(d.name for d in (l1cctx.in_dir / "L1A").iterdir()) == [S1, S2]  # for a second run


def test_units_of_an_earlier_run_count_though_bps_is_given_up(l1cctx, count, monkeypatch):
    plan, third = dict(l1cctx.plan), "S2_G01_M05_T045_F010"
    plan["l1a"] = plan["l1a"] | {third: esa_stack(45)}
    l1cctx.plan = dict(plan)
    earlier = run_l1c(only(l1cctx, third, P1))
    n = len(count())
    l1cctx.plan = plan
    monkeypatch.setenv("STUB_FAIL", "_T04")
    rep = run_l1c(l1cctx)
    assert [t for t in rep["targets"] if t["status"] == "done"] == earlier["targets"] and len(earlier["targets"]) == 3
    assert rep["passes"][P1] == earlier["passes"][P1] and told(rep["targets"])[P2] == NO_STACK
    assert count()[n:] == ["STA", "STA"] and rep["exit_code"] == 2


@pytest.mark.parametrize("short", [1, 0])
@pytest.mark.parametrize("big, dates, need, gb, made", [(S1, 5, 34228, 38, [S1]), (P1, 3, 36259, 40, PASS_STACKS[:2])])
def test_a_stack_that_needs_too_much_memory_is_left_out(
        make_l1cctx, stub_bin, monkeypatch, big, dates, need, gb, made, short):
    ctx = only(make_l1cctx(stub_bin(), 3), big, S2)
    if big == S1:
        ctx.plan["l1a"][S1] = esa_stack(40, dates)
    ctx.ram_mb = need - short
    asked, fetch = set(), download.fetch
    monkeypatch.setattr(download, "fetch", lambda p, dest, token: asked.add(dest.name) or fetch(p, dest, token))
    rep = run_l1c(ctx)
    why = (f"Stacking {big} ({dates} dates) needs {need} MB of memory, but BPS gets {need - 1} MB here (90% of the "
           f"container's memory). Give the container at least {gb} GB.")
    assert told(rep["targets"]) == ({big: why} if short else dict.fromkeys(made, "done")) | {S2: "done"}
    assert (big in asked) == (not short) and rep["exit_code"] == 2 * short


def test_a_network_that_is_down_fails_every_unit(l1cctx, count, monkeypatch):
    asked = []

    def fetch(p, dest, token):
        asked.append(dest.name)
        raise download.DownloadError("no network")
    monkeypatch.setattr(download, "fetch", fetch)
    monkeypatch.setattr(l1crun, "choose_aux", lambda ctx: given_choices(ctx))
    monkeypatch.setattr(l1crun, "choose_pps", lambda ctx: {u: PPS | FLAGS | {"warnings": []} for u in pps_dates(ctx.plan)})
    rep = run_l1c(l1cctx)
    assert told(rep["targets"]) == dict.fromkeys([S1, S2, P1, P2], "Download failed: no network")
    assert asked == [S1, S2, P1, P2] * 2 and count() == [] and rep["exit_code"] == 1


@pytest.mark.parametrize("by_bps, cycles, status", [
    (True, 3, "done"), *((by_bps, 2, "a stack needs 2 to 8 dates: 1 could be made") for by_bps in (True, False))])
def test_a_failed_l1_date_drops_out_of_its_stack(make_l1cctx, stub_bin, monkeypatch, by_bps, cycles, status):
    bad = f"{P2}_F017_C02"
    ctx = make_l1cctx(stub_bin(), cycles)
    if by_bps:
        monkeypatch.setenv("STUB_FAIL", bad)
        why, more = failed_run(ctx, f"L1_{bad}"), "\nstub: failing on request"
    else:
        units_raise(monkeypatch, ValueError("odd"), bad)
        why, more = "ValueError: odd", ""
    rep = run_l1c(ctx)
    assert told(rep["targets"]) == dict.fromkeys([S1, S2, *PASS_STACKS], "done") | {f"{P2}_F017": status, bad: why}
    assert rep["exit_code"] == exit_code(rep) == 2
    t = next(t for t in rep["targets"] if t["id"] == f"{P2}_F017")
    assert t["dropped_dates"] == [{"date": bad, "why": why + more}]
    assert t["inputs"]["SCS__1S"] == [f"{P2}_F017_C{c:02d}" for c in range(1, cycles + 1) if c != 2]


def test_a_date_that_overlaps_too_little_drops_out(make_l1cctx, stub_bin, monkeypatch):
    bad, real = f"{P2}_F017_C02", l1crun._scs_footprint
    monkeypatch.setattr(l1crun, "_scs_footprint",  # the stand-in's, moved by half of it
                        lambda u: box(-79.65, 9.1, -79.55, 9.2) if u["id"] == bad else real(u))
    ctx = only(make_l1cctx(stub_bin(), 3), P2)
    rep = run_l1c(ctx)
    assert told(rep["targets"]) == dict.fromkeys(PASS_STACKS[2:], "done") and rep["exit_code"] == 0
    t, other = rep["targets"]
    assert t["inputs"]["SCS__1S"] == [f"{P2}_F017_C01", f"{P2}_F017_C03"] and len(t["products"]) == 3
    assert t["dropped_dates"] == [
        {"date": bad, "why": "It overlaps the other dates by less than 0.7 (ESA's rule)."}]
    assert other["dropped_dates"] == [] and rep["passes"][P2]["left_out"] == []
    assert (ver_dir(ctx) / "L1C" / f".pass_{P2}.complete").is_file()


@pytest.mark.parametrize("bad, error, after", [
    (PASS_STACKS[0], ValueError("odd"), {PASS_STACKS[0]: "ValueError: odd"}),
    (PASS_STACKS[0], FULL, {PASS_STACKS[0]: "The disk is full.", PASS_STACKS[1]: NO_ROOM, P2: NO_ROOM}),
    (S1, FULL, {S1: "The disk is full.", S2: NO_ROOM, P1: NO_ROOM, P2: NO_ROOM}),
    (S1, "BPS: No space left on device", {S1: "BPS: No space left on device", S2: NO_ROOM, P1: NO_ROOM, P2: NO_ROOM})])
def test_an_error_in_a_stack_stays_there(l1cctx, monkeypatch, bad, error, after):
    real = l1crun.sta

    def broken(ctx, sid, *a):
        if sid != bad:
            return real(ctx, sid, *a)
        if isinstance(error, str):  # BPS tells it, no exception
            return {"id": sid, "kind": "L1C", "status": "failed", "products": [], "message": error, "inputs": {}}
        raise error
    monkeypatch.setattr(l1crun, "sta", broken)
    rep = run_l1c(l1cctx)
    ready = {S1: [], PASS_STACKS[0]: [S1, S2] if error is FULL else [S1, S2, *PASS_STACKS[1:]]}[bad]
    assert told(rep["targets"]) == dict.fromkeys(ready, "done") | after
    assert l1cctx.full == (NO_ROOM in after.values()) and rep["exit_code"] == (2 if ready else 1)


@pytest.mark.parametrize("outside", [False, True])
def test_a_failed_pass_leaves_no_l1_products_on_the_service(l1cctx, monkeypatch, outside):
    if outside:  # of any run of BPS: the pass has no result at all
        def broken(u):
            raise ValueError("odd")
        monkeypatch.setattr(l1crun, "_scs_footprint", broken)
    else:
        monkeypatch.setenv("STUB_FAIL", f"L1C/{P1}_F017<")
    l1cctx.export = True
    rep = run_l1c(only(l1cctx, P1))
    assert told(rep["targets"]) == ({P1: "ValueError: odd"} if outside else {
        f"{P1}_F017": failed_run(l1cctx, f"STA_{P1}_F017"), f"{P1}_F018": "done"})
    assert not [p.name for p in (ver_dir(l1cctx) / "L1").iterdir() if P1 in p.name]  # folders and marker
    assert len(zips(l1cctx)) == (0 if outside else 3)


def test_a_full_disk_at_the_end_of_a_pass_keeps_its_stacks(l1cctx, monkeypatch, count):
    write, l1 = l1crun._write, ver_dir(l1cctx) / "L1"

    def full(path, marker):
        if path.name == f".pass_{P1}.complete":
            raise FULL
        write(path, marker)
    with monkeypatch.context() as m:
        m.setattr(l1crun, "_write", full)
        rep = run_l1c(only(l1cctx, P1, P2))
    assert told(rep["targets"]) == dict.fromkeys(PASS_STACKS[:2], "done") | {P2: NO_ROOM} and rep["exit_code"] == 2
    assert len(list(l1.glob(f"{P1}_*/BIO_*"))) == 4 * 3  # the next run needs them to go on without BPS
    n, l1cctx.full = len(count()), False
    assert told(run_l1c(only(l1cctx, P1))["targets"]) == dict.fromkeys(PASS_STACKS[:2], "done")
    assert len(count()) == n and not list(l1.glob(f"{P1}_*"))


def test_a_framing_failure_is_a_target_and_the_other_dates_stack(make_l1cctx, stub_bin, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", raw_id(P2, 2))
    rep = run_l1c(make_l1cctx(stub_bin(), 3))
    assert done(rep) == dict.fromkeys([S1, S2, *PASS_STACKS], "done") | {f"{P2}_L0F004_C02": "failed"}
    assert rep["exit_code"] == 2


def test_l1_and_l1a_inputs_are_deleted_once_stacked(l1cctx, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", f"{P2}_F017_C02")
    l1 = ver_dir(l1cctx) / "L1"
    other = l1 / f"{P1}_F019_C01"  # delivered by an L1 run of another area into this outDir
    other.mkdir(parents=True)
    run_l1c(l1cctx)
    assert list(l1.glob(f"{P1}_*")) == [other] and not (l1cctx.in_dir / "L1A" / S1).exists()
    assert not (l1cctx.in_dir / "L1A" / S2).exists()
    assert list(l1.glob(f"{P2}_*/BIO_*")) and (l1cctx.in_dir / "L0" / P2).is_dir()
    assert not (ver_dir(l1cctx) / "L1C" / f".pass_{P2}.complete").exists()
    m = json.loads((ver_dir(l1cctx) / "L1C" / f".pass_{P1}.complete").read_text())
    assert m["pps"] == PPS_A["id"] and (m["version"], m["tag"]) == ("4.4.5", "04.45")
    assert [r["id"] for r in m["results"]] == PASS_STACKS[:2]


def test_the_l1_pass_marker_goes_with_the_l1_it_lists(l1cctx, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", f"L1C/{P2}_F017<")  # every L1 date of P2 is made, one of its stacks fails
    run_l1c(l1cctx)

    def l1_done(pid):
        marker = ver_dir(l1cctx) / "L1" / f".pass_{pid}.complete"
        done = l0plan._done(l1cctx.out_dir, "4.4.5", pid, l1cctx.plan["passes"][pid]["cycles"],
                            {"over": l1cctx.cfg.aoi.wkt})
        assert marker.exists() == done
        return done
    assert not l1_done(P1)
    assert l1_done(P2) and list((ver_dir(l1cctx) / "L1").glob(f"{P2}_*/BIO_*"))


def test_a_rerun_skips_stacked_units(l1cctx, count, monkeypatch):
    l1cctx.export = True
    first = run_l1c(l1cctx)
    n, z = len(count()), zips(l1cctx)
    asked, fetch = set(), download.fetch
    monkeypatch.setattr(download, "fetch", lambda p, dest, token: asked.add(dest.name) or fetch(p, dest, token))
    again = run_l1c(l1cctx)
    assert len(count()) == n and zips(l1cctx) == z and asked == {"AUX"}
    assert again["targets"] == first["targets"] and again["passes"] == first["passes"]


@pytest.mark.parametrize("fail, again", [
    (S1, ["STA"]), (f"L1C/{P1}_F017<", ["STA"]), (f"{P1}_F017_C01", ["L1", "STA"])])
def test_a_second_run_makes_only_what_failed(l1cctx, count, monkeypatch, fail, again):
    ctx = only(l1cctx, S1, P1)
    with monkeypatch.context() as m:
        m.setenv("STUB_FAIL", fail)
        assert run_l1c(ctx)["exit_code"] == 2
    n = len(count())
    assert run_l1c(ctx)["exit_code"] == 0 and count()[n:] == again


def test_a_rerun_with_another_aux_pps_remakes_deleted_l1(l1cctx, count):
    run_l1c(l1cctx)
    n = len(count())
    l1cctx.plan["aux_candidates"]["AUX_PPS___"] = [PPS_B]
    rep = run_l1c(l1cctx)
    again = [k for k in PASS_RUN if k != "L1F"]  # framing does not depend on AUX_PPS
    assert count()[n:] == L1A_RUN * 2 + again * 2
    assert done(rep) == dict.fromkeys([S1, S2, *PASS_STACKS], "done")
    assert {t["inputs"]["AUX_PPS"] for t in rep["targets"]} == {PPS_B["id"]}


def test_l1_products_zipped_by_an_earlier_l1_run_are_made_again(l1cctx):
    l1cctx.export = True
    l1cctx.cfg = dataclasses.replace(l1cctx.cfg, desired_output="L1")
    rep = l1run.run_l1(l1cctx)
    assert not [p for u in rep["targets"] for p in u["products"] if Path(p).exists()]
    l1cctx.cfg = dataclasses.replace(l1cctx.cfg, desired_output="L1C")
    assert done(run_l1c(l1cctx)) == dict.fromkeys([S1, S2, *PASS_STACKS], "done")


def test_a_new_version_restacks(l1cctx, stub_bin, count):
    run_l1c(l1cctx)
    calls = count()
    new = dataclasses.replace(l1cctx, cfg=dataclasses.replace(l1cctx.cfg, bps_version="4.5.0"),
                              bin_dir=stub_bin("4.5.0"), tag=tag_for("4.5.0"))
    assert {t["status"] for t in run_l1c(new)["targets"]} == {"done"}
    assert count() == calls * 2
    for v in ("4.4.5", "4.5.0"):
        assert sorted(p.name for p in (new.out_dir / f"v{v}" / "L1C").iterdir() if p.is_dir()) == [S1, S2,
                                                                                                  *PASS_STACKS]


def test_the_next_unit_downloads_while_bps_stacks(l1cctx, monkeypatch):
    started, seen = threading.Event(), []
    real, run = l1crun._download_l1a, runner.run_processor

    def spy_download(ctx, sid, *a):  # the second unit is S2
        if sid == S2:
            started.set()
        return real(ctx, sid, *a)

    def spy_run(exe, jo, work, log):
        if not seen:  # the first run is the first L1A stack's STA
            seen.append(started.wait(5))
        return run(exe, jo, work, log)
    monkeypatch.setattr(l1crun, "_download_l1a", spy_download)
    monkeypatch.setattr(runner, "run_processor", spy_run)
    run_l1c(l1cctx)
    assert seen == [True]


def test_l1c_report_lists_starts_inputs_and_no_token(l1cctx):
    rep = run_l1c(l1cctx)
    assert rep["exit_code"] == 0 and json.loads((l1cctx.out_dir / "run_report.json").read_text()) == rep
    assert [t["id"] for t in rep["targets"]] == [S1, S2, *PASS_STACKS]
    for sid, t in zip((S1, S2), rep["targets"]):
        assert (t["start"], t["baseline"]) == ("L1A", "01")
        assert t["inputs"] == {"SCS__1S": [p["id"] for p in l1cctx.plan["l1a"][sid]["products"]],
                               "from": "ESA's L1A", "AUX_PPS": PPS_A["id"]}
    t = rep["targets"][2]
    assert t["start"] == "L0" and t["dropped_dates"] == [] and "baseline" not in t
    assert rep["starts"] == l1cctx.plan["starts"] and rep["skipped"] == [] and rep["left_out"] == []
    assert rep["aux_pps"] == {u: {"AUX_PPS": PPS_A["id"], "warnings": []} for u in (S1, S2, P1, P2)}
    assert rep["aux"][raw_id(P2, 2)]["AUX_PP1"] == PP1_NEW["id"]
    assert rep["passes"][P1]["frames_found"] == 5 and rep["passes"][P1]["left_out"] == []
    assert len(rep["inputs_fingerprint"]) == 64 and rep["bps_version"] == "4.4.5"
    assert not [p for p in l1cctx.out_dir.rglob("*") if p.is_file() and SECRET.encode() in p.read_bytes()]


def test_l1c_exports_the_stack_products(l1cctx):
    l1cctx.export = True
    rep = run_l1c(l1cctx)
    want = sorted(f"{Path(p).name}.zip" for t in rep["targets"] for p in t["products"])
    assert zips(l1cctx) == want and len(want) == 2 * 4 + 4 * 3


def test_a_failed_stack_exports_nothing(l1cctx, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", S2)
    l1cctx.export = True
    rep = run_l1c(l1cctx)
    assert rep["exit_code"] == 2 and done(rep)[S2] == "failed"
    assert len(zips(l1cctx)) == 4 + 4 * 3 and not [z for z in zips(l1cctx) if "_T041_" in z]


def test_a_run_without_any_cycle_left_makes_nothing(l1cctx, count, monkeypatch):
    l1cctx.plan["l1a"], l1cctx.plan["starts"] = {}, {}
    l1cctx.resources |= {"GMF": l1cctx.resources["DEM"], "IRI": l1cctx.resources["DEM"]}
    monkeypatch.setattr(l1crun, "choose_aux", lambda ctx: given_choices(ctx, iono=True))
    for ps in l1cctx.plan["passes"].values():
        for e in ps["cycles"]:
            e["tec"] = []
    l1cctx.ram_mb = 1
    rep = run_l1c(l1cctx)
    assert rep["targets"] == [] and rep["aux_pps"] == {} and len(rep["left_out"]) == 4 and count() == []


def test_run_all_hands_l1c_to_run_l1c(pctx, monkeypatch):
    monkeypatch.setattr(l1crun, "run_l1c", lambda c: {"targets": [], "from": c})
    assert runner.run_all(pctx) == {"targets": [], "from": pctx}


# --- frames and passes with too few dates for a stack ---

def shorten_cycle2(ctx, pid):
    """Cycle 2's RAW_0S covers 76 s, in which the stub frames 16 to 18: frames 19 and 20 have one date. ESA's L1A
    knows frame 19 over the area."""
    e = ctx.plan["passes"][pid]["cycles"][1]
    e["raw0s"]["end"] = (datetime.fromisoformat(e["raw0s"]["start"]) + timedelta(seconds=76)).isoformat()
    (ctx.in_dir / "L0" / pid / e["raw0s"]["id"] / "annotation.xml").write_text(
        VALID.format(e["raw0s"]["start"], e["raw0s"]["end"]))
    ctx.plan["passes"][pid]["known"] = {"19": ctx.cfg.aoi.wkt}


@pytest.mark.parametrize("pid, fail", [(P2, None), (P2, f"{P2}_F019_C01"), (P1, f"{P1}_F019_C01")])
def test_a_frame_with_one_date_gets_no_l1_run(make_l1cctx, stub_bin, monkeypatch, caplog, pid, fail):
    caplog.set_level("INFO")
    if fail:
        monkeypatch.setenv("STUB_FAIL", fail)
    ctx = make_l1cctx(stub_bin(), 2)
    shorten_cycle2(ctx, pid)
    rep = run_l1c(ctx)
    assert not list((ver_dir(ctx) / "joborders").glob(f"L1_{pid}_F019_*"))
    # the shorter RAW_0S puts frame 16, with both dates, on the area too
    stacks = [S1, S2, *PASS_STACKS, f"{pid}_F016"]
    assert done(rep) == dict.fromkeys(stacks, "done") and rep["exit_code"] == 0
    info = rep["passes"][pid]
    assert info["left_out"] == [{"stack": f"{pid}_F019", "reason": "L0 has 1 date of it and a stack needs 2 to 8"}]
    assert info["frames_processed"] == 3
    assert f"Frame 019 of {pid}: left out, L0 has 1 date of it and a stack needs 2 to 8." in caplog.text


def test_an_l1_job_keeps_a_frame_with_one_date(make_l1cctx, stub_bin):
    ctx = make_l1cctx(stub_bin(), 2)
    shorten_cycle2(ctx, P2)
    ctx.cfg = dataclasses.replace(ctx.cfg, desired_output="L1")
    assert f"{P2}_F019_C01" in done(l1run.run_l1(ctx))


def test_an_l1_run_after_an_l1c_run_makes_the_frame_it_left_out(make_l1cctx, stub_bin, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", f"L1C/{P2}_F017<")  # the L1 pass marker stays
    ctx = make_l1cctx(stub_bin(), 2)
    shorten_cycle2(ctx, P2)
    run_l1c(ctx)
    ctx.cfg = dataclasses.replace(ctx.cfg, desired_output="L1")
    assert not l0plan._done(ctx.out_dir, "4.4.5", P2, ctx.plan["passes"][P2]["cycles"], {"over": ctx.cfg.aoi.wkt})
    assert done(l1run.run_l1(ctx))[f"{P2}_F019_C01"] == "done"


def test_a_frame_left_out_after_l1_is_logged(make_l1cctx, stub_bin, monkeypatch, caplog):
    caplog.set_level("INFO")
    real = l1crun._scs_footprint
    monkeypatch.setattr(l1crun, "_scs_footprint",
                        lambda u: box(0, 0, 1, 1) if u["id"] == f"{P2}_F017_C02" else real(u))
    rep = run_l1c(make_l1cctx(stub_bin(), 2))
    why = "a stack needs 2 to 8 dates: 2 could be made, and no more than 1 of them overlap enough"
    assert rep["passes"][P2]["left_out"] == [{"stack": f"{P2}_F017", "reason": why}]
    assert f"Frame 017 of {P2}: left out, {why}." in caplog.text


def test_a_pass_left_with_one_cycle_is_not_downloaded(make_l1cctx, stub_bin, count, monkeypatch, caplog):
    caplog.set_level("INFO")
    ctx = make_l1cctx(stub_bin(), 2)
    ctx.plan["l1a"], ctx.plan["starts"] = {}, {}
    ctx.resources |= {"GMF": ctx.resources["DEM"], "IRI": ctx.resources["DEM"]}
    ctx.plan["passes"][P2]["cycles"][1]["tec"] = []
    monkeypatch.setattr(l1crun, "choose_aux", lambda c: given_choices(c, iono=True))
    asked, real = [], l1crun._download_l0
    monkeypatch.setattr(l1crun, "_download_l0", lambda c, pid, ch: asked.append(pid) or real(c, pid, ch))
    rep = run_l1c(ctx)
    assert asked == [P1] and count() == PASS_RUN and list(rep["passes"]) == [P1]
    assert f"Pass {P2} left out: L0 has 1 date of it, and a stack needs 2 to 8." in caplog.text


def test_a_self_intersecting_footprint_does_not_crash_the_overlap_check(tmp_path):
    units = []
    for c in (1, 2):
        d = scs_product(tmp_path, c)
        units.append({"id": f"{SID}_C{c:02d}", "kind": "L1", "status": "done", "products": [str(d)],
                      "inputs": {"frame": {"id": 17}}})
    xml = next((d / "annotation").glob("*.xml"))  # date 2: corners in bow-tie order, lat lon pairs
    xml.write_text("<main><sarImage><footprint>9.1 -79.7 9.2 -79.6 9.2 -79.7 9.1 -79.55"
                   "</footprint></sarImage></main>")
    stacks, left = stacks_of_pass(P1, units)
    assert [*stacks, *(x["stack"] for x in left)] == [SID]


def test_tiff_only_leaves_out_a_pass_with_2_dates(make_l1cctx, stub_bin, count, caplog):
    caplog.set_level("INFO")
    ctx = make_l1cctx(stub_bin(), cycles=2)
    ctx.cfg = dataclasses.replace(ctx.cfg, tiff_only=True)
    run_l1c(ctx)
    assert "L1" not in count()
    assert f"Pass {P1} left out: L0 has 2 dates of it, and a stack needs 3 to 7." in caplog.text


def test_tiff_only_stacks_need_3_dates_that_could_be_made(make_l1cctx, stub_bin, monkeypatch):
    ctx = make_l1cctx(stub_bin(), cycles=3)
    ctx.cfg = dataclasses.replace(ctx.cfg, tiff_only=True)
    monkeypatch.setenv("STUB_FAIL", f"{P2}_F017_C02")  # that L1 run alone
    rep = run_l1c(ctx)
    t = next(t for t in rep["targets"] if t["id"] == f"{P2}_F017")
    assert (t["status"], t["message"]) == ("failed", "a stack needs 3 to 7 dates: 2 could be made")


def run_limits(ctx, tiff_only):
    """A run with or without tiff_only, and the status of P2's frame 19, which has 2 dates (None: left out)."""
    ctx.cfg = dataclasses.replace(ctx.cfg, tiff_only=tiff_only)
    return done(run_l1c(ctx)).get(f"{P2}_F019")


@pytest.mark.parametrize("first", [False, True])
def test_a_pass_done_with_other_date_limits_is_not_reused(make_l1cctx, stub_bin, first):
    ctx = make_l1cctx(stub_bin(), 3)
    shorten_cycle2(ctx, P2)
    want = {False: "done", True: None}
    assert run_limits(ctx, first) == want[first]
    assert run_limits(ctx, not first) == want[not first]


def test_the_l1_marker_of_a_stopped_tiff_run_is_not_reused_without_it(make_l1cctx, stub_bin, monkeypatch):
    ctx = make_l1cctx(stub_bin(), 3)
    shorten_cycle2(ctx, P2)
    monkeypatch.setenv("STUB_FAIL", f"L1C/{P2}_F017<")  # every L1 date of P2 is made, one of its stacks fails
    assert run_limits(ctx, True) is None
    monkeypatch.delenv("STUB_FAIL")
    assert run_limits(ctx, False) == "done"
