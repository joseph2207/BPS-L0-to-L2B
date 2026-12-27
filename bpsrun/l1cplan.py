"""L1C planning: where each stack starts, and what stacking it needs (spec 6.13, delivery 2)."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from shapely import wkt
from shapely.ops import unary_union

from bpsrun import catalogue, l0plan
from bpsrun.config import MAX_DATES, MIN_DATES
from bpsrun.frames import estimate_frames
from bpsrun.plan import SCHEMA, PlanError, inputs_hash
from bpsrun.runner import RAM_SHARE
from bpsrun.versions import tag_for

TOD_MARGIN_S = 15  # the orbit drifts about 2 s per cycle
COVER_TOL = 0.02  # degrees, about 2 km: tune on MAAP
STA_UNKNOWN_S = 33.0  # longest merged frame: 21 s + 12 s
NOMINAL_S = 21.0  # BPS's NOMINAL_SWATH_DURATION
STA_GB = l0plan.SIZE_GB["STA__1S"]  # per STA__1S (design section 4: 0.47 to 0.50 GB)
STA_RUN_S = (480, 1800)  # seconds per stack, fast and slow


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
    has every cycle L0 has, else the most recent that does; else L0. Unless the chosen one has every cycle L0 has
    and MIN_DATES dates, a baseline with a strict subset of another's cycles gives way. A stack never mixes
    baselines."""
    def from_l0(why):
        return {"start": "L0", "baseline": None, "products": [], "why": why}

    if force_l0:
        return from_l0("force_l0")
    have = {}
    for p in group["products"]:
        have.setdefault(p["baseline"], set()).add(p["cycle"])
    full = [b for b, cycles in have.items() if l0_cycles <= cycles]
    if not full:
        b = max(have, key=lambda b: (len(have[b]), int(b)))
        missing = sorted(l0_cycles - have[b])
        return from_l0(f"L1A baseline {b} lacks cycle{'s' if len(missing) > 1 else ''} "
                       f"{', '.join(map(str, missing))}, which L0 has")
    b = baseline
    if b not in full or len(have[b]) < MIN_DATES:
        full = [b for b in full if not any(have[b] < have[o] for o in full)]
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


def stack_dates(plan: dict, uid: str) -> tuple[int, float]:
    """(dates, frame duration) of the stacks of a unit: an L1A stack's id, or a pass id."""
    if uid in plan["l1a"]:
        ids = [p["id"] for p in plan["l1a"][uid]["products"]]
        return len(ids), mean_duration(ids)
    return len({e["cycle"] for e in plan["passes"][uid]["cycles"]}), STA_UNKNOWN_S


def _l1a_gb(stack: dict) -> float:
    return sum(l0plan._gb(p, "SCS__1S") for p in stack["products"])


def _l0_stacks(ps: dict) -> int:
    """The stacks a pass is estimated to make: the most estimated runs in one cycle."""
    per_cycle = {}
    for e in ps["cycles"]:
        per_cycle[e["cycle"]] = per_cycle.get(e["cycle"], 0) + e["est_runs"]
    return max(per_cycle.values())


def _disk_gb(passes: dict, l1a: dict) -> float:
    """The disk these units need: twice the largest download, the largest pass's L1 runs, the largest stacking and
    every STA__1S."""
    plan = {"passes": passes, "l1a": l1a}
    units = {uid: stack_dates(plan, uid) for uid in (*l1a, *passes)}
    largest = max([_l1a_gb(s) for s in l1a.values()]
                  + [sum(l0plan._l0_products(ps["cycles"]).values()) for ps in passes.values()], default=0)
    pass_runs = max((sum(e["est_runs"] for e in ps["cycles"]) for ps in passes.values()), default=0)
    stacking = max((stack_needs(*d)[1] for d in units.values()), default=0) * 2**20 / 1e9  # BPS counts MiB
    stas = sum(units[s][0] for s in l1a) + sum(units[p][0] * _l0_stacks(ps) for p, ps in passes.items())
    return 2 * largest + pass_runs * l0plan.RUN_GB + stacking + stas * STA_GB + 5


def _estimates(cfg, passes: dict, l1a: dict, covered: dict) -> dict:
    """covered: pass id -> the footprint of the L1A used as it is over that pass, or None. Sets each entry's
    est_frames and est_runs."""
    for pid, ps in passes.items():
        done = covered[pid].buffer(COVER_TOL) if covered[pid] is not None else None
        for e in ps["cycles"]:
            slices = estimate_frames(wkt.loads(e["footprint_wkt"]), l0plan._slice_s(e))
            todo = [f.intersection(cfg.aoi) for f in slices if f.intersects(cfg.aoi)]
            if done is not None:
                todo = [f for f in todo if f.difference(done).area > 0]
            e["est_frames"], e["est_runs"] = len(slices), len(todo)
    return l1c_estimates(passes, l1a)


