"""tiff_only: the products that cover the area, newest first, and the level they come from: ESA's products of the chosen
output, else what BPS can make from the level below (design 2026-12-22, sections 5.2 to 5.4). Then the plan: what the
runs read of that choice, its limits and its text."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from operator import itemgetter
from pathlib import Path

from shapely import intersection_all, wkt
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, shape
from shapely.ops import unary_union

from bpsrun import catalogue, download, l0plan, l1cplan
from bpsrun.frames import estimate_frames, slice_footprint
from bpsrun.l1crun import OVERLAP_MIN
from bpsrun.plan import SCHEMA, PlanError, inputs_hash

COVERED = 0.999  # the area counts as covered from this share
ADDS = 0.001  # a product is used when it adds this share of the area
GAIN = 0.01  # a second direction, or the level below, must add more than this
KM = {"L1A": 3, "L1B": 3, "L1C": 6}  # what ESA's products lack inside their catalogue footprint, per side
NEAR_KM, FAR_KM = 5, 18  # what the L0 footprints have too much on the near and the far side of the swath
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
    """The units, oldest first, without those whose ground the others cover, the oldest dropped first. One stays while
    an older date of its pass does."""
    units, all_of_it = sorted(units, key=itemgetter("start")), share(units, aoi)
    least = COVERED if all_of_it >= COVERED else all_of_it - ADDS
    for u in list(units):
        rest = [x for x in units if x is not u]
        older = any(x["pass"] == u["pass"] and x["date"] < u["date"] for x in rest)  # it would show in place of u
        if rest and not older and share(rest, aoi) >= least:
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
    that u makes (slice n makes frames 5n - 4 to 5n) and holds at least a third of. guess: where no L1A of this flight
    touches the slice, its footprint without its too wide sides (Biomass looks left: far is west when ascending).
    ground: both."""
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
    return best | {"shares": shares, "left_out": found["left_out"],
                   "dropped_ids": sorted({*dropped, *found["dropped_ids"]})}


def grid(aoi, out: str) -> dict:
    """The area's borders and the whole number of pixels between them that makes a pixel at most 6 m (L1B: 18 m), in
    longitude at the area's latitude nearest the equator."""
    west, south, east, north = aoi.bounds
    per_degree = DEGREE_M / FILES[out][0]
    return {"west": west, "south": south, "east": east, "north": north,
            "width": math.ceil((east - west) * per_degree * math.cos(math.radians(max(south, -north, 0)))),
            "height": math.ceil((north - south) * per_degree)}


def _mpixels(area: dict, out: str) -> float:
    """The million pixels of all the files on this grid."""
    return area["width"] * area["height"] * FILES[out][1] / 1e6


def _product(r: dict, level: str) -> dict:
    """The catalogue product of a record; the catalogue may lack a time: the id's stamps always exist."""
    p = catalogue._product(r["item"], SOURCE[level][0])
    return p | {"start": p["start"] or r["start"].isoformat(), "end": p["end"] or r["stop"].isoformat()}


