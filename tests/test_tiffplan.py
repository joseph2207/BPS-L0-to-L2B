import json
import math
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pytest import approx
from shapely import wkt
from shapely.geometry import MultiPolygon, box, mapping, shape
from shapely.ops import unary_union

from bpsrun import l0plan, l1cplan, plan as P, tiffplan
from bpsrun.catalogue import parse_id
from bpsrun.config import Config
from bpsrun.plan import PlanError
from bpsrun.tiffplan import choose, decide, grid, needs_bps, share
from bpsrun.versions import tag_for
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
    # for L1C, L1A is looked at too, to tell which newer images it has
    assert len(cat.calls) == (6 if out == "L1C" else 3) and {u["direction"] for u in d["units"]} == {direction}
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


def levels(d):
    return sorted((u["level"], u["pass"], u["frame"]) for u in d["units"])


def test_l0_fills_what_esas_l1a_leaves(real):
    items = [i for i in real if "SCS__1S" not in i["id"] or "S1_SCS" in i["id"]]
    d = decide(tiff_cfg(CASE1, "L1A"), catalogue_of(items).search)
    assert d["level"] == "ESA's L1A and L0" and d["share"] >= .999
    (esa, part), (l0, full) = d["shares"]
    assert (esa, l0, full) == ("ESA's L1A", "L0", d["share"]) and .1 < part < .9
    assert levels(d) == [("ESA's L1A", "S1_G01_M05_T029", 2), ("ESA's L1A", "S1_G01_M06_T036", 154),
                         ("L0", "S2_G01_M05_T029", 1), ("L0", "S3_G01_M04_T029", 1)]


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
    # the older one covers all the ground of the newest, which stays on top
    assert chosen(unit("A", 9, -1, .4), unit("A", 2, -1, .55), unit("A", 5, -1, .45), unit("B", 8, .5, 2)) == [
        ("A", 2), ("B", 8), ("A", 9)]
    # the one that fills most, not the newest of the older ones: that would take days 5 and 4
    older = unit("A", 5, .35, .5), unit("A", 4, .5, .65), unit("A", 2, .38, .62)
    assert chosen(unit("A", 9, -1, .4), *older, unit("B", 8, .6, 2)) == [("A", 2), ("B", 8), ("A", 9)]
    # and it is dropped when newer ones, taken for the rest, cover its ground too
    older = *older[:2], unit("A", 2, .42, .58)
    assert chosen(unit("A", 9, -1, .4), *older, unit("B", 8, .6, 2)) == [("A", 4), ("A", 5), ("B", 8), ("A", 9)]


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


def test_one_pass_alone_gives_way_to_an_image_more_than_60_days_newer():
    old = unit("A", 1, -1, 2)
    assert chosen(old, unit("B", 61, .5, 2)) == [("A", 1)]
    assert chosen(old, unit("B", 62, .5, 2)) == [("A", 1), ("B", 62)]
    assert chosen(old, unit("B", 62, .991, 2)) == [("A", 1)]  # on less than 1% of the area
    assert chosen(old, unit("B", 62, .989, 2)) == [("A", 1), ("B", 62)]
    # an older pass alone, too, when the newest one alone is no longer newer than all: the newest that covers it counts
    assert chosen(old, unit("C", 50, -1, 2), unit("B", 62, .5, 2)) == [("C", 50)]


def test_one_direction_gives_way_to_an_image_more_than_180_days_newer():
    up = unit("A", 1, -1, .6), unit("B", 2, .5, 2)
    assert chosen(*up, unit("D", 181, -1, .6, "descending")) == [("A", 1), ("B", 2)]
    assert chosen(*up, unit("D", 182, -1, .6, "descending")) == [("B", 2), ("D", 182)]
    assert chosen(*up, unit("D", 182, -1, .009, "descending")) == [("A", 1), ("B", 2)]  # on less than 1% of the area
    # the other direction covers it alone, but has a much older image itself
    down = unit("D", 182, -1, .6, "descending"), unit("E", 1, .4, 2, "descending")
    assert chosen(*up, *down) == [("E", 1), ("D", 182)]


def test_an_earlier_date_is_added_where_the_others_are_much_older():
    newest, old = unit("A", 100, -1, .4), unit("B", 1, .3, 2)
    assert chosen(newest, unit("A", 61, -1, .7), old) == [("B", 1), ("A", 100)]
    assert chosen(newest, unit("A", 62, -1, .7), old) == [("B", 1), ("A", 62), ("A", 100)]
    assert chosen(newest, unit("A", 62, -1, .409), old) == [("B", 1), ("A", 100)]  # on less than 1% of the area


def test_a_product_that_the_others_cover_stays_where_they_are_much_older():
    west, east = unit("A", 1, -1, .55), unit("C", 5, .5, 2)
    assert chosen(west, unit("B", 61, .3, .5), east) == [("A", 1), ("C", 5)]
    assert chosen(west, unit("B", 62, .3, .5), east) == [("A", 1), ("C", 5), ("B", 62)]


def test_no_old_image_stays_on_top_where_a_much_newer_one_could_show():
    p, q, r = unit("P", 1, -1, 2), unit("Q", 60, .5, 2), unit("R", 119, .5, 2)
    assert chosen(p, q, r, unit("R", 122, -1, .3)) != [("P", 1), ("R", 122)]  # .5 to 1 shows day 1


def test_a_much_newer_stack_stays_inside_an_older_one_of_its_pass():
    # stacks of one pass: one acquisition, and no date number that tells which is older
    old, new = (unit("A", day, *x, acquisition="take", frame=day) | {"date": 0} for day, x in ((1, (-1, 2)),
                                                                                         (70, (.3, .5))))
    assert [u["frame"] for u in choose([old, new], AOI)] == [1, 70]


def test_a_very_large_area_counts_ground_from_50_and_500_km2():
    km2 = 111.32**2
    assert tiffplan.least(AOI, tiffplan.ADDS) == approx(.001) and tiffplan.least(AOI, tiffplan.GAIN) == approx(.01)
    big = box(0, -5, 10, 5)
    assert [tiffplan.least(big, x) * km2 for x in (tiffplan.ADDS, tiffplan.GAIN)] == approx([50, 500])


def test_less_than_1_percent_newer_does_not_bring_in_other_passes():
    covering, speck = unit("A", 1, -1, 2), unit("B", 62, .995, 2)
    assert chosen(covering, speck, unit("C", 50, .2, .6)) == [("A", 1)]


def test_a_direction_is_not_dropped_for_less_than_1_percent_that_is_newer():
    up = unit("A", 1, -1, .6), unit("B", 30, .5, 2)
    down = [unit(p, 15, *x, "descending") for p, x in (("E", (-1, .6)), ("F", (.5, 2)))]
    down.append(unit("D", 190, -1, .005, "descending"))
    assert chosen(*up, *down) == [("A", 1), ("B", 30)]


def test_newer_slivers_of_its_own_direction_do_not_end_one_direction():
    up = unit("A", 1, -1, .6), unit("B", 2, .5, 2), unit("C", 190, .1, .109), unit("E", 190, .3, .309)
    assert {p for p, _ in chosen(*up, unit("D", 100, -1, .5, "descending"))} >= {"A", "B"}


def test_images_of_no_known_direction_are_used_however_little_they_show():
    assert chosen(unit("A", 1, -1, .005, "unknown")) == [("A", 1)]


def test_nothing_over_the_area():
    assert choose([], AOI) == [] and choose([unit("A", 1, 5, 6)], AOI) == [] and share([], AOI) == 0


# --- the records of a level

def esa(ptype="SCS__1S", cycle=1, frame=5, baseline="02", geometry=box(-1, -1, 2, 2), bps="4.5.0",
        direction="ascending", datatake=None, day=None, swath="S1", seconds=21, **kw):
    t = DAY1 + timedelta(days=3 * (cycle - 1) if day is None else day)
    a, b = (x.strftime("%Y%m%dT%H%M%S") for x in (t, t + timedelta(seconds=seconds)))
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
    unnamed = [esa(cycle=c, bps=None) for c in (1, 2, 3)]  # the catalogue names no version: no crash on the tie
    assert stack(*unnamed, *(esa(cycle=c, gen="BBBBBB") for c in (1, 2, 3))) == [([1, 2, 3], "02", "unknown")]


def test_a_stack_is_made_of_the_set_with_the_newest_date():
    def dates(last):
        return [esa(cycle=c, bps="4.4.5" if c <= last else "4.5.0") for c in range(1, 8)]
    assert stack(*dates(4)) == [([5, 6, 7], "02", "4.5.0")]
    assert stack(*dates(5)) == [([1, 2, 3, 4, 5], "02", "4.4.5")]  # two dates make no stack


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


def test_a_level_below_must_add_more_than_a_hundredth():
    half = esa(geometry=box(-1, -1, .5, 2))  # trusted up to .473
    for east, level in ((.527, "ESA's L1A"), (.533, "L0")):  # L0 of another pass, trusted 5 km less: up to .482, .488
        cat = catalogue_of([half, raw(geometry=box(-1, -1, east, 2), mc=6)])
        assert decide(tiff_cfg(AOI, "L1A"), cat.search)["level"] == level
    d = decide(tiff_cfg(AOI, "L1A"), catalogue_of([half, raw(geometry=box(.8, -1, 2, 2), mc=6)]).search)
    assert d["level"] == "ESA's L1A and L0" and d["shares"][0][1] < .5 < d["shares"][1][1]  # new ground elsewhere
    l1c = [esa("STA__1S", c, geometry=box(-1, -1, .5, 2)) for c in (1, 2, 3)]
    l1a = [esa(cycle=c, geometry=box(.8, -1, 2, 2), mc=6) for c in (1, 2, 3)]
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a).search)
    assert d["level"] == "ESA's L1C and stacks from ESA's L1A"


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
    west, east = (4, box(-1, -1, .6, 2)), (5, box(.4, -1, 2, 2))  # they overlap, so that narrowing leaves no gap
    l1c = [esa("STA__1S", c, f, geometry=g) for (f, g), n in ((west, 3), (east, 2)) for c in range(1, n + 1)]

    def l1a(dates):
        return [esa(cycle=c, frame=f, geometry=g) for c in range(1, dates + 1) for f, g in (west, east)]

    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a(3)).search)
    assert levels(d) == [("ESA's L1C", "S1_G01_M05_T030", 4), ("stacks from ESA's L1A", "S1_G01_M05_T030", 5)]
    assert d["share"] >= .999
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a(2) + [raw(c) for c in (1, 2, 3)]).search)
    assert levels(d) == [("ESA's L1C", "S1_G01_M05_T030", 4), ("L0", "S1_G01_M05_T030", 1)] and d["share"] >= .999


