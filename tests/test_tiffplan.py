import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import box, mapping

from bpsrun import l0plan, tiffplan
from bpsrun.catalogue import parse_id
from bpsrun.config import Config
from bpsrun.tiffplan import choose, decide, share
from tests.catitems import FakeCatalogue, aux_id, item, level_id

CASE1 = box(113.353447, 1.218164, 114.340541, 1.369376)
CASE2 = box(114.58558, 0.52828, 114.731194, 0.60956)
SULAWESI = box(121.36, -2.35, 121.44, -2.27)
FOUR = [("S2_G01_M04_T029", 2, "2026-08-13"), ("S3_G01_M04_T029", 2, "2026-09-03"),
        ("S1_G01_M05_T029", 2, "2026-10-03"), ("S2_G01_M05_T029", 2, "2026-10-24")]
ONE = [("S2_G01_M06_T036", 154, "2026-12-21")]
COLLECTION = {ptype: c for c, ptype in tiffplan.SOURCE.values()}


def tiff_cfg(aoi, out, **kw):
    return Config(**dict(aoi=aoi, bps_version="4.5.0", mission_phase="TOMOGRAPHIC", desired_output=out,
                         token="SECRET123", baseline="02", global_coverage=1, tiff_only=True) | kw)


def catalogue_of(items):
    """These level products, and for each RAW_0S its RAW_0M and AUX files."""
    out, days = {}, set()
    for i in items:
        out.setdefault(COLLECTION[i["id"][7:14]], []).append(i)
        p = parse_id(i["id"], drift=True)
        if p["ptype"] == "RAW__0S":
            margin = timedelta(minutes=1)
            a, b = (t.strftime("%Y%m%dT%H%M%S") for t in (p["start"] - margin, p["stop"] + margin))
            raw0m = level_id(p["swath"], "RAW__0M", a, b, p["phase"], p["gc"], p["mc"], p["cycle"], p["track"], None,
                             p["baseline"])
            out["BiomassLevel0"].append(item(raw0m))
            days |= {p["start"].strftime("%Y%m%d"), p["stop"].strftime("%Y%m%d")}
    out["BiomassAux"] = [item(aux_id(t, f"{d}T000000", f"{d}T235959"))
                         for d in sorted(days) for t in ("AUX_ORB___", "AUX_ATT___", "AUX_TEC___")]
    out["BiomassAux"] += [item(aux_id(t, "20260101T000000", "20280101T000000"))
                          for t in ("AUX_INS___", "AUX_PP1___", "AUX_PPS___")]
    return FakeCatalogue(out)


@pytest.fixture(scope="module")
def real():
    """ESA's records of 22 Dec 2026 over the three areas: [id, footprint, direction, datatake, BPS version]."""
    rows = json.loads((Path(__file__).parent / "fixtures" / "stac" / "areas.json").read_text())
    return [item(i, {"type": "Polygon", "coordinates": [ring]}, direction=d, datatake=t, bps=v)
            for i, ring, d, t, v in rows]


def without(items, *words):
    return [i for i in items if not any(w in i["id"] for w in words)]


def shown(plan):
    return [(u["pass"], u["frame"], f"{u['start']:%Y-%m-%d}") for u in plan["units"]]


# --- the seven cases on the real records

@pytest.mark.parametrize("out", ["L1A", "L1B", "L1C"])
@pytest.mark.parametrize("aoi, want", [(CASE1, FOUR), (CASE2, None)])
def test_esas_products_cover_the_area(real, out, aoi, want):
    cat = catalogue_of(real)
    d = decide(tiff_cfg(aoi, out), cat.search)
    assert (d["level"], d["shares"]) == (f"ESA's {out}", [(f"ESA's {out}", d["share"])]) and d["share"] >= .999
    assert shown(d) == (want or ([("S2_G01_M04_T029", 1, "2026-08-13")] if out == "L1C" else ONE))
    direction = "ascending" if want or out == "L1C" else "descending"
    assert len(cat.calls) == 3 and {u["direction"] for u in d["units"]} == {direction}
    if out == "L1C":
        assert all(len(u["dates"]) == 7 and u["dates"][-1]["id"] == u["id"] for u in d["units"])


@pytest.mark.parametrize("out", ["L1A", "L1B"])
@pytest.mark.parametrize("aoi, want", [(CASE2, [("S2_G01_M06_T036", 31, "2026-12-21")]),
                                       (CASE1, [(p, 1, d) for p, _, d in FOUR])])
