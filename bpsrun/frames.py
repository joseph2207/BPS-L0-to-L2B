"""Estimated L1 frames: slices of a RAW_0S footprint along its long axis."""
import math
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from shapely import make_valid
from shapely.geometry import Polygon

STATUS_RANK = {"NOMINAL": 0, "MERGED": 1, "PARTIAL": 2, "INCOMPLETE": 3}
_FMT = "%Y-%m-%dT%H:%M:%S.%f"


def slice_footprint(fp, f0: float, f1: float, start_end: str):
    """The part of fp between the fractions f0 and f1 (clipped to 0..1) of its long axis, counted from the "south" or
    "north" end; fp itself when it is not a Polygon (a MultiPolygon, a footprint across ±180°)."""
    if not isinstance(fp, Polygon):
        return fp
    c = list(fp.minimum_rotated_rectangle.exterior.coords)[:4]
    a, b = max(((c[i], c[(i + 1) % 4]) for i in range(4)), key=lambda s: math.dist(*s))
    n = math.dist(a, b)
    u = ((b[0] - a[0]) / n, (b[1] - a[1]) / n)
    pts = list(fp.exterior.coords)
    t = [(x - a[0]) * u[0] + (y - a[1]) * u[1] for x, y in pts]
    tm, ym = sum(t) / len(t), sum(y for _, y in pts) / len(pts)
    if sum((ti - tm) * (y - ym) for ti, (_, y) in zip(t, pts)) < 0:
        u = (-u[0], -u[1])  # u points north: "south" is the low end
        t = [-ti for ti in t]
    lo, hi = min(t), max(t)
    f0, f1 = max(0.0, f0), min(1.0, f1)
    s0, s1 = (lo + f0 * (hi - lo), lo + f1 * (hi - lo)) if start_end == "south" else (hi - f1 * (hi - lo), hi - f0 * (hi - lo))
    v, w = (-u[1], u[0]), 1000.0  # across the axis, far wider than any footprint
    o = (a[0], a[1])
    corner = lambda s, k: (o[0] + s * u[0] + k * w * v[0], o[1] + s * u[1] + k * w * v[1])
    return fp.intersection(Polygon([corner(s0, -1), corner(s0, 1), corner(s1, 1), corner(s1, -1)]))


def estimate_frames(fp, duration_s: float, margin_s: float = 5.0) -> list:
    """n = max(1, round((duration_s - 22) / 19)) equal slices of fp, each widened by margin_s / duration_s on both sides."""
    n = max(1, round((duration_s - 22) / 19))
    m = margin_s / duration_s
    return [slice_footprint(fp, i / n - m, (i + 1) / n + m, "south") for i in range(n)]


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def read_eof(path: Path) -> dict | None:
    """The frame in a CPF_L1VFRA .EOF file written by BPS's framing; None when it is not a usable frame."""
    try:
        d = ET.parse(path).getroot().find("{*}Data_Block")
        t = lambda tag: d.findtext(f"{{*}}{tag}").strip()
        rec = {"frame": int(t("frame_id")), "status": t("frame_status"),
               "start": t("frame_start_time").removeprefix("UTC="), "stop": t("frame_stop_time").removeprefix("UTC="),
               "ops_start": float(t("ops_angle_start")), "file": Path(path).name}
        _utc(rec["start"]), _utc(rec["stop"])
    except (ET.ParseError, OSError, AttributeError, ValueError):
        return None
    return rec if rec["status"] in STATUS_RANK else None


def one_record_per_frame(records: list[dict]) -> dict[tuple[str, int, int], dict]:
    """Per (swath, frame, cycle) the best record: lowest status rank, then longest, then file name."""
    dur = lambda r: (_utc(r["stop"]) - _utc(r["start"])).total_seconds()
    best = {}
    for r in records:
        k = (r["swath"], r["frame"], r["cycle"])
        key = (STATUS_RANK[r["status"]], -dur(r), r["file"])
        if k not in best or key < best[k][0]:
            best[k] = (key, r)
    return {k: v[1] for k, v in best.items()}


def ascending(ops_deg: float) -> bool:
    return math.cos(math.radians(ops_deg)) > 0


def frame_footprint(raw_fp, raw_start: datetime, raw_stop: datetime, rec: dict, margin_s: float = 5.0):
    """The part of the RAW_0S footprint a frame file covers, widened by margin_s on both sides."""
    span = (raw_stop - raw_start).total_seconds()
    f0 = ((_utc(rec["start"]) - raw_start).total_seconds() - margin_s) / span
    f1 = ((_utc(rec["stop"]) - raw_start).total_seconds() + margin_s) / span
    return slice_footprint(raw_fp, f0, f1, "south" if ascending(rec["ops_start"]) else "north")


def scs_footprint(product: Path):
    """The sarImage footprint (lat lon pairs) of an SCS product's first annotation that has one, as a valid (lon, lat)
    polygon; None when the footprint is unreadable, null, degenerate, or crosses the 180th meridian."""
    for f in sorted(Path(product, "annotation").glob("*.xml")):
        try:
            e = ET.parse(f).getroot().find(".//{*}sarImage/{*}footprint")
        except ET.ParseError:
            continue
        if e is not None and e.text and e.text.split():
            try:
                v = [float(x) for x in e.text.split()]
            except ValueError:
                return None
            if len(v) % 2 or len(v) < 6 or not all(map(math.isfinite, v)) or not any(v):
                return None
            if max(v[1::2]) - min(v[1::2]) > 180:  # crosses the 180th meridian: wrapped longitudes make no real polygon
                return None
            p = make_valid(Polygon(list(zip(v[1::2], v[0::2]))))  # a self-intersection would crash intersection()
            return p if p.area > 0 else None
    return None


def read_valid_time(raw0s: Path) -> tuple[str, str]:
    """The validity of a RAW_0S product (ESA's JOBuilder uses it as the framing time of interest)."""
    for f in sorted(Path(raw0s).glob("*.xml")):
        p = ET.parse(f).getroot().find(".//{*}validTime/{*}TimePeriod")
        if p is not None:
            try:
                return tuple(datetime.fromisoformat(p.findtext(f"{{*}}{k}Position", "").strip()).strftime(_FMT)
                             for k in ("begin", "end"))
            except ValueError as x:
                raise ValueError(f"bad validTime in {f}: {x}") from x
    raise ValueError(f"no validTime in {raw0s}")
