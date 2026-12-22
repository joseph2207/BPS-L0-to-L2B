import dataclasses
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import intellect
from bpsrun.config import Config
from bpsrun.l1crun import check_fnf, check_stack_memory, choose_pps, pps_dates, sta, stacks_of_pass
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, ver_dir
from tests.catitems import level_id
from tests.test_l1run import P1, aux_p, count, make_l1ctx  # noqa: F401  (count is a fixture)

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
    unreadable = [unit(20, 1), unit(20, 2, lon=float("nan"))]
    results = [good[2], good[0], good[1], unit(18, 1),
               unit(19, 1), unit(19, 2), unit(19, 3, lon=-79.65), *unreadable,
               unit(21, 1, "failed"),
               {"id": f"{P1}_L0F004_C01", "kind": "L1", "status": "failed", "products": [], "message": "framing"}]
    stacks, left = stacks_of_pass(P1, results)
    assert stacks == {SID: good, f"{P1}_F020": unreadable}
    assert left == [
        {"stack": f"{P1}_F018", "reason": "a stack needs 2 to 8 dates: 1 could be made"},
        {"stack": f"{P1}_F019", "reason": "date C03 overlaps the first date by 0.50, less than 0.7 (ESA's rule)"},
        {"stack": f"{P1}_F021", "reason": "a stack needs 2 to 8 dates: 0 could be made"}]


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
    if refused:
        with pytest.raises(RunError, match=r"needs 44837 MB .* at least 49 GB"):
            check_stack_memory(pctx, {STACK: FLAGS})
    else:
        check_stack_memory(pctx, {STACK: FLAGS})


def test_a_pass_counts_33_s_frames(pctx):
    pctx.plan["passes"][PASS] = l0_pass()
    pctx.ram_mb = 60000
    with pytest.raises(RunError) as e:
        check_stack_memory(pctx, {STACK: FLAGS, PASS: FLAGS})
    assert str(e.value) == (f"Stacking {PASS} (7 dates) needs 69600 MB of memory, but BPS gets 60000 MB here (90% of "
                            "the container's memory). Give the container at least 76 GB.")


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