def test_without_l1a_the_area_is_made_from_l0(real, out, aoi, want):
    for d in (decide(tiff_cfg(aoi, out), catalogue_of(without(real, "SCS__1S", "DGM__1S")).search),
              decide(tiff_cfg(aoi, out, force_l0=True), catalogue_of(real).search)):
        assert d["level"] == "L0" and d["share"] >= .999
        assert shown(d) == want
        assert all(u["dates"][0]["raw0m"] and u["dates"][0]["tec"] for u in d["units"])


def test_l1a_that_covers_part_of_the_area_is_set_aside(real):
    items = [i for i in real if "SCS__1S" not in i["id"] or "S1_SCS" in i["id"]]
    d = decide(tiff_cfg(CASE1, "L1A"), catalogue_of(items).search)
    assert d["level"] == "L0" and d["share"] >= .999
    (esa, part), (l0, full) = d["shares"]
    assert (esa, l0, full) == ("ESA's L1A", "L0", d["share"]) and .1 < part < .9


def test_l1b_steps_back_to_l0_not_to_l1a(real):
    d = decide(tiff_cfg(CASE1, "L1B"), catalogue_of(without(real, "DGM__1S")).search)
    assert [n for n, _ in d["shares"]] == ["ESA's L1B", "L0"] and d["level"] == "L0"


def test_l1c_is_stacked_from_seven_l1a_dates(real):
    d = decide(tiff_cfg(SULAWESI, "L1C"), catalogue_of(real).search)
    assert d["shares"][0] == ("ESA's L1C", 0.0) and d["level"] == "stacks from ESA's L1A" and d["share"] >= .999
    (u,) = d["units"]
    assert (u["pass"], u["frame"], [r["cycle"] for r in u["dates"]]) == ("S1_G01_M06_T013", 309, [1, 2, 3, 4, 5, 6, 7])
    assert len({(r["baseline"], r["version"]) for r in u["dates"]}) == 1


def test_l1c_from_l0(real):
    d = decide(tiff_cfg(SULAWESI, "L1C", force_l0=True), catalogue_of(real).search)
    assert d["level"] == "L0" and all(3 <= len(u["dates"]) <= 7 for u in d["units"]) and d["share"] >= .999


# --- the rules, on simple grounds: an area of one degree, units that cover it from x0 to x1

AOI = box(0, 0, 1, 1)
DAY1 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


def unit(name, day, x0, x1, direction="ascending", acquisition=None, frame=1):
    ground = box(x0, -1, x1, 2)
    return {"pass": name, "frame": frame, "date": day, "start": DAY1 + timedelta(days=day), "direction": direction,
            "acquisition": acquisition or f"{name}{day}", "full": ground, "ground": ground}


def chosen(*units, aoi=AOI):
    return [(u["pass"], u["date"]) for u in choose(list(units), aoi)]


def test_one_pass_that_covers_the_area_wins_over_newer_ones_that_do_not():
    assert chosen(unit("A", 1, -1, 2), unit("A", 4, -1, 2), unit("B", 9, -1, .7), unit("C", 8, .5, 2)) == [("A", 4)]


def test_frames_of_one_acquisition_count_as_one_pass_also_when_the_track_number_changes():
    south, north = (unit(p, 5, -1, 2, acquisition="take 1", frame=f) for p, f in (("A", 309), ("B", 1)))
    south["ground"], north["ground"] = box(-1, -1, 2, .5), box(-1, .5, 2, 2)
    assert chosen(south, north, unit("C", 9, -1, .7), unit("D", 8, .5, 2)) == [("A", 5), ("B", 5)]


def test_passes_are_joined_newest_first_without_those_the_others_make_useless():
    left, middle, right = unit("A", 1, -1, .4), unit("B", 9, .3, .7), unit("C", 5, .6, 2)
    assert chosen(left, middle, right) == [("A", 1), ("C", 5), ("B", 9)]
    assert chosen(left, middle, right, unit("D", 7, .35, .65)) == [("A", 1), ("C", 5), ("B", 9)]  # adds nothing
    for east in (2, .8):  # also when the area is not covered in full
        assert chosen(unit("A", 1, -1, .55), unit("B", 9, .3, .5), unit("C", 5, .5, east)) == [("A", 1), ("C", 5)]


def test_an_older_date_fills_what_the_newest_dates_leave():
    assert chosen(unit("A", 9, -1, .4), unit("A", 2, -1, .55), unit("A", 5, -1, .45), unit("B", 8, .5, 2)) == [
        ("A", 2), ("B", 8)]
    # the one that fills most, not the newest of the older ones: that would take days 5 and 4
    older = unit("A", 5, .35, .5), unit("A", 4, .5, .65), unit("A", 2, .38, .62)
    assert chosen(unit("A", 9, -1, .4), *older, unit("B", 8, .6, 2)) == [("A", 2), ("B", 8), ("A", 9)]


