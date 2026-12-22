import subprocess
from pathlib import Path

from xml.etree import ElementTree

import pytest

from bpsrun.joborder import (KINDS, PLACEHOLDERS, aux_tec_block, bps_parse, cfg_files_block, fd_input_block,
                            render, sample_values)
from bpsrun.versions import tag_for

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


def test_l1f_carries_the_raw0s_validity_and_no_intermediates():
    root = ElementTree.fromstring(render("L1F", sample_values("L1F")))
    assert root.findtext(".//TOI/Start") == "2026-10-27T23:56:42.000000"
    assert root.findtext(".//Intermediate_Output_Enable") == "false"
    assert root.findtext(".//File_Type") == "S3_RAW__0S"


def test_l1_omits_config_files_it_does_not_need():
    v = sample_values("L1") | {"CFG_FILES": cfg_files_block({"DEM": "/res/dem/copernicus/V1", "GMF": None, "IRI": None})}
    root = ElementTree.fromstring(render("L1", v))
    assert [e.text for e in root.iter("Cfg_ID")] == ["DEM"]


def test_l1_takes_zero_one_or_two_aux_tec():
    assert aux_tec_block([]) == ""
    root = ElementTree.fromstring(render("L1", sample_values("L1") | {"AUX_TEC_INPUT": aux_tec_block(["/a/T1", "/a/T2"])}))
    tec = [i for i in root.iter("Input") if i.findtext("Input_ID") == "AUX_TEC___"]
    assert [e.text for e in tec[0].iter("File_Name")] == ["/a/T1", "/a/T2"]
    root = ElementTree.fromstring(render("L1", sample_values("L1") | {"AUX_TEC_INPUT": ""}))
    assert not [i for i in root.iter("Input") if i.findtext("Input_ID") == "AUX_TEC___"]


def test_l1_switches_intermediate_outputs_off():
    root = ElementTree.fromstring(render("L1", sample_values("L1")))
    assert root.findtext(".//Intermediate_Output_Enable") == "false"
    lst = root.find(".//List_of_Intermediate_Outputs")
    assert lst is not None and len(lst) == 0


@pytest.mark.parametrize("kind", ["L1F", "L1"])
def test_every_version_reads_our_l1_joborders(manifest, kind):
    for v, info in manifest["versions"].items():
        assert bps_parse(Path(info["bin"]) / "python", kind, render(kind, sample_values(kind, tag_for(v)))) is None, v


def test_sta_joborder_switches_intermediates_off_and_declares_resources():
    root = ElementTree.fromstring(render("STA", sample_values("STA")))
    assert root.findtext(".//Intermediate_Output_Enable") == "false"
    assert list(root.find(".//List_of_Intermediate_Outputs")) == []
    assert (root.findtext(".//Amount_of_RAM"), root.findtext(".//Disk_Space")) == ("30720", "56320")
    assert [e.text for e in root.iter("File_Name_Pattern")] == ["BIO_S1_STA__1S_*", "BIO_S1_STA__1M_*"]
    assert sum("_SCS__1S_" in e.text for e in root.iter("File_Name")) == 3


_READ_STA = ("import sys\n"
             "from bps.stack_processor.interface.external.parsing import parse_stack_job_order\n"
             "jo = parse_stack_job_order(sys.stdin.read())\n"
             "print(jo.processor_configuration.keep_intermediate, jo.device_resources.available_ram,\n"
             "      jo.device_resources.available_space, len(jo.input_stack), jo.intermediate_files,\n"
             "      jo.output_path.product_baseline)\n")


def test_every_version_reads_our_sta_joborder(manifest):
    for v, info in manifest["versions"].items():
        r = subprocess.run([str(Path(info["bin"]) / "python"), "-I", "-c", _READ_STA],
                           input=render("STA", sample_values("STA", tag_for(v))), capture_output=True, text=True)
        assert r.returncode == 0, (v, r.stderr)
        assert r.stdout.splitlines()[-1] == "False 30720 56320 3 {} 2", v