def test_stacks_that_only_look_wider_do_not_replace_esas_l1c():
    ground = box(-.04, -1, 2, 2)  # 4.5 km more than the area: ESA's L1C is trusted 6 km inside it, a stack's L1A 3 km
    cat = catalogue_of([esa(t, c, geometry=ground) for t in ("STA__1S", "SCS__1S") for c in (1, 2, 3)])
    d = decide(tiff_cfg(AOI, "L1C"), cat.search)
    assert d["level"] == "ESA's L1C" and .98 < d["share"] < .99
    assert d["shares"] == [("ESA's L1C", d["share"]), ("stacks from ESA's L1A", d["share"]), ("L0", None)]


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


def test_a_frame_counts_for_its_own_slice_from_a_third_of_it():
    aoi = box(.4, 3.35, .6, 3.45)
    for south, share_ in ((3.3, 0), (3.23, 1)):  # 30% and 37% of the frame lie in the slice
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


def test_a_slice_beside_is_not_made_where_esas_product_shows_all_it_has():
    items = [raw(geometry=box(-1, 0, 2, 3.6)), raw(geometry=box(-1, 2.4, 2, 6), frame=2, after=95)]
    d = decide(tiff_cfg(box(.4, .5, .6, 5), "L1A"),
               catalogue_of([*items, esa(frame=9, mc=6, geometry=box(-1, 2.3, 2, 6))]).search)
    assert levels(d) == [("ESA's L1A", "S1_G01_M06_T030", 9), ("L0", "S1_G01_M05_T030", 1)] and d["share"] >= .999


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

    def used(items, y, top=None):
        d = decide(tiff_cfg(box(.4, y, .6, top or y + .2), out, force_l0=True), catalogue_of(items).search)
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
    assert used(slices, 2.2, 3.5)[0] == [first, second]  # the first covers it alone: the later one is added too


def test_a_stack_from_l0_has_the_frames_and_the_guess_of_its_newest_date():
    items = [raw(c, box(-1, -2, 2 + c / 10, 3)) for c in (1, 2, 3)]
    items += [esa(cycle=c, geometry=box(-1, -1, 1 + c / 10, 2)) for c in (1, 2, 3)]
    (u,) = decide(tiff_cfg(AOI, "L1C", force_l0=True), catalogue_of(items).search)["units"]
    assert u["frames"][5].bounds[2] == pytest.approx(1.3)
    assert u["guess"].bounds[2] == pytest.approx(2.3 - 5 / 111.32, abs=.001)  # 5 km off the near side


def halves(ptype, frames, cycles=(1, 2, 3)):
    """These frames of a pass on these dates: 5 is the south of the area, 6 the north, 7 lies beyond it."""
    ground = {5: box(-1, -1, 2, .6), 6: box(-1, .4, 2, 2), 7: box(-1, 1.9, 2, 3)}
    return [esa(ptype, c, frame=f, geometry=ground[f]) for f in frames for c in cycles]


def test_bps_stacks_only_the_frames_that_esa_lacks():
    items = halves("STA__1S", [5]) + halves("SCS__1S", [5, 6, 7])
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(items).search)
    assert levels(d) == [("ESA's L1C", "S1_G01_M05_T030", 5), ("stacks from ESA's L1A", "S1_G01_M05_T030", 6)]
    assert [n for n, _ in d["shares"]] == ["ESA's L1C", "stacks from ESA's L1A"] and d["share"] >= .999


def test_force_l0_makes_everything():
    items = halves("SCS__1S", [5]) + [raw(3)]
    d = decide(tiff_cfg(AOI, "L1A", force_l0=True), catalogue_of(items).search)
    assert d["level"] == "L0" and [u["skip"] for u in d["units"]] == [set()]


def test_a_level_above_that_covers_the_area_ends_the_search(real):
    cat = catalogue_of(real)
    decide(tiff_cfg(SULAWESI, "L1C"), cat.search)
    assert not [c for c in cat.calls if c[0] == "BiomassLevel0"]


def test_an_older_l1c_keeps_a_newer_stack_away():
    items = [esa("STA__1S", c) for c in (1, 2, 3)] + [esa(cycle=c) for c in (30, 31, 32)]
    cat = catalogue_of(items + [raw(c) for c in (30, 31, 32)])
    d = decide(tiff_cfg(AOI, "L1C"), cat.search)
    assert levels(d) == [("ESA's L1C", "S1_G01_M05_T030", 5)] and d["found"] is None
    assert not [c for c in cat.calls if c[0] == "BiomassLevel0"]
    assert [r["cycle"] for r in d["records"]] == [30, 31, 32]  # for L1C, ESA's L1A is read all the same
    assert [r["cycle"] for r in decide(tiff_cfg(AOI, "L1C", force_l0=True), cat.search)["records"]] == [30, 31, 32]


@pytest.mark.parametrize("force", [False, True])
def test_each_level_is_named_while_it_is_searched(caplog, force):
    items = [esa(t, c, geometry=box(-1, -1, .5, 2)) for t in ("STA__1S", "SCS__1S") for c in (1, 2, 3)]
    with caplog.at_level("INFO", "bpsrun.tiffplan"):
        decide(tiff_cfg(AOI, "L1C", force_l0=force), catalogue_of(items + [raw(mc=6)]).search)
    want = ["L0", "L1A"] if force else ["L1C", "L1A", "L0"]
    assert [m for m in caplog.messages if m.startswith("Searching")] == [
        f"Searching the catalogue for {x} products over the area" for x in want]


def test_data_of_the_other_phase_is_told_also_when_only_l0_has_it():
    for force in (False, True):
        d = decide(tiff_cfg(AOI, "L1A", force_l0=force), catalogue_of([raw(phase="I")]).search)
        assert d["units"] == [] and d["other"] == {"I"}
    # and of ESA's products over the area, not of those beside it
    for x, other in ((-1, {"I"}), (1.05, set())):  # 1.05: still inside the box of the search
        items = [esa("STA__1S", phase="I", geometry=box(x, -1, x + 3, 2))]
        d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(items).search)
        assert d["other"] == other


def test_a_stack_is_not_made_where_esas_l1c_of_the_pass_is():
    def made(items):
        return levels(decide(tiff_cfg(AOI, "L1C"), catalogue_of(items).search))

    def dates(t, frame, ground, **kw):
        return [esa(t, c, frame=frame, geometry=ground, **kw) for c in (1, 2, 3)]

    esas, pid = dates("STA__1S", 5, box(-1, -1, .55, 2)), "S1_G01_M05_T030"
    # inside the footprint of ESA's frame 5, which is trusted 6 km inside it: frame 6 of the same pass brings nothing
    assert made(esas + dates("SCS__1S", 6, box(.4, -1, .55, 2))) == [("ESA's L1C", pid, 5)]
    assert len(made(esas + dates("SCS__1S", 6, box(.4, -1, .55, 2), mc=6))) == 2
    # nor is ESA's frame made again, also where its L1A reaches further
    assert made(esas + dates("SCS__1S", 5, box(-1, -1, .9, 2))) == [("ESA's L1C", pid, 5)]


def test_a_level_that_brings_little_is_used_only_when_nothing_is_above():
    edge = box(-1, -1, .032, 2)  # trusted up to .005: half a hundredth of the area
    assert levels(decide(tiff_cfg(AOI, "L1A"), catalogue_of([esa(geometry=edge)]).search))
    l1c = [esa("STA__1S", c, geometry=box(-1, -1, .5, 2)) for c in (1, 2, 3)]  # up to .446
    l1a = [esa(cycle=c, geometry=box(.2, -1, .478, 2), mc=6) for c in (1, 2, 3)]  # up to .451
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(l1c + l1a).search)
    assert d["level"] == "ESA's L1C" and d["shares"][1][1] == d["shares"][0][1] and len(d["all"]) == 1


def test_the_outline_of_raw_data_loses_3_seconds_at_each_end():
    cat = catalogue_of([raw(geometry=box(-1, 0, 2, 3.9))])  # 117 s: 3 s are .1 degrees
    for aoi in (box(.4, 0, .6, 1), box(.4, 2.9, .6, 3.9)):
        assert decide(tiff_cfg(aoi, "L1A"), cat.search)["share"] == approx(.9, abs=.001)


def test_the_outline_loses_3_seconds_at_the_180th_meridian_too():
    def ends(fp):
        u = {"swath": "S1", "mc": 5, "track": 30, "frame": 1, "date": 1, "direction": "ascending", "start": DAY1,
             "stop": DAY1 + timedelta(seconds=117), "full": tiffplan._whole(fp)}
        return tiffplan._l0_ground(u, [])["guess"].bounds[1::2]
    assert ends(MultiPolygon([box(179, 0, 180, 6), box(-180, 0, -178, 6)])) == approx(ends(box(9, 0, 12, 6)))


def slice_frames(*five, south=box(-1, -1, 2, .6)):
    """ESA's L1A of date 1: frames 5 (south) and 4 (north) of the slice that raw() makes, and five."""
    return [esa(cycle=1, frame=f, geometry=g) for f, g in ((5, south), (4, box(-1, .4, 2, 2)), *five)]


