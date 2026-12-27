import json
import math
import shutil
from datetime import datetime, timedelta, timezone

import pytest
from shapely.affinity import translate
from shapely.geometry import box

from bpsrun import l0plan, runner
from bpsrun.frames import estimate_frames
from bpsrun.l1cplan import (COVER_TOL, STA_GB, STA_RUN_S, build_l1c_plan, check_l1c_limits, format_l1c_plan,
                            l0_cycles_of_frame, l1c_remaining, mean_duration, pass_needed, stack_dates, stack_needs,
                            start_of)
from bpsrun.plan import PlanError
from bpsrun.versions import tag_for
from tests.catitems import aux_id, item
from tests.test_l0plan import AOI, FAR, FOOT, PID, complete, l1_catalogue, l1_cfg, scs

T0 = datetime(2026, 9, 15, 22, 13, 12, tzinfo=timezone.utc)
ALL = range(1, 8)


def at(cycle):  # 3 days and about 2 s of orbit drift per cycle
    return T0 + timedelta(days=3 * (cycle - 1), seconds=2 * (cycle - 1))


def group(by_baseline: dict[str, list[int]]) -> dict:
    return {"products": [{"id": f"P{b}{c}", "cycle": c, "baseline": b, "start": at(c).isoformat()}
                         for b, cs in by_baseline.items() for c in cs]}


def entry(cycle, start=None, seconds=117, tec=True):
    s = start or at(cycle) - timedelta(seconds=40)
    return {"raw0s": {"start": s.isoformat(), "end": (s + timedelta(seconds=seconds)).isoformat()},
            "tec": [1] if tec else [], "cycle": cycle}


def start(l1a, l0=ALL, chosen="02", force=False):
    g = group(l1a)
    return start_of(g, l0_cycles_of_frame(g, [entry(c) for c in l0]), chosen, force)


@pytest.mark.parametrize("name, l1a, l0, chosen, force, want", [
    ("full", {"02": ALL}, ALL, "02", False, ("L1A", "02")),
    ("partial", {"02": range(1, 7)}, ALL, "02", False, ("L0", None)),
    ("other baseline", {"01": ALL, "02": range(1, 7)}, ALL, "02", False, ("L1A", "01")),
    ("most recent", {"01": ALL, "03": ALL}, ALL, "02", False, ("L1A", "03")),
    ("mixed", {"01": range(1, 5), "02": range(5, 8)}, ALL, "02", False, ("L0", None)),
    ("force", {"02": ALL}, ALL, "02", True, ("L0", None)),
    ("no L0", {"02": [1, 2]}, [], "02", False, ("L1A", "02")),
    ("one date", {"02": [3]}, [3], "02", False, ("skip", "02")),
])
def test_start_levels(name, l1a, l0, chosen, force, want):
    s = start(l1a, l0, chosen, force)
    assert (s["start"], s["baseline"]) == want


def test_a_chosen_baseline_in_full_that_can_make_a_stack_is_kept():
    s = start({"02": range(1, 7), "01": ALL}, l0=range(1, 7))
    assert (s["start"], s["baseline"], len(s["products"])) == ("L1A", "02", 6)


def test_a_cycle_without_aux_tec_does_not_count():
    g = group({"02": range(1, 7)})
    cycles = l0_cycles_of_frame(g, [entry(c, tec=c != 7) for c in ALL])
    assert start_of(g, cycles, "02", False)["start"] == "L1A"


def test_a_frame_after_midnight_is_found_in_a_raw0s_before_it():
    g = {"products": [{"cycle": 1, "baseline": "02", "start": "2026-09-16T00:00:05+00:00"}]}
    raw = datetime(2026, 9, 15, 23, 59, 40, tzinfo=timezone.utc)
    assert l0_cycles_of_frame(g, [entry(1, start=raw)]) == {1}
    assert l0_cycles_of_frame(g, [entry(1, start=raw.replace(hour=10, minute=0, second=0))]) == set()


