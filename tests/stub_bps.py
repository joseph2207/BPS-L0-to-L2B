"""Stand-in for a BPS processor, run with a BPS env python:
    stub_bps.py KIND [--working-dir D] JOBORDER
Checks the JobOrder with the real BPS parser, then writes placeholder BPS-named products.
Env: STUB_EXIT=<code>, STUB_FAIL=<text> (exit 128 if the JobOrder contains it),
STUB_NO_OUTPUT=1, STUB_COUNT=<file> (one line appended per call),
STUB_OMIT=<type>[:<text>] (leave out that L2A product, only where the JobOrder contains <text>).
L1F and L1 (framing: STUB_DESCENDING, STUB_MERGED_FIRST, STUB_EOF_DUP, STUB_NO_FRAMES; L1: STUB_FOOTPRINT,
STUB_FAR_FRAMES=<ids>, STUB_NO_SCS, STUB_WGS84) write frame files and SCS/DGM products.
STA (STUB_NO_FNF=1: BPS's missing-FNF warning; STUB_STA_SHORT=1: no last STA__1S) writes one STA__1S per SCS__1S
input and one STA__1M.
L2A names end in a per-run creation field, as BPS's do, so a rerun gives new names."""
import importlib
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bpsrun.joborder import PARSERS  # noqa: E402  (stdlib-only module)


def tile(lat, lon):
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"


def names(kind, root, bl):
    if kind == "L2A":
        sta = next(e.text.strip() for e in root.iter("File_Name") if "_STA__1S_" in e.text)
        p = Path(sta).name.split("_STA__1S_")[1].split("_")  # start stop phase G M C T F ...
        mid = f"{'_'.join(p[:5])}_C___{'_'.join(p[6:8])}_{bl}_{time.time_ns():X}"
        types = ["FH", "GN"] + (["FD"] if p[2] == "I" else [])
        return [f"BIO_FP_{t}__L2A_{mid}" for t in types]
    t = root.find(".//Proc_Parameter/Value").text.strip()
    if kind in ("FH", "FD"):
        return [f"BIO_FP_{kind}__L2B_I_G01_T{t}_B001_{bl}_D00001"]
    lat = int(t[1:3]) * (1 if t[0] == "N" else -1)
    lon = int(t[4:7]) * (1 if t[3] == "E" else -1)
    return [f"BIO_FP_AGB_L2B_I_G01_T{tile(lat + a, lon + b)}_B001_{bl}_D00001"
            for a in (-1, 0, 1) for b in (-1, 0, 1)]


_EOF = """<?xml version="1.0" encoding="UTF-8"?>
<Earth_Explorer_File xmlns="http://eop-cfi.esa.int/CFI" schemaVersion="1.0">
  <Earth_Explorer_Header><Fixed_Header><File_Type>CPF_L1VFRA</File_Type></Fixed_Header></Earth_Explorer_Header>
  <Data_Block>
    <frame_id>{frame:03d}</frame_id>
    <frame_start_time>UTC={start}</frame_start_time>
    <frame_stop_time>UTC={stop}</frame_stop_time>
    <frame_status>{status}</frame_status>
    <ops_angle_start unit="deg">{ops}</ops_angle_start>
  </Data_Block>
</Earth_Explorer_File>
"""
_FMT = "%Y-%m-%dT%H:%M:%S.%f"
_FOOTPRINT = "9.10 -79.70 9.10 -79.60 9.20 -79.60 9.20 -79.70"


def b36(n):
    s = ""
    while n:
        n, r = divmod(n, 36)
        s = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[r] + s
    return s


def frame_files(root, out):
    """L1F: one frame file per 19 s of the TOI, as BPS's framing writes them."""
    toi = [datetime.strptime(root.find(f".//TOI/{t}").text.strip(), _FMT) for t in ("Start", "Stop")]
    l0 = int(next(e.text for e in root.iter("File_Name") if "_RAW__0S_" in e.text).split("_")[-3][1:])
    env = os.environ
    out.mkdir(parents=True, exist_ok=True)
    for k in range(0 if env.get("STUB_NO_FRAMES") else max(1, round(((toi[1] - toi[0]).total_seconds() - 22) / 19))):
        a = toi[0] + timedelta(seconds=11 + 19 * k)
        b = a + timedelta(seconds=21)
        text = _EOF.format(frame=5 * l0 - 4 + k, start=a.strftime(_FMT), stop=b.strftime(_FMT), ops=170.0 if env.get("STUB_DESCENDING") else 10.0,
                           status="MERGED" if k == 0 and env.get("STUB_MERGED_FIRST") else "NOMINAL")
        stem = f"BIO_TEST_CPF_L1VFRA_{a:%Y%m%dT%H%M%S}_{b:%Y%m%dT%H%M%S}_01_E{k + 1:05d}"
        for i in range(2 if env.get("STUB_EOF_DUP") else 1):
            (out / f"{stem}{'_DUP' if i else ''}.EOF").write_text(text)