def l0_skips(out, items, **kw):
    d = decide(tiff_cfg(AOI, out, **kw), catalogue_of(items).search)
    return [u["skip"] for u in d["units"] if u["level"] == "L0"]


def test_an_l0_slice_skips_the_frames_that_esa_has_of_its_date():
    # ESA's L1B of date 3 is smaller than what BPS would make of that frame
    items = [esa("DGM__1S", 3, geometry=box(-1, -1, 2, .5))] + slice_frames()
    assert l0_skips("L1B", items + [raw(3)]) == [{5}]
    assert l0_skips("L1B", items + [raw(4)]) == [set()]


def test_an_l0_stack_skips_the_frames_that_esa_has_a_stack_of():
    items = [esa("STA__1S", c, geometry=box(-1, -1, 2, .5)) for c in (1, 2, 3)] + slice_frames()
    assert l0_skips("L1C", items + [raw(c) for c in (1, 2, 3)]) == [{5}]


def only_in_the_margin(east, l1a=(1, 2, 3)):
    """ESA's L1C of frame 5 shows nothing of the area, another pass shows its east; ESA's L1A of frame 5 reaches to
    .4 and the raw data to east."""
    items = [esa("STA__1S", c, geometry=box(-1, -1, .05, 2)) for c in (1, 2, 3)]
    items += [esa("STA__1S", c, mc=6, geometry=box(.5, -1, 2, 2)) for c in (1, 2, 3)]
    items += [esa(cycle=c, geometry=box(-1, -1, .4, 2)) for c in l1a]
    return decide(tiff_cfg(AOI, "L1C"), catalogue_of(items + [raw(c, box(-1, -1, east, 2)) for c in (1, 2, 3)]).search)


def test_a_frame_that_esa_has_is_not_made_again_though_its_product_did_not_join():
    d = only_in_the_margin(east=.58)
    assert levels(d) == [("ESA's L1C", "S1_G01_M06_T030", 5), ("L0", "S1_G01_M05_T030", 1)]
    assert [u["skip"] for u in d["units"] if u["level"] == "L0"] == [{5}]
    d = only_in_the_margin(east=.4)  # nothing but that frame: no pass is looked up
    assert d["shares"][1:] == [("stacks from ESA's L1A", d["share"]), ("L0", None)]
    # also where two L1A dates make no stack, so that only ESA's L1C tells that the frame is there
    assert only_in_the_margin(east=.4, l1a=(1, 2))["shares"][-1] == ("L0", None)
    d = only_in_the_margin(east=.58, l1a=(1, 2))
    assert [u["skip"] for u in d["units"] if u["level"] == "L0"] == [{5}]


def test_a_stack_that_esas_l1c_keeps_from_being_made_hides_no_ground_from_l0():
    items = [esa("STA__1S", c, geometry=box(-1, -1, .5, 2)) for c in (1, 2, 3)] + [esa(cycle=c) for c in (1, 2, 3)]
    d = decide(tiff_cfg(AOI, "L1C"), catalogue_of(items + [raw(c, mc=7) for c in (1, 2, 3)]).search)
    assert levels(d) == [("L0", "S1_G01_M07_T030", 1)] and d["share"] >= .999


def test_an_l0_slice_skips_the_frames_that_bring_no_ground():
    # ESA's L1B of another flight has the south
    other = esa("DGM__1S", frame=9, mc=6, geometry=box(-1, -1, 2, .6))
    assert l0_skips("L1B", [other, raw(3), *slice_frames(south=box(-1, -1, 2, .55))]) == [{5}]


def test_a_frame_that_one_date_holds_only_as_a_sliver_is_made():
    south = box(-1, -1, 2, .6)
    frames = [esa(cycle=c, geometry=box(-1, -1, .0275, .6) if c == 1 else south) for c in (1, 2, 3)]
    assert l0_skips("L1C", frames + [raw(c) for c in (1, 2, 3)], force_l0=True) == [set()]


def test_a_frame_beside_the_area_is_not_one_to_skip():
    items = [raw(geometry=box(-1, -1, 2, 3))] + slice_frames((3, box(-1, 1.2, 2, 2.2)))
    assert l0_skips("L1A", items, force_l0=True) == [set()]


def test_a_stack_from_l0_without_common_ground_is_not_added_beside_another():
    south = [raw(c, box(-1, 0, 2, 3.6)) for c in (1, 2, 3)]
    north = [raw(c, box(-1, y0, 2, y1), 2, after=95) for c, y0, y1 in ((1, 2.4, 3), (2, 3.3, 6), (3, 2.4, 6))]
    d = decide(tiff_cfg(box(.4, 2.7, .6, 3.4), "L1C"), catalogue_of(south + north).search)
    assert [u["frame"] for u in d["units"]] == [1]


def l1c_of(items):
    return decide(tiff_cfg(AOI, "L1C"), catalogue_of(items).search)


def test_a_frame_that_esa_has_is_not_stacked_again_where_esas_shows_too_little():
    west, rest = box(-1, -1, 5 / 111.32, 2), box(5 / 111.32, -1, 2, 2)  # 5 km of the area, and the rest of it
    items = [esa(t, c, geometry=west) for t in ("STA__1S", "SCS__1S") for c in (1, 2, 3)]
    items += [esa("STA__1S", c, 9, mc=6, geometry=rest) for c in (1, 2, 3)]
    assert levels(l1c_of(items)) == [("ESA's L1C", "S1_G01_M06_T030", 9)]


def test_l0_must_add_a_hundredth_to_what_the_stacks_could_give():
    items = [esa("STA__1S", c, geometry=box(-1, -1, .9 + 6 / 111.32, 2)) for c in (1, 2, 3)]  # shows .900
    items += [esa(cycle=c, mc=6, geometry=box(-1, -1, .909 + 3 / 111.32, 2)) for c in (1, 2, 3)]  # .909: not added
    items += [raw(c, box(-1, -1, .914 + 5 / 111.32, 2), mc=7) for c in (1, 2, 3)]  # .914
    assert l1c_of(items)["level"] == "ESA's L1C"


def test_a_newest_date_that_is_cut_short_hides_no_frame_that_esa_has():
    south, north = box(-1, -1, 2, .6), box(-1, .4, 2, 2)
    items = [esa("STA__1S", c, geometry=south) for c in (1, 2, 3)] + [esa(geometry=south), esa(frame=4, geometry=north)]
    d = l1c_of(items + [raw(c) for c in (1, 2, 3)] + [raw(4, box(-1, .35, 2, 2))])
    assert levels(d) == [("ESA's L1C", "S1_G01_M05_T030", 5), ("L0", "S1_G01_M05_T030", 1)]
    assert [u["skip"] for u in d["units"] if u["level"] == "L0"] == [{5}]


def test_the_share_after_l0_counts_the_slice_that_is_used_beside():
    slices = [raw(geometry=box(-1, 0, 2, 3.6)), raw(geometry=box(-1, 2.4, 2, 6), frame=2, after=95)]
    d = decide(tiff_cfg(box(.4, 1, .6, 3.5081), "L1A"), catalogue_of(slices).search)  # the first ends at 3.5077
    assert [u["frame"] for u in d["units"]] == [1, 2] and d["shares"] == [("ESA's L1A", 0), ("L0", d["share"])]
    assert d["share"] == 1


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


# --- the plan

def unsized(items):
    """The records without their sizes, so that those of l0plan.SIZE_GB count."""
    return [i | {"assets": {"product": {"href": i["assets"]["product"]["href"]}}} for i in items]


def plan_of(items, aoi, out, **kw):
    return P.build_plan(tiff_cfg(aoi, out, **kw), catalogue_of(items).search)


def test_the_plan_keeps_what_esas_products_alone_would_show():
    nearly = box(-1, -1, .97 + 3 / 111.32, 2)  # ESA's L1A shows 97% of the area, a newer L0 pass all of it
    items = [esa(geometry=nearly), raw(31, mc=6)]
    t = plan_of(items, AOI, "L1A")["tiff"]
    assert [(u["level"], u["product"]) for u in t["units"]] == [("L0", None)]
    assert [(u["level"], u["product"]["id"]) for u in t["spare"]] == [("ESA's L1A", items[0]["id"])]
    for p in (plan_of(items[:1], AOI, "L1A"), plan_of(items, AOI, "L1A", force_l0=True)):
        assert p["tiff"]["spare"] == []
    # L1C: only ESA's own stack, not what BPS stacks from a newer one of ESA's L1A
    items = [esa("STA__1S", c, geometry=nearly) for c in (1, 2, 3)]
    items += [esa(cycle=c, swath="S2", mc=6) for c in (31, 32, 33)]
    t = plan_of(items, AOI, "L1C")["tiff"]
    assert "stacks from ESA's L1A" in [u["level"] for u in t["units"]]
    assert [u["level"] for u in t["spare"]] == ["ESA's L1C"]


def test_the_plan_of_esas_stacks_and_bpss():
    p = plan_of(halves("STA__1S", [5]) + halves("SCS__1S", [5, 6, 7]), AOI, "L1C")
    assert list(p["l1a"]) == list(p["starts"]) == ["S1_G01_M05_T030_F006"] and p["passes"] == {}
    assert [(u["level"], u["frame"], bool(u["product"])) for u in p["tiff"]["units"]] == [
        ("ESA's L1C", 5, True), ("stacks from ESA's L1A", 6, False)]
    assert set(p["aux_candidates"]) == {"AUX_PPS___"}