def l1c_estimates(passes: dict, l1a: dict) -> dict:
    """What these L1A stacks and passes take, from the entries' est_runs."""
    plan = {"passes": passes, "l1a": l1a}
    entries = [e for ps in passes.values() for e in ps["cycles"]]
    runs, l0_stacks = sum(e["est_runs"] for e in entries), sum(map(_l0_stacks, passes.values()))
    gb = sum(map(_l1a_gb, l1a.values()))
    if passes:
        gb += sum(l0plan._l0_products(entries).values()) + 2 * l0plan.SIZE_GB["AUX"]
    ram = max(stack_needs(*stack_dates(plan, uid))[0] for uid in (*l1a, *passes))
    return {"l1a_stacks": len(l1a), "l0_stacks": l0_stacks, "raw0s": len({e["raw0s"]["id"] for e in entries}),
            "l1_runs": runs, "download_gb": gb, "ram_gb": math.ceil(ram / RAM_SHARE / 1024),
            "disk_gb": _disk_gb(passes, l1a),
            "hours": [(runs * l0plan.L1_RUN_S[i] + (len(l1a) + l0_stacks) * STA_RUN_S[i]
                       + gb * 1000 / l0plan.MBPS[i]) / 3600 for i in (0, 1)]}


def build_l1c_plan(cfg, search=catalogue.search) -> dict:
    found = l0plan.find_passes(cfg.aoi, cfg.mission_phase, cfg.global_coverage, cfg.baseline, search=search)
    seen = l0plan.find_l1a(cfg.aoi, cfg.mission_phase, cfg.global_coverage, search=search)
    l1a, starts, skipped, incomplete, done = {}, {}, [], list(found["incomplete"]), {}
    from_l0 = {}  # stack id -> (pass id, the number of cycles in which L0 has its frame)
    for sid, g in seen["groups"].items():
        if not g["over_aoi"]:
            continue
        if not g["complete"]:
            incomplete.append({"stack": sid, "cycles": sorted({p["cycle"] for p in g["products"]}),
                               "newest": max((p["start"] for p in g["products"]), key=catalogue._utc)})
            continue
        pid = l0plan.pass_id(g["swath"], g["coverage"], g["major"], g["track"])
        entries = found["passes"].get(pid, {}).get("cycles", [])
        cycles = l0_cycles_of_frame(g, entries)
        s = start_of(g, cycles, cfg.baseline, cfg.force_l0)
        starts[sid] = {k: s[k] for k in ("start", "baseline", "why")}
        if s["start"] == "L0":
            from_l0[sid] = pid, len(cycles)
            continue
        done.setdefault(pid, {})[str(g["frame"])] = sid
        if s["start"] == "skip":
            skipped.append({"stack": sid, "reason": s["why"]})
        else:
            l1a[sid] = {k: g[k] for k in ("swath", "coverage", "major", "track", "frame", "footprint_wkt")}
            l1a[sid] |= {"baseline": s["baseline"], "products": s["products"]}
    passes, covered, short = {}, {}, []
    for pid, ps in found["passes"].items():
        skip = done.get(pid, {})
        feet = [wkt.loads(seen["groups"][sid]["footprint_wkt"]) for sid in skip.values()]
        area = unary_union(feet) if feet else None
        if pass_needed(ps["cycles"], area, cfg.aoi, cfg.force_l0):
            if (n := len({e["cycle"] for e in ps["cycles"]})) < MIN_DATES:
                short.append(f"Pass {pid} left out: L0 has {n} date of it, and a stack needs 2 to 8.")
                continue
            passes[pid] = ps | {"skip": skip, "known": l0plan.known_footprints(seen["groups"], ps)}
            covered[pid] = area
    if not cfg.force_l0:
        short += l0plan.drop_useless(passes, seen["groups"], cfg.aoi)
    for sid, (pid, n) in from_l0.items():  # no stack is "from L0" unless a planned pass can make it
        if n < MIN_DATES:
            why = f"L0 has fewer than {MIN_DATES} dates of this frame"
        elif pid not in passes:
            why = "its part of the area is inside ESA's L1A of other frames"
        else:
            continue
        starts[sid] = {"start": "skip", "baseline": None, "why": why}
        skipped.append({"stack": sid, "reason": why})
    dropped = sorted({*found["dropped_ids"], *seen["dropped_ids"]})
    if not l1a and not passes:
        msg = (f"No {cfg.mission_phase} L1A or L0 found for global_coverage {cfg.global_coverage} "
               "over the area of interest.")
        if skipped or short:
            why = [f"{x['stack']}: {x['reason']}" for x in skipped] + [w.rstrip(".") for w in short]
            msg = (f"No {cfg.mission_phase} stack can be made for global_coverage {cfg.global_coverage} over the area "
                   "of interest: " + "; ".join(why) + ".")
        if incomplete:
            msg += (" (major cycles still being acquired: "
                    + ", ".join(sorted({i.get("stack") or i["pass"] for i in incomplete})) + ")")
        says = found | {"dropped_ids": dropped}
        # the lines of skipped and short are reasons themselves: no hint after them
        raise PlanError(l0plan.reasons(says, [msg]) if skipped or short else f"{msg} {l0plan.reasons(says)}")
    cands = l0plan.aux_candidates(["AUX_PPS___"], search)
    if passes:
        cands |= l0plan.aux_candidates(["AUX_INS___", "AUX_PP1___"], search)
    return {"schema": SCHEMA, "inputs_hash": inputs_hash(cfg), "inputs": cfg.public_dict(),
            "searched_at": datetime.now(timezone.utc).isoformat(), "passes": passes, "l1a": l1a, "starts": starts,
            "skipped": skipped, "left_out": found["left_out"], "incomplete": incomplete,
            "dropped_ids": dropped, "warnings": found["warnings"] + short,
            "aux_candidates": cands, "estimates": _estimates(cfg, passes, l1a, covered)}


