import dataclasses
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from bpsrun import intellect
from bpsrun.l1crun import sta, stacks_of_pass
from bpsrun.runner import ver_dir
from tests.catitems import level_id
from tests.test_l1run import P1, count, make_l1ctx  # noqa: F401  (count is a fixture)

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
