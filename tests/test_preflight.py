import errno
import os
from pathlib import Path

import pytest

from bpsrun.preflight import (PreflightError, check_memory, check_writable,
                              cpus, find_resources, memory_gb)


def fake_root(tmp_path, **files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


LCM = "BIO_AUX_L2_LCM_20200101T000000_20201231T000000_AFRS00"
CAL_AB = "BIO_AUX_CAL_AB_20190417T000000_20230316T000000_AFRS01"


def test_resources_fallback_and_missing(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    (b / "FNF").mkdir(parents=True)
    a.mkdir()
    assert find_resources("FH", [a, b]) == {"FNF": b / "FNF"}
    with pytest.raises(PreflightError) as e:
        find_resources("AGB", [a, b])
    msg = str(e.value)
    assert str(a) in msg and str(b) in msg
    for name in ("bps-resources/FNF", "bps-resources/LCM", "bps-resources/CAL_AB"):
        assert name in msg
    assert "-v /path/to/bps-resources:/home/worker/resources:ro" in msg
    (b / "LCM").mkdir()
    (b / "CAL_AB").mkdir()
    with pytest.raises(PreflightError) as e:  # BPS needs the AUX product folder inside each
        find_resources("AGB", [a, b])
    assert str(e.value) == (f"No LCM product in {b / 'LCM'}.\nPut the unzipped AUX product folder "
                            "(BIO_AUX_..._LCM_<start>_<end>_...) inside it.")
    (b / "LCM" / LCM).mkdir()
    with pytest.raises(PreflightError) as e:
        find_resources("AGB", [a, b])
    assert str(e.value).startswith(f"No CAL_AB product in {b / 'CAL_AB'}.")
    (b / "CAL_AB" / CAL_AB).mkdir()
    assert find_resources("AGB", [a, b]) == {
        "FNF": b / "FNF", "LCM": b / "LCM" / LCM, "CAL_AB": b / "CAL_AB" / CAL_AB}


def test_memory_v2(tmp_path):
    r = fake_root(tmp_path, **{"sys/fs/cgroup/memory.max": "17179869184\n",
                               "proc/meminfo": "MemTotal: 67108864 kB\n"})
    assert memory_gb(r) == 16.0


def test_memory_unlimited_uses_meminfo(tmp_path):
    r = fake_root(tmp_path, **{"sys/fs/cgroup/memory.max": "max\n",
                               "proc/meminfo": "MemTotal: 33554432 kB\n"})
    assert memory_gb(r) == 32.0


def test_memory_v1_huge_is_unlimited(tmp_path):
    r = fake_root(tmp_path, **{"sys/fs/cgroup/memory/memory.limit_in_bytes": "9223372036854771712\n",
                               "proc/meminfo": "MemTotal: 33554432 kB\n"})
    assert memory_gb(r) == 32.0


def test_memory_thresholds():
    with pytest.raises(PreflightError) as e:
        check_memory("FH", 16.0)
    msg = str(e.value)
    assert "16.0" in msg and "20 GB" in msg
    assert "Settings" in msg and "Resources" in msg and "wsl --shutdown" in msg
    assert check_memory("FH", 24) and "30" in check_memory("FH", 24)[0]
    assert check_memory("AGB", 40) and "64" in check_memory("AGB", 40)[0]
    assert check_memory("FH", 40) == []
    # MemTotal is a little below Docker's setting: exactly 20/30/64 GB settings pass without warning
    assert "30 GB" in check_memory("FH", 19.5)[0]
    with pytest.raises(PreflightError, match="at least 20 GB"):
        check_memory("FH", 18.9)
    assert check_memory("FD", 29.2) == [] and check_memory("AGB", 62.5) == []
    assert "64 GB" in check_memory("AGB", 60)[0]


def test_cpus_quota(tmp_path):
    r = fake_root(tmp_path, **{"sys/fs/cgroup/cpu.max": "400000 100000\n"})
    assert 1 <= cpus(r) <= 4
    r2 = fake_root(tmp_path / "u", **{"sys/fs/cgroup/cpu.max": "max 100000\n"})
    assert cpus(r2) == len(os.sched_getaffinity(0))
    assert cpus(tmp_path / "none") >= 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_not_writable(tmp_path):
    d = tmp_path / "ro"
    d.mkdir()
    d.chmod(0o500)
    with pytest.raises(PreflightError) as e:
        check_writable(d)
    assert '--user "$(id -u):$(id -g)"' in str(e.value) and str(d) in str(e.value)


def test_writable_creates(tmp_path):
    d = tmp_path / "x" / "y"
    check_writable(d)
    assert d.is_dir() and not list(d.iterdir())


@pytest.mark.parametrize("err,hint", [(errno.EROFS, "Remove :ro from the my-run mount"),
                                      (errno.EACCES, "create my-run yourself"),
                                      (errno.EACCES, "with podman: --user 0:0")])
def test_not_writable_says_why(tmp_path, monkeypatch, err, hint):
    def fail(self, *a, **k):
        raise OSError(err, os.strerror(err), str(self))
    monkeypatch.setattr(Path, "write_text", fail)
    with pytest.raises(PreflightError) as e:
        check_writable(tmp_path / "w")
    msg = str(e.value)
    assert f"Folder {tmp_path / 'w'} is not writable ({os.strerror(err)})" in msg and hint in msg


def test_resources_lower_and_mixed_case(tmp_path):
    for n in ("fnf", f"Lcm/{LCM}", f"cal_ab/{CAL_AB}"):
        (tmp_path / n).mkdir(parents=True)
    assert find_resources("AGB", [tmp_path / "none", tmp_path]) == {
        "FNF": tmp_path / "fnf", "LCM": tmp_path / "Lcm" / LCM, "CAL_AB": tmp_path / "cal_ab" / CAL_AB}


def test_resources_aux_product_valid_latest(tmp_path):
    (tmp_path / "FNF").mkdir()
    (tmp_path / "LCM" / LCM).mkdir(parents=True)
    cal = tmp_path / "CAL_AB"
    for n in (CAL_AB, "BIO_AUX_CAL_AB_20200101T000000_20220101T000000_AFRS02", "notes"):
        (cal / n).mkdir(parents=True)
    (cal / "BIO_AUX_CAL_AB_20240101T000000_20250101T000000_AFRS03.zip").write_bytes(b"zip")  # not unzipped
    assert find_resources("AGB", [tmp_path])["CAL_AB"] == cal / CAL_AB  # valid until 2023, the other 2022


def test_find_resources_for_l1(tmp_path):
    (tmp_path / "dem").mkdir()
    (tmp_path / "GMF").mkdir()
    assert find_resources("L1", [tmp_path / "none", tmp_path]) == {"DEM": tmp_path / "dem", "GMF": tmp_path / "GMF"}
    assert find_resources("L1", [tmp_path / "none"]) == {}


def test_find_resources_for_l1_prefers_the_root_with_a_dem(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in ("a/gmf", "b/DEM", "b/iri"):
        (tmp_path / d).mkdir(parents=True)
    assert find_resources("L1", [a, b]) == {"DEM": b / "DEM", "IRI": b / "iri"}


def test_l1_memory_has_the_20_gb_floor_and_no_warning_above_it():
    assert check_memory("L1", 21) == []
    with pytest.raises(PreflightError):
        check_memory("L1", 10)


def test_l1c_resources_need_fnf_and_take_the_l1_folders(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in ("a/dem", "a/iri", "b/fnf"):
        (tmp_path / d).mkdir(parents=True)
    assert find_resources("L1C", [a, b]) == {"FNF": b / "fnf", "DEM": a / "dem", "IRI": a / "iri"}
    with pytest.raises(PreflightError, match="bps-resources/FNF"):
        find_resources("L1C", [a])


def test_l1c_memory_has_only_the_20_gb_floor():
    assert check_memory("L1C", 21) == []
    with pytest.raises(PreflightError):
        check_memory("L1C", 10)
