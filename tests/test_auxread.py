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


@pytest.mark.parametrize("kind", ["AUX_INS___", "AUX_PP1___"])
def test_every_version_has_the_readers(manifest, tmp_path, kind):
    for v, info in manifest["versions"].items():
        r = read_aux(Path(info["bin"]) / "python", kind, tmp_path / "missing", v)
        assert r["ok"] is False and "import_error" not in r, (v, r)


@pytest.mark.parametrize("fmt,good", [("44x", lambda v: v < "4.5"), ("450", lambda v: v >= "4.5")])
def test_each_version_reads_only_its_format(manifest, fmt, good):
    files = sorted((FIXTURES / "aux" / fmt).glob("BIO_AUX_*"))
    if not files:
        pytest.skip(f"no recorded AUX products in tests/fixtures/aux/{fmt}")
    for v, info in manifest["versions"].items():
        for f in files:
            kind = "AUX_INS___" if "_INS_" in f.name else "AUX_PP1___"
            assert read_aux(Path(info["bin"]) / "python", kind, f, v)["ok"] is good(v), (v, f.name)
