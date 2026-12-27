"""tiff_only: the images of the area, newest on top: ESA's products of the chosen output and what BPS makes from the
levels below where ESA lacks ground (design 2026-12-26, 4.1 and 4.2; else 2026-12-22, 5.2 to 5.4). Then the plan: what
the runs read of that choice, its limits and its text."""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from functools import partial
from operator import itemgetter
from pathlib import Path

from shapely import intersection_all, wkt
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, shape
from shapely.ops import unary_union

from bpsrun import catalogue, download, l0plan, l1cplan
from bpsrun.frames import estimate_frames, slice_footprint
from bpsrun.l0plan import FAR_KM, NEAR_KM
from bpsrun.l1crun import overlapping
from bpsrun.plan import SCHEMA, PlanError, inputs_hash

log = logging.getLogger(__name__)

COVERED = 0.999  # the plan says so when less than this share of the area is covered
# what counts, as a share of the area and at most as many km2: a product must add ADDS, and the area counts as covered
# when no more than that is missing; a second direction or the level below must add more than GAIN
ADDS, GAIN = (0.001, 50), (0.01, 500)
# how much older than the newest image of its ground an image may be, and where this keeps one direction
OLD, ONE_WAY = timedelta(days=60), timedelta(days=180)
KM = {"L1A": 3, "L1B": 3, "L1C": 6}  # what ESA's products lack inside their catalogue footprint, per side
SOURCE = {"L0": ("BiomassLevel0", "RAW__0S"), "L1A": ("BiomassLevel1a", "SCS__1S"),
          "L1B": ("BiomassLevel1b", "DGM__1S"), "L1C": ("BiomassLevel1c", "STA__1S")}
DEGREE_M = 111_700  # no degree is longer on the ground
FILES = {"L1A": (6, 2, 6.6), "L1B": (18, 1, 14), "L1C": (6, 2, 6.6)}  # pixel in m, files, bytes per pixel and file
UNPACKED_GB = 4 * 4 * 4 / 3 / 1000  # per million pixels before compression: 4 bands of 4 bytes, and the overviews


def _whole(fp):
    """A footprint that the catalogue splits at the 180th meridian: whole again, on both sides of it."""
    if isinstance(fp, MultiPolygon):
        return unary_union([fp, translate(fp, 360), translate(fp, -360)])
    return fp


def narrow(fp, west_km: float, east_km: float):
    """The footprint without this much of its west and east sides."""
    k = 111.32 * math.cos(math.radians(fp.centroid.y))  # km per degree of longitude
    return fp.intersection(translate(fp, west_km / k)).intersection(translate(fp, -east_km / k))


def least(aoi, limit: tuple[float, float]) -> float:
    """ADDS or GAIN of this area, in square degrees."""
    part, km2 = limit
    return min(part * aoi.area, km2 / (111.32**2 * math.cos(math.radians(aoi.centroid.y))))


def covers(units: list[dict], aoi) -> bool:
    return share(units, aoi) >= 1 - least(aoi, ADDS) / aoi.area


def share(units: list[dict], aoi) -> float:
    """The part of the area on the units' ground."""
    return unary_union([u["ground"] for u in units]).intersection(aoi).area / aoi.area if units else 0.0


def _grouped(units: list[dict], *keys) -> list[list[dict]]:
    """The units by these keys, each group oldest first, the group with the newest unit first."""
    out = {}
    for u in sorted(units, key=itemgetter("start")):
        out.setdefault(tuple(u[k] for k in keys), []).append(u)
    return sorted(out.values(), key=lambda g: g[-1]["start"], reverse=True)


def _adds(u: dict, units: list[dict], aoi):
    """The part of the area where these units show nothing, or only images more than OLD older than u."""
    young = unary_union([x["ground"] for x in units if x["start"] >= u["start"] - OLD
                         and x["ground"].intersects(u["ground"])])
    return u["ground"].intersection(aoi).difference(young)


def _late(chosen: list[dict], units: list[dict], aoi, limit: timedelta) -> float:
    """The part of the area, in square degrees, where chosen shows an image more than limit older than one of units."""
    late, seen = [], unary_union([])
    for u in sorted(chosen, key=itemgetter("start"), reverse=True):
        newer = unary_union([x["ground"] for x in units if x["start"] > u["start"] + limit
                             and x["ground"].intersects(u["ground"])])
        late.append(u["ground"].intersection(aoi).difference(seen).intersection(newer))
        seen = seen.union(u["ground"])
    return unary_union(late).area


