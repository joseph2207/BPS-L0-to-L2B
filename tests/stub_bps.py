"""Stand-in for a BPS processor, run with a BPS env python:
    stub_bps.py KIND [--working-dir D] JOBORDER
Checks the JobOrder with the real BPS parser, then writes placeholder BPS-named products.
Env: STUB_EXIT=<code>, STUB_FAIL=<text> (exit 128 if the JobOrder contains it),
STUB_NO_OUTPUT=1, STUB_COUNT=<file> (one line appended per call),
STUB_OMIT=<type>[:<text>] (leave out that L2A product, only where the JobOrder contains <text>).
L2A names end in a per-run creation field, as BPS's do, so a rerun gives new names."""
import importlib
import os
import sys
import time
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


def error(msg):
    """An error line as BPS's logger writes it."""
    print(f"2026-01-01T00:00:00.000000 stub {sys.argv[1]} 00.00 {sys.argv[1]} [0000000001]: [E] {msg}",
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
    omit, _, where = os.environ.get("STUB_OMIT", "").partition(":")
    for n in names(kind, root, root.find(".//Baseline").text.strip()):
        if omit and omit in n and where in xml:
            continue
        (out / n).mkdir(parents=True, exist_ok=True)
        (out / n / "data.txt").write_text(kind)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
