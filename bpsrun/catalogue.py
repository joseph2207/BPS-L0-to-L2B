"""MAAP STAC catalogue: search, Latest rule, stacks, tile membership, AUX, previous FD."""
import logging
import os
import re
import time
from datetime import datetime, timezone

import requests
from shapely import wkt
from shapely.geometry import shape
from shapely.ops import unary_union

from bpsrun.tiles import tile_box

DEFAULT_URL = "https://catalog.maap.eo.esa.int/catalogue"
log = logging.getLogger(__name__)
BACKOFF = 1  # seconds; attempt n waits BACKOFF * 2**n; tests set 0
RETRIES = 5
TAIL = re.compile(r"_T(\d{3}|___)_F(\d{3}|___)_(\d\d|__)_([0-9A-Z]{6})$")


class CatalogueError(Exception):
    pass


# CQL2 filter strings: all built here. Property-value formats are still to be
# validated against the real catalogue (Task 16).
def l1c_filter(swath: str, phase: str, coverage: int, baseline: str) -> str:
    return (f"product:type='{swath}_STA__1S' and eofeos:mission_phase='{phase}' "
            f"and eofeos:global_coverage_id='{coverage}' and version='{baseline}'")


def stack_filter(stack_id: str, swath: str, phase: str, coverage: int, baseline: str) -> str:
    return (f"eofeos:stack_id='{stack_id}' and product:type='{swath}_STA__1S' "
            f"and eofeos:mission_phase='{phase}' and eofeos:global_coverage_id='{coverage}' "
            f"and version='{baseline}'")


def aux_filter(product_type: str) -> str:
    return f"product:type='{product_type}'"


def fd_filter(phase: str, coverage: int) -> str:
    return (f"product:type='FP_FD__L2A' and eofeos:mission_phase='{phase}' "
            f"and eofeos:global_coverage_id='{coverage}'")


ID = re.compile(r"^BIO_(S[123])_([A-Z0-9_]{7})_(\d{8}T\d{6})_(\d{8}T\d{6})_([TI])_G(\d\d)_M(\d\d)_C(\d\d|DR)"
                r"_T(\d{3})_F(\d{3}|___)_(\d\d)_([0-9A-Z]{6})$")
AUX_TAIL = re.compile(r"_(\d{8}T\d{6})_(\d{8}T\d{6})_(\d\d)_([0-9A-Z]{6})$")
AUX_COLLECTIONS = ["BiomassAux", "BiomassAuxIOC", "BiomassAuxRest"]


def _stamp(s):
    return datetime.strptime(s, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)


def parse_id(pid: str, drift: bool = False) -> dict:
    """The parts of a level product's id. drift: also the products of the orbit drift periods ("CDR"), as cycle 0."""
    m = ID.match(pid)
    if not m or (m[8] == "DR" and not drift):
        raise ValueError(f"unrecognised product id: {pid}")
    sw, pt, a, b, ph, gc, mc, cy, tr, fr, bl, gen = m.groups()
    return {"swath": sw, "ptype": pt, "start": _stamp(a), "stop": _stamp(b), "phase": ph,
            "gc": int(gc), "mc": int(mc), "cycle": 0 if cy == "DR" else int(cy), "track": int(tr),
            "frame": None if fr == "___" else int(fr), "baseline": bl, "gen": int(gen, 36)}


def l0_filter(swath, coverage, major=None, track=None, frame=None, ptype="RAW__0S") -> str:
    f = f"product:type='{swath}_{ptype}' and eofeos:global_coverage_id={coverage}"
    for k, v in (("eofeos:major_cycle_id", major), ("track", track), ("frame", frame)):
        if v is not None:
            f += f" and {k}={v}"
    return f


def _get(url, params=None):
    last = "no attempt"
    for n in range(RETRIES + 1):
        if n:
            time.sleep(BACKOFF * 2 ** (n - 1))
        try:
            r = requests.get(url, params=params, timeout=20)
        except requests.RequestException as e:
            last = type(e).__name__
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last = f"HTTP {r.status_code}"
            continue
        if r.status_code != 200:
            why = " ".join(r.text.split())[:300]
            raise CatalogueError(f"catalogue answered HTTP {r.status_code} for {_query(url, params)}: {why}")
        return r.json()
    raise CatalogueError(f"catalogue unreachable after {RETRIES + 1} attempts ({last}): {_query(url, params)}")


