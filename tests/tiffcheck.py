"""Checks of bpsrun/geotiff.py, run with a BPS version's python (it has GDAL and netCDF4, but no pytest):
    python -I tests/tiffcheck.py CHECK FOLDER          one check
    python -I tests/tiffcheck.py make FOLDER NAME...   small products with these names, for the test of the whole job
The products hold a crop of a real product's latitude and longitude tables (40 x 30 nodes in Borneo) and images whose
samples say where they are: HH its line, HV its sample, VH line + sample, VV the product's number."""
import gzip
import json
import os
import re
import resource
import shutil
import signal
import sys
from datetime import datetime, timedelta
from pathlib import Path

import netCDF4
import numpy as np
from osgeo import gdal, ogr

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bpsrun"))
import geotiff  # noqa: E402

FOUR, THREE = ("HH", "HV", "VH", "VV"), ("HH", "XX", "VV")
NAME = "BIO_S1_{}_202609{:02d}T221341_202609{:02d}T221401_T_G01_M05_C{:02d}_T029_F002_02_E00000"


def product(folder, name, number=1, east=0.0, bands=FOUR, scale=1.0, hole=None):
    """Writes one product of the type its name says, its ground moved east by this many degrees. hole: table nodes
    (a slice pair) without position."""
    kind, p = name.split("_")[2], Path(folder) / name
    crop = "dgm" if kind == "DGM" else "scs"
    notes = p / ("annotation_coregistered" if kind == "STA" else "annotation")
    notes.mkdir(parents=True)
    (p / "measurement").mkdir()
    shutil.copy(HERE / "fixtures" / "tiff" / f"{crop}_lut.nc", notes / f"{name.lower()}_lut.nc")
    with netCDF4.Dataset(notes / f"{name.lower()}_lut.nc", "a") as d:
        azimuth, slant = (np.asarray(d[n][:]) for n in d["geometry/latitude"].dimensions)
        moved = d["geometry/longitude"][:] + east
        d["geometry/longitude"][:] = np.where(moved > 180, moved - 360, moved)  # as BPS writes them
        if hole:
            d["geometry/latitude"][hole] = d["geometry/longitude"][hole] = -9999.0
        first = datetime.fromisoformat(d.referenceAzimuthTime.rstrip("Z")) + timedelta(seconds=float(azimuth[0]))
    xml = gzip.open(HERE / "fixtures" / "tiff" / f"{crop}_annot.xml.gz", "rt", encoding="utf-8").read()
    get = lambda tag: re.search(rf"<{tag}[^>]*>([^<]*)<", xml)[1]  # noqa: E731
    lines = int((azimuth[-1] - azimuth[0]) / float(get("azimuthTimeInterval"))) + 1
    day = f"{name[15:19]}-{name[19:21]}-{name[21:23]}"
    new = {"firstLineAzimuthTime": first.isoformat(), "numberOfLines": lines, "startTime": f"{day}T22:13:41"}
    if crop == "dgm":  # the ground range where the crop starts and ends
        c = [float(k) for k in get("groundToSlantCoefficients").split()]
        g = np.interp((slant[0], slant[-1]), np.polyval(c[::-1], np.arange(0, 70000.0)), np.arange(0, 70000.0))
        samples = int((g[1] - g[0]) / 25)
        new["gr0"] = -float(g[0])
    else:
        samples = int((slant[-1] - slant[0]) / float(get("rangeTimeInterval"))) + 1
        new["firstSampleSlantRangeTime"] = float(slant[0])
    corner = [float(v) for v in re.search(r"<footprint[^>]*>([^<]*)<", xml)[1].split()]  # latitude, longitude, ...
    corner[1::2] = [x + east - 360 * (x + east > 180) for x in corner[1::2]]
    new["footprint"] = " ".join(map(str, corner))
    for tag, v in (new | {"numberOfSamples": samples}).items():
        xml = re.sub(rf"(<{tag}[^>]*>)[^<]*", rf"\g<1>{v}", xml)
    pols = "".join(f"<polarisation>{b}</polarisation>" for b in bands)
    xml = re.sub(r"(<polarisationList[^>]*>).*?(</polarisationList>)", rf"\1{pols}\2", xml, count=1, flags=re.S)
    if kind == "STA":  # the stack processor's version comes after the L1 processor's
        xml = xml.replace("</mainAnnotation>", "<processorVersion>4.5.0</processorVersion></mainAnnotation>")
    (notes / f"{name.lower()}_annot.xml").write_text(xml, encoding="utf-8")
    line, sample = np.mgrid[0:lines, 0:samples].astype("f4")
    image = {"HH": line, "HV": sample, "VH": line + sample, "XX": line + sample, "VV": 0 * line + number}
    for content, add in (("abs", 0.0), ("phase", 0.25)):
        tiff = str(p / "measurement" / f"{name.lower()}_i_{content}.tiff")
        out = gdal.GetDriverByName("GTiff").Create(tiff, samples, lines, len(bands), gdal.GDT_Float32)
        for n, b in enumerate(bands, 1):
            out.GetRasterBand(n).SetNoDataValue(-9999)
            out.GetRasterBand(n).WriteArray(image[b] * scale + add)
    return p


