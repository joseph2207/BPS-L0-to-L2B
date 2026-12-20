import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import MultiPolygon, box

from bpsrun.frames import (estimate_frames, frame_footprint, one_record_per_frame, read_eof, read_valid_time,
                           scs_footprint, slice_footprint)

FIXTURES = Path(__file__).parent / "fixtures"
EOF_NAME = "BIO_TEST_CPF_L1VFRA_20261027T235645_20261027T235706_01_E00001.EOF"
T0 = datetime(2026, 10, 27, 23, 56, 42, tzinfo=timezone.utc)

FOOT = box(-79.9, 6.0, -79.4, 13.0)  # 7° along track, south to north


def test_estimate_frames_counts_five_in_a_nominal_slice():
    assert len(estimate_frames(FOOT, 117)) == 5 and len(estimate_frames(FOOT, 60)) == 2


def test_short_slice_gives_one_frame():
    assert len(estimate_frames(FOOT, 10)) == 1


def test_slice_follows_the_start_end():
    assert slice_footprint(FOOT, 0, 0.2, "south").bounds[3] == pytest.approx(7.4, abs=0.05)
    assert slice_footprint(FOOT, 0, 0.2, "north").bounds[1] == pytest.approx(11.6, abs=0.05)


def test_slice_keeps_a_multipolygon_whole():
    mp = MultiPolygon([box(179.5, 0, 180, 7), box(-180, 0, -179.5, 7)])
    assert slice_footprint(mp, 0.2, 0.4, "south").equals(mp)


def test_estimated_frames_cover_the_footprint_with_margins():
    fr = estimate_frames(FOOT, 117)
    assert fr[0].bounds[1] == pytest.approx(6.0, abs=0.01) and fr[-1].bounds[3] == pytest.approx(13.0, abs=0.01)
    assert fr[0].intersects(fr[1])


def rec(status, secs, file):
    return {"swath": "S3", "frame": 16, "cycle": 1, "status": status, "file": file,
            "start": "2026-10-27T23:56:45.000000",
            "stop": (datetime(2026, 10, 27, 23, 56, 45) + timedelta(seconds=secs)).strftime("%Y-%m-%dT%H:%M:%S.%f")}


def test_read_eof_strips_utc():
    r = read_eof(FIXTURES / "eof" / EOF_NAME)
    assert (r["frame"], r["status"], r["start"], r["ops_start"]) == (16, "MERGED", "2026-10-27T23:56:45.123456", 170.5)
    assert r["stop"] == "2026-10-27T23:57:06.123456" and r["file"] == EOF_NAME


def test_read_eof_skips_frames_bps_did_not_frame(tmp_path):
    f = tmp_path / "x.EOF"
    f.write_text((FIXTURES / "eof" / EOF_NAME).read_text().replace(">MERGED<", ">NOT_FRAMED<"))
    assert read_eof(f) is None


def test_read_eof_skips_files_that_do_not_parse(tmp_path):
    f = tmp_path / "x.EOF"
    f.write_text("<not xml")
    assert read_eof(f) is None
    f.write_text((FIXTURES / "eof" / EOF_NAME).read_text().replace(">016<", ">___<"))
    assert read_eof(f) is None


def test_one_record_per_frame_prefers_nominal_then_longer():
    recs = [rec("MERGED", 25, "a"), rec("NOMINAL", 21, "b"), rec("NOMINAL", 19, "c")]   # same swath, frame, cycle
    assert one_record_per_frame(recs)[("S3", 16, 1)]["file"] == "b"


def test_frame_footprint_starts_south_when_ascending():
    r = {"start": "2026-10-27T23:56:53.000000", "stop": "2026-10-27T23:57:14.000000", "ops_start": 10.0}
    # T0 = 2026-10-27T23:56:42Z: the frame is 11 to 32 s into a 117 s RAW_0S
    assert frame_footprint(FOOT, T0, T0 + timedelta(seconds=117), r).bounds[3] < 9.0
    assert frame_footprint(FOOT, T0, T0 + timedelta(seconds=117), r | {"ops_start": 170.0}).bounds[1] > 10.0


def test_scs_footprint_reads_lat_lon_pairs(tmp_path):
    d = tmp_path / "BIO_S3_SCS__1S_X" / "annotation"
    d.mkdir(parents=True)
    shutil.copy(FIXTURES / "scs" / "annotation.xml", d / "bio_s3_scs__1s_x_annot.xml")
    assert scs_footprint(d.parent).bounds == pytest.approx((-79.70, 9.10, -79.60, 9.20))
    assert scs_footprint(tmp_path) is None


def scs_with_footprint(tmp_path, text):
    d = tmp_path / "BIO_S3_SCS__1S_X" / "annotation"
    d.mkdir(parents=True)
    xml = (FIXTURES / "scs" / "annotation.xml").read_text()
    footprint = "9.10 -79.70 9.10 -79.60 9.20 -79.60 9.20 -79.70"
    (d / "bio_s3_scs__1s_x_annot.xml").write_text(xml.replace(footprint, text))
    return d.parent


def test_scs_footprint_garbage_text_is_none(tmp_path):
    assert scs_footprint(scs_with_footprint(tmp_path, "9.10 abc 9.10 -79.60 9.20 -79.60")) is None


def test_scs_footprint_two_pairs_is_none(tmp_path):
    assert scs_footprint(scs_with_footprint(tmp_path, "9.10 -79.70 9.20 -79.60")) is None


def test_scs_footprint_null_footprint_is_none(tmp_path):
    assert scs_footprint(scs_with_footprint(tmp_path, "0 0 0 0 0 0 0 0")) is None


def test_scs_footprint_crossing_the_date_line_is_none(tmp_path):
    # a frame from 179.8E to 179.7W would wrap into a band round the globe: no usable polygon
    assert scs_footprint(scs_with_footprint(tmp_path, "-16.5 179.8 -16.5 -179.7 -16.3 -179.7 -16.3 179.8")) is None


def test_scs_footprint_zero_area_is_none(tmp_path):
    assert scs_footprint(scs_with_footprint(tmp_path, "9.1 -79.7 9.1 -79.6 9.1 -79.5")) is None


def test_read_valid_time(tmp_path):
    shutil.copy(FIXTURES / "raw0s" / "annotation.xml", tmp_path / "bio_s3_raw__0s_x.xml")
    assert read_valid_time(tmp_path) == ("2026-10-27T23:56:42.000000", "2026-10-27T23:58:36.000000")


@pytest.mark.parametrize("begin,end", [("", "2026-10-27T23:58:36"), ("2026-10-27T23:56:42", "x"), (None, None)])
def test_read_valid_time_bad_time_is_a_value_error_naming_the_file(tmp_path, begin, end):
    b = f"<gml:beginPosition>{begin}</gml:beginPosition>" if begin is not None else ""
    e = f"<gml:endPosition>{end}</gml:endPosition>" if end is not None else ""
    (tmp_path / "a.xml").write_text('<eop:E xmlns:eop="urn:e" xmlns:om="urn:o" xmlns:gml="urn:g"><om:validTime>'
                                    f"<gml:TimePeriod>{b}{e}</gml:TimePeriod></om:validTime></eop:E>")
    with pytest.raises(ValueError, match="a.xml"):
        read_valid_time(tmp_path)
