from datetime import datetime, timedelta, timezone

from shapely import wkt
from shapely.geometry import box, mapping, shape

from bpsrun.catalogue import _utc as catalogue_utc, aux_items, l0_filter, parse_id
from bpsrun.l0plan import choose_baselines, find_l1a, find_passes, match_covering, match_raw0m, match_tec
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


def test_aux_times_come_from_the_ids_not_the_catalogue():
    # a daily file whose catalogue times are 23:59:59.999, or the next 00:00:00, still matches (ESA's JOBuilder reads the ids)
    raw = span("2026-10-27T10:00:00", "2026-10-27T10:01:57")
    for start, stop in (("2026-10-27T00:00:00.000Z", "2026-10-27T23:59:59.999Z"),
                        ("2026-10-27T00:00:00.000Z", "2026-10-28T00:00:00Z")):
        for t in ("AUX_ORB___", "AUX_TEC___"):
            f = aux_items(t, search=FakeCatalogue({"BiomassAux": [item(aux_id(t, "20261027T000000", "20261027T235959"),
                                                                       start=start, stop=stop)]}).search)
            assert match_covering(raw, f, "01") if t == "AUX_ORB___" else match_tec(raw, f, "01"), (t, start, stop)


def test_raw0m_is_found_by_time_whatever_track_or_major_cycle_the_catalogue_gives_it():
    # a datatake runs on from frame 62 into the next track: its RAW_0M's id names track 31, and the catalogue
    # may give it either track (ESA MAAP, 2026-05-11); ESA's scripts search a RAW_0M by type and time only
    l0s = []
    for c in range(1, 8):
        m = raw0m(c, track=31)
        if c == 7:
            m["properties"].update({"track": 29, "eofeos:major_cycle_id": 6})
        l0s += [raw0s(c, frame=62), m]
    out = passes(l0s)
    assert out["left_out"] == [] and cycles(out) == list(range(1, 8))
    assert [parse_id(e["raw0m"]["id"])["track"] for e in out["passes"][PID]["cycles"]] == [31] * 7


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


def test_every_date_range_sent_to_the_catalogue_is_closed_and_ends_in_z():
    import re
    z_range = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    dec = {"day1": datetime(2026, 12, 9, 10, tzinfo=timezone.utc)}
    # a complete pass (RAW_0M, AUX_ORB, AUX_ATT, AUX_TEC by date), then a cycle still being acquired (any later L0)
    for l0s, later in ((complete(*range(1, 8)), True), (complete(1, 2, 3, **dec), False)):
        cat = catalogue(l0s, later=later)
        find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search)
        sent = [c[3] for c in cat.calls if c[3]]
        assert sent and all(re.fullmatch(z_range, s) for s in sent), sent


def test_more_than_8_cycles_keeps_the_latest_8():
    out = passes(complete(*range(1, 10)))
    assert cycles(out) == [2, 3, 4, 5, 6, 7, 8, 9]
    assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 1,
                                "reason": "more than 8 cycles: the latest 8 are used"}]


def test_unparsable_ids_are_counted():
    out = passes(complete(1) + [dict(raw0s(1), id="BIO_S3_RAW__0S_broken")])
    assert out["dropped_ids"] == ["BIO_S3_RAW__0S_broken"]
    assert cycles(out) == [1]


def test_an_item_without_geometry_is_left_out_not_a_crash():
    # the group search has no bbox, so it also brings back the cycle whose catalogue item has no footprint
    bare = raw0s(2, frame=4)
    bare["geometry"] = None
    out = passes(complete(1) + [bare, raw0m(2)])
    assert cycles(out) == [1]
    assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 2, "reason": "no footprint in the catalogue"}]
    assert passes([bare, raw0m(2)])["passes"] == {}  # in a bbox search too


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


# --- the L1 plan (Task 9)
import json  # noqa: E402
import math  # noqa: E402

import pytest  # noqa: E402

from bpsrun import l0plan  # noqa: E402
from bpsrun.config import Config  # noqa: E402
from bpsrun.frames import estimate_frames  # noqa: E402
from bpsrun.l0plan import build_l1_plan, check_l1_limits, format_l1_plan, remaining_l1_gb  # noqa: E402
from bpsrun.plan import PlanError  # noqa: E402
from bpsrun.versions import tag_for  # noqa: E402