def _without_needless(units: list[dict], aoi, offer: list[dict]) -> list[dict]:
    """The units, oldest first, without those whose ground the others cover, the oldest dropped first. One stays while
    an older date of its pass does, or when without it more than GAIN of the area, and more than with all of them, would
    show an image more than OLD older than one of offer."""
    units, slack = sorted(units, key=itemgetter("start")), least(aoi, ADDS) / aoi.area
    enough = 1 - slack if covers(units, aoi) else share(units, aoi) - slack
    late = max(least(aoi, GAIN), _late(units, offer, aoi, OLD) + least(aoi, ADDS))
    for u in list(units):
        rest = [x for x in units if x is not u]
        older = any(x["pass"] == u["pass"] and x["date"] < u["date"] for x in rest)  # it would show in place of u
        if rest and not older and share(rest, aoi) >= enough and _late(rest, offer, aoi, OLD) <= late:
            units = rest
    return units


def _join(units: list[dict], aoi) -> list[dict]:
    """The newest date of each pass, newest pass first, then the older dates that fill most of what is missing, then
    those that show most ground on which the others are much older."""
    newest, older, seen, used, left = [], [], set(), [], aoi
    for date in _grouped(units, "pass", "date"):
        (older if date[0]["pass"] in seen else newest).extend(date)
        seen.add(date[0]["pass"])
    for u in newest:
        if left.intersection(u["ground"]).area >= least(aoi, ADDS):
            used.append(u)
            left = left.difference(u["ground"])

    def worth(u):
        fills, renews = left.intersection(u["ground"]).area, _adds(u, used, aoi).area
        return fills if fills >= least(aoi, ADDS) else 0, renews if renews > least(aoi, GAIN) else 0
    while older and any(worth(u := max(older, key=worth))):
        used.append(u)
        left = left.difference(u["ground"])
        older = [x for x in older if x is not u]
    return _without_needless(used, aoi, units)


def choose(units: list[dict], aoi) -> list[dict]:
    """The units to use, oldest first: the newest acquisition that covers the area alone, else passes joined, of one
    direction when it covers the area or when both together add less than GAIN. One acquisition is not used alone
    where another image is more than OLD newer, nor one direction where one is more than ONE_WAY newer."""
    units = [u for u in units if u["ground"].intersects(aoi)]  # one beside the area is not its pass's newest date
    alone = next((g for g in _grouped(units, "acquisition") if covers(g, aoi)), None)
    if alone and _late(alone, units, aoi, OLD) <= least(aoi, GAIN):
        return _without_needless(alone, aoi, alone)
    ways = [_join([u for u in units if u["direction"] == d], aoi) for d in ("ascending", "descending")]
    ways = [w for w in ways if _late(w, units, aoi, ONE_WAY) <= least(aoi, GAIN)]
    if full := [w for w in ways if covers(w, aoi)]:
        return max(full, key=lambda w: w[-1]["start"])
    best, both = max(ways, key=lambda w: share(w, aoi), default=[]), _join(units, aoi)
    return both if not best or share(both, aoi) >= share(best, aoi) + least(aoi, GAIN) / aoi.area else best


