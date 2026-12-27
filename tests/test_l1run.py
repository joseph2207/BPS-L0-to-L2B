import copy
import dataclasses
import errno
import json
import logging
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import auxread, download, intellect, l0plan, l1run, runner
from bpsrun.config import Config
from bpsrun.l1run import check_l1_resources, choose_aux, drop_cycles_without_tec, run_l1, run_pass
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError, exit_code, ver_dir
from bpsrun.versions import tag_for
from tests.catitems import aux_id, level_id
from tests.conftest import OK_PP1

R1, R2 = "BIO_S3_RAW__0S_20261027T100000_20261027T100117_T_G01_M05_C01_T030_F004_01_E005AA", \
         "BIO_S3_RAW__0S_20261030T100000_20261030T100117_T_G01_M05_C02_T030_F004_01_E005AA"
START, END = "2026-10-27T10:00:00+00:00", "2026-10-27T10:01:17+00:00"


def aux_p(kind, created, start="2026-01-01T00:00:00+00:00", end="2027-01-01T00:00:00+00:00"):
    return {"id": f"BIO_{kind}_20260101T000000_20270101T000000_01_{created}", "start": start, "end": end,
            "baseline": 1, "created": int(created[1:], 36), "collection": "BiomassAux"}


INS_NEW, INS_OLD = aux_p("AUX_INS___", "E00B"), aux_p("AUX_INS___", "E00A")
PP1_NEW, PP1_OLD = aux_p("AUX_PP1___", "E00B"), aux_p("AUX_PP1___", "E00A")
def raw(i, start=START, end=END):
    return {"id": i, "start": start, "end": end}


@pytest.fixture
def ctx(tmp_path):
    entry = lambda r, tec: {"raw0s": r, "tec": tec}  # noqa: E731
    plan = {"passes": {"P": {"cycles": [entry(raw(R1), [1]), entry(raw(R2, "2026-10-30T10:00:00+00:00", "2026-10-30T10:01:17+00:00"), [1])]}},
            "aux_candidates": {"AUX_INS___": [INS_NEW, INS_OLD], "AUX_PP1___": [PP1_NEW, PP1_OLD]}}
    cfg = Config(aoi=box(-61, 5, -59, 6), bps_version="4.4.4", mission_phase="TOMOGRAPHIC", desired_output="L1",
                 token="SECRET123", baseline="01", global_coverage=1)
    return Context(cfg=cfg, plan=plan, in_dir=tmp_path / "in", out_dir=tmp_path / "out", resources={},
                   bin_dir=tmp_path / "bin", tag="t", cpu=1, ram_mb=1, token=None, log=logging.getLogger("t"),
                   work_root=tmp_path / "w")


def test_first_readable_candidate_is_chosen_once_per_file(ctx, fake_fetch, answers):
    answers.update({PP1_NEW["id"]: {"ok": False, "error": "schemaVersion"}, PP1_OLD["id"]: OK_PP1})
    ch = choose_aux(ctx)
    assert set(ch) == {R1, R2}
    assert {c["AUX_PP1___"]["id"] for c in ch.values()} == {PP1_OLD["id"]}
    assert {c["AUX_INS___"]["id"] for c in ch.values()} == {INS_NEW["id"]}
    assert answers.calls[PP1_NEW["id"]] == 1 and not (ctx.in_dir / "AUX" / PP1_NEW["id"]).exists()
    assert ch[R1]["iono"] is False and ch[R1]["dem"] == "/res/dem/x" and ch[R1]["warnings"] == []


def test_no_readable_candidate_stops_the_run(ctx, fake_fetch, answers):
    answers[PP1_NEW["id"]] = answers[PP1_OLD["id"]] = {"ok": False, "error": "x"}
    with pytest.raises(RunError, match=r"BPS 4.4.4 cannot read any AUX_PP1___ file in the catalogue \(2 tried"):
        choose_aux(ctx)


def test_a_file_outside_its_validity_is_used_with_a_warning(ctx, fake_fetch, answers, caplog):
    late = aux_p("AUX_PP1___", "E00C", "2026-11-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00")
    ctx.plan["aux_candidates"]["AUX_PP1___"] = [late]
    ch = choose_aux(ctx)
    msg = (f"{late['id']} is not valid on 2026-10-27; it is the best AUX_PP1___ file BPS 4.4.4 can read "
           "(chosen baseline first, then validity), so it is used.")
    assert ch[R1]["warnings"] == [msg]
    assert msg in caplog.text


def test_missing_dem_folder_is_named():
    with pytest.raises(PreflightError, match="DEM folder not found: /res/dem/copernicus/V1 .asked for by AUX_PP1 " + PP1_OLD["id"]):
        check_l1_resources({R1: OK_PP1 | {"dem": None, "dem_missing": "/res/dem/copernicus/V1", "AUX_PP1___": PP1_OLD}}, {})


def test_ionospheric_calibration_needs_gmf_and_iri():
    with pytest.raises(PreflightError) as e:
        check_l1_resources({R1: OK_PP1 | {"iono": True, "AUX_PP1___": PP1_OLD}}, {"DEM": Path("/res/dem")})
    assert "GMF folder not found" in str(e.value) and "IRI folder not found" in str(e.value)


def test_the_ellipsoid_needs_no_dem():
    check_l1_resources({R1: OK_PP1 | {"dem": None, "dem_missing": None, "AUX_PP1___": PP1_OLD}}, {})


def test_cycles_without_tec_are_dropped_when_iono_is_on(ctx):
    ctx.plan["passes"]["P"]["cycles"][1]["tec"] = []
    ctx.plan["passes"]["P"]["cycles"][1]["cycle"] = 2
    ctx.plan["passes"]["P"]["cycles"][0]["cycle"] = 1
    for e in ctx.plan["passes"]["P"]["cycles"]:
        e["l0_frame"] = 4
    kept = {"iono": False}
    assert drop_cycles_without_tec(ctx.plan, {R1: kept, R2: kept}) == []
    rows = drop_cycles_without_tec(ctx.plan, {R1: {"iono": True}, R2: {"iono": True}})
    assert [e["raw0s"]["id"] for e in ctx.plan["passes"]["P"]["cycles"]] == [R1]
    assert rows == [{"pass": "P", "l0_frame": 4, "cycle": 2,
                     "reason": "no AUX_TEC, which AUX_PP1 needs for the ionospheric calibration"}]


# --- L1 runs, pass by pass (in-image: the BPS stub) ---

SECRET = "SECRET123"
FOOT = box(-79.9, 6.0, -79.4, 13.0)  # a RAW_0S footprint, 7° along track, south to north
AOI = box(-79.8, 9.0, -79.5, 9.3)    # over the estimates of frames 17 and 18 only, and the stub's SCS footprint
P1, P2 = "S3_G01_M05_T030", "S3_G01_M05_T031"
PASSES = {P1: (30, datetime(2026, 10, 27, 10, tzinfo=timezone.utc)),
          P2: (31, datetime(2026, 10, 28, 11, tzinfo=timezone.utc))}
