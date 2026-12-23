"""The area as GeoTIFF (tiff_only). A script for a BPS version's python (-I: that env has GDAL, netCDF4 and numpy, the
orchestrator env does not):

    geotiff.py request.json

request: {"level": "L1A"|"L1B"|"L1C", "area": WKT, "grid": {"west", "south", "east", "north", "width", "height"},
          "products": [{"path", "made_by"}] oldest first, "left_out": [text], "tags": {name: text},
          "files": {"abs": path, "phase": path} ("abs" alone for L1B), "threads": n}
The last line of stdout is the answer: {"ok": true, "share", "bands", "products": [{"id", "start", "direction",
"version", "made_by", "typical", "outline"}] in the order drawn, "skipped": [{"id", "why"}]} or
{"ok": false, "error", "skipped"}. A file is complete or absent."""
from __future__ import annotations

import json
import re
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

import netCDF4
import numpy as np
from osgeo import gdal, ogr, osr

NODATA = -9999.0  # BPS's own
POLARIZATIONS = ("HH", "HV", "VH", "XX", "VV")  # XX: the mean of HV and VH, in L1C of 3 polarizations
BLOCK = 4096  # pixels: a multiple of the file's 512 pixel tiles, so each tile is compressed once
EDGE = 8  # BPS's L1C images fade to zero over their outermost 5 samples
CONTENT = {"abs": ("absolute values", "square root of beta nought (linear)"), "phase": ("phase", "radians")}
gdal.UseExceptions()
SRS = osr.SpatialReference()
SRS.ImportFromEPSG(4326)
SRS.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)


def read(path: str) -> dict:
    """What a SCS, DGM or STA product says about its image, and its latitude and longitude tables with the image lines
    ("row") and columns ("col") of their nodes. Raises when it cannot be placed on the map."""
    p = Path(path)
    folder = p / ("annotation_coregistered" if "_STA__1S_" in p.name else "annotation")

    def part(pattern, what):
        found = next(folder.glob(pattern), None)
        if found is None:
            raise ValueError(f"it has no {what}")
        return found

    xml = part("*_annot.xml", "annotation").read_text(encoding="utf-8")
    head, image = xml[:xml.index("<sarImage")], xml[xml.index("<sarImage"):xml.index("</sarImage>")]

    def tag(name, text=image):
        return re.search(rf"<{name}[^>]*>([^<]*)</{name}>", text)[1].strip()

    def seconds(late, early):
        return (datetime.fromisoformat(late.rstrip("Z")) - datetime.fromisoformat(early.rstrip("Z"))).total_seconds()

    with netCDF4.Dataset(part("*_lut.nc", "latitude and longitude tables")) as d:
        azimuth, slant = (np.asarray(d[n][:], float) for n in d["geometry/latitude"].dimensions)
        lat, lon = (np.ma.filled(d[f"geometry/{k}"][:].astype(float), np.nan) for k in ("latitude", "longitude"))
        late = seconds(d.referenceAzimuthTime, tag("firstLineAzimuthTime"))
        row = (late + azimuth) / float(tag("azimuthTimeInterval"))
    empty = ~np.isfinite(lat) | ~np.isfinite(lon) | (lat == NODATA) | (lon == NODATA)
    if empty.all():
        raise ValueError("its latitude and longitude tables are empty")
    lat[empty] = lon[empty] = np.nan
    lines, samples = int(tag("numberOfLines")), int(tag("numberOfSamples"))
    if tag("projection").startswith("Ground"):  # L1B: tables in slant range, so a node per ground range column
        col = np.arange(samples, dtype=float)
        ground = col * float(tag("rangePixelSpacing")) - float(tag("gr0"))
        at = sum(float(k) * ground ** i for i, k in enumerate(tag("groundToSlantCoefficients").split()))
        j = np.clip(np.searchsorted(slant, at) - 1, 0, slant.size - 2)
        w = (at - slant[j]) / (slant[j + 1] - slant[j])
        lat, lon = (t[:, j] * (1 - w) + t[:, j + 1] * w for t in (lat, lon))
    else:
        col = (slant - float(tag("firstSampleSlantRangeTime"))) / float(tag("rangeTimeInterval"))
    for axis in (row, col):
        if np.abs(np.diff(axis) - (axis[-1] - axis[0]) / (axis.size - 1)).max() > 0.01:
            raise ValueError("the nodes of its latitude and longitude tables are not evenly spaced")
    corner = [float(v) for v in tag("footprint").split()]
    ring = [f"{x} {y}" for y, x in zip(corner[::2], corner[1::2])]
    return {"id": p.name, "lat": lat, "lon": lon, "row": row, "col": col, "lines": lines, "samples": samples,
            "bands": re.findall(r"<polarisation>\s*(\w+)\s*</polarisation>", head),
            "direction": tag("orbitPass", head).lower(), "start": tag("startTime", head),
            "version": re.findall(r"<processorVersion>([^<]*)</processorVersion>", xml)[-1],  # STA: the stacker's
            "outline": f"POLYGON (({', '.join(ring + ring[:1])}))",
            "files": {k: next((p / "measurement").glob(f"*_i_{k}.tiff"), None) for k in CONTENT}}


