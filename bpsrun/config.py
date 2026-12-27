"""Parse and validate WPS-INPUT.properties. Errors never include the token."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path

import shapely
import shapely.wkt
from shapely.geometry.base import BaseGeometry


class InputError(Exception):
    """Message is shown to the user as is."""


@dataclass(frozen=True)
class Config:
    aoi: BaseGeometry
    bps_version: str
    mission_phase: str
    desired_output: str
    token: str = field(repr=False)
    baseline: str
    global_coverage: int
    plan_only: bool = False
    keep_l1c: bool = False
    max_download_gb: float = 500.0
    refresh_plan: bool = False
    force_l0: bool = False
    tiff_only: bool = False
    tiff_angles: bool = False

    @property
    def date_limits(self) -> tuple[int, int]:
        """The fewest and the most dates of an L1C stack."""
        return (3, 7) if self.tiff_only else (MIN_DATES, MAX_DATES)

    def public_dict(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "token"}
        d["aoi"] = self.aoi.wkt
        return d


REQUIRED = ["aoi", "bps_version", "mission_phase", "desired_output", "token",
            "baseline", "global_coverage"]
PHASES = {"TOM": "TOMOGRAPHIC", "TOMOGRAPHIC": "TOMOGRAPHIC",
          "INT": "INTERFEROMETRIC", "INTERFEROMETRIC": "INTERFEROMETRIC"}
BOOLS = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}
OUTPUTS = ("L1A", "L1B", "L1", "L1C", "FH", "FD", "AGB")
TIFF_OUTPUTS = ("L1A", "L1B", "L1C")
MIN_DATES, MAX_DATES = 2, 8  # of an L1C stack, without tiff_only


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1].strip()
    return v


def _parse_lines(path: Path) -> tuple[dict[str, str], dict[str, tuple[int, str]]]:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as e:
        raise InputError(f"Cannot read input file {path}: {e.strerror}") from None
    except UnicodeDecodeError:
        raise InputError(f"Input file {path} is not UTF-8 text. Save it as UTF-8.") from None
    out: dict[str, str] = {}
    at: dict[str, int] = {}  # key -> (line number, key as written)
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if not s or s[0] in "#!":
            continue
        key, sep, val = s.partition("=")
        if not sep:  # never echo the line: it may be the token
            raise InputError(f"Line {n} of the input file has no '='. "
                             "Write each setting as key=value.")
        k, val = key.strip().lower(), _unquote(val.strip())
        if not val:  # as if it were not there
            continue
        if out.get(k, val) != val and k in {f.name for f in fields(Config)}:  # never echo an unknown key
            raise InputError(f"{k} is set twice, on lines {at[k][0]} and {n} of the input file. Keep one of them.")
        out[k] = val
        at[k] = (n, key.strip())
    return out, at


def _bool(key: str, v: str) -> bool:
    if v.lower() not in BOOLS:
        raise InputError(f"{key} must be true or false.")
    return BOOLS[v.lower()]


def _aoi(wkt: str, tiff_only: bool) -> tuple[BaseGeometry, list[str]]:
    try:
        g = shapely.wkt.loads(wkt)
    except Exception:
        raise InputError("aoi is not valid WKT. Use POLYGON((lon lat, ...)) "
                         "in EPSG:4326.") from None
    if g.geom_type not in ("Polygon", "MultiPolygon") or g.is_empty:
        raise InputError("aoi must be a non-empty POLYGON or MULTIPOLYGON "
                         f"(got {g.geom_type}).")
    x0, y0, x1, y1 = g.bounds
    if y0 < -90 or y1 > 90 or x0 < -180 or x1 > 180:
        raise InputError("aoi coordinates are out of range: WKT order is lon lat "
                         "(longitude -180..180, then latitude -90..90). "
                         "Check that latitude and longitude are not swapped.")
    if g.is_valid:
        return g, []
    # tiff_only fills the area: overlapping parts must not become a hole, and lines have no pixels
    how = {"method": "structure", "keep_collapsed": False} if tiff_only else {}
    return shapely.make_valid(g, **how), ["aoi was invalid (e.g. self-intersecting) and was repaired."]


def load_config(path: Path, installed: list[str]) -> tuple[Config, list[str]]:
    raw, at = _parse_lines(Path(path))
    warns: list[str] = []
    known = set(f.name for f in fields(Config))
    for k in raw:
        if k == "iono_correction":
            warns.append("iono_correction is ignored: the ionospheric correction "
                         "is not configurable here.")
        elif k not in known:
            # a token pasted without 'token=' must not be echoed as a key
            name = f"'{k}'" if re.fullmatch(r"[a-z_][a-z0-9_]*", at[k][1]) else f"on line {at[k][0]}"
            warns.append(f"Unknown key {name} ignored.")
    for k in REQUIRED:
        if not raw.get(k):
            raise InputError(f"Missing required key '{k}' in the input file.")

    tiff_only = _bool("tiff_only", raw.get("tiff_only", "false"))
    tiff_angles = _bool("tiff_angles", raw.get("tiff_angles", "false"))
    if tiff_angles and not tiff_only:
        raise InputError("tiff_angles needs tiff_only=true.")
    aoi, w = _aoi(raw["aoi"], tiff_only)
    warns += w

    ver = raw["bps_version"]
    if ver not in installed:
        shown = f" '{ver}'" if re.fullmatch(r"\d+(\.\d+)*", ver) else ""
        raise InputError(f"bps_version{shown} is not installed. "
                         f"Choose one of: {', '.join(installed)}.")
    phase = PHASES.get(raw["mission_phase"].upper())
    if not phase:
        raise InputError("mission_phase must be TOMOGRAPHIC (or TOM) or "
                         "INTERFEROMETRIC (or INT).")
    out = raw["desired_output"].upper()
    if out not in OUTPUTS:
        raise InputError("desired_output must be L1A, L1B, L1, L1C, FH, FD or AGB (L2A comes "
                         "in the next release).")
    if tiff_only:
        if out not in TIFF_OUTPUTS:
            raise InputError("tiff_only works with desired_output L1A, L1B or L1C in this release.")
        if aoi.is_empty:
            raise InputError("aoi has no surface.")
        if aoi.bounds[2] - aoi.bounds[0] > 180:
            raise InputError("With tiff_only the area cannot lie on both sides of the 180th meridian. "
                             "Run it as two areas.")
    elif out in ("L1A", "L1B"):
        raise InputError(f"desired_output={out} needs tiff_only=true. For the BPS products themselves use "
                         "desired_output=L1.")
    try:
        cov = int(raw["global_coverage"])
        if cov < 1:
            raise ValueError
    except ValueError:
        raise InputError("global_coverage must be a whole number, 1 or more.") from None
    bl = raw["baseline"]
    if not (bl.isascii() and bl.isdigit() and len(bl) <= 2):
        raise InputError("baseline must be a number of one or two digits, e.g. 02.")
    if out == "FD":
        if phase != "INTERFEROMETRIC":
            raise InputError("desired_output=FD needs mission_phase=INTERFEROMETRIC.")
        if cov < 2:
            raise InputError("desired_output=FD needs global_coverage 2 or more "
                             "(it uses the previous coverage).")
    force_l0 = _bool("force_l0", raw.get("force_l0", "false"))
    if force_l0 and out not in ("L1A", "L1B", "L1", "L1C"):
        raise InputError("force_l0 works with desired_output L1A, L1B, L1 or L1C in this release; "
                         "L2A, FH, FD and AGB from L0 come in the next release.")
    try:
        gb = float(raw["max_download_gb"]) if "max_download_gb" in raw else 500.0
    except ValueError:
        raise InputError("max_download_gb must be a number.") from None
    if gb <= 0:
        raise InputError("max_download_gb must be greater than 0.")

    cfg = Config(
        aoi=aoi, bps_version=ver, mission_phase=phase, desired_output=out,
        token=raw["token"], baseline=bl.zfill(2), global_coverage=cov,
        plan_only=_bool("plan_only", raw.get("plan_only", "false")),
        keep_l1c=_bool("keep_l1c", raw.get("keep_l1c", "false")),
        max_download_gb=gb,
        refresh_plan=_bool("refresh_plan", raw.get("refresh_plan", "false")),
        force_l0=force_l0,
        tiff_only=tiff_only,
        tiff_angles=tiff_angles,
    )
    return cfg, warns


TEMPLATE = """\
# WPS-INPUT.properties
# Area of interest, WKT in EPSG:4326, coordinates are lon lat
# (BIOMASS does not acquire over Europe and North America)
aoi=POLYGON((-48.6 -3.4, -48.5 -3.4, -48.5 -3.3, -48.6 -3.3, -48.6 -3.4))
# Installed BPS version: 4.4.2, 4.4.3, 4.4.4, 4.4.5 or 4.5.0
bps_version=4.4.5
# TOMOGRAPHIC (TOM) or INTERFEROMETRIC (INT)
mission_phase=INTERFEROMETRIC
# L1A, L1B, L1, L1C, FH, FD or AGB. L1A and L1B: with tiff_only=true only. L1: every L1 product over the area, made from L0. L1C: every stack over the area, from ESA's L1A where it is complete, else from L0
desired_output=FH
# MAAP offline token (keep it secret)
token=
# Baseline, two digits
baseline=02
# Global coverage number, 1 or more
global_coverage=1
# Only compute and write the plan, download nothing (true/false)
plan_only=false
# Keep the products of ESA that were downloaded, after the run (true/false; FH, FD, AGB and tiff_only only)
keep_l1c=false
# Stop before downloading more than this many GB
max_download_gb=500
# Ignore a saved plan and compute it again (true/false)
refresh_plan=false
# Start from L0 even where ESA's products exist (true/false; L1A, L1B, L1 and L1C only)
force_l0=false
# GeoTIFF files with exactly the area's borders, ready for QGIS, in place of the BPS products (true/false; L1A, L1B and L1C only)
tiff_only=false
# A third GeoTIFF file on the same pixels: BPS's incidence angle and its gamma nought table (true/false; with tiff_only=true)
tiff_angles=false
"""


def write_template(path: Path) -> None:
    Path(path).write_text(TEMPLATE, encoding="utf-8")
