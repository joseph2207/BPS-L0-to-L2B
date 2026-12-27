"""L0 passes over the area: one RAW_0S per cycle with its RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC."""
import functools
import json
import logging
import math
import shutil
from datetime import datetime, time, timedelta, timezone
from operator import itemgetter
from pathlib import Path

from shapely import wkt
from shapely.affinity import translate
from shapely.geometry import box, shape
from shapely.ops import unary_union

from bpsrun import catalogue, tiles as T
from bpsrun.frames import estimate_frames
from bpsrun.plan import SCHEMA, PlanError, inputs_hash
from bpsrun.versions import tag_for

log = logging.getLogger(__name__)

PHASE_LETTER = {"TOMOGRAPHIC": "T", "INTERFEROMETRIC": "I"}
NOMINAL_CYCLES = {"TOMOGRAPHIC": 7, "INTERFEROMETRIC": 3}
DONE_AFTER_DAYS = {"TOMOGRAPHIC": 24, "INTERFEROMETRIC": 12}
MAX_CYCLES = 8
TOO_OLD = f"more than {MAX_CYCLES} cycles: the latest {MAX_CYCLES} are used"
RAW0M_MARGIN_S = 20
NEAR_KM, FAR_KM = 5, 18  # what the L0 footprints have too much on the near and the far side of the swath
AUX_MARGIN_S = 10
L0 = "BiomassLevel0"
L1A = "BiomassLevel1a"
MIDNIGHT, LAST_SECOND = time(0, 0, 0), time(23, 59, 59)
# GB per product when the catalogue gives no size (SCS and DGM are estimates until the first MAAP run)
SIZE_GB = {"RAW__0S": 1.69, "RAW__0M": 0.026, "AUX": 0.001, "SCS__1S": 0.5, "SCS__1M": 0.05, "DGM__1S": 0.15,
           "STA__1S": 0.5}
RUN_GB = SIZE_GB["SCS__1S"] + SIZE_GB["SCS__1M"] + SIZE_GB["DGM__1S"]  # products of one L1 run
L1_RUN_S = (263, 400)  # seconds per L1 run, fast and slow
MBPS = (30, 10)        # download speed, fast and slow
_group = itemgetter("swath", "gc", "mc", "track", "frame")


def pass_id(swath, gc, mc, track) -> str:
    return f"{swath}_G{gc:02d}_M{mc:02d}_T{track:03d}"


def stack_id(swath, gc, mc, track, frame) -> str:
    return f"{pass_id(swath, gc, mc, track)}_F{frame:03d}"


def major_cycle_complete(phase: str, cycles: int, newest: datetime, l0_after) -> bool:
    """All nominal cycles, or any L0 acquired a repeat period after the newest (l0_after(t): is there one after t)."""
    if cycles >= NOMINAL_CYCLES[phase]:
        return True
    # ponytail: rounded up to midnight so that groups share one query per day (up to a day late, never early)
    due = newest + timedelta(days=DONE_AFTER_DAYS[phase])
    after = due.replace(hour=0, minute=0, second=0) + (timedelta(days=1) if due.time() != MIDNIGHT else timedelta())
    return l0_after(after)


def _t(v) -> datetime:
    """L0 records hold their ids' datetimes, AUX products the catalogue's ISO strings."""
    return v if isinstance(v, datetime) else catalogue._utc(v)


def _order(f, baseline, *closest):
    """ESA's JOBuilder order of AUX files: the chosen baseline, higher baselines, [closest], newest creation, id."""
    return (f["baseline"] != int(baseline), -f["baseline"], *closest, -f["created"], f["id"])


def choose_baselines(by_cycle: dict[int, list[str]], chosen: str) -> tuple[dict[int, str], str | None]:
    """One baseline per cycle of an L0 group: the chosen one if every cycle has it, else the highest that every cycle
    has, else each cycle's highest. The warning says why the chosen one is not used for every cycle."""
    common = set.intersection(*(set(b) for b in by_cycle.values()))
    if chosen in common:
        return dict.fromkeys(by_cycle, chosen), None
    if common:
        b = max(common)
        return dict.fromkeys(by_cycle, b), f"baseline {chosen} is not in every cycle: baseline {b}, which is, is used"
    pick = {c: max(b) for c, b in by_cycle.items()}
    return pick, (f"no baseline is in every cycle (baseline {chosen} included): each cycle uses its highest ("
                  + ", ".join(f"C{c:02d} {b}" for c, b in sorted(pick.items())) + ")")