def _query(url, params):
    """The request as a readable URL (catalogue searches carry no credentials)."""
    return url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")


def stac_range(start: datetime, end: datetime) -> str:
    """A closed STAC datetime range in UTC ending in Z, as ESA's scripts send it (MAAP's catalogue answered
    HTTP 400 to a range written with "+00:00" and an open end)."""
    return "/".join(t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for t in (start, end))


def search(collection, cql, bbox=None, url=None, datetime=None, max_items=None):
    base = (url or os.environ.get("BPSRUN_STAC_URL") or DEFAULT_URL).rstrip("/")
    if not isinstance(collection, str):
        collection = ",".join(collection)
    params = {"collections": collection, "limit": min(100, max_items or 100)}
    if cql is not None:
        params.update({"filter": cql, "filter-lang": "cql2-text"})
    if datetime:
        params["datetime"] = datetime
    if bbox:
        params["bbox"] = ",".join(str(v) for v in bbox)
    items, page, nxt = [], _get(base + "/search", params), True
    while nxt:
        items += page.get("features", [])
        nxt = next((l["href"] for l in page.get("links", []) if l.get("rel") == "next"), None)
        if max_items and len(items) >= max_items:
            return items[:max_items]
        if nxt:
            page = _get(nxt)
    return items


def id_tail(product_id: str) -> dict:
    m = TAIL.search(product_id)
    if not m:
        raise ValueError(f"unrecognised product id: {product_id}")
    track, frame, baseline, gen = m.groups()
    return {"track": None if track == "___" else track,
            "frame": None if frame == "___" else frame,
            "baseline": None if baseline == "__" else baseline,
            "gen": int(gen, 36)}


def _valid(items):
    out = []
    for it in items:
        try:
            id_tail(it["id"])
            out.append(it)
        except ValueError:
            log.warning("dropping item with unrecognised id: %s", it.get("id"))
    return out


def latest(items):
    best = {}
    for it in items:
        k = it["id"].rsplit("_", 1)[0]
        if k not in best or id_tail(it["id"])["gen"] > id_tail(best[k]["id"])["gen"]:
            best[k] = it
    return list(best.values())


def _product(item, collection):
    p = item["properties"]
    return {"id": item["id"], "href": item["assets"]["product"]["href"],
            "size": item["assets"]["product"].get("file:size"),
            "collection": collection, "start": p.get("start_datetime") or p.get("datetime"),
            "end": p.get("end_datetime")}


def find_stacks(search_tiles, phase, coverage, baseline, search=search):
    seen, stack_ids = {}, {}
    for t in search_tiles:
        for swath in ("S1", "S2", "S3"):
            for it in search("BiomassLevel1c", l1c_filter(swath, phase, coverage, baseline),
                             bbox=tile_box(t).bounds):
                seen[it["id"]] = it
                if sid := it["properties"].get("eofeos:stack_id"):
                    stack_ids[sid] = swath
    # a tile only sees the part of a stack that crosses it: fetch each stack whole
    for sid, swath in sorted(stack_ids.items()):
        for it in search("BiomassLevel1c", stack_filter(sid, swath, phase, coverage, baseline)):
            seen[it["id"]] = it
    groups = {}
    for it in latest(_valid(seen.values())):
        if sid := it["properties"].get("eofeos:stack_id"):
            groups.setdefault(sid, []).append(it)
    stacks, skipped = {}, []
    for sid in sorted(set(stack_ids) - set(groups)):
        skipped.append({"stack_id": sid, "reason": "0 product(s) with a valid id; a stack needs 2 to 8"})
    for sid, its in sorted(groups.items()):
        if not 2 <= len(its) <= 8:
            skipped.append({"stack_id": sid, "reason": f"{len(its)} product(s); a stack needs 2 to 8"})
            continue
        its.sort(key=lambda i: i["id"])
        stacks[sid] = {"swath": its[0]["properties"]["product:type"][:2],
                       "products": [_product(i, "BiomassLevel1c") for i in its],
                       "footprint_wkt": unary_union([shape(i["geometry"]) for i in its]).wkt}
    return stacks, skipped