def _records(cfg, level: str, search, dropped: set, other: set, margin: float = 0.1) -> list[dict]:
    """The level's products in the area's box widened by margin degrees: parse_id dicts with what the choice needs.
    other gets the phases of the other products over the area."""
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
            if not it.get("geometry"):
                continue
            if r["phase"] != l0plan.PHASE_LETTER[cfg.mission_phase]:
                if shape(it["geometry"]).intersects(cfg.aoi):
                    other.add(r["phase"])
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
    else the set with the newest date. First each set loses the dates that overlap the others too little (overlapping,
    the newest of equals)."""
    frames, out = {}, []
    for r in sorted(records, key=itemgetter("gen")):
        sets = frames.setdefault((r["pass"], r["frame"]), {})
        sets.setdefault((r["baseline"], r["version"]), {})[r["cycle"]] = r
    for sets in frames.values():
        for k, by_cycle in sets.items():
            dates = sorted(by_cycle.values(), key=itemgetter("start"), reverse=True)
            sets[k] = overlapping(dates, itemgetter("full"))
        k = max(sets, key=lambda k: (len(sets[k]) >= limits[0], k[0] == baseline, sets[k][0]["start"], len(sets[k]), k))
        dates = sets[k][:limits[1]][::-1]
        if len(dates) >= limits[0] and (common := intersection_all([r["full"] for r in dates])).area:
            out.append(dates[-1] | {"date": 0, "full": common, "ground": narrow(common, km, km), "dates": dates})
    return _one_acquisition_per_pass(out)


def _l0_ground(u: dict, l1a: list[dict]) -> dict:
    """What BPS gives from the L0 slice u. frames: number -> footprint, of the date nearest to u's, of ESA's L1A frames
    that u makes (slice n makes frames 5n - 4 to 5n) and holds at least a third of. guess: where no L1A of this flight
    touches the slice, its footprint without its too wide sides (Biomass looks left: far is west when ascending)."""
    frames = {}
    for r in sorted(l1a, key=lambda r: -abs(r["cycle"] - u["date"])):
        if (r["swath"], r["mc"], r["track"], (r["frame"] + 4) // 5) == (u["swath"], u["mc"], u["track"], u["frame"]):
            fp = shape(r["item"]["geometry"])  # as the catalogue has it: split at the 180th meridian, one frame's area
            if fp.intersection(u["full"]).area >= fp.area / 3:
                frames[r["frame"]] = r["full"]
    seen = [r["full"] for r in l1a
            if (r["swath"], r["mc"], r["direction"]) == (u["swath"], u["mc"], u["direction"])
            and r["full"].intersects(u["full"])]
    sides = (FAR_KM, NEAR_KM) if u["direction"] == "ascending" else (NEAR_KM, FAR_KM)
    # the outline of the raw data reaches up to 15 km beyond the first and the last frame
    end = 3 / (u["stop"] - u["start"]).total_seconds()
    outline = [slice_footprint(p, end, 1 - end, "south") for p in getattr(u["full"], "geoms", [u["full"]])]
    guess = narrow(unary_union(outline), *sides).difference(unary_union(seen))
    return {"frames": frames, "guess": guess}


def _l0_units(slices: list[dict], l1a: list[dict], above: list[dict], cfg, brings) -> list[dict]:
    """What BPS can give from these L0 slices: for L1A and L1B a unit per slice, for L1C one stack per pass and L0
    frame. skip: the frames over the area that the levels above have of the same date or stack, or that bring no ground
    on any date of the unit."""
    have = {(u["pass"], u["date"], u["frame"]) for u in above}

    def ground(fp):
        return narrow(fp, KM["L1A"], KM["L1A"])

    def skip(dates, date):
        over = [(f, u | {"ground": ground(fp)})
                for u in dates for f, fp in u["frames"].items() if fp.intersects(cfg.aoi)]
        gives = {f for f, u in over if (u["pass"], date, f) not in have and brings(u).area >= least(cfg.aoi, ADDS)}
        return {f for f, _ in over} - gives

    def give(u, skip):
        return unary_union([u["guess"], *(ground(fp) for f, fp in u["frames"].items() if f not in skip)])
    units = [u | _l0_ground(u, l1a) for u in slices]
    if cfg.desired_output != "L1C":
        return [u | {"skip": (no := skip([u], u["date"])), "ground": give(u, no)} for u in units]
    stacks, (fewest, most) = [], cfg.date_limits
    # the newest dates of the pass, not of each L0 frame: BPS joins the dates of all its L0 frames in one stack
    newest = {g[0]["pass"]: sorted({u["date"] for u in g})[-most:] for g in _grouped(units, "pass")}
    for g in _grouped([u for u in units if u["date"] in newest[u["pass"]]], "pass", "frame"):
        no = skip(g, 0)
        if len({u["date"] for u in g}) >= fewest and (common := intersection_all([give(u, no) for u in g])).area:
            stacks.append(g[-1] | {"date": 0, "skip": no, "ground": common,
                                   "dates": [e for u in g for e in u.get("dates", [])]})
    return stacks


def decide(cfg, search=catalogue.search) -> dict:
    """The units to use: ESA's products first, then what BPS makes from the levels below, each level only the products
    or stacks of pass and frame that no level above has, until the choice covers the area. A level joins the pool only
    when it has more than GAIN of the area that the levels above cannot give, or when nothing above gives data over the
    area."""
    aoi, out, dropped, other = cfg.aoi, cfg.desired_output, set(), set()
    pool, above, shares, chosen, own, l1a, found, records = [], [], [], [], [], [], None, []

    def brings(u):
        """The ground of the area that the levels above cannot give, whether it joined the pool or not. The unit's own
        pass counts with the full footprints: making it again gives no new ground. Nothing counts while the choice is
        empty."""
        have = [a["full"] if a["pass"] == u["pass"] else a["ground"] for a in (above if chosen else [])
                if a["full"].intersects(u["ground"])]
        return u["ground"].intersection(aoi).difference(unary_union(have))

    def gains(units):
        return unary_union([brings(u) for u in units]).area > least(aoi, GAIN)

    def add(level, units):
        """Joins the units of this level that bring ground, and chooses again."""
        nonlocal pool, chosen
        units = [u for u in units if brings(u).area >= least(aoi, ADDS)]
        if not chosen or gains(units):
            pool = pool + [u | {"level": level} for u in units]
            if out == "L1C":
                _one_acquisition_per_pass(pool)
            chosen = choose(pool, aoi)
        shares.append((level, share(chosen, aoi)))

    searching = partial(log.info, "Searching the catalogue for %s products over the area")
    level = None
    for level in [] if cfg.force_l0 else ["L1C", "L1A"] if out == "L1C" else [out]:
        searching(level)
        records = _records(cfg, level, search, dropped, other)
        units = (_stacks(records, cfg.baseline, cfg.date_limits, KM[level]) if out == "L1C"
                 else _products(records, cfg.baseline, KM[level]))
        have = {(u["pass"], u["frame"]) for u in above}
        units = [u for u in units if (u["pass"], u["frame"]) not in have]
        add(f"ESA's {level}" if level == out else "stacks from ESA's L1A", units)
        if level == out:
            own = chosen  # what ESA's products alone show, for a run in which BPS does not make all
        above += units
        if covers(chosen, aoi):
            break
    else:
        searching("L0")
        # orbit drifts fly other orbits: their L1A says nothing about a slice, and find_passes reads no drift slice
        l1a = [r for r in _records(cfg, "L1A", search, dropped, other, margin=0.5) if r["cycle"]]
        # a look at the footprints first, because find_passes asks the catalogue about 100 times
        look = [r for r in _records(cfg, "L0", search, set(), other) if r["cycle"]] if chosen else []
        if not chosen or gains(_l0_units(look, l1a, above, cfg, brings)):
            found = l0plan.find_passes(aoi, cfg.mission_phase, cfg.global_coverage, cfg.baseline, search=search,
                                       tiff=True)
            slices = [{"pass": pid, "swath": ps["swath"], "mc": ps["major"], "track": ps["track"],
                       "frame": e["l0_frame"], "date": e["cycle"], "direction": e["direction"],
                       "start": catalogue._utc(e["raw0s"]["start"]), "stop": catalogue._utc(e["raw0s"]["end"]),
                       "acquisition": e["acquisition"], "full": _whole(wkt.loads(e["footprint_wkt"])), "dates": [e]}
                      for pid, ps in found["passes"].items() for e in ps["cycles"]]
            units = _l0_units(slices, l1a, above, cfg, brings)
            add("L0", units)
            # where a slice and the one flown just before or after it (117 s long, 95 s apart) guess the same ground,
            # the footprints do not tell which of them gives the frame: both, unless ESA's products there show all of it
            l0 = [c for c in chosen if c["level"] == "L0"]
            esas = unary_union([c["ground"] for c in chosen if c["level"] != "L0"])
            beside = [u | {"level": "L0"} for u in units if not any(u["dates"] is c["dates"] for c in l0) and any(
                abs((u["start"] - c["start"]).total_seconds()) < 120 and u["guess"].intersection(c["guess"])
                .intersection(aoi).difference(esas).area >= least(aoi, ADDS) for c in l0)]
            chosen = sorted(chosen + beside, key=itemgetter("start"))
            shares[-1] = ("L0", share(chosen, aoi))
        else:
            shares.append(("L0", None))
    if out == "L1C" and level != "L1A":  # to tell of images that ESA has only as L1A yet
        searching("L1A")
        records = _records(cfg, "L1A", search, dropped, other)
    used = {u["level"] for u in chosen}
    return {"level": " and ".join(n for n, _ in shares if n in used) or "L0", "units": chosen,
            "share": share(chosen, aoi), "shares": shares, "all": pool, "found": found if "L0" in used else None,
            "own": own, "l1a": l1a, "records": records, "other": other | (found["other"] if found else set()),
            "left_out": found["left_out"] if found else [],
            "dropped_ids": sorted({*dropped, *(found["dropped_ids"] if found else [])})}


def grid(aoi, out: str) -> dict:
    """The area's borders and the whole number of pixels between them that makes a pixel at most 6 m (L1B: 18 m), in
    longitude at the area's latitude nearest the equator."""
    west, south, east, north = aoi.bounds
    per_degree = DEGREE_M / FILES[out][0]
    return {"west": west, "south": south, "east": east, "north": north,
            "width": math.ceil((east - west) * per_degree * math.cos(math.radians(max(south, -north, 0)))),
            "height": math.ceil((north - south) * per_degree)}