def test_the_why_names_the_missing_cycles():
    assert start({"02": range(1, 7)})["why"] == "L1A baseline 02 lacks cycle 7, which L0 has"
    assert start({"02": ALL}, force=True)["why"] == "force_l0"
    assert start({"02": [3]}, l0=[3])["why"] == "a stack needs 2 to 8 dates: L1A has 1 and L0 no more"
    # the baseline with the most L1A cycles is the one named
    assert (start({"01": range(1, 5), "02": range(5, 8)})["why"]
            == "L1A baseline 01 lacks cycles 5, 6, 7, which L0 has")


def test_more_than_8_dates_keep_the_latest_8():
    s = start({"02": range(1, 10)})
    assert [p["cycle"] for p in s["products"]] == list(range(2, 10))


def test_pass_needed():
    foot, aoi = box(10, 0, 11, 2), box(10.2, 0.5, 10.4, 0.7)
    entries = [{"footprint_wkt": foot.wkt}]
    assert pass_needed(entries, None, aoi, False)
    assert not pass_needed(entries, translate(aoi, 0.01), aoi, False)
    assert pass_needed(entries, translate(aoi, 0.05), aoi, False)
    assert pass_needed(entries, foot, aoi, True)


def test_a_baseline_with_fewer_dates_gives_way():
    g = group({"02": ALL, "03": [3]})
    cycles = l0_cycles_of_frame(g, [])
    s = start_of(g, cycles, "02", False)
    assert (s["start"], s["baseline"]) == ("L1A", "02")
    s = start_of(g, cycles, "03", False)
    assert (s["start"], s["baseline"]) == ("L1A", "02")
    g = group({"01": ALL, "03": ALL})
    s = start_of(g, l0_cycles_of_frame(g, []), "02", False)
    assert (s["start"], s["baseline"]) == ("L1A", "03")


@pytest.mark.parametrize("args, kw, want", [
    ((7, 21), {}, (44837, 39773)),
    ((7, 33), {}, (69600, 62500)),
    ((7, 21), {"azf": False, "skp": False}, (19183, 39773)),
    ((7, 21), {"azf32": True, "skp": False}, (21193, 39773)),
    ((3, 21), {"skp32": True}, (18188, 17149)),
    ((2, 20), {"azf": False, "skp32": True}, (12575, 10946)),
])
def test_stack_needs_matches_bps(args, kw, want):
    assert stack_needs(*args, **kw) == want


def test_mean_duration_reads_the_names():
    a = "BIO_S1_SCS__1S_20260915T221322_20260915T221342_T_G01_M05_C01_T029_F001_01_E2RNTI"
    b = "BIO_S1_SCS__1S_20260918T221324_20260918T221345_T_G01_M05_C02_T029_F001_01_E2RNTJ"
    assert mean_duration([a, b]) == 20.5 and mean_duration([a, "not-a-name"]) == 20.5


# --- the L1C plan (Task 5)
FALLBACK = "Try another mission_phase or global_coverage, and check that the coordinates are lon lat."
F17, F18, F19 = (f"{PID}_F{f:03d}" for f in (17, 18, 19))


def beside(strip):
    """An L1A footprint that covers the AOI except for a strip this wide on its east side."""
    return box(-79.9, 6.0, -79.6 - strip, 13.0)


def l1a_of(cycles=ALL, frame=17, geometry=FOOT, secs=20):
    out = [scs(frame=frame, cycle=c, baseline="02", geometry=geometry) for c in cycles]
    for it in out:
        end = datetime.fromisoformat(it["properties"]["start_datetime"]) + timedelta(seconds=secs)
        a = it["id"].split("_")  # the duration is read from the id
        a[6] = end.strftime("%Y%m%dT%H%M%S")
        it["id"] = "_".join(a)
        del it["assets"]["product"]["file:size"]
    return out


def l1c_catalogue(l1a=(), l0=None, later=True, pps=True, **kw):
    cat = l1_catalogue(complete(*ALL) if l0 is None else l0, later, **kw)
    cat.items["BiomassLevel1a"] = list(l1a)
    if pps:
        cat.items["BiomassAux"].append(item(aux_id("AUX_PPS___", "20260101T000000", "20991231T235959")))
    return cat