VALID = ('<eop:EarthObservation xmlns:eop="http://www.opengis.net/eop/2.1" xmlns:om="http://www.opengis.net/om/2.0" '
         'xmlns:gml="http://www.opengis.net/gml/3.2"><om:validTime><gml:TimePeriod><gml:beginPosition>{}'
         '</gml:beginPosition><gml:endPosition>{}</gml:endPosition></gml:TimePeriod></om:validTime>'
         '</eop:EarthObservation>')
UNITS = [f"{P1}_F017_C01", f"{P1}_F017_C02", f"{P1}_F018_C01", f"{P1}_F018_C02"]
UNITS2 = [u.replace(P1, P2) for u in UNITS]
P3 = "S3_G01_M05_T045"  # STUB_FAIL=_T03 makes BPS fail on P1 and P2, but not on this one
FULL = OSError(errno.ENOSPC, "No space left on device")
NO_PASS = "Not tried, because BPS made nothing of the first two passes."
NO_ROOM = "Not tried, because the disk is full."


def product(pid, start=None, end=None):
    return {"id": pid, "href": f"https://example.invalid/{pid}.zip", "size": None, "start": start, "end": end}


def l1_entry(track, t0, cycle):
    """A plan entry as l0plan.find_passes makes it: a 114 s RAW_0S (the stub frames 16 to 20 in it)."""
    t = t0 + timedelta(days=3 * (cycle - 1))
    s = lambda d: d.strftime("%Y%m%dT%H%M%S")  # noqa: E731
    day = s(t)[:8]
    daily = lambda ptype: product(aux_id(ptype, f"{day}T000000", f"{day}T235959"))  # noqa: E731
    return {"raw0s": product(level_id(start=s(t), stop=s(t + timedelta(seconds=114)), cycle=cycle, track=track),
                             t.isoformat(), (t + timedelta(seconds=114)).isoformat()),
            "raw0m": product(level_id(ptype="RAW__0M", start=s(t - timedelta(minutes=1)),
                                      stop=s(t + timedelta(minutes=5)), cycle=cycle, track=track, frame=None,
                                      gen="E005BJ")),
            "orb": daily("AUX_ORB___"), "att": daily("AUX_ATT___"), "tec": [daily("AUX_TEC___")],
            "l0_frame": 4, "cycle": cycle, "baseline": "01", "footprint_wkt": FOOT.wkt}


def raw_id(pid, cycle):
    return l1_entry(*PASSES[pid], cycle)["raw0s"]["id"]


def prepare_l0(ctx):
    """Every L0 and AUX folder of the plan as download.fetch leaves it, so nothing is downloaded."""
    for pid, ps in ctx.plan["passes"].items():
        dest = ctx.in_dir / "L0" / pid
        for e in ps["cycles"]:
            for p in (e["raw0s"], e["raw0m"], e["orb"], e["att"], *e["tec"]):
                (dest / p["id"]).mkdir(parents=True, exist_ok=True)
                (dest / f"{p['id']}.complete").write_text("")
            valid = VALID.format(e["raw0s"]["start"], e["raw0s"]["end"])
            (dest / e["raw0s"]["id"] / "annotation.xml").write_text(valid)


def make_l1ctx(tmp_path, bin_dir, version="4.4.5"):
    plan = {"passes": {pid: {"swath": "S3", "coverage": 1, "major": 5, "track": track,
                             "cycles": [l1_entry(track, t0, c) for c in (1, 2)]}
                       for pid, (track, t0) in PASSES.items()},
            "left_out": [], "searched_at": "2026-12-20T10:00:00+00:00"}
    cfg = Config(aoi=AOI, bps_version=version, mission_phase="TOMOGRAPHIC", desired_output="L1", token=SECRET,
                 baseline="01", global_coverage=1)
    dem = tmp_path / "res" / "dem"
    dem.mkdir(parents=True, exist_ok=True)
    work = tmp_path / "workDir"
    ctx = Context(cfg=cfg, plan=plan, in_dir=work / "inDir", out_dir=work / "outDir", resources={"DEM": dem},
                  bin_dir=bin_dir, tag=tag_for(version), cpu=2, ram_mb=int(32 * 1024 * 0.9), token=None,
                  log=logging.getLogger("bpsrun.test"), work_root=tmp_path / "bpswork")
    prepare_l0(ctx)
    return ctx


def given_choices(ctx, pp1=PP1_NEW, iono=False):
    """choose_aux's answer for every RAW_0S of the plan (same signature, so it can stand in for it)."""
    return {e["raw0s"]["id"]: {"AUX_INS___": INS_NEW, "AUX_PP1___": pp1, "iono": iono, "dem": "/res/dem/copernicus/V1",
                               "dem_missing": None, "warnings": []}
            for ps in ctx.plan["passes"].values() for e in ps["cycles"]}


@pytest.fixture
def l1ctx(tmp_path, stub_bin):
    return make_l1ctx(tmp_path, stub_bin())


@pytest.fixture
def count(tmp_path, monkeypatch):
    """The processors the stub ran, in order."""
    f = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(f))
    return lambda: f.read_text().split() if f.exists() else []


@pytest.fixture
def asked(monkeypatch):
    """The passes whose download was started, in order (run_pass looks at its own once more)."""
    pids, real = [], l1run._download
    monkeypatch.setattr(l1run, "_download", lambda ctx, pid, choices: pids.append(pid) or real(ctx, pid, choices))
    return pids


def add_third_pass(ctx):
    cycles = [l1_entry(45, datetime(2026, 10, 29, 12, tzinfo=timezone.utc), c) for c in (1, 2)]
    ctx.plan["passes"][P3] = ctx.plan["passes"][P2] | {"track": 45, "cycles": cycles}
    prepare_l0(ctx)


def units_raise(monkeypatch, error, *uids):
    """The L1 runs of these frames and dates raise this error."""
    real = l1run._unit

    def unit(ctx, pid, sw, l0, r, choices):
        if f"{pid}_F{r['frame']:03d}_C{r['cycle']:02d}" in uids:
            raise error
        return real(ctx, pid, sw, l0, r, choices)
    monkeypatch.setattr(l1run, "_unit", unit)


def told(targets):
    """done, or the first line of the reason, by target."""
    return {t["id"]: t["message"].partition("\n")[0] if t["status"] == "failed" else t["status"] for t in targets}