def test_a_product_is_used_from_a_thousandth_of_the_area():
    newest = unit("A", 9, -1, .5)
    for east, used in ((.5008, False), (.5012, True)):
        assert (("B", 5) in chosen(newest, unit("B", 5, .2, east))) == used  # the newest date of another pass
        assert (("A", 5) in chosen(newest, unit("A", 5, .2, east))) == used  # an older date of the same
    west, east = unit("B", 5, -1, .2), unit("C", 4, .2, .5006)  # 0.06% each: neither is used for the sake of the other
    assert chosen(unit("A", 9, .0006, .5), west, east) == [("A", 9)]
    older = unit("A", 5, -1, .2), unit("A", 4, .2, .5006)
    assert chosen(unit("A", 9, .0006, .5), *older) == [("A", 9)]


def test_a_frame_beside_the_area_does_not_make_its_date_the_newest_of_the_pass():
    units = unit("A", 9, 1.05, 2, frame=2), unit("A", 8, -1, .6), unit("B", 1, -1, .7), unit("C", 0, .5, 2)
    assert chosen(*units) == [("C", 0), ("A", 8)]


def test_older_dates_wait_until_the_newest_date_of_every_pass_is_in():
    assert chosen(unit("A", 9, -1, .4), unit("A", 8, -1, .6), unit("B", 5, .4, .9), unit("C", 4, .6, 2)) == [
        ("C", 4), ("B", 5), ("A", 9)]


def test_one_direction_when_it_covers_the_area():
    down = [unit("D", 20, -1, .6, "descending"), unit("E", 19, .5, 2, "descending")]
    up = [unit("A", 1, -1, .6), unit("B", 2, .5, 2)]
    assert chosen(*up, down[0]) == [("A", 1), ("B", 2)]
    assert chosen(*up, *down) == [("E", 19), ("D", 20)]  # both cover it: the newer
    assert chosen(up[0], down[1]) == [("A", 1), ("E", 19)]  # neither does: both
    assert chosen(unit("A", 1, -1, .9), unit("D", 20, .7, .908, "descending")) == [("A", 1)]  # adds less than 1%
    assert chosen(unit("A", 1, -1, .9), unit("D", 20, .7, .912, "descending")) == [("A", 1), ("D", 20)]  # more


def test_nothing_over_the_area():
    assert choose([], AOI) == [] and choose([unit("A", 1, 5, 6)], AOI) == [] and share([], AOI) == 0


# --- the records of a level

def esa(ptype="SCS__1S", cycle=1, frame=5, baseline="02", geometry=box(-1, -1, 2, 2), bps="4.5.0",
        direction="ascending", datatake=None, day=None, swath="S1", **kw):
    t = DAY1 + timedelta(days=3 * (cycle - 1) if day is None else day)
    a, b = (x.strftime("%Y%m%dT%H%M%S") for x in (t, t + timedelta(seconds=21)))
    return item(level_id(swath, ptype, a, b, cycle=cycle, frame=frame, baseline=baseline, **kw), mapping(geometry),
                direction=direction, datatake=datatake or f"take {kw.get('mc')} {cycle}", bps=bps)


def test_a_date_uses_the_chosen_baseline_else_the_highest_then_the_newest_creation():
    made = (("01", "ZZZZZZ"), ("02", "AAAAAA"), ("02", "BBBBBB"), ("03", "AAAAAA"))
    items = [esa(cycle=1, baseline=b, gen=g) for b, g in made]

    def find(items, baseline):
        d = decide(tiff_cfg(AOI, "L1A", baseline=baseline), FakeCatalogue({"BiomassLevel1a": items}).search)
        return [u["id"][-9:] for u in d["units"]]

    assert find(items, "02") == ["02_BBBBBB"] and find(items, "01") == ["01_ZZZZZZ"]
    assert find(items[:3], "05") == ["02_BBBBBB"]


def test_a_tie_breaks_the_same_way_in_any_order_of_the_catalogue():
    items = [esa(day=0), esa(day=0.0001)]  # one date and frame, the same baseline and creation
    cat = FakeCatalogue({"BiomassLevel1a": items})
    ids = [[u["id"] for u in decide(tiff_cfg(AOI, "L1A"), search)["units"]]
           for search in (cat.search, lambda *a, **kw: cat.search(*a, **kw)[::-1])]
    assert ids[0] == ids[1]