def l1_products(root, out, bl):
    """L1: SCS__1S (with a footprint annotation), SCS__1M and DGM__1S."""
    swath, _, tail = next(e.text for e in root.iter("File_Name") if "_RAW__0S_" in e.text).rpartition("/")[2].partition("_RAW__0S_")
    swath = swath.split("_")[1]
    phase, g, m, c, t = tail.split("_")[2:7]
    frame = root.find(".//Proc_Parameter/Value").text.strip()
    toi = [datetime.strptime(root.find(f".//TOI/{x}").text.strip(), _FMT).strftime("%Y%m%dT%H%M%S") for x in ("Start", "Stop")]
    fp = os.environ.get("STUB_FOOTPRINT", _FOOTPRINT)
    if int(frame) in [int(x) for x in os.environ.get("STUB_FAR_FRAMES", "").split(",") if x]:
        v = fp.split()
        fp = " ".join(str(float(x) + 10 * (i % 2 == 0)) for i, x in enumerate(v))
    for typ in ("SCS__1S", "SCS__1M", "DGM__1S"):
        if typ == "SCS__1S" and os.environ.get("STUB_NO_SCS") == "1":
            continue
        name = f"BIO_{swath}_{typ}_{toi[0]}_{toi[1]}_{phase}_{g}_{m}_{c}_{t}_F{int(frame):03d}_{bl}_{b36(time.time_ns())[-6:]}"
        (out / name).mkdir(parents=True, exist_ok=True)
        (out / name / "data.txt").write_text(typ)
        if typ == "SCS__1S":
            (out / name / "annotation").mkdir()
            (out / name / "annotation" / f"{name.lower()}_annot.xml").write_text(
                f"<main><sarImage><footprint>{fp}</footprint></sarImage></main>")


def sta_products(root, out):
    """STA: one STA__1S per SCS__1S input and one STA__1M, named after the inputs."""
    if os.environ.get("STUB_NO_FNF") == "1":
        error(f"Could not retrieve any FNF mask from {root.findtext('.//Cfg_File_Name')}", "W")
    stems = [Path(e.text.strip()).name.replace("_SCS__1S_", "_STA__1S_").rsplit("_", 1)[0]
             for e in root.iter("File_Name") if "_SCS__1S_" in e.text]
    mask = stems[0].replace("_STA__1S_", "_STA__1M_")
    if os.environ.get("STUB_STA_SHORT") == "1":
        stems = stems[:-1]
    for stem in stems + [mask]:
        name = f"{stem}_{b36(time.time_ns())[-6:]}"
        (out / name).mkdir(parents=True, exist_ok=True)
        (out / name / "data.txt").write_text("STA")


def error(msg, level="E"):
    """An error line (or, with level W, a warning) as BPS's logger writes it."""
    print(f"2026-01-01T00:00:00.000000 stub {sys.argv[1]} 00.00 {sys.argv[1]} [0000000001]: [{level}] {msg}",
          file=sys.stderr)


def main(argv):
    kind = argv[1]
    if "--version" in argv:
        print(f"stub {kind}")
        return 0
    if os.environ.get("STUB_COUNT"):
        with open(os.environ["STUB_COUNT"], "a") as f:
            f.write(kind + "\n")
    xml = Path(argv[-1]).read_text(encoding="utf-8")
    if os.environ.get("STUB_EXIT"):
        return int(os.environ["STUB_EXIT"])
    if os.environ.get("STUB_FAIL") and os.environ["STUB_FAIL"] in xml:
        error("stub: failing on request")
        return 128
    mod, fn = PARSERS[kind].split(":")
    try:
        getattr(importlib.import_module(mod), fn)(xml)
    except Exception as e:
        error(f"stub: JobOrder rejected: {e}")
        return 128
    print(f"stub {kind}: JobOrder accepted")
    if os.environ.get("STUB_NO_OUTPUT") == "1":
        return 0
    root = ElementTree.fromstring(xml)
    out = Path(root.find(".//File_Dir").text.strip())
    if kind == "STA":
        sta_products(root, out)
        return 0
    if kind == "L1F":
        frame_files(root, out)
        return 0
    if kind == "L1":
        if os.environ.get("STUB_WGS84") == "1":
            print("Height model set to 'WGS84'")
        l1_products(root, out, root.find(".//Baseline").text.strip())
        return 0
    omit, _, where = os.environ.get("STUB_OMIT", "").partition(":")
    for n in names(kind, root, root.find(".//Baseline").text.strip()):
        if omit and omit in n and where in xml:
            continue
        (out / n).mkdir(parents=True, exist_ok=True)
        (out / n / "data.txt").write_text(kind)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