@pytest.mark.parametrize("out, skip, runs", [("L1A", [5], 2), ("L1B", [5], 1), ("L1C", {"5": "ESA's L1C"}, 1)])
def test_an_l0_slice_makes_only_the_frames_that_esa_lacks(out, skip, runs):
    cycles = (1, 2, 3) if out == "L1C" else (3,)
    items = halves(tiffplan.SOURCE[out][1], [5], cycles) + [raw(c) for c in cycles]
    if out != "L1A":  # which frames the slice holds is known from ESA's L1A of another date
        items += slice_frames()
    p = plan_of(items, AOI, out)
    ps = p["passes"]["S1_G01_M05_T030"]
    assert sorted((u["level"], u["frame"]) for u in p["tiff"]["units"]) == [(f"ESA's {out}", 5), ("L0", 1)]
    assert (ps["skip"] if out == "L1C" else [e["skip"] for e in ps["cycles"]]) == (skip if out == "L1C" else [skip])
    assert [e["est_runs"] for e in ps["cycles"]] == [runs] * len(cycles)
    assert set(p["aux_candidates"]) == {"AUX_INS___", "AUX_PP1___"} | ({"AUX_PPS___"} if out == "L1C" else set())
    if out == "L1C":
        assert list(p["starts"]) == ["S1_G01_M05_T030_F004"] and p["l1a"] == {}
        assert not [e for e in ps["cycles"] if "skip" in e]


def test_a_skipped_frame_is_not_said_to_be_covered_by_a_product_that_is_not_used():
    south = box(-1, -1, 2, .6)
    items = [esa("STA__1S", c, geometry=south) for c in (1, 2, 3)]
    # much newer and over all of frame 5: it shows there, and frame 5 of ESA is not used
    items += [esa("STA__1S", c, 9, mc=6, day=99 + c, geometry=box(-1, -1, 2, .65)) for c in (1, 2, 3)]
    p = plan_of(items + slice_frames() + [raw(c) for c in (1, 2, 3)], AOI, "L1C")
    assert [u["frame"] for u in p["tiff"]["units"] if u["product"]] == [9]
    assert p["passes"]["S1_G01_M05_T030"]["skip"] == {"5": None}


def test_a_frame_that_reaches_the_area_only_on_another_date_is_not_made():
    # run_pass makes a frame that reaches the area on any date of the pass
    beside, touches = box(-1, -1, 2, -.01), box(-1, -1, 2, .01)
    items = [esa("DGM__1S", 3, geometry=beside), esa(cycle=3, geometry=beside), esa(cycle=1, geometry=touches),
             esa(cycle=1, frame=4, geometry=box(-1, -.1, 2, 2)), raw(3)]
    items.append(esa(cycle=1, frame=9))  # of the next slice, which is not flown: nothing to say about it
    [e] = plan_of(items, AOI, "L1B")["passes"]["S1_G01_M05_T030"]["cycles"]
    assert e["skip"] == [5] and e["est_runs"] == 1
    # each date by itself: beside on the newest, so that an older one gives the south
    items = [esa(cycle=4, geometry=beside), esa(cycle=3, geometry=box(-1, -1, 2, .6))]
    items += [esa(cycle=c, frame=4, geometry=box(-1, y, 2, 2)) for c, y in ((3, .8), (4, .2))] + [raw(3), raw(4)]
    cycles = plan_of(items, AOI, "L1B")["passes"]["S1_G01_M05_T030"]["cycles"]
    assert [(e["cycle"], e.get("skip")) for e in cycles] == [(3, None), (4, [5])]
    # L1C: beside on the three chosen dates that hold it, over the area on an older one only
    items = [esa(cycle=c, geometry=beside) for c in (2, 3, 4)] + [esa(cycle=1, geometry=touches)]
    items += [esa(cycle=c, frame=4, geometry=box(-1, -.1, 2, 2)) for c in (2, 3, 4)] + [raw(c) for c in (2, 3, 4)]
    p = plan_of(items, AOI, "L1C", force_l0=True)
    ps = p["passes"]["S1_G01_M05_T030"]
    assert "5" in ps["skip"] and list(p["starts"]) == ["S1_G01_M05_T030_F004"]
    assert [e["est_runs"] for e in ps["cycles"]] == [1] * 3


@pytest.mark.parametrize("cut", [1, 3])  # the oldest or the newest date
def test_a_date_that_is_cut_short_takes_no_frame_from_the_stack(cut):
    items = [esa(cycle=c, geometry=box(-1, -1, 2, -.01 if c == cut else .6), seconds=15 if c == cut else 21)
             for c in (1, 2, 3)]
    items += [esa(cycle=c, frame=4, geometry=box(-1, .4, 2, 2)) for c in (1, 2, 3)] + [raw(c) for c in (1, 2, 3)]
    p = plan_of(items, AOI, "L1C", force_l0=True)
    ps = p["passes"]["S1_G01_M05_T030"]
    assert ps["skip"] == {} and list(p["starts"]) == ["S1_G01_M05_T030_F004", "S1_G01_M05_T030_F005"]
    assert [e["est_runs"] for e in ps["cycles"]] == [2] * 3


def test_a_frame_that_brings_no_ground_is_not_made():
    # ESA's L1B of another flight has the south; the slice holds frame 5 there and frame 4 in the north
    items = [esa("DGM__1S", frame=9, mc=6, geometry=box(-1, -1, 2, .6)), raw(3)]
    p = plan_of(items + slice_frames(south=box(-1, -1, 2, .55)), AOI, "L1B")
    (e,) = p["passes"]["S1_G01_M05_T030"]["cycles"]
    assert (e["skip"], e["est_runs"]) == ([5], 1) and p["tiff"]["share"] >= .999


def test_a_warning_of_an_l0_slice_that_is_not_used_stays_out_also_beside_esas_frame_of_its_number(monkeypatch):
    find = l0plan.find_passes

    def warned(*a, **kw):
        found = find(*a, **kw)
        found["warnings"] += [f"S1_G01_M05_T030 L0 frame {n}: odd" for n in (1, 5)]
        return found
    monkeypatch.setattr(l0plan, "find_passes", warned)
    p = plan_of(halves("SCS__1S", [5], [3]) + [raw(3)], AOI, "L1A")
    assert [u["frame"] for u in p["tiff"]["units"] if u["product"]] == [5]
    assert p["warnings"] == ["S1_G01_M05_T030 L0 frame 1: odd"]


@pytest.mark.parametrize("out", ["L1A", "L1C"])
def test_limits_count_both_makers(tmp_path, monkeypatch, out):
    cycles = (1, 2, 3) if out == "L1C" else (3,)
    items = halves(tiffplan.SOURCE[out][1], [5], cycles) + (
        halves("SCS__1S", [6]) if out == "L1C" else [raw(3)])
    p = plan_of(unsized(items), AOI, out)
    (esas,) = [u["product"]["id"] for u in p["tiff"]["units"] if u["product"]]
    gb = l0plan.SIZE_GB[tiffplan.SOURCE[out][1]]
    theirs, its = (l1cplan.l1c_estimates, l1cplan.l1c_remaining) if out == "L1C" else (
        l0plan.l1_estimates, lambda plan, out_dir, v: (l0plan.remaining_l1_gb(plan, out_dir, v),
                                                        l0plan.remaining_disk_gb(plan, out_dir, v)))
    bps = theirs(*[p["passes"], p["l1a"]][:2 if out == "L1C" else 1])
    g = p["tiff"]["grid"]
    mpx = 2 * g["width"] * g["height"] / 1e6
    est = tiffplan.estimates(p)
    assert (est["download_gb"], est["disk_gb"]) == (
        approx(bps["download_gb"] + gb), approx(bps["disk_gb"] + 2 * gb + mpx * tiffplan.UNPACKED_GB))
    assert est["hours"][1] > bps["hours"][1] + gb * 1000 / l0plan.MBPS[1] / 3600

    def limits(download, disk):
        def check(most, free):
            monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, int(free * 1e9)))
            P.check_limits(p, tiff_cfg(AOI, out, max_download_gb=most), tmp_path / "in", tmp_path / "out")
        disk += mpx * tiffplan.UNPACKED_GB
        check(download + .01, disk + .01)
        with pytest.raises(PlanError, match="Not enough disk space"):
            check(500, disk - .01)
        if download:
            with pytest.raises(PlanError, match="max_download_gb="):
                check(download - .01, 10**6)

    rem, need = its(p, tmp_path / "out", "4.5.0")
    limits(rem + gb, need + 2 * gb)
    (tmp_path / "in" / "ESA").mkdir(parents=True)
    (tmp_path / "in" / "ESA" / f"{esas}.complete").write_text("{}")
    limits(rem, need)
    for name in ([f"{sid}/.complete" for sid in p["l1a"]] if out == "L1C" else
                 [f".pass_{pid}.complete" for pid in p["passes"]]):
        path = tmp_path / "out" / "v4.5.0" / ("L1C" if out == "L1C" else "L1") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        inputs = [] if out == "L1C" else sorted(l0plan._l0_products(next(iter(p["passes"].values()))["cycles"]))
        marker = {"version": "4.5.0", "tag": tag_for("4.5.0"), "inputs": inputs}
        path.write_text(json.dumps(marker | ({"area": AOI.wkt} if out == "L1A" else {})))
    limits(0, 5)


def test_the_grid_has_the_borders_of_the_area():
    assert grid(CASE1, "L1A") == {"west": 113.353447, "south": 1.218164, "east": 114.340541, "north": 1.369376,
                                  "width": 18373, "height": 2816}
    assert [grid(CASE1, "L1B")[k] for k in ("width", "height")] == [6125, 939]
    assert [grid(box(10, 60, 10.01, 60.01), "L1C")[k] for k in ("width", "height")] == [94, 187]
    assert grid(box(10, -60, 11, 1), "L1A")["width"] == 18617  # the widest degree is at the equator
    assert grid(box(10, -61, 10.01, -60), "L1C")["width"] == 94  # and in the south at the north side


