"""L1C planning: where each stack starts, and what stacking it needs (spec 6.13, delivery 2)."""
import math

from shapely import wkt
from shapely.ops import unary_union

from bpsrun import catalogue

TOD_MARGIN_S = 15  # the orbit drifts about 2 s per cycle
COVER_TOL = 0.02  # degrees, about 2 km: tune on MAAP
MIN_DATES, MAX_DATES = 2, 8
STA_UNKNOWN_S = 33.0  # longest merged frame: 21 s + 12 s
NOMINAL_S = 21.0  # BPS's NOMINAL_SWATH_DURATION


def l0_cycles_of_frame(group: dict, entries: list[dict]) -> set[int]:
    """The cycles in which L0 has the group's frame: an entry with AUX_TEC whose RAW_0S, widened by TOD_MARGIN_S on
    each side, holds the start time of day of one of the group's products."""
    times = [catalogue._utc(p["start"]) for p in group["products"]]
    cycles = set()
    for e in entries:
        lo, hi = (catalogue._utc(e["raw0s"][k]) for k in ("start", "end"))
        width = (hi - lo).total_seconds() + 2 * TOD_MARGIN_S
        if e["tec"] and any(((t - lo).total_seconds() + TOD_MARGIN_S) % 86400 <= width for t in times):
            cycles.add(e["cycle"])
    return cycles


def start_of(group: dict, l0_cycles: set[int], baseline: str, force_l0: bool) -> dict:
    """{"start": "L1A" | "L0" | "skip", "baseline", "products", "why"}: the L1A of one baseline, the chosen one if it
    has every cycle L0 has, else the most recent that does; else L0. A baseline with a strict subset of another's
    cycles gives way. A stack never mixes baselines."""
    def from_l0(why):
        return {"start": "L0", "baseline": None, "products": [], "why": why}

    if force_l0:
        return from_l0("force_l0")
    have = {}
    for p in group["products"]:
        have.setdefault(p["baseline"], set()).add(p["cycle"])
    full = [b for b, cycles in have.items() if l0_cycles <= cycles]
    full = [b for b in full if not any(have[b] < have[o] for o in full)]
    if not full:
        b = max(have, key=lambda b: (len(have[b]), int(b)))
        missing = sorted(l0_cycles - have[b])
        return from_l0(f"L1A baseline {b} lacks cycle{'s' if len(missing) > 1 else ''} "
                       f"{', '.join(map(str, missing))}, which L0 has")
    b = baseline if baseline in full else max(full, key=int)
    dates = sorted(have[b])[-MAX_DATES:]
    products = [p for p in group["products"] if p["baseline"] == b and p["cycle"] in dates]
    if len(dates) < MIN_DATES:
        return {"start": "skip", "baseline": b, "products": products,
                "why": f"a stack needs {MIN_DATES} to {MAX_DATES} dates: L1A has {len(dates)} and L0 no more"}
    return {"start": "L1A", "baseline": b, "products": products, "why": f"L1A baseline {b} is in full"}


def pass_needed(entries: list[dict], covered, aoi, force_l0: bool) -> bool:
    """Is part of the AOI inside the pass's L0 footprints further than COVER_TOL from `covered` (the L1A used as it is,
    or None)?"""
    if force_l0:
        return True
    todo = unary_union([wkt.loads(e["footprint_wkt"]) for e in entries]).intersection(aoi)
    if covered is not None:
        todo = todo.difference(covered.buffer(COVER_TOL))
    return todo.area > 0


def stack_needs(n: int, duration_s: float, azf: bool = True, azf32: bool = False, skp: bool = True,
                skp32: bool = False) -> tuple[int, int]:
    """(RAM MB, disk MB) STA_P asks for n dates of duration_s: the formulas of BPS's
    bps/stack_processor/utils/memorycheck.py, which buildcheck compares with each version's own."""
    def ram(per_date, base):
        return 1500 + (per_date * n + base) * duration_s / 29.0

    loads = [ram(2599.2857, 2747.8571), ram(437.5, 7923.9286), ram(2719.6429, 5381.7857)]  # preproc, coreg, export
    if azf:
        loads.append(ram(2423.5714, 10229.2857) if azf32 else ram(3192.0, 13468.0))
    if skp:
        loads.append(ram(4895.0, 6267.8571) if skp32 else ram(7325.0, 8570.0))
    disk = (5142.8571 * n + 250  # working dir
            + (1234.3334 + 100) * n  # L1A
            + (1233.3334 + 100) * n  # L1C
            ) * duration_s / 29.0
    return math.ceil(max(loads)), math.ceil(disk)


def mean_duration(ids: list[str]) -> float:
    """The frame duration BPS forecasts with: the mean of stop minus start of the ids, NOMINAL_S where one does not
    parse."""
    def seconds(pid):
        try:
            p = catalogue.parse_id(pid)
        except ValueError:
            return NOMINAL_S
        return (p["stop"] - p["start"]).total_seconds()

    return sum(map(seconds, ids)) / len(ids)
