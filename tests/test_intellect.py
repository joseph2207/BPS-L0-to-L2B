import errno
import json
import re
import zipfile

import pytest

from bpsrun import intellect
from bpsrun.intellect import export_outputs, export_product

REPORT_ZIP = re.compile(r"BPS_report_\d{8}T\d{6}Z\.zip")


def report_zip(out):
    """The report zip, checked to be the only file in out/report."""
    files = list((out / "report").iterdir())
    assert len(files) == 1 and REPORT_ZIP.fullmatch(files[0].name), files
    return files[0]


def report_text(out, name="run.log"):
    z = report_zip(out)
    with zipfile.ZipFile(z) as zf:
        return zf.read(f"{z.stem}/{name}").decode()


def all_bytes(folder):
    """Every file under folder, and every member of each zip in it."""
    for p in folder.rglob("*"):
        if p.is_file():
            yield p.read_bytes()
            if p.suffix == ".zip":
                with zipfile.ZipFile(p) as z:
                    yield from (z.read(n) for n in z.namelist())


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
    assert export_outputs(out)[0] == 1
    assert [p.name for p in (out / "products").iterdir()] == ["BIO_FP_FH__L2B_GOOD.zip"]
    with zipfile.ZipFile(out / "products" / "BIO_FP_FH__L2B_GOOD.zip") as z:
        assert sorted(z.namelist()) == ["BIO_FP_FH__L2B_GOOD/a.tif", "BIO_FP_FH__L2B_GOOD/sub/b.xml"]
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
        assert z.read("BIO_FP_FH__L2B_GOOD/a.tif") == b"tif" * 100


def test_export_report_is_one_zip(tmp_path):
    out, _ = fake_run(tmp_path)
    _, rep = export_outputs(out)
    assert rep == report_zip(out)
    with zipfile.ZipFile(rep) as z:
        assert sorted(z.namelist()) == [f"{rep.stem}/{n}" for n in (
            "plan.json", "run.log", "run_report.json", "v4.4.5/logs/L2A_S1.log")]
        assert all(i.compress_type == zipfile.ZIP_DEFLATED for i in z.infolist())
        assert z.read(f"{rep.stem}/v4.4.5/logs/L2A_S1.log") == b"bps log"
    assert report_text(out) == "log"


def test_export_never_copies_token(tmp_path):
    out, _ = fake_run(tmp_path)
    export_outputs(out)
    exported = list(all_bytes(out / "products")) + list(all_bytes(out / "report"))
    assert len(exported) == 8  # 2 zips with 2 and 4 files
    assert not any(b"SECRET123" in b for b in exported)


def test_export_twice_replaces(tmp_path):
    out, _ = fake_run(tmp_path)
    export_outputs(out)
    (out / "report" / "BPS_report_20000101T000000Z.zip").write_bytes(b"older run")
    assert export_outputs(out)[0] == 1
    zips = list((out / "products").iterdir())
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as z:
        assert z.testzip() is None and len(z.namelist()) == 2
    assert report_text(out) == "log"


def test_export_product_dicts_and_missing_folders(tmp_path):
    out, good = fake_run(tmp_path)
    rep = {"targets": [{"status": "done", "products": [{"path": str(good)},
                                                       str(good.parent / "BIO_FP_FH__L2B_GONE")]}]}
    (out / "run_report.json").write_text(json.dumps(rep))
    assert export_outputs(out)[0] == 1


def test_export_without_report_still_saves_log(tmp_path):
    out = tmp_path / "outDir"
    out.mkdir()
    (out / "run.log").write_text("Docker has only 8.0 GB of memory")
    n, rep = export_outputs(out)
    assert n == 0 and rep == report_zip(out)
    with zipfile.ZipFile(rep) as z:
        assert z.namelist() == [f"{rep.stem}/run.log"]
    assert (out / "products").is_dir() and not list((out / "products").iterdir())


def test_export_nothing_to_save(tmp_path):
    out = tmp_path / "outDir"
    out.mkdir()
    assert export_outputs(out) == (0, None)
    assert not list((out / "report").iterdir()) and not list((out / "products").iterdir())


def test_export_missing_out_dir(tmp_path):
    assert export_outputs(tmp_path / "nope") == (0, None)
    assert not (tmp_path / "nope").exists()


def test_export_product_zips_then_deletes(tmp_path):
    p = tmp_path / "outDir" / "v4.5.0" / "L1" / "u" / "BIO_S3_SCS__1S_X"
    (p / "annotation").mkdir(parents=True)
    (p / "annotation" / "a.xml").write_text("x")
    z = export_product(p, tmp_path / "outDir")
    assert z == tmp_path / "outDir" / "products" / "BIO_S3_SCS__1S_X.zip" and not p.exists()
    with zipfile.ZipFile(z) as zf:
        assert zf.namelist() == ["BIO_S3_SCS__1S_X/annotation/a.xml"]
        assert zf.infolist()[0].compress_type == zipfile.ZIP_STORED


def test_a_half_deleted_product_is_not_zipped_over_its_zip(tmp_path, monkeypatch):
    out, good = fake_run(tmp_path)

    def half(folder):
        (folder / "a.tif").unlink()
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(intellect.shutil, "rmtree", half)
    with pytest.raises(OSError):
        export_product(good, out)
    assert export_outputs(out)[0] == 1
    with zipfile.ZipFile(out / "products" / f"{good.name}.zip") as z:
        assert sorted(z.namelist()) == [f"{good.name}/a.tif", f"{good.name}/sub/b.xml"]


def test_export_outputs_counts_zips_made_during_the_run(tmp_path):
    out, good = fake_run(tmp_path)
    early = good.parent / "BIO_S3_SCS__1S_EARLY"
    early.mkdir()
    (early / "a.xml").write_text("x")
    export_product(early, out)
    assert export_outputs(out)[0] == 2
    assert sorted(p.name for p in (out / "products").iterdir()) == [
        "BIO_FP_FH__L2B_GOOD.zip", "BIO_S3_SCS__1S_EARLY.zip"]


def test_report_zip_holds_joborders_and_never_the_token(tmp_path):
    out, _ = fake_run(tmp_path)
    (out / "v4.5.0" / "joborders").mkdir(parents=True)
    (out / "v4.5.0" / "joborders" / "L1_u.xml").write_text("<JobOrder/>")
    (out / "run.log").write_text("log")
    _, rep = export_outputs(out)
    with zipfile.ZipFile(rep) as z:
        assert f"{rep.stem}/v4.5.0/joborders/L1_u.xml" in z.namelist()
        assert not any(b"SECRET123" in z.read(n) for n in z.namelist())


def test_files_are_delivered_as_they_are(tmp_path):
    out, good = fake_run(tmp_path)
    files = [out / "v4.4.5" / "TIFF" / f"L1A_N0129_E11385_20260813_20261024_ESA_{k}.tiff" for k in ("abs", "phase")]
    files[0].parent.mkdir()
    for f in files:
        f.write_text(f.name)
    rep = json.loads((out / "run_report.json").read_text())
    done = {"id": "L1A", "kind": "TIFF", "status": "done", "products": [str(f) for f in files], "message": ""}
    (out / "run_report.json").write_text(json.dumps(rep | {"targets": [done]}))
    assert export_outputs(out)[0] == 2
    assert {p.name: p.read_text() for p in (out / "products").iterdir()} == {f.name: f.name for f in files}
    assert not any(f.exists() for f in files)  # moved: the disk need not hold them twice
    (out / "run_report.json").write_text(json.dumps(rep))
    assert export_outputs(out)[0] == 3 and (out / "products" / f"{good.name}.zip").is_file()  # folders as before
