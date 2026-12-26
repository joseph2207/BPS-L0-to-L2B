import pytest

from bpsrun.config import Config, InputError, load_config, write_template
from bpsrun.tiles import aoi_tiles

INSTALLED = ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"]
POLY = "POLYGON((-48.6 -3.4, -48.5 -3.4, -48.5 -3.3, -48.6 -3.3, -48.6 -3.4))"
BASE = {
    "aoi": POLY, "bps_version": "4.4.5", "mission_phase": "INT",
    "desired_output": "fh", "token": "SECRET123", "baseline": "2",
    "global_coverage": "1",
}


def load(tmp_path, text=None, **over):
    d = {**BASE, **over}
    p = tmp_path / "WPS-INPUT.properties"
    p.write_text(text if text is not None else
                 "".join(f"{k}={v}\n" for k, v in d.items() if v is not None))
    return load_config(p, INSTALLED)


def test_minimal_valid(tmp_path):
    cfg, warns = load(tmp_path)
    assert cfg.baseline == "02"
    assert cfg.mission_phase == "INTERFEROMETRIC"
    assert cfg.desired_output == "FH"
    assert cfg.keep_l1c is False and cfg.max_download_gb == 500.0
    assert warns == []


def test_windows_file(tmp_path):
    lines = ["# c", "", "aoi = " + POLY, 'bps_version = "4.4.5"', "mission_phase=INT",
             "desired_output=FH", "token=abc==def", "baseline=02", "global_coverage=1"]
    p = tmp_path / "w.properties"
    p.write_bytes(b"\xef\xbb\xbf" + "\r\n".join(lines).encode() + b"\r\n")
    cfg, _ = load_config(p, INSTALLED)
    assert cfg.token == "abc==def" and cfg.bps_version == "4.4.5"


@pytest.mark.parametrize("over", [
    {"bps_version": "4.5.1"}, {"mission_phase": "X"}, {"desired_output": "XX"},
    {"global_coverage": "0"}, {"baseline": "abc"}, {"aoi": None},
    {"aoi": "POINT(1 1)"}, {"aoi": "garbage"}, {"token": None},
])
def test_errors_never_contain_token(tmp_path, over):
    with pytest.raises(InputError) as e:
        load(tmp_path, **over)
    assert "SECRET123" not in str(e.value)


def test_malformed_token_line_hides_token(tmp_path):
    with pytest.raises(InputError) as e:
        load(tmp_path, text="SECRET123\n")
    assert "SECRET123" not in str(e.value)


def test_version_error_lists_installed(tmp_path):
    with pytest.raises(InputError, match="4.4.2, 4.4.3, 4.4.4, 4.4.5, 4.5.0"):
        load(tmp_path, bps_version="4.5.1")


def test_fd_rules(tmp_path):
    with pytest.raises(InputError, match="INTERFEROMETRIC"):
        load(tmp_path, desired_output="FD", mission_phase="TOM", global_coverage="2")
    with pytest.raises(InputError, match="2 or more"):
        load(tmp_path, desired_output="FD", global_coverage="1")
    load(tmp_path, desired_output="FD", global_coverage="2")


def test_swapped_latlon(tmp_path):
    with pytest.raises(InputError, match="lon lat"):
        load(tmp_path, aoi="POLYGON((-3.4 -148.6, -3.3 -148.6, -3.3 -148.5, -3.4 -148.6))")


def test_invalid_polygon_repaired(tmp_path):
    cfg, warns = load(tmp_path, aoi="POLYGON((0 0, 1 1, 1 0, 0 1, 0 0))")
    assert cfg.aoi.is_valid
    assert any("repaired" in w for w in warns)


def test_unknown_and_iono_keys_warn(tmp_path):
    _, warns = load(tmp_path, text="".join(f"{k}={v}\n" for k, v in BASE.items())
                    + "foo=1\niono_correction=true\n")
    assert len(warns) == 2


def test_public_dict_has_no_token(tmp_path):
    cfg, _ = load(tmp_path)
    d = cfg.public_dict()
    assert "token" not in d and d["aoi"].startswith("POLYGON")
    assert "SECRET123" not in repr(cfg)


def test_template_roundtrip(tmp_path):
    p = tmp_path / "t.properties"
    write_template(p)
    text = p.read_text()
    assert all(f in text for f in Config.__dataclass_fields__)
    p.write_text(text.replace("token=\n", "token=x\n"))
    cfg, _ = load_config(p, INSTALLED)
    assert aoi_tiles(cfg.aoi)[0] == ["S04W049"]  # Amazon: BIOMASS does not image Europe or N. America


def test_token_shaped_text_never_echoed(tmp_path):
    base = "".join(f"{k}={v}\n" for k, v in BASE.items())
    _, warns = load(tmp_path, text=base + "SECRET123==abc\n")
    assert len(warns) == 1 and "SECRET123" not in warns[0] and "line 8" in warns[0]
    with pytest.raises(InputError) as e:
        load(tmp_path, bps_version="SECRET123")
    assert "SECRET123" not in str(e.value)


def test_l1_is_a_desired_output(tmp_path):
    cfg, _ = load(tmp_path, desired_output="l1")
    assert cfg.desired_output == "L1"


def test_l1c_and_force_l0(tmp_path):
    cfg, _ = load(tmp_path, desired_output="l1c", force_l0="true")
    assert cfg.desired_output == "L1C" and cfg.force_l0 is True
    cfg, _ = load(tmp_path, desired_output="L1")
    assert cfg.force_l0 is False and cfg.public_dict()["force_l0"] is False


