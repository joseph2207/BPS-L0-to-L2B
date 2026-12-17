from xml.etree import ElementTree

import pytest

from bpsrun.joborder import KINDS, PLACEHOLDERS, bps_parse, fd_input_block, render, sample_values

VERSIONS = {"4.4.2": "04.42", "4.4.3": "04.43", "4.4.4": "04.44", "4.4.5": "04.45", "4.5.0": "04.50"}


values = sample_values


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