def test_esas_footprints_lose_3_km_per_side_measured_at_their_latitude():
    for ptype, out in (("SCS__1S", "L1A"), ("DGM__1S", "L1B")):
        d = decide(tiff_cfg(AOI, out), catalogue_of([esa(ptype, geometry=box(0, -1, 1, 2))]).search)
        assert abs(d["share"] - (1 - 6 / 111.32)) < .001
    d = decide(tiff_cfg(box(0, 60, 1, 61), "L1A"), catalogue_of([esa(geometry=box(0, 59, 1, 62))]).search)
    assert abs(d["share"] - (1 - 6 / (111.32 * math.cos(math.radians(60.5))))) < .001


def test_the_search_stays_inside_the_limits_of_the_catalogue():
    for aoi in (box(179.95, 89.95, 180, 90), box(-180, -90, -179.95, -89.95)):
        cat = FakeCatalogue({})
        decide(tiff_cfg(aoi, "L1A"), cat.search)
        boxes = [c[2] for c in cat.calls if c[2]]
        assert boxes and all(x0 >= -180 and y0 >= -90 and x1 <= 180 and y1 <= 90 for x0, y0, x1, y1 in boxes)


def test_products_of_another_phase_or_coverage_are_not_used():
    cat = catalogue_of([esa(phase="I"), esa(gc=2)])
    assert decide(tiff_cfg(AOI, "L1A"), cat.search)["units"] == []
    assert [u["gc"] for u in decide(tiff_cfg(AOI, "L1A", global_coverage=2), cat.search)["units"]] == [2]


def stack(*items, **kw):
    """The stacks from these L1A items, as ([cycles], baseline, BPS version)."""
    d = decide(tiff_cfg(AOI, "L1C", **kw), FakeCatalogue({"BiomassLevel1a": list(items)}).search)
    assert not d["units"] or d["level"] == "stacks from ESA's L1A"
    return [([r["cycle"] for r in u["dates"]], u["dates"][0]["baseline"], u["dates"][0]["version"]) for u in d["units"]]


def test_a_stack_needs_three_dates_and_takes_the_newest_seven():
    assert stack(*(esa(cycle=c) for c in (1, 2))) == []
    assert stack(*(esa(cycle=c) for c in (1, 2, 3))) == [([1, 2, 3], "02", "4.5.0")]
    assert stack(*(esa(cycle=c) for c in range(1, 9))) == [([2, 3, 4, 5, 6, 7, 8], "02", "4.5.0")]


def test_a_stack_never_mixes_baselines_or_bps_versions():
    old = [esa(cycle=c, baseline="01", bps="4.3.1") for c in range(1, 8)]
    new = [esa(cycle=c) for c in (5, 6, 7)]
    assert stack(*old, *new) == [([5, 6, 7], "02", "4.5.0")]  # the chosen baseline has enough dates
    assert stack(*old, *new, baseline="01") == [([1, 2, 3, 4, 5, 6, 7], "01", "4.3.1")]
    assert stack(*old, *new[:2]) == [([1, 2, 3, 4, 5, 6, 7], "01", "4.3.1")]
    two_bps = [esa(cycle=c, bps="4.4.5" if c < 5 else "4.5.0") for c in range(1, 8)]
    assert stack(*two_bps) == [([1, 2, 3, 4], "02", "4.4.5")]
    unnamed = [esa(cycle=c, bps=None) for c in (1, 2, 3)]  # the catalogue names no version: no crash on the tie
    assert stack(*unnamed, *(esa(cycle=c) for c in (4, 5, 6))) == [([1, 2, 3], "02", "unknown")]


def test_a_date_that_overlaps_the_others_too_little_is_left_out():
    aside = box(.5, -1, 3.5, 2)
    middle = esa(cycle=2, geometry=aside)
    assert stack(esa(cycle=1), middle, esa(cycle=3), esa(cycle=4)) == [([1, 3, 4], "02", "4.5.0")]
    newest = esa(cycle=4, geometry=aside)  # also when it is the newest
    assert stack(*(esa(cycle=c) for c in (1, 2, 3)), newest) == [([1, 2, 3], "02", "4.5.0")]
    others = [esa(cycle=c, geometry=aside) for c in (4, 5, 6)]  # as many on each side: the newest
    assert stack(*(esa(cycle=c) for c in (1, 2, 3)), *others) == [([4, 5, 6], "02", "4.5.0")]
    old = [esa(cycle=c, baseline="01") for c in (1, 2, 3)]  # without it baseline 02 has too few dates: 01 is used
    assert stack(esa(cycle=1), middle, esa(cycle=3), *old) == [([1, 2, 3], "01", "4.5.0")]


def test_dates_without_common_ground_make_no_stack():
    whole, south, north = box(-1, -1, 2, 10), box(-1, -1, 2, .2), box(-1, .8, 2, 10)
    for make, kw in ((esa, {}), (raw, {"force_l0": True})):
        items = [make(cycle=c, geometry=g) for c, g in ((1, south), (2, north), (3, whole))]
        d = decide(tiff_cfg(AOI, "L1C", **kw), catalogue_of(items).search)
        assert d["units"] == [] and d["all"] == []


