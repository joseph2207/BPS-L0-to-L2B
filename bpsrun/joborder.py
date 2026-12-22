"""Render JobOrder XML from templates and check it with the BPS parsers."""
from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

KINDS = ("L2A", "FH", "FD", "AGB", "L1F", "L1", "STA")
_COMMON = {"VERSION", "CPU_CORES", "RAM_MB", "OUTPUT_DIR", "BASELINE"}
PLACEHOLDERS: dict[str, set[str]] = {
    "L2A": _COMMON | {"PATH_FNF", "TYPE_STA1S", "LIST_OF_STA_FILES",
                      "PATH_AUX_PP2_2A", "PREVIOUS_FD_INPUT"},
    "FH": _COMMON | {"TILE_ID", "LIST_OF_L2A_FILES", "PATH_AUX_PP2_FH"},
    "FD": _COMMON | {"TILE_ID", "LIST_OF_L2A_FILES", "PATH_AUX_PP2_FD"},
    "AGB": _COMMON | {"CENTRAL_TILE_ID", "PATH_LCM", "PATH_CAL_AB",
                      "LIST_OF_L2A_GN_FILES", "PATH_AUX_PP2_AB"},
    "L1F": _COMMON | {"START_TIME", "STOP_TIME", "TYPE_RAW0S", "PATH_RAW0S", "TYPE_RAW0M",
                      "PATH_RAW0M", "PATH_AUX_ORB"},
    "L1": _COMMON | {"START_TIME", "STOP_TIME", "FRAME_ID", "FRAME_STATUS", "CFG_FILES",
                     "TYPE_RAW0S", "PATH_RAW0S", "TYPE_RAW0M", "PATH_RAW0M", "PATH_AUX_ORB",
                     "PATH_AUX_ATT", "AUX_TEC_INPUT", "PATH_AUX_INS", "PATH_AUX_PP1",
                     "TYPE_SCS__1S", "TYPE_SCS__1M", "TYPE_DGM__1S"},
    "STA": _COMMON | {"DISK_MB", "MISSION_PHASE", "SWATH", "PATH_FNF", "TYPE_SCS1S", "LIST_OF_SCS_FILES",
                      "PATH_AUX_PPS", "TYPE_STA__1S", "TYPE_STA__1M"},
}
RAW = {"PREVIOUS_FD_INPUT", "CFG_FILES", "AUX_TEC_INPUT"}  # already-built XML (blocks below); not escaped
_TEMPLATES = Path(__file__).parent / "templates"
_FILES = {"L2A": "l2a.xml", "FH": "l2b_fh.xml", "FD": "l2b_fd.xml", "AGB": "l2b_agb.xml",
          "L1F": "l1f.xml", "L1": "l1.xml", "STA": "sta.xml"}
PARSERS = {
    "L2A": "bps.l2a_processor.core.parsing:parse_l2a_job_order",
    "FH": "bps.l2b_fh_processor.core.parsing:parse_l2b_job_order",
    "FD": "bps.l2b_fd_processor.core.parsing:parse_l2b_job_order",
    "AGB": "bps.l2b_agb_processor.core.parsing:parse_l2b_job_order",
    "L1F": "bps.l1_framing_processor.core.parsing:parse_l1_job_order",
    "L1": "bps.l1_processor.core.parsing:parse_l1_job_order",
    "STA": "bps.stack_processor.interface.external.parsing:parse_stack_job_order",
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


def cfg_files_block(paths: dict[str, str | None]) -> str:
    """One <Cfg_File> per config file that has a path (None = this run does not need it)."""
    return "".join(f"<Cfg_File><Cfg_ID>{escape(i)}</Cfg_ID><Cfg_File_Name>{escape(p)}</Cfg_File_Name></Cfg_File>"
                   for i, p in paths.items() if p is not None)


def aux_tec_block(paths: list[str]) -> str:
    if not paths:
        return ""
    return ("<Input><Input_ID>AUX_TEC___</Input_ID><Alternative_ID>0001</Alternative_ID>"
            "<List_of_Selected_Inputs><Selected_Input><File_Type>AUX_TEC___</File_Type>"
            "<List_of_File_Names>" + "".join(f"<File_Name>{escape(p)}</File_Name>" for p in paths)
            + "</List_of_File_Names></Selected_Input></List_of_Selected_Inputs></Input>")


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


_STA = [f"/in/BIO_S1_STA__1S_20170101T0603{i}7_20170101T060332_I_G03_M03_C03_T000_F003_05_D4XNNT"
        for i in range(3)]


_RAW0S = "/in/BIO_S3_RAW__0S_20261027T235642_20261027T235836_T_G01_M05_C01_T030_F004_01_DZZH7V"
_RAW0M = "/in/BIO_S3_RAW__0M_20261027T235642_20261028T000156_T_G01_M05_C01_T030_F____01_E005BJ"
_ORB = "/in/BIO_AUX_ORB____20261027T235627_20261028T000156_01_E005HC"


def sample_values(kind: str, tag: str = "04.45", fd: str | None = None) -> dict:
    """Realistic values for every placeholder of `kind`; used by tests and buildcheck."""
    v = {k: f"/res/{k}" for k in PLACEHOLDERS[kind]}
    v.update(VERSION=tag, CPU_CORES="4", RAM_MB="30720", BASELINE="02",
             OUTPUT_DIR="/out", TILE_ID="N05W061", CENTRAL_TILE_ID="N05W061")
    for k in ("LIST_OF_STA_FILES", "LIST_OF_L2A_FILES", "LIST_OF_L2A_GN_FILES"):
        if k in v:
            v[k] = _STA
    if kind == "L2A":
        v.update(TYPE_STA1S="S1_STA__1S", PREVIOUS_FD_INPUT=fd_input_block(fd))
    if kind in ("L1F", "L1"):
        v.update(START_TIME="2026-10-27T23:56:42.000000", STOP_TIME="2026-10-27T23:58:36.000000",
                 PATH_RAW0S=_RAW0S, PATH_RAW0M=_RAW0M, PATH_AUX_ORB=_ORB,
                 TYPE_RAW0S="S3_RAW__0S", TYPE_RAW0M="S3_RAW__0M")
    if kind == "L1":
        v.update(FRAME_ID="016", FRAME_STATUS="NOMINAL",
                 CFG_FILES=cfg_files_block({k: f"/res/{k.lower()}" for k in ("DEM", "GMF", "IRI")}),
                 AUX_TEC_INPUT=aux_tec_block(["/in/BIO_AUX_TEC____T1", "/in/BIO_AUX_TEC____T2"]),
                 TYPE_SCS__1S="S3_SCS__1S", TYPE_SCS__1M="S3_SCS__1M", TYPE_DGM__1S="S3_DGM__1S")
    if kind == "STA":
        scs = []
        for c in (1, 2, 3):
            start = datetime(2026, 9, 15, 22, 13, 22) + timedelta(days=3 * (c - 1))
            scs.append(f"/in/BIO_S1_SCS__1S_{start:%Y%m%dT%H%M%S}_{start + timedelta(seconds=20):%Y%m%dT%H%M%S}"
                       f"_T_G01_M05_C0{c}_T029_F001_01_E2RNT{c}")
        v.update(LIST_OF_SCS_FILES=scs, DISK_MB="56320", MISSION_PHASE="TOMOGRAPHIC", SWATH="S1",
                 TYPE_SCS1S="S1_SCS__1S", TYPE_STA__1S="S1_STA__1S", TYPE_STA__1M="S1_STA__1M",
                 PATH_FNF="/in/fnf", PATH_AUX_PPS="/in/BIO_AUX_PPS")
    return v
