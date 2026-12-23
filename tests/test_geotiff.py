"""bpsrun/geotiff.py: every check of tiffcheck.py with the python of every BPS version."""
import re
import subprocess
from pathlib import Path

import pytest

from bpsrun import versions

CHECK = Path(__file__).with_name("tiffcheck.py")
CHECKS = re.findall(r"^def check_(\w+)", CHECK.read_text(), re.M)


@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"])
@pytest.mark.parametrize("check", CHECKS)
def test_geotiff(check, version, manifest, tmp_path):
    python = Path(manifest["versions"][version]["bin"]) / "python"
    r = subprocess.run([str(python), "-I", str(CHECK), check, str(tmp_path)], capture_output=True, text=True,
                       env=versions.bps_env(python.parent.parent))
    assert r.returncode == 0, r.stdout + r.stderr