def drifting(it):
    return it | {"id": it["id"].replace("_C01_", "_CDR_")}


def test_orbit_drift_products_are_single_passes_and_never_stacked():
    drift = [drifting(esa(day=d, datatake=f"drift {d}")) for d in (0, 1, 2)]
    d = decide(tiff_cfg(AOI, "L1A"), FakeCatalogue({"BiomassLevel1a": drift}).search)
    assert [u["pass"] for u in d["units"]] == ["S1_G01_M05_T030_DR20261203"] and d["share"] == 1
    assert stack(*drift) == []


def test_ids_that_are_not_understood_are_listed_and_not_used():
    bad = esa() | {"id": "BIO_S1_SCS__1S_20261201T100000_20261201T100021_T_G01_M05_CXX_T030_F005_02_AAAAAA"}
    d = decide(tiff_cfg(AOI, "L1A"), FakeCatalogue({"BiomassLevel1a": [bad]}).search)
    assert (d["units"], d["dropped_ids"]) == ([], [bad["id"]])
    no_frame = esa(frame=None)
    d = decide(tiff_cfg(AOI, "L1A"), FakeCatalogue({"BiomassLevel1a": [no_frame]}).search)
    assert (d["units"], d["dropped_ids"]) == ([], [no_frame["id"]])


def split_box(west, east):
    """A footprint as the catalogue splits it at the 180th meridian."""
    parts = box(west, -1, 180, 2), box(-180, -1, east, 2)
    return {"type": "MultiPolygon", "coordinates": [mapping(p)["coordinates"] for p in parts]}


def test_esas_l1a_is_known_in_l0_also_across_the_180th_meridian():
    seen = esa(cycle=2) | {"geometry": split_box(179.2, -179.9)}
    cat = catalogue_of([raw() | {"geometry": split_box(179, -179.8)}, seen])
    d = decide(tiff_cfg(box(179.4, 0, 180, 1), "L1A", force_l0=True), cat.search)
    assert d["share"] == 1  # without L1A the far (west) side would be cut 18 km, to 179.16
    cat = catalogue_of([raw(geometry=box(178, -1, 180, 2)), esa(cycle=2) | {"geometry": split_box(179, -179.95)}])
    assert decide(tiff_cfg(box(179.4, 0, 180, 1), "L1A", force_l0=True), cat.search)["share"] == 1


def test_a_footprint_split_at_the_180th_meridian_is_made_whole():
    split = split_box(178, -178)
    for aoi in (box(179.5, 0, 180, 1), box(-180, 0, -179.5, 1)):  # its edge there is not a side of the swath
        for make in (esa, raw):
            it = make() | {"geometry": split}
            assert decide(tiff_cfg(aoi, "L1A", force_l0=make is raw), catalogue_of([it]).search)["share"] == 1


# --- which level

def raw(cycle=1, geometry=box(-1, -1, 2, 2), frame=1, direction="ascending", after=0, **kw):
    t = DAY1 + timedelta(days=3 * (cycle - 1), seconds=after - 40)
    a, b = (x.strftime("%Y%m%dT%H%M%S") for x in (t, t + timedelta(seconds=117)))
    return item(level_id("S1", "RAW__0S", a, b, cycle=cycle, frame=frame, baseline="02", **kw), mapping(geometry),
                direction=direction, datatake=f"take {kw.get('mc')} {cycle}", bps="01.20")


def test_a_level_below_that_gains_no_ground_is_not_used():
    part = box(-1, -1, .9, 2)
    cat = catalogue_of([esa(geometry=part), raw(geometry=part)])
    d = decide(tiff_cfg(AOI, "L1A"), cat.search)
    assert d["level"] == "ESA's L1A" and .85 < d["share"] < .9
    assert d["shares"] == [("ESA's L1A", d["share"]), ("L0", None)]
    assert len(cat.calls) == 9  # L1A over the area, L1A around it, L0 footprints: no pass is looked up
    cat = catalogue_of([esa(geometry=part), raw(geometry=part), drifting(raw(mc=6))])  # no run can use the drift slice
    assert decide(tiff_cfg(AOI, "L1A"), cat.search)["shares"][-1] == ("L0", None) and len(cat.calls) == 9
    # nor does another pass that stays on ground the first one has
    cat = catalogue_of([esa(geometry=part), raw(geometry=part, mc=6)])
    assert decide(tiff_cfg(AOI, "L1A"), cat.search)["shares"][-1] == ("L0", None)