def test_a_pass_runs_framing_then_l1_for_frames_over_the_aoi(l1ctx, count):
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert count() == ["L1F", "L1F", "L1", "L1", "L1", "L1"]
    assert [u["id"] for u in r["results"]] == UNITS and {u["status"] for u in r["results"]} == {"done"}
    l1 = ver_dir(l1ctx) / "L1"
    for u in r["results"]:
        assert sorted(Path(p).name.split("_")[2] for p in u["products"]) == ["DGM", "SCS", "SCS"]
        assert all(Path(p).parent == l1 / u["id"] and Path(p).is_dir() for p in u["products"])
    e = l1ctx.plan["passes"][P1]["cycles"][1]
    assert r["results"][1]["inputs"] == {
        "RAW_0S": e["raw0s"]["id"], "RAW_0M": e["raw0m"]["id"], "AUX_ORB": e["orb"]["id"], "AUX_ATT": e["att"]["id"],
        "AUX_TEC": [e["tec"][0]["id"]], "AUX_INS": INS_NEW["id"], "AUX_PP1": PP1_NEW["id"],
        "frame": {"id": 17, "status": "NOMINAL", "start": "2026-10-30T10:00:30.000000",
                  "stop": "2026-10-30T10:00:51.000000"}}
    assert r["info"] == {"frames_found": 5, "frames_processed": 2, "dropped": [], "framing": []}
    entries = l1ctx.plan["passes"][P1]["cycles"]
    m = json.loads((l1 / f".pass_{P1}.complete").read_text())
    assert m == {"inputs": sorted(l0plan._l0_products(entries)), "aux": sorted([INS_NEW["id"], PP1_NEW["id"]]),
                 "version": "4.4.5", "tag": "04.45", "results": r["results"], "info": r["info"], "over": AOI.wkt}
    assert l0plan._done(l1ctx.out_dir, "4.4.5", P1, entries, {"over": AOI.wkt})  # what plan_only's download count reads
    assert not (l1ctx.in_dir / "L0" / P1).exists() and (l1ctx.in_dir / "L0" / P2).is_dir()


def test_l1_joborder_names_the_dem_root_the_tec_folders_and_the_frame(l1ctx):
    gmf, iri = l1ctx.resources["DEM"].with_name("gmf"), l1ctx.resources["DEM"].with_name("iri")
    l1ctx.resources |= {"GMF": gmf, "IRI": iri}
    run_pass(l1ctx, P1, given_choices(l1ctx, iono=True))
    jo = (ver_dir(l1ctx) / "joborders" / f"L1_{P1}_F017_C02.xml").read_text()
    e, l0 = l1ctx.plan["passes"][P1]["cycles"][1], l1ctx.in_dir / "L0" / P1
    # BPS takes the DEM database root and finds <copernicus|srtm>/<version> under it itself
    for cfg_id, path in (("DEM", l1ctx.resources["DEM"]), ("GMF", gmf), ("IRI", iri)):
        assert f"<Cfg_ID>{cfg_id}</Cfg_ID><Cfg_File_Name>{path}</Cfg_File_Name>" in jo
    for path in (l0 / e["tec"][0]["id"], l0 / e["raw0s"]["id"], l1ctx.in_dir / "AUX" / PP1_NEW["id"]):
        assert f"<File_Name>{path}</File_Name>" in jo
    for text in ("<Start>2026-10-30T10:00:30.000000</Start>", "<Value>017</Value>", "<Value>NOMINAL</Value>"):
        assert text in jo
    assert "<Baseline>01</Baseline>" in jo and "<Processor_Version>04.45</Processor_Version>" in jo
    jo = (ver_dir(l1ctx) / "joborders" / f"L1F_{e['raw0s']['id']}.xml").read_text()
    assert "<Start>2026-10-30T10:00:00.000000</Start>" in jo and "<Stop>2026-10-30T10:01:54.000000</Stop>" in jo


def test_duplicate_frame_files_make_one_unit_per_frame_and_date(l1ctx, monkeypatch, count):
    monkeypatch.setenv("STUB_EOF_DUP", "1")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert len(list((ver_dir(l1ctx) / "framing" / raw_id(P1, 1)).glob("*.EOF"))) == 10
    assert [u["id"] for u in r["results"]] == UNITS and count().count("L1") == 4


def test_no_frames_is_reported_not_raised(l1ctx, monkeypatch):
    monkeypatch.setenv("STUB_NO_FRAMES", "1")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert r["results"] == []
    assert r["info"]["framing"] == [{"raw0s": raw_id(P1, c), "note": "framing found no frame in this L0 product"}
                                    for c in (1, 2)]


def test_l1_without_scs_fails_the_unit(l1ctx, monkeypatch):
    monkeypatch.setenv("STUB_NO_SCS", "1")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [u["id"] for u in r["results"]] == UNITS
    assert {(u["status"], u["message"]) for u in r["results"]} == {("failed", "BPS finished without S3_SCS__1S.")}
    assert not (ver_dir(l1ctx) / "L1" / f".pass_{P1}.complete").exists() and (l1ctx.in_dir / "L0" / P1).is_dir()


def test_what_a_failed_l1_run_wrote_does_not_stay(l1ctx, monkeypatch):
    monkeypatch.setenv("STUB_NO_SCS", "1")  # it still writes SCS__1M and DGM__1S
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert {u["status"] for u in r["results"]} == {"failed"}
    assert not [u["id"] for u in r["results"] if (ver_dir(l1ctx) / "L1" / u["id"]).exists()]


def test_a_unit_whose_marker_cannot_be_written_leaves_no_folder(l1ctx, monkeypatch):
    real, bad = l1run._write, ver_dir(l1ctx) / "L1" / UNITS[0]

    def write(path, value):
        if path == bad / ".complete":
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        real(path, value)
    monkeypatch.setattr(l1run, "_write", write)
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert told(r["results"])[UNITS[0]] == "The disk is full." and not bad.exists()


def test_a_frame_whose_first_date_misses_the_aoi_is_dropped_without_its_other_dates(l1ctx, monkeypatch, count):
    monkeypatch.setenv("STUB_FAR_FRAMES", "18")
    l1ctx.export = True
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert count() == ["L1F", "L1F", "L1", "L1", "L1"]  # frame 18: one date, not two
    assert [u["id"] for u in r["results"]] == [f"{P1}_F017_C01", f"{P1}_F017_C02"]
    assert r["info"]["dropped"] == [{"frame": 18, "why": f"the L1 footprint of {P1}_F018_C01 is outside the area, "
                                                         "so its other dates were not processed"}]
    assert r["info"]["frames_processed"] == 2
    zips = sorted(p.name for p in (l1ctx.out_dir / "products").glob("*.zip"))
    assert zips == sorted(f"{Path(p).name}.zip" for u in r["results"] for p in u["products"]) and len(zips) == 6
    assert all("_F017_" in z for z in zips)
    assert not [p for p in (ver_dir(l1ctx) / "L1").iterdir() if "_F018_" in p.name]
    assert not [p for u in r["results"] for p in u["products"] if Path(p).exists()]  # zipped, then deleted


