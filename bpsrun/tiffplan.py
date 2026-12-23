"""tiff_only: the products that cover the area, newest first, and the level they come from: ESA's products of the chosen
output, else what BPS can make from the level below (design 2026-12-22, sections 5.2 to 5.4)."""
from __future__ import annotations

import math
from operator import itemgetter

from shapely import intersection_all, wkt
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, shape
from shapely.ops import unary_union

from bpsrun import catalogue, l0plan
from bpsrun.l1crun import OVERLAP_MIN

COVERED = 0.999  # the area counts as covered from this share
ADDS = 0.001  # a product is used when it adds this share of the area
GAIN = 0.01  # a second direction, or the level below, must add more than this
KM = {"L1A": 3, "L1B": 3, "L1C": 6}  # what ESA's products lack inside their catalogue footprint, per side
NEAR_KM, FAR_KM = 5, 18  # what the L0 footprints have too much on the near and the far side of the swath
SOURCE = {"L0": ("BiomassLevel0", "RAW__0S"), "L1A": ("BiomassLevel1a", "SCS__1S"),
          "L1B": ("BiomassLevel1b", "DGM__1S"), "L1C": ("BiomassLevel1c", "STA__1S")}


def _whole(fp):
    """A footprint that the catalogue splits at the 180th meridian: whole again, on both sides of it."""
    if isinstance(fp, MultiPolygon):
        return unary_union([fp, translate(fp, 360), translate(fp, -360)])
    return fp


def narrow(fp, west_km: float, east_km: float):
    """The footprint without this much of its west and east sides."""
    k = 111.32 * math.cos(math.radians(fp.centroid.y))  # km per degree of longitude
    return fp.intersection(translate(fp, west_km / k)).intersection(translate(fp, -east_km / k))


def share(units: list[dict], aoi) -> float:
    """The part of the area on the units' ground."""
    return unary_union([u["ground"] for u in units]).intersection(aoi).area / aoi.area if units else 0.0


def _grouped(units: list[dict], *keys) -> list[list[dict]]:
    """The units by these keys, each group oldest first, the group with the newest unit first."""
    out = {}
    for u in sorted(units, key=itemgetter("start")):
        out.setdefault(tuple(u[k] for k in keys), []).append(u)
    return sorted(out.values(), key=lambda g: g[-1]["start"], reverse=True)


def _without_needless(units: list[dict], aoi) -> list[dict]:
    """The units, oldest first, without those whose ground the others cover, the oldest dropped first."""
    units, all_of_it = sorted(units, key=itemgetter("start")), share(units, aoi)
    least = COVERED if all_of_it >= COVERED else all_of_it - ADDS
    for u in list(units):
        rest = [x for x in units if x is not u]
        if rest and share(rest, aoi) >= least:
            units = rest
    return units


def _join(units: list[dict], aoi) -> list[dict]:
    """The newest date of each pass, newest pass first, then the older dates that fill most of what is missing."""
    newest, older, seen, used, left = [], [], set(), [], aoi
    for date in _grouped(units, "pass", "date"):
        (older if date[0]["pass"] in seen else newest).extend(date)
        seen.add(date[0]["pass"])
    for u in newest:
        if left.intersection(u["ground"]).area >= ADDS * aoi.area:
            used.append(u)
            left = left.difference(u["ground"])
    while older and left.area > (1 - COVERED) * aoi.area:
        u = max(older, key=lambda u: left.intersection(u["ground"]).area)
        if left.intersection(u["ground"]).area < ADDS * aoi.area:
            break
        used.append(u)
        left = left.difference(u["ground"])
        older = [x for x in older if x is not u]
    return _without_needless(used, aoi)


def choose(units: list[dict], aoi) -> list[dict]:
    """The units to use, oldest first: the newest acquisition that covers the area alone, else passes joined, of one
    direction when it covers the area or when both together add less than GAIN."""
    units = [u for u in units if u["ground"].intersects(aoi)]  # one beside the area is not its pass's newest date
    for one in _grouped(units, "acquisition"):
        if share(one, aoi) >= COVERED:
            return _without_needless(one, aoi)
    ways = [_join([u for u in units if u["direction"] == d], aoi) for d in ("ascending", "descending")]
    if full := [w for w in ways if share(w, aoi) >= COVERED]:
        return max(full, key=lambda w: w[-1]["start"])
    best, both = max(ways, key=lambda w: share(w, aoi)), _join(units, aoi)
    return both if share(both, aoi) >= share(best, aoi) + GAIN else best