def match_raw0m(raw: dict, raw0ms: list[dict]) -> dict | None:
    """The RAW_0M of the RAW_0S's cycle and baseline that contains it, allowing 20 s past its stop (ESA's JOBuilder);
    the newest generation, then id. raw and raw0ms are parse_id dicts with their "id"."""
    late = timedelta(seconds=RAW0M_MARGIN_S)
    ok = [m for m in raw0ms if (m["cycle"], m["baseline"]) == (raw["cycle"], raw["baseline"])
          and _t(m["start"]) <= _t(raw["start"]) and _t(raw["stop"]) <= _t(m["stop"]) + late]
    return min(ok, key=lambda m: (-m["gen"], m["id"]), default=None)


def _span(f) -> tuple[datetime, datetime]:
    """An AUX file's start and stop from its id, as ESA's JOBuilder does: the catalogue's times may differ by a ms."""
    m = catalogue.AUX_TAIL.search(f["id"])
    return catalogue._stamp(m[1]), catalogue._stamp(m[2])


def match_covering(raw: dict, files: list[dict], baseline: str) -> dict | None:
    """The AUX_ORB or AUX_ATT file (aux_items products) that contains the RAW_0S, with ESA's JOBuilder margins:
    10 s, except at a 00:00:00 start and a 23:59:59 stop. By _order, the start closest to the RAW_0S's first."""
    start, stop, margin = _t(raw["start"]), _t(raw["stop"]), timedelta(seconds=AUX_MARGIN_S)

    def covers(f):
        a, b = _span(f)
        return ((a if a.time() == MIDNIGHT else a - margin) <= start
                and stop <= (b if b.time() == LAST_SECOND else b + margin))
    return min((f for f in files if covers(f)), key=lambda f: _order(f, baseline, abs(_span(f)[0] - start)),
               default=None)


def match_tec(raw: dict, files: list[dict], baseline: str) -> list[dict]:
    """Every daily AUX_TEC file that overlaps the RAW_0S, the first per day by _order, at most 2, by start."""
    start, stop = _t(raw["start"]), _t(raw["stop"])
    days = {}
    for f in sorted(files, key=lambda f: (_span(f)[0], _order(f, baseline))):
        a, b = _span(f)
        if a.time() == MIDNIGHT and b.time() == LAST_SECOND and a <= stop and start <= b:
            days.setdefault(a.date(), f)
    return list(days.values())[:2]