def run(folder, level, paths, area, size=None, threads=2, wanted=None):
    """geotiff.make on these products (oldest first): its answer and the arrays of its files, by content and band.
    wanted: the contents to ask for, else those of the first two files."""
    shape = ogr.CreateGeometryFromWkt(area)
    w, e, s, n = shape.GetEnvelope()
    size = size or (18 if level == "L1B" else 6)
    width, height = (int(side * 111700 / size) + 1 for side in (e - w, n - s))
    grid = {"west": w, "south": s, "east": e, "north": n, "width": width, "height": height}
    wanted = wanted or (("abs",) if level == "L1B" else ("abs", "phase"))
    files = {k: str(Path(folder) / f"{k}.tiff") for k in wanted}
    for f in files.values():
        Path(f).unlink(missing_ok=True)
    products = [{"path": str(p), "made_by": "ESA"} for p in paths]
    a = geotiff.make({"level": level, "area": area, "grid": grid, "products": products, "left_out": ["an old date"],
                      "tags": {"JOB": "a test"}, "files": files, "threads": threads})
    json.dumps(a)
    out = {}
    for k, f in files.items():
        if a["ok"]:
            d = gdal.Open(f)
            bands = map(d.GetRasterBand, range(1, d.RasterCount + 1))
            out[k] = {b.GetDescription(): b.ReadAsArray() for b in bands}
            g = d.GetGeoTransform()
            assert (g[0], g[3], g[2], g[4]) == (w, n, 0, 0)
            assert abs(g[0] + g[1] * width - e) < 1e-12 and abs(g[3] + g[5] * height - s) < 1e-12
            assert d.GetSpatialRef().GetAuthorityCode(None) == "4326" and d.GetRasterBand(1).GetNoDataValue() == -9999
            tags = d.GetMetadata()
            content = {"abs": ("absolute values", "square root of beta nought (linear)"), "phase": ("phase", "radians"),
                       "angles": ("BPS's incidence angle and gamma nought table", "degrees; factor")}
            values = "BPS's tables, linear between their points, at the BPS sample that the other files show"
            assert tags["VALUES"] == (values if k == "angles" else "nearest BPS sample, no filter or correction")
            assert (tags["CONTENT"], tags["UNITS"]) == content[k] and tags["LEFT_OUT"].startswith("an old date")
            assert tags["AREA_WITH_DATA"] == f"{a['share']:.2%}"
            out["dataset"] = d
        else:
            assert not Path(f).exists()
    for band, v in out.get("phase", {}).items():  # the same pixels of the same samples in both files
        has = out["abs"][band] != -9999
        assert ((v != -9999) == has).all() and (v[has] == out["abs"][band][has] + .25).all()
    return a, out, grid


def rectangle(w, s, e, n):
    return f"POLYGON (({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"


INSIDE = rectangle(113.787, 1.208, 113.797, 1.222)  # well inside the crop
AROUND = rectangle(113.774, 1.198, 113.826, 1.236)  # more than the crop and its copy 0.012 degrees east