def l1_catalogue(l0, later=True, ins=True, pp1=True):
    cat = catalogue(l0, later)
    cat.items["BiomassAux"] += [item(aux_id(t, "20260101T000000", "20991231T235959", created=c))
                                for t, ok in (("AUX_INS___", ins), ("AUX_PP1___", pp1)) if ok
                                for c in ("E005HC", "E005HD")]
    return cat


def l1_cfg(**kw):
    base = dict(aoi=AOI, bps_version="4.5.0", mission_phase="TOMOGRAPHIC", desired_output="L1", token="SECRET123",
                baseline="01", global_coverage=1)
    return Config(**{**base, **kw})


def l1_plan(l0=None, **kw):
    return build_l1_plan(l1_cfg(), search=l1_catalogue(complete(1, 2, 3) if l0 is None else l0, **kw).search)


def test_l1_plan_counts_runs_over_the_aoi():
    p = l1_plan()
    n = sum(f.intersects(AOI) for f in estimate_frames(FOOT, 117))
    assert 0 < n < 5
    assert p["estimates"]["raw0s"] == 3 and p["estimates"]["l1_runs"] == 3 * n
    e = p["passes"][PID]["cycles"][0]
    assert (e["est_frames"], e["est_runs"]) == (5, n)
    assert set(p["aux_candidates"]) == {"AUX_INS___", "AUX_PP1___"}
    assert len(p["aux_candidates"]["AUX_INS___"]) == 2  # every creation, not only the newest
    lo, hi = p["estimates"]["hours"]
    assert 0 < lo < hi and p["estimates"]["disk_gb"] > 5 and p["schema"] == 4
    json.dumps(p)


def test_download_counts_shared_products_once(tmp_path):
    # two L0 frames of cycle 1 share one RAW_0M and the day's AUX_ORB, AUX_ATT and AUX_TEC
    l0 = [raw0s(1, frame=4), raw0s(1, frame=5), raw0m(1)]
    cat = l1_catalogue(l0)
    for it in (*cat.items["BiomassAux"], l0[2]):
        it["assets"]["product"]["file:size"] = 1e9
    p = build_l1_plan(l1_cfg(), search=cat.search)
    entries = p["passes"][PID]["cycles"]
    assert len(entries) == 2 and entries[0]["raw0m"]["id"] == entries[1]["raw0m"]["id"]
    products = l0plan._l0_products(entries)
    assert len(products) == 6 and sum(v >= 1 for v in products.values()) == 4  # 2 RAW_0S (1 byte) + 4 shared
    assert p["estimates"]["download_gb"] == pytest.approx(4 + 2 * l0plan.SIZE_GB["AUX"], abs=0.001)
    assert remaining_l1_gb(p, tmp_path, "4.5.0") == pytest.approx(4, abs=0.001)


def test_plan_only_starts_with_the_summary():
    text = format_l1_plan(l1_plan())
    assert text.splitlines()[0].startswith("L1 from L0: 1 passes, 3 L0 products, about ")
    assert "To download:" in text and "Disk needed:" in text and "Time: about" in text
    assert PID in text


NO_L0 = "No TOMOGRAPHIC L0 found for global_coverage 1 over the area of interest."
FALLBACK = "Try another mission_phase or global_coverage, and check that the coordinates are lon lat."


def test_no_l0_gives_a_plain_message():
    with pytest.raises(PlanError) as e:
        l1_plan([])
    assert str(e.value) == f"{NO_L0} {FALLBACK}"


def test_only_incomplete_groups_are_named():
    with pytest.raises(PlanError) as e:
        l1_plan(complete(1, 2), later=False)
    assert str(e.value) == f"{NO_L0} (major cycles still being acquired: S3_G01_M05_T030) {FALLBACK}"


def test_a_type_without_aux_candidates_is_an_error():
    with pytest.raises(PlanError, match="AUX_PP1___"):
        l1_plan(pp1=False)


