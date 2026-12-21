"""L1C planning: where each stack starts (spec 6.13, delivery 2)."""
from shapely import wkt
from shapely.ops import unary_union

from bpsrun import catalogue

TOD_MARGIN_S = 15  # the orbit drifts about 2 s per cycle
COVER_TOL = 0.02  # degrees, about 2 km: tune on MAAP
MIN_DATES, MAX_DATES = 2, 8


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
