"""The area as GeoTIFF (tiff_only). A script for a BPS version's python (-I: that env has GDAL, netCDF4 and numpy, the
orchestrator env does not):

    geotiff.py request.json

request: {"level": "L1A"|"L1B"|"L1C", "area": WKT, "grid": {"west", "south", "east", "north", "width", "height"},
          "products": [{"path", "made_by"}] oldest first, "left_out": [text], "tags": {name: text},
          "files": {"abs": path, "phase": path} ("abs" alone for L1B) or {"angles": path}, "threads": n}
The last line of stdout is the answer: {"ok": true, "share", "bands", "products": [{"id", "start", "direction",
"version", "made_by", "typical", "rfi_corrected", "outline"}] in the order drawn, "skipped": [{"id", "why"}]} or
{"ok": false, "error", "skipped"}. A file is complete or absent.
"angles": BPS's incidence angle and gamma nought table, on the pixels of the other files. A product that cannot be read
is then the error, not skipped: the other files show it."""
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
# Lines and samples left out at the borders of L1C data: BPS fades it to zero over 5 of each, and on real products the
# border also slants, by up to 7 lines and 3 samples.
EDGE = 16, 8
CONTENT = {"abs": ("absolute values", "square root of beta nought (linear)"), "phase": ("phase", "radians"),
           "angles": ("BPS's incidence angle and gamma nought table", "degrees; factor")}
TABLES = {"incidenceAngle": "geometry", "gammaNought": "radiometry"}  # the bands of "angles", and BPS's groups
gdal.UseExceptions()
# Our warps run side by side and must not use GDAL's shared pool of threads: its jobs wait for each other, for ever.
# Set here, this also wins over a GDAL_NUM_THREADS in the environment.
gdal.SetConfigOption("GDAL_NUM_THREADS", "1")
# GDAL needs temporary files to place an image on the map, and writes them in the working folder unless told otherwise.
# Where it cannot, it goes on and leaves holes, so they stay in memory.
gdal.SetConfigOption("CPL_TMPDIR", "/vsimem")
SRS = osr.SpatialReference()
SRS.ImportFromEPSG(4326)
SRS.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)


def read(path: str, middle: float, angles: bool) -> dict:
    """What a SCS, DGM or STA product says about its image, and its latitude and longitude tables with the image lines
    ("row") and columns ("col") of their nodes, longitudes within 180 degrees of middle. angles: TABLES too, on the
    same nodes ("more"). Raises when it cannot be placed on the map."""
    p = Path(path)
    folder = p / ("annotation_coregistered" if "_STA__1S_" in p.name else "annotation")

    def find(pattern, what):
        found = next(folder.glob(pattern), None)
        if found is None:
            raise ValueError(f"it has no {what}")
        return found

    xml = find("*_annot.xml", "annotation").read_text(encoding="utf-8")
    head, image = xml[:xml.index("<sarImage")], xml[xml.index("<sarImage"):xml.index("</sarImage>")]

    def tag(name, text=image):
        return re.search(rf"<{name}[^>]*>([^<]*)</{name}>", text)[1].strip()

    with netCDF4.Dataset(find("*_lut.nc", "latitude and longitude tables")) as d:
        azimuth, slant = (np.asarray(d[n][:], float) for n in d["geometry/latitude"].dimensions)
        lat, lon = (np.ma.filled(d[f"geometry/{k}"][:].astype(float), np.nan) for k in ("latitude", "longitude"))
        more = []
        for name, group in TABLES.items() if angles else ():  # a table that is not there is empty
            has = group in d.groups and name in d[group].variables
            more.append(np.ma.filled(d[group][name][:].astype(float), np.nan) if has else np.full(lat.shape, np.nan))
        times = d.referenceAzimuthTime, tag("firstLineAzimuthTime")
        reference, first = (datetime.fromisoformat(t.rstrip("Z")) for t in times)
        row = ((reference - first).total_seconds() + azimuth) / float(tag("azimuthTimeInterval"))
    empty = ~np.isfinite(lat) | ~np.isfinite(lon) | (lat == NODATA) | (lon == NODATA)
    if empty.all():
        raise ValueError("its latitude and longitude tables are empty")
    lat[empty] = lon[empty] = np.nan
    for t in more:
        t[t == NODATA] = np.nan

    def wrap(x):  # BPS writes -180 to 180: without this a table that crosses the meridian jumps, and GDAL leaves holes
        return x - 360 * np.round((x - middle) / 360)

    lon = wrap(lon)
    lines, samples = int(tag("numberOfLines")), int(tag("numberOfSamples"))
    if tag("projection").startswith("Ground"):  # L1B: tables in slant range, so a node per ground range column
        col = np.arange(samples, dtype=float)
        ground = col * float(tag("rangePixelSpacing")) - float(tag("gr0"))
        at = sum(float(k) * ground ** i for i, k in enumerate(tag("groundToSlantCoefficients").split()))
        j = np.clip(np.searchsorted(slant, at) - 1, 0, slant.size - 2)
        w = (at - slant[j]) / (slant[j + 1] - slant[j])
        lat, lon, *more = (t[:, j] * (1 - w) + t[:, j + 1] * w for t in (lat, lon, *more))
    else:
        col = (slant - float(tag("firstSampleSlantRangeTime"))) / float(tag("rangeTimeInterval"))
    for axis in (row, col):
        if np.abs(axis - np.linspace(axis[0], axis[-1], axis.size)).max() > 0.01:
            raise ValueError("the nodes of its latitude and longitude tables are not evenly spaced")
    corner = [float(v) for v in tag("footprint").split()]
    ring = [f"{wrap(x)} {y}" for y, x in zip(corner[::2], corner[1::2])]
    rfi = re.search(r"<rfiCorrectionFlag[^>]*>\s*(true|false)\s*<", xml)
    return {"id": p.name, "rfi_corrected": rfi and rfi[1] == "true", "lat": lat, "lon": lon, "more": more, "row": row,
            "col": col, "lines": lines, "samples": samples,
            "bands": re.findall(r"<polarisation>\s*(\w+)\s*</polarisation>", head),
            "direction": tag("orbitPass", head).lower(), "start": tag("startTime", head),
            "version": re.findall(r"<processorVersion>([^<]*)</processorVersion>", xml)[-1],  # STA: the stacker's
            "outline": f"POLYGON (({', '.join(ring + ring[:1])}))",
            "files": {k: next((p / "measurement").glob(f"*_i_{k}.tiff"), None) for k in ("abs", "phase")}}


