import importlib.util
import json
import zipfile

_s = importlib.util.spec_from_file_location("compare_runs", "scripts/compare_runs.py")
cr = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cr)
compare, main = cr.compare, cr.main


def outdir(root, tif, xml, code="AAAAAA", status="done", zipped=False, maap=False):
    """A finished FH run: one L2A product and one L2B product, named with the given creation code."""
    (root / "products").mkdir(parents=True)
    report = json.dumps({"stacks": {"S1": {"status": "done"}}, "targets": [{"id": "S04W049", "status": status}]})
    if maap:  # a MAAP download: the run report is only inside report/BPS_report_<time>.zip
        (root / "report").mkdir()
        with zipfile.ZipFile(root / "report" / "BPS_report_20261220T101500Z.zip", "w") as z:
            z.writestr("BPS_report_20261220T101500Z/run_report.json", report)
    else:
        (root / "run_report.json").write_text(report)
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


def test_maap_download_reads_the_run_report_from_the_report_zip(tmp_path):
    a = outdir(tmp_path / "a", tif=b"1", xml="t", zipped=True, maap=True)
    b = outdir(tmp_path / "b", tif=b"1", xml="t", code="BBBBBB", zipped=True, maap=True)
    assert not (a / "run_report.json").exists() and compare(a, b)["statuses_match"] and main([str(a), str(b)]) == 0
    c = outdir(tmp_path / "c", tif=b"1", xml="t", status="failed", zipped=True, maap=True)
    assert not compare(a, c)["statuses_match"] and main([str(a), str(c)]) == 1


def test_no_run_report_anywhere_is_a_readable_error(tmp_path, capsys):
    a = outdir(tmp_path / "a", tif=b"1", xml="t")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main([str(a), str(empty)]) == 1
    out = capsys.readouterr().out
    assert "empty" in out and "run_report.json" in out and "Traceback" not in out and len(out.strip().splitlines()) == 1


def make_tif(pixels, datetime=b"2026:12:20 10:00:00\0", desc=b"run 1\0", big=False, e="<", tiled=False):
    """A one-strip (or one-tile) TIFF: the image data, a DateTime and an ImageDescription, as BPS writes them."""
    import struct
    o_t, o_c = (324, 325) if tiled else (273, 279)
    fmt = e + ("Q" if big else "I")
    ent = 20 if big else 12
    tags = sorted([(270, 2, desc), (306, 2, datetime), (o_t, 4, None), (o_c, 4, struct.pack(e + "I", len(pixels)))])
    base = (16 if big else 8) + (8 if big else 2) + ent * len(tags) + (8 if big else 4)
    extra, rows = b"", []
    for tag, typ, val in tags:
        if tag == o_t:
            val = struct.pack(e + "I", 0)  # patched below, once the data's place is known
        inline = 8 if big else 4
        if len(val) > inline:
            ptr, extra = base + len(extra), extra + val
            body = struct.pack(fmt, len(val) if typ == 2 else 1) + struct.pack(fmt, base - base + ptr)
        else:
            body = struct.pack(fmt, len(val) if typ == 2 else 1) + val.ljust(inline, b"\0")
        rows.append((tag, typ, body))
    data_at = base + len(extra)
    rows = [(t, ty, struct.pack(fmt, 1) + struct.pack(e + "I", data_at).ljust(8 if big else 4, b"\0")) if t == o_t else (t, ty, b) for t, ty, b in rows]
    ifd = struct.pack(e + ("Q" if big else "H"), len(rows)) + b"".join(struct.pack(e + "HH", t, ty) + b for t, ty, b in rows)
    ifd += struct.pack(fmt, 0)
    head = (b"II" if e == "<" else b"MM") + struct.pack(e + "H", 43 if big else 42)
    head += struct.pack(e + "HH", 8, 0) + struct.pack(e + "Q", 16) if big else struct.pack(e + "I", 8)
    return head + ifd + extra + pixels


def _tif_pair(tmp_path, a, b):
    return (outdir(tmp_path / "a", tif=a, xml="t"), outdir(tmp_path / "b", tif=b, xml="t"))


def test_tifs_differing_only_in_datetime_and_description_are_identical(tmp_path):
    a, b = _tif_pair(tmp_path, make_tif(b"PIXELS!!"), make_tif(b"PIXELS!!", datetime=b"2026:12:21 11:11:11\0", desc=b"run two, longer text\0"))
    assert make_tif(b"PIXELS!!") != make_tif(b"PIXELS!!", datetime=b"2026:12:21 11:11:11\0")
    assert compare(a, b)["different"] == [n for n in compare(a, b)["different"] if n.endswith(".xml")] and main([str(a), str(b)]) == 0


def test_tifs_differing_in_one_image_byte_are_different(tmp_path):
    a, b = _tif_pair(tmp_path, make_tif(b"PIXELS!!"), make_tif(b"PIXELS!?"))
    assert any(n.endswith(".tif") for n in compare(a, b)["different"]) and main([str(a), str(b)]) == 1


def test_bigtiff_and_big_endian_tifs_compare_by_image_data(tmp_path):
    for kw in ({"big": True}, {"e": ">"}, {"big": True, "e": ">"}, {"tiled": True}):
        a, b = _tif_pair(tmp_path / str(kw), make_tif(b"PIXELS!!", **kw), make_tif(b"PIXELS!!", datetime=b"2026:12:21 11:11:11\0", **kw))
        c = _tif_pair(tmp_path / ("c" + str(kw)), make_tif(b"PIXELS!!", **kw), make_tif(b"PIXELS!?", **kw))
        assert main([str(a), str(b)]) == 0 and main([str(c[0]), str(c[1])]) == 1, kw