def done_marker(p, out, version="4.5.0", **over):
    ids = sorted(x["id"] for e in p["passes"][PID]["cycles"] for k in ("raw0s", "raw0m", "orb", "att") for x in [e[k]])
    ids += sorted(t["id"] for e in p["passes"][PID]["cycles"] for t in e["tec"])
    m = {"inputs": sorted(set(ids)), "aux": {}, "version": version, "tag": tag_for(version), "results": [], "info": {},
         "over": p["inputs"]["aoi"]}
    d = out / f"v{version}" / "L1"
    d.mkdir(parents=True)
    (d / f".pass_{PID}.complete").write_text(json.dumps(m | over))


def test_remaining_counts_a_pass_only_without_a_matching_marker(tmp_path):
    p = l1_plan()
    full = remaining_l1_gb(p, tmp_path, "4.5.0")
    assert full > 0
    done_marker(p, tmp_path)
    assert remaining_l1_gb(p, tmp_path, "4.5.0") == 0
    assert remaining_l1_gb(p, tmp_path, "4.4.4") == full  # another version's folder


def test_a_marker_of_another_tag_or_inputs_counts_as_not_done(tmp_path):
    p = l1_plan()
    full = remaining_l1_gb(p, tmp_path, "4.5.0")
    done_marker(p, tmp_path, tag="04.44")
    assert remaining_l1_gb(p, tmp_path, "4.5.0") == full
    (tmp_path / "v4.5.0" / "L1" / f".pass_{PID}.complete").write_text("{torn")
    assert remaining_l1_gb(p, tmp_path, "4.5.0") == full


def test_a_pass_marker_counts_only_for_its_own_area(tmp_path):
    p = l1_plan()
    done_marker(p, tmp_path / "plain")  # of a run without tiff_only
    done_marker(p, tmp_path / "own", over=None, area=p["inputs"]["aoi"])
    done_marker(p, tmp_path / "other", area=FAR.wkt)

    def finished(plan):
        return [d for d in ("plain", "own", "other") if remaining_l1_gb(plan, tmp_path / d, "4.5.0") == 0
                and l0plan.remaining_disk_gb(plan, tmp_path / d, "4.5.0") == 5]
    assert finished(p) == ["plain"] and finished(p | {"tiff": {}}) == ["own"]


def test_a_plain_pass_marker_of_another_area_counts_as_still_to_do(tmp_path):
    p = l1_plan()
    full = remaining_l1_gb(p, tmp_path / "none", "4.5.0")
    for name, over in (("other", FAR.wkt), ("old", None)):  # None: a marker of release 2026.12.6
        done_marker(p, tmp_path / name, over=over)
        assert remaining_l1_gb(p, tmp_path / name, "4.5.0") == full
        assert l0plan.remaining_disk_gb(p, tmp_path / name, "4.5.0") > 5


def test_l1_limits_refuse_downloads_above_the_maximum(tmp_path):
    p = l1_plan()
    p["estimates"]["download_gb"] = 5
    for e in p["passes"][PID]["cycles"]:
        e["raw0s"]["size"] = 1e9
    with pytest.raises(PlanError, match="max_download_gb=1"):
        check_l1_limits(p, l1_cfg(max_download_gb=1), tmp_path / "in", tmp_path / "out")
    check_l1_limits(p, l1_cfg(), tmp_path / "in", tmp_path / "out")


def test_disk_check_counts_only_passes_without_a_marker(tmp_path):
    from bpsrun.l0plan import remaining_disk_gb
    p = l1_plan()
    assert remaining_disk_gb(p, tmp_path, "4.5.0") == pytest.approx(p["estimates"]["disk_gb"])  # fresh job
    other = "S3_G01_M05_T031"
    p["passes"][other] = p["passes"][PID]
    done_marker(p, tmp_path)  # only PID is finished
    runs = sum(e["est_runs"] for e in p["passes"][PID]["cycles"])
    big = sum(l0plan._l0_products(p["passes"][PID]["cycles"]).values())
    assert remaining_disk_gb(p, tmp_path, "4.5.0") == pytest.approx(2 * big + l0plan.RUN_GB * runs + 5)  # `other` only
    p["passes"].pop(other)
    assert remaining_disk_gb(p, tmp_path, "4.5.0") == 5
    p["estimates"]["disk_gb"] = 1e9  # the whole job's figure is not what a rerun checks
    check_l1_limits(p, l1_cfg(), tmp_path, tmp_path)


