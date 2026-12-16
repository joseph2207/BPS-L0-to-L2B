"""Render JobOrder XML from templates and check it with the BPS parsers."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

KINDS = ("L2A", "FH", "FD", "AGB")
_COMMON = {"VERSION", "CPU_CORES", "RAM_MB", "OUTPUT_DIR", "BASELINE"}
PLACEHOLDERS: dict[str, set[str]] = {
    "L2A": _COMMON | {"PATH_FNF", "TYPE_STA1S", "LIST_OF_STA_FILES",
                      "PATH_AUX_PP2_2A", "PREVIOUS_FD_INPUT"},
    "FH": _COMMON | {"TILE_ID", "LIST_OF_L2A_FILES", "PATH_AUX_PP2_FH"},
    "FD": _COMMON | {"TILE_ID", "LIST_OF_L2A_FILES", "PATH_AUX_PP2_FD"},
    "AGB": _COMMON | {"CENTRAL_TILE_ID", "PATH_LCM", "PATH_CAL_AB",
                      "LIST_OF_L2A_GN_FILES", "PATH_AUX_PP2_AB"},
}
RAW = {"PREVIOUS_FD_INPUT"}  # already-built XML from fd_input_block; not escaped
_TEMPLATES = Path(__file__).parent / "templates"
_FILES = {"L2A": "l2a.xml", "FH": "l2b_fh.xml", "FD": "l2b_fd.xml", "AGB": "l2b_agb.xml"}
PARSERS = {
    "L2A": "bps.l2a_processor.core.parsing:parse_l2a_job_order",
    "FH": "bps.l2b_fh_processor.core.parsing:parse_l2b_job_order",
    "FD": "bps.l2b_fd_processor.core.parsing:parse_l2b_job_order",
    "AGB": "bps.l2b_agb_processor.core.parsing:parse_l2b_job_order",
}
_SNIPPET = ("import sys, importlib\n"
            "m, f = sys.argv[1].split(':')\n"
            "getattr(importlib.import_module(m), f)(sys.stdin.read())\n")


def fd_input_block(path: str | None) -> str:
    if path is None:
        return ""
    return ("<Input><Input_ID>FP_FD__L2A</Input_ID><Alternative_ID>0001</Alternative_ID>"
            "<List_of_Selected_Inputs><Selected_Input><File_Type>FP_FD__L2A</File_Type>"
            f"<List_of_File_Names><File_Name>{escape(path)}</File_Name></List_of_File_Names>"
            "</Selected_Input></List_of_Selected_Inputs></Input>")


def _text(key: str, v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "\n".join(f"<File_Name>{escape(p)}</File_Name>" for p in v)
    return v if key in RAW else escape(v)


def render(kind: str, values: dict) -> str:
    missing = PLACEHOLDERS[kind] - values.keys()
    if missing:
        raise ValueError(f"Missing JobOrder values: {', '.join(sorted(missing))}")
    xml = (_TEMPLATES / _FILES[kind]).read_text(encoding="utf-8")
    xml = re.sub(r"{{(\w+)}}", lambda m: _text(m[1], values[m[1]]), xml)
    if "{{" in xml:
        raise ValueError("Unfilled placeholder left in JobOrder")
    try:
        ElementTree.fromstring(xml)
    except ElementTree.ParseError as e:
        raise ValueError(f"JobOrder is not valid XML: {e}") from None
    return xml


def bps_parse(python: Path, kind: str, xml: str) -> str | None:
    r = subprocess.run([str(python), "-I", "-c", _SNIPPET, PARSERS[kind]],
                       input=xml, capture_output=True, text=True)
    if r.returncode == 0:
        return None
    lines = r.stderr.strip().splitlines()
    return lines[-1] if lines else f"exit {r.returncode}"