def _records(cfg, level: str, search, dropped: set, margin: float = 0.1) -> list[dict]:
    """The level's products in the area's box widened by margin degrees: parse_id dicts with what the choice needs."""
    (collection, ptype), (x0, y0, x1, y1) = SOURCE[level], cfg.aoi.bounds
    # MAAP refuses a box beyond these limits
    box = max(x0 - margin, -180), max(y0 - margin, -90), min(x1 + margin, 180), min(y1 + margin, 90)
    out = []
    for sw in ("S1", "S2", "S3"):
        for it in search(collection, catalogue.l0_filter(sw, cfg.global_coverage, ptype=ptype), bbox=box):
            try:
                r = catalogue.parse_id(it["id"], drift=True)
            except ValueError:
                dropped.add(it["id"])
                continue
            if r["frame"] is None:  # "F___": listed, as find_l1a does
                dropped.add(it["id"])
                continue
            if r["phase"] != l0plan.PHASE_LETTER[cfg.mission_phase] or not it.get("geometry"):
                continue
            p = it["properties"]
            pid = l0plan.pass_id(r["swath"], r["gc"], r["mc"], r["track"])
            if not r["cycle"]:  # orbit drift: each date is a pass, so it never makes a stack
                pid += f"_DR{r['start']:%Y%m%d}"
            out.append(r | {"id": it["id"], "item": it, "pass": pid, "date": r["cycle"],
                            "full": _whole(shape(it["geometry"])),
                            "direction": p.get("sat:orbit_state") or "unknown",
                            "acquisition": p.get("eopf:datatake_id") or f"{pid}_{r['cycle']}",
                            "version": next(iter((p.get("processing:software") or {}).values()), None) or "unknown"})
    return sorted(out, key=itemgetter("id"))  # so that every later tie breaks the same way


def _products(records: list[dict], baseline: str, km: float) -> list[dict]:
    """ESA's L1A or L1B: per date and frame the chosen baseline, else the highest, then the newest creation."""
    best = {}
    for r in sorted(records, key=lambda r: (r["baseline"] == baseline, r["baseline"], r["gen"])):
        best[r["pass"], r["date"], r["frame"]] = r
    return [r | {"ground": narrow(r["full"], km, km)} for r in best.values()]


def _one_acquisition_per_pass(stacks: list[dict]) -> list[dict]:
    """The frames of a pass may end on different dates: the newest of them stands for the pass."""
    for g in _grouped(stacks, "pass"):
        for u in g:
            u["acquisition"] = g[-1]["acquisition"]
    return stacks


def _stacks(records: list[dict], baseline: str, limits: tuple[int, int], km: float) -> list[dict]:
    """One stack per pass and frame, of one baseline and one BPS version: the chosen baseline if it has enough dates,
    else the most dates. First each set loses the dates that overlap one of them by less than OVERLAP_MIN: the one that
    most others overlap, the newest of equals."""
    frames, out = {}, []
    for r in sorted(records, key=itemgetter("gen")):
        sets = frames.setdefault((r["pass"], r["frame"]), {})
        sets.setdefault((r["baseline"], r["version"]), {})[r["cycle"]] = r
    for sets in frames.values():
        for k, by_cycle in sets.items():
            dates = sorted(by_cycle.values(), key=itemgetter("start"), reverse=True)
            fits = [[r for r in dates if r["full"].intersection(ref["full"]).area
                     >= OVERLAP_MIN * min(r["full"].area, ref["full"].area)] for ref in dates]
            sets[k] = max(fits, key=len)
        k = max(sets, key=lambda k: (k[0] == baseline and len(sets[k]) >= limits[0], len(sets[k]), k))
        dates = sets[k][:limits[1]][::-1]
        if len(dates) >= limits[0] and (common := intersection_all([r["full"] for r in dates])).area:
            out.append(dates[-1] | {"date": 0, "full": common, "ground": narrow(common, km, km), "dates": dates})
    return _one_acquisition_per_pass(out)


