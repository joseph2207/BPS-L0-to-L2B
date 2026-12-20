"""Estimated L1 frames: slices of a RAW_0S footprint along its long axis."""
import math

from shapely.geometry import Polygon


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