def test_the_date_nearest_the_aoi_is_checked_first(l1ctx, monkeypatch):
    # cycle 1's RAW_0S lies 0.25 deg further east, so cycle 2's estimate of frame 18 overlaps the area more
    l1ctx.plan["passes"][P1]["cycles"][0]["footprint_wkt"] = box(-79.65, 6.0, -79.15, 13.0).wkt
    monkeypatch.setenv("STUB_FAR_FRAMES", "18")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [d["why"].split()[4] for d in r["info"]["dropped"]] == [f"{P1}_F018_C02"]
    jo = ver_dir(l1ctx) / "joborders"
    assert (jo / f"L1_{P1}_F018_C02.xml").exists() and not (jo / f"L1_{P1}_F018_C01.xml").exists()
    assert [u["id"] for u in r["results"]] == [f"{P1}_F017_C01", f"{P1}_F017_C02"]  # still in date order


def test_a_failed_first_date_does_not_skip_the_others(l1ctx, monkeypatch, count):
    monkeypatch.setenv("STUB_FAR_FRAMES", "18")
    monkeypatch.setenv("STUB_FAIL", f"{P1}_F018_C01")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert count().count("L1") == 4
    assert r["info"]["dropped"] == [{"frame": 18, "why": "its L1 footprint is outside the area"}]


def test_an_error_in_a_later_frame_keeps_the_products_exported_so_far(l1ctx, monkeypatch):
    l1ctx.export = True
    units_raise(monkeypatch, FULL, UNITS[2])
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert told(r["results"]) == dict.fromkeys(UNITS[:2], "done") | {UNITS[2]: "The disk is full.", UNITS[3]: NO_ROOM}
    zips = sorted((l1ctx.out_dir / "products").glob("*.zip"))
    assert len(zips) == 6  # frame 17: two dates x SCS__1S, SCS__1M, DGM__1S


def test_frames_with_an_unusable_footprint_are_kept(l1ctx, monkeypatch):
    monkeypatch.setenv("STUB_FOOTPRINT", "0 0 0 0 0 0 0 0")  # BPS's null footprint: no evidence the frame misses the area
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert all(u["status"] == "done" for u in r["results"]) and len(r["results"]) == len(UNITS)
    assert r["info"]["dropped"] == []
    assert all(Path(p).exists() for u in r["results"] for p in u["products"])


def test_wgs84_fallback_fails_the_unit(l1ctx, monkeypatch):
    monkeypatch.setenv("STUB_WGS84", "1")
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    logs = ver_dir(l1ctx) / "logs"
    assert [(u["status"], u["message"]) for u in r["results"]] == [
        ("failed", f"BPS processed this frame on the WGS84 ellipsoid instead of the DEM; see {logs / f'L1_{u}.log'}.")
        for u in UNITS]


def test_rerun_skips_done_work_and_redoes_changed_inputs(l1ctx, count):
    l1ctx.export = True  # the products are zipped and deleted, and the work still counts as done
    first = run_pass(l1ctx, P1, given_choices(l1ctx))
    calls = count()
    assert not any(Path(p).exists() for u in first["results"] for p in u["products"])
    assert run_pass(l1ctx, P1, given_choices(l1ctx)) == first and count() == calls
    prepare_l0(l1ctx)  # the clean pass deleted its L0, which the changed L1 runs need again
    second = run_pass(l1ctx, P1, given_choices(l1ctx, pp1=PP1_OLD))
    assert count()[len(calls):] == ["L1"] * 4  # framing does not depend on AUX_PP1
    assert [u["inputs"]["AUX_PP1"] for u in second["results"]] == [PP1_OLD["id"]] * 4
    (ver_dir(l1ctx) / "L1" / f".pass_{P1}.complete").unlink()  # e.g. a pass stopped before its end
    prepare_l0(l1ctx)
    assert run_pass(l1ctx, P1, given_choices(l1ctx, pp1=PP1_OLD)) == second and len(count()) == len(calls) + 4


def test_a_new_version_redoes_framing_and_l1(l1ctx, stub_bin, count):
    run_pass(l1ctx, P1, given_choices(l1ctx))
    new = dataclasses.replace(l1ctx, cfg=dataclasses.replace(l1ctx.cfg, bps_version="4.5.0"),
                              bin_dir=stub_bin("4.5.0"), tag="04.50")
    prepare_l0(new)
    r = run_pass(new, P1, given_choices(new))
    assert count() == ["L1F", "L1F"] + ["L1"] * 4 + ["L1F", "L1F"] + ["L1"] * 4
    assert {u["status"] for u in r["results"]} == {"done"}
    for v in ("4.4.5", "4.5.0"):
        assert sorted(p.name for p in (l1ctx.out_dir / f"v{v}" / "L1").iterdir()) == [f".pass_{P1}.complete", *UNITS]


@pytest.mark.parametrize("tiff_first", [False, True])
def test_runs_with_and_without_tiff_only_do_not_take_each_others_pass(l1ctx, monkeypatch, tiff_first):
    north = box(-79.8, 11.2, -79.5, 11.5)  # over the estimates of frames 19 and 20 only
    l1ctx.plan["passes"][P1]["cycles"].pop()  # one date
    for tiff_only in (tiff_first, not tiff_first):
        aoi, lat, frames = (north, 11.3, (19, 20)) if tiff_only else (AOI, 9.1, (17, 18))
        monkeypatch.setenv("STUB_FOOTPRINT", f"{lat} -79.7 {lat} -79.6 {lat + .1} -79.6 {lat + .1} -79.7")
        l1ctx.cfg = dataclasses.replace(l1ctx.cfg, aoi=aoi, desired_output="L1A" if tiff_only else "L1",
                                        tiff_only=tiff_only)
        prepare_l0(l1ctx)  # a clean pass deletes its L0
        r = run_pass(l1ctx, P1, given_choices(l1ctx))
        assert [u["id"] for u in r["results"]] == [f"{P1}_F{n:03d}_C01" for n in frames]


@pytest.mark.parametrize("fail, bad, log, made", [
    (UNITS[1], UNITS[1], f"L1_{UNITS[1]}", [UNITS[0], *UNITS[2:]]),
    (raw_id(P1, 1), f"{P1}_L0F004_C01", f"L1F_{raw_id(P1, 1)}", [UNITS[1], UNITS[3]])])  # the framing of a date
