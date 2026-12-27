import dataclasses
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from shapely.geometry import box, shape

from bpsrun import plan as P
from bpsrun.config import Config
from bpsrun.plan import PlanError

FIX = Path(__file__).parent / "fixtures" / "stac"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text())


def fake_search(collection, cql, bbox=None, url=None):
    import re
    if collection == "BiomassAux":
        t = re.search(r"product:type='(\w+)'", cql)[1]
        return [{"id": f"BIO_AUX_{t[4:]}_20170101T000000_20991231T235959_05_AAAAAA",
                 "properties": {"start_datetime": "2017-01-01T00:00:00Z",
                                "end_datetime": "2099-12-31T23:59:59Z"},
                 "assets": {"product": {"href": "https://example.test/aux.zip", "file:size": 10}}}]
    items = load({"BiomassLevel1c": "l1c", "BiomassLevel2a": "l2a_fd"}[collection])
    if m := re.search(r"product:type='(\w+)'", cql):
        items = [i for i in items if i["properties"]["product:type"] == m[1]]
    if m := re.search(r"stack_id='(\w+)'", cql):
        items = [i for i in items if i["properties"]["eofeos:stack_id"] == m[1]]
    if bbox:
        bb = box(*bbox)
        items = [i for i in items if shape(i["geometry"]).intersection(bb).area > 0]
    return items


def cfg(tmp_path=None, **kw):
    base = dict(aoi=box(20.1, 10.1, 20.9, 10.9), bps_version="4.4.5",
                mission_phase="INTERFEROMETRIC", desired_output="FH", token="SECRET123",
                baseline="05", global_coverage=2)
    return Config(**{**base, **kw})


def test_fh_targets_are_aoi_tiles():
    p = P.build_plan(cfg(aoi=box(20.1, 10.1, 21.9, 10.9)), fake_search)
    assert [(t["id"], t["kind"], t["stacks"]) for t in p["targets"]] == [
        ("N10E020", "tile", ["STK_AB"]), ("N10E021", "tile", ["STK_AB"])]
    assert p["aoi_tiles"] == ["N10E020", "N10E021"]
    assert set(p["stacks"]["STK_AB"]) == {"swath", "products", "footprint_wkt", "prev_fd"}
    assert p["download_gb"] > 0 and p["schema"] == 4


def test_agb_targets_are_blocks():
    p = P.build_plan(cfg(desired_output="AGB"), fake_search)
    (t,) = p["targets"]
    assert t["id"] == "N10E019" and t["kind"] == "block" and len(t["tiles"]) == 9
    assert t["aoi_tiles"] == ["N10E020"] and t["stacks"] == ["STK_AB"]


@pytest.mark.parametrize("out,extra", [("FH", "AUX_PP2_FH"), ("FD", "AUX_PP2_FD"), ("AGB", "AUX_PP2_AB")])
def test_aux_types(out, extra):
    p = P.build_plan(cfg(desired_output=out), fake_search)
    assert set(p["aux"]) == {"AUX_PP2_2A", extra}
    assert {t: c[0] for t, c in p["aux_candidates"].items()} == p["aux"]


def two_aux_search(collection, cql, bbox=None, url=None):
    """fake_search with two AUX files of each type: the newer one first."""
    if collection != "BiomassAux":
        return fake_search(collection, cql, bbox)
    (old,) = fake_search(collection, cql)
    return [old, {**old, "id": old["id"][:-6] + "AAAAAZ"}]


def test_plan_prints_the_older_aux_files():
    p = P.build_plan(cfg(), two_aux_search)
    assert [x["id"][-6:] for x in p["aux_candidates"]["AUX_PP2_FH"]] == ["AAAAAZ", "AAAAAA"]
    lines = P.format_plan(p).splitlines()
    assert ("AUX: BIO_AUX_PP2_2A_20170101T000000_20991231T235959_05_AAAAAZ, "
            "BIO_AUX_PP2_FH_20170101T000000_20991231T235959_05_AAAAAZ") in lines
    assert ("Older AUX files, used in this order if BPS 4.4.5 cannot read one above: "
            "BIO_AUX_PP2_2A_20170101T000000_20991231T235959_05_AAAAAA, "
            "BIO_AUX_PP2_FH_20170101T000000_20991231T235959_05_AAAAAA") in lines
    assert "Older AUX" not in P.format_plan(P.build_plan(cfg(), fake_search))


def test_plan_without_aux_candidates_is_rebuilt(tmp_path):
    # a plan.json written before the run could use older AUX files (schema 1) is not reused
    c = cfg()
    P.load_or_build(c, tmp_path, fake_search)
    f = tmp_path / "plan.json"
    old = json.loads(f.read_text())
    del old["aux_candidates"]
    f.write_text(json.dumps({**old, "schema": 1}))
    p, reused = P.load_or_build(c, tmp_path, fake_search)
    assert not reused and p["schema"] == 4 and "aux_candidates" in p