def tables(q: dict) -> None:
    """Puts the tables in memory files for GDAL (q["tables"]: longitude, latitude; q["angles"]: TABLES, when read), and
    the bounds of the positions in q["box"]."""
    q["box"] = tuple(float(f(q[k])) for f in (np.nanmin, np.nanmax) for k in ("lon", "lat"))
    q["tables"] = []
    for grid in (q.pop("lon"), q.pop("lat")):
        name = f"/vsimem/{uuid.uuid4().hex}.tif"
        d = gdal.GetDriverByName("GTiff").Create(name, grid.shape[1], grid.shape[0], 1, gdal.GDT_Float64)
        d.GetRasterBand(1).SetNoDataValue(NODATA)  # undeclared, GDAL would place samples at the empty nodes
        d.GetRasterBand(1).WriteArray(np.where(np.isfinite(grid), grid, NODATA))
        d = None
        q["tables"].append(name)
    if q["more"]:
        q["angles"] = f"/vsimem/{uuid.uuid4().hex}.tif"
        d = gdal.GetDriverByName("GTiff").Create(q["angles"], *q["more"][0].shape[::-1], len(TABLES), gdal.GDT_Float32)
        d.WriteArray(np.stack(q.pop("more")))
        d = None


def layer(q: dict, kind: str, bands: list[str], window=None) -> str:
    """A virtual raster of the product with every band of the output (one it lacks is empty) and its tables as
    geolocation arrays. "angles": a band of the image, which says where it has data, then TABLES, linear between their
    nodes. window: the part of the image to keep (column, line, width, height)."""
    x, y, w, h = window or (0, 0, q["samples"], q["lines"])
    lon, lat = q["tables"]
    row, col = q["row"], q["col"]
    dx, dy = (float((a[-1] - a[0]) / (a.size - 1)) for a in (col, row))
    if kind == "angles":
        kind, bands = "abs", [q["bands"][0], *TABLES]
    # GDAL counts from the corner of the first sample, BPS from its centre
    place = {"X_DATASET": lon, "X_BAND": 1, "Y_DATASET": lat, "Y_BAND": 1, "SRS": SRS.ExportToWkt(),
             "PIXEL_OFFSET": repr(float(col[0] + 0.5 - x)), "LINE_OFFSET": repr(float(row[0] + 0.5 - y)),
             "PIXEL_STEP": repr(dx), "LINE_STEP": repr(dy)}
    out = [f'<VRTDataset rasterXSize="{w}" rasterYSize="{h}"><Metadata domain="GEOLOCATION">',
           *(f'<MDI key="{k}">{escape(str(v))}</MDI>' for k, v in place.items()), "</Metadata>"]
    for n, band in enumerate(bands, 1):
        out.append(f'<VRTRasterBand dataType="Float32" band="{n}"><NoDataValue>{NODATA}</NoDataValue>')
        if band in TABLES:  # a node is the middle of a cell as wide as the step to the next one
            left, top = float(col[0]) + 0.5 - dx / 2 - x, float(row[0]) + 0.5 - dy / 2 - y
            out.append(f'<SimpleSource resampling="bilinear"><SourceFilename>{q["angles"]}</SourceFilename>'
                       f'<SourceBand>{n - 1}</SourceBand>'
                       f'<SrcRect xOff="0" yOff="0" xSize="{col.size}" ySize="{row.size}"/>'
                       f'<DstRect xOff="{left!r}" yOff="{top!r}" xSize="{dx * col.size!r}" ySize="{dy * row.size!r}"/>'
                       "</SimpleSource>")
        elif band in q["bands"]:
            out.append(f'<SimpleSource><SourceFilename>{escape(str(q["files"][kind]))}</SourceFilename>'
                       f'<SourceBand>{q["bands"].index(band) + 1}</SourceBand>'
                       f'<SrcRect xOff="{x}" yOff="{y}" xSize="{w}" ySize="{h}"/>'
                       f'<DstRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/></SimpleSource>')
        out.append("</VRTRasterBand>")
    name = f"/vsimem/{uuid.uuid4().hex}.vrt"
    gdal.FileFromMemBuffer(name, "".join([*out, "</VRTDataset>"]).encode())
    return name