def l1c_cfg(**kw):
    return l1_cfg(**{"desired_output": "L1C", **kw})


def l1c_plan(l1a=(), cfg=None, **kw):
    return build_l1c_plan(cfg or l1c_cfg(), search=l1c_catalogue(l1a, **kw).search)


def test_full_l1a_starts_from_l1a_and_needs_no_l0():
    p = l1c_plan(l1a_of())
    assert p["passes"] == {} and list(p["l1a"]) == [F17]
    s = p["l1a"][F17]
    assert (s["baseline"], s["frame"], len(s["products"])) == ("02", 17, 7)
    assert p["starts"][F17]["start"] == "L1A"
    assert set(p["aux_candidates"]) == {"AUX_PPS___"} and p["schema"] == 4
    json.dumps(p)


def test_partial_l1a_is_made_from_l0():
    p = l1c_plan(l1a_of(range(1, 7)))
    assert p["starts"][F17]["start"] == "L0" and p["l1a"] == {}
    ps = p["passes"][PID]
    assert ps["skip"] == {} and list(ps["known"]) == ["17"]
    assert set(p["aux_candidates"]) == {"AUX_PPS___", "AUX_INS___", "AUX_PP1___"}


def test_force_l0_makes_every_stack_from_l0_with_known_frames():
    p = l1c_plan(l1a_of() + l1a_of(frame=18), cfg=l1c_cfg(force_l0=True))
    assert p["l1a"] == {} and p["passes"][PID]["skip"] == {}
    assert list(p["passes"][PID]["known"]) == ["17", "18"]


def test_a_pass_covered_by_l1a_in_full_is_not_planned():
    assert l1c_plan(l1a_of(geometry=beside(0.01)))["passes"] == {}
    assert l1c_plan(l1a_of(geometry=beside(0.05)))["passes"] == {}  # its images would lie beside the area
    p = l1c_plan(l1a_of(geometry=NORTH_LACKS))
    assert p["passes"][PID]["skip"] == {"17": F17}


NORTH_LACKS = box(-79.9, 6.0, -79.4, 9.12)  # an L1A footprint that lacks the north of the AOI


def two_units(**kw):
    """One L1A stack of 7 dates of 20 s and one pass of 7 cycles that skips it."""
    return l1c_plan(l1a_of(geometry=NORTH_LACKS), **kw)


def test_l1c_estimates():
    p = two_units()
    buf = NORTH_LACKS.buffer(COVER_TOL)
    n = sum(f.intersection(AOI).difference(buf).area > 0 for f in estimate_frames(FOOT, 117))
    assert n > 0
    entries = p["passes"][PID]["cycles"]
    assert [e["est_runs"] for e in entries] == [n] * 7
    est = p["estimates"]
    assert (est["l1a_stacks"], est["l0_stacks"], est["raw0s"], est["l1_runs"]) == (1, n, 7, 7 * n)
    ram = max(stack_needs(7, 20)[0], stack_needs(7, 33)[0])
    assert est["ram_gb"] == math.ceil(ram / runner.RAM_SHARE / 1024) == 76
    l1a, l0 = 7 * l0plan.SIZE_GB["SCS__1S"], sum(l0plan._l0_products(entries).values())
    gb = l1a + l0 + 2 * l0plan.SIZE_GB["AUX"]
    assert est["download_gb"] == pytest.approx(gb)
    stacking = stack_needs(7, 33)[1] * 2**20 / 1e9
    assert est["disk_gb"] == pytest.approx(2 * max(l1a, l0) + 7 * n * l0plan.RUN_GB + stacking
                                           + (7 + 7 * n) * STA_GB + 5)
    assert est["hours"] == pytest.approx([(7 * n * l0plan.L1_RUN_S[i] + (1 + n) * STA_RUN_S[i]
                                           + gb * 1000 / l0plan.MBPS[i]) / 3600 for i in (0, 1)])