def find_passes(aoi, phase: str, coverage: int, baseline: str, search=catalogue.search, tiff: bool = False) -> dict:
    """The L0 groups (swath, global coverage, major cycle, track, L0 frame) over the AOI whose major cycle is
    complete, by pass, each cycle with its RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC (spec 6.3 steps 1, 4, 5).
    tiff (tiff_only): also the major cycles still being acquired, and no cycle without AUX_TEC.
    "other": the phase letters of the L0 items of another phase over the AOI."""
    letter, dropped, left_out, other = PHASE_LETTER[phase], set(), [], set()

    def l0_records(cql, **kw):
        """parse_id dicts, with "id" and "item", of the L0 items of the phase; unparsable ids go to dropped."""
        out = []
        for it in search(L0, cql, **kw):
            try:
                r = catalogue.parse_id(it["id"])
            except ValueError:
                dropped.add(it["id"])
                continue
            if r["phase"] != letter:
                if it.get("geometry") and shape(it["geometry"]).intersects(aoi):
                    other.add(r["phase"])
                continue
            if r["ptype"] == "RAW__0S" and not it.get("geometry"):
                row = {"pass": pass_id(r["swath"], r["gc"], r["mc"], r["track"]), "l0_frame": r["frame"],
                       "cycle": r["cycle"], "reason": "no footprint in the catalogue"}
                if row not in left_out:
                    left_out.append(row)
                continue
            out.append(r | {"id": it["id"], "item": it})
        return out

    tiles, warnings = T.aoi_tiles(aoi)
    hits = [r for t in tiles for sw in ("S1", "S2", "S3")
            for r in l0_records(catalogue.l0_filter(sw, coverage), bbox=T.tile_box(t).bounds)
            if shape(r["item"]["geometry"]).intersects(aoi)]
    l0_after = functools.cache(lambda t: catalogue.any_l0_after(t, search=search))
    kept, incomplete = {}, []
    for key in sorted({_group(r) for r in hits}):
        sw, gc, mc, tr, fr = key
        pid = pass_id(sw, gc, mc, tr)
        # a tile sees only part of a group: query it whole, as ESA's product_search_majorcycle does
        recs = catalogue.latest([r for r in hits if _group(r) == key]
                                + l0_records(catalogue.l0_filter(sw, coverage, mc, tr, fr)))
        by_cycle = {}
        for r in recs:
            by_cycle.setdefault(r["cycle"], []).append(r["baseline"])
        chosen, warn = choose_baselines(by_cycle, baseline)
        if warn:
            warnings.append(f"{pid} L0 frame {fr}: {warn}")
        # one RAW_0S per cycle: the longest, then the newest generation, then id
        raws = [min((r for r in recs if (r["cycle"], r["baseline"]) == cb),
                    key=lambda r: (r["start"] - r["stop"], -r["gen"], r["id"])) for cb in sorted(chosen.items())]
        newest = max(raws, key=lambda r: r["start"])
        if not tiff and not major_cycle_complete(phase, len(raws), newest["start"], l0_after):
            incomplete.append({"pass": pid, "l0_frame": fr, "cycles": [r["cycle"] for r in raws],
                               "newest": catalogue._product(newest["item"], L0)["start"]})
            continue
        left_out += [{"pass": pid, "l0_frame": fr, "cycle": r["cycle"], "reason": TOO_OLD} for r in raws[:-MAX_CYCLES]]
        kept.setdefault((sw, gc, mc, tr), []).extend(raws[-MAX_CYCLES:])

    passes = {}
    for n, ((sw, gc, mc, tr), raws) in enumerate(sorted(kept.items()), 1):
        pid = pass_id(sw, gc, mc, tr)
        log.info("Looking at pass %s (%d of %d)", pid, n, len(kept))
        lo, hi, day = min(r["start"] for r in raws), max(r["stop"] for r in raws), timedelta(days=1)
        orbs, atts, tecs = (catalogue.aux_items(t, search=search,
                                                datetime=catalogue.stac_range(lo - day, hi + day))
                            for t in ("AUX_ORB___", "AUX_ATT___", "AUX_TEC___"))
        entries = []
        for r in sorted(raws, key=itemgetter("frame", "cycle")):
            # by type and the RAW_0S's times only, as ESA's scripts: a datatake runs on into the next track, and
            # the catalogue may give its RAW_0M either track
            raw0ms = l0_records(f"product:type='{sw}_RAW__0M'", datetime=catalogue.stac_range(r["start"], r["stop"]))
            m, orb, att = (match_raw0m(r, raw0ms), match_covering(r, orbs, r["baseline"]),
                           match_covering(r, atts, r["baseline"]))
            tec = match_tec(r, tecs, r["baseline"])
            if missing := [why for why, x in (("no RAW_0M", m), ("no AUX_ORB", orb), ("no AUX_ATT", att),
                                              ("no AUX_TEC", tec or not tiff)) if not x]:
                left_out.append({"pass": pid, "l0_frame": r["frame"], "cycle": r["cycle"],
                                 "reason": ", ".join(missing)})
                continue
            # the catalogue may lack a time: the id's stamps always exist
            raw0s = catalogue._product(r["item"], L0)
            raw0s["start"] = raw0s["start"] or r["start"].isoformat()
            raw0s["end"] = raw0s["end"] or r["stop"].isoformat()
            entries.append({"raw0s": raw0s, "raw0m": catalogue._product(m["item"], L0),
                            "orb": orb, "att": att, "tec": tec,
                            "l0_frame": r["frame"], "cycle": r["cycle"], "baseline": r["baseline"],
                            "direction": r["item"]["properties"].get("sat:orbit_state") or "unknown",
                            "acquisition": r["item"]["properties"].get("eopf:datatake_id") or f"{pid}_{r['cycle']}",
                            "footprint_wkt": shape(r["item"]["geometry"]).wkt})
        if entries:
            passes[pid] = {"swath": sw, "coverage": gc, "major": mc, "track": tr, "cycles": entries}
    return {"passes": passes, "left_out": left_out, "incomplete": incomplete, "dropped_ids": sorted(dropped),
            "warnings": warnings, "other": other}


def _wider(tile) -> tuple:
    """The tile's bounds and 0.2 degrees more on each side, for the frames beside the area that gives_nothing needs."""
    west, south, east, north = tile.bounds
    return max(west - 0.2, -180), south - 0.2, min(east + 0.2, 180), north + 0.2


