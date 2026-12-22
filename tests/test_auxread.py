from pathlib import Path

import pytest

from bpsrun.auxread import ins_schema_error, read_aux

FIXTURES = Path(__file__).with_name("fixtures")


def test_ins_schema_rule():
    assert ins_schema_error("4.5.0", "3.7.0") is None and ins_schema_error("4.4.4", None) is None
    assert "3.7.0" in ins_schema_error("4.5.0", None)
    assert ins_schema_error("4.4.4", "3.7.0")


def fake_python(tmp_path, body):
    f = tmp_path / "python"
    f.write_text("#!/bin/sh\n" + body + "\n")
    f.chmod(0o755)
    return f


def test_read_aux_returns_the_answer(tmp_path):
    py = fake_python(tmp_path, """echo '{"ok": true, "iono": false, "dem": null, "dem_missing": null}'""")
    assert read_aux(py, "AUX_PP1___", tmp_path, "4.5.0") == {"ok": True, "iono": False, "dem": None, "dem_missing": None}


def test_read_aux_reports_a_crash(tmp_path):
    py = fake_python(tmp_path, "echo 'Traceback' >&2; echo 'ValueError: boom' >&2; exit 1")
    assert read_aux(py, "AUX_INS___", tmp_path, "4.4.4") == {"ok": False, "error": "ValueError: boom"}


@pytest.mark.parametrize("kind", ["AUX_INS___", "AUX_PP1___", "AUX_PPS___", "FNF"])
def test_every_version_has_the_readers(manifest, tmp_path, kind):
    for v, info in manifest["versions"].items():
        r = read_aux(Path(info["bin"]) / "python", kind, tmp_path / "missing", v)
        assert r["ok"] is False and "import_error" not in r, (v, r)


def test_fnf_reader_finds_bps_s_product_folder(manifest, tmp_path):
    tif = tmp_path / "found/BIO_AUX_FNF_20200101T000000_20301231T000000_01_ABCDEF/data/fnf.tif"
    tif.parent.mkdir(parents=True)
    tif.touch()
    (tmp_path / "empty").mkdir()
    for v, info in manifest["versions"].items():
        py = Path(info["bin"]) / "python"
        assert read_aux(py, "FNF", tmp_path / "found", v) == {"ok": True, "fnf": str(tif)}, v
        r = read_aux(py, "FNF", tmp_path / "empty", v)
        assert r["ok"] is False and "BPS finds no FNF product in" in r["error"], (v, r)


def test_aux_pps_reader_refuses_a_broken_product(manifest, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/aux_pps.xml").write_text("<notAnAuxPps/>")
    for v, info in manifest["versions"].items():
        r = read_aux(Path(info["bin"]) / "python", "AUX_PPS___", tmp_path, v)
        assert r["ok"] is False and r.get("error", "").startswith("AuxPPSInvalidSchema"), (v, r)


@pytest.mark.parametrize("fmt,good", [("44x", lambda v: v < "4.5"), ("450", lambda v: v >= "4.5")])
def test_each_version_reads_only_its_format(manifest, fmt, good):
    files = sorted((FIXTURES / "aux" / fmt).glob("BIO_AUX_*"))
    if not files:
        pytest.skip(f"no recorded AUX products in tests/fixtures/aux/{fmt}")
    for v, info in manifest["versions"].items():
        for f in files:
            kind = next(f"AUX_{t}___" for t in ("INS", "PP1", "PPS") if f"_{t}_" in f.name)
            assert read_aux(Path(info["bin"]) / "python", kind, f, v)["ok"] is good(v), (v, f.name)
