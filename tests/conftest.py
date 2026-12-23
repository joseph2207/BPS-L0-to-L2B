import os
from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def envs_root() -> Path:
    root = Path(os.environ.get("BPSRUN_ENVS_ROOT") or "/opt/conda/envs")
    if not (root / "bps-4.4.5").is_dir():
        pytest.skip(f"no BPS envs in {root}")
    return root


@pytest.fixture
def manifest() -> dict:
    from bpsrun.versions import load_manifest
    try:
        return load_manifest()
    except FileNotFoundError:
        pytest.skip("no BPS manifest (set BPSRUN_MANIFEST)")


@pytest.fixture
def stub_bin(tmp_path, manifest):
    """stub_bin(version) -> a bin/ dir whose 4 processors run tests/stub_bps.py
    under that version's BPS python (each version's parser checks its own tag)."""
    from bpsrun.versions import PROCESSORS
    stub = Path(__file__).with_name("stub_bps.py")

    def make(version="4.4.5"):
        d = tmp_path / f"bin-{version}"
        d.mkdir(exist_ok=True)
        py = Path(manifest["versions"][version]["bin"]) / "python"
        for kind, exe in PROCESSORS.items():
            f = d / exe
            f.write_text(f'#!/bin/sh\nexec "{py}" -I "{stub}" {kind} "$@"\n')
            f.chmod(0o755)
        # for geotiff.py: bpsrun points PROJ_DATA and GDAL_DATA at the share folder beside this bin, which is not there
        share, f = py.parents[1] / "share", d / "python"
        f.write_text(f'#!/bin/sh\nexec env PROJ_DATA="{share}/proj" GDAL_DATA="{share}/gdal" "{py}" "$@"\n')
        f.chmod(0o755)
        return d

    return make


OK_PP1 = {"ok": True, "iono": False, "dem": "/res/dem/x", "dem_missing": None}


class Answers(dict):
    default = {"ok": True}

    def __init__(self):
        super().__init__()
        self.calls = Counter()


@pytest.fixture
def answers(monkeypatch):
    """auxread.read_aux answers by product name."""
    from bpsrun import auxread
    a = Answers()

    def read(python, kind, product, version, dem_root=None):
        a.calls[product.name] += 1
        return a.get(product.name, OK_PP1 if kind == "AUX_PP1___" else a.default)
    monkeypatch.setattr(auxread, "read_aux", read)
    return a


@pytest.fixture
def fake_fetch(monkeypatch):
    from bpsrun import download
    monkeypatch.setattr(download, "fetch", lambda p, dest, token: (dest / p["id"]).mkdir(parents=True, exist_ok=True) or dest / p["id"])