def find_l1a(aoi, phase: str, coverage: int, search=catalogue.search) -> dict:
    """The L1A (SCS__1S) groups (swath, global coverage, major cycle, track, frame) of the tiles over the AOI, by
    stack id. Groups over the AOI have all their products; the others only what the tile search saw (footprints)."""
    letter, dropped = PHASE_LETTER[phase], set()

    def records(cql, **kw):
        out = []
        for it in search(L1A, cql, **kw):
            try:
                r = catalogue.parse_id(it["id"])
            except ValueError:
                dropped.add(it["id"])
                continue
            if r["frame"] is None:  # "F___": no stack can be named after it
                dropped.add(it["id"])
                continue
            if r["phase"] == letter and it.get("geometry"):
                out.append(r | {"id": it["id"], "item": it})
        return out

    tiles, _ = T.aoi_tiles(aoi)
    hits = [r for t in tiles for sw in ("S1", "S2", "S3")
            for r in records(catalogue.l0_filter(sw, coverage, ptype="SCS__1S"), bbox=_wider(T.tile_box(t)))]
    l0_after = functools.cache(lambda t: catalogue.any_l0_after(t, search=search))
    groups = {}
    for key in sorted({_group(r) for r in hits}):
        sw, gc, mc, tr, fr = key
        recs = [r for r in hits if _group(r) == key]
        over = any(shape(r["item"]["geometry"]).intersects(aoi) for r in recs)
        if over:
            recs += records(catalogue.l0_filter(sw, coverage, mc, tr, fr, ptype="SCS__1S"))
        recs = sorted(catalogue.latest(recs), key=itemgetter("start", "id"))
        products = []
        for r in recs:
            p = catalogue._product(r["item"], L1A)
            # the catalogue may lack a time: the id's stamps always exist
            p["start"], p["end"] = p["start"] or r["start"].isoformat(), p["end"] or r["stop"].isoformat()
            products.append(p | {"cycle": r["cycle"], "baseline": r["baseline"]})
        groups[stack_id(*key)] = {
            "swath": sw, "coverage": gc, "major": mc, "track": tr, "frame": fr, "products": products,
            "footprint_wkt": unary_union([shape(r["item"]["geometry"]) for r in recs]).wkt, "over_aoi": over,
            "direction": recs[-1]["item"]["properties"].get("sat:orbit_state") or "unknown",
            "complete": major_cycle_complete(phase, len({r["cycle"] for r in recs}), recs[-1]["start"], l0_after)}
    return {"groups": groups, "dropped_ids": sorted(dropped)}


def known_footprints(groups: dict, ps: dict) -> dict:
    """{str(frame): WKT} of the L1A groups (find_l1a) with the pass's swath, global coverage, major cycle and track."""
    key = itemgetter("swath", "coverage", "major", "track")
    return {str(g["frame"]): g["footprint_wkt"] for g in groups.values() if key(g) == key(ps)}


def gives_nothing(groups: dict, ps: dict, aoi) -> bool:
    """Whether BPS makes no product over the area from this pass: ESA's L1A (find_l1a) has no frame of it there that
    the pass must make, and what its raw data show of the area lies within FAR_KM beside frames of the same flight. The
    area counts with 5 km more to the north and south: the ends of a frame are tilted, so the ones beside a missing
    frame reach into its place."""
    slices, skip = {e["l0_frame"] for e in ps["cycles"]}, ps.get("skip", {})
    for f, w in known_footprints(groups, ps).items():  # slice n makes frames 5n - 4 to 5n
        if f not in skip and (int(f) + 4) // 5 in slices and wkt.loads(w).intersects(aoi):
            return False
    flight = ps["swath"], ps["major"], ps["cycles"][0]["direction"]
    beside = []
    for g in groups.values():
        if (g["swath"], g["major"], g["direction"]) == flight:
            fp = wkt.loads(g["footprint_wkt"])
            k = FAR_KM / 111.32 / math.cos(math.radians(fp.centroid.y))
            beside += [fp, translate(fp, k), translate(fp, -k)]
    (x0, y0, x1, y1), k = aoi.bounds, 5 / 111.32
    raw = unary_union([wkt.loads(e["footprint_wkt"]) for e in ps["cycles"]]).intersection(box(x0, y0 - k, x1, y1 + k))
    return raw.difference(unary_union(beside)).area == 0


def drop_useless(passes: dict, groups: dict, aoi) -> list[str]:
    """Takes the passes that give nothing over the area out of passes; a line for each."""
    useless = [pid for pid, ps in passes.items() if gives_nothing(groups, ps, aoi)]
    for pid in useless:
        del passes[pid]
    return [f"Pass {pid} left out: its images lie beside the area." for pid in useless]


