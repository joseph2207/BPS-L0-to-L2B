"""ESA's fixes from later BPS releases, applied to older BPS envs when the image is built (bpsrun.buildcheck).

BPS 4.4.x stops at the end of L2B FH and FD when a tile has more than one L2A input: the mask that makes
the quick-look PNGs transparent outside the data keeps one layer per input, and writing it fails with
"could not broadcast input array from shape (601,601,18) into shape (601,601)". BPS 4.5.0 fixed it by
merging the layers (a pixel is shown when any input covers it). The code below is BPS's own, copied from
4.4.4 and 4.5.0; only that mask changes, so the measurement and annotation files are as before.

BPS 4.4.x reads dates with PreciseDateTime().set_from_utc_string, which arepytools 1.9.0 (perseo_core 1.0.0) took
out. BPS 4.4.x accepts any arepytools from 1.8.1, so its envs have 1.9.0, and L1 framing stopped with
"'PreciseDateTime' object has no attribute 'set_from_utc_string'". BPS 4.5.0 calls PreciseDateTime.from_utc_string,
which gives the same times (arepytools 1.8.1's set_from_utc_string and 1.9.0's from_utc_string, on every date
format these 8 calls read); the 4.4.x orbit readers and stack calibration make the same change.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

FH_BEFORE = """\
        # Footprint mask for quick looks transparency
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            fh_for_footprint = data_3d_mat_dict["fh"].squeeze()[
                ::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS
            ]
        else:
            fh_for_footprint = data_3d_mat_dict["fh"].squeeze()
        footprint_mask_for_quicklooks = np.logical_not(np.isnan(fh_for_footprint))
"""
FH_AFTER = """\
        # Footprint mask for quick looks transparency
        fh_for_footprint = data_3d_mat_dict["fh"]
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            fh_for_footprint = data_3d_mat_dict["fh"][::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS]
        footprint_mask_for_quicklooks = np.logical_not(np.isnan(fh_for_footprint)).any(axis=-1)
"""

FD_BEFORE = """\
        # Footprint mask for quick looks transparency
        footprint_masks_for_quicklooks = {}
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            fd_for_footprint = data_3d_mat_dict["fd"].squeeze()[
                ::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS
            ]
        else:
            fd_for_footprint = data_3d_mat_dict["dh"].squeeze()
        footprint_masks_for_quicklooks["data_mask"] = np.logical_not(np.isnan(fd_for_footprint))

        # Footprint mask for quick looks transparency
        cfm_no_data_value_mask = data_3d_mat_dict["cfm"].squeeze() == INT_NODATA_VALUE
        cfm_for_footprint = data_3d_mat_dict["cfm"].squeeze().astype(np.float32)
        cfm_for_footprint[cfm_no_data_value_mask] = np.nan
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            cfm_for_footprint = cfm_for_footprint[::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS]
        footprint_masks_for_quicklooks["cfm_mask"] = np.logical_not(np.isnan(cfm_for_footprint))
"""
FD_AFTER = """\
        # Footprint mask for quick looks transparency
        footprint_masks_for_quicklooks = {}
        fd_for_footprint = data_3d_mat_dict["fd"]
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            fd_for_footprint = data_3d_mat_dict["fd"][::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS]
        footprint_masks_for_quicklooks["data_mask"] = np.logical_not(np.isnan(fd_for_footprint)).any(axis=-1)

        # Footprint mask for quick looks transparency
        cfm_no_data_value_mask = data_3d_mat_dict["cfm"] == INT_NODATA_VALUE
        cfm_for_footprint = data_3d_mat_dict["cfm"].astype(np.float32)
        cfm_for_footprint[cfm_no_data_value_mask] = np.nan
        if AVERAGING_FACTOR_QUICKLOOKS > 1:
            cfm_for_footprint = cfm_for_footprint[::DECIMATION_FACTOR_QUICKLOOKS, ::DECIMATION_FACTOR_QUICKLOOKS]
        footprint_masks_for_quicklooks["cfm_mask"] = np.logical_not(np.isnan(cfm_for_footprint)).any(axis=-1)
"""

DATE_BEFORE, DATE_AFTER = "PreciseDateTime().set_from_utc_string(", "PreciseDateTime.from_utc_string("

FIXES = [  # (what, first BPS release with ESA's fix, file under bps/, code before, code after, places in the file)
    ("L2B FH quick-look mask", "4.5.0", "l2b_fh_processor/fh/fh_commands.py", FH_BEFORE, FH_AFTER, 1),
    ("L2B FD quick-look masks", "4.5.0", "l2b_fd_processor/fd/fd_commands.py", FD_BEFORE, FD_AFTER, 1),
    ("L1 framing orbit times", "4.5.0", "l1_framing_processor/orbit/eoorbit.py", DATE_BEFORE, DATE_AFTER, 4),
    ("L1 product orbit times", "4.5.0", "transcoder/orbit/eoorbit.py", DATE_BEFORE, DATE_AFTER, 3),
    ("stack calibration Doppler time", "4.5.0", "stack_cal_processor/input_manager.py", DATE_BEFORE, DATE_AFTER, 1),
]


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def fixes_for(version: str) -> list[tuple]:
    return [f for f in FIXES if _key(version) < _key(f[1])]


def label(fix: tuple) -> str:
    return f"{fix[0]} (from BPS {fix[1]})"


def apply(env: Path, version: str) -> list[str]:
    """Apply the fixes `version` needs to its env (once) and return their labels.
    Raises RuntimeError when the code to replace is not the one expected, in every place the fix names."""
    found = sorted(Path(env).glob("lib/python3*/site-packages/bps"))
    if not found:
        raise RuntimeError(f"{version}: no BPS package in {env}")
    for name, _, rel, old, new, places in fixes_for(version):
        f = found[0] / rel
        text = f.read_text() if f.is_file() else ""
        if text.count(old) == places:
            tmp = f.with_name(f.name + ".fix")
            tmp.write_text(text.replace(old, new))
            shutil.copymode(f, tmp)
            os.replace(tmp, f)  # a new file: an env that shares this one as a hardlink keeps its own
            for pyc in (f.parent / "__pycache__").glob(f"{f.stem}.*.pyc"):
                pyc.unlink()  # compiled from the old code
        elif text.count(new) != places:
            raise RuntimeError(f"{version}: cannot apply the {name} fix to {f}: "
                               "its code is not the one expected")
    return [label(fix) for fix in fixes_for(version)]
