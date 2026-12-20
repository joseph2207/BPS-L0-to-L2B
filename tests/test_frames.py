import pytest
from shapely.geometry import MultiPolygon, box

from bpsrun.frames import estimate_frames, slice_footprint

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