@pytest.mark.parametrize("out", ["FH", "FD", "AGB"])
def test_force_l0_is_refused_for_l2b(tmp_path, out):
    with pytest.raises(InputError) as e:
        load(tmp_path, desired_output=out, force_l0="true", mission_phase="INT", global_coverage="2")
    assert str(e.value) == ("force_l0 works with desired_output L1A, L1B, L1 or L1C in this release; "
                            "L2A, FH, FD and AGB from L0 come in the next release.")


def test_l2a_is_not_offered_yet(tmp_path):
    with pytest.raises(InputError) as e:
        load(tmp_path, desired_output="L2A")
    assert str(e.value) == "desired_output must be L1A, L1B, L1, L1C, FH, FD or AGB (L2A comes in the next release)."


def test_template_offers_l1c_and_force_l0(tmp_path):
    write_template(tmp_path / "t")
    text = (tmp_path / "t").read_text()
    assert "# L1A, L1B, L1, L1C, FH, FD or AGB." in text and "\nforce_l0=false\n" in text
    assert "\ntiff_only=false\n" in text


TIFF = {"tiff_only": "true", "desired_output": "L1A", "mission_phase": "TOM"}
NEEDS_TIFF = "desired_output={} needs tiff_only=true. For the BPS products themselves use desired_output=L1."
NOT_TIFF = "tiff_only works with desired_output L1A, L1B or L1C in this release."


@pytest.mark.parametrize("out", ["L1A", "L1B", "L1C"])
def test_tiff_only(tmp_path, out):
    cfg, _ = load(tmp_path, **TIFF | {"desired_output": out, "force_l0": "true"})
    assert cfg.tiff_only and cfg.force_l0 and cfg.date_limits == (3, 7) and cfg.public_dict()["tiff_only"] is True
    assert load(tmp_path, desired_output="L1C")[0].date_limits == (2, 8)


@pytest.mark.parametrize("over, message", [
    ({"tiff_only": "true", "desired_output": "FH"}, NOT_TIFF),
    ({"tiff_only": "true", "desired_output": "L1"}, NOT_TIFF),
    ({"tiff_only": "true", "desired_output": "FD", "force_l0": "true"}, NOT_TIFF),  # before FD's and force_l0's rules
    ({"desired_output": "L1A"}, NEEDS_TIFF.format("L1A")),
    ({"desired_output": "L1B"}, NEEDS_TIFF.format("L1B")),
    ({"desired_output": "L2A"},
     "desired_output must be L1A, L1B, L1, L1C, FH, FD or AGB (L2A comes in the next release)."),
    ({"force_l0": "true"}, "force_l0 works with desired_output L1A, L1B, L1 or L1C in this release; L2A, FH, FD and "
                           "AGB from L0 come in the next release."),
    (TIFF | {"aoi": "MULTIPOLYGON(((179 0,180 0,180 1,179 0)),((-180 0,-179 0,-180 1,-180 0)))"},
     "With tiff_only the area cannot lie on both sides of the 180th meridian. Run it as two areas."),
    (TIFF | {"aoi": "POLYGON((0 0, 1 1, 0 0, 0 0))"}, "aoi has no surface."),
    ({"tiff_angles": "true"}, "tiff_angles needs tiff_only=true.")])
def test_tiff_only_messages(tmp_path, over, message):
    with pytest.raises(InputError) as e:
        load(tmp_path, **over)
    assert str(e.value) == message


def test_tiff_only_keeps_the_surfaces_of_a_repaired_area(tmp_path):
    spike = "POLYGON((0 0, 1 0, 1 1, 0 1, 0 0, -1 0, 0 0))"
    cfg, warns = load(tmp_path, **TIFF | {"aoi": spike})
    assert cfg.aoi.geom_type == "Polygon" and cfg.aoi.bounds == (0, 0, 1, 1) and any("repaired" in w for w in warns)


@pytest.mark.parametrize("tiff, area", [("true", 7), ("false", 6)])
def test_the_repair_of_overlapping_parts(tmp_path, tiff, area):
    squares = "MULTIPOLYGON(((0 0, 2 0, 2 2, 0 2, 0 0)), ((1 1, 3 1, 3 3, 1 3, 1 1)))"
    cfg, _ = load(tmp_path, **TIFF | {"tiff_only": tiff, "desired_output": "L1C", "aoi": squares})
    assert cfg.aoi.area == area


def test_tiff_angles(tmp_path):
    assert load(tmp_path, **TIFF)[0].tiff_angles is False
    assert load(tmp_path, **TIFF | {"tiff_angles": "true"})[0].public_dict()["tiff_angles"] is True
    write_template(tmp_path / "t")
    assert "\ntiff_angles=false\n" in (tmp_path / "t").read_text()


def test_an_empty_setting_counts_as_not_given(tmp_path):
    cfg, _ = load(tmp_path, max_download_gb="", force_l0='""')
    assert (cfg.max_download_gb, cfg.force_l0) == (500.0, False)
    with pytest.raises(InputError, match="^Missing required key 'baseline' in the input file.$"):
        load(tmp_path, baseline="")


def test_a_setting_given_twice(tmp_path):
    text = "".join(f"{k}={v}\n" for k, v in BASE.items())  # 7 lines, the token on line 5
    assert load(tmp_path, f"{text}AOI={POLY}\nbaseline=\nnote=1\nnote=2\n")[0].baseline == "02"
    with pytest.raises(InputError) as e:
        load(tmp_path, text + "\nToken=OTHER456\n")
    assert str(e.value) == "token is set twice, on lines 5 and 9 of the input file. Keep one of them."