def test_l1c_summary_lists_every_stack_with_its_start():
    west = beside(0.05)
    one = scs(frame=19, baseline="02", geometry=west)  # one date, at a time of day L0 does not have
    one["properties"]["start_datetime"] = "2026-10-27T15:00:00+00:00"
    cat = l1c_catalogue(l1a_of(geometry=west) + l1a_of([1, 2, 3, 4, 5, 7], frame=18) + [one])
    cat.items["BiomassAux"] = [a for a in cat.items["BiomassAux"] if "AUX_TEC____20261114" not in a["id"]]  # C07
    p = build_l1c_plan(l1c_cfg(), search=cat.search)
    est = p["estimates"]
    ids = ", ".join(e["raw0s"]["id"] for e in p["passes"][PID]["cycles"])
    lines = format_l1c_plan(p).splitlines()
    assert lines[:10] == [
        f"L1C: 1 stack(s) from ESA's L1A, about {est['l0_stacks']} made from L0 "
        f"(1 pass, 7 L0 products, about {est['l1_runs']} L1 runs)",
        f"To download: {est['download_gb']:.1f} GB",
        f"Disk needed: {est['disk_gb']:.1f} GB",
        "Memory for stacking: up to 76 GB (with AUX_PPS's heaviest steps on; the run checks the AUX_PPS it chooses)",
        f"Time: about {est['hours'][0]:.1f} to {est['hours'][1]:.1f} hours",
        f"Stack {F17}: from ESA's L1A, baseline 02, 7 dates",
        f"Stack {F18}: from L0 (L1A baseline 02 lacks cycle 6, which L0 has)",
        f"Pass {PID}: {ids} (frames from ESA's L1A: 17)",
        f"Skipped stack {F19}: a stack needs 2 to 8 dates: L1A has 1 and L0 no more",
        f"No AUX_TEC yet for {PID} C07: that date is made only if AUX_PP1 turns the ionospheric calibration off, "
        "and it doesn't count against ESA's L1A.",
    ]
    assert p["skipped"] == [{"stack": F19, "reason": "a stack needs 2 to 8 dates: L1A has 1 and L0 no more"}]


def test_stack_dates_of_l1a_stacks_and_passes():
    p = two_units()
    assert stack_dates(p, F17) == (7, 20.0)
    p["passes"][PID]["cycles"] *= 2  # two L0 frames per cycle
    assert stack_dates(p, PID) == (7, 33.0)


def test_l1c_plan_without_aux_pps_stops():
    with pytest.raises(PlanError) as e:
        l1c_plan(l1a_of(), pps=False)
    assert str(e.value) == "No AUX_PPS___ found in the catalogue."
    with pytest.raises(PlanError) as e:
        l1c_plan(pp1=False)
    assert str(e.value) == "No AUX_PP1___ found in the catalogue."


def test_nothing_to_stack_stops():
    with pytest.raises(PlanError) as e:
        l1c_plan(l0=[])
    assert str(e.value) == ("No TOMOGRAPHIC L1A or L0 found for global_coverage 1 over the area of interest. "
                            + FALLBACK)
    with pytest.raises(PlanError) as e:
        l1c_plan(l1a_of([1, 2]), l0=complete(1, 2), later=False)
    assert str(e.value).endswith(f"(major cycles still being acquired: {PID}, {F17}) {FALLBACK}")


def test_l1c_limits_count_only_units_without_a_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, 10**15))
    p = two_units()
    l1a = 7 * l0plan.SIZE_GB["SCS__1S"]
    l0 = sum(l0plan._l0_products(p["passes"][PID]["cycles"]).values())
    with pytest.raises(PlanError, match=f"download {l1a + l0:.1f} GB"):
        check_l1c_limits(p, l1c_cfg(max_download_gb=1e-9), tmp_path, tmp_path)
    d = tmp_path / "v4.5.0" / "L1C"
    (d / F17).mkdir(parents=True)
    m = json.dumps({"version": "4.5.0", "tag": tag_for("4.5.0")})
    (d / F17 / ".complete").write_text(m)
    with pytest.raises(PlanError, match=f"download {l0:.1f} GB"):
        check_l1c_limits(p, l1c_cfg(max_download_gb=1e-9), tmp_path, tmp_path)
    (d / f".pass_{PID}.complete").write_text(json.dumps(json.loads(m) | {"over": p["inputs"]["aoi"]}))
    check_l1c_limits(p, l1c_cfg(max_download_gb=1e-9), tmp_path, tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10, 10, 1))
    with pytest.raises(PlanError, match="Not enough disk space"):
        check_l1c_limits(p, l1c_cfg(), tmp_path, tmp_path)