def _unit(u: dict, level: str | None) -> dict:
    """A chosen unit in plain values; level: of ESA's product to download, None when BPS makes it."""
    dates = u.get("dates", [u])
    days = [f"{l0plan._t(r.get('raw0s', r)['start']):%Y-%m-%d}" for r in dates]
    return {"pass": u["pass"], "frame": u["frame"], "direction": u["direction"], "date": days[-1], "dates": days,
            "baseline": dates[-1]["baseline"], "version": dates[-1].get("version"),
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
        starts[sid] = {"start": "L1A", "baseline": u["baseline"], "why": "ESA's L1C does not cover the area"}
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
    entry are the frames of ESA's L1A over the area, and estimated ones where ESA has none."""
    unit = {e["raw0s"]["id"]: u for u in d["units"] for e in u["dates"]}
    passes, starts = {}, {}
    for pid, ps in d["found"]["passes"].items():
        entries = [e for e in ps["cycles"] if e["raw0s"]["id"] in unit]
        if not entries:
            continue
        for e in entries:
            u, estimated = unit[e["raw0s"]["id"]], _l0_frames(e)
            guess = u["guess"].intersection(cfg.aoi)
            e["est_frames"] = len(estimated)
            e["est_runs"] = (sum(fp.intersects(cfg.aoi) for fp in u["frames"].values())
                             + sum(fp.intersects(guess) for fp in estimated))
        l1a = [r for r in d["l1a"] if r["pass"] == pid]
        known = {f: unary_union([r["full"] for r in l1a if r["frame"] == f]) for f in sorted({r["frame"] for r in l1a})}
        over = [f for f, fp in known.items() if fp.intersects(cfg.aoi)]
        # run_pass judges a known frame on ESA's footprint alone. Of one beside the area that ESA has cut short on every
        # date (the next frame starts 19 s later), BPS may make more: run_pass estimates it itself
        whole = {r["frame"] for r in l1a if (r["stop"] - r["start"]).total_seconds() >= 19}
        known = {f: fp for f, fp in known.items() if f in over or f in whole}
        passes[pid] = ps | {"cycles": entries, "known": {str(f): fp.wkt for f, fp in known.items()}}
        if cfg.desired_output == "L1C":
            passes[pid]["skip"] = {}
            why = "force_l0" if cfg.force_l0 else "stacks from ESA's L1A do not cover the area"
            made = {e["l0_frame"] for e in entries}  # slice n makes frames 5n - 4 to 5n
            starts |= {f"{pid}_F{f:03d}": {"start": "L0", "baseline": None, "why": why}
                       for f in over if (f + 4) // 5 in made}
    return passes, starts


def _newer(d: dict, aoi) -> dict | None:
    """The newest pass over more than GAIN of the area, if it is newer than the chosen units, and why it is not used:
    any other acquisition when one covers the area alone, else one of a direction they do not have."""
    alone = d["share"] >= COVERED and len({u["acquisition"] for u in d["units"]}) == 1
    key, last = "acquisition" if alone else "direction", d["units"][-1]["start"]
    have = {u[key] for u in d["units"]}
    u = max((u for u in d["all"] if u[key] not in have and u["start"] > last and share([u], aoi) > GAIN),
            key=itemgetter("start"), default=None)
    return u and {"pass": u["pass"], "date": f"{u['start']:%Y-%m-%d}", "direction": u["direction"],
                  "share": share([x for x in d["all"] if x["acquisition"] == u["acquisition"]], aoi),
                  "why": "covers only part of the area" if alone else "flies in the other direction"}


def _esa_gb(products: list[dict], out: str) -> tuple[float, float]:
    """(GB to download, GB of disk) of these products of ESA: the disk also holds the largest one's zip."""
    gb = [l0plan._gb(p, SOURCE[out][1]) for p in products]
    return sum(gb), sum(gb) + max(gb, default=0) + 5


def _estimates(units: list[dict], passes: dict, l1a: dict, mpixels: float, out: str) -> dict:
    """What the runs of BPS or the downloads of ESA's products take, and the files."""
    if passes or l1a:
        est = l1cplan.l1c_estimates(passes, l1a) if out == "L1C" else l0plan.l1_estimates(passes)
    else:
        gb, disk = _esa_gb([u["product"] for u in units], out)
        est = {"download_gb": gb, "disk_gb": disk, "hours": [gb * 1000 / v / 3600 for v in l0plan.MBPS]}
    # the files: 10 to 20 s per unit, 1 to 3 s per million pixels
    return est | {"disk_gb": est["disk_gb"] + mpixels * UNPACKED_GB, "file_gb": mpixels * FILES[out][2] / 1000,
                  "hours": [h + (a * len(units) + b * mpixels) / 3600
                            for h, a, b in zip(est["hours"], (10, 20), (1, 3))]}


def build_tiff_plan(cfg, search=catalogue.search) -> dict:
    """The chosen units alone in the keys that run_l1 and run_l1c read, and what the files are made of in "tiff"."""
    d, out = decide(cfg, search), cfg.desired_output
    left_out, warnings = d.get("left_out", []), d["found"]["warnings"] if d["found"] else []
    if not d["units"]:
        msg = (f"No {cfg.mission_phase} data for desired_output={out} over the area of interest for global_coverage "
               f"{cfg.global_coverage} (looked at {', '.join(level for level, _ in d['shares'])}).")
        if left_out:
            msg += " Not usable: " + ", ".join(dict.fromkeys(
                f"{x['pass']} C{x['cycle']:02d} ({x['reason']})" for x in left_out)) + "."
        else:
            msg += " Try another mission_phase or global_coverage, and check that the coordinates are lon lat."
        raise PlanError(msg)
    esa = d["level"] == f"ESA's {out}"
    passes, l1a, starts, aux = {}, {}, {}, ["AUX_PPS___"] if out == "L1C" and not esa else []
    if d["found"]:
        passes, starts = _from_l0(d, cfg)
        aux += ["AUX_INS___", "AUX_PP1___"]
    elif not esa:
        l1a, starts = _from_l1a(d["units"])
    units, area = [_unit(u, out if esa else None) for u in d["units"]], grid(cfg.aoi, out)
    # find_passes warns about every pass it finds
    used = tuple(f"{u['pass']} L0 frame {u['frame']}:" for u in units)
    return {"schema": SCHEMA, "inputs_hash": inputs_hash(cfg), "inputs": cfg.public_dict(),
            "searched_at": datetime.now(timezone.utc).isoformat(), "passes": passes, "l1a": l1a, "starts": starts,
            "skipped": [], "left_out": left_out, "incomplete": [], "dropped_ids": d["dropped_ids"],
            "warnings": [w for w in warnings if w.startswith(used) or " L0 frame " not in w],
            "aux_candidates": l0plan.aux_candidates(aux, search),
            "estimates": _estimates(units, passes, l1a, _mpixels(area, out), out),
            "tiff": {"level": d["level"], "shares": [list(x) for x in d["shares"]], "share": d["share"], "grid": area,
                     "units": units, "newer": _newer(d, cfg.aoi)}}


def needs_bps(plan) -> bool:
    return bool(plan["passes"] or plan["l1a"])


def check_tiff_limits(plan, cfg, in_dir: Path, out_dir: Path) -> None:
    out, version = cfg.desired_output, cfg.bps_version
    if not needs_bps(plan):
        products = [u["product"] for u in plan["tiff"]["units"]]
        rem, need = _esa_gb([p for p in products if not download.done_dir(Path(in_dir) / "ESA", p["id"])], out)
    elif out == "L1C":
        rem, need = l1cplan.l1c_remaining(plan, out_dir, version)
    else:
        rem, need = l0plan.remaining_l1_gb(plan, out_dir, version), l0plan.remaining_disk_gb(plan, out_dir, version)
    l0plan.refuse_over_limits(rem, need + _mpixels(plan["tiff"]["grid"], out) * UNPACKED_GB, cfg, in_dir)


def _time(hours: list[float]) -> str:
    fast, slow = hours
    if slow >= 1.5:
        return f"{fast:.1f} to {slow:.1f} hours"
    fast, slow = (max(1, round(60 * h)) for h in hours)
    return f"{fast} to {slow} minutes" if fast < slow else f"{slow} minute{'' if slow == 1 else 's'}"


def format_tiff_plan(plan) -> str:
    t, est, out, v = plan["tiff"], plan["estimates"], plan["inputs"]["desired_output"], plan["inputs"]["bps_version"]
    units, one_pass = t["units"], len({u["pass"] for u in t["units"]}) == 1
    made = {"stacks from ESA's L1A": f"stacks that BPS {v} makes from ESA's L1A", "L0": f"what BPS {v} makes from L0"}
    L = [f"GeoTIFF of the area, {out}: {t['share']:.1%} covered by {made.get(t['level'], t['level'])}"]
    if len(t["shares"]) > 1:
        L.append("Looked at, in this order: " + ", ".join(
            f"{level} adds no ground" if s is None else f"{level} {s:.1%}" for level, s in t["shares"]))
    L.append("Pass used:" if one_pass else "Passes, the newest on top:")
    for u in reversed(units):
        what = f"{len(u['dates'])} dates since {u['dates'][0]}"
        if u["product"]:
            what = f"{u['product']['id']} (BPS {u['version']})"
        elif not u["l0"]:
            what += f", baseline {u['baseline']} (BPS {u['version']})"
        elif out != "L1C":
            what = u["l0"][0]
        frame = f"L0 frame {u['frame']}" if u["l0"] else f"F{u['frame']:03d}"
        L.append(f"  {u['date']} {u['pass']} {frame}, {u['direction']}: {what}")
    if not needs_bps(plan):
        these = "this product" if len(units) == 1 else "these products"
        L.append(f"bps_version={v} is not used, because ESA made {these}. With force_l0=true the job starts from L0 "
                 f"and uses BPS {v}.")
    for what, n in (("L1 run", est.get("l1_runs")), ("stack", est.get("l1a_stacks", 0) + est.get("l0_stacks", 0))):
        if n:
            L.append(f"About {n} {what}{'' if n == 1 else 's'}")
    if "ram_gb" in est:
        L.append(f"Memory for stacking: up to {est['ram_gb']} GB")
    files, size = FILES[out][1], f"{t['grid']['width']} x {t['grid']['height']} pixels"
    L += [("File: " if files == 1 else f"Files: {files} of ") + size + ", "
          + (f"about {est['file_gb']:.1f} GB" if est["file_gb"] >= .05 else "less than 0.1 GB"),
          f"To download: {est['download_gb']:.1f} GB", f"Disk needed: {est['disk_gb']:.1f} GB",
          f"Time: about {_time(est['hours'])}"]
    if t["share"] < COVERED:
        L.append("The rest of the area can stay empty.")
    if n := t["newer"]:
        L.append(f"Not used, because it {n['why']}: {n['pass']} of {n['date']}, {n['direction']}, over "
                 f"{int(100 * n['share'])}% of the area.")
    L.append(f"Catalogue searched at {datetime.fromisoformat(plan['searched_at']):%Y-%m-%d %H:%M} UTC; "
             "refresh_plan=true searches again.")
    return "\n".join(L + l0plan.plan_notes(plan))