def lut(path, names):
    """A product's tables of these names, read here and not with geotiff.read, and where image line r and sample c lie
    among their nodes: the node before (a, b) and the part of the way to the next one (i, j)."""
    folder = next(path.glob("annotation*"))
    xml = next(folder.glob("*.xml")).read_text(encoding="utf-8")
    get = lambda tag: re.search(rf"<{tag}[^>]*>([^<]*)<", xml)[1]  # noqa: E731
    with netCDF4.Dataset(next(folder.glob("*.nc"))) as d:
        azimuth, slant = (np.asarray(d[n][:]) for n in d["geometry/latitude"].dimensions)
        tables = [np.asarray(d[n][:], float) for n in names]
        times = get("firstLineAzimuthTime"), d.referenceAzimuthTime.rstrip("Z")
        first, reference = map(datetime.fromisoformat, times)
        zero = (first - reference).total_seconds()

    def place(r, c):
        if "_DGM_" in path.name:
            ground = c * 25 - float(get("gr0"))
            t = sum(float(k) * ground ** n for n, k in enumerate(get("groundToSlantCoefficients").split()))
        else:
            t = float(get("firstSampleSlantRangeTime")) + c * float(get("rangeTimeInterval"))
        i = (zero + r * float(get("azimuthTimeInterval")) - azimuth[0]) / (azimuth[1] - azimuth[0])
        j = (t - slant[0]) / (slant[1] - slant[0])
        a, b = np.clip(i.astype(int), 0, azimuth.size - 2), np.clip(j.astype(int), 0, slant.size - 2)
        return a, b, i - a, j - b
    return tables, place


def linear(t, a, b, i, j):
    """Table t between its four nodes around."""
    return (t[a, b] * (1 - i) * (1 - j) + t[a + 1, b] * i * (1 - j)
            + t[a, b + 1] * (1 - i) * j + t[a + 1, b + 1] * i * j)


def off_by(path, bands, grid):
    """How far each pixel's centre is from the sample it holds, in lines and in samples, by Newton steps through the
    product's own tables; and which pixels have data."""
    tables, place = lut(path, ("geometry/latitude", "geometry/longitude"))
    has = bands["HH"] != -9999
    y, x = np.nonzero(has)
    lon = grid["west"] + (x + .5) * (grid["east"] - grid["west"]) / grid["width"]
    lat = grid["north"] - (y + .5) * (grid["north"] - grid["south"]) / grid["height"]

    def at(r, c):  # latitude and longitude at image line r and sample c
        return [linear(t, *place(r, c)) for t in tables]
    r0, c0 = bands["HH"][has].astype(float), bands["HV"][has].astype(float)
    r, c, e = r0.copy(), c0.copy(), .01
    for _ in range(20):
        (a, o), (ar, lr), (ac, lc) = at(r, c), at(r + e, c), at(r, c + e)
        ar, lr, ac, lc = (ar - a) / e, (lr - o) / e, (ac - a) / e, (lc - o) / e
        det = ar * lc - ac * lr
        det = np.where(np.abs(det) < 1e-18, 1e-18, det)
        r += np.clip(((lat - a) * lc - (lon - o) * ac) / det, -1, 1)
        c += np.clip(((lon - o) * ar - (lat - a) * lr) / det, -1, 1)
    a, o = at(r, c)
    solved = np.hypot(lat - a, lon - o) < 1e-7
    return (r - r0)[solved], (c - c0)[solved], has


def check_right_sample(folder):
    """Each pixel holds the sample nearest to its centre, the phase the one of the same sample, inside exact borders."""
    for level, kind in (("L1A", "SCS__1S"), ("L1B", "DGM__1S"), ("L1C", "STA__1S")):
        p = product(folder, NAME.format(kind, 15, 15, 1))
        a, out, grid = run(folder, level, [p], INSIDE)
        dr, dc, has = off_by(p, out["abs"], grid)
        near = (np.abs(dr) < .51) & (np.abs(dc) < .51)
        print(level, a["share"], near.mean(), dr.size, has.size)
        assert has.all() and a["share"] == 1 and dr.size > .99 * has.size
        assert near.mean() > (.98 if level == "L1B" else .9999)
        assert list(out["abs"]) == list(FOUR) and (out["abs"]["VH"] == out["abs"]["HH"] + out["abs"]["HV"]).all()
        if level == "L1B":
            assert "phase" not in out
        else:
            d = out["dataset"]  # the phase: every pixel of its first overview is one of its own 2 x 2 cell
            for i, full in enumerate(out["phase"].values(), 1):
                small = d.GetRasterBand(i).GetOverview(0).ReadAsArray()
                (h, w), (sh, sw) = full.shape, small.shape
                y, x = np.arange(sh) * h // sh, np.arange(sw) * w // sw
                cell = [full[np.minimum(y + a, h - 1)][:, np.minimum(x + b, w - 1)] for a in (0, 1) for b in (0, 1)]
                assert np.logical_or.reduce([small == v for v in cell]).all()
        q, tags = a["products"][0], out["dataset"].GetMetadata()
        assert (q["id"], q["start"][:10], q["direction"], q["made_by"]) == (p.name, "2026-09-15", "ascending", "ESA")
        assert q["version"] == ("4.5.0" if level == "L1C" else "4.4.4") and q["outline"].startswith("POLYGON ((113.9")
        assert tags["LEVEL"] == level and tags["VALUES"] == "nearest BPS sample, no filter or correction"
        assert p.name in tags["PRODUCTS_TOP_TO_BOTTOM"]
        assert tags["JOB"] == "a test"