def _l0_ground(u: dict, l1a: list[dict]) -> dict:
    """What BPS gives from the L0 slice u. frames: number -> footprint, of the date nearest to u's, of ESA's L1A frames
    that u makes (slice n makes frames 5n - 4 to 5n) and holds at least half of. guess: where no L1A of this flight
    touches the slice, its footprint without its too wide sides (Biomass looks left: far is west when ascending).
    ground: both."""
    frames = {}
    for r in sorted(l1a, key=lambda r: -abs(r["cycle"] - u["date"])):
        if (r["swath"], r["mc"], r["track"], (r["frame"] + 4) // 5) == (u["swath"], u["mc"], u["track"], u["frame"]):
            fp = shape(r["item"]["geometry"])  # as the catalogue has it: split at the 180th meridian, one frame's area
            if fp.intersection(u["full"]).area >= 0.5 * fp.area:
                frames[r["frame"]] = r["full"]
    seen = [r["full"] for r in l1a
            if (r["swath"], r["mc"], r["direction"]) == (u["swath"], u["mc"], u["direction"])
            and r["full"].intersects(u["full"])]
    sides = (FAR_KM, NEAR_KM) if u["direction"] == "ascending" else (NEAR_KM, FAR_KM)
    guess = narrow(u["full"], *sides).difference(unary_union(seen))
    known = [narrow(fp, KM["L1A"], KM["L1A"]) for fp in frames.values()]
    return {"frames": frames, "guess": guess, "ground": unary_union([guess, *known])}


def decide(cfg, search=catalogue.search) -> dict:
    """The level to use and its units: the first level that covers the area, else the one that covers most. A level
    below counts only when it has more than GAIN of the area that the units above (ESA's products, or stacks of enough
    dates) cannot deliver, or when nothing above gives data over the area."""
    aoi, out, dropped = cfg.aoi, cfg.desired_output, set()
    best, shares, above = {"level": "L0", "units": [], "share": 0.0, "found": None}, [], []

    def gains(units):
        # of the same pass what is above counts with its full footprint: making that pass again gives no new ground
        new = unary_union([u["ground"].difference(unary_union([a["full"] for a in above if a["pass"] == u["pass"]]))
                           for u in units])
        return new.intersection(aoi).difference(unary_union([a["ground"] for a in above])).area > GAIN * aoi.area

    for level in [] if cfg.force_l0 else ["L1C", "L1A"] if out == "L1C" else [out]:
        records = _records(cfg, level, search, dropped)
        name = f"ESA's {level}" if level == out else "stacks from ESA's L1A"
        units = (_stacks(records, cfg.baseline, cfg.date_limits, KM[level]) if out == "L1C"
                 else _products(records, cfg.baseline, KM[level]))
        chosen = choose(units, aoi)
        shares.append((name, share(chosen, aoi)))
        if not best["units"] or (shares[-1][1] > best["share"] and gains(units)):
            best = {"level": name, "units": chosen, "share": shares[-1][1], "all": units, "found": None}
        if best["share"] >= COVERED:
            return best | {"shares": shares, "dropped_ids": sorted(dropped)}
        above += units
    # orbit drifts fly other orbits: their L1A says nothing about a slice, and find_passes reads no drift slice
    l1a = [r for r in _records(cfg, "L1A", search, dropped, margin=0.5) if r["cycle"]]
    if best["units"]:  # L0: a look at the footprints first, because find_passes asks the catalogue about 100 times
        look = [r | _l0_ground(r, l1a)
                for r in _records(cfg, "L0", search, set()) if r["cycle"]]
        if not gains(look):
            return best | {"shares": shares + [("L0", None)], "dropped_ids": sorted(dropped)}
    found = l0plan.find_passes(aoi, cfg.mission_phase, cfg.global_coverage, cfg.baseline, search=search, tiff=True)
    units = []
    for pid, ps in found["passes"].items():
        for e in ps["cycles"]:
            fp = _whole(wkt.loads(e["footprint_wkt"]))
            u = {"pass": pid, "swath": ps["swath"], "mc": ps["major"], "track": ps["track"], "frame": e["l0_frame"],
                 "date": e["cycle"], "direction": e["direction"], "start": catalogue._utc(e["raw0s"]["start"]),
                 "acquisition": e["acquisition"], "full": fp, "dates": [e]}
            units.append(u | _l0_ground(u, l1a))
    if out == "L1C":
        (least, most), singles, units = cfg.date_limits, units, []
        # the newest dates of the pass, not of each L0 frame: BPS joins the dates of all its L0 frames in one stack
        newest = {g[0]["pass"]: sorted({u["date"] for u in g})[-most:] for g in _grouped(singles, "pass")}
        for g in _grouped([u for u in singles if u["date"] in newest[u["pass"]]], "pass", "frame"):
            if len(g) >= least and (ground := intersection_all([u["ground"] for u in g])).area:
                units.append(g[-1] | {"date": 0, "ground": ground, "dates": [e for u in g for e in u["dates"]]})
        _one_acquisition_per_pass(units)
    chosen = choose(units, aoi)
    # where a slice and the one flown just before or after it (117 s long, 95 s apart) guess the same ground, the
    # footprints do not tell which of them gives the frame: both
    chosen = sorted(chosen + [u for u in units if u not in chosen and any(
        abs((u["start"] - c["start"]).total_seconds()) < 120
        and u["guess"].intersection(c["guess"]).intersection(aoi).area >= ADDS * aoi.area for c in chosen)],
        key=itemgetter("start"))
    shares.append(("L0", share(chosen, aoi)))
    if not best["units"] or (shares[-1][1] > best["share"] and gains(units)):
        best = {"level": "L0", "units": chosen, "share": shares[-1][1], "all": units, "found": found, "l1a": l1a}
    return best | {"shares": shares, "dropped_ids": sorted({*dropped, *found["dropped_ids"]})}
