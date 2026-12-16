import functools
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from shapely import wkt
from shapely.geometry import box, shape

from bpsrun import catalogue
from bpsrun.catalogue import CatalogueError
from tests.fakeserver import serve

FIX = Path(__file__).parent / "fixtures" / "stac"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text())


def reply(h, body, status=200):
    data = json.dumps(body).encode()
    h.send_response(status)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def query(h):
    return {k: v[0] for k, v in parse_qs(urlsplit(h.path).query).items()}


def fc(items):
    return {"type": "FeatureCollection", "features": items, "links": []}


def stac_route(items_by_collection):
    """GET /search that applies product:type, stack_id and bbox of the query to fixture items."""
    def handler(h):
        q = query(h)
        items = items_by_collection[q["collections"]]
        f = q["filter"]
        if m := re.search(r"product:type='(\w+)'", f):
            items = [i for i in items if i["properties"]["product:type"] == m[1]]
        if m := re.search(r"stack_id='(\w+)'", f):
            items = [i for i in items if i["properties"]["eofeos:stack_id"] == m[1]]
        if "bbox" in q:
            bb = box(*map(float, q["bbox"].split(",")))
            items = [i for i in items if i["geometry"] is None or shape(i["geometry"]).intersection(bb).area > 0]
        reply(h, fc(items))
    return {("GET", "/search"): handler}


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(catalogue, "BACKOFF", 0)


def test_paging_follows_next():
    seen = []

    def handler(h):
        q = query(h)
        seen.append(q)
        name = "page2" if q.get("page") == "2" else "page1"
        reply(h, json.loads((FIX / f"{name}.json").read_text().replace("BASE", base)))
    with serve({("GET", "/search"): handler}) as base:
        items = catalogue.search("BiomassAux", "x='1'", bbox=(1, 2, 3, 4), url=base + "/")
    assert [i["id"] for i in items] == ["a", "b", "c"]
    assert seen[0]["collections"] == "BiomassAux" and seen[0]["filter"] == "x='1'"
    assert seen[0]["filter-lang"] == "cql2-text" and seen[0]["limit"] == "100"
    assert seen[0]["bbox"] == "1,2,3,4"


@pytest.mark.parametrize("failures,ok", [(1, True), (6, False)])
def test_retry_then_fail(failures, ok):
    n = []

    def handler(h):
        n.append(1)
        if len(n) <= failures:
            reply(h, {}, 503)
        else:
            reply(h, fc([{"id": "z"}]))
    with serve({("GET", "/search"): handler}) as base:
        if ok:
            assert catalogue.search("c", "f", url=base) == [{"id": "z"}]
        else:
            with pytest.raises(CatalogueError):
                catalogue.search("c", "f", url=base)
    assert len(n) == min(failures + 1, 6)


def test_id_tail():
    t = catalogue.id_tail("BIO_S1_STA__1S_20170101T060307_20170101T060332_I_G03_M03_C03_T000_F003_05_D4XNNT")
    assert t == {"track": "000", "frame": "003", "baseline": "05", "gen": int("D4XNNT", 36)}
    assert catalogue.id_tail(load("aux")[0]["id"])["track"] is None
    with pytest.raises(ValueError):
        catalogue.id_tail("garbage")


def test_latest():
    items = load("l1c")[:2]
    assert [i["id"][-6:] for i in catalogue.latest(items)] == ["D4XNNU"]


@pytest.fixture
def l1c_search():
    with serve(stac_route({"BiomassLevel1c": load("l1c")})) as base:
        yield functools.partial(catalogue.search, url=base)


def test_stack_crossing_tiles_complete(l1c_search):
    # tile N10E020 alone only touches 2 of the 3 acquisitions; the stack_id re-query completes it
    stacks, _ = catalogue.find_stacks(["N10E020"], "INTERFEROMETRIC", 2, "05", search=l1c_search)
    s = stacks["STK_AB"]
    assert s["swath"] == "S1" and len(s["products"]) == 3  # duplicate acquisition collapsed
    assert {p["id"][-6:] for p in s["products"]} == {"D4XNNU", "D4XNNT"}
    assert s["products"][0]["href"].startswith("https://example.test/") and s["products"][0]["size"]
    assert wkt.loads(s["footprint_wkt"]).bounds == (20.0, 10.0, 22.0, 11.0)


