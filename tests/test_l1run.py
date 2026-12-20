import logging
from collections import Counter
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import auxread, download
from bpsrun.config import Config
from bpsrun.l1run import check_l1_resources, choose_aux, drop_cycles_without_tec
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError

R1, R2 = "BIO_S3_RAW__0S_20261027T100000_20261027T100117_T_G01_M05_C01_T030_F004_01_E005AA", \
         "BIO_S3_RAW__0S_20261030T100000_20261030T100117_T_G01_M05_C02_T030_F004_01_E005AA"
START, END = "2026-10-27T10:00:00+00:00", "2026-10-27T10:01:17+00:00"


def aux_p(kind, created, start="2026-01-01T00:00:00+00:00", end="2027-01-01T00:00:00+00:00"):
    return {"id": f"BIO_{kind}_20260101T000000_20270101T000000_01_{created}", "start": start, "end": end,
            "baseline": 1, "created": int(created[1:], 36), "collection": "BiomassAux"}


INS_NEW, INS_OLD = aux_p("AUX_INS___", "E00B"), aux_p("AUX_INS___", "E00A")
PP1_NEW, PP1_OLD = aux_p("AUX_PP1___", "E00B"), aux_p("AUX_PP1___", "E00A")
OK_PP1 = {"ok": True, "iono": False, "dem": "/res/dem/x", "dem_missing": None}


class Answers(dict):
    default = {"ok": True}

    def __init__(self):
        super().__init__()
        self.calls = Counter()


@pytest.fixture
def answers(monkeypatch):
    a = Answers()

    def read(python, kind, product, version, dem_root=None):
        a.calls[product.name] += 1
        return a.get(product.name, OK_PP1 if kind == "AUX_PP1___" else a.default)
    monkeypatch.setattr(auxread, "read_aux", read)
    return a


@pytest.fixture
def fake_fetch(monkeypatch):
    monkeypatch.setattr(download, "fetch", lambda p, dest, token: (dest / p["id"]).mkdir(parents=True, exist_ok=True) or dest / p["id"])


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


def test_a_file_outside_its_validity_is_used_with_a_warning(ctx, fake_fetch, answers):
    late = aux_p("AUX_PP1___", "E00C", "2026-11-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00")
    ctx.plan["aux_candidates"]["AUX_PP1___"] = [late]
    ch = choose_aux(ctx)
    assert ch[R1]["warnings"] == [f"{late['id']} is not valid on 2026-10-27: BPS 4.4.4 can read no AUX_PP1___ "
                                  "file valid then, so the newest one it can read is used."]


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
        e["raw0s"]["frame"] = 4
    kept = {"iono": False}
    assert drop_cycles_without_tec(ctx.plan, {R1: kept, R2: kept}) == []
    rows = drop_cycles_without_tec(ctx.plan, {R1: {"iono": True}, R2: {"iono": True}})
    assert [e["raw0s"]["id"] for e in ctx.plan["passes"]["P"]["cycles"]] == [R1]
    assert rows == [{"pass": "P", "l0_frame": R2, "cycle": 2,
                     "reason": "no AUX_TEC, which AUX_PP1 needs for the ionospheric calibration"}]