def _files(plan) -> tuple[int, float]:
    """The number of files that this run makes and their million pixels: the third has half as many bands."""
    area, files, third = plan["tiff"]["grid"], FILES[plan["inputs"]["desired_output"]][1], plan["inputs"]["tiff_angles"]
    return files + third, area["width"] * area["height"] * (files + third / 2) / 1e6


def _product(r: dict, level: str) -> dict:
    """The catalogue product of a record; the catalogue may lack a time: the id's stamps always exist."""
    p = catalogue._product(r["item"], SOURCE[level][0])
    return p | {"start": p["start"] or r["start"].isoformat(), "end": p["end"] or r["stop"].isoformat()}


def _unit(u: dict, level: str | None) -> dict:
    """A chosen unit in plain values; level: of ESA's product to download, None when BPS makes it."""
    dates = u.get("dates", [u])
    days = [f"{l0plan._t(r.get('raw0s', r)['start']):%Y-%m-%d}" for r in dates]
    return {"pass": u["pass"], "frame": u["frame"], "direction": u["direction"], "date": days[-1], "dates": days,
            "level": u["level"], "baseline": dates[-1]["baseline"], "version": dates[-1].get("version"),
            "product": _product(u, level) if level else None, "l0": [r["raw0s"]["id"] for r in dates if "raw0s" in r]}


