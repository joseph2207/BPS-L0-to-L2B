from datetime import datetime, timedelta, timezone

from shapely.geometry import box, mapping

from bpsrun.catalogue import aux_items, l0_filter, parse_id
from bpsrun.l0plan import choose_baselines, find_passes, match_covering, match_raw0m, match_tec
from tests.catitems import FakeCatalogue, aux_id, item, level_id

FOOT = box(-79.9, 6.0, -79.4, 13.0)  # a RAW_0S footprint, 0.5° x 7°
AOI = box(-79.7, 9.1, -79.6, 9.2)    # 0.1° inside it
FAR = box(-78.9, 6.0, -78.4, 13.0)   # FOOT 1° east, outside the AOI's tile
DAY1 = datetime(2026, 10, 27, 10, tzinfo=timezone.utc)
PID = "S3_G01_M05_T030"
# any L0 well after every group below, so their major cycles count as complete
LATER = item(level_id(ptype="RAW__0M", start="20270601T000000", stop="20270601T001000", mc=9, frame=None))


def stamp(t):
    return t.strftime("%Y%m%dT%H%M%S")


def raw0s(cycle=1, secs=117, geometry=FOOT, day1=DAY1, **kw):
    t = day1 + timedelta(days=3 * (cycle - 1))
    return item(level_id(start=stamp(t), stop=stamp(t + timedelta(seconds=secs)), cycle=cycle, **kw), mapping(geometry))


def raw0m(cycle=1, day1=DAY1, **kw):
    t = day1 + timedelta(days=3 * (cycle - 1))
    return item(level_id(ptype="RAW__0M", start=stamp(t - timedelta(minutes=1)), stop=stamp(t + timedelta(minutes=5)),
                         cycle=cycle, frame=None, gen="E005BJ", **kw))


def complete(*cycles, frame=4, geometry=FOOT, **kw):
    """The RAW_0S and RAW_0M of these cycles, 3 days apart."""
    return [x for c in cycles for x in (raw0s(c, frame=frame, geometry=geometry, **kw), raw0m(c, **kw))]


def catalogue(l0, later=True):
    """These L0 items and the daily AUX_ORB, AUX_ATT and AUX_TEC of the days they start."""
    days = sorted({i["properties"]["start_datetime"][:10].replace("-", "") for i in l0})
    aux = [item(aux_id(t, f"{d}T000000", f"{d}T235959")) for d in days for t in ("AUX_ORB___", "AUX_ATT___", "AUX_TEC___")]
    return FakeCatalogue({"BiomassLevel0": l0 + [LATER] * later, "BiomassAux": aux})


def passes(l0, phase="TOMOGRAPHIC", **kw):
    return find_passes(AOI, phase, 1, "01", search=catalogue(l0, **kw).search)


def cycles(out, pid=PID):
    return [e["cycle"] for e in out["passes"][pid]["cycles"]]


def l0(pid):
    """An L0 id as find_passes matches it."""
    return parse_id(pid) | {"id": pid}


def aux(ptype, start, stop, baseline="01", created="E005HC"):
    """An AUX file as aux_items gives it."""
    return aux_items(ptype, search=FakeCatalogue({"BiomassAux": [item(aux_id(ptype, start, stop, baseline, created))]}).search)[0]


def span(start, stop):
    return {"start": start + "+00:00", "stop": stop + "+00:00"}


TEC_27, TEC_28, TEC_29 = (aux("AUX_TEC___", f"202610{d}T000000", f"202610{d}T235959") for d in (27, 28, 29))


def test_swaths_never_share_a_pass():
    out = passes(complete(1, swath="S1") + complete(1, swath="S2"))
    assert set(out["passes"]) == {"S1_G01_M05_T030", "S2_G01_M05_T030"}
    assert [p["cycles"][0]["raw0s"]["id"][4:6] for p in out["passes"].values()] == ["S1", "S2"]


def test_group_requery_brings_back_cycles_outside_the_aoi():
    cat = catalogue(complete(1) + complete(2, geometry=FAR))
    out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)
    assert cycles(out) == [1, 2]
    assert out["passes"][PID]["cycles"][1]["footprint_wkt"] == FAR.wkt
    assert [c[2] for c in cat.calls if c[1] == l0_filter("S3", 1, 5, 30, 4)] == [None]


def test_only_the_chosen_phase_letter_is_used():
    l0s = complete(1, phase="T") + complete(1, phase="I", day1=DAY1 + timedelta(days=1))
    for phase, letter in (("TOMOGRAPHIC", "T"), ("INTERFEROMETRIC", "I")):
        out = passes(l0s, phase)
        assert [parse_id(e["raw0s"]["id"])["phase"] for e in out["passes"][PID]["cycles"]] == [letter]


def test_one_raw0s_per_cycle_the_longest_and_newest():
    out = passes(complete(1) + [raw0s(1, gen="DZZH7W"), raw0s(1, secs=60, gen="E00000")])
    (e,) = out["passes"][PID]["cycles"]
    assert e["raw0s"]["id"] == level_id(start="20261027T100000", stop="20261027T100157", gen="DZZH7W")


def test_one_baseline_per_group():
    assert choose_baselines({1: ["01", "02"], 2: ["01", "02"]}, "02") == ({1: "02", 2: "02"}, None)
    b, warn = choose_baselines({1: ["01", "02"], 2: ["01"]}, "02")
    assert b == {1: "01", 2: "01"} and "02" in warn
    b, warn = choose_baselines({1: ["02"], 2: ["01"]}, "02")
    assert b == {1: "02", 2: "01"} and "02" in warn