def test_a_level_below_must_add_more_than_a_hundredth_and_cover_more():
    half = esa(geometry=box(-1, -1, .5, 2))  # trusted up to .473
    for east, level in ((.527, "ESA's L1A"), (.533, "L0")):  # L0 of another pass, trusted 5 km less: up to .482, .488
        cat = catalogue_of([half, raw(geometry=box(-1, -1, east, 2), mc=6)])
        assert decide(tiff_cfg(AOI, "L1A"), cat.search)["level"] == level
    d = decide(tiff_cfg(AOI, "L1A"), catalogue_of([half, raw(geometry=box(.8, -1, 2, 2), mc=6)]).search)
    assert d["level"] == "ESA's L1A" and d["shares"][1][1] < d["share"]  # new ground, but less of the area
    l1c = [esa("STA__1S", c, geometry=box(-1, -1, .5, 2)) for c in (1, 2, 3)]
    l1a = [esa(cycle=c, geometry=box(.8, -1, 2, 2), mc=6) for c in (1, 2, 3)]
    assert decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a).search)["level"] == "ESA's L1C"


@pytest.mark.parametrize("out, ptype, west, east", [("L1A", "SCS__1S", .02, .028), ("L1C", "STA__1S", .04, .06)])
def test_a_product_that_only_grazes_the_area_does_not_hide_another_pass_below(out, ptype, west, east):
    aoi, edge = box(0, 0, west, 1), box(-1, -1, east, 2)  # the area inside the edge, hardly any of it trusted
    above = [esa(ptype, c, geometry=edge) for c in (1, 2, 3)]
    below = [esa(cycle=c, mc=6) for c in (1, 2, 3)] if out == "L1C" else [raw(mc=6)]
    d = decide(tiff_cfg(aoi, out), catalogue_of(above + below).search)
    assert 0 < d["shares"][0][1] < .5 and d["level"] == ("stacks from ESA's L1A" if out == "L1C" else "L0")
    assert d["share"] >= .999
    if out == "L1A":  # making the same pass again gives no new ground
        assert decide(tiff_cfg(aoi, out), catalogue_of(above + [raw()]).search)["level"] == "ESA's L1A"


def test_l0_is_looked_at_first_only_when_a_level_above_gives_data():
    cat, alone = catalogue_of([raw()]), catalogue_of([raw()])
    decide(tiff_cfg(AOI, "L1A", force_l0=True), cat.search)
    l0plan.find_passes(AOI, "TOMOGRAPHIC", 1, "02", search=alone.search, tiff=True)
    assert len(cat.calls) == 3 + len(alone.calls)  # ESA's L1A around the area, then find_passes


def test_dates_that_make_no_stack_do_not_hide_the_level_below():
    west, east = box(-1, -1, .5, 2), box(.5, -1, 2, 2)
    l1c = [esa("STA__1S", c, geometry=west) for c in (1, 2, 3)]
    l1c += [esa("STA__1S", c, 6, geometry=east) for c in (1, 2)]

    def l1a(dates):
        frames = (4, box(-1, -1, .6, 2)), (5, box(.4, -1, 2, 2))  # they overlap, so that narrowing leaves no gap
        return [esa(cycle=c, frame=f, geometry=g) for c in range(1, dates + 1) for f, g in frames]

    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a(3)).search)
    assert d["level"] == "stacks from ESA's L1A" and d["share"] >= .999
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a(2) + [raw(c) for c in (1, 2, 3)]).search)
    assert d["level"] == "L0" and d["share"] >= .999


def test_stacks_that_only_look_wider_do_not_replace_esas_l1c():
    ground = box(-.04, -1, 2, 2)  # 4.5 km more than the area: ESA's L1C is trusted 6 km inside it, a stack's L1A 3 km
    cat = catalogue_of([esa(t, c, geometry=ground) for t in ("STA__1S", "SCS__1S") for c in (1, 2, 3)])
    d = decide(tiff_cfg(AOI, "L1C"), cat.search)
    assert d["level"] == "ESA's L1C" and .98 < d["share"] < .99
    assert d["shares"] == [("ESA's L1C", d["share"]), ("stacks from ESA's L1A", 1), ("L0", None)]


@pytest.mark.parametrize("make", [esa, raw])
def test_the_frames_of_a_pass_stay_together_when_their_newest_dates_differ(make):
    south, north = box(-1, -1, 2, .55), box(-1, .45, 2, 2)
    items = [make(cycle=c, frame=5, geometry=south) for c in (1, 2, 3, 4)]
    items += [make(cycle=c, frame=6, geometry=north) for c in (1, 2, 3)]
    for mc, ground in ((6, box(-1, -1, .8, 2)), (7, box(.5, -1, 2, 2))):  # two newer passes: only together
        items += [make(cycle=c, geometry=ground, mc=mc) for c in (5, 6, 7)]
    d = decide(tiff_cfg(AOI, "L1C", force_l0=make is raw), catalogue_of(items).search)
    stacks = [(u["pass"], u["frame"], len(u["dates"])) for u in d["units"]]
    assert stacks == [("S1_G01_M05_T030", 6, 3), ("S1_G01_M05_T030", 5, 4)]


