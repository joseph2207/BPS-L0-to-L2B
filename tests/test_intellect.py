import json
import zipfile

from bpsrun.intellect import export_outputs


def fake_run(tmp_path):
    """An outDir as a finished run leaves it: one done tile, one failed tile, logs, and the
    inputs file (with the token) next to it in the work folder."""
    work = tmp_path / "workDir"
    out = work / "outDir"
    vd = out / "v4.4.5"
    good = vd / "L2B_FH" / "N05W061" / "BIO_FP_FH__L2B_GOOD"
    (good / "sub").mkdir(parents=True)
    (good / "a.tif").write_bytes(b"tif" * 100)
    (good / "sub" / "b.xml").write_text("<x/>")
    bad = vd / "L2B_FH" / "N05W062" / "BIO_FP_FH__L2B_BAD"
    bad.mkdir(parents=True)
    (bad / "c.tif").write_bytes(b"partial")
    (vd / "logs").mkdir()
    (vd / "logs" / "L2A_S1.log").write_text("bps log")
    rep = {"targets": [
        {"id": "N05W061", "kind": "FH", "status": "done", "products": [str(good)], "message": ""},
        {"id": "N05W062", "kind": "FH", "status": "failed", "products": [str(bad)], "message": "x"}]}
    (out / "run_report.json").write_text(json.dumps(rep))
    (out / "plan.json").write_text("{}")
    (out / "run.log").write_text("log")
    (work / "WPS-INPUT.properties").write_text("token=SECRET123\n")
    return out, good


def test_export_zips_done_products_only(tmp_path):
    out, good = fake_run(tmp_path)
    assert export_outputs(out) == 1
    assert [p.name for p in (out / "products").iterdir()] == ["BIO_FP_FH__L2B_GOOD.zip"]
    with zipfile.ZipFile(out / "products" / "BIO_FP_FH__L2B_GOOD.zip") as z:
        assert sorted(z.namelist()) == ["BIO_FP_FH__L2B_GOOD/a.tif", "BIO_FP_FH__L2B_GOOD/sub/b.xml"]
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
        assert z.read("BIO_FP_FH__L2B_GOOD/a.tif") == b"tif" * 100


def test_export_report_files_flat(tmp_path):
    out, _ = fake_run(tmp_path)
    export_outputs(out)
    assert sorted(p.name for p in (out / "report").iterdir()) == [
        "L2A_S1.log", "plan.json", "run.log", "run_report.json"]


def test_export_never_copies_token(tmp_path):
    out, _ = fake_run(tmp_path)
    export_outputs(out)
    exported = [p for d in ("products", "report") for p in (out / d).rglob("*") if p.is_file()]
    assert exported and not [p for p in exported if p.suffix == ".properties"]
    for p in exported:
        assert b"SECRET123" not in p.read_bytes()
        if p.suffix == ".zip":
            with zipfile.ZipFile(p) as z:
                assert all(b"SECRET123" not in z.read(n) for n in z.namelist())


def test_export_twice_replaces(tmp_path):
    out, _ = fake_run(tmp_path)
    export_outputs(out)
    assert export_outputs(out) == 1
    zips = list((out / "products").iterdir())
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as z:
        assert z.testzip() is None and len(z.namelist()) == 2


def test_export_product_dicts_and_missing_folders(tmp_path):
    out, good = fake_run(tmp_path)
    rep = {"targets": [{"status": "done", "products": [{"path": str(good)},
                                                       str(good.parent / "BIO_FP_FH__L2B_GONE")]}]}
    (out / "run_report.json").write_text(json.dumps(rep))
    assert export_outputs(out) == 1


def test_export_without_report_still_copies_log(tmp_path):
    out = tmp_path / "outDir"
    out.mkdir()
    (out / "run.log").write_text("Docker has only 8.0 GB of memory")
    assert export_outputs(out) == 0
    assert [p.name for p in (out / "report").iterdir()] == ["run.log"]
    assert (out / "products").is_dir() and not list((out / "products").iterdir())


def test_export_missing_out_dir(tmp_path):
    assert export_outputs(tmp_path / "nope") == 0
    assert not (tmp_path / "nope").exists()