def test_a_pass_marker_counts_only_for_its_own_area_and_a_stacks_for_every_area(tmp_path):
    p = two_units()
    stamp = {"version": "4.5.0", "tag": tag_for("4.5.0")}
    for name, area in (("plain", {"over": p["inputs"]["aoi"]}), ("own", {"area": p["inputs"]["aoi"]}),
                       ("other", {"area": FAR.wkt})):
        d = tmp_path / name / "v4.5.0" / "L1C"
        (d / F17).mkdir(parents=True)
        (d / F17 / ".complete").write_text(json.dumps(stamp))
        (d / f".pass_{PID}.complete").write_text(json.dumps(stamp | area))

    def finished(plan):
        return [d for d in ("plain", "own", "other") if l1c_remaining(plan, tmp_path / d, "4.5.0")[0] == 0]
    assert finished(p) == ["plain"] and finished(p | {"tiff": {}}) == ["own"]


def test_a_plain_pass_marker_of_another_area_counts_as_still_to_do(tmp_path):
    p = two_units()
    d = tmp_path / "v4.5.0" / "L1C"
    d.mkdir(parents=True)
    full = l1c_remaining(p, tmp_path, "4.5.0")
    for over in ({"over": FAR.wkt}, {}):  # {}: a marker of release 2026.12.6
        (d / f".pass_{PID}.complete").write_text(json.dumps({"version": "4.5.0", "tag": tag_for("4.5.0")} | over))
        assert l1c_remaining(p, tmp_path, "4.5.0") == full


def test_force_l0_skips_a_frame_without_l0():
    other = l1a_of(frame=18)
    for it in other:  # a time of day no RAW_0S has
        day = it["properties"]["start_datetime"][:10]
        it["properties"]["start_datetime"] = f"{day}T15:00:00+00:00"
    p = l1c_plan(l1a_of() + other, cfg=l1c_cfg(force_l0=True))
    why = "L0 has fewer than 2 dates of this frame"
    assert p["skipped"] == [{"stack": F18, "reason": why}]
    assert p["starts"][F18] == {"start": "skip", "baseline": None, "why": why}
    lines = format_l1c_plan(p).splitlines()
    assert f"Stack {F17}: from L0 (force_l0)" in lines and f"Skipped stack {F18}: {why}" in lines
    assert not any(x.startswith(f"Stack {F18}: from L0") for x in lines)


def test_a_stack_inside_other_frames_l1a_is_skipped():
    p = l1c_plan(l1a_of(geometry=beside(0.01)) + l1a_of(range(1, 7), frame=18))
    why = "its part of the area is inside ESA's L1A of other frames"
    assert p["passes"] == {} and list(p["l1a"]) == [F17]
    assert p["skipped"] == [{"stack": F18, "reason": why}]
    assert p["starts"][F18] == {"start": "skip", "baseline": None, "why": why}


def test_nothing_to_stack_names_the_skipped_stacks():
    with pytest.raises(PlanError) as e:
        l1c_plan(l1a_of([1]), l0=[])
    assert str(e.value) == ("No TOMOGRAPHIC stack can be made for global_coverage 1 over the area of interest: "
                            f"{F17}: a stack needs 2 to 8 dates: L1A has 1 and L0 no more.")