def test_l0_is_used_when_nothing_above_makes_a_stack_though_it_reaches_no_further():
    cat = catalogue_of([esa(cycle=c) for c in (1, 2)] + [raw(c) for c in (1, 2, 3)])
    d = decide(tiff_cfg(AOI, "L1C"), cat.search)
    assert d["level"] == "L0" and d["share"] >= .999
    assert d["shares"] == [("ESA's L1C", 0), ("stacks from ESA's L1A", 0), ("L0", d["share"])]
    # also when a unit above has the area inside its footprint, but only in the margin that is not trusted
    edge = catalogue_of([esa("DGM__1S", geometry=box(-1, -1, .02, 2)), raw(geometry=box(-1, -1, .5, 2))])
    d = decide(tiff_cfg(box(0, 0, .02, 1), "L1B"), edge.search)
    assert d["level"] == "L0" and d["share"] >= .999


def test_two_l0_dates_make_no_stack():
    assert decide(tiff_cfg(AOI, "L1C"), catalogue_of([raw(1), raw(2)]).search)["units"] == []
    assert len(decide(tiff_cfg(AOI, "L1C"), catalogue_of([raw(1), raw(2), raw(3)]).search)["units"]) == 1


def test_a_pass_from_l0_gives_its_newest_seven_dates():
    south, north = box(-1, -1, 2, .55), box(-1, .45, 2, 2)
    items = [raw(c, south, 5) for c in range(1, 8)] + [raw(c, north, 6) for c in range(2, 9)]
    d = decide(tiff_cfg(AOI, "L1C", force_l0=True), catalogue_of(items).search)
    cycles = {u["frame"]: [e["cycle"] for e in u["dates"]] for u in d["units"]}
    assert cycles == {5: [2, 3, 4, 5, 6, 7], 6: [2, 3, 4, 5, 6, 7, 8]}


def test_the_l0_footprint_is_cut_on_the_far_side_where_esa_has_no_l1a():
    slice_ = box(0, -1, 1, 2)
    d = decide(tiff_cfg(AOI, "L1A"), catalogue_of([raw(geometry=slice_)]).search)
    assert abs(d["share"] - (1 - 23 / 111.32)) < .001  # 18 km on the far side, 5 km on the near side
    west = box(0, 0, .1, 1)  # 11 km: far when ascending, near when descending
    assert decide(tiff_cfg(west, "L1A"), catalogue_of([raw(geometry=slice_)]).search)["units"] == []
    down = catalogue_of([raw(geometry=slice_, direction="descending")])
    assert abs(decide(tiff_cfg(west, "L1A"), down.search)["share"] - (1 - 5 / 11.132)) < .001
    # where ESA has L1A of the pass, of any date, its footprint without 3 km on each side counts
    seen = catalogue_of([raw(geometry=slice_), esa(geometry=box(.126, -1, .991, 2), cycle=2)])
    assert abs(decide(tiff_cfg(AOI, "L1A", force_l0=True), seen.search)["share"] - (.865 - 6 / 111.32)) < .001


def test_the_l1a_date_nearest_to_the_l0_date_stands_for_a_frame():
    frames = [esa(cycle=c, geometry=box(x, -1, 1, 2)) for c, x in ((2, .1), (5, .3))]
    for cycle, width in ((1, .9), (6, .7)):
        d = decide(tiff_cfg(AOI, "L1A", force_l0=True), catalogue_of([raw(cycle, box(0, -1, 1, 2)), *frames]).search)
        assert abs(d["share"] - (width - 6 / 111.32)) < .001


def test_a_frame_counts_for_its_own_slice_from_half_of_it():
    aoi = box(.4, 3.2, .6, 3.3)
    for south, share_ in ((3.15, 0), (3.05, 1)):  # 45% and 55% of the frame lie in the slice
        cat = catalogue_of([raw(geometry=box(-1, 0, 2, 3.6)), esa(geometry=box(-1, south, 2, south + 1))])
        assert decide(tiff_cfg(aoi, "L1A", force_l0=True), cat.search)["share"] == share_
    # a partial frame that lies whole in two slices counts for its own only
    slices = [raw(geometry=box(-1, 0, 2, 3.6)), raw(geometry=box(-1, 2.4, 2, 6), frame=2, after=95)]
    partial = esa(frame=5, geometry=box(-1, 2.45, 2, 3.5))
    d = decide(tiff_cfg(box(.4, 2.9, .6, 3.1), "L1A", force_l0=True), catalogue_of([*slices, partial]).search)
    assert [(u["frame"], list(u["frames"])) for u in d["units"]] == [(1, [5])]


