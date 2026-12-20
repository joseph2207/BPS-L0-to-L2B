"""Compare two outDirs: the status of every stack and target, and the files of their L2A and L2B products.

    python3 scripts/compare_runs.py <old outDir> <new outDir>

run_report.json is read from the outDir, else from the newest report/BPS_report_*.zip (a MAAP download).
Products are read from the v<version>/L2A and v<version>/L2B_* folders, or, when there are none (a MAAP
Processing outDir), from the zips in products/. Files are matched by their path from the product folder
on, with the 6-character creation code removed, and compared by sha256. A .tif is compared by its image data
only (the strips or tiles its IFDs point to), because BPS writes the processing time into its tags
(TIFFTAG_DATETIME); a file that is not a readable TIFF is compared whole. Exit 0 when the statuses match and
every .tif is identical; XML annotations are expected to differ (they hold creation times).
"""
import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

CODE = re.compile(r"_[0-9A-Z]{6}(?=[/._]|$)")


def statuses(out):
    if (out / "run_report.json").is_file():
        text = (out / "run_report.json").read_text()
    else:  # a MAAP download: run_report.json is inside the newest report/BPS_report_<time>.zip
        reports = sorted((out / "report").glob("BPS_report_*.zip"))
        if not reports:
            raise FileNotFoundError(f"{out}: no run_report.json, and no report/BPS_report_*.zip to read it from")
        with zipfile.ZipFile(reports[-1]) as zf:
            name = next((n for n in zf.namelist() if n.endswith("/run_report.json")), None)
            if name is None:
                raise FileNotFoundError(f"{reports[-1]}: no run_report.json inside")
            text = zf.read(name).decode()
    r = json.loads(text)
    return ({f"stack {k}": v["status"] for k, v in r.get("stacks", {}).items()}
            | {f"{t.get('kind', 'target')} {t['id']}": t["status"] for t in r.get("targets", [])})


TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {3: "H", 4: "I", 16: "Q"}  # the types of the offsets and byte counts
DATA_TAGS = ((273, 279), (324, 325))  # (offsets, byte counts) of strips, of tiles


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tif_sha(data):
    """sha256 of the image data of a classic TIFF or BigTIFF: the bytes StripOffsets/StripByteCounts or
    TileOffsets/TileByteCounts point to, IFD by IFD. Any other file is hashed whole."""
    try:
        e = {b"II": "<", b"MM": ">"}[data[:2]]
        big = {42: False, 43: True}[struct.unpack(e + "H", data[2:4])[0]]
        off = struct.unpack(e + "Q", data[8:16])[0] if big else struct.unpack(e + "I", data[4:8])[0]
        head, entry, inline, cfmt, ofmt = (8, 20, 8, "Q", "Q") if big else (2, 12, 4, "H", "I")
        h, seen = hashlib.sha256(), set()
        while off and off not in seen:
            seen.add(off)
            n = struct.unpack(e + cfmt, data[off:off + head])[0]
            tags = {}
            for i in range(n):
                at = off + head + i * entry
                tag, typ = struct.unpack(e + "HH", data[at:at + 4])
                count = struct.unpack(e + ("Q" if big else "I"), data[at + 4:at + (12 if big else 8)])[0]
                at += 12 if big else 8
                if typ in TYPE_FMT and tag in sum(DATA_TAGS, ()):
                    if count * TYPE_SIZE[typ] > inline:
                        at = struct.unpack(e + ofmt, data[at:at + inline])[0]
                    tags[tag] = struct.unpack(f"{e}{count}{TYPE_FMT[typ]}", data[at:at + count * TYPE_SIZE[typ]])
            for offs, lens in DATA_TAGS:
                for o, n_ in zip(tags.get(offs, ()), tags.get(lens, ())):
                    h.update(struct.pack("<Q", n_) + data[o:o + n_])
            off = struct.unpack(e + ofmt, data[off + head + n * entry:off + head + n * entry + inline])[0]
        return h.hexdigest()
    except (KeyError, struct.error):
        return sha(data)


def _file_sha(path, data):
    return tif_sha(data) if path.lower().endswith((".tif", ".tiff")) else sha(data)


def _key(path):
    parts = path.split("/")
    i = next((i for i, p in enumerate(parts) if p.startswith("BIO_")), 0)
    return CODE.sub("", "/".join(parts[i:]))


def hashes(out):
    """{path without creation codes: sha256} of the L2A and L2B product files."""
    folders = [d for v in sorted(out.glob("v*")) for d in sorted(v.iterdir()) if d.name == "L2A" or d.name.startswith("L2B_")]
    found = {}
    if folders:
        for f in (f for d in folders for f in sorted(d.rglob("*")) if f.is_file()):
            found[_key(f.relative_to(out).as_posix())] = _file_sha(f.name, f.read_bytes())
    else:
        for z in sorted((out / "products").glob("*.zip")):
            with zipfile.ZipFile(z) as zf:
                for n in zf.namelist():
                    if not n.endswith("/"):
                        found[_key(n)] = _file_sha(n, zf.read(n))
    return found


def compare(a, b):
    a, b = Path(a), Path(b)
    ha, hb = hashes(a), hashes(b)
    names = sorted(set(ha) | set(hb))
    return {"statuses_match": statuses(a) == statuses(b),
            "identical": [n for n in names if ha.get(n) is not None and ha.get(n) == hb.get(n)],
            "different": [n for n in names if ha.get(n) != hb.get(n)]}  # a file on one side only is different


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 1
    try:
        r = compare(*argv)
    except FileNotFoundError as e:
        print(e)
        return 1
    print(f"Statuses match: {r['statuses_match']}")
    print(f"Identical ({len(r['identical'])}):", *r["identical"], sep="\n  ")
    print(f"Different ({len(r['different'])}):", *r["different"], sep="\n  ")
    return 0 if r["statuses_match"] and not any(f.endswith(".tif") for f in r["different"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