def reasons(found: dict, more: list[str] = []) -> str:
    """Why nothing was found: more, then what found (find_passes) says; a hint when there is neither."""
    out = list(more)
    # a date left out for newer ones is no reason why nothing was found
    if rows := dict.fromkeys(f"{x['pass']} C{x['cycle']:02d} ({x['reason']})" for x in found["left_out"]
                             if x["reason"] != TOO_OLD):
        out.append(f"Not usable: {', '.join(rows)}.")
    if names := sorted(name for name, letter in PHASE_LETTER.items() if letter in found["other"]):
        out.append(f"There is {names[0]} data there: try mission_phase={names[0]}.")
    if ids := found["dropped_ids"]:
        names_were = "name was" if len(ids) == 1 else "names were"
        out.append(f"{len(ids)} product {names_were} not understood, for example {ids[0]}.")
    return " ".join(out) or ("Try another mission_phase or global_coverage, and check that the coordinates are "
                             "lon lat.")


def _gb(p, kind) -> float:
    return p["size"] / 1e9 if p.get("size") is not None else SIZE_GB[kind]


def _l0_products(entries) -> dict:
    """id -> GB of the distinct RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC of these entries."""
    out = {}
    for e in entries:
        for k, kind in (("raw0s", "RAW__0S"), ("raw0m", "RAW__0M")):
            out[e[k]["id"]] = _gb(e[k], kind)
        for p in (e["orb"], e["att"], *e["tec"]):
            out[p["id"]] = _gb(p, "AUX")
    return out


def _slice_s(e) -> float:
    return (catalogue._utc(e["raw0s"]["end"]) - catalogue._utc(e["raw0s"]["start"])).total_seconds()


def l1_estimates(passes: dict) -> dict:
    """What the L1 runs of these passes take, from their entries' est_runs."""
    entries = [e for ps in passes.values() for e in ps["cycles"]]
    runs = sum(e["est_runs"] for e in entries)
    # a product shared by several entries is downloaded once
    gb = sum(_l0_products(entries).values()) + 2 * SIZE_GB["AUX"]
    biggest = max(sum(_l0_products(ps["cycles"]).values()) for ps in passes.values())
    return {"raw0s": len({e["raw0s"]["id"] for e in entries}), "l1_runs": runs,
            "download_gb": gb, "disk_gb": 2 * biggest + runs * RUN_GB + 5,
            "hours": [(runs * L1_RUN_S[i] + gb * 1000 / MBPS[i]) / 3600 for i in (0, 1)]}


def aux_candidates(types: list[str], search) -> dict[str, list]:
    """Every AUX file of each type; a type without any stops the plan."""
    cands = {t: catalogue.aux_items(t, search=search, newest_only=False) for t in types}
    if empty := [t for t, c in cands.items() if not c]:
        raise PlanError(f"No {' or '.join(empty)} found in the catalogue.")
    return cands


def build_l1_plan(cfg, search=catalogue.search) -> dict:
    found = find_passes(cfg.aoi, cfg.mission_phase, cfg.global_coverage, cfg.baseline, search=search)
    if not found["passes"]:
        msg = f"No {cfg.mission_phase} L0 found for global_coverage {cfg.global_coverage} over the area of interest."
        if found["incomplete"]:
            msg += " (major cycles still being acquired: " + ", ".join(sorted({i["pass"] for i in found["incomplete"]})) + ")"
        raise PlanError(f"{msg} {reasons(found)}")
    del found["other"]  # only for reasons, and no JSON
    cands = aux_candidates(["AUX_INS___", "AUX_PP1___"], search)
    groups = find_l1a(cfg.aoi, cfg.mission_phase, cfg.global_coverage, search=search)["groups"]
    if not cfg.force_l0:
        found["warnings"] += drop_useless(found["passes"], groups, cfg.aoi)
    if not found["passes"]:
        raise PlanError(f"No {cfg.mission_phase} L0 pass gives an image of the area of interest for global_coverage "
                        f"{cfg.global_coverage}: they all lie beside it. Check the area, or try another "
                        "global_coverage.")
    for ps in found["passes"].values():
        ps["known"] = known_footprints(groups, ps)
        for e in ps["cycles"]:
            slices = estimate_frames(wkt.loads(e["footprint_wkt"]), _slice_s(e))
            e["est_frames"], e["est_runs"] = len(slices), sum(f.intersects(cfg.aoi) for f in slices)
    return {"schema": SCHEMA, "inputs_hash": inputs_hash(cfg), "inputs": cfg.public_dict(),
            "searched_at": datetime.now(timezone.utc).isoformat(), **found, "aux_candidates": cands,
            "estimates": l1_estimates(found["passes"])}