def test_only_frames_of_the_same_flight_take_from_the_guess():
    def share_with(**frame):
        cat = catalogue_of([raw(geometry=box(-1, -1, 2, 2)), esa(**frame)])
        d = decide(tiff_cfg(AOI, "L1A", force_l0=True), cat.search)
        return d["share"], [list(u["frames"]) for u in d["units"]]

    assert share_with() == (1, [[5]])
    drift = drifting(esa())  # another orbit, with the slice's own number: neither a frame nor taken from the guess
    d = decide(tiff_cfg(AOI, "L1A", force_l0=True), catalogue_of([raw(geometry=box(-1, -1, 2, 2)), drift]).search)
    assert d["share"] == 1 and [u["frames"] for u in d["units"]] == [{}]
    assert share_with(track=31) == (0, [])  # another track of this flight: not this slice's frame, and no guess there
    for other in ({"swath": "S2"}, {"mc": 6}, {"direction": "descending", "track": 31}):  # another flight
        assert share_with(**other) == (1, [[]])


def test_only_slices_flown_one_after_the_other_are_both_used():
    for after, frames in ((95, [1, 2]), (190, [2])):
        slices = [raw(geometry=box(-1, 0, 2, 3.6)), raw(geometry=box(-1, 2.4, 2, 6), frame=2, after=after)]
        d = decide(tiff_cfg(box(.4, 2.7, .6, 2.9), "L1A"), catalogue_of(slices).search)
        assert [u["frame"] for u in d["units"]] == frames


@pytest.mark.parametrize("out, dates", [("L1A", (1,)), ("L1C", (1, 2, 3))])
@pytest.mark.parametrize("first, second, track, numbers", [(1, 2, 30, (4, 5, 6, 7)), (62, 1, 31, (309, 310, 1, 2))])
def test_each_frame_comes_from_the_slice_that_holds_it(out, dates, first, second, track, numbers):
    # two slices that overlap, within a track or where it changes, and frames of one degree: the first slice makes
    # those up to 3 degrees, the second the others
    parts = (first, 30, 0, 3.6, 0), (second, track, 2.4, 6, 95)
    slices = [raw(c, box(-1, y0, 2, y1), frame, after=after, track=t)
              for c in dates for frame, t, y0, y1, after in parts]
    frames = [esa(cycle=c, frame=n, geometry=box(-1, y, 2, y + 1), track=30 if y < 3 else track)
              for c in dates for y, n in enumerate(numbers, 1)]

    def used(items, y):
        d = decide(tiff_cfg(box(.4, y, .6, y + .2), out, force_l0=True), catalogue_of(items).search)
        return [u["frame"] for u in d["units"]], [sorted(u["frames"]) for u in d["units"]]

    # ESA's L1A shows which (frames further than half a degree from the area are not searched for)
    assert used(slices + frames, 2.7) == ([first], [[numbers[1]]])
    assert used(slices + frames, 3.1) == ([second], [[numbers[2]]])
    # frames that overlap, as real ones do: ground that both slices show needs no second one
    overlapping = [esa(cycle=c, frame=n, geometry=box(-1, y, 2, y + 1.25), track=30 if y < 3 else track)
                   for c in dates for y, n in enumerate(numbers, 1)]
    assert used(slices + overlapping, 3.02)[0] == [second]
    # it does not: both where both may, the older one first
    assert [used(slices, y)[0] for y in (2.7, 3.1, 1)] == [[first, second], [first, second], [first]]


def test_the_newest_l0_date_needs_its_aux_files():
    cat = catalogue_of([raw(1), raw(2)])
    late = (DAY1 + timedelta(days=3)).strftime("%Y%m%d")
    cat.items["BiomassAux"] = [i for i in cat.items["BiomassAux"] if f"AUX_TEC____{late}" not in i["id"]]
    d = decide(tiff_cfg(AOI, "L1A"), cat.search)
    assert [u["date"] for u in d["units"]] == [1]
    assert d["found"]["left_out"] == [{"pass": "S1_G01_M05_T030", "l0_frame": 1, "cycle": 2, "reason": "no AUX_TEC"}]


def test_nothing_anywhere():
    d = decide(tiff_cfg(AOI, "L1C"), FakeCatalogue({}).search)
    assert d["units"] == [] and d["share"] == 0
