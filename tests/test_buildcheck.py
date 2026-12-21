from pathlib import Path

import pytest

from bpsrun import buildcheck
from bpsrun.buildcheck import activate_vars, bps_elf_files, check_env, unexpected_vars
from bpsrun.l1cplan import stack_needs


def test_unexpected_activation_variables(tmp_path):
    d = tmp_path / "etc/conda/activate.d"
    d.mkdir(parents=True)
    (d / "a.sh").write_text('export GDAL_DATA="$CONDA_PREFIX/share/gdal"\nexport NEW_VAR=1\n'
                            'export "PROJ_DATA=${CONDA_PREFIX}/share/proj"\n')
    (d / "b.sh").write_text("export _CONDA_SET_PROJ_DATA=1\nexport XML_CATALOG_FILES=x\n")
    assert activate_vars(tmp_path) == {"GDAL_DATA", "NEW_VAR", "PROJ_DATA", "_CONDA_SET_PROJ_DATA",
                                       "XML_CATALOG_FILES"}
    assert unexpected_vars(tmp_path) == {"NEW_VAR"}


def test_ambient_variable_is_not_taken_as_set_by_bps_env(tmp_path, monkeypatch):
    d = tmp_path / "etc/conda/activate.d"
    d.mkdir(parents=True)
    (d / "a.sh").write_text("export JAVA_HOME=/opt/java\n")
    monkeypatch.setenv("JAVA_HOME", "/usr/lib/jvm/runner")
    assert unexpected_vars(tmp_path) == {"JAVA_HOME"}


def test_bps_elf_files_lists_only_bps_binaries(tmp_path):
    (tmp_path / "conda-meta").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib/libx.so").write_bytes(b"\x7fELF....")
    (tmp_path / "lib/tool.sh").write_text("#!/bin/sh\n")
    (tmp_path / "lib/libnp.so").write_bytes(b"\x7fELF....")
    (tmp_path / "conda-meta/bps-l1_binaries-4.5.0-py_0.json").write_text('{"files": ["lib/libx.so", "lib/tool.sh"]}')
    (tmp_path / "conda-meta/numpy-2.5.5-py312h1_0.json").write_text('{"files": ["lib/libnp.so"]}')
    assert bps_elf_files(tmp_path) == [tmp_path / "lib/libx.so"]


@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"])
def test_check_env_passes(envs_root, version):
    check_env(envs_root / f"bps-{version}", version)


def test_check_env_fails_when_the_stack_forecast_differs_from_bps(envs_root, monkeypatch):
    monkeypatch.setattr(buildcheck, "stack_needs", lambda *a: (stack_needs(*a)[0] + 1, stack_needs(*a)[1]))
    with pytest.raises(RuntimeError, match="4.4.4: stack forecast differs from BPS"):
        check_env(envs_root / "bps-4.4.4", "4.4.4")


def test_ldd_env_gives_libraries_the_env_lib_but_executables_do_not(tmp_path):
    from bpsrun.buildcheck import ldd_env
    from bpsrun.versions import bps_env
    base = bps_env(tmp_path)["LD_LIBRARY_PATH"]
    assert ldd_env(tmp_path, tmp_path / "lib/libx.so")["LD_LIBRARY_PATH"] == f"{base}:{tmp_path}/lib"
    assert ldd_env(tmp_path, tmp_path / "lib/libx.so.1.2")["LD_LIBRARY_PATH"] == f"{base}:{tmp_path}/lib"
    assert ldd_env(tmp_path, tmp_path / "bin/tool")["LD_LIBRARY_PATH"] == base