def format_l1_plan(plan) -> str:
    est = plan["estimates"]
    L = [f"L1 from L0: {len(plan['passes'])} passes, {est['raw0s']} L0 products, about {est['l1_runs']} L1 runs "
         "(frames over the area x dates, estimated)",
         f"To download: {est['download_gb']:.1f} GB", f"Disk needed: {est['disk_gb']:.1f} GB",
         f"Time: about {est['hours'][0]:.1f} to {est['hours'][1]:.1f} hours"]
    for pid, ps in plan["passes"].items():
        L.append(f"Pass {pid}: " + ", ".join(e["raw0s"]["id"] for e in ps["cycles"]))
    return "\n".join(L + plan_notes(plan))


def plan_notes(plan) -> list[str]:
    """What was left out, is still being acquired, was not understood, and the warnings: the summary's last lines."""
    L = []
    if plan["left_out"]:
        L.append("Left out:")
        L += [f"  {x['pass']} L0 frame {x['l0_frame']} C{x['cycle']:02d}: {x['reason']}" for x in plan["left_out"]]
    if plan["incomplete"]:
        L.append("Major cycles still being acquired:")
        L += [f"  {x.get('stack') or x['pass'] + ' L0 frame ' + str(x['l0_frame'])}: cycles {x['cycles']}, "
              f"newest {x['newest']}" for x in plan["incomplete"]]
    if plan["dropped_ids"]:
        L.append(f"Ids not understood ({len(plan['dropped_ids'])}): " + ", ".join(plan["dropped_ids"]))
    return L + [f"Warning: {w}" for w in plan["warnings"]]


def marker_area(plan) -> dict:
    """What a pass's marker must hold of the area to count for this plan (l1run._pass_key)."""
    aoi = plan["inputs"]["aoi"]
    return {"area": aoi} if "tiff" in plan else {"area": None, "over": aoi}


def _done(out_dir: Path, version: str, pid: str, entries, area: dict) -> bool:
    """True when the pass's marker (written by the L1 run) matches these inputs, this version, its tag and area."""
    try:
        m = json.loads((Path(out_dir) / f"v{version}" / "L1" / f".pass_{pid}.complete").read_text())
    except (OSError, ValueError):
        return False
    ids = sorted(_l0_products(entries))
    return (isinstance(m, dict) and m.get("inputs") == ids and m.get("version") == version
            and m.get("tag") == tag_for(version) and all(m.get(k) == v for k, v in area.items())
            and not m.get("info", {}).get("left_out"))  # an L1C run left frames out: the pass is not done for L1


def remaining_l1_gb(plan, out_dir: Path, version: str) -> float:
    return sum(sum(_l0_products(ps["cycles"]).values()) for pid, ps in plan["passes"].items()
               if not _done(out_dir, version, pid, ps["cycles"], marker_area(plan)))


def remaining_disk_gb(plan, out_dir: Path, version: str) -> float:
    """What disk_gb is for the passes without a valid marker: finished passes are already on the disk."""
    todo = [ps for pid, ps in plan["passes"].items()
            if not _done(out_dir, version, pid, ps["cycles"], marker_area(plan))]
    biggest = max((sum(_l0_products(ps["cycles"]).values()) for ps in todo), default=0)
    return 2 * biggest + RUN_GB * sum(e["est_runs"] for ps in todo for e in ps["cycles"]) + 5


def check_l1_limits(plan, cfg, in_dir: Path, out_dir: Path) -> None:
    refuse_over_limits(remaining_l1_gb(plan, out_dir, cfg.bps_version),
                       remaining_disk_gb(plan, out_dir, cfg.bps_version), cfg, in_dir)


def refuse_over_limits(rem: float, need: float, cfg, in_dir: Path) -> None:
    """rem GB still to download against max_download_gb, need GB against the free space."""
    if rem > cfg.max_download_gb:
        raise PlanError(f"The run needs to download {rem:.1f} GB, more than "
                        f"max_download_gb={cfg.max_download_gb:g}. Raise max_download_gb "
                        "or choose a smaller area.")
    probe = Path(in_dir)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1e9
    if free < need:
        raise PlanError(f"Not enough disk space: {need:.1f} GB needed, "
                        f"{free:.1f} GB free on the input folder.")
