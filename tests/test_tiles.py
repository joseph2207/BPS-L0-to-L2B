from shapely import wkt
from shapely.geometry import LineString

from bpsrun.tiles import (agb_blocks, aoi_tiles, block_of, neighbourhood,
                          parse_tile_id, tile_id)


def test_tile_id():
    assert tile_id(-4, -49) == "S04W049" and tile_id(0, 0) == "N00E000"
    assert tile_id(-1, -1) == "S01W001" and tile_id(0, -180) == "N00W180"
    assert parse_tile_id("S04W049") == (-4, -49)


def test_exact_not_bbox():  # L-shape: its bbox touches 4 tiles, the shape only 3
    l = wkt.loads("POLYGON((0.5 0.5,1.5 0.5,1.5 0.9,0.9 0.9,0.9 1.5,0.5 1.5,0.5 0.5))")
    assert aoi_tiles(l)[0] == ["N00E000", "N00E001", "N01E000"]


def test_edge_aligned():
    assert aoi_tiles(wkt.loads("POLYGON((10 0,11 0,11 1,10 1,10 0))"))[0] == ["N00E010"]


def test_zero_area_on_meridian():  # a degenerate AOI on lon=10 gets both neighbours
    assert aoi_tiles(LineString([(10, 0.2), (10, 0.8)]))[0] == ["N00E009", "N00E010"]


def test_antimeridian():
    p = wkt.loads("POLYGON((179.5 0.2,-179.5 0.2,-179.5 0.8,179.5 0.8,179.5 0.2))")
    assert aoi_tiles(p)[0] == ["N00E179", "N00W180"]


def test_outside_dgg():
    tiles, warns = aoi_tiles(wkt.loads("POLYGON((10 75,11 75,11 76,10 76,10 75))"))
    assert tiles == [] and "70" in warns[0]


def test_blocks():
    assert block_of("S04W049") == "S05W050" and block_of("N00E000") == "N01E001"
    assert block_of("N02E002") == "N01E001" and block_of("S01W001") == "S02W002"
    assert agb_blocks(["S04W049", "S04W048"]) == {"S05W050": ["S04W049"], "S05W047": ["S04W048"]}


def test_neighbourhood_matches_bps():
    n = neighbourhood("S05W050", 2)
    assert len(n) == 25 and n[0] == "S07W052" and n[-1] == "S03W048"
    assert "N00W180" in neighbourhood("N01E179", 1)
