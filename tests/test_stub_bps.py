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