def test_l1_limits_refuse_a_full_disk(tmp_path):
    p = l1_plan()
    p["passes"][PID]["cycles"][0]["est_runs"] = 10**12
    with pytest.raises(PlanError, match="Not enough disk space"):
        check_l1_limits(p, l1_cfg(), tmp_path, tmp_path)


def test_a_raw0s_without_end_datetime_takes_its_times_from_the_id():
    full, bare = raw0s(1, frame=4), raw0s(1, frame=4)
    del bare["properties"]["end_datetime"]
    out = passes([bare, raw0m(1)])
    (e,) = out["passes"][PID]["cycles"]
    assert catalogue_utc(e["raw0s"]["end"]) == parse_id(bare["id"])["stop"]
    plans = [build_l1_plan(l1_cfg(), search=l1_catalogue([x, raw0m(1)]).search) for x in (full, bare)]
    assert [p["passes"][PID]["cycles"][0]["est_frames"] for p in plans][0] == plans[1]["passes"][PID]["cycles"][0]["est_frames"]


OFF = box(-79.3, 9.5, -79.1, 9.6)  # in the AOI's tile, not over the AOI


def scs(frame=17, cycle=1, baseline="01", track=30, swath="S3", phase="T", geometry=FOOT, gen="E00001"):
    t = DAY1 + timedelta(days=3 * (cycle - 1))
    return item(level_id(swath=swath, ptype="SCS__1S", start=stamp(t), stop=stamp(t + timedelta(seconds=21)),
                         phase=phase, cycle=cycle, track=track, frame=frame, baseline=baseline, gen=gen),
                mapping(geometry))


def l1a(items, l0=()):
    cat = FakeCatalogue({"BiomassLevel1a": items, "BiomassLevel0": list(l0)})
    return find_l1a(AOI, "TOMOGRAPHIC", 1, search=cat.search), cat


def group_queries(cat):
    return [c for c in cat.calls if c[0] == "BiomassLevel1a" and c[2] is None]


def test_l1a_groups_are_queried_whole_and_keep_the_newest_generation():
    old, new, far = scs(), scs(gen="E00002"), scs(cycle=2, geometry=FAR)
    out, cat = l1a([old, new, far])
    g = out["groups"]["S3_G01_M05_T030_F017"]
    assert [p["id"] for p in g["products"]] == [new["id"], far["id"]]
    assert [(p["cycle"], p["baseline"], p["collection"]) for p in g["products"]] == [
        (1, "01", "BiomassLevel1a"), (2, "01", "BiomassLevel1a")]
    assert (g["swath"], g["coverage"], g["major"], g["track"], g["frame"]) == ("S3", 1, 5, 30, 17)
    assert g["over_aoi"] is True
    assert shape(mapping(FOOT.union(FAR))).equals(wkt.loads(g["footprint_wkt"]))
    assert ("BiomassLevel1a", "product:type='S3_SCS__1S' and eofeos:global_coverage_id=1 and "
            "eofeos:major_cycle_id=5 and track=30 and frame=17", None, None, None) in cat.calls


def test_swaths_with_the_same_track_and_frame_are_separate_groups():
    out, _ = l1a([scs(swath="S1"), scs(swath="S2")])
    assert list(out["groups"]) == ["S1_G01_M05_T030_F017", "S2_G01_M05_T030_F017"]


def test_l1a_of_another_phase_and_bad_ids_are_left_out():
    bad = {**scs(), "id": "junk"}
    out, _ = l1a([scs(), scs(frame=18, phase="I"), bad])
    assert list(out["groups"]) == ["S3_G01_M05_T030_F017"]
    assert out["dropped_ids"] == ["junk"]


def test_l1a_groups_off_the_aoi_give_footprints_only():
    out, cat = l1a([scs(geometry=OFF)])
    g = out["groups"]["S3_G01_M05_T030_F017"]
    assert g["over_aoi"] is False and len(g["products"]) == 1
    assert not group_queries(cat)