def test_raw0m_allows_20_s_past_its_stop():
    raw = l0(level_id(start="20261027T235642", stop="20261027T235836"))
    m = dict(ptype="RAW__0M", start="20261027T235600", frame=None)
    ok = l0(level_id(stop="20261027T235816", **m))
    assert match_raw0m(raw, [ok]) is ok
    assert match_raw0m(raw, [l0(level_id(stop="20261027T235815", **m))]) is None
    assert match_raw0m(raw, [l0(level_id(stop="20261027T235816", baseline="02", **m))]) is None


def test_orb_margins_and_order():
    raw = span("2026-10-27T10:00:00", "2026-10-27T10:01:57")
    assert match_covering(raw, [aux("AUX_ORB___", "20261027T100010", "20261027T110000")], "01")
    assert match_covering(raw, [aux("AUX_ORB___", "20261027T100011", "20261027T110000")], "01") is None
    daily = [aux("AUX_ORB___", "20261027T000000", "20261027T235959")]
    assert match_covering(span("2026-10-26T23:59:55", "2026-10-27T00:01:52"), daily, "01") is None
    assert match_covering(span("2026-10-27T23:58:10", "2026-10-28T00:00:05"), daily, "01") is None
    both = [aux("AUX_ORB___", "20261027T000000", "20261027T235959", b) for b in ("01", "02")]
    assert match_covering(raw, both, "02")["baseline"] == 2
    assert match_covering(raw, both, "01")["baseline"] == 1


def test_tec_for_a_slice_across_midnight_takes_both_days():
    raw = {"start": "2026-10-27T23:59:00+00:00", "stop": "2026-10-28T00:00:57+00:00"}
    assert [t["id"][15:23] for t in match_tec(raw, [TEC_27, TEC_28, TEC_29], "01")] == ["20261027", "20261028"]


def test_cycle_without_raw0m_is_left_out_with_its_reason():
    out = passes(complete(1) + [raw0s(2)])
    assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 2, "reason": "no RAW_0M"}]
    assert cycles(out) == [1]


def test_major_cycle_still_being_acquired_is_left_out():
    dec = {"day1": datetime(2026, 12, 9, 10, tzinfo=timezone.utc)}  # cycles 1, 2, 3: the newest on 2026-12-15
    l0s = complete(1, 2, 3, **dec) + complete(1, 2, 3, frame=5, **dec)
    cat = catalogue(l0s, later=False)
    out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)
    assert out["passes"] == {}
    assert out["incomplete"] == [{"pass": PID, "l0_frame": f, "cycles": [1, 2, 3], "newest": "2026-12-15T10:00:00+00:00"}
                                 for f in (4, 5)]
    assert len([c for c in cat.calls if c[1] is None]) == 1  # both groups ask about the same day once

    def any_l0_on(day):
        return item(level_id(ptype="RAW__0M", start=f"{day}T120000", stop=f"{day}T120500", track=99, frame=None))
    assert passes(l0s + [any_l0_on("20270107")], later=False)["passes"] == {}
    assert cycles(passes(l0s + [any_l0_on("20270109")], later=False)) == [1, 2, 3, 1, 2, 3]  # frames 4, then 5

    cat = catalogue(complete(*range(1, 8), **dec), later=False)
    assert cycles(find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)) == [1, 2, 3, 4, 5, 6, 7]
    assert not [c for c in cat.calls if c[1] is None]


def test_more_than_8_cycles_keeps_the_latest_8():
    out = passes(complete(*range(1, 10)))
    assert cycles(out) == [2, 3, 4, 5, 6, 7, 8, 9]
    assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 1,
                                "reason": "more than 8 cycles: the latest 8 are used"}]


def test_unparsable_ids_are_counted():
    out = passes(complete(1) + [dict(raw0s(1), id="BIO_S3_RAW__0S_broken")])
    assert out["dropped_ids"] == ["BIO_S3_RAW__0S_broken"]
    assert cycles(out) == [1]


def test_footprint_missing_the_aoi_is_not_a_hit():
    out = passes(complete(1, geometry=box(-79.9, 6.0, -79.75, 13.0)))  # in the AOI's tile, beside the AOI
    assert out["passes"] == {} and out["incomplete"] == []


def test_cycle_without_orb_or_att_is_left_out_with_its_reason():
    l0s = complete(1)
    for missing, reason in (("AUX_ORB___", "no AUX_ORB"), ("AUX_ATT___", "no AUX_ATT")):
        cat = catalogue(l0s)
        cat.items["BiomassAux"] = [a for a in cat.items["BiomassAux"] if missing not in a["id"]]
        out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)
        assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 1, "reason": reason}]
        assert out["passes"] == {}


def test_tec_may_be_missing():
    cat = catalogue(complete(1))
    cat.items["BiomassAux"] = [a for a in cat.items["BiomassAux"] if "AUX_TEC___" not in a["id"]]
    out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)
    assert out["passes"][PID]["cycles"][0]["tec"] == [] and out["left_out"] == []


def test_a_later_l0_must_be_a_full_period_after_the_newest_start():
    dec = {"day1": datetime(2026, 12, 9, 10, tzinfo=timezone.utc)}  # newest start 2026-12-15T10:00 + 24 d = 01-08T10:00
    l0s = complete(1, 2, 3, **dec)
    early = item(level_id(ptype="RAW__0M", start="20270108T050000", stop="20270108T050500", track=99, frame=None))
    assert passes(l0s + [early], later=False)["passes"] == {}