def _from_l1a(units: list[dict]) -> tuple[dict, dict]:
    """The plan's l1a and starts of these stacks, as build_l1c_plan makes them."""
    l1a, starts = {}, {}
    for u in units:
        sid = l0plan.stack_id(*l0plan._group(u))
        l1a[sid] = {"swath": u["swath"], "coverage": u["gc"], "major": u["mc"], "track": u["track"],
                    "frame": u["frame"], "footprint_wkt": unary_union([r["full"] for r in u["dates"]]).wkt,
                    "baseline": u["baseline"],
                    "products": [_product(r, "L1A") | {"cycle": r["cycle"], "baseline": r["baseline"]}
                                 for r in u["dates"]]}
        starts[sid] = {"start": "L1A", "baseline": u["baseline"], "why": "ESA has no L1C of it"}
    return l1a, starts


def _l0_frames(e: dict) -> list:
    """The frames of an entry's raw slice, each widened by 5 s as run_pass does. In a whole slice (112 s and more) BPS's
    five frames, 21 s every 19 s, begin 5 to 10 s after its start and end 10 to 16 s before its end: centred here. In a
    shorter one, cut by the start or end of a flight, they reach to 1 to 4 s from that end, as equal parts do."""
    fp, s = wkt.loads(e["footprint_wkt"]), l0plan._slice_s(e)
    if s < 112:
        return estimate_frames(fp, s)
    first = (s - 97) / 2  # the five take 97 s
    return [slice_footprint(fp, (first + 19 * k - 5) / s, (first + 19 * k + 26) / s, "south") for k in range(5)]


