"""1x1 degree DGG tiles and AGB 3x3 blocks."""
import math

import shapely

from shapely.geometry import box

LAT_MIN, LAT_MAX = -70, 69  # BPS DGG grid: tiles S70 .. N69


def tile_id(lat: int, lon: int) -> str:
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"


def parse_tile_id(t: str) -> tuple[int, int]:
    return (int(t[1:3]) * (1 if t[0] == "N" else -1),
            int(t[4:7]) * (1 if t[3] == "E" else -1))


def tile_box(t: str):
    lat, lon = parse_tile_id(t)
    return box(lon, lat, lon + 1, lat + 1)


def aoi_tiles(aoi):
    """Sorted tiles whose cell overlaps the AOI with positive area, plus warnings."""
    if aoi.area == 0:  # ponytail: points/lines get a 1e-9 deg buffer so edge cases pick both neighbours
        aoi = aoi.buffer(1e-9)
    minx, miny, maxx, maxy = aoi.bounds
    if maxx - minx > 180:  # antimeridian: unwrap negative longitudes
        aoi = shapely.transform(aoi, lambda c: c + [[360 * (x < 0), 0] for x in c[:, 0]])
        minx, miny, maxx, maxy = aoi.bounds
    tiles, dropped = set(), 0
    for lat in range(math.floor(miny), math.ceil(maxy)):
        for lon in range(math.floor(minx), math.ceil(maxx)):
            if not box(lon, lat, lon + 1, lat + 1).intersection(aoi).area > 0:
                continue
            if not LAT_MIN <= lat <= LAT_MAX:
                dropped += 1
                continue
            tiles.add(tile_id(lat, (lon + 180) % 360 - 180))
    warns = [f"{dropped} tile(s) outside the BPS grid (latitude {LAT_MIN}..{LAT_MAX + 1}) dropped"] if dropped else []
    return sorted(tiles), warns


def block_of(t: str) -> str:
    lat, lon = parse_tile_id(t)
    return tile_id(3 * (lat // 3) + 1, 3 * (lon // 3) + 1)


def neighbourhood(centre: str, radius: int) -> list[str]:
    """Same order and rules as BPS agb_commands._build_neighborhood."""
    clat, clon = parse_tile_id(centre)
    return [tile_id(lat, (lon + 180) % 360 - 180)
            for lat in range(clat - radius, clat + radius + 1) if -90 <= lat <= 90
            for lon in range(clon - radius, clon + radius + 1)]


def agb_blocks(tiles: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for t in sorted(tiles):
        out.setdefault(block_of(t), []).append(t)
    return out