def test_a_failed_first_pass_leaves_the_second(l1ctx, monkeypatch, fail, bad, log, made):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    monkeypatch.setenv("STUB_FAIL", fail)
    rep = run_l1(l1ctx)
    assert told(rep["targets"]) == dict.fromkeys([*made, *UNITS2], "done") | {
        bad: f"BPS reported a failure; see {ver_dir(l1ctx) / 'logs' / log}.log"}
    assert rep["exit_code"] == 2


@pytest.mark.parametrize("fail, third, code", [
    ("/L1/S3_G01_M05_T03", {P3: NO_PASS}, 1),  # every L1 run of P1 and P2, after their framing
    (P1, dict.fromkeys([u.replace(P1, P3) for u in UNITS], "done"), 2)])
def test_two_passes_without_any_product_end_bps(l1ctx, monkeypatch, asked, fail, third, code):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    monkeypatch.setenv("STUB_FAIL", fail)
    add_third_pass(l1ctx)
    rep = run_l1(l1ctx)
    assert {i: why for i, why in told(rep["targets"]).items() if i.startswith(P3)} == third
    assert (P3 in asked) == (code == 2) and rep["exit_code"] == code


def test_a_pass_of_an_earlier_run_counts_though_bps_is_given_up(l1ctx, monkeypatch, asked):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    add_third_pass(l1ctx)
    earlier = run_pass(l1ctx, P3, given_choices(l1ctx))
    asked.clear()
    monkeypatch.setenv("STUB_FAIL", "_T03")
    rep = run_l1(l1ctx)
    assert [t for t in rep["targets"] if t["status"] == "done"] == earlier["results"] and len(earlier["results"]) == 4
    assert rep["passes"][P3] == earlier["info"] and P3 not in asked and rep["exit_code"] == 2


@pytest.mark.parametrize("times, code", [(1, 0), (2, 2)])
def test_a_failed_download_is_tried_once_more_at_the_end(l1ctx, monkeypatch, times, code):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    log, download_, unit = [], l1run._download, l1run._unit

    def fails(ctx, pid, choices):
        log.append(f"get {pid}")
        return "Download failed: no network" if log.count(f"get {P1}") <= times and pid == P1 else download_(
            ctx, pid, choices)
    monkeypatch.setattr(l1run, "_download", fails)
    monkeypatch.setattr(l1run, "_unit", lambda ctx, pid, *a: log.append(f"make {pid}") or unit(ctx, pid, *a))
    rep = run_l1(l1ctx)
    assert log[:2] == [f"get {P1}", f"get {P2}"]
    assert [x for x in log if "make" in x] == [f"make {P2}"] * 4 + [f"make {P1}"] * (4 if times == 1 else 0)
    first = dict.fromkeys(UNITS, "done") if times == 1 else {P1: "Download failed: no network"}
    assert list(told(rep["targets"]).items()) == [*first.items(), *dict.fromkeys(UNITS2, "done").items()]
    assert log.count(f"get {P1}") == (3 if times == 1 else 2)  # run_pass looks once more at what is there
    assert rep["exit_code"] == code


def test_the_next_pass_downloads_once_the_first_pass_has_made_an_l1_product(l1ctx, monkeypatch):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    started, seen = threading.Event(), []
    download, unit = l1run._download, l1run._unit

    def spy_download(ctx, pid, choices):
        if pid == P2:
            started.set()
        return download(ctx, pid, choices)

    def spy_unit(ctx, pid, sw, l0, r, choices):
        if pid == P1:  # had the next pass's download started when this L1 run began?
            seen.append(started.wait(5) if seen else started.is_set())
        return unit(ctx, pid, sw, l0, r, choices)
    monkeypatch.setattr(l1run, "_download", spy_download)
    monkeypatch.setattr(l1run, "_unit", spy_unit)
    run_l1(l1ctx)
    assert seen == [False, True, True, True]


def test_a_later_failed_date_keeps_the_others(l1ctx, monkeypatch):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    monkeypatch.setenv("STUB_FAIL", f"{P2}_F017_C02")  # in that unit's JobOrder only (its output folder)
    rep = run_l1(l1ctx)
    st = {u["id"]: u["status"] for u in rep["targets"]}
    assert st == dict.fromkeys(UNITS + [f"{P2}_F017_C01", f"{P2}_F018_C01", f"{P2}_F018_C02"], "done") | {
        f"{P2}_F017_C02": "failed"}
    assert rep["exit_code"] == exit_code(rep) == 2
    assert json.loads((l1ctx.out_dir / "run_report.json").read_text()) == rep
    assert set(rep["passes"]) == {P1, P2} and rep["passes"][P1]["frames_found"] == 5
    assert rep["left_out"] == [] and rep["searched_at"] == "2026-12-20T10:00:00+00:00"
    assert rep["aux"][raw_id(P2, 2)] == {"AUX_INS": INS_NEW["id"], "AUX_PP1": PP1_NEW["id"], "iono": False,
                                         "warnings": []}
    assert len(rep["inputs_fingerprint"]) == 64 and rep["tag"] == "04.45" and rep["bps_version"] == "4.4.5"
    assert not [p for p in l1ctx.out_dir.rglob("*") if p.is_file() and SECRET.encode() in p.read_bytes()]


def test_l0_that_maap_refuses_leaves_the_others(l1ctx, monkeypatch, caplog):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    fetch = download.fetch

    def refuse_raw0s(p, dest, token):
        if p["id"] == raw_id(P1, 1):
            raise download.Refused(f"{p['id']}: download failed after 5 attempts: HTTP 403")
        return fetch(p, dest, token)
    monkeypatch.setattr(download, "fetch", refuse_raw0s)
    rep = run_l1(l1ctx)
    why = (f"MAAP refused the download of {raw_id(P1, 1)} (download failed after 5 attempts: HTTP 403). This MAAP "
           "account cannot download Biomass L0 products: ask ESA MAAP support for L0 access.")
    assert told(rep["targets"]) == {P1: why} | dict.fromkeys(UNITS2, "done") and rep["exit_code"] == 2
    assert f"Pass {P1}: {why}" in caplog.text  # at once, not only in the results at the end


@pytest.mark.parametrize("step, bad, made", [("_unit", UNITS[1], [UNITS[0], *UNITS[2:]]),
                                             ("_framing", f"{P1}_L0F004_C02", [UNITS[0], UNITS[2]])])
def test_an_unexpected_error_stays_in_its_unit(l1ctx, monkeypatch, caplog, step, bad, made):
    real = getattr(l1run, step)

    def broken(ctx, pid, sw, l0, x, *choices):  # x: a frame of a date, or a date
        if x["cycle"] == 2 and x.get("frame", 17) == 17:
            raise ValueError("odd")
        return real(ctx, pid, sw, l0, x, *choices)
    monkeypatch.setattr(l1run, step, broken)
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert told(r["results"]) == dict.fromkeys(made, "done") | {bad: "ValueError: odd"}
    assert f"{bad}: ValueError: odd\nTraceback (most recent call last)" in caplog.text