def test_fd_previous():
    p = P.build_plan(cfg(desired_output="FD"), fake_search)
    assert p["stacks"]["STK_AB"]["prev_fd"]["id"].endswith("_AAAAAB")
    with pytest.raises(PlanError, match="coverage"):
        P.build_plan(cfg(desired_output="FD"),
                     lambda c, q, bbox=None: [] if c == "BiomassLevel2a" else fake_search(c, q, bbox))


def test_no_tiles():
    with pytest.raises(PlanError, match="no BPS tile"):
        P.build_plan(cfg(aoi=box(20, 80, 21, 81)), fake_search)
    with pytest.raises(PlanError, match="empty"):
        from shapely.geometry import Polygon
        P.build_plan(cfg(aoi=Polygon()), fake_search)


def test_no_stacks():
    with pytest.raises(PlanError, match="No INTERFEROMETRIC stacks"):
        P.build_plan(cfg(aoi=box(50.1, 10.1, 50.9, 10.9)), fake_search)


def test_reuse_and_refresh(tmp_path):
    c = cfg()
    p1, r1 = P.load_or_build(c, tmp_path, fake_search)
    assert not r1 and (tmp_path / "plan.json").is_file() and not list(tmp_path.glob("*.tmp"))
    p2, r2 = P.load_or_build(dataclasses.replace(c, bps_version="4.4.2"), tmp_path, fake_search)
    assert r2 and p2["inputs"]["bps_version"] == "4.4.2"
    assert {**p2, "inputs": 0} == {**p1, "inputs": 0}
    assert not P.load_or_build(dataclasses.replace(c, desired_output="AGB"), tmp_path, fake_search)[1]
    assert not P.load_or_build(dataclasses.replace(c, refresh_plan=True), tmp_path, fake_search)[1]


def test_remaining(tmp_path):
    p = P.build_plan(cfg(), fake_search)
    i, o = tmp_path / "in", tmp_path / "out"
    full = P.remaining_gb(p, i, o, "4.4.5")
    assert full == pytest.approx(p["download_gb"])
    first = p["stacks"]["STK_AB"]["products"][0]
    (i / "L1C" / "STK_AB").mkdir(parents=True)
    (i / "L1C" / "STK_AB" / f"{first['id']}.complete").touch()
    assert P.remaining_gb(p, i, o, "4.4.5") == pytest.approx(full - first["size"] / 1e9)
    (o / "v4.4.5" / "L2A" / "STK_AB").mkdir(parents=True)
    (o / "v4.4.5" / "L2A" / "STK_AB" / ".complete").touch()  # torn: not done
    assert P.remaining_gb(p, i, o, "4.4.5") == pytest.approx(full - first["size"] / 1e9)
    ids = sorted(q["id"] for q in p["stacks"]["STK_AB"]["products"])
    (o / "v4.4.5" / "L2A" / "STK_AB" / ".complete").write_text(json.dumps({"inputs": ids}))
    assert P.remaining_gb(p, i, o, "4.4.5") == 0


def test_unknown_size_counts_half_gb():
    assert P._gb({"size": None}) == 0.5


def test_limits(tmp_path, monkeypatch):
    p = P.build_plan(cfg(), fake_search)
    P.check_limits(p, cfg(), tmp_path / "in", tmp_path / "out")
    with pytest.raises(PlanError, match="max_download_gb"):
        P.check_limits(p, cfg(max_download_gb=1e-9), tmp_path, tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10, 10, 1))
    with pytest.raises(PlanError, match="GB free"):
        P.check_limits(p, cfg(), tmp_path, tmp_path)


def test_plan_has_no_token_and_formats():
    p = P.build_plan(cfg(), fake_search)
    assert "SECRET123" not in json.dumps(p)
    s = P.format_plan(p)
    assert "N10E020" in s and "STK_AB" in s and "RAM" in s


def test_reuse_applies_current_keep_l1c(tmp_path, monkeypatch):
    c = cfg(keep_l1c=False)
    p1, _ = P.load_or_build(c, tmp_path, fake_search)
    rem = P.remaining_gb(p1, tmp_path, tmp_path, c.bps_version)
    n_false, n_true = P._need_gb(p1, rem, False), P._need_gb(p1, rem, True)
    assert n_false != n_true
    lo, hi = sorted((n_false, n_true))
    free = (lo + hi) / 2
    monkeypatch.setattr(shutil, "disk_usage",
                        lambda _: shutil._ntuple_diskusage(0, 0, int(free * 1e9)))
    c2 = dataclasses.replace(c, keep_l1c=True)
    p2, reused = P.load_or_build(c2, tmp_path, fake_search)
    assert reused and p2["inputs"]["keep_l1c"] is True
    assert json.loads((tmp_path / "plan.json").read_text())["inputs"]["keep_l1c"] is True
    for cc, ok in ((c, n_false <= free), (c2, n_true <= free)):
        if ok:
            P.check_limits(p2, cc, tmp_path, tmp_path)
        else:
            with pytest.raises(PlanError, match="GB free"):
                P.check_limits(p2, cc, tmp_path, tmp_path)