@pytest.mark.parametrize("out", ["L1A", "L1B", "L1C"])
def test_the_plan_of_esas_products(real, out):
    p = plan_of(real, CASE1, out)
    assert (p["passes"], p["l1a"], p["starts"], p["aux_candidates"]) == ({}, {}, {}, {}) and not needs_bps(p)
    t, (collection, ptype) = p["tiff"], tiffplan.SOURCE[out]
    assert (t["level"], t["shares"], t["grid"]) == (f"ESA's {out}", [[f"ESA's {out}", t["share"]]], grid(CASE1, out))
    assert [(u["pass"], u["frame"], u["date"]) for u in t["units"]] == FOUR
    for u in t["units"]:
        (i,) = [i for i in real if i["id"] == u["product"]["id"]]
        assert u["product"] == {"id": i["id"], "href": i["assets"]["product"]["href"], "size": 1,
                                "collection": collection, "start": i["properties"]["start_datetime"],
                                "end": i["properties"]["end_datetime"]}
        assert ptype in i["id"] and u["product"]["start"][:10] == u["date"] == max(u["dates"])
        assert u["dates"] == sorted(set(u["dates"])) and len(u["dates"]) == (7 if out == "L1C" else 1)
        assert (u["direction"], u["baseline"], u["version"], u["l0"]) == ("ascending", "02", "4.4.5", [])
    assert "SECRET123" not in json.dumps(p)


def test_the_plan_from_l0_has_what_run_l1_reads(real):
    p = plan_of(real, CASE2, "L1A", force_l0=True)
    today = l0plan.build_l1_plan(tiff_cfg(CASE2, "L1", tiff_only=False), catalogue_of(real).search)
    assert set(today) <= set(p) and needs_bps(p) and p["l1a"] == p["starts"] == {}
    ((pid, ps),), old = p["passes"].items(), today["passes"]["S2_G01_M04_T029"]
    (e,) = ps["cycles"]  # one of the two dates of its pass, and no other pass
    assert (set(ps), set(e)) == (set(old), set(old["cycles"][0]))
    assert (pid, e["l0_frame"], e["cycle"], e["est_frames"], e["est_runs"]) == ("S2_G01_M06_T036", 31, 2, 5, 1)
    esas = [shape(i["geometry"]) for i in real if "S2_SCS" in i["id"] and "_M06_" in i["id"] and "_F154_" in i["id"]]
    assert len(esas) == 2 and wkt.loads(ps["known"]["154"]).equals(unary_union(esas))
    assert set(p["aux_candidates"]) == {"AUX_INS___", "AUX_PP1___"}
    assert p["tiff"]["units"] == [{
        "pass": pid, "frame": 31, "direction": "descending", "date": "2026-12-21", "dates": ["2026-12-21"],
        "level": "L0", "baseline": "01", "version": None, "product": None, "l0": [e["raw0s"]["id"]]}]
    json.dumps(p)


def test_the_plan_of_stacks_has_what_run_l1c_reads(real):
    sid, cat = "S1_G01_M06_T013_F309", catalogue_of(real)
    p = P.build_plan(tiff_cfg(SULAWESI, "L1C"), cat.search)
    today = l1cplan.build_l1c_plan(tiff_cfg(SULAWESI, "L1C", tiff_only=False), cat.search)
    assert set(p) == {*today, "tiff"} and needs_bps(p) and p["passes"] == {}
    assert p["l1a"] == {sid: today["l1a"][sid]}
    assert [(x["cycle"], x["baseline"]) for x in p["l1a"][sid]["products"]] == [(c, "02") for c in range(1, 8)]
    assert p["starts"] == {sid: {"start": "L1A", "baseline": "02", "why": "ESA has no L1C of it"}}
    assert set(p["aux_candidates"]) == {"AUX_PPS___"}
    (u,) = p["tiff"]["units"]
    assert (u["dates"], u["date"]) == ([x["start"][:10] for x in p["l1a"][sid]["products"]], "2026-12-13")
    assert (u["baseline"], u["version"], u["product"], u["l0"]) == ("02", "4.5.0", None, [])

    p = P.build_plan(tiff_cfg(SULAWESI, "L1C", force_l0=True), cat.search)
    today = l1cplan.build_l1c_plan(tiff_cfg(SULAWESI, "L1C", tiff_only=False, force_l0=True), cat.search)
    ((pid, ps),) = p["passes"].items()
    assert p["l1a"] == {} and set(ps) == set(today["passes"][pid]) and (ps["skip"], list(ps["known"])) == ({}, ["309"])
    assert p["starts"] == {sid: {"start": "L0", "baseline": None, "why": "force_l0"}}
    assert set(p["aux_candidates"]) == {"AUX_INS___", "AUX_PP1___", "AUX_PPS___"}
    (u,) = p["tiff"]["units"]
    assert u["l0"] == [e["raw0s"]["id"] for e in ps["cycles"]] and len(u["l0"]) == 7
    json.dumps(p)


def test_starts_are_those_of_the_known_frames_over_the_area():
    items = [esa(cycle=c, frame=f, geometry=box(-1, f - 4, 2, f - 2.9)) for c in (1, 2) for f in (4, 5)]
    p = plan_of(items + [raw(c, box(-1, -1, 2, 3)) for c in (1, 2, 3)], box(.4, .7, .6, .9), "L1C")
    assert list(p["passes"]["S1_G01_M05_T030"]["known"]) == ["4", "5"]
    assert p["starts"] == {"S1_G01_M05_T030_F004": {"start": "L0", "baseline": None,
                                                   "why": "ESA has neither an L1C nor enough L1A dates of it"}}


def test_starts_has_no_frame_of_a_slice_that_is_not_used():
    # near the border of two slices, one of which is enough
    slices = [raw(c, box(-1, y, 2, y + 3.6), f, after=a) for c in (1, 2, 3) for f, y, a in ((1, 0, 0), (2, 2.4, 95))]
    frames = [esa(cycle=c, frame=f, geometry=box(-1, f - 3, 2, f - 1.75)) for c in (1, 2) for f in (4, 5, 6, 7)]
    for y0, y1, made in ((2.6, 3.05, "F005"), (3.02, 3.2, "F006")):
        p = plan_of(slices + frames, box(.4, y0, .6, y1), "L1C")
        assert list(p["starts"]) == [f"S1_G01_M05_T030_{made}"] and len(p["tiff"]["units"]) == 1


def test_esas_frames_beside_the_area_are_known_unless_cut_short_on_every_date():
    def known(*seconds, y0=.7):  # with these lengths of ESA's frame 5, one per date
        cut = [esa(cycle=c, frame=5, geometry=box(-1, 1, 2, 2.1), seconds=s) for c, s in enumerate(seconds, 1)]
        items = [raw(3, box(-1, -1, 2, 3)), esa(frame=4, geometry=box(-1, 0, 2, 1.1)), *cut]
        p = plan_of(items, box(.4, y0, .6, y0 + .2), "L1A", force_l0=True)
        return list(p["passes"]["S1_G01_M05_T030"]["known"])

    # frame 4 lies over the area and frame 5 beside it: whole on one date, ESA's footprint tells where BPS makes it
    assert known(21) == known(19) == known(7, 21) == ["4", "5"]
    assert known(18) == known(18, 7) == ["4"]  # BPS may make more of it than ESA has: run_pass estimates it itself
    assert known(18, y0=1.2) == ["4", "5"]  # over the area it is made in any case
    assert known(21, y0=2.2) == ["5"]  # also beside ground that ESA has on no date (frame 4 is too far off to be found)


@pytest.mark.parametrize("out, dates", [("L1A", (3,)), ("L1C", (1, 2, 3))])
@pytest.mark.parametrize("first, second, track", [(1, 2, 30), (62, 1, 31)])
def test_two_slices_of_one_flight_are_two_entries(out, dates, first, second, track):
    parts = (first, 30, 0, 0), (second, track, 2.4, 95)
    slices = [raw(c, box(-1, y, 2, y + 3.6), f, after=after, track=t) for c in (1, 2, 3) for f, t, y, after in parts]
    p = plan_of(slices, box(.4, 2.7, .6, 2.9), out)
    entries = [(pid, e["l0_frame"], e["cycle"], e["est_runs"]) for pid, ps in p["passes"].items() for e in ps["cycles"]]
    # the last two frames of the first slice (from 62 s and from 81 s on) and the first of the second lie near the area
    assert entries == [(f"S1_G01_M05_T0{t}", f, c, n) for (f, t, *_), n in zip(parts, (2, 1)) for c in dates]
    assert [(u["pass"], u["frame"], len(u["l0"])) for u in p["tiff"]["units"]] == [
        (f"S1_G01_M05_T0{t}", f, len(dates)) for f, t, *_ in parts]
    assert [x.split(",")[0] for x in P.format_plan(p).splitlines() if x.startswith("  ")] == [
        f"  2026-12-07 S1_G01_M05_T0{t} L0 frame {f}" for f, t, *_ in parts[::-1]]
    assert ("Pass used:" if track == 30 else "Passes, the newest on top:") in P.format_plan(p).splitlines()


def test_the_l1_runs_are_esas_frames_over_the_area_and_estimated_ones_where_esa_has_none():
    slice_ = raw(geometry=box(-1, 0, 2, 3.6))  # estimated frames at 0.15 to 1.11, 0.74 to 1.69 and 1.32 to 2.28 degrees

    def runs(y0, y1, *frames):
        p = plan_of([slice_, *(esa(cycle=2, frame=f, geometry=box(-1, y, 2, y + 1)) for f, y in frames)],
                    box(.4, y0, .6, y1), "L1A", force_l0=True)
        (e,) = p["passes"]["S1_G01_M05_T030"]["cycles"]
        assert e["est_frames"] == 5 and p["estimates"]["l1_runs"] == e["est_runs"]
        return e["est_runs"]

    assert runs(1.2, 1.3) == 1 and runs(.8, .95) == 2
    assert runs(.8, .95, (1, 0)) == 1  # one frame of ESA, though two estimated ones touch the area
    assert runs(.8, 1.3, (1, 0), (2, .9)) == 2
    assert runs(.8, 1.3, (1, 0)) == 1 + 2  # from 1 on ESA has none: two estimated ones touch that part