def test_small_stack_skipped(l1c_search):
    stacks, skipped = catalogue.find_stacks(["N10E030"], "INTERFEROMETRIC", 2, "05", search=l1c_search)
    assert stacks == {}
    assert skipped[0]["stack_id"] == "STK_SMALL" and "2 to 8" in skipped[0]["reason"]


def test_membership_area(l1c_search):
    stacks, _ = catalogue.find_stacks(["N10E020"], "INTERFEROMETRIC", 2, "05", search=l1c_search)
    m = catalogue.membership(stacks, ["N10E020", "N10E021", "N10E022", "N11E020"])
    # the footprint ends exactly at lon 22: N10E022 shares only an edge
    assert m == {"N10E020": ["STK_AB"], "N10E021": ["STK_AB"], "N10E022": [], "N11E020": []}


def test_aux_baseline_required():
    with serve(stac_route({"BiomassAux": load("aux")})) as base:
        s = functools.partial(catalogue.search, url=base)
        t = [datetime(2017, 6, 1, tzinfo=timezone.utc)]
        with pytest.raises(CatalogueError, match="01, 02"):
            catalogue.select_aux("AUX_PP1", "03", t, search=s)
        p = catalogue.select_aux("AUX_PP1", "02", t, search=s)
    assert p["id"].endswith("_02_AAAAAZ") and p["collection"] == "BiomassAux"  # ZZZZZZ does not cover 2017


def test_previous_fd_match(l1c_search):
    stacks, _ = catalogue.find_stacks(["N10E020"], "INTERFEROMETRIC", 2, "05", search=l1c_search)
    seen = []

    def handler(h):
        seen.append(query(h))
        stac_route({"BiomassLevel2a": load("l2a_fd")})[("GET", "/search")](h)
    with serve({("GET", "/search"): handler}) as base:
        s = functools.partial(catalogue.search, url=base)
        p = catalogue.previous_fd(stacks["STK_AB"], "INTERFEROMETRIC", 2, search=s)
        none = catalogue.previous_fd({**stacks["STK_AB"], "products": [{"id": p["id"].replace("_F003_", "_F009_")}]},
                                     "INTERFEROMETRIC", 2, search=s)
    assert "global_coverage_id='1'" in seen[0]["filter"]
    assert p["id"].endswith("_T000_F003_02_AAAAAB")  # same frame, highest gen; F004 and far-away ignored
    assert none is None


def test_bad_id_dropped_with_warning(l1c_search, caplog):
    bad = dict(load("l1c")[0], id="BIO_S1_STA__1S_BAD")
    def search(coll, cql, bbox=None):
        return l1c_search(coll, cql, bbox=bbox) + [bad]
    with caplog.at_level("WARNING", logger="bpsrun.catalogue"):
        stacks, _ = catalogue.find_stacks(["N10E020"], "INTERFEROMETRIC", 2, "05", search=search)
    assert all(p["id"] != bad["id"] for s in stacks.values() for p in s["products"])
    assert any(r.levelname == "WARNING" and bad["id"] in r.getMessage() for r in caplog.records)


def test_stack_requery_filter_is_pinned(l1c_search):
    seen = []
    def search(coll, cql, bbox=None):
        seen.append((cql, bbox))
        return l1c_search(coll, cql, bbox=bbox)
    catalogue.find_stacks(["N10E020"], "INTERFEROMETRIC", 2, "05", search=search)
    (cql, bbox), = [x for x in seen if "stack_id=" in x[0]]
    assert bbox is None
    for part in ("stack_id='STK_AB'", "product:type='S1_STA__1S'", "mission_phase='INTERFEROMETRIC'",
                 "global_coverage_id='2'", "version='05'"):
        assert part in cql