def _from_l0(d: dict, cfg) -> tuple[dict, dict]:
    """The plan's passes, those of find_passes with the chosen entries alone, and for L1C its starts. The L1 runs of an
    entry are the frames of ESA's L1A over the area, and estimated ones where ESA has none. skip: the frames that it
    must not make (_l0_units), for L1C those of the whole pass, with what has them."""
    unit = {e["raw0s"]["id"]: u for u in d["units"] if u["level"] == "L0" for e in u["dates"]}
    above = {(u["pass"], u["frame"]): u["level"] for u in d["units"] if u["level"] != "L0"}
    stacks, passes, starts = cfg.desired_output == "L1C", {}, {}
    for pid, ps in d["found"]["passes"].items():
        entries = [e for e in ps["cycles"] if e["raw0s"]["id"] in unit]
        if not entries:
            continue
        l1a = [r for r in d["l1a"] if r["pass"] == pid]
        known = {f: unary_union([r["full"] for r in l1a if r["frame"] == f]) for f in sorted({r["frame"] for r in l1a})}
        over = [f for f, fp in known.items() if fp.intersects(cfg.aoi)]

        def skip(units, dates):
            """What these units must not make: also a frame that reaches the area on none of these dates, but on others,
            because run_pass makes every frame that reaches it on any date of the pass."""
            no = {f for u in units for f in u["skip"]}
            for f in over:
                held = [u["frames"][f] for u in units if f in u["frames"]]
                # a stack has the footprints of its newest date alone: ESA's L1A tells those of the others
                own = [r["full"] for r in l1a if r["frame"] == f and r["cycle"] in dates] or held
                if held and not any(fp.intersects(cfg.aoi) for fp in own):
                    no.add(f)
            return no
        no_stack = skip([unit[e["raw0s"]["id"]] for e in entries], {e["cycle"] for e in entries}) if stacks else set()
        for e in entries:
            u, estimated = unit[e["raw0s"]["id"]], _l0_frames(e)
            no = no_stack if stacks else skip([u], {e["cycle"]})
            guess = u["guess"].intersection(cfg.aoi)
            e["est_frames"] = len(estimated)
            e["est_runs"] = (sum(f in over and f not in no for f in u["frames"])
                             + sum(fp.intersects(guess) for fp in estimated))
            if no and not stacks:
                e["skip"] = sorted(no)
        # run_pass judges a known frame on ESA's footprint alone. Of one beside the area that ESA has cut short on every
        # date (the next frame starts 19 s later), BPS may make more: run_pass estimates it itself
        whole = {r["frame"] for r in l1a if (r["stop"] - r["start"]).total_seconds() >= 19}
        known = {f: fp for f, fp in known.items() if f in over or f in whole}
        passes[pid] = ps | {"cycles": entries, "known": {str(f): fp.wkt for f, fp in known.items()}}
        if stacks:
            passes[pid]["skip"] = {str(f): above.get((pid, f)) for f in sorted(no_stack)}
            why = "force_l0" if cfg.force_l0 else "ESA has neither an L1C nor enough L1A dates of it"
            made = {e["l0_frame"] for e in entries}  # slice n makes frames 5n - 4 to 5n
            starts |= {f"{pid}_F{f:03d}": {"start": "L0", "baseline": None, "why": why}
                       for f in over if (f + 4) // 5 in made and f not in no_stack}
    return passes, starts


def _newer(d: dict, aoi) -> dict | None:
    """The newest pass over more than GAIN of the area, if it is newer than the chosen units, and why it is not used:
    any other acquisition when one covers the area alone, else one of a direction they do not have."""
    alone = covers(d["units"], aoi) and len({u["acquisition"] for u in d["units"]}) == 1
    key, last = "acquisition" if alone else "direction", d["units"][-1]["start"]
    have = {u[key] for u in d["units"]}
    u = max((u for u in d["all"] if u[key] not in have and u["start"] > last
             and u["ground"].intersection(aoi).area > least(aoi, GAIN)), key=itemgetter("start"), default=None)
    return u and {"pass": u["pass"], "date": f"{u['start']:%Y-%m-%d}", "direction": u["direction"],
                  "share": share([x for x in d["all"] if x["acquisition"] == u["acquisition"]], aoi),
                  "why": "covers only part of the area" if alone else "flies in the other direction"}


def _seen(d: dict, cfg) -> list[dict]:
    """ESA's L1A that desired_output=L1A chooses from: what shows at least ADDS of the area."""
    return [u for u in _products(d["records"], cfg.baseline, KM["L1A"])
            if u["ground"].intersection(cfg.aoi).area >= least(cfg.aoi, ADDS)]


def _as_l1a(d: dict, cfg) -> list[str] | None:
    """The first and the last date that desired_output=L1A shows, where ESA's L1A lacks at most GAIN of the area: then
    L1A adds nothing from L0, so it needs no BPS and covers the area as well as this L1C."""
    if cfg.desired_output != "L1C" or cfg.force_l0:
        return None
    units = choose(_seen(d, cfg), cfg.aoi)
    if share(units, cfg.aoi) < 1 - least(cfg.aoi, GAIN) / cfg.aoi.area:
        return None
    return [f"{u['start']:%Y-%m-%d}" for u in (units[0], units[-1])]


def _why_nothing(d: dict, cfg) -> list[str]:
    """Why ESA's L1A gives no stack, for the message of an L1C plan without any unit."""
    if cfg.desired_output != "L1C" or cfg.force_l0 or not (here := _seen(d, cfg)):
        return []
    dates, (fewest, most) = {}, cfg.date_limits
    for r in here:
        if r["cycle"]:
            dates.setdefault((r["pass"], r["frame"]), set()).add(r["cycle"])
    n = max(map(len, dates.values()), default=0)
    why = (f"ESA's L1A gives no stack of {fewest} to {most} dates there" if n >= fewest else
           f"ESA's L1A has at most {n} date{'s' * (n > 1)} of a frame there, and a stack needs {fewest} to {most}"
           if n else "ESA's L1A there was taken in an orbit drift, and such dates make no stack")
    return [why + ": try desired_output=L1A."]


def _shown(units: list[dict], aoi) -> dict[str, float]:
    """The part of the area that each direction shows, the newest on top."""
    left, out = aoi, {}
    for u in sorted(units, key=itemgetter("start"), reverse=True):
        out[u["direction"]] = out.get(u["direction"], 0) + left.intersection(u["ground"]).area / aoi.area
        left = left.difference(u["ground"])
    return out


def _esa_gb(products: list[dict], out: str) -> tuple[float, float]:
    """(GB to download, GB of disk) of these products of ESA: the disk also holds the largest one's zip."""
    gb = [l0plan._gb(p, SOURCE[out][1]) for p in products]
    return sum(gb), sum(gb) + max(gb, default=0)


def _estimates(units: list[dict], passes: dict, l1a: dict, out: str) -> dict:
    """What the downloads of ESA's products and the runs of BPS take; estimates() adds the files."""
    est = {"download_gb": 0, "disk_gb": 5, "hours": [0, 0]}
    if passes or l1a:
        est = l1cplan.l1c_estimates(passes, l1a) if out == "L1C" else l0plan.l1_estimates(passes)
    gb, disk = _esa_gb([u["product"] for u in units if u["product"]], out)
    return est | {"download_gb": est["download_gb"] + gb, "disk_gb": est["disk_gb"] + disk,
                  "hours": [h + gb * 1000 / v / 3600 for h, v in zip(est["hours"], l0plan.MBPS)]}


def estimates(plan) -> dict:
    """The plan's estimates and what the files take: 10 to 20 s per unit and 1 to 3 s per million pixels."""
    est, (_, mpixels), units = plan["estimates"], _files(plan), len(plan["tiff"]["units"])
    return est | {"disk_gb": est["disk_gb"] + mpixels * UNPACKED_GB,
                  "file_gb": mpixels * FILES[plan["inputs"]["desired_output"]][2] / 1000,
                  "hours": [h + (a * units + b * mpixels) / 3600 for h, a, b in zip(est["hours"], (10, 20), (1, 3))]}


def build_tiff_plan(cfg, search=catalogue.search) -> dict:
    """The chosen units alone in the keys that run_l1 and run_l1c read, and what the files are made of in "tiff"."""
    d, out = decide(cfg, search), cfg.desired_output
    left_out, warnings = d.get("left_out", []), d["found"]["warnings"] if d["found"] else []
    if not d["units"]:
        msg = (f"No {cfg.mission_phase} data for desired_output={out} over the area of interest for global_coverage "
               f"{cfg.global_coverage} (looked at {', '.join(level for level, _ in d['shares'])}).")
        raise PlanError(f"{msg} {l0plan.reasons(d, _why_nothing(d, cfg))}")
    units, area = [_unit(u, out if u["level"] == f"ESA's {out}" else None) for u in d["units"]], grid(cfg.aoi, out)
    have = {u["product"]["id"] for u in units if u["product"]}
    spare = [u for u in (_unit(u, out) for u in d["own"]) if u["product"]["id"] not in have]
    l1a, starts = _from_l1a([u for u in d["units"] if u["level"] == "stacks from ESA's L1A"])
    passes, from_l0 = _from_l0(d, cfg) if d["found"] else ({}, {})
    aux = ["AUX_PPS___"] if out == "L1C" and (l1a or passes) else []
    aux += ["AUX_INS___", "AUX_PP1___"] if passes else []
    # find_passes warns about every pass it finds
    used = tuple(f"{u['pass']} L0 frame {u['frame']}:" for u in units if u["l0"])
    return {"schema": SCHEMA, "inputs_hash": inputs_hash(cfg), "inputs": cfg.public_dict(),
            "searched_at": datetime.now(timezone.utc).isoformat(), "passes": passes, "l1a": l1a,
            "starts": starts | from_l0,
            "skipped": [], "left_out": left_out, "incomplete": [], "dropped_ids": d["dropped_ids"],
            "warnings": [w for w in warnings if w.startswith(used) or " L0 frame " not in w],
            "aux_candidates": l0plan.aux_candidates(aux, search),
            "estimates": _estimates(units, passes, l1a, out),
            "tiff": {"level": d["level"], "shares": [list(x) for x in d["shares"]], "share": d["share"], "grid": area,
                     "units": units, "spare": spare, "shown": _shown(d["units"], cfg.aoi), "newer": _newer(d, cfg.aoi),
                     "as_l1a": _as_l1a(d, cfg)}}


def needs_bps(plan) -> bool:
    return bool(plan["passes"] or plan["l1a"])


def check_tiff_limits(plan, cfg, in_dir: Path, out_dir: Path) -> None:
    out, version = cfg.desired_output, cfg.bps_version
    products = [u["product"] for u in plan["tiff"]["units"] if u["product"]]
    gb, disk = _esa_gb([p for p in products if not download.done_dir(Path(in_dir) / "ESA", p["id"])], out)
    rem, need = 0, 5
    if needs_bps(plan):
        rem, need = (l1cplan.l1c_remaining(plan, out_dir, version) if out == "L1C" else
                     (l0plan.remaining_l1_gb(plan, out_dir, version), l0plan.remaining_disk_gb(plan, out_dir, version)))
    l0plan.refuse_over_limits(rem + gb, need + disk + _files(plan)[1] * UNPACKED_GB, cfg, in_dir)


def _time(hours: list[float]) -> str:
    fast, slow = hours
    if slow >= 1.5:
        return f"{fast:.1f} to {slow:.1f} hours"
    fast, slow = (max(1, round(60 * h)) for h in hours)
    return f"{fast} to {slow} minutes" if fast < slow else f"{slow} minute{'' if slow == 1 else 's'}"


def _and(words) -> str:
    """"a", "a and b" or "a, b and c"."""
    *first, last = words
    return f"{', '.join(first)} and {last}" if first else last


def format_tiff_plan(plan) -> str:
    t, est, out, v = plan["tiff"], estimates(plan), plan["inputs"]["desired_output"], plan["inputs"]["bps_version"]
    units, used = t["units"], {u["level"] for u in t["units"]}
    made = {"stacks from ESA's L1A": f"stacks that BPS {v} makes from ESA's L1A", "L0": f"what BPS {v} makes from L0"}
    L = [f"GeoTIFF of the area, {out}: {t['share']:.1%} covered by "
         + _and([made.get(level, level) for level, _ in t["shares"] if level in used])]
    # the baseline of raw data says nothing about the images that are made from it
    days, bases = sorted({u["date"] for u in units}), sorted({u["baseline"] for u in units if not u["l0"]})
    when = f"{days[0]}" if len(days) == 1 else f"from {days[0]} to {days[-1]}"
    L.append(("Image of " if len(units) == 1 else "Images of " if len(days) == 1 else "Images ") + when)
    if bases:
        L[-1] += f", baseline{'s' * (len(bases) > 1)} {_and(bases)}"
    L[-1] += ", made with BPS " + _and(sorted({u["version"] if u["product"] else v for u in units}))
    if {"ascending", "descending"} <= t["shown"].keys():
        up, down = t["shown"]["ascending"], t["shown"]["descending"]
        L.append(f"Ascending images show {up:.0%} of the area, descending ones {down:.0%}: on forested hills they can "
                 "lie about 100 m apart")
    if len(t["shares"]) > 1:
        L.append("Looked at, in this order: " + ", ".join(
            f"{level} would add at most 1%" if s is None else f"{'with ' * bool(i)}{level} {s:.1%}"
            for i, (level, s) in enumerate(t["shares"])))
    L.append("Pass used:" if len({u["pass"] for u in units}) == 1 else "Passes, the newest on top:")
    for u in reversed(units):
        frame = f"L0 frame {u['frame']}" if u["l0"] else f"F{u['frame']:03d}"
        dates = f"{len(u['dates'])} dates since {u['dates'][0]}"
        if u["product"]:
            what = f"{u['product']['id']} (ESA, BPS {u['version']})"
        elif not u["l0"]:
            what = f"BPS {v} makes it from {dates} (ESA's L1A, baseline {u['baseline']})"
        else:
            what = f"BPS {v} makes it from " + (f"{dates} (L0)" if out == "L1C" else u["l0"][0])
        L.append(f"  {u['date']} {u['pass']} {frame}, {u['direction']}: {what}")
    if not needs_bps(plan):
        these = "this product" if len(units) == 1 else "these products"
        L.append(f"bps_version={v} is not used, because ESA made {these}. With force_l0=true the job starts from L0 "
                 f"and uses BPS {v}.")
    for what, n in (("L1 run", est.get("l1_runs")), ("stack", est.get("l1a_stacks", 0) + est.get("l0_stacks", 0))):
        if n:
            L.append(f"About {n} {what}{'' if n == 1 else 's'}")
    if plan["l1a"]:  # the last line is that of the stacks
        L[-1] += ". ESA's own stacks usually follow one to three weeks after their last date"
    if "ram_gb" in est:
        L.append(f"Memory for stacking: up to {est['ram_gb']} GB")
    files, size = _files(plan)[0], f"{t['grid']['width']} x {t['grid']['height']} pixels"
    L += [("File: " if files == 1 else f"Files: {files} of ") + size + ", "
          + (f"about {est['file_gb']:.1f} GB" if est["file_gb"] >= .05 else "less than 0.1 GB"),
          f"To download: {est['download_gb']:.1f} GB", f"Disk needed: {est['disk_gb']:.1f} GB",
          f"Time: about {_time(est['hours'])}"]
    if t["share"] < COVERED:
        L.append("The rest of the area can stay empty.")
    if n := t["newer"]:
        L.append(f"Not used, because it {n['why']}: {n['pass']} of {n['date']}, {n['direction']}, over "
                 f"{int(100 * n['share'])}% of the area.")
    if (l1a := t["as_l1a"]) and (needs_bps(plan) or l1a[-1] > days[-1]):
        L.append("desired_output=L1A needs no BPS here and shows images "
                 + (f"of {l1a[0]}." if l1a[0] == l1a[1] else f"from {l1a[0]} to {l1a[1]}."))
    L.append(f"Catalogue searched at {datetime.fromisoformat(plan['searched_at']):%Y-%m-%d %H:%M} UTC; "
             "refresh_plan=true searches again.")
    if "01" in bases:
        L.append("Warning: some images are of baseline 01, which has more faults than 02")
    return "\n".join(L + l0plan.plan_notes(plan))
