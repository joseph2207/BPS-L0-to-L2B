import functools
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from shapely import wkt
from shapely.geometry import box, shape

from bpsrun import catalogue
from bpsrun.catalogue import (CatalogueError, aux_items, any_l0_after, l0_filter, parse_id, search)
from tests.catitems import FakeCatalogue, aux_id, item, level_id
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


@pytest.fixture
def aux_search():
    with serve(stac_route({"BiomassAux": load("aux")})) as base:
        yield functools.partial(catalogue.search, url=base)


IN_2017 = [datetime(2017, 6, 1, tzinfo=timezone.utc)]


def _aux_item(name, start, end):
    return {"id": name, "geometry": None,
            "properties": {"product:type": "AUX_PP2_2A", "start_datetime": start, "end_datetime": end},
            "assets": {"product": {"href": f"https://example.test/{name}.zip", "file:size": 1}}}


def test_aux_newest_with_the_baseline(aux_search):
    # as find_aux_files.py: the newest file with the requested baseline comes first. The run tries
    # the others in this order when the chosen BPS version cannot read it.
    c = catalogue.aux_candidates("AUX_PP2_2A", "02", IN_2017, search=aux_search)
    assert [p["id"][-9:] for p in c] == [  # ZZZZZZ is not valid in 2017
        "02_AAAAAZ", "02_AAAAAB", "02_ZZZZZZ", "01_AAAAZZ", "01_AAAAAA"]
    assert c[0]["collection"] == "BiomassAux"
    c = catalogue.aux_candidates("AUX_PP2_2A", "1", IN_2017, search=aux_search)
    assert c[0]["id"].endswith("_01_AAAAZZ")


def test_aux_newest_other_baseline_when_missing(aux_search, caplog):
    # as find_aux_files.py: no file with baseline 03, so the newest file of any other baseline,
    # by creation date: 01_AAAAZZ is newer than every baseline-02 file valid in 2017
    with caplog.at_level(logging.WARNING, logger="bpsrun.catalogue"):
        c = catalogue.aux_candidates("AUX_PP2_2A", "03", IN_2017, search=aux_search)
    assert c[0]["id"].endswith("_01_AAAAZZ") and len(c) == 5
    assert "No AUX_PP2_2A AUX file with baseline 03 (baselines in the catalogue: 01, 02)" in caplog.text


def test_aux_catalogue_names():
    # the three AUX_PP2_2A files the MAAP catalogue returned to the first job on ESA MAAP Processing
    items = [_aux_item("BIO_AUX_PP2_2A_20250522T000000_20261231T000000_01_DLY0A4",
                       "2025-05-22T00:00:00Z", "2026-12-31T00:00:00Z"),
             _aux_item("BIO_AUX_PP2_2A_20250522T000000_20270410T000000_02_E1DPJ4",
                       "2025-05-22T00:00:00Z", "2027-04-10T00:00:00Z"),
             _aux_item("BIO_AUX_PP2_2A_20250522T000000_20261231T000000_02_DQ9ISI",
                       "2025-05-22T00:00:00Z", "2026-12-31T00:00:00Z")]
    with serve(stac_route({"BiomassAux": items})) as base:
        s = functools.partial(catalogue.search, url=base)
        jan_2026 = [datetime(2026, 1, 15, tzinfo=timezone.utc)]
        c = catalogue.aux_candidates("AUX_PP2_2A", "02", jan_2026, search=s)
    assert [p["id"][-9:] for p in c] == ["02_E1DPJ4", "02_DQ9ISI", "01_DLY0A4"]


def test_aux_none_found(caplog):
    with serve(stac_route({"BiomassAux": [_aux_item("BIO_AUX_PP2_2A_X", None, None)]})) as base:
        s = functools.partial(catalogue.search, url=base)
        with pytest.raises(CatalogueError, match="No AUX_PP2_2A AUX file found in the catalogue"):
            catalogue.aux_candidates("AUX_PP2_2A", "02", IN_2017, search=s)
    assert "dropping item with unrecognised id: BIO_AUX_PP2_2A_X" in caplog.text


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


RAW0S = "BIO_S3_RAW__0S_20261027T235642_20261027T235836_T_G01_M05_C01_T030_F004_01_DZZH7V"
RAW0M = "BIO_S3_RAW__0M_20261027T235642_20261028T000156_T_G01_M05_C01_T030_F____01_E005BJ"


def test_parse_id_reads_every_field():
    p = parse_id(RAW0S)
    assert (p["swath"], p["ptype"], p["phase"], p["gc"], p["mc"], p["cycle"], p["track"], p["frame"], p["baseline"]) == \
        ("S3", "RAW__0S", "T", 1, 5, 1, 30, 4, "01")
    assert p["start"] == datetime(2026, 10, 27, 23, 56, 42, tzinfo=timezone.utc) and p["gen"] == int("DZZH7V", 36)
    assert parse_id(RAW0M)["frame"] is None
    assert parse_id(RAW0S.replace("_T_G01_", "_I_G01_"))["phase"] == "I"
    with pytest.raises(ValueError):
        parse_id("BIO_AUX_ORB____20261027T235627_20261028T000156_01_E005HC")