def test_l1a_major_cycle_complete():
    out, cat = l1a([scs(cycle=c) for c in range(1, 8)])
    assert out["groups"]["S3_G01_M05_T030_F017"]["complete"]
    assert not [c for c in cat.calls if c[0] == "BiomassLevel0"]
    two = [scs(cycle=1), scs(cycle=2)]
    assert not l1a(two)[0]["groups"]["S3_G01_M05_T030_F017"]["complete"]
    # the newest is DAY1 + 3 days; the 24 days are rounded up to midnight
    t = DAY1 + timedelta(days=3 + 25)
    later = item(level_id(ptype="RAW__0M", start=stamp(t), stop=stamp(t + timedelta(minutes=5)), frame=None))
    assert l1a(two, [later])[0]["groups"]["S3_G01_M05_T030_F017"]["complete"]


def test_l1_plans_carry_l1a_frame_footprints():
    cat = l1_catalogue(complete(1, 2, 3))
    cat.items["BiomassLevel1a"] = [scs(), scs(swath="S1", frame=18)]
    p = build_l1_plan(l1_cfg(), search=cat.search)
    assert p["passes"][PID]["known"] == {"17": FOOT.wkt}


def test_an_l1a_id_without_a_frame_is_dropped():
    odd = scs(frame=None)
    cat = FakeCatalogue({"BiomassLevel1a": [scs(), odd]})
    out = find_l1a(AOI, "TOMOGRAPHIC", 1, search=cat.search)
    assert list(out["groups"]) == [f"{PID}_F017"] and out["dropped_ids"] == [odd["id"]]


def test_tiff_keeps_a_major_cycle_still_being_acquired():
    cat = catalogue(complete(1, 2, 3, day1=datetime(2026, 12, 9, 10, tzinfo=timezone.utc)), later=False)
    out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search, tiff=True)
    assert cycles(out) == [1, 2, 3] and out["incomplete"] == []
    assert not [c for c in cat.calls if c[1] is None]  # no request for later L0


def test_tiff_leaves_out_a_cycle_without_tec():
    cat = catalogue(complete(1, 2))
    cat.items["BiomassAux"] = [i for i in cat.items["BiomassAux"] if "TEC___" not in i["id"] or "20261027" in i["id"]]
    out = find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=cat.search, tiff=True)
    assert cycles(out) == [1]
    assert out["left_out"] == [{"pass": PID, "l0_frame": 4, "cycle": 2, "reason": "no AUX_TEC"}]


def test_entries_have_direction_and_acquisition():
    e = passes(complete(1))["passes"][PID]["cycles"][0]
    assert (e["direction"], e["acquisition"]) == ("unknown", f"{PID}_1")
    l0s = complete(1)
    l0s[0]["properties"] |= {"sat:orbit_state": "ascending", "eopf:datatake_id": "42"}
    e = passes(l0s)["passes"][PID]["cycles"][0]
    assert (e["direction"], e["acquisition"]) == ("ascending", "42")


def test_item_with_a_direction_and_a_drift_id():
    i = item(level_id().replace("_C01_", "_CDR_"), direction="ascending", datatake="42", bps="4.4.4")
    assert i["properties"]["sat:orbit_state"] == "ascending" and i["properties"]["eopf:datatake_id"] == "42"
    assert i["properties"]["processing:software"] == {"BPS": "4.4.4"} and i["properties"]["frame"] == 4


def test_a_null_orbit_state_is_an_unknown_direction():
    l0s = complete(1)
    l0s[0]["properties"]["sat:orbit_state"] = None
    assert passes(l0s)["passes"][PID]["cycles"][0]["direction"] == "unknown"


# --- L0 passes that give nothing over the area
WIDE = box(-79.7, 9.1, -79.4, 9.2)  # 33 km wide
KM = 1 / 111.32 / math.cos(math.radians(9.5))  # degrees of longitude per km at the middle of the frames
EAST = WIDE.bounds[0] - KM  # ESA's frames end 1 km west of the area
BESIDE = box(-79.95, 6.0, EAST, 13.0)