def check_free_form(folder):
    """Pixels outside a triangle are empty, and the share counts those inside only."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    a, out, grid = run(folder, "L1A", [p], "POLYGON ((113.787 1.208,113.797 1.208,113.787 1.222,113.787 1.208))")
    h, w = out["abs"]["HH"].shape
    y, x = np.mgrid[0:h, 0:w]
    left = (y + .5) / h - (x + .5) / w  # above 0 left of the long side; a pixel on it may fall either way
    clear = np.abs(left) > 1e-9
    for v in (out["abs"]["HH"], out["phase"]["VV"]):
        assert a["share"] == 1 and ((v != -9999) == (left > 0))[clear].all()
    two = ("MULTIPOLYGON (((113.787 1.208,113.79 1.208,113.79 1.211,113.787 1.211,113.787 1.208)),"
           "((113.794 1.218,113.797 1.218,113.797 1.222,113.794 1.222,113.794 1.218)))")
    a, out, _ = run(folder, "L1A", [p], two)  # the ground between the two parts is empty
    v = out["abs"]["HH"] != -9999
    assert a["share"] == 1 and v[-1, 0] and v[0, -1] and not v[0, 0] and not v[h // 2, w // 2] and .14 < v.mean() < .16


def check_small_areas(folder):
    """An area of one pixel, and one whose last block is one pixel."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    a, out, grid = run(folder, "L1A", [p], rectangle(113.79, 1.21, 113.79001, 1.21001))
    assert (grid["width"], grid["height"], a["share"]) == (1, 1, 1)
    side, geotiff.BLOCK = 100.5 * 6 / 111700, 100
    a, out, grid = run(folder, "L1A", [p], rectangle(113.787, 1.208, 113.787 + side, 1.208 + side))
    assert (grid["width"], grid["height"], a["share"]) == (101, 101, 1)


def check_newest_on_top(folder):
    """Where two products overlap, all bands of a pixel are the newer one's; elsewhere the older one shows."""
    old, new = (product(folder, NAME.format("SCS__1S", d, d, c), c, east) for d, c, east in ((15, 1, 0), (18, 2, .012)))
    alone = {n: run(folder, "L1A", [p], AROUND, 15)[1]["abs"] for n, p in ((1, old), (2, new))}
    a, out, _ = run(folder, "L1A", [old, new], AROUND, 15)
    has1, has2 = (alone[n]["VV"] == n for n in (1, 2))
    assert (has1 & has2).sum() > 1000 and (has1 & ~has2).sum() > 1000 and abs(a["share"] - (has1 | has2).mean()) < 1e-9
    for k, v in out["abs"].items():
        assert (v == np.where(has2, alone[2][k], alone[1][k])).all()
    assert [q["id"] for q in a["products"]] == [old.name, new.name]
    top = out["dataset"].GetMetadata()["PRODUCTS_TOP_TO_BOTTOM"]
    assert top.index(new.name) < top.index(old.name)


def check_faded_edges(folder):
    """In L1C the outermost 8 samples and 16 lines of a product show only where no other product has data."""
    old, new = (product(folder, NAME.format("STA__1S", d, d, c), c, east) for d, c, east in ((15, 1, 0), (18, 2, .012)))
    alone = {n: run(folder, "L1C", [p], AROUND, 15)[1]["abs"] for n, p in ((1, old), (2, new))}
    out = run(folder, "L1C", [old, new], AROUND, 15)[1]["abs"]
    has, inner = {}, {}
    for n in (1, 2):
        r, c, has[n] = alone[n]["HH"], alone[n]["HV"], alone[n]["VV"] == n
        inner[n] = has[n] & (r >= 16) & (r < r.max() - 15) & (c >= 8) & (c < c.max() - 7)
    want = np.select([inner[2], inner[1], has[2], has[1]], [2, 1, 2, 1], -9999)
    print((has[1] & has[2] & (want == 1)).sum())
    assert (out["VV"] == want).all() and (has[1] & has[2] & (want == 1)).sum() > 100