def test_the_frames_of_a_slice_are_estimated_where_bps_puts_them():
    def frames(s):  # of a slice of s seconds and as many degrees
        times = {"start": DAY1.isoformat(), "end": (DAY1 + timedelta(seconds=s)).isoformat()}
        found = tiffplan._l0_frames({"raw0s": times, "footprint_wkt": box(0, 0, 5, s).wkt})
        return [(round(f.bounds[1], 2), round(f.bounds[3], 2)) for f in found]

    # five of 21 s, one every 19 s, centred (up to 6 s earlier in ESA's L1A), each 5 s wider on both sides
    assert frames(117) == [(5, 36), (24, 55), (43, 74), (62, 93), (81, 112)] and frames(112)[0] == (2.5, 33.5)
    # a shorter slice is cut by the start or end of a flight: BPS's frames reach to its ends, and equal parts do too
    assert frames(111)[::4] == [(0, 27.2), (83.8, 111)] and frames(60) == [(0, 35), (25, 60)]


@pytest.mark.parametrize("size", [.1, 1])
def test_two_slices_of_one_flight_never_plan_fewer_stacks_than_bps_makes(size):
    second = 7.15 / 117  # in degrees; the first slice ends 22 s after the start of the other one
    slices = [raw(c, box(-1, y, 2, y + 7.15), f, after=after) for c in (1, 2, 3)
              for f, y, after in ((1, 0, 0), (2, 95 * second, 95))]
    for t in range(84, 119):  # the area starts here
        y = t * second
        planned = plan_of(slices, box(.4, y, .6, y + size), "L1C")["estimates"]["l0_stacks"]
        for first in (5, 11):  # the frames of both slices follow each other, 21 s every 19 s
            made = sum((first + 19 * k) * second < y + size and y < (first + 19 * k + 21) * second for k in range(10))
            assert made <= planned <= made + 2  # the 5 s can add a frame at each end of the area


def test_times_that_the_catalogue_lacks_come_from_the_id(real):
    bare = [i | {"properties": i["properties"] | {"start_datetime": None, "end_datetime": None}} for i in real
            if "RAW__0S" not in i["id"]]
    stacks, esas = plan_of(bare, SULAWESI, "L1C"), plan_of(bare, CASE2, "L1A")
    for p in (*stacks["l1a"]["S1_G01_M06_T013_F309"]["products"], esas["tiff"]["units"][0]["product"]):
        r = parse_id(p["id"])
        assert (p["start"], p["end"]) == (r["start"].isoformat(), r["stop"].isoformat())


def test_nothing_over_the_area_stops_the_plan():
    msg = ("No TOMOGRAPHIC data for desired_output=L1C over the area of interest for global_coverage 1 (looked at "
           "ESA's L1C, stacks from ESA's L1A, L0).")
    with pytest.raises(PlanError) as e:
        plan_of([], AOI, "L1C")
    assert str(e.value) == msg + (" Try another mission_phase or global_coverage, and check that the coordinates are "
                                  "lon lat.")
    cat = catalogue_of([raw(c, frame=f) for c in (1, 2) for f in (1, 2)])
    cat.items["BiomassAux"] = without(cat.items["BiomassAux"], "AUX_TEC")
    with pytest.raises(PlanError) as e:
        P.build_plan(tiff_cfg(AOI, "L1C"), cat.search)
    assert str(e.value) == msg + " Not usable: S1_G01_M05_T030 C01 (no AUX_TEC), S1_G01_M05_T030 C02 (no AUX_TEC)."


def test_the_newer_pass_of_the_other_direction_is_named(real):
    assert plan_of(real, CASE1, "L1A")["tiff"]["newer"] == {
        "pass": "S1_G01_M06_T036", "date": "2026-12-15", "direction": "descending", "share": approx(.3307, abs=1e-4),
        "why": "flies in the other direction"}
    assert plan_of(real, CASE2, "L1A")["tiff"]["newer"] is None

    def newer(*items, chosen=(esa(cycle=2),)):
        n = plan_of([*chosen, *items], AOI, "L1A")["tiff"]["newer"]
        return n and (n["pass"], n["date"], n["direction"], round(n["share"], 1))

    def other(cycle, geometry=box(-1, -1, .5, 2), mc=6, **kw):
        return esa(cycle=cycle, geometry=geometry, mc=mc, direction="descending", **kw)

    want = "S1_G01_M06_T030", "2026-12-10", "descending", .5
    assert newer(other(3), other(4)) == want
    assert newer(other(1)) is None
    assert newer(other(4), other(5, box(-1, -1, 2, .005), mc=7)) == want  # one over less than 1% says nothing
    assert newer(other(4, box(-1, -1, .5, .4)), other(4, box(-1, .4, .5, 2), frame=6)) == want  # its frames together
    joined = esa(cycle=1, geometry=box(-1, -1, .6, 2)), esa(cycle=4, geometry=box(.4, -1, 2, 2), mc=7)
    assert newer(other(3), chosen=joined) is None  # older than the newest of those chosen
    assert newer(esa(cycle=5, geometry=box(.2, -1, .8, 2), mc=8), chosen=joined) is None  # the same direction


def test_a_newer_date_over_part_of_the_area_is_named():
    items = [esa(), esa(frame=6, day=19 / 86400, geometry=box(-1, .5, 2, 3))]  # one flight: frame 6 adds nothing
    assert plan_of(items, AOI, "L1A")["tiff"]["newer"] is None
    items.append(esa(cycle=2, geometry=box(-1, -1, .9, 2)))
    assert plan_of(items, AOI, "L1A")["tiff"]["newer"] == {
        "pass": "S1_G01_M05_T030", "date": "2026-12-04", "direction": "ascending", "share": approx(.873, abs=1e-3),
        "why": "covers only part of the area"}
    assert text_of(items, AOI, "L1A")[-2] == (
        "Not used, because it covers only part of the area: S1_G01_M05_T030 of 2026-12-04, ascending, over 87% of the "
        "area.")


def test_the_estimates_of_esas_products(real):
    items = unsized(real)
    for i in items:
        if "S2_DGM__1S_20261024" in i["id"]:
            i["assets"]["product"]["file:size"] = 10**9
    # one file of 6125 x 939 pixels, from products of 1 + 3 x 0.15 GB
    est = tiffplan.estimates(plan_of(items, CASE1, "L1B"))
    assert (est["download_gb"], est["disk_gb"], est["file_gb"]) == (
        approx(1.45), approx(1.45 + 1 + 5 + .1227, abs=1e-4), approx(.0805, abs=1e-4))
    assert [h * 3600 for h in est["hours"]] == approx([1450 / 30 + 40 + 5.75, 1450 / 10 + 80 + 17.25], abs=.01)


@pytest.mark.parametrize("aoi, out, force, units", [(CASE1, "L1A", True, 4), (SULAWESI, "L1C", False, 1)])
def test_the_estimates_of_bps_runs_are_todays_and_the_files(real, aoi, out, force, units):
    p = plan_of(unsized(real), aoi, out, force_l0=force)
    est, mpx = tiffplan.estimates(p), 2 * p["tiff"]["grid"]["width"] * p["tiff"]["grid"]["height"] / 1e6
    today = l1cplan.l1c_estimates(p["passes"], p["l1a"]) if out == "L1C" else l0plan.l1_estimates(p["passes"])
    assert {k: est[k] for k in today} == today | {
        "disk_gb": approx(today["disk_gb"] + mpx * 4 * 4 * 4 / 3 / 1000),
        "hours": approx([today["hours"][0] + (10 * units + mpx) / 3600,
                         today["hours"][1] + (20 * units + 3 * mpx) / 3600])}
    assert est["file_gb"] == approx(mpx * 6.6 / 1000)


def test_tiff_limits(real, tmp_path, monkeypatch):
    def limits(aoi, out, download, disk, force_l0=False):
        """The limits pass with these GB and refuse a little less."""
        def check(gb, free):
            monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, int(free * 1e9)))
            P.check_limits(p, tiff_cfg(aoi, out, max_download_gb=gb), tmp_path / "in", tmp_path / "out")
        p = plan_of(unsized(real), aoi, out, force_l0=force_l0)
        check(download + .01, disk + .01)
        with pytest.raises(PlanError, match=f"Not enough disk space: {disk:.1f} GB needed"):
            check(500, disk - .01)
        if download:
            with pytest.raises(PlanError, match=f"needs to download {download:.1f} GB, more than max_download_gb="):
                check(download - .01, 1000)
        return p

    def mark(path, **marker):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(marker))

    stamp = {"version": "4.5.0", "tag": tag_for("4.5.0")}
    files = 18373 * 2816 * 2 * 4 * 4 * 4 / 3 / 1e9
    ids = [u["product"]["id"] for u in limits(CASE1, "L1A", 2, 2 + .5 + 5 + files)["tiff"]["units"]]
    mark(tmp_path / "in" / "ESA" / f"{ids[0]}.complete")
    limits(CASE1, "L1A", 1.5, 1.5 + .5 + 5 + files)
    for i in ids:
        mark(tmp_path / "in" / "ESA" / f"{i}.complete")
    limits(CASE1, "L1A", 0, 5 + files)

    files = 2711 * 1514 * 2 * 4 * 4 * 4 / 3 / 1e9
    ((pid, ps),) = limits(CASE2, "L1A", 1.69, 2 * 1.69 + .7 + 5 + files, force_l0=True)["passes"].items()
    mark(tmp_path / "out" / "v4.5.0" / "L1" / f".pass_{pid}.complete", **stamp, area=CASE2.wkt,
         inputs=sorted(l0plan._l0_products(ps["cycles"])))
    limits(CASE2, "L1A", 0, 5 + files, force_l0=True)

    files = 1489 * 1490 * 2 * 4 * 4 * 4 / 3 / 1e9
    (sid,) = limits(SULAWESI, "L1C", 3.5, 55.7863 + files)["l1a"]
    mark(tmp_path / "out" / "v4.5.0" / "L1C" / sid / ".complete", **stamp)
    limits(SULAWESI, "L1C", 0, 5 + files)


