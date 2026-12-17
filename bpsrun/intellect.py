"""Results for ESA MAAP Processing (Insula Intellect).

Intellect saves only the folders in outDir named after an output ID, so the run's results are
copied into outDir/products (one zip per L2B product) and outDir/report (report, plan and logs).
"""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

REPORT_FILES = ("run_report.json", "plan.json", "run.log")


def _done_products(out_dir: Path) -> list[Path]:
    try:
        rep = json.loads((out_dir / "run_report.json").read_text())
    except (OSError, ValueError):
        return []
    return [Path(p["path"] if isinstance(p, dict) else p)
            for t in rep.get("targets", []) if t.get("status") == "done"
            for p in t.get("products", [])]


def _zip_folder(folder: Path, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".part")
    try:  # stored, not compressed: the rasters are compressed already
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for f in sorted(p for p in folder.rglob("*") if p.is_file()):
                z.write(f, f"{folder.name}/{f.relative_to(folder).as_posix()}")
    except BaseException:
        tmp.unlink(missing_ok=True)  # never leave a broken zip where Intellect would save it
        raise
    tmp.replace(dest)


def export_outputs(out_dir: Path) -> int:
    """Copy the report and logs to out_dir/report and zip each L2B product of a done tile
    into out_dir/products. Returns the number of product zips written."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        return 0
    report, products = out_dir / "report", out_dir / "products"
    report.mkdir(exist_ok=True)
    products.mkdir(exist_ok=True)
    for f in [out_dir / n for n in REPORT_FILES] + sorted(out_dir.glob("v*/logs/*.log")):
        if f.is_file():
            shutil.copy2(f, report / f.name)
    n = 0
    for prod in _done_products(out_dir):
        if prod.is_dir():  # one file per product: a product is a folder tree
            _zip_folder(prod, products / f"{prod.name}.zip")
            n += 1
    return n