def outline(km, track=30, **kw):
    """A pass whose raw outline ends km east of ESA's frames."""
    return complete(1, geometry=box(-79.9, 6.0, EAST + km * KM, 13.0), track=track, **kw)


def area_plan(l0, l1a=(), aoi=WIDE, direction=None, **kw):
    cat = l1_catalogue(l0)
    cat.items["BiomassLevel1a"] = list(l1a)
    if direction:
        for it in l1a:
            it["properties"]["sat:orbit_state"] = direction
    return build_l1_plan(l1_cfg(aoi=aoi, **kw), search=cat.search)


def test_a_pass_beside_the_area_is_left_out():
    near = scs(geometry=BESIDE)
    p = area_plan(outline(17) + outline(19, track=31), [near, scs(geometry=BESIDE, track=31)])
    assert list(p["passes"]) == ["S3_G01_M05_T031"]
    assert p["warnings"] == [f"Pass {PID} left out: its images lie beside the area."]
    assert f"Warning: Pass {PID} left out" in format_l1_plan(p)
    assert p["estimates"]["raw0s"] == 1 and "other" not in p
    json.dumps(p)
    for plan in (area_plan(outline(19), [near]), area_plan(outline(17), [near], force_l0=True),
                 area_plan(outline(17)), area_plan(outline(17), [near], direction="ascending")):
        assert list(plan["passes"]) == [PID] and plan["warnings"] == []
    # frames of another swath or major cycle say nothing either
    other = scs(geometry=BESIDE)
    other["id"] = other["id"].replace("_M05_", "_M06_")
    other["properties"]["eofeos:major_cycle_id"] = 6
    for odd in (scs(geometry=BESIDE, swath="S2"), other):
        assert list(area_plan(outline(17), [odd])["passes"]) == [PID]


def test_a_pass_west_of_esas_frames_is_left_out_too():
    west = WIDE.bounds[2] + KM  # ESA's frames begin 1 km east of the area
    east_frames = scs(geometry=box(west, 6.0, -78.9, 13.0))
    for km, kept in ((17, False), (19, True)):
        l0 = complete(1, geometry=box(west - km * KM, 6.0, -79.0, 13.0))
        if kept:
            assert list(area_plan(l0, [east_frames])["passes"]) == [PID]
        else:
            with pytest.raises(PlanError, match="they all lie beside it"):
                area_plan(l0, [east_frames])


def test_a_pass_with_a_frame_over_the_area_stays():
    x, y = WIDE.bounds[0], WIDE.bounds[3]
    corner = box(x - 0.2, y, x, y + 0.3)  # touches the area in one point
    beside = scs(frame=18, geometry=BESIDE)
    assert list(area_plan(outline(17), [beside, scs(frame=17, geometry=corner)])["passes"]) == [PID]
    for frame in (16, 20):  # the first and the last that slice 4 makes
        assert list(area_plan(outline(17), [beside, scs(frame=frame, geometry=corner)])["passes"]) == [PID]
    for frame in (15, 21):
        with pytest.raises(PlanError, match="they all lie beside it"):
            area_plan(outline(17), [beside, scs(frame=frame, geometry=corner)])


def test_a_pass_whose_frame_esa_lacks_stays():
    aoi = box(-79.7, 9.1, -79.6, 9.118)  # 2 km of the missing frame 16, all of which frame 15 reaches into
    south = scs(frame=15, geometry=box(-79.9, 6.0, -79.4, 9.12))
    north = scs(frame=17, geometry=box(-79.9, 9.3, -79.4, 13.0))
    assert list(area_plan(complete(1), [south, north], aoi=aoi)["passes"]) == [PID]
    # with the same beyond the margin of 5 km, the pass goes
    south = scs(frame=15, geometry=box(-79.9, 6.0, -79.4, 9.2))
    with pytest.raises(PlanError, match="they all lie beside it"):
        area_plan(complete(1), [south, north], aoi=aoi)