def text_of(items, aoi, out, **kw):
    p = plan_of(unsized(items), aoi, out, **kw)
    return P.format_plan(p | {"searched_at": "2026-12-22T21:14:05.123456+00:00"}).splitlines()


SEARCHED = "Catalogue searched at 2026-12-22 21:14 UTC; refresh_plan=true searches again."


@pytest.mark.parametrize("aoi, out, force, want", [
    (CASE1, "L1A", False, [
        "GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A",
        "Images from 2026-08-13 to 2026-10-24, baseline 02, made with BPS 4.4.5",
        "Passes, the newest on top:",
        "  2026-10-24 S2_G01_M05_T029 F002, ascending: "
        "BIO_S2_SCS__1S_20261024T221409_20261024T221429_T_G01_M05_C07_T029_F002_02_DZUNAI (ESA, BPS 4.4.5)",
        "  2026-10-03 S1_G01_M05_T029 F002, ascending: "
        "BIO_S1_SCS__1S_20261003T221354_20261003T221415_T_G01_M05_C07_T029_F002_02_DYRJYK (ESA, BPS 4.4.5)",
        "  2026-09-03 S3_G01_M04_T029 F002, ascending: "
        "BIO_S3_SCS__1S_20260903T220939_20260903T221000_T_G01_M04_C07_T029_F002_02_DX80BR (ESA, BPS 4.4.5)",
        "  2026-08-13 S2_G01_M04_T029 F002, ascending: "
        "BIO_S2_SCS__1S_20260813T220925_20260813T220945_T_G01_M04_C07_T029_F002_02_DW510B (ESA, BPS 4.4.5)",
        "bps_version=4.5.0 is not used, because ESA made these products. With force_l0=true the job starts from L0 and "
        "uses BPS 4.5.0.",
        "Files: 2 of 18373 x 2816 pixels, about 0.7 GB",
        "To download: 2.0 GB",
        "Disk needed: 9.7 GB",
        "Time: about 4 to 10 minutes",
        "Not used, because it flies in the other direction: S1_G01_M06_T036 of 2026-12-15, descending, over 33% of the "
        "area.",
        SEARCHED]),
    (SULAWESI, "L1C", False, [
        "GeoTIFF of the area, L1C: 100.0% covered by stacks that BPS 4.5.0 makes from ESA's L1A",
        "Image of 2026-12-13, baseline 02, made with BPS 4.5.0",
        "Looked at, in this order: ESA's L1C 0.0%, with stacks from ESA's L1A 100.0%",
        "Pass used:",
        "  2026-12-13 S1_G01_M06_T013 F309, ascending: BPS 4.5.0 makes it from 7 dates since 2026-11-25 (ESA's L1A, "
        "baseline 02)",
        "About 1 stack. ESA's own stacks usually follow one to three weeks after their last date",
        "Memory for stacking: up to 48 GB",
        "Files: 2 of 1489 x 1490 pixels, less than 0.1 GB",
        "To download: 3.5 GB",
        "Disk needed: 55.9 GB",
        "Time: about 10 to 36 minutes",
        "desired_output=L1A needs no BPS here and shows images of 2026-12-13.",
        SEARCHED]),
    (CASE2, "L1A", True, [
        "GeoTIFF of the area, L1A: 100.0% covered by what BPS 4.5.0 makes from L0",
        "Image of 2026-12-21, made with BPS 4.5.0",
        "Pass used:",
        "  2026-12-21 S2_G01_M06_T036 L0 frame 31, descending: BPS 4.5.0 makes it from "
        "BIO_S2_RAW__0S_20261221T103257_20261221T103454_T_G01_M06_C02_T036_F031_01_E2SEPB",
        "About 1 L1 run",
        "Files: 2 of 2711 x 1514 pixels, about 0.1 GB",
        "To download: 1.7 GB",
        "Disk needed: 9.3 GB",
        "Time: about 6 to 10 minutes",
        SEARCHED,
        "Warning: S2_G01_M06_T036 L0 frame 31: baseline 02 is not in every cycle: baseline 01, which is, is used"])])
def test_the_text_of_the_plan(real, aoi, out, force, want):
    assert text_of(real, aoi, out, force_l0=force) == want


def test_the_text_of_an_l1c_from_l0(real):
    assert text_of(real, SULAWESI, "L1C", force_l0=True)[:-1] == [
        "GeoTIFF of the area, L1C: 100.0% covered by what BPS 4.5.0 makes from L0",
        "Image of 2026-12-13, made with BPS 4.5.0",
        "Pass used:",
        "  2026-12-13 S1_G01_M06_T013 L0 frame 62, ascending: BPS 4.5.0 makes it from 7 dates since 2026-11-25 (L0)",
        "About 7 L1 runs",
        "About 1 stack",
        "Memory for stacking: up to 76 GB",
        "Files: 2 of 1489 x 1490 pixels, less than 0.1 GB",
        "To download: 11.8 GB",
        "Disk needed: 102.7 GB",
        "Time: about 0.8 to 1.6 hours",
        SEARCHED]
    assert {"About 28 L1 runs", "About 4 stacks"} <= set(text_of(real, CASE1, "L1C", force_l0=True))


def test_the_text_of_one_product_of_esa(real):
    lines = text_of(real, CASE2, "L1B")
    assert lines[4:6] + lines[-2:] == [
        "bps_version=4.5.0 is not used, because ESA made this product. With force_l0=true the job starts from L0 and "
        "uses BPS 4.5.0.",
        "File: 904 x 505 pixels, less than 0.1 GB",
        "Time: about 1 minute",
        SEARCHED]
    p = plan_of(real, CASE2, "L1B")
    for hours, text in (([1, 1.48], "60 to 89 minutes"), ([1, 1.5], "1.0 to 1.5 hours")):  # and the files' seconds
        assert f"\nTime: about {text}\n" in P.format_plan(p | {"estimates": p["estimates"] | {"hours": hours}})


def test_the_text_says_what_stays_empty_and_what_is_not_used(real):
    part = box(-1, -1, .9, 2)
    lines = text_of([esa(geometry=part), raw(geometry=part)], AOI, "L1A")
    assert lines[:3] + lines[-2:] == [
        "GeoTIFF of the area, L1A: 87.3% covered by ESA's L1A",
        "Image of 2026-12-01, baseline 02, made with BPS 4.5.0",
        "Looked at, in this order: ESA's L1A 87.3%, L0 would add at most 1%",
        "The rest of the area can stay empty.",
        SEARCHED]
    # ground that L0 does add, but too little
    items = [esa(geometry=box(-1, -1, .995 + 3 / 111.32, 2)), raw(5, box(.3, -1, 3, 2), mc=6)]
    assert "Looked at, in this order: ESA's L1A 99.5%, L0 would add at most 1%" in text_of(items, AOI, "L1A")
    down = esa(cycle=2, geometry=box(-1, -1, .5, 2), mc=6, direction="descending")
    assert text_of([esa(geometry=part), down], AOI, "L1A")[-2] == (
        "Not used, because it flies in the other direction: S1_G01_M06_T030 of 2026-12-04, descending, over 47% of the "
        "area.")
    # one pass that covers the area alone wins over newer ones of both directions
    assert text_of(real, SULAWESI, "L1A")[-2] == (
        "Not used, because it covers only part of the area: S2_G01_M06_T013 of 2026-12-19, ascending, over 13% of the "
        "area.")


def test_the_text_of_one_pass_with_two_products_or_stacks():
    lines = text_of([esa(frame=f, geometry=box(-1, y, 2, y + 1.6)) for f, y in ((4, -1), (5, .5))], AOI, "L1A")
    assert lines[1:3] == ["Images of 2026-12-01, baseline 02, made with BPS 4.5.0", "Pass used:"]
    assert "because ESA made these products." in lines[5]


def test_a_pass_covers_the_area_alone_also_with_two_dates_or_two_track_numbers():
    stacks = [esa(cycle=c, frame=f, geometry=box(-1, y, 2, y + 1.6))
              for f, y, cycles in ((4, -1, (1, 2, 3, 4)), (5, .5, (1, 2, 3))) for c in cycles]
    down = [esa(cycle=c, geometry=box(-1, -1, .6, 2), mc=6, direction="descending") for c in (6, 7, 8)]
    lines = text_of(stacks + down, AOI, "L1C")
    assert [x.split()[0] for x in lines[4:6]] == ["2026-12-10", "2026-12-07"]
    assert lines[-3] == (
        "Not used, because it covers only part of the area: S1_G01_M06_T030 of 2026-12-22, descending, over 57% of the "
        "area.")
    flight = [esa(frame=f, track=t, geometry=box(-1, y, 2, y + 1.6)) for f, t, y in ((309, 30, -1), (1, 31, .5))]
    lines = text_of([*flight, down[0]], AOI, "L1A")
    assert lines[2].startswith("Passes") and lines[-2].startswith("Not used, because it covers only part of the area")
    # two dates that only cover it together: a pass of their direction would be used
    joined = [esa(cycle=c, geometry=box(x, -1, x + 1.6, 2)) for c, x in ((1, -1), (2, .4))]
    lines = text_of([*joined, down[0]], AOI, "L1A")
    assert lines[2] == "Pass used:" and lines[-2].startswith("Not used, because it flies in the other direction")