@pytest.mark.parametrize("e, why", [
    (FULL, "The disk is full."), (OSError(errno.EDQUOT, "Disk quota exceeded"), "The disk is full."),
    (OSError(errno.EIO, "Input/output error"), "OSError: [Errno 5] Input/output error"),
    (ValueError("odd"), "ValueError: odd")])
def test_only_a_full_disk_or_quota_ends_bps(ctx, e, why):
    assert l1run.unexpected(ctx, P1, e) == why and ctx.full == (why == "The disk is full.")


@pytest.mark.parametrize("by_bps", [False, True])
def test_a_full_disk_stops_bps_and_keeps_the_results(l1ctx, monkeypatch, asked, by_bps):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    add_third_pass(l1ctx)
    bad, why, run = UNITS[2], "The disk is full.", runner.run_processor

    def full(exe, jo, work, log):
        if jo.stem != f"L1_{bad}":
            return run(exe, jo, work, log)
        log.write_text("OSError: [Errno 28] No space left on device\n")
        return 1
    if by_bps:
        monkeypatch.setattr(runner, "run_processor", full)
        why = f"BPS exited with code 1; see {ver_dir(l1ctx) / 'logs' / f'L1_{bad}.log'}"
    else:
        units_raise(monkeypatch, FULL, bad)
    rep = run_l1(l1ctx)
    assert told(rep["targets"]) == dict.fromkeys(UNITS[:2], "done") | {bad: why} | dict.fromkeys(
        [UNITS[3], P2, P3], NO_ROOM)
    assert l1ctx.full and rep["exit_code"] == 2
    assert P3 not in asked  # P2's download began when BPS had made the first product of P1


def test_a_full_disk_at_the_end_of_a_pass_keeps_its_results(l1ctx, monkeypatch):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    write = l1run._write

    def full(path, marker):
        if path.name == f".pass_{P1}.complete":
            raise FULL
        write(path, marker)
    monkeypatch.setattr(l1run, "_write", full)
    rep = run_l1(l1ctx)
    assert told(rep["targets"]) == dict.fromkeys(UNITS, "done") | {P2: NO_ROOM} and rep["exit_code"] == 2


@pytest.mark.parametrize("service", [True, False])
def test_failed_units_leave_no_downloads_on_the_service(l1ctx, monkeypatch, service):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    monkeypatch.setenv("STUB_FAIL", UNITS2[2])  # in the last pass
    l1ctx.export = service
    assert run_l1(l1ctx)["exit_code"] == 2
    assert (l1ctx.in_dir / "L0" / P2).exists() == (not service)


def test_l0_is_deleted_after_a_clean_pass_and_kept_after_a_failure(l1ctx, monkeypatch):
    monkeypatch.setattr(l1run, "choose_aux", given_choices)
    monkeypatch.setenv("STUB_FAIL", f"{P2}_F018_C01")
    run_l1(l1ctx)
    assert not (l1ctx.in_dir / "L0" / P1).exists()
    assert sorted(p.name for p in (l1ctx.in_dir / "L0" / P2).iterdir() if p.is_dir()) == sorted(
        l0plan._l0_products(l1ctx.plan["passes"][P2]["cycles"]))
    assert not (ver_dir(l1ctx) / "L1" / f".pass_{P2}.complete").exists()  # a rerun retries the failed unit


def test_a_pass_left_without_cycles_is_skipped_and_reported(l1ctx, monkeypatch, caplog):
    caplog.set_level("INFO")
    # AUX_PP1 turns the ionospheric calibration on and no RAW_0S has an AUX_TEC: drop_cycles_without_tec empties
    # both passes, so nothing is downloaded or run, and the report still says why
    l1ctx.resources |= {"GMF": l1ctx.resources["DEM"], "IRI": l1ctx.resources["DEM"]}
    monkeypatch.setattr(l1run, "choose_aux", lambda ctx: given_choices(ctx, iono=True))
    for ps in l1ctx.plan["passes"].values():
        for e in ps["cycles"]:
            e["tec"] = []
    rep = run_l1(l1ctx)
    assert rep["targets"] == [] and rep["passes"] == {} and rep["exit_code"] == 0
    assert [(x["pass"], x["cycle"]) for x in rep["left_out"]] == [(P1, 1), (P1, 2), (P2, 1), (P2, 2)]
    assert f"Left out: {P1} L0 frame 4 cycle 1: no AUX_TEC, which AUX_PP1 needs" in caplog.text
    assert json.loads((l1ctx.out_dir / "run_report.json").read_text()) == rep
    assert not (ver_dir(l1ctx) / "framing").exists() and not (ver_dir(l1ctx) / "L1").exists()


def test_a_pass_with_cycles_dropped_for_tec_is_done_for_the_plan(l1ctx, monkeypatch, count):
    l1ctx.resources |= {"GMF": l1ctx.resources["DEM"], "IRI": l1ctx.resources["DEM"]}
    monkeypatch.setattr(l1run, "choose_aux", lambda ctx: given_choices(ctx, iono=True))
    l1ctx.plan["passes"][P1]["cycles"][1]["tec"] = []
    full = copy.deepcopy(l1ctx.plan)
    rep = run_l1(l1ctx)
    assert [(x["pass"], x["cycle"]) for x in rep["left_out"]] == [(P1, 2)] and rep["exit_code"] == 0
    assert all(l0plan._done(l1ctx.out_dir, "4.4.5", pid, ps["cycles"], {"over": AOI.wkt})
               for pid, ps in full["passes"].items())
    assert l0plan.remaining_l1_gb(full | {"inputs": {"aoi": AOI.wkt}}, l1ctx.out_dir, "4.4.5") == 0
    n = len(count())
    run_l1(l1ctx)
    assert len(count()) == n


def test_a_bad_valid_time_fails_that_entry_alone(l1ctx):
    (l1ctx.in_dir / "L0" / P1 / raw_id(P1, 1) / "annotation.xml").write_text(VALID.format("", ""))
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    bad = r["results"][0]
    assert bad["status"] == "failed" and "annotation.xml" in bad["message"] and raw_id(P1, 1) in bad["message"]
    assert [u["id"] for u in r["results"][1:]] == [f"{P1}_F017_C02", f"{P1}_F018_C02"]


def test_run_all_hands_l1_to_run_l1(ctx, monkeypatch):
    # ctx's plan has no "aux": the FH, FD and AGB code would fail on it
    monkeypatch.setattr(l1run, "run_l1", lambda c: {"targets": [], "from": c})
    assert runner.run_all(ctx) == {"targets": [], "from": ctx}


