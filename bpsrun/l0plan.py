"""L0 passes over the area: one RAW_0S per cycle with its RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC."""
import functools
from datetime import datetime, time, timedelta
from operator import itemgetter

from shapely.geometry import shape

from bpsrun import catalogue, tiles as T

PHASE_LETTER = {"TOMOGRAPHIC": "T", "INTERFEROMETRIC": "I"}
NOMINAL_CYCLES = {"TOMOGRAPHIC": 7, "INTERFEROMETRIC": 3}
DONE_AFTER_DAYS = {"TOMOGRAPHIC": 24, "INTERFEROMETRIC": 12}
MAX_CYCLES = 8
RAW0M_MARGIN_S = 20
AUX_MARGIN_S = 10
L0 = "BiomassLevel0"
MIDNIGHT, LAST_SECOND = time(0, 0, 0), time(23, 59, 59)
_group = itemgetter("swath", "gc", "mc", "track", "frame")


def pass_id(swath, gc, mc, track) -> str:
    return f"{swath}_G{gc:02d}_M{mc:02d}_T{track:03d}"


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


def match_covering(raw: dict, files: list[dict], baseline: str) -> dict | None:
    """The AUX_ORB or AUX_ATT file (aux_items products) that contains the RAW_0S, with ESA's JOBuilder margins:
    10 s, except at a 00:00:00 start and a 23:59:59 stop. By _order, the start closest to the RAW_0S's first."""
    start, stop, margin = _t(raw["start"]), _t(raw["stop"]), timedelta(seconds=AUX_MARGIN_S)

    def covers(f):
        a, b = _t(f["start"]), _t(f["end"])
        return ((a if a.time() == MIDNIGHT else a - margin) <= start
                and stop <= (b if b.time() == LAST_SECOND else b + margin))
    return min((f for f in files if covers(f)), key=lambda f: _order(f, baseline, abs(_t(f["start"]) - start)),
               default=None)


def match_tec(raw: dict, files: list[dict], baseline: str) -> list[dict]:
    """Every daily AUX_TEC file that overlaps the RAW_0S, the first per day by _order, at most 2, by start."""
    start, stop = _t(raw["start"]), _t(raw["stop"])
    days = {}
    for f in sorted(files, key=lambda f: (_t(f["start"]), _order(f, baseline))):
        a, b = _t(f["start"]), _t(f["end"])
        if a.time() == MIDNIGHT and b.time() == LAST_SECOND and a <= stop and start <= b:
            days.setdefault(a.date(), f)
    return list(days.values())[:2]


def find_passes(aoi, phase: str, coverage: int, baseline: str, search=catalogue.search) -> dict:
    """The L0 groups (swath, global coverage, major cycle, track, L0 frame) over the AOI whose major cycle is
    complete, by pass, each cycle with its RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC (spec 6.3 steps 1, 4, 5)."""
    letter, dropped = PHASE_LETTER[phase], set()

    def l0_records(cql, **kw):
        """parse_id dicts, with "id" and "item", of the L0 items of the phase; unparsable ids go to dropped."""
        out = []
        for it in search(L0, cql, **kw):
            try:
                r = catalogue.parse_id(it["id"])
            except ValueError:
                dropped.add(it["id"])
                continue
            if r["phase"] == letter:
                out.append(r | {"id": it["id"], "item": it})
        return out

    tiles, warnings = T.aoi_tiles(aoi)
    hits = [r for t in tiles for sw in ("S1", "S2", "S3")
            for r in l0_records(catalogue.l0_filter(sw, coverage), bbox=T.tile_box(t).bounds)
            if shape(r["item"]["geometry"]).intersects(aoi)]
    l0_after = functools.cache(lambda t: catalogue.any_l0_after(t, search=search))
    kept, left_out, incomplete = {}, [], []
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
        # ponytail: rounded up to midnight so that groups share one query per day (up to a day late, never early)
        due = newest["start"] + timedelta(days=DONE_AFTER_DAYS[phase])
        after = due.replace(hour=0, minute=0, second=0) + (timedelta(days=1) if due.time() != MIDNIGHT else timedelta())
        if len(raws) < NOMINAL_CYCLES[phase] and not l0_after(after):
            incomplete.append({"pass": pid, "l0_frame": fr, "cycles": [r["cycle"] for r in raws],
                               "newest": catalogue._product(newest["item"], L0)["start"]})
            continue
        left_out += [{"pass": pid, "l0_frame": fr, "cycle": r["cycle"],
                      "reason": f"more than {MAX_CYCLES} cycles: the latest {MAX_CYCLES} are used"}
                     for r in raws[:-MAX_CYCLES]]
        kept.setdefault((sw, gc, mc, tr), []).extend(raws[-MAX_CYCLES:])

    passes = {}
    for (sw, gc, mc, tr), raws in sorted(kept.items()):
        pid = pass_id(sw, gc, mc, tr)
        lo, hi = min(r["start"] for r in raws), max(r["stop"] for r in raws)
        hour, day = timedelta(hours=1), timedelta(days=1)
        raw0ms = l0_records(catalogue.l0_filter(sw, coverage, mc, tr, ptype="RAW__0M"),
                            datetime=f"{(lo - hour).isoformat()}/{(hi + hour).isoformat()}")
        orbs, atts, tecs = (catalogue.aux_items(t, search=search,
                                                datetime=f"{(lo - day).isoformat()}/{(hi + day).isoformat()}")
                            for t in ("AUX_ORB___", "AUX_ATT___", "AUX_TEC___"))
        entries = []
        for r in sorted(raws, key=itemgetter("frame", "cycle")):
            m, orb, att = (match_raw0m(r, raw0ms), match_covering(r, orbs, r["baseline"]),
                           match_covering(r, atts, r["baseline"]))
            if missing := [why for why, x in (("no RAW_0M", m), ("no AUX_ORB", orb), ("no AUX_ATT", att)) if x is None]:
                left_out.append({"pass": pid, "l0_frame": r["frame"], "cycle": r["cycle"],
                                 "reason": ", ".join(missing)})
                continue
            entries.append({"raw0s": catalogue._product(r["item"], L0), "raw0m": catalogue._product(m["item"], L0),
                            "orb": orb, "att": att, "tec": match_tec(r, tecs, r["baseline"]),
                            "l0_frame": r["frame"], "cycle": r["cycle"], "baseline": r["baseline"],
                            "footprint_wkt": shape(r["item"]["geometry"]).wkt})
        if entries:
            passes[pid] = {"swath": sw, "coverage": gc, "major": mc, "track": tr, "cycles": entries}
    return {"passes": passes, "left_out": left_out, "incomplete": incomplete, "dropped_ids": sorted(dropped),
            "warnings": warnings}
