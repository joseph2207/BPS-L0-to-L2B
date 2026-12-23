"""Catalogue item builders and an in-memory catalogue for tests."""
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from shapely.geometry import box, shape

from bpsrun.catalogue import AUX_TAIL, _stamp, parse_id


def level_id(swath="S3", ptype="RAW__0S", start="20261027T235642", stop="20261027T235836", phase="T",
             gc=1, mc=5, cycle=1, track=30, frame=4, baseline="01", gen="DZZH7V") -> str:
    f = "___" if frame is None else f"{frame:03d}"
    return f"BIO_{swath}_{ptype}_{start}_{stop}_{phase}_G{gc:02d}_M{mc:02d}_C{cycle:02d}_T{track:03d}_F{f}_{baseline}_{gen}"


def aux_id(ptype, start, stop, baseline="01", created="E005HC") -> str:
    return f"BIO_{ptype}_{start}_{stop}_{baseline}_{created}"


def item(pid, geometry=None, start=None, stop=None, direction=None, datatake=None, bps=None) -> dict:
    try:
        p = parse_id(pid, drift=True)
        props = {"product:type": f"{p['swath']}_{p['ptype']}", "eofeos:global_coverage_id": p["gc"],
                 "eofeos:major_cycle_id": p["mc"], "track": p["track"], "frame": p["frame"],
                 "version": p["baseline"]}
        a, b = p["start"], p["stop"]
    except ValueError:
        m = AUX_TAIL.search(pid)
        props = {"product:type": pid[4:14], "version": m[3]}
        a, b = _stamp(m[1]), _stamp(m[2])
    props["start_datetime"] = start or a.isoformat()
    props["end_datetime"] = stop or b.isoformat()
    if direction:
        props |= {"sat:orbit_state": direction, "eopf:datatake_id": datatake, "processing:software": {"BPS": bps}}
    return {"id": pid, "geometry": geometry, "properties": props,
            "assets": {"product": {"href": f"https://example.invalid/{pid}.zip", "file:size": 1}}}


def _utc(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class FakeCatalogue:
    def __init__(self, items):
        self.items, self.calls = items, []

    def search(self, collection, cql, bbox=None, url=None, datetime=None, max_items=None):
        self.calls.append((collection, cql, bbox, datetime, max_items))
        cols = collection.split(",") if isinstance(collection, str) else collection
        out = {i["id"]: i for c in cols for i in self.items.get(c, [])}.values()
        for clause in (cql.split(" and ") if cql else []):
            k, v = clause.split("=", 1)
            out = [i for i in out if str(i["properties"].get(k)) == v.strip("'")]
        if bbox:
            bb = box(*bbox)
            out = [i for i in out if i["geometry"] is None or shape(i["geometry"]).intersects(bb)]
        if datetime:
            lo, hi = datetime.split("/")
            out = [i for i in out
                   if (hi == ".." or _utc(i["properties"]["start_datetime"]) <= _utc(hi))
                   and (lo == ".." or _utc(i["properties"].get("end_datetime") or i["properties"]["start_datetime"]) >= _utc(lo))]
        out = sorted(out, key=lambda i: i["id"])
        return out[:max_items] if max_items else out

    def route(self):
        def handler(h):
            q = {k: v[0] for k, v in parse_qs(urlsplit(h.path).query).items()}
            bbox = [float(v) for v in q["bbox"].split(",")] if "bbox" in q else None
            found = self.search(q["collections"], q.get("filter"), bbox, datetime=q.get("datetime"),
                                max_items=int(q["limit"]))
            data = json.dumps({"features": found, "links": []}).encode()
            h.send_response(200)
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data)
        return handler
