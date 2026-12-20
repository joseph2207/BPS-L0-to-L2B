import importlib.util

_s = importlib.util.spec_from_file_location("lock", "scripts/lock.py")
lock = importlib.util.module_from_spec(_s)
_s.loader.exec_module(lock)


def test_read_lock_decodes_epochs_and_pins_exact_builds(tmp_path):
    f = tmp_path / "x.lock"
    f.write_text("@EXPLICIT\n"
                 "https://conda.anaconda.org/conda-forge/linux-64/numpy-2.5.5-py312h1_0.conda#aa\n"
                 "https://conda.anaconda.org/conda-forge/linux-64/libfoo-1%21164.3095-h0_0.tar.bz2#bb\n")
    old = lock.read_lock(f)
    assert old["numpy"].endswith("numpy-2.5.5-py312h1_0.conda")
    assert sorted(lock.pins(old)) == ["libfoo=1!164.3095=h0_0", "numpy=2.5.5=py312h1_0"]


def test_changed_lists_packages_whose_url_moved():
    assert lock.changed({"a": "u1", "b": "u2"}, {"a": "u1", "b": "u3", "c": "u4"}) == ["b"]


def test_specs_have_seven_processors_and_libs_for_44x():
    s = lock.specs("4.4.4")
    assert s[0] == "python=3.12" and "bps-l1_framing_processor=4.4.4" in s and lock.LIBS in s
    assert len([x for x in s if x.startswith("bps-") and x.endswith("=4.4.4")]) == 7
    assert lock.LIBS not in lock.specs("4.5.0")