def check_three_polarizations(folder):
    """An L1C product with the mean of HV and VH ("XX") next to one with four: values stay in their band."""
    old = product(folder, NAME.format("STA__1S", 15, 15, 1), 1)
    new = product(folder, NAME.format("STA__1S", 18, 18, 2), 2, .012, bands=THREE)
    a, out, _ = run(folder, "L1C", [old, new], AROUND, 15)
    v = out["abs"]
    assert list(v) == a["bands"] == ["HH", "HV", "VH", "XX", "VV"]
    one, two = v["VV"] == 1, v["VV"] == 2
    assert one.any() and two.any()
    assert (v["XX"][one] == -9999).all() and (v["VH"][one] == v["HH"][one] + v["HV"][one]).all()
    assert (v["HV"][two] == -9999).all() and (v["VH"][two] == -9999).all() and (v["XX"][two] >= v["HH"][two]).all()


def check_empty_nodes(folder):
    """Table nodes without position leave a hole. A product with no position at all, or a part missing, is left out
    with the reason."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1), hole=(slice(18, 21), slice(10, 13)))
    whole = product(folder, NAME.format("SCS__1S", 18, 18, 2))
    a, out, grid = run(folder, "L1A", [p], INSIDE)
    full = run(folder, "L1A", [whole], INSIDE)[1]["abs"]["HH"]
    hole = out["abs"]["HH"] == -9999
    print(a["share"], hole.sum())
    assert 0 < hole.mean() < .2 and (out["abs"]["HH"][~hole] == full[~hole]).mean() > .999
    empty = product(folder, NAME.format("SCS__1S", 21, 21, 3), hole=(slice(None), slice(None)))
    bad = {empty: "its latitude and longitude tables are empty"}
    for n, (pattern, why) in enumerate((("annotation/*_lut.nc", "it has no latitude and longitude tables"),
                                        ("annotation/*_annot.xml", "it has no annotation"),
                                        ("measurement/*_i_abs.tiff", "it has no abs image")), 4):
        q = product(folder, NAME.format("SCS__1S", 20 + n, 20 + n, n))
        next(q.glob(pattern)).unlink()
        bad[q] = why
    drifting = product(folder, NAME.format("SCS__1S", 27, 27, 7))  # each step is nearly even, the positions are not
    with netCDF4.Dataset(next(drifting.glob("annotation/*_lut.nc")), "a") as d:
        times = d[d["geometry/latitude"].dimensions[0]]
        i = np.arange(times.size)
        # nodes are 12 lines apart: a step is off by 0.004 of a line at most, a node by 0.04
        times[:] = times[:] + 1e-4 * i * (i - i[-1]) * (times[1] - times[0]) / 12
    bad[drifting] = "the nodes of its latitude and longitude tables are not evenly spaced"
    for n, (old, new) in enumerate(((r"<polarisation>VV</polarisation>", ""),
                                    (r"(<numberOfSamples[^>]*>)\d+", r"\g<1>7"),
                                    (r"(<numberOfLines[^>]*>)\d+", r"\g<1>7")), 8):
        q = product(folder, NAME.format("SCS__1S", 20 + n, 20 + n, n))
        xml = next(q.glob("annotation/*_annot.xml"))
        xml.write_text(re.sub(old, new, xml.read_text(encoding="utf-8"), count=1), encoding="utf-8")
        bad[q] = "its image does not match its annotation"
    for n, (lines, count) in enumerate(((-1, 0), (0, -1), (0, 1)), 1):  # the phase image alone is not as annotated
        q = product(folder, NAME.format("SCS__1S", n, n, 10 + n))
        tiff = str(next(q.glob("measurement/*_i_phase.tiff")))
        d = gdal.Open(tiff)
        size = d.RasterXSize, d.RasterYSize + lines, d.RasterCount + count
        d = None
        gdal.GetDriverByName("GTiff").Create(tiff, *size, gdal.GDT_Float32)
        bad[q] = "its image does not match its annotation"
    a, out, _ = run(folder, "L1A", [whole, *bad], INSIDE)
    assert a["ok"] and a["share"] == 1 and a["skipped"] == [{"id": q.name, "why": why} for q, why in bad.items()]
    assert all(f"{q.name}: {why}" in out["dataset"].GetMetadata()["LEFT_OUT"] for q, why in bad.items())
    a, _, _ = run(folder, "L1A", [empty], INSIDE)
    assert a["ok"] is False and a["error"] == "No product can be placed on the map."


def check_same_whatever_the_machine(folder):
    """The file does not depend on the blocks, and so neither on the number of processors."""
    ps = [product(folder, NAME.format("STA__1S", d, d, c), c, east) for d, c, east in ((15, 1, 0), (18, 2, .012))]
    # Warps of several threads that share GDAL's pool of threads can wait for each other for ever (seen on real
    # products): each must see one thread, in both files, whatever the environment says.
    os.environ["GDAL_NUM_THREADS"] = "4"
    seen, warp = [], gdal.Warp

    def noting(*args, **kwargs):
        seen.append(gdal.GetConfigOption("GDAL_NUM_THREADS"))
        return warp(*args, **kwargs)

    gdal.Warp = noting  # geotiff calls it through this same module
    one = run(folder, "L1C", ps, AROUND, 15, threads=1)[1]["abs"]
    geotiff.BLOCK = 512
    two = run(folder, "L1C", ps, AROUND, 15, threads=4)[1]["abs"]
    assert all((one[k] == two[k]).all() for k in one)
    assert seen and set(seen) == {"1"}, sorted(set(seen), key=str)


def check_across_180(folder):
    """A product whose longitudes jump from 180 to -180 gives, on both sides, the samples it gives elsewhere."""
    east = 180 - 113.795  # the meridian runs through the middle of the two areas
    for level, kind in (("L1A", "SCS__1S"), ("L1B", "DGM__1S")):
        name = NAME.format(kind, 15, 15, 1)
        here, there = product(Path(folder) / "here", name), product(Path(folder) / "there", name, east=east)
        for west, moved in ((113.79, 180 - .005), (113.795, -180)):
            ref = run(folder, level, [here], rectangle(west, 1.208, west + .005, 1.222))[1]["abs"]
            a, out, _ = run(folder, level, [there], rectangle(moved, 1.208, moved + .005, 1.222))
            same = [(v == ref[k]).mean() for k, v in out["abs"].items()]
            print(level, moved, a["share"], same)
            assert a["share"] == 1 and min(same) > .999
            ring = re.findall(r"(\S+) [^ ,()]+[,)]", a["products"][0]["outline"].split("((")[1])
            assert ring and all(abs(float(x.lstrip("(")) - moved) < 1 for x in ring)


def check_large_values(folder):
    """Values far too large are delivered as they are, and the answer gives their typical size."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1), scale=1e6)
    a, out, _ = run(folder, "L1A", [p], INSIDE)
    usual = run(folder, "L1A", [product(folder, NAME.format("SCS__1S", 18, 18, 1))], INSIDE)[1]["abs"]
    assert a["products"][0]["typical"] > 1e8 and all((v == usual[k] * 1e6).all() for k, v in out["abs"].items())


