"""Version manifest written at build time and read at run time."""
from __future__ import annotations

import json
import os
from pathlib import Path

PROCESSORS = {"L2A": "bps_l2a_processor", "FH": "bps_l2b_fh_processor",
              "FD": "bps_l2b_fd_processor", "AGB": "bps_l2b_agb_processor",
              "L1F": "bps_l1_framing_processor", "L1": "bps_l1_processor",
              "STA": "bps_stack_processor"}
FRAMING_LIBS = Path("lib") / "bps-l1-framing-processor-libs"


def tag_for(version: str) -> str:
    """4.4.5 -> 04.45 (vM.m.p -> 0M.mp)."""
    major, minor, patch = version.split(".")
    return f"0{major}.{minor}{patch}"


def load_manifest(path: Path | None = None) -> dict:
    path = Path(path or os.environ.get("BPSRUN_MANIFEST") or "/opt/bps/versions.json")
    return json.loads(path.read_text(encoding="utf-8"))


def bps_env(prefix: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for a process of the BPS env at prefix: what `conda activate` would set.
    Without PROJ_DATA, PROJ cannot open its database and BPS writes no GeoTIFF.
    base is the environment it extends (default: os.environ); the names it sets do not depend on it."""
    p = Path(prefix)
    base = os.environ if base is None else base
    ld = os.pathsep.join([str(p / FRAMING_LIBS)] + ([base["LD_LIBRARY_PATH"]] if base.get("LD_LIBRARY_PATH") else []))
    return {**base, "LD_LIBRARY_PATH": ld, "CONDA_PREFIX": str(p),
            "PATH": os.pathsep.join([str(p / "bin"), base.get("PATH", "")]),
            "PROJ_DATA": str(p / "share" / "proj"), "PROJ_NETWORK": "OFF",
            "GDAL_DATA": str(p / "share" / "gdal"), "GDAL_DRIVER_PATH": str(p / "lib" / "gdalplugins"),
            "GEOTIFF_CSV": str(p / "share" / "epsg_csv"), "CPL_ZIP_ENCODING": "UTF-8"}