# --- L1 plans in load_or_build
def l1_search():
    from tests.test_l0plan import complete, l1_catalogue
    return l1_catalogue(complete(1, 2, 3)).search


def l1_config(**kw):
    from tests.test_l0plan import l1_cfg
    return l1_cfg(**kw)


def test_one_plan_serves_every_version(tmp_path):
    s = l1_search()
    a, reused = P.load_or_build(l1_config(bps_version="4.4.4"), tmp_path, s)
    b, reused2 = P.load_or_build(l1_config(bps_version="4.5.0"), tmp_path, s)
    assert (reused, reused2) == (False, True) and b["inputs_hash"] == a["inputs_hash"]
    assert b["inputs"]["bps_version"] == "4.5.0"


def test_plans_of_schema_2_are_rebuilt(tmp_path):
    s = l1_search()
    plan, _ = P.load_or_build(l1_config(), tmp_path, s)
    P._write(tmp_path / "plan.json", plan | {"schema": 2})
    new, reused = P.load_or_build(l1_config(), tmp_path, s)
    assert reused is False and new["schema"] == 4
    assert "L1 from L0" in P.format_plan(new)


def test_plans_of_schema_3_are_rebuilt(tmp_path):
    s = l1_search()
    plan, _ = P.load_or_build(l1_config(), tmp_path, s)
    P._write(tmp_path / "plan.json", plan | {"schema": 3})
    new, reused = P.load_or_build(l1_config(), tmp_path, s)
    assert reused is False and new["schema"] == 4


def test_force_l0_changes_the_inputs_hash():
    c = l1_config()
    assert P.inputs_hash(dataclasses.replace(c, force_l0=True)) != P.inputs_hash(c)


def test_plan_sends_l1c_to_l1cplan(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, 10**15))
    from tests.test_l1cplan import l1a_of, l1c_catalogue, l1c_cfg
    s = l1c_catalogue(l1a_of()).search
    p = P.build_plan(l1c_cfg(), s)
    assert p["schema"] == 4 and list(p["l1a"]) == ["S3_G01_M05_T030_F017"]
    assert P.format_plan(p).startswith("L1C: 1 stack(s) from ESA's L1A")
    P.check_limits(p, l1c_cfg(), tmp_path, tmp_path)


def test_tiff_only_changes_the_hash_only_when_true():
    # the hash as before tiff_only, so that saved plans stay
    assert P.inputs_hash(cfg()) == "522d3c7e43245c8493e8edf39fecaeb3f77a950bbec98191322096238deb19ba"
    c = cfg(desired_output="L1C")
    assert P.inputs_hash(dataclasses.replace(c, tiff_only=True)) != P.inputs_hash(c)


def test_a_saved_tiff_plan_is_used_again(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, 10**15))
    from tests.test_tiffplan import AOI, catalogue_of, esa, tiff_cfg
    c = tiff_cfg(AOI, "L1A")
    first, reused = P.load_or_build(c, tmp_path, catalogue_of([esa()]).search)
    again, reused2 = P.load_or_build(dataclasses.replace(c, bps_version="4.4.5"), tmp_path, None)  # without a search
    assert (reused, reused2) == (False, True) and {**again, "inputs": 0} == {**first, "inputs": 0}
    assert P.format_plan(first).startswith("GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A\n"
                                           "Image of 2026-12-01, baseline 02, made with BPS 4.5.0\n")
    assert "\nbps_version=4.4.5 is not used, " in P.format_plan(again)
    P.check_limits(again, c, tmp_path, tmp_path)


def test_tiff_only_plans_of_an_earlier_release_are_made_again(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, 10**15))
    from tests.test_tiffplan import AOI, catalogue_of, esa, tiff_cfg
    c = tiff_cfg(AOI, "L1A")
    search = catalogue_of([esa()]).search
    plan, _ = P.load_or_build(c, tmp_path, search)
    # the hash that 2026.12.6 wrote for these inputs
    before = [c.aoi.wkt, c.mission_phase, c.desired_output, c.baseline, c.global_coverage, c.force_l0, True]
    P._write(tmp_path / "plan.json",
             plan | {"schema": 4, "inputs_hash": hashlib.sha256(json.dumps(before).encode()).hexdigest()})
    new, reused = P.load_or_build(c, tmp_path, search)
    assert not reused and new["inputs_hash"] == plan["inputs_hash"]


def test_the_third_file_shares_the_plan_of_the_other_two():
    c = cfg(desired_output="L1C", tiff_only=True)
    assert P.inputs_hash(c) == P.inputs_hash(dataclasses.replace(c, tiff_angles=True))
    assert P.inputs_hash(cfg()) == "522d3c7e43245c8493e8edf39fecaeb3f77a950bbec98191322096238deb19ba"