def check_gdal_error(folder):
    """An error from which GDAL goes on, leaving holes, is the answer: here it cannot write its temporary files, then it
    lacks memory, which it says in a warning."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    gdal.SetConfigOption("CPL_TMPDIR", "/proc")
    a = run(folder, "L1A", [p], INSIDE)[0]
    print(a)
    assert a["ok"] is False and a["error"].startswith("GDAL could not write the files (") and "/proc/" in a["error"]
    gdal.SetConfigOption("CPL_TMPDIR", "/vsimem")
    warp = gdal.Warp

    def short_of_memory(*args, **kwargs):
        gdal.Error(gdal.CE_Warning, gdal.CPLE_OutOfMemory, "cannot allocate 9 bytes")
        return warp(*args, **kwargs)

    gdal.Warp = short_of_memory
    a = run(folder, "L1A", [p], INSIDE)[0]
    print(a)
    assert a["ok"] is False and "(cannot allocate 9 bytes)" in a["error"]


def check_nothing_there(folder):
    """No pixel with data: no file, and why."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    a, _, _ = run(folder, "L1A", [p], rectangle(10, 1, 10.01, 1.01))
    assert a["ok"] is False and a["error"] == "No pixel of the area has data."


def check_full_disk(folder):
    """When the end of a file does not fit on the disk, which GDAL does not always say: not ok, and no file."""
    p = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    run(folder, "L1A", [p], INSIDE)
    size = Path(folder, "abs.tiff").stat().st_size
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)  # a write beyond the limit fails, and does not end this process
    for part in (.6, .95, .999):
        resource.setrlimit(resource.RLIMIT_FSIZE, (int(size * part), resource.RLIM_INFINITY))
        a = run(folder, "L1A", [p], INSIDE)[0]
        resource.setrlimit(resource.RLIMIT_FSIZE, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
        print(part, a)
        assert a["ok"] is False and a["error"].startswith("GDAL could not write the files (")
        assert a["error"].endswith("). Is the disk or the memory full?")


TABLES = ("geometry/incidenceAngle", "radiometry/gammaNought")


def table_values(path, abs_, angles, where):
    """At the pixels `where`, each table's value is the product's own, linear at the line and sample that abs shows."""
    tables, place = lut(path, TABLES)
    a, b, i, j = place(abs_["HH"][where].astype(float), abs_["HV"][where].astype(float))
    for t, v in zip(tables, angles.values()):
        assert np.abs(v[where] - linear(t, a, b, i, j)).max() < 1e-4


def check_angles(folder):
    """The third file has data where abs has, each table linear between its points at the sample that abs shows."""
    for level, kind in (("L1A", "SCS__1S"), ("L1B", "DGM__1S"), ("L1C", "STA__1S")):
        p = product(folder, NAME.format(kind, 15, 15, 1))
        if level == "L1B":  # BPS writes no phase image for it
            next(p.glob("measurement/*_i_phase.tiff")).unlink()
        a, out, _ = run(folder, level, [p], AROUND)
        b, got, _ = run(folder, level, [p], AROUND, wanted=("angles",))
        angles, has = got["angles"], out["abs"]["HH"] != -9999
        assert b["ok"] and b["share"] == a["share"] and b["bands"] == list(angles) == ["incidenceAngle", "gammaNought"]
        assert 0 < has.sum() < has.size and all(((v != -9999) == has).all() for v in angles.values())
        table_values(p, out["abs"], angles, has)
        tables, place = lut(p, TABLES)
        line, sample, i, j = place(out["abs"]["HH"][has].astype(float), out["abs"]["HV"][has].astype(float))
        for t, v in zip(tables, angles.values()):  # not the value of a point on either side
            mid = np.abs(j - .5) < .25
            for column in (sample, sample + 1):
                node = t[line, column] * (1 - i) + t[line + 1, column] * i
                assert mid.sum() > 1000 and (np.abs(v[has] - node)[mid] > 1e-4).mean() > .9
        t, v = tables[1], angles["gammaNought"]  # along the lines the angle changes too little to tell
        mid = np.abs(i - .5) < .25
        for row in (line, line + 1):
            node = t[row, sample] * (1 - j) + t[row, sample + 1] * j
            assert (np.abs(v[has] - node)[mid] > 1e-4).mean() > .9


def check_angles_of_the_product_on_top(folder):
    """Where products overlap, a pixel has the tables of the one that abs shows: also at the faded borders of L1C, and
    where the newer one has no image."""
    for level, kind in (("L1A", "SCS__1S"), ("L1C", "STA__1S")):
        old, new = (product(folder, NAME.format(kind, d, d, c), c, east) for d, c, east in ((15, 1, 0), (18, 2, .012)))
        with netCDF4.Dataset(next(new.glob("annotation*/*_lut.nc")), "a") as d:
            d[TABLES[0]][:] = d[TABLES[0]][:] + 10
        for tiff in new.glob("measurement/*.tiff"):  # a strip of the newer image without data
            d = gdal.Open(str(tiff), gdal.GA_Update)
            for n in range(1, d.RasterCount + 1):
                d.GetRasterBand(n).WriteArray(np.full((60, d.RasterXSize), -9999, "f4"), 0, d.RasterYSize // 2)
            d = None
        out = run(folder, level, [old, new], AROUND, 15)[1]["abs"]
        angles = run(folder, level, [old, new], AROUND, 15, wanted=("angles",))[1]["angles"]
        has = out["VV"] != -9999
        assert all(((v != -9999) == has).all() for v in angles.values())
        assert ((angles["incidenceAngle"] > 30) == (out["VV"] == 2)).all()
        for n, p in ((1, old), (2, new)):
            assert (out["VV"] == n).sum() > 1000
            table_values(p, out, angles, out["VV"] == n)
        under = run(folder, level, [new], AROUND, 15)[1]["abs"]["VV"] == 2
        assert ((out["VV"] == 1) & under).sum() > (100 if level == "L1C" else -1)


def check_angles_with_empty_nodes(folder):
    """Points without value in one table leave that band empty there, and nothing else."""
    whole = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    full = run(folder, "L1A", [whole], INSIDE)[1]["abs"]
    good = run(folder, "L1A", [whole], INSIDE, wanted=("angles",))[1]["angles"]
    for n, (table, band) in enumerate(zip(TABLES, good)):
        p = product(folder, NAME.format("SCS__1S", 18 + n, 18 + n, 2 + n))
        with netCDF4.Dataset(next(p.glob("annotation/*_lut.nc")), "a") as d:
            if n:  # -9999 is no value also where the table does not declare it
                d[table].delncattr("_FillValue")
            d[table][18:21, 10:13] = -9999.0
        out = run(folder, "L1A", [p], INSIDE)[1]["abs"]
        angles = run(folder, "L1A", [p], INSIDE, wanted=("angles",))[1]["angles"]
        assert all((out[k] == full[k]).all() for k in ("HH", "HV"))
        for other, v in angles.items():
            empty = v == -9999
            if other != band:
                assert (v == good[other]).all()
                continue
            _, place = lut(p, ())
            a, b, _, _ = place(out["HH"].astype(float), out["HV"].astype(float))
            inside = (a >= 18) & (a < 20) & (b >= 10) & (b < 12)  # all four points around are empty
            near = (a >= 17) & (a <= 20) & (b >= 9) & (b <= 12)  # one of them is
            assert inside.sum() > 100 and empty[inside].all() and near[empty].all()
            assert (v[~empty] == good[other][~empty]).all()


def check_angles_without_tables(folder):
    """A product without the two tables is empty in the third file, and hides what lies below it."""
    old, new = (product(folder, NAME.format("SCS__1S", d, d, c), c, east) for d, c, east in ((15, 1, 0), (18, 2, .012)))
    with netCDF4.Dataset(next(new.glob("annotation/*_lut.nc")), "a") as d:
        d["geometry"].renameVariable("incidenceAngle", "other")
        d.renameGroup("radiometry", "other")
    out = run(folder, "L1A", [old, new], AROUND, 15)[1]["abs"]
    a, got, _ = run(folder, "L1A", [old, new], AROUND, 15, wanted=("angles",))
    assert a["ok"] and not a["skipped"] and (out["VV"] == 1).any() and (out["VV"] == 2).any()
    assert all(((v != -9999) == (out["VV"] == 1)).all() for v in got["angles"].values())
    a = run(folder, "L1A", [new], AROUND, 15, wanted=("angles",))[0]
    assert a["ok"] is False and a["error"] == ("BPS wrote no usable tables of the incidence angle and gamma nought "
                                               "into these products.")


def check_angles_of_a_damaged_product(folder):
    """The other files show the product, so the third one cannot leave it out: no file, and why."""
    good = product(folder, NAME.format("SCS__1S", 15, 15, 1))
    for n, (pattern, why) in enumerate((("annotation/*_annot.xml", ""), ("measurement/*_i_abs.tiff",
                                                                          "it has no abs image")), 2):
        bad = product(folder, NAME.format("SCS__1S", 16 + n, 16 + n, n))
        f = next(bad.glob(pattern))
        if why:
            f.unlink()
        else:  # cut within the part about the image: all that is read lies in the first few per cent of the file
            data = f.read_bytes()
            f.write_bytes(data[:data.index(b"</sarImage>") // 2])
        a = run(folder, "L1A", [good, bad], INSIDE, wanted=("angles",))[0]
        print(a)
        assert a["ok"] is False and a["error"].startswith(f"{bad.name}: ") and a["error"].endswith(why)
        assert a["skipped"] == [{"id": bad.name, "why": a["error"].partition(": ")[2]}]


def check_interference(folder):
    """The answer says whether BPS corrected radio interference in each product."""
    ps = [product(folder, NAME.format("SCS__1S", 15 + n, 15 + n, n), n) for n in (1, 2, 3)]
    for p, (old, new) in zip(ps[1:], ((r"(<rfiCorrectionFlag>)true", r"\g<1>false"),
                                      (r"<rfiCorrectionFlag>true</rfiCorrectionFlag>", ""))):
        xml = next(p.glob("annotation/*_annot.xml"))
        text, count = re.subn(old, new, xml.read_text(encoding="utf-8"))
        assert count == 1
        xml.write_text(text, encoding="utf-8")
    for wanted in (("abs",), ("angles",)):
        a = run(folder, "L1A", ps, INSIDE, wanted=wanted)[0]
        assert [q["rfi_corrected"] for q in a["products"]] == [True, False, None]


if __name__ == "__main__":
    if sys.argv[1] == "make":
        for n, name in enumerate(sys.argv[3:], 1):
            product(sys.argv[2], name, n)
    else:
        globals()[f"check_{sys.argv[1]}"](sys.argv[2])