def test_builders_reproduce_the_notebook_ids():
    assert level_id() == RAW0S
    assert level_id(ptype="RAW__0M", stop="20261028T000156", frame=None, gen="E005BJ") == RAW0M
    assert aux_id("AUX_ORB___", "20261027T235627", "20261028T000156") == \
        "BIO_AUX_ORB____20261027T235627_20261028T000156_01_E005HC"


def test_search_sends_collections_and_time_and_stops_at_max_items():
    seen = []

    def handler(h):
        q = parse_qs(urlsplit(h.path).query)
        seen.append(q)
        nxt = f"http://{h.headers['Host']}/search?page=2"
        body = json.dumps({"features": [{"id": "a"}], "links": [{"rel": "next", "href": nxt}]})
        h.send_response(200)
        h.end_headers()
        h.wfile.write(body.encode())
    with serve({("GET", "/search"): handler}) as base:
        out = search(["BiomassAux", "BiomassAuxIOC"], None, url=base,
                     datetime="2026-10-27T00:00:00+00:00/..", max_items=1)
    assert out == [{"id": "a"}] and len(seen) == 1
    assert seen[0]["collections"] == ["BiomassAux,BiomassAuxIOC"] and "filter" not in seen[0]
    assert seen[0]["datetime"] == ["2026-10-27T00:00:00+00:00/.."] and seen[0]["limit"] == ["1"]


def test_l0_filter_uses_unquoted_integers():
    assert l0_filter("S3", 1, 5, 30, 4) == ("product:type='S3_RAW__0S' and eofeos:global_coverage_id=1 "
                                            "and eofeos:major_cycle_id=5 and track=30 and frame=4")
    assert l0_filter("S1", 2, ptype="RAW__0M") == "product:type='S1_RAW__0M' and eofeos:global_coverage_id=2"


def test_aux_items_merge_collections_and_keep_the_newest_creation():
    a1 = item(aux_id("AUX_PP1___", "20260101T000000", "20270101T000000", "02", "E00001"))
    a2 = item(aux_id("AUX_PP1___", "20260101T000000", "20270101T000000", "02", "E00002"))
    cat = FakeCatalogue({"BiomassAux": [a1], "BiomassAuxRest": [a1, a2]})
    assert [p["id"] for p in aux_items("AUX_PP1___", search=cat.search)] == [a2["id"]]


def test_aux_items_can_keep_every_creation():
    a1 = item(aux_id("AUX_PP1___", "20260101T000000", "20270101T000000", "02", "E00001"))
    a2 = item(aux_id("AUX_PP1___", "20260101T000000", "20270101T000000", "02", "E00002"))
    cat = FakeCatalogue({"BiomassAux": [a1], "BiomassAuxRest": [a1, a2]})
    assert [p["id"] for p in aux_items("AUX_PP1___", search=cat.search, newest_only=False)] == [a1["id"], a2["id"]]


def test_any_l0_after():
    cat = FakeCatalogue({"BiomassLevel0": [item(level_id(start="20261130T000000", stop="20261130T000157"))]})
    assert any_l0_after(datetime(2026, 11, 1, tzinfo=timezone.utc), search=cat.search)
    assert not any_l0_after(datetime(2026, 12, 1, tzinfo=timezone.utc), search=cat.search)


Z_RANGE = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def test_any_l0_after_sends_a_closed_range_ending_in_z():
    # MAAP's catalogue answered HTTP 400 to "2026-12-01T00:00:00+00:00/.."; ESA's scripts send closed Z ranges
    cat = FakeCatalogue({"BiomassLevel0": []})
    any_l0_after(datetime(2026, 12, 1, tzinfo=timezone.utc), search=cat.search)
    sent = cat.calls[0][3]
    assert re.fullmatch(Z_RANGE, sent) and sent.startswith("2026-12-01T00:00:00Z/")


def test_a_refused_search_names_the_query_and_the_reason():
    def handler(h):
        reply(h, {"code": "InvalidParameterValue", "description": "Invalid datetime"}, 400)
    with serve({("GET", "/search"): handler}) as base:
        with pytest.raises(CatalogueError) as e:
            catalogue.search("BiomassLevel0", "x='1'", url=base, datetime="2026-12-01T00:00:00Z/2026-12-02T00:00:00Z")
    msg = str(e.value)
    assert "HTTP 400" in msg and "Invalid datetime" in msg
    assert "collections=BiomassLevel0" in msg and "datetime=2026-12-01T00:00:00Z/2026-12-02T00:00:00Z" in msg


def test_fake_catalogue_route_serves_the_same_answers():
    cat = FakeCatalogue({"BiomassLevel0": [item(RAW0S), item(level_id(track=31, frame=5))]})
    with serve({("GET", "/search"): cat.route()}) as base:
        out = search("BiomassLevel0", l0_filter("S3", 1, 5, 30), url=base)
    assert [i["id"] for i in out] == [RAW0S]


def test_drift_ids_are_read_only_on_request():
    pid = level_id().replace("_C01_", "_CDR_")
    with pytest.raises(ValueError):
        parse_id(pid)
    assert parse_id(pid, drift=True)["cycle"] == 0


def test_the_catalogue_time_out_is_20_seconds(monkeypatch):
    seen = {}

    def get(url, params=None, timeout=None):
        seen["timeout"] = timeout
        return type("R", (), {"status_code": 200, "json": lambda self: {"features": []}})()
    monkeypatch.setattr(catalogue.requests, "get", get)
    assert search("BiomassAux", None) == [] and seen["timeout"] == 20