def membership(stacks, tiles):
    foot = {sid: wkt.loads(s["footprint_wkt"]) for sid, s in stacks.items()}
    return {t: [sid for sid, f in foot.items() if f.intersection(tile_box(t)).area > 0]
            for t in tiles}


def _utc(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def aux_items(product_type, collections=AUX_COLLECTIONS, search=search, datetime=None,
              newest_only: bool = True) -> list[dict]:
    """One entry per id, sorted by id; with newest_only, one per (type, start, stop, baseline): the newest creation."""
    kw = {"datetime": datetime} if datetime else {}
    out = {}
    for it in search(collections[0] if len(collections) == 1 else collections, aux_filter(product_type), **kw):
        m = AUX_TAIL.search(it["id"])
        if not m:
            log.warning("dropping item with unrecognised id: %s", it.get("id"))
            continue
        p = _product(it, it.get("collection") or collections[0])
        p["start"] = p["start"] or _stamp(m[1]).isoformat()
        p["end"] = p["end"] or _stamp(m[2]).isoformat()
        p["baseline"], p["created"] = int(m[3]), int(m[4], 36)
        out[it["id"]] = p
    if newest_only:
        best = {}
        for p in out.values():
            k = p["id"][:-7]
            if k not in best or p["created"] > best[k]["created"]:
                best[k] = p
        out = {p["id"]: p for p in best.values()}
    return sorted(out.values(), key=lambda p: p["id"])


def rank_aux(items, baseline, times) -> list[dict]:
    times = [_utc(t.isoformat()) for t in times]

    def covers(p):
        return all(_utc(p["start"]) <= t <= _utc(p["end"]) for t in times)
    # stable: ties stay in id order
    return sorted(sorted(items, key=lambda p: p["id"]),
                  key=lambda p: (p["baseline"] == int(baseline), covers(p), p["created"]), reverse=True)


def aux_candidates(product_type, baseline, acq_times, search=search) -> list[dict]:
    """The AUX files of this type, best first. The first is find_aux_files.py's choice: the newest
    file with the requested baseline, or else the newest file of the other baselines, with files
    valid on every acquisition date first. The run uses the first one its BPS version can read."""
    # every creation stays a candidate (the run uses the first one its BPS version can read)
    items = aux_items(product_type, ["BiomassAux"], search, newest_only=False)
    if not items:
        raise CatalogueError(f"No {product_type} AUX file found in the catalogue.")
    if not any(x["baseline"] == int(baseline) for x in items):
        have = ", ".join(f"{b:02d}" for b in sorted({x["baseline"] for x in items}))
        log.warning("No %s AUX file with baseline %s (baselines in the catalogue: %s): "
                    "using the newest file of another baseline.", product_type, baseline, have)
    return rank_aux(items, baseline, acq_times)


FAR_END = datetime(2100, 1, 1, tzinfo=timezone.utc)  # ponytail: a closed range's end for "any L0 after t"


def any_l0_after(t, search=search) -> bool:
    return bool(search("BiomassLevel0", None, datetime=stac_range(t, FAR_END), max_items=1))


def previous_fd(stack, phase, coverage, search=search):
    foot = wkt.loads(stack["footprint_wkt"])
    want = id_tail(stack["products"][0]["id"])
    items = _valid(search("BiomassLevel2a", fd_filter(phase, coverage - 1), bbox=foot.bounds))
    ok = [i for i in items
          if (t := id_tail(i["id"]))["track"] == want["track"] and t["frame"] == want["frame"]
          and shape(i["geometry"]).intersection(foot).area > 0]
    if not ok:
        return None
    return _product(max(ok, key=lambda i: id_tail(i["id"])["gen"]), "BiomassLevel2a")
