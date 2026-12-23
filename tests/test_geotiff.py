"""bpsrun/geotiff.py: every check of tiffcheck.py with the python of every BPS version."""
import os
import re
import subprocess
from pathlib import Path

import pytest

from bpsrun import versions

CHECK = Path(__file__).with_name("tiffcheck.py")
CHECKS = re.findall(r"^def check_(\w+)", CHECK.read_text(), re.M)
TEMPORARY = ("CPL_TMPDIR", "TMPDIR", "TEMP")  # where GDAL looks before it takes the working folder


@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"])
@pytest.mark.parametrize("check", CHECKS)
def test_geotiff(check, version, manifest, tmp_path):
    python = Path(manifest["versions"][version]["bin"]) / "python"
    # As in the image: nothing says where temporary files go, and the working folder cannot be written (/proc: not even
    # by root). There GDAL left up to 13% of the pixels empty, without a word.
    env = versions.bps_env(python.parent.parent, {k: v for k, v in os.environ.items() if k not in TEMPORARY})
    r = subprocess.run([str(python), "-I", str(CHECK), check, str(tmp_path)], capture_output=True, text=True, env=env,
                       cwd="/proc")
    assert r.returncode == 0, r.stdout + r.stderr