def test_the_text_names_what_was_left_out_and_what_was_not_understood():
    cat = catalogue_of([raw(1), raw(2)])
    late = (DAY1 + timedelta(days=3)).strftime("%Y%m%d")
    cat.items["BiomassAux"] = without(cat.items["BiomassAux"], f"AUX_TEC____{late}")
    assert P.format_plan(P.build_plan(tiff_cfg(AOI, "L1A"), cat.search)).splitlines()[-2:] == [
        "Left out:", "  S1_G01_M05_T030 L0 frame 1 C02: no AUX_TEC"]
    # also when that is why ESA's products are used; what the catalogue has of a slice that is not used is no warning
    cat = catalogue_of([esa(geometry=box(-1, -1, .6, 2)), raw(9, box(.3, -1, 3, 2), mc=6)])
    cat.items["BiomassAux"] = without(cat.items["BiomassAux"], "AUX_TEC")
    lines = P.format_plan(P.build_plan(tiff_cfg(AOI, "L1A", baseline="03"), cat.search)).splitlines()
    assert lines[0].endswith("covered by ESA's L1A") and lines[-2:] == [
        "Left out:", "  S1_G01_M06_T030 L0 frame 1 C09: no AUX_TEC"]
    north, no_frame = box(-1, 68, 2, 72), esa(frame=None, geometry=box(-1, 68, 2, 72))
    assert text_of([raw(geometry=north), no_frame], box(0, 69.5, 1, 70.5), "L1A")[-2:] == [
        f"Ids not understood (1): {no_frame['id']}",
        "Warning: 1 tile(s) outside the BPS grid (latitude -70..70) dropped"]


def test_the_text_of_a_file_of_both_makers_and_directions():
    up = esa(geometry=box(-1, -1, .6, 2), bps="4.4.5")
    down = [raw(5, box(.3, -1, 3, 2), direction="descending", mc=6)]
    lines = text_of([up, *down], AOI, "L1A")
    assert lines[:5] == [
        "GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A and what BPS 4.5.0 makes from L0",
        "Images from 2026-12-01 to 2026-12-13, baseline 02, made with BPS 4.4.5 and 4.5.0",
        "Ascending images show 34% of the area, descending ones 66%: on forested hills they can lie about 100 m apart",
        "Looked at, in this order: ESA's L1A 57.3%, with L0 100.0%",
        "Passes, the newest on top:"]
    assert not [x for x in lines if x.startswith("bps_version=")]


def test_images_of_no_known_direction_get_no_share_in_the_text():
    parts = [("ascending", -1, .2), ("descending", .2, .6), (None, .6, 2)]
    items = [esa(cycle=c, mc=c, geometry=box(x0, -1, x1 + 6 / 111.32, 2), direction=d)
             for c, (d, x0, x1) in enumerate(parts, 1)]
    lines = text_of(items, AOI, "L1A")
    assert len([x for x in lines if x.startswith("  ")]) == 3
    assert [x for x in lines if x.startswith("Ascending images show ")]
    lines = text_of([items[0], items[2]], AOI, "L1A")
    assert not [x for x in lines if "forested hills" in x]


def test_the_text_warns_about_baseline_01():
    warning = "Warning: some images are of baseline 01, which has more faults than 02"
    assert warning in text_of([esa(baseline="01")], AOI, "L1A")
    assert warning not in text_of([raw()], AOI, "L1A")  # the baseline of L0 says nothing about the images


def nothing(items, out, **kw):
    """What the message of a plan without any unit says after what was looked at."""
    with pytest.raises(PlanError) as e:
        plan_of(items, AOI, out, **kw)
    return str(e.value).partition("). ")[2]


def test_the_reasons_why_nothing_was_found():
    assert nothing([esa(cycle=c) for c in (1, 2)], "L1C") == (
        "ESA's L1A has at most 2 dates of a frame there, and a stack needs 3 to 7: try desired_output=L1A.")
    assert nothing([esa()], "L1C").startswith("ESA's L1A has at most 1 date of a frame there, ")
    assert nothing([drifting(esa(day=d)) for d in (0, 1, 2)], "L1C") == (
        "ESA's L1A there was taken in an orbit drift, and such dates make no stack: try desired_output=L1A.")
    assert nothing([esa(phase="I")], "L1A") == (
        "There is INTERFEROMETRIC data there: try mission_phase=INTERFEROMETRIC.")
    bad = esa(frame=None)
    assert nothing([bad], "L1A") == f"1 product name was not understood, for example {bad['id']}."
    assert nothing([bad, esa(frame=None, day=1)], "L1A").startswith("2 product names were not understood, for ")
    hint = "Try another mission_phase or global_coverage, and check that the coordinates are lon lat."
    assert nothing([], "L1C") == hint
    # enough dates, of two BPS versions: the count is not why there is no stack
    assert nothing([esa(cycle=c, bps="4.4.5" if c > 2 else "4.5.0") for c in (1, 2, 3, 4)], "L1C") == (
        "ESA's L1A gives no stack of 3 to 7 dates there: try desired_output=L1A.")
    # force_l0 does not look at ESA's L1A for images, and desired_output=L1A would start from L0 too
    assert nothing([esa()], "L1C", force_l0=True) == hint
    # a product that only grazes the area, and one beside it
    graze = [esa(geometry=box(-1, -1, .0005 + 3 / 111.32, 2))]
    assert nothing(graze, "L1A") == nothing(graze, "L1C") == hint
    assert nothing([esa(geometry=box(1.01, 0, 2, 1))], "L1C") == hint


def test_the_third_file_counts_as_half_a_file(real):
    p = plan_of(real, CASE1, "L1A")
    with_angles = p | {"inputs": p["inputs"] | {"tiff_angles": True}}
    two, three = tiffplan.estimates(p), tiffplan.estimates(with_angles)
    assert three["file_gb"] == approx(1.25 * two["file_gb"]) and three["disk_gb"] > two["disk_gb"]
    assert three["hours"][1] > two["hours"][1]
    assert "Files: 3 of 18373 x 2816 pixels, about 0.9 GB" in P.format_plan(with_angles).splitlines()


def test_a_saved_plan_counts_the_third_file_of_the_present_inputs(real, tmp_path):
    P.load_or_build(tiff_cfg(CASE1, "L1A"), tmp_path, catalogue_of(real).search)

    def search(*a, **kw):
        raise AssertionError("the saved plan is used")
    plan, reused = P.load_or_build(tiff_cfg(CASE1, "L1A", tiff_angles=True), tmp_path, search)
    assert reused and "Files: 3 of 18373 x 2816 pixels, about 0.9 GB" in P.format_plan(plan).splitlines()


def test_the_dates_that_l1a_would_show(real):
    line = "desired_output=L1A needs no BPS here and shows images "

    def said(items, aoi=AOI, **kw):
        return [x.removeprefix(line) for x in text_of(items, aoi, "L1C", **kw) if x.startswith(line)]
    assert said(real, SULAWESI) == ["of 2026-12-13."]
    assert said(real, CASE1) == []  # ESA's L1C is as new
    assert said(real, SULAWESI, force_l0=True) == []  # with force_l0, L1A needs BPS too
    stacks = [esa("STA__1S", c) for c in (1, 2, 3)]
    assert said(stacks + [esa(cycle=c) for c in (1, 2, 3, 5)]) == ["of 2026-12-13."]
    assert said(stacks + [esa(cycle=5, geometry=box(-1, -1, .8, 2))]) == []  # L1A covers less
    # L1A shows as much as this L1C, but a run of L1A would make the rest from a single date of L0 with BPS
    west = box(-1, -1, .5, 2)
    part = [esa("STA__1S", c, geometry=west) for c in (1, 2, 3)] + [esa(cycle=5, geometry=west)]
    assert said(part + [raw(6, box(.4, -1, 2, 2), mc=6)]) == []
    # a date that shows less than a thousandth of the area is not one that L1A shows
    ends = ((4, -1, .6), (5, .4, 2), (6, .2, .8), (7, -1, .0005 + 3 / 111.32))
    assert said(stacks + [esa(cycle=c, geometry=box(x0, -1, x1, 2)) for c, x0, x1 in ends]) == [
        "from 2026-12-10 to 2026-12-16."]
    p = plan_of(real, SULAWESI, "L1C")
    two = P.format_plan(p | {"tiff": p["tiff"] | {"as_l1a": ["2026-11-17", "2026-12-20"]}})
    assert f"\n{line}from 2026-11-17 to 2026-12-20.\n" in two
    assert [plan_of(real, CASE1, out)["tiff"]["as_l1a"] for out in ("L1A", "L1B")] == [None, None]


def test_the_text_of_an_l1c_of_all_three_makers():
    items = halves("STA__1S", [5])
    items += [esa(cycle=c, frame=6, geometry=box(-1, .4, 2, 2), bps="4.4.5") for c in (1, 2, 3)]
    items += [raw(c, box(.45, -1, 3, 3), mc=7) for c in (1, 2, 3)]
    items += [esa(cycle=1, mc=7, frame=f, geometry=g) for f, g in ((5, box(.45, -1, 3, .6)), (4, box(.45, .4, 3, 3)))]
    lines = text_of(items, box(0, 0, 3, 1), "L1C")
    assert set(plan_of(items, box(0, 0, 3, 1), "L1C")["aux_candidates"]) == {"AUX_INS___", "AUX_PP1___", "AUX_PPS___"}
    assert lines[0].endswith("covered by ESA's L1C, stacks that BPS 4.5.0 makes from ESA's L1A and what BPS 4.5.0 "
                             "makes from L0")
    units = [x for x in lines if x.startswith("  ")]
    assert [x.partition(": ")[2].endswith(end) for x, end in zip(units, ["baseline 02)", "BPS 4.5.0)", "(L0)"])] == [
        True] * 3
    assert "Images of 2026-12-07, baseline 02, made with BPS 4.5.0" == lines[1]
    assert "About 3 stacks. ESA's own stacks usually follow one to three weeks after their last date" in lines