def test_frames_covered_by_l1a_are_not_processed(l1ctx, count, caplog):
    caplog.set_level("INFO")
    l1ctx.plan["passes"][P1]["skip"] = {"17": "S3_G01_M05_T030_F017"}  # the stack that L1C is made of from ESA's L1A
    l1ctx.plan["l1a"] = {"S3_G01_M05_T030_F017": {}}
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert count() == ["L1F", "L1F", "L1", "L1"]
    assert [u["id"] for u in r["results"]] == UNITS[2:]
    assert r["info"]["covered"] == [17] and r["info"]["frames_processed"] == 1
    assert f"{P1} frame 017: not needed, covered by ESA's L1A\n" in caplog.text


@pytest.mark.parametrize("has, said", [("ESA's L1C", ", covered by ESA's L1C"), (None, "")])
def test_what_has_a_skipped_frame_of_tiff_only_is_said_when_something_has(l1ctx, caplog, has, said):
    caplog.set_level("INFO")
    l1ctx.plan["passes"][P1]["skip"] = {"17": has}
    l1ctx.plan["l1a"] = {}
    run_pass(l1ctx, P1, given_choices(l1ctx))
    assert f"{P1} frame 017: not needed{said}\n" in caplog.text


def test_a_pass_skips_the_frames_that_esa_has_of_a_date(l1ctx, count):
    first = l1ctx.plan["passes"][P1]["cycles"][0]
    first["skip"] = [17]
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert told(r["results"]) == dict.fromkeys(UNITS[1:], "done") and count().count("L1") == 3
    assert json.loads((ver_dir(l1ctx) / "L1" / f".pass_{P1}.complete").read_text())["skip"] == [[1, 17]]
    assert run_pass(l1ctx, P1, given_choices(l1ctx)) == r and count().count("L1") == 3
    del first["skip"]
    prepare_l0(l1ctx)  # the clean pass deleted its L0
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert told(r["results"]) == dict.fromkeys(UNITS, "done") and count().count("L1") == 4


def test_esa_footprint_decides_instead_of_the_estimate(l1ctx, caplog):
    caplog.set_level("INFO")
    l1ctx.plan["passes"][P1]["known"] = {"18": box(0, 0, 1, 1).wkt}
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [u["id"] for u in r["results"]] == UNITS[:2]
    assert f"{P1} frame 018: outside the area (ESA's L1A footprint)" in caplog.text


def test_a_frame_esa_knows_is_not_dropped_on_the_l1_footprint(l1ctx, monkeypatch, count):
    monkeypatch.setenv("STUB_FAR_FRAMES", "18")  # BPS's footprint misses the area, ESA's touches it
    l1ctx.plan["passes"][P1]["known"] = {"18": AOI.wkt}
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [u["id"] for u in r["results"]] == UNITS and r["info"]["dropped"] == [] and count().count("L1") == 4


def test_l1_products_are_exported_only_for_desired_output_l1(l1ctx):
    l1ctx.cfg = dataclasses.replace(l1ctx.cfg, desired_output="L1C")
    l1ctx.export = True
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert all(Path(p).is_dir() for u in r["results"] for p in u["products"]) and r["results"]
    assert not list(l1ctx.out_dir.glob("products/*"))


def test_a_pass_marker_records_its_skipped_frames(l1ctx, count):
    run_pass(l1ctx, P1, given_choices(l1ctx))
    marker = json.loads((ver_dir(l1ctx) / "L1" / f".pass_{P1}.complete").read_text())
    assert "skip" not in marker  # none: as in the markers of earlier releases, which still count
    n = len(count())
    l1ctx.plan["passes"][P1]["skip"] = {"17": "S3_G01_M05_T030_F017"}
    prepare_l0(l1ctx)  # the clean pass deleted its L0
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [u["id"] for u in r["results"]] == UNITS[2:]
    assert run_pass(l1ctx, P1, given_choices(l1ctx)) == r and len(count()) == n  # units done: nothing runs again
    del l1ctx.plan["passes"][P1]["skip"]  # e.g. force_l0: a marker with skipped frames does not cover them
    prepare_l0(l1ctx)
    assert [u["id"] for u in run_pass(l1ctx, P1, given_choices(l1ctx))["results"]] == UNITS


def test_a_second_area_in_the_same_folder_gets_its_own_frames(l1ctx, monkeypatch):
    run_pass(l1ctx, P1, given_choices(l1ctx))
    l1ctx.cfg = dataclasses.replace(l1ctx.cfg, aoi=box(-79.8, 7.0, -79.5, 7.3))
    monkeypatch.setenv("STUB_FOOTPRINT", "6.7 -79.9 6.7 -79.4 8 -79.4 8 -79.9")
    prepare_l0(l1ctx)  # deleted with the first run: downloaded again
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert {u["id"] for u in r["results"]} == {f"{P1}_F016_C01", f"{P1}_F016_C02"}


def test_a_run_over_another_area_deletes_no_finished_frame(l1ctx, monkeypatch):
    done = run_pass(l1ctx, P1, given_choices(l1ctx))["results"]
    second = box(-79.8, 9.4, -79.5, 9.6)  # frame 17 is estimated there again, but its footprint misses it
    l1ctx.cfg = dataclasses.replace(l1ctx.cfg, aoi=second)
    monkeypatch.setenv("STUB_FOOTPRINT", "9.35 -79.9 9.35 -79.4 9.7 -79.4 9.7 -79.9")  # of what this run makes
    monkeypatch.setattr(l1run.frames, "scs_footprint",
                        lambda p: box(-79.9, 8, -79.4, 9.3) if "_F017_" in p.name else second)
    prepare_l0(l1ctx)
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    assert [d["frame"] for d in r["info"]["dropped"]] == [17]
    assert all(Path(p).is_dir() for u in done for p in u["products"])


def test_tiff_only_makes_no_l1_run_for_a_frame_with_2_dates(l1ctx, count, caplog):
    caplog.set_level("INFO")
    l1ctx.cfg = dataclasses.replace(l1ctx.cfg, desired_output="L1C", tiff_only=True)
    r = run_pass(l1ctx, P1, given_choices(l1ctx))
    why = "L0 has 2 dates of it and a stack needs 3 to 7"
    assert count() == ["L1F", "L1F"] and r["results"] == []
    assert r["info"]["left_out"] == [{"stack": f"{P1}_F{f:03d}", "reason": why} for f in (17, 18)]
    assert f"Frame 017 of {P1}: left out, {why}." in caplog.text


# --- run_units and export, without BPS ---

def made(uid, why=None):
    """What a unit gives: one result, which failed if there is a reason."""
    return {"results": [{"id": uid, "status": "failed" if why else "done", "message": why or ""}]}


def told_units(out):
    return told([t for u in out.values() for t in u["results"]])


