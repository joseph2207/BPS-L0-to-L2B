from datetime import datetime, timedelta, timezone

import pytest
from shapely.affinity import translate
from shapely.geometry import box

from bpsrun.l1cplan import l0_cycles_of_frame, mean_duration, pass_needed, stack_needs, start_of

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