def format_l1c_plan(plan) -> str:
    est, passes = plan["estimates"], plan["passes"]
    L = [f"L1C: {est['l1a_stacks']} stack(s) from ESA's L1A, about {est['l0_stacks']} made from L0 "
         f"({len(passes)} pass{'' if len(passes) == 1 else 'es'}, {est['raw0s']} L0 products, "
         f"about {est['l1_runs']} L1 runs)",
         f"To download: {est['download_gb']:.1f} GB", f"Disk needed: {est['disk_gb']:.1f} GB",
         f"Memory for stacking: up to {est['ram_gb']} GB (with AUX_PPS's heaviest steps on; "
         "the run checks the AUX_PPS it chooses)",
         f"Time: about {est['hours'][0]:.1f} to {est['hours'][1]:.1f} hours"]
    for sid, s in plan["starts"].items():
        if s["start"] == "L1A":
            L.append(f"Stack {sid}: from ESA's L1A, baseline {s['baseline']}, "
                     f"{len(plan['l1a'][sid]['products'])} dates")
        elif s["start"] == "L0":
            L.append(f"Stack {sid}: from L0 ({s['why']})")
    for pid, ps in passes.items():
        have = sorted(int(f) for f, sid in ps["skip"].items() if sid in plan["l1a"])
        L.append(f"Pass {pid}: " + ", ".join(e["raw0s"]["id"] for e in ps["cycles"])
                 + (f" (frames from ESA's L1A: {', '.join(map(str, have))})" if have else ""))
    L += [f"Skipped stack {x['stack']}: {x['reason']}" for x in plan["skipped"]]
    no_tec = sorted({(pid, e["cycle"]) for pid, ps in passes.items() for e in ps["cycles"] if not e["tec"]})
    if no_tec:
        L.append("No AUX_TEC yet for " + ", ".join(f"{pid} C{c:02d}" for pid, c in no_tec) + ": that date is made "
                 "only if AUX_PP1 turns the ionospheric calibration off, and it doesn't count against ESA's L1A.")
    return "\n".join(L + l0plan.plan_notes(plan))


def _marked(path: Path, version: str, area: dict = {}) -> bool:
    """True when the unit's marker (written by the L1C run) is of this version, its tag and area."""
    try:
        m = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return (isinstance(m, dict) and m.get("version") == version and m.get("tag") == tag_for(version)
            and all(m.get(k) == v for k, v in area.items()))


def l1c_remaining(plan, out_dir: Path, version: str) -> tuple[float, float]:
    """(GB still to download, GB of disk) for the stacks and passes without a valid marker."""
    d = Path(out_dir) / f"v{version}" / "L1C"
    l1a = {sid: s for sid, s in plan["l1a"].items() if not _marked(d / sid / ".complete", version)}
    passes = {pid: ps for pid, ps in plan["passes"].items()
              if not _marked(d / f".pass_{pid}.complete", version, l0plan.marker_area(plan))}
    # a product shared by several passes is downloaded once
    entries = [e for ps in passes.values() for e in ps["cycles"]]
    rem = sum(map(_l1a_gb, l1a.values())) + sum(l0plan._l0_products(entries).values())
    return rem, _disk_gb(passes, l1a)


def check_l1c_limits(plan, cfg, in_dir: Path, out_dir: Path) -> None:
    l0plan.refuse_over_limits(*l1c_remaining(plan, out_dir, cfg.bps_version), cfg, in_dir)