def test_a_download_that_breaks_is_tried_once_more_too(ctx, caplog):
    tried = []

    def fetch(uid):
        tried.append(uid)
        if uid == "A":
            raise ValueError(f"odd {len(tried)}")
    out = l1run.run_units(ctx, ["A", "B"], fetch, lambda uid, err, prefetch_next: made(uid, err))
    assert tried == ["A", "B", "A"] and list(out) == ["A", "B"]
    assert told_units(out) == {"A": "ValueError: odd 3", "B": "done"} and "Traceback" in caplog.text


def test_an_error_that_leaves_a_unit_is_its_reason(ctx):
    asked = []

    def make(uid, err, prefetch_next):
        asked.append((uid, err))
        if not err:
            raise ValueError("odd")
        return made(uid, err)
    l1run.run_units(ctx, ["A", "B", "C"], lambda uid: None, make)
    assert asked == [("A", None), ("A", "ValueError: odd"), ("B", None), ("B", "ValueError: odd"), ("C", NO_PASS)]


def test_failed_downloads_say_nothing_about_bps(ctx):
    tried = []

    def fetch(uid):
        tried.append(uid)
        return "no network" if uid != "C" or tried.count("C") == 1 else None
    out = l1run.run_units(ctx, ["A", "B", "C"], fetch, lambda uid, err, prefetch_next: made(uid, err))
    assert tried == [*"ABC"] * 2 and told_units(out) == {"A": "no network", "B": "no network", "C": "done"}


@pytest.mark.parametrize("gives", [[], made("x")["results"] + made("y", "BPS failed")["results"]])
def test_passes_without_a_frame_or_with_one_product_say_nothing_against_bps(ctx, gives):
    out = l1run.run_units(ctx, ["A", "B", "C"], lambda uid: None,
                          lambda uid, err, prefetch_next: made(uid, err) if uid == "C" else {"results": gives})
    assert told_units(out)["C"] == "done"


def test_two_passes_without_a_product_leave_the_stacks_to_bps(ctx):
    tried = []

    def fetch(uid):
        tried.append(uid)
        return "no network" if tried == ["S"] else None
    out = l1run.run_units(ctx, ["S", "A", "B", "C"], fetch, stacks=["S"],
                          make=lambda uid, err, prefetch_next: made(uid, err or (uid != "S" and "BPS failed")))
    assert tried == ["S", "A", "B", "S"]
    assert told_units(out) == {"S": "done", "A": "BPS failed", "B": "BPS failed", "C": NO_PASS}


@pytest.mark.parametrize("why, stacks, patience, early", [
    (None, [], 5, True), (None, ["A"], 5, True), ("BPS failed", [], .2, False)])
def test_the_next_download_runs_ahead_once_bps_has_made_something(ctx, why, stacks, patience, early):
    started, seen = threading.Event(), []

    def make(uid, err, prefetch_next):
        if uid == "B":
            seen.append(started.wait(patience))
        return made(uid, err or why)
    l1run.run_units(ctx, ["A", "B", "C"], lambda uid: started.set() if uid == "C" else None, make, stacks)
    assert seen == [early]


def test_no_download_starts_on_a_full_disk(ctx):
    tried = []

    def make(uid, err, prefetch_next):
        if uid == "A":
            ctx.full = True
            prefetch_next()
        return made(uid, err)
    out = l1run.run_units(ctx, ["A", "B"], tried.append, make)
    assert tried == ["A"] and told_units(out) == {"A": "done", "B": NO_ROOM}


def test_a_download_that_still_runs_ends_before_its_unit_is_given_up(ctx):
    started, log = threading.Event(), []

    def fetch(uid):
        if uid == "B":
            started.set()
            threading.Event().wait(.3)  # a slow download
            log.append("B is downloaded")

    def make(uid, err, prefetch_next):
        log.append((uid, err))
        if uid == "A":
            prefetch_next()
            started.wait(5)
            ctx.full = True
        return made(uid, err)
    l1run.run_units(ctx, ["A", "B"], fetch, make)
    assert log == [("A", None), "B is downloaded", ("B", NO_ROOM)]


@pytest.mark.parametrize("service", [True, False])
def test_a_failed_unit_loses_its_downloads_after_its_last_try(ctx, service):
    ctx.export, tried = service, []

    def folder(uid):
        return ctx.in_dir / ("L1A" if uid == "S" else "L0") / uid

    def fetch(uid):
        tried.append((uid, folder(uid).exists()))
        folder(uid).mkdir(parents=True, exist_ok=True)
        return "no network" if uid == "A" else None
    l1run.run_units(ctx, ["S", "A", "B"], fetch, stacks=["S"],
                    make=lambda uid, err, prefetch_next: made(uid, err or (uid == "S" and "BPS failed")))
    assert tried == [("S", False), ("A", False), ("B", False), ("A", True)]
    assert [u for u in "SAB" if folder(u).exists()] == (["B"] if service else ["S", "A", "B"])


def test_a_full_disk_leaves_the_folders_for_the_export_at_the_end(ctx, monkeypatch):
    folders, zip_ = [ctx.out_dir / n for n in "abc"], intellect.export_product
    errors = [FULL, OSError(errno.EIO, "Input/output error")]  # the last one first
    for f in folders:
        f.mkdir(parents=True)

    def full(prod, out_dir):
        if prod.name == "b" and errors:
            raise errors.pop()
        return zip_(prod, out_dir)
    monkeypatch.setattr(intellect, "export_product", full)

    def left():
        l1run.export(ctx, [str(f) for f in folders])
        return "".join(f.name for f in folders if f.exists())
    assert left() == "abc"  # not on the service
    ctx.export = True
    assert left() == "bc" and not ctx.full
    assert left() == "bc" and ctx.full
    assert left() == "bc"  # still full
    ctx.full = False
    assert left() == "" and sorted(p.name for p in (ctx.out_dir / "products").iterdir()) == ["a.zip", "b.zip", "c.zip"]


def test_a_failed_deletion_keeps_the_whole_zips(ctx, monkeypatch, caplog):
    folders = [ctx.out_dir / n for n in "ab"]
    for f in folders:
        f.mkdir(parents=True)
        (f / "data").write_text("d")
        (f / "header").write_text("h")

    def half(folder):
        (folder / "data").unlink()
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(intellect.shutil, "rmtree", half)
    ctx.export = True
    l1run.export(ctx, [str(f) for f in folders])
    assert "Input/output error" in caplog.text
    done = {"status": "done", "products": [str(f) for f in folders]}
    (ctx.out_dir / "run_report.json").write_text(json.dumps({"targets": [done]}))
    assert intellect.export_outputs(ctx.out_dir)[0] == 2
    for f in folders:
        with zipfile.ZipFile(ctx.out_dir / "products" / f"{f.name}.zip") as z:
            assert sorted(z.namelist()) == [f"{f.name}/data", f"{f.name}/header"]
