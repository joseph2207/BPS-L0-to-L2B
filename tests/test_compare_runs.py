import importlib.util
import json
import zipfile

_s = importlib.util.spec_from_file_location("compare_runs", "scripts/compare_runs.py")
cr = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cr)
compare, main = cr.compare, cr.main


def outdir(root, tif, xml, code="AAAAAA", status="done", zipped=False):
    """A finished FH run: one L2A product and one L2B product, named with the given creation code."""
    (root / "products").mkdir(parents=True)
    (root / "run_report.json").write_text(json.dumps(
        {"stacks": {"S1": {"status": "done"}}, "targets": [{"id": "S04W049", "status": status}]}))
    for sub, name in (("v4.5.0/L2A/S1", f"BIO_FP_GN__L2A_X_{code}"), ("v4.5.0/L2B_FH/S04W049", f"BIO_FP_FH__L2B_X_{code}")):
        files = {f"measurement/{name}_fh.tif": tif, f"annotation/{name}.xml": xml.encode()}
        for rel, data in files.items():
            if zipped:
                if "L2B" in name:
                    with zipfile.ZipFile(root / "products" / f"{name}.zip", "a") as z:
                        z.writestr(f"{name}/{rel}", data)
            else:
                p = root / sub / name / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
    return root


def test_same_rasters_pass_even_with_new_annotations(tmp_path):
    a = outdir(tmp_path / "a", tif=b"1", xml="t1")
    b = outdir(tmp_path / "b", tif=b"1", xml="t2", code="BBBBBB")
    r = compare(a, b)
    assert r["statuses_match"] and r["different"] and all(f.endswith(".xml") for f in r["different"])
    assert any(f.endswith(".tif") for f in r["identical"]) and main([str(a), str(b)]) == 0


def test_a_different_raster_fails(tmp_path):
    a, b = outdir(tmp_path / "a", tif=b"1", xml="t"), outdir(tmp_path / "b", tif=b"2", xml="t")
    assert main([str(a), str(b)]) == 1


def test_other_status_fails(tmp_path):
    a, b = outdir(tmp_path / "a", tif=b"1", xml="t"), outdir(tmp_path / "b", tif=b"1", xml="t", status="failed")
    assert not compare(a, b)["statuses_match"] and main([str(a), str(b)]) == 1


def test_zips_in_products_are_read(tmp_path):
    a = outdir(tmp_path / "a", tif=b"1", xml="t", zipped=True)
    b = outdir(tmp_path / "b", tif=b"1", xml="t", code="BBBBBB", zipped=True)
    r = compare(a, b)
    assert r["identical"] and not r["different"] and main([str(a), str(b)]) == 0


def test_a_file_missing_on_one_side_is_different(tmp_path):
    a, b = outdir(tmp_path / "a", tif=b"1", xml="t"), outdir(tmp_path / "b", tif=b"1", xml="t")
    next(b.rglob("*.tif")).unlink()
    assert main([str(a), str(b)]) == 1
