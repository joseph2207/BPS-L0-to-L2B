from xml.etree import ElementTree

import pytest

from bpsrun.joborder import KINDS, PLACEHOLDERS, bps_parse, fd_input_block, render

STA = [f"/in/BIO_S1_STA__1S_20170101T0603{i}7_20170101T060332_I_G03_M03_C03_T000_F003_05_D4XNNT"
       for i in range(3)]
VERSIONS = {"4.4.2": "04.42", "4.4.3": "04.43", "4.4.4": "04.44", "4.4.5": "04.45"}


def values(kind, tag="04.45", fd=None):
    v = {k: f"/res/{k}" for k in PLACEHOLDERS[kind]}
    v.update(VERSION=tag, CPU_CORES="4", RAM_MB="30720", BASELINE="02",
             OUTPUT_DIR="/out", TILE_ID="N05W061", CENTRAL_TILE_ID="N05W061")
    for k in ("LIST_OF_STA_FILES", "LIST_OF_L2A_FILES", "LIST_OF_L2A_GN_FILES"):
        if k in v:
            v[k] = STA
    if kind == "L2A":
        v.update(TYPE_STA1S="S1_STA__1S", PREVIOUS_FD_INPUT=fd_input_block(fd))
    return v


@pytest.mark.parametrize("kind", KINDS)
def test_render_leaves_nothing(kind):
    xml = render(kind, values(kind))
    assert "{{" not in xml
    ElementTree.fromstring(xml)



def test_missing_value_raises():
    v = values("FH")
    del v["TILE_ID"]
    with pytest.raises(ValueError, match="TILE_ID"):
        render("FH", v)


def test_escaping():
    v = values("FH")
    v["OUTPUT_DIR"] = "/o&o"
    assert "/o&amp;o" in render("FH", v)


@pytest.mark.parametrize("version,tag", VERSIONS.items())
@pytest.mark.parametrize("kind", KINDS)
def test_all_versions_accept(envs_root, version, tag, kind):
    py = envs_root / f"bps-{version}" / "bin" / "python"
    fds = [None, "/p/BIO_FP_FD__L2A_x"] if kind == "L2A" else [None]
    for fd in fds:
        v = values(kind, tag, fd) if kind == "L2A" else values(kind, tag)
        assert bps_parse(py, kind, render(kind, v)) is None


def test_wrong_tag_rejected(envs_root):
    py = envs_root / "bps-4.4.5" / "bin" / "python"
    err = bps_parse(py, "L2A", render("L2A", values("L2A", "04.44")))
    assert "Invalid processor version" in err
