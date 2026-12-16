"""Version manifest written at build time and read at run time."""
from __future__ import annotations

import json
import os
from pathlib import Path

PROCESSORS = {"L2A": "bps_l2a_processor", "FH": "bps_l2b_fh_processor",
              "FD": "bps_l2b_fd_processor", "AGB": "bps_l2b_agb_processor"}


def tag_for(version: str) -> str:
    """4.4.5 -> 04.45 (vM.m.p -> 0M.mp)."""
    major, minor, patch = version.split(".")
    return f"0{major}.{minor}{patch}"


def load_manifest(path: Path | None = None) -> dict:
    path = Path(path or os.environ.get("BPSRUN_MANIFEST") or "/opt/bps/versions.json")
    return json.loads(path.read_text(encoding="utf-8"))
