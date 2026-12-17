"""BPS's own check of an AUX file, run with the python of each installed BPS version."""
from pathlib import Path

import pytest

from bpsrun.runner import AUX_CHECK, aux_error

VERSIONS = ["4.4.2", "4.4.3", "4.4.4", "4.4.5"]
FH = """<?xml version="1.0" encoding="utf-8"?>
<auxiliaryL2bFHProcessingParameters{attr} xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <l2bFHProductDOI>10.0/test</l2bFHProductDOI>
  <minimumL2aCoverage>0.5</minimumL2aCoverage>
  <forestMaskingFlag>true</forestMaskingFlag>
  <rollOffFactorAzimuth>0.1</rollOffFactorAzimuth>
  <rollOffFactorRange>0.1</rollOffFactorRange>
  <compressionOptions>
    <MDS>
      <FH><compressionFactor>2</compressionFactor><MAX_Z_ERROR>0.1</MAX_Z_ERROR></FH>
      <Quality><compressionFactor>2</compressionFactor><MAX_Z_ERROR>0.1</MAX_Z_ERROR></Quality>
      <BPS_FNF><compressionFactor>2</compressionFactor></BPS_FNF>
      <HeatMap><compressionFactor>2</compressionFactor><MAX_Z_ERROR>0.1</MAX_Z_ERROR></HeatMap>
      <acquisitionIdImage><compressionFactor>2</compressionFactor></acquisitionIdImage>
    </MDS>
    <MDS_blockSize>512</MDS_blockSize>
  </compressionOptions>
</auxiliaryL2bFHProcessingParameters>
"""


def python(manifest, version) -> Path:
    return Path(manifest["versions"][version]["bin"]) / "python"


def fh_product(tmp_path, attr="") -> Path:
    d = tmp_path / "BIO_AUX_PP2_FH_X"
    (d / "data").mkdir(parents=True)
    (d / "data" / "bio_aux_pp2_fh_x.xml").write_text(FH.format(attr=attr))
    return d


@pytest.mark.parametrize("version", VERSIONS)
def test_bps_44_reads_the_44_aux_format(tmp_path, manifest, version):
    assert aux_error(python(manifest, version), "AUX_PP2_FH", fh_product(tmp_path)) is None


@pytest.mark.parametrize("version", VERSIONS)
def test_bps_44_rejects_the_450_aux_format(tmp_path, manifest, version):
    # the root element of every AUX file made for BPS 4.5.0 has schemaVersion="3.7.0"
    product = fh_product(tmp_path, ' schemaVersion="3.7.0"')
    err = aux_error(python(manifest, version), "AUX_PP2_FH", product)
    assert err == "'schemaVersion' attribute not allowed for element"


def test_bps_450_reads_only_the_450_aux_format(tmp_path, manifest):
    py = python(manifest, "4.5.0")
    assert aux_error(py, "AUX_PP2_FH", fh_product(tmp_path / "new", ' schemaVersion="3.7.0"')) is None
    assert aux_error(py, "AUX_PP2_FH", fh_product(tmp_path / "old")) == "missing required attribute 'schemaVersion'"


def test_every_aux_check_exists_in_every_version(tmp_path, manifest):
    # an empty product fails on its missing data folder, after BPS's check was imported
    for version in [*VERSIONS, "4.5.0"]:
        for kind in AUX_CHECK:
            err = aux_error(python(manifest, version), kind, tmp_path)
            assert err.startswith("FileNotFoundError") and "/data" in err, (version, kind, err)