def test_l1c_disk_check_counts_only_units_without_a_marker(tmp_path, monkeypatch):
    def free(gb):
        monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, int(gb * 1e9)))

    p = two_units()
    d = tmp_path / "v4.5.0" / "L1C"
    (d / F17).mkdir(parents=True)
    m = json.dumps({"version": "4.5.0", "tag": tag_for("4.5.0")})
    (d / F17 / ".complete").write_text(m)
    entries = p["passes"][PID]["cycles"]
    runs = sum(e["est_runs"] for e in entries)  # the same number in each of the 7 cycles
    need = (2 * sum(l0plan._l0_products(entries).values()) + runs * l0plan.RUN_GB
            + stack_needs(7, 33)[1] * 2**20 / 1e9 + runs * STA_GB + 5)
    free(6)
    with pytest.raises(PlanError, match=f"Not enough disk space: {need:.1f} GB needed"):
        check_l1c_limits(p, l1c_cfg(), tmp_path, tmp_path)
    free(need + 0.01)
    check_l1c_limits(p, l1c_cfg(), tmp_path, tmp_path)
    (d / f".pass_{PID}.complete").write_text(json.dumps(json.loads(m) | {"over": p["inputs"]["aoi"]}))
    assert p["estimates"]["disk_gb"] > 6
    free(6)
    check_l1c_limits(p, l1c_cfg(), tmp_path, tmp_path)


def test_a_pass_with_one_cycle_is_not_planned():
    with pytest.raises(PlanError) as e:
        l1c_plan(l0=complete(1))
    assert str(e.value) == ("No TOMOGRAPHIC stack can be made for global_coverage 1 over the area of interest: "
                            f"Pass {PID} left out: L0 has 1 date of it, and a stack needs 2 to 8.")
    p = l1c_plan(l1a_of(geometry=beside(0.05)), l0=complete(1))
    assert p["passes"] == {} and list(p["l1a"]) == [F17]
    line = f"Pass {PID} left out: L0 has 1 date of it, and a stack needs 2 to 8."
    assert p["warnings"] == [line] and f"Warning: {line}" in format_l1c_plan(p).splitlines()


def test_a_pass_beside_the_area_makes_no_stack():
    line = f"Pass {PID} left out: its images lie beside the area."
    # ESA has frame 27 over the area, which no slice of this pass makes (slice 4 makes 16 to 20), with a date less
    l1a = l1a_of(range(1, 7), frame=27)
    with pytest.raises(PlanError) as e:
        l1c_plan(l1a)
    assert str(e.value) == ("No TOMOGRAPHIC stack can be made for global_coverage 1 over the area of interest: "
                            f"{PID}_F027: its part of the area is inside ESA's L1A of other frames; {line[:-1]}.")
    p = l1c_plan(l1a + l1a_of(frame=28, geometry=beside(0.05)))
    assert p["passes"] == {} and list(p["l1a"]) == [f"{PID}_F028"] and p["warnings"] == [line]
    why = "its part of the area is inside ESA's L1A of other frames"
    assert p["skipped"] == [{"stack": f"{PID}_F027", "reason": why}]
    assert list(l1c_plan(l1a, cfg=l1c_cfg(force_l0=True))["passes"]) == [PID]


def test_why_no_stack_was_found():
    junk = {**scs(), "id": "junk_l1a"}
    other = complete(1, phase="I")
    with pytest.raises(PlanError) as e:
        l1c_plan([junk], l0=other)
    assert str(e.value) == ("No TOMOGRAPHIC L1A or L0 found for global_coverage 1 over the area of interest. "
                            "There is INTERFEROMETRIC data there: try mission_phase=INTERFEROMETRIC. "
                            "1 product name was not understood, for example junk_l1a.")
    bad = {**complete(1)[0], "id": "junk_l0"}
    with pytest.raises(PlanError) as e:
        l1c_plan(l1a_of([1]) + [junk], l0=[bad])
    assert str(e.value) == ("No TOMOGRAPHIC stack can be made for global_coverage 1 over the area of interest: "
                            f"{F17}: a stack needs 2 to 8 dates: L1A has 1 and L0 no more. "
                            "2 product names were not understood, for example junk_l0.")
