import os
from pathlib import Path

import pytest


@pytest.fixture
def envs_root() -> Path:
    root = Path(os.environ.get("BPSRUN_ENVS_ROOT") or "/opt/conda/envs")
    if not (root / "bps-4.4.5").is_dir():
        pytest.skip(f"no BPS envs in {root}")
    return root
