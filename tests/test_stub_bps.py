from bpsrun.frames import read_eof, scs_footprint
from bpsrun.joborder import render, sample_values
from bpsrun.runner import run_processor
from bpsrun.versions import PROCESSORS


def test_stub_framing_writes_frames_that_read_eof_accepts(stub_bin, tmp_path):
    out = tmp_path / "out"
    jo = tmp_path / "jo.xml"
    jo.write_text(render("L1F", sample_values("L1F", "04.45") | {"OUTPUT_DIR": str(out)}))
    assert run_processor(stub_bin("4.4.5") / PROCESSORS["L1F"], jo, tmp_path / "w", tmp_path / "log") == 0
    assert sorted(read_eof(f)["frame"] for f in out.glob("*.EOF")) == [16, 17, 18, 19, 20]


def test_stub_l1_writes_three_products_with_a_footprint(stub_bin, tmp_path):
    out = tmp_path / "out"
    jo = tmp_path / "jo.xml"
    jo.write_text(render("L1", sample_values("L1", "04.45") | {"OUTPUT_DIR": str(out)}))
    assert run_processor(stub_bin("4.4.5") / PROCESSORS["L1"], jo, tmp_path / "w", tmp_path / "log") == 0
    names = sorted(p.name.split("_")[2] for p in out.iterdir())
    assert names == ["DGM", "SCS", "SCS"] and scs_footprint(next(out.glob("BIO_S3_SCS__1S_*"))) is not None


def test_stub_sta_writes_a_stack_and_has_the_fnf_and_short_hooks(stub_bin, tmp_path, monkeypatch):
    def run(name):
        out, jo, log = tmp_path / name, tmp_path / f"{name}.xml", tmp_path / f"{name}.log"
        out.mkdir()
        jo.write_text(render("STA", sample_values("STA", "04.45") | {"OUTPUT_DIR": str(out)}))
        assert run_processor(stub_bin("4.4.5") / PROCESSORS["STA"], jo, tmp_path / "w", log) == 0
        return sorted(p.name for p in out.iterdir()), log.read_text()

    names, log = run("full")
    sta = [n for n in names if "_STA__1S_" in n]
    assert [n.split("_T_G01_M05_")[1][:3] for n in sta] == ["C01", "C02", "C03"] and "FNF" not in log
    assert all(len(n.rsplit("_", 1)[1]) == 6 and "E2RNT" not in n for n in names)
    (mask,) = [n for n in names if "_STA__1M_" in n]
    assert mask.rsplit("_", 1)[0] == sta[0].rsplit("_", 1)[0].replace("STA__1S", "STA__1M")

    monkeypatch.setenv("STUB_NO_FNF", "1")
    monkeypatch.setenv("STUB_STA_SHORT", "1")
    names, log = run("short")
    assert len(names) == 3 and not any("_C03_" in n for n in names)
    assert "[W] Could not retrieve any FNF mask from /in/" in log