def look(q: dict) -> None:
    """q["typical"]: the median of the first band; q["inner"]: the window of its data inside the edges."""
    for path in filter(None, q["files"].values()):
        d = gdal.Open(str(path))
        if (d.RasterXSize, d.RasterYSize, d.RasterCount) != (q["samples"], q["lines"], len(q["bands"])):
            raise ValueError("its image does not match its annotation")
    v = gdal.Open(str(q["files"]["abs"])).ReadAsArray(band_list=[1])
    ok = v != NODATA
    q["typical"] = float(np.median(v[ok])) if ok.any() else None
    r, c = np.flatnonzero(ok.any(axis=1)), np.flatnonzero(ok.any(axis=0))
    q["inner"] = None
    lines, samples = EDGE
    if r.size > 2 * lines and c.size > 2 * samples:
        width, height = (int(i[-1] - i[0]) + 1 - 2 * edge for i, edge in ((c, samples), (r, lines)))
        q["inner"] = (int(c[0]) + samples, int(r[0]) + lines, width, height)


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
        cut = shape.CreateLayer("area", SRS)
        f = ogr.Feature(cut.GetLayerDefn())
        f.SetGeometry(area)
        cut.CreateFeature(f)
    out = gdal.GetDriverByName("GTiff").Create(
        path, w, h, len(bands), gdal.GDT_Float32,
        ["COMPRESS=DEFLATE", "TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "INTERLEAVE=BAND", "BIGTIFF=IF_SAFER",
         f"NUM_THREADS={req['threads']}"])
    out.SetProjection(SRS.ExportToWkt())
    out.SetGeoTransform((g["west"], dx, 0, g["north"], 0, -dy))
    for n, band in enumerate(bands, 1):
        out.GetRasterBand(n).SetNoDataValue(NODATA)
        out.GetRasterBand(n).SetDescription(band)

    def warp(sources, box, bw, bh):
        # UNIFIED_SRC_NODATA: one product gives all bands of a pixel. SAMPLE_GRID and SAMPLE_STEPS make GDAL look at
        # every pixel to find the part of an image it needs: without them it lost 1,523 pixels of a real area with
        # little memory. No small check notices when they are gone, so they must stay. So must overviewLevel: BPS's
        # images carry reduced copies, which GDAL would take for pixels larger than ours, and put in a wrong place.
        # GDAL can go on after an error, and when it lacks memory, which it says in a warning, and then it leaves holes.
        # Its other warnings are usual: the box of a product reaches beyond its swath.
        errors = []
        gdal.PushErrorHandler(lambda grade, number, text: errors.append(text)
                              if grade >= gdal.CE_Failure or number == gdal.CPLE_OutOfMemory else None)
        try:
            d = gdal.Warp("", sources, format="MEM", geoloc=True, resampleAlg="near", outputBounds=box, width=bw + 1,
                          height=bh + 1, dstSRS="EPSG:4326", srcNodata=NODATA, dstNodata=NODATA, errorThreshold=0,
                          warpMemoryLimit=256, outputType=gdal.GDT_Float32, overviewLevel="NONE",
                          warpOptions=["UNIFIED_SRC_NODATA=YES", "SAMPLE_GRID=YES", "SAMPLE_STEPS=ALL"])
        finally:
            gdal.PopErrorHandler()
        if errors:
            raise RuntimeError(errors[0])
        return d.ReadAsArray(0, 0, bw, bh).reshape(-1, bh, bw)

    def block(at):
        x, y = at
        bw, bh = min(BLOCK, w - x), min(BLOCK, h - y)
        # one row and one column more than needed: GDAL leaves an output of a single pixel empty
        box = (g["west"] + x * dx, g["north"] - (y + bh + 1) * dy, g["west"] + (x + bw + 1) * dx, g["north"] - y * dy)
        near = [v for b, v in layers if b[0] < box[2] and b[2] > box[0] and b[1] < box[3] and b[3] > box[1]]
        if not near:
            return x, y, np.full((len(bands), bh, bw), NODATA, "f4")
        if kind != "angles":
            return x, y, warp(near, box, bw, bh)
        v = np.full((len(bands), bh, bw), NODATA, "f4")
        for one in near:  # each alone: a product gives its tables only where its own image has data, the last on top
            image, *values = warp([one], box, bw, bh)
            v = np.where(image != NODATA, values, v)
        return x, y, np.where(np.isnan(v), NODATA, v).astype("f4")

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
                    gdal.RasterizeLayer(m, [1], cut, burn_values=[1])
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
        "VALUES": "BPS's tables, linear between their points, at the BPS sample that the other files show"
                  if kind == "angles" else "nearest BPS sample, no filter or correction"})
    out.FlushCache()
    with gdal.config_option("GDAL_NUM_THREADS", str(req["threads"])):  # more for the overviews alone: one caller
        out.BuildOverviews("NEAREST", [n for n in (2, 4, 8, 16, 32) if max(w, h) // n >= 128])
    del out  # not out.Close(): when that fails on a full disk, the dataset is freed twice and the process dies
    d = gdal.Open(path)  # when the disk is full GDAL can lose the last bytes without an error: read everything back
    for band in map(d.GetRasterBand, range(1, len(bands) + 1)):
        for picture in (band, *map(band.GetOverview, range(band.GetOverviewCount()))):
            picture.Checksum()
    return share


def make(req: dict) -> dict:
    products, skipped = [], []
    for p in req["products"]:
        try:
            middle = (req["grid"]["west"] + req["grid"]["east"]) / 2
            q = read(p["path"], middle, "angles" in req["files"]) | {"made_by": p["made_by"]}
            missing = [k for k in ("abs", "phase") if (k == "abs" or k in req["files"]) and q["files"][k] is None]
            if missing:
                raise ValueError(f"it has no {' and no '.join(missing)} image")
            tables(q)
            look(q)
            products.append(q)
        except Exception as e:  # one bad product must not cost the others
            why = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"  # ours are whole sentences
            skipped.append({"id": Path(p["path"]).name, "why": why})
            if "angles" in req["files"]:
                return {"ok": False, "error": f"{skipped[-1]['id']}: {why}", "skipped": skipped}
    if not products:
        return {"ok": False, "error": "No product can be placed on the map.", "skipped": skipped}
    req["left_out"] = req["left_out"] + [f"{s['id']}: {s['why']}" for s in skipped]
    bands = [b for b in POLARIZATIONS if any(b in q["bands"] for q in products)]
    shares = {}
    try:
        for kind, path in req["files"].items():
            shares[kind] = draw(path, kind, products, [*TABLES] if kind == "angles" else bands, req)
            if not shares[kind]:
                raise ValueError("BPS wrote no usable tables of the incidence angle and gamma nought into these "
                                 "products." if kind == "angles" else "No pixel of the area has data.")
    except BaseException as e:
        for path in req["files"].values():
            Path(path).unlink(missing_ok=True)
        if not isinstance(e, Exception):
            raise
        why = str(e)
        if isinstance(e, RuntimeError):  # GDAL's
            why = f"GDAL could not write the files ({why.splitlines()[0]}). Is the disk or the memory full?"
        return {"ok": False, "error": why, "skipped": skipped}
    keys = "id", "start", "direction", "version", "made_by", "typical", "rfi_corrected", "outline"
    return {"ok": True, "share": shares.get("abs", shares.get("angles")), "skipped": skipped,
            "bands": [*TABLES] if "angles" in req["files"] else bands,
            "products": [{k: q[k] for k in keys} for q in products]}


if __name__ == "__main__":
    print(json.dumps(make(json.loads(Path(sys.argv[1]).read_text()))))