def test_a_skipped_frame_does_not_keep_a_pass():
    groups = {"a": {"swath": "S3", "coverage": 1, "major": 5, "track": 30, "frame": 17, "direction": "unknown",
                    "footprint_wkt": FOOT.wkt}}
    ps = {"swath": "S3", "coverage": 1, "major": 5, "track": 30,
          "cycles": [{"l0_frame": 4, "direction": "unknown", "footprint_wkt": FOOT.wkt}]}
    assert not l0plan.gives_nothing(groups, ps, AOI)
    assert l0plan.gives_nothing(groups, ps | {"skip": {"17": "stack"}}, AOI)


def test_only_passes_beside_the_area():
    with pytest.raises(PlanError) as e:
        area_plan(outline(17), [scs(geometry=BESIDE)])
    assert str(e.value) == ("No TOMOGRAPHIC L0 pass gives an image of the area of interest for global_coverage 1: "
                            "they all lie beside it. Check the area, or try another global_coverage.")


def test_dates_left_out_for_newer_ones_are_no_reason_why_nothing_was_found():
    rows = [{"pass": PID, "cycle": 1, "reason": l0plan.TOO_OLD}]
    found = {"left_out": rows, "other": set(), "dropped_ids": []}
    assert l0plan.reasons(found) == l0plan.reasons(found | {"left_out": []})


def test_why_no_l0_was_found():
    junk = [{**raw0s(1), "id": f"junk{i}"} for i in (2, 1)]
    other = complete(1, phase="I", day1=DAY1 + timedelta(days=1))
    with pytest.raises(PlanError) as e:
        l1_plan([raw0s(1), raw0s(1, frame=5), raw0s(2)] + junk + other)
    assert str(e.value) == (
        f"{NO_L0} Not usable: {PID} C01 (no RAW_0M), {PID} C02 (no RAW_0M). "
        "There is INTERFEROMETRIC data there: try mission_phase=INTERFEROMETRIC. "
        "2 product names were not understood, for example junk1.")
    assert l0plan.reasons({"left_out": [], "other": set(), "dropped_ids": []}) == FALLBACK
    assert l0plan.reasons({"left_out": [], "other": {"C"}, "dropped_ids": []}) == FALLBACK  # no setting asks for it
    assert l0plan.reasons({"left_out": [], "other": set(), "dropped_ids": ["x"]}, ["Why."]) == (
        "Why. 1 product name was not understood, for example x.")
    assert l0plan.reasons({"left_out": [], "other": set(), "dropped_ids": []}, ["Why."]) == "Why."


def test_other_phases_are_seen_only_over_the_area():
    def seen(*items):
        return passes(list(items))["other"]

    bare = raw0s(1, phase="I")
    bare["geometry"] = None
    assert seen(raw0s(1, phase="I")) == {"I"}
    assert seen(raw0s(1), bare, raw0s(1, phase="I", geometry=box(-79.9, 6.0, -79.75, 13.0))) == set()


def test_a_pass_is_named_while_it_is_looked_at(caplog):
    caplog.set_level("INFO", logger="bpsrun")
    cat, told = catalogue(complete(1) + complete(1, track=31)), []

    def search(collection, *a, **kw):
        if collection != "BiomassLevel0":
            told.append(len(caplog.messages))
        return cat.search(collection, *a, **kw)

    find_passes(AOI, "TOMOGRAPHIC", 1, "01", search=search)
    assert caplog.messages == [f"Looking at pass {PID} (1 of 2)", "Looking at pass S3_G01_M05_T031 (2 of 2)"]
    assert told == [1, 1, 1, 2, 2, 2]


def test_l1a_search_sees_the_frames_beside_the_tiles():
    out, cat = l1a([scs(geometry=box(-78.9, 9.0, -78.8, 10.0))])  # 0.1° east of the AOI's tile
    assert out["groups"][f"{PID}_F017"]["over_aoi"] is False
    assert out["groups"][f"{PID}_F017"]["direction"] == "unknown"
    cat = FakeCatalogue({})
    for aoi in (box(179.5, 9.1, 179.6, 9.2), box(-179.6, 9.1, -179.5, 9.2)):
        find_l1a(aoi, "TOMOGRAPHIC", 1, search=cat.search)
    assert cat.calls and all(-180 <= c[2][0] < c[2][2] <= 180 for c in cat.calls)