def tables(q: dict) -> None:
    """Puts the tables in memory files for GDAL (q["tables"]: longitude, latitude), and their bounds in q["box"]."""
    q["box"] = tuple(float(f(q[k])) for f in (np.nanmin, np.nanmax) for k in ("lon", "lat"))
    q["tables"] = []
    for grid in (q.pop("lon"), q.pop("lat")):
        name = f"/vsimem/{uuid.uuid4().hex}.tif"
        d = gdal.GetDriverByName("GTiff").Create(name, grid.shape[1], grid.shape[0], 1, gdal.GDT_Float64)
        d.GetRasterBand(1).SetNoDataValue(NODATA)  # undeclared, GDAL would place samples at the empty nodes
        d.GetRasterBand(1).WriteArray(np.where(np.isfinite(grid), grid, NODATA))
        d = None
        q["tables"].append(name)


def layer(q: dict, kind: str, bands: list[str], window=None) -> str:
    """A virtual raster of the product with every band of the output (one it lacks is empty) and its tables as
    geolocation arrays. window: the part of the image to keep (column, line, width, height)."""
    x, y, w, h = window or (0, 0, q["samples"], q["lines"])
    lon, lat = q["tables"]
    row, col = q["row"], q["col"]
    # GDAL counts from the corner of the first sample, BPS from its centre
    place = {"X_DATASET": lon, "X_BAND": 1, "Y_DATASET": lat, "Y_BAND": 1, "SRS": SRS.ExportToWkt(),
             "PIXEL_OFFSET": repr(float(col[0] + 0.5 - x)), "LINE_OFFSET": repr(float(row[0] + 0.5 - y)),
             "PIXEL_STEP": repr(float((col[-1] - col[0]) / (col.size - 1))),
             "LINE_STEP": repr(float((row[-1] - row[0]) / (row.size - 1)))}
    out = [f'<VRTDataset rasterXSize="{w}" rasterYSize="{h}"><Metadata domain="GEOLOCATION">',
           *(f'<MDI key="{k}">{escape(str(v))}</MDI>' for k, v in place.items()), "</Metadata>"]
    for n, band in enumerate(bands, 1):
        out.append(f'<VRTRasterBand dataType="Float32" band="{n}"><NoDataValue>{NODATA}</NoDataValue>')
        if band in q["bands"]:
            out.append(f'<SimpleSource><SourceFilename>{escape(str(q["files"][kind]))}</SourceFilename>'
                       f'<SourceBand>{q["bands"].index(band) + 1}</SourceBand>'
                       f'<SrcRect xOff="{x}" yOff="{y}" xSize="{w}" ySize="{h}"/>'
                       f'<DstRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/></SimpleSource>')
        out.append("</VRTRasterBand>")
    name = f"/vsimem/{uuid.uuid4().hex}.vrt"
    gdal.FileFromMemBuffer(name, "".join([*out, "</VRTDataset>"]).encode())
    return name


