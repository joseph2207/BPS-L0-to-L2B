"""Results for ESA MAAP Processing (Insula Intellect).

Intellect saves only the folders in outDir named after an output ID, so the run's results are
zipped into outDir/products (one zip per L2B product; the files of tiff_only as they are) and
outDir/report (one zip with the report, the plan and all the logs).
"""
from __future__ import annotations

import json
import shutil
import time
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


def _zip(entries, dest: Path, method: int) -> None:
    tmp = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", method) as z:
            for f, name in entries:
                z.write(f, name)
    except BaseException:
        tmp.unlink(missing_ok=True)  # never leave a broken zip where Intellect would save it
        raise
    tmp.replace(dest)


def _zip_folder(folder: Path, dest: Path) -> None:
    # stored, not compressed: the rasters are compressed already
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    _zip(((f, f"{folder.name}/{f.relative_to(folder).as_posix()}") for f in files), dest, zipfile.ZIP_STORED)


def export_product(product: Path, out_dir: Path) -> Path:
    """Zip one final product into out_dir/products/<name>.zip, then delete its folder."""
    products = Path(out_dir) / "products"
    products.mkdir(parents=True, exist_ok=True)
    dest = products / f"{product.name}.zip"
    _zip_folder(product, dest)
    shutil.rmtree(product)
    return dest


def export_report(out_dir: Path) -> Path | None:
    """Zip run_report.json, plan.json, run.log, the BPS logs and the JobOrders into
    out_dir/report/BPS_report_<UTC time>.zip, the only file there. None if there is nothing to save."""
    out_dir = Path(out_dir)
    files = [f for f in [out_dir / n for n in REPORT_FILES] + sorted(out_dir.glob("v*/logs/*.log"))
             + sorted(out_dir.glob("v*/joborders/*.xml")) if f.is_file()]
    report = out_dir / "report"
    report.mkdir(exist_ok=True)
    for old in report.iterdir():  # an earlier export of the same outDir
        old.unlink()
    if not files:
        return None
    stem = time.strftime("BPS_report_%Y%m%dT%H%M%SZ", time.gmtime())
    dest = report / f"{stem}.zip"
    _zip(((f, f"{stem}/{f.relative_to(out_dir).as_posix()}") for f in files), dest, zipfile.ZIP_DEFLATED)
    return dest


def export_outputs(out_dir: Path) -> tuple[int, Path | None]:
    """Zip each L2B product of a done tile into out_dir/products, move the files of tiff_only there, then zip
    the report into out_dir/report. Returns the number of files in products and the report zip (None if
    nothing to save)."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        return 0, None
    products = out_dir / "products"
    products.mkdir(exist_ok=True)
    for prod in _done_products(out_dir):
        if prod.is_dir():  # one file per product: a product is a folder tree
            dest = products / f"{prod.name}.zip"
            if not dest.exists():  # a zip there is whole (see _zip), its folder may be half deleted
                _zip_folder(prod, dest)
        elif prod.is_file():
            shutil.move(prod, products / prod.name)
    n = len(list(products.iterdir()))  # includes products exported one by one during the run
    return n, export_report(out_dir)