def look(q: dict) -> None:
    """q["typical"]: the median of the first band; q["inner"]: the window of its data without the outermost samples."""
    v = gdal.Open(str(q["files"]["abs"])).ReadAsArray(band_list=[1])
    ok = v != NODATA
    q["typical"] = float(np.median(v[ok])) if ok.any() else None
    r, c = np.flatnonzero(ok.any(axis=1)), np.flatnonzero(ok.any(axis=0))
    q["inner"] = None
    if r.size > 2 * EDGE and c.size > 2 * EDGE:
        width, height = (int(i[-1] - i[0]) + 1 - 2 * EDGE for i in (c, r))
        q["inner"] = (int(c[0]) + EDGE, int(r[0]) + EDGE, width, height)


def draw(path: str, kind: str, products: list[dict], bands: list[str], req: dict) -> float:
    """Writes one file block by block: products in order, the last on top. Returns the share of the area with data."""
    g, w, h = req["grid"], req["grid"]["width"], req["grid"]["height"]
    dx, dy = (g["east"] - g["west"]) / w, (g["north"] - g["south"]) / h
    layers = [(q["box"], layer(q, kind, bands)) for q in products]
    if req["level"] == "L1C" and len(products) > 1:  # the faded edges show only where nothing else has data
        layers += [(q["box"], layer(q, kind, bands, q["inner"])) for q in products if q["inner"]]
    area = ogr.CreateGeometryFromWkt(req["area"])
    whole = area.Area() > 0.9999999 * (g["east"] - g["west"]) * (g["north"] - g["south"])
    if not whole:
        shape = gdal.GetDriverByName("Memory").Create("", 0, 0, 0)
        part = shape.CreateLayer("area", SRS)
        f = ogr.Feature(part.GetLayerDefn())
        f.SetGeometry(area)
        part.CreateFeature(f)
    out = gdal.GetDriverByName("GTiff").Create(
        path, w, h, len(bands), gdal.GDT_Float32,
        ["COMPRESS=DEFLATE", "TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "INTERLEAVE=BAND", "BIGTIFF=IF_SAFER",
         f"NUM_THREADS={req['threads']}"])
    out.SetProjection(SRS.ExportToWkt())
    out.SetGeoTransform((g["west"], dx, 0, g["north"], 0, -dy))
    for n, band in enumerate(bands, 1):
        out.GetRasterBand(n).SetNoDataValue(NODATA)
        out.GetRasterBand(n).SetDescription(band)

    def block(at):
        x, y = at
        bw, bh = min(BLOCK, w - x), min(BLOCK, h - y)
        # one row and one column more than needed: GDAL leaves an output of a single pixel empty
        box = (g["west"] + x * dx, g["north"] - (y + bh + 1) * dy, g["west"] + (x + bw + 1) * dx, g["north"] - y * dy)
        near = [v for b, v in layers if b[0] < box[2] and b[2] > box[0] and b[1] < box[3] and b[3] > box[1]]
        if not near:
            return x, y, np.full((len(bands), bh, bw), NODATA, "f4")
        # UNIFIED_SRC_NODATA: one product gives all bands of a pixel. SAMPLE_GRID and SAMPLE_STEPS make GDAL look at
        # every pixel to find the part of an image it needs: without them it lost 1,523 pixels of a real area with
        # little memory. No small check notices when they are gone, so they must stay.
        d = gdal.Warp("", near, format="MEM", geoloc=True, resampleAlg="near", outputBounds=box, width=bw + 1,
                      height=bh + 1, dstSRS="EPSG:4326", srcNodata=NODATA, dstNodata=NODATA, errorThreshold=0,
                      warpMemoryLimit=256, outputType=gdal.GDT_Float32,
                      warpOptions=["UNIFIED_SRC_NODATA=YES", "SAMPLE_GRID=YES", "SAMPLE_STEPS=ALL"])
        return x, y, d.ReadAsArray(0, 0, bw, bh).reshape(len(bands), bh, bw)

    data = inside = 0
    todo = [(x, y) for y in range(0, h, BLOCK) for x in range(0, w, BLOCK)]
    with ThreadPoolExecutor(req["threads"]) as ex:
        for i in range(0, len(todo), req["threads"]):  # a few blocks at a time: they are held in memory
            for x, y, v in ex.map(block, todo[i:i + req["threads"]]):
                keep = np.ones(v.shape[1:], bool)
                if not whole:
                    m = gdal.GetDriverByName("MEM").Create("", v.shape[2], v.shape[1], 1, gdal.GDT_Byte)
                    m.SetProjection(SRS.ExportToWkt())
                    m.SetGeoTransform((g["west"] + x * dx, dx, 0, g["north"] - y * dy, 0, -dy))
                    gdal.RasterizeLayer(m, [1], part, burn_values=[1])
                    keep = m.ReadAsArray() == 1
                    v[:, ~keep] = NODATA
                inside += int(keep.sum())
                data += int((v != NODATA).any(axis=0).sum())
                out.WriteArray(v, x, y)
    share = data / inside if inside else 0.0
    out.SetMetadata(req["tags"] | {
        "LEVEL": req["level"], "CONTENT": CONTENT[kind][0], "UNITS": CONTENT[kind][1],
        "PRODUCTS_TOP_TO_BOTTOM": "; ".join(f"{q['id']} ({q['start'][:10]}, {q['direction']}, BPS {q['version']}, "
                                            f"made by {q['made_by']})" for q in reversed(products)),
        "AREA_WITH_DATA": f"{share:.2%}", "LEFT_OUT": "; ".join(req["left_out"]) or "nothing",
        "VALUES": "nearest BPS sample, no filter or correction"})
    out.FlushCache()
    gdal.SetConfigOption("GDAL_NUM_THREADS", str(req["threads"]))
    out.BuildOverviews("NEAREST", [n for n in (2, 4, 8, 16, 32) if max(w, h) // n >= 128])
    out.Close()
    d = gdal.Open(path)  # when the disk is full GDAL can lose the last bytes without an error: read everything back
    for band in map(d.GetRasterBand, range(1, len(bands) + 1)):
        for part in (band, *map(band.GetOverview, range(band.GetOverviewCount()))):
            part.Checksum()
    return share


def make(req: dict) -> dict:
    products, skipped = [], []
    for p in req["products"]:
        try:
            q = read(p["path"]) | {"made_by": p["made_by"]}
            missing = [k for k in req["files"] if q["files"][k] is None]
            if missing:
                raise ValueError(f"it has no {' and no '.join(missing)} image")
            tables(q)
            look(q)
            products.append(q)
        except Exception as e:  # one bad product must not cost the others
            why = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"  # ours are whole sentences
            skipped.append({"id": Path(p["path"]).name, "why": why})
    if not products:
        return {"ok": False, "error": "No product can be placed on the map.", "skipped": skipped}
    req["left_out"] = req["left_out"] + [f"{s['id']}: {s['why']}" for s in skipped]
    bands = [b for b in POLARIZATIONS if any(b in q["bands"] for q in products)]
    shares = {}
    try:
        for kind, path in req["files"].items():
            shares[kind] = draw(path, kind, products, bands, req)
            if not shares[kind]:
                raise ValueError("No pixel of the area has data.")
    except BaseException as e:
        for path in req["files"].values():
            Path(path).unlink(missing_ok=True)
        if not isinstance(e, Exception):
            raise
        why = str(e)
        if isinstance(e, RuntimeError):  # GDAL's
            why = f"GDAL could not write the files ({why.splitlines()[0]}). Is the disk full?"
        return {"ok": False, "error": why, "skipped": skipped}
    return {"ok": True, "share": shares["abs"], "skipped": skipped, "bands": bands,
            "products": [{k: q[k] for k in ("id", "start", "direction", "version", "made_by", "typical", "outline")}
                         for q in products]}


if __name__ == "__main__":
    print(json.dumps(make(json.loads(Path(sys.argv[1]).read_text()))))
