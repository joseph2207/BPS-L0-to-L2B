"""ESA's fixes from BPS 4.5.0 (L2B quick-looks, arepytools 1.9 date calls), applied to the BPS 4.4.x envs at build time."""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from bpsrun import bpsfixes
from bpsrun.bpsfixes import FIXES, apply, fixes_for

LABELS = ["L2B FH quick-look mask (from BPS 4.5.0)", "L2B FD quick-look masks (from BPS 4.5.0)",
          "L1 framing orbit times (from BPS 4.5.0)", "L1 product orbit times (from BPS 4.5.0)",
          "stack calibration Doppler time (from BPS 4.5.0)"]
# arepytools 1.9.0 (perseo_core 1.0.0) took these PreciseDateTime methods out; BPS 4.4.x allows any arepytools >= 1.8.1
REMOVED = re.compile(r"\.(set_now|set_from_sec85|set_from_utc_string|set_from_numeric_datetime|set_from_isoformat)\(")


def fake_env(root: Path, name: str, before=True) -> Path:
    env = root / name
    for _, _, rel, old, new, times in FIXES:
        f = env / "lib" / "python3.12" / "site-packages" / "bps" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("import numpy as np\n\n" + "\n".join([old if before else new] * times) + "\n        return 1\n")
        (f.parent / "__pycache__").mkdir(exist_ok=True)
        (f.parent / "__pycache__" / f"{f.stem}.cpython-312.pyc").write_bytes(b"old")
    return env


def bps_file(env: Path, rel: str) -> Path:
    return env / "lib" / "python3.12" / "site-packages" / "bps" / rel


def test_fixes_are_for_44x_only():
    assert [f[0] for f in fixes_for("4.4.2")] == [f[0] for f in fixes_for("4.4.5")] == [
        "L2B FH quick-look mask", "L2B FD quick-look masks", "L1 framing orbit times", "L1 product orbit times",
        "stack calibration Doppler time"]
    assert fixes_for("4.5.0") == fixes_for("4.10.0") == []


def test_apply_replaces_the_code_once(tmp_path):
    env = fake_env(tmp_path, "bps-4.4.4")
    assert apply(env, "4.4.4") == LABELS
    for _, _, rel, old, new, times in FIXES:
        f = bps_file(env, rel)
        assert f.read_text() == "import numpy as np\n\n" + "\n".join([new] * times) + "\n        return 1\n"
        assert not list((f.parent / "__pycache__").glob("*.pyc"))  # no stale bytecode
    assert apply(env, "4.4.4") == LABELS  # already fixed: nothing changes
    assert bps_file(env, FIXES[0][2]).read_text().count(FIXES[0][4]) == 1


def test_apply_fails_when_a_place_is_missing(tmp_path):
    # the framing orbit reader calls the removed date method in 4 places: 3 of them is not the code expected
    env = fake_env(tmp_path, "bps-4.4.4")
    name, _, rel, old, _, times = FIXES[2]
    assert (name, times) == ("L1 framing orbit times", 4)
    bps_file(env, rel).write_text("\n".join([old] * 3))
    with pytest.raises(RuntimeError, match=r"^4\.4\.4: cannot apply the L1 framing orbit times fix to .*eoorbit\.py"):
        apply(env, "4.4.4")


def test_apply_leaves_450_alone(tmp_path):
    env = fake_env(tmp_path, "bps-4.5.0")
    before = bps_file(env, FIXES[0][2]).read_text()
    assert apply(env, "4.5.0") == [] and bps_file(env, FIXES[0][2]).read_text() == before


def test_apply_fails_on_unexpected_code(tmp_path):
    env = fake_env(tmp_path, "bps-4.4.4")
    bps_file(env, FIXES[1][2]).write_text("something else\n")
    with pytest.raises(RuntimeError, match=r"^4\.4\.4: cannot apply the L2B FD quick-look masks fix to .*"
                                           r"fd_commands\.py: its code is not the one expected"):
        apply(env, "4.4.4")
    with pytest.raises(RuntimeError, match=r"^4\.4\.4: no BPS package in "):
        apply(tmp_path / "empty", "4.4.4")


def test_apply_to_hardlinked_envs(tmp_path):
    # the image's envs share identical files as hardlinks: fixing one env must not touch another
    a, b = fake_env(tmp_path, "bps-4.4.4"), fake_env(tmp_path, "bps-4.4.5")
    for _, _, rel, *_ in FIXES:
        os.unlink(bps_file(b, rel))
        os.link(bps_file(a, rel), bps_file(b, rel))
    assert apply(a, "4.4.4") == LABELS
    assert FIXES[0][3] in bps_file(b, FIXES[0][2]).read_text()  # b still has its own, unfixed file
    assert apply(b, "4.4.5") == LABELS


def test_installed_envs_have_the_fixes(manifest):
    for version, info in manifest["versions"].items():
        env = Path(info["bin"]).parent
        assert info.get("fixes", []) == [bpsfixes.label(f) for f in fixes_for(version)], version
        for _, _, rel, old, new, times in fixes_for(version):
            text = bps_file(env, rel).read_text()
            assert text.count(new) == times and old not in text, (version, rel)
            compile(text, str(bps_file(env, rel)), "exec")  # still valid Python (BPS envs run 3.12)


def test_the_fixes_are_esas_own_code(manifest):
    # the code each fix puts in is in BPS's release that fixed it, as it is
    for _, fixed_in, rel, _, new, times in FIXES:
        env = Path(manifest["versions"][fixed_in]["bin"]).parent
        assert bps_file(env, rel).read_text().count(new) == times, (fixed_in, rel)


# Runs in a BPS env: BPS's own 4.4.x quick-look writers, with the mask computed by the code before
# and after the fix, for a tile with 18 L2A inputs (as on ESA MAAP Processing) and with 1.
WRITERS = r'''
import json, sys, tempfile, textwrap
from pathlib import Path
from types import SimpleNamespace as NS
import numpy as np
from bps.transcoder.sarproduct import biomass_l2bfdproduct_writer as FDW, biomass_l2bfhproduct_writer as FHW

code, H = json.loads(sys.stdin.read()), 1201


def run(W, snippet, data):
    ns = {"np": np, "data_3d_mat_dict": data, "INT_NODATA_VALUE": W.INT_NODATA_VALUE,
          "AVERAGING_FACTOR_QUICKLOOKS": W.AVERAGING_FACTOR_QUICKLOOKS,
          "DECIMATION_FACTOR_QUICKLOOKS": W.DECIMATION_FACTOR_QUICKLOOKS}
    exec(textwrap.dedent(snippet), ns)
    return ns


def fh(snippet, n, out):
    stack = np.ones((H, H, n), np.float32)
    stack[:300, :, 0] = np.nan
    w = object.__new__(FHW.BIOMASSL2bFHProductWriter)
    w.footprint_mask_for_quicklooks = run(FHW, snippet, {"fh": stack})["footprint_mask_for_quicklooks"]
    one = lambda: np.ones((H, H), np.float32)
    w.product = NS(measurement=NS(data_dict={
        "fh": one(), "quality": one(), "heat_map": one(), "bps_fnf": np.ones((H, H, 1), np.uint8),
        "acquisition_id_image": np.ones((H, H, n), np.uint8)}))
    w.product_structure = NS(quicklook_files=[f"{out}/BIO_FP_FH__L2B_T_G01_TN04E010_B300_{k}_ql.png"
                                              for k in ("fh", "fhquality", "bps_fnf", "heat_map")])
    w._write_quicklook_files()


def fd(snippet, n, out):
    stack = np.ones((H, H, n), np.float32)
    stack[:300, :, 0] = np.nan
    cfm = np.ones((H, H, n), np.uint8)
    cfm[:300, :, 0] = FDW.INT_NODATA_VALUE
    ns = run(FDW, snippet, {"fd": stack, "cfm": cfm})
    w = object.__new__(FDW.BIOMASSL2bFDProductWriter)
    w.footprint_masks_for_quicklooks = ns["footprint_masks_for_quicklooks"]
    one = lambda: np.ones((H, H), np.float32)
    w.product = NS(measurement=NS(data_dict={
        "fd": np.ones((H, H), np.uint8), "cfm": np.ones((H, H), np.uint8), "probability_ofchange": one(),
        "heat_map": {"heat_map_contributing": one(), "heat_map_agreeing": one()}}))
    w.product_structure = NS(quicklook_files=[f"{out}/BIO_FP_FD__L2B_T_G01_TN04E010_B300_{k}_ql.png"
                                              for k in ("fd", "cfm", "probability", "heat_map")])
    w._write_quicklook_files()


res = {}
for kind, write in (("fh", fh), ("fd", fd)):
    for when in ("before", "after"):
        for n in (18, 1):
            with tempfile.TemporaryDirectory() as out:
                try:
                    write(code[f"{kind}_{when}"], n, out)
                    res[f"{kind} {when} {n}"] = f"{len(list(Path(out).glob('*.png')))} png"
                except Exception as e:
                    res[f"{kind} {when} {n}"] = f"{type(e).__name__}: {e}"
print(json.dumps(res))
'''


@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5"])
def test_44x_quicklook_writers(manifest, version):
    fh, fd = FIXES[:2]
    code = {"fh_before": fh[3], "fh_after": fh[4], "fd_before": fd[3], "fd_after": fd[4]}
    py = Path(manifest["versions"][version]["bin"]) / "python"
    r = subprocess.run([str(py), "-I", "-c", WRITERS], input=json.dumps(code), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    broadcast = "ValueError: could not broadcast input array from shape (601,601,18) into shape (601,601)"
    assert json.loads(r.stdout) == {  # the error of the job on ESA MAAP Processing, then none
        "fh before 18": broadcast, "fh before 1": "4 png", "fh after 18": "4 png", "fh after 1": "4 png",
        "fd before 18": broadcast, "fd before 1": "6 png", "fd after 18": "6 png", "fd after 1": "6 png"}


def test_no_bps_code_calls_a_date_method_arepytools_19_removed(manifest):
    # every installed version, fixes in: BPS 4.4.x stopped in L1 framing on ESA MAAP Processing with
    # "AttributeError: 'PreciseDateTime' object has no attribute 'set_from_utc_string'"
    for version, info in manifest["versions"].items():
        bps = next((Path(info["bin"]).parent / "lib").glob("python3*/site-packages/bps"))
        calls = [f"{f.relative_to(bps)}:{n}" for f in sorted(bps.rglob("*.py"))
                 for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1) if REMOVED.search(line)]
        assert calls == [], version


# Runs in a BPS env: BPS's own 4.4.x orbit readers (L1 framing, L1 product) on an AUX_ORB file, with the
# code before and after the fix, on the env's arepytools (1.9.0).
ORBITS = r"""
import importlib.util, json, sys, tempfile, types
from pathlib import Path

fixes = json.loads(sys.stdin.read())
osv = ("<OSV><TAI>TAI={0}</TAI><UTC>UTC={0}</UTC><UT1>UT1={0}</UT1><Absolute_Orbit>+08123</Absolute_Orbit>"
       + "".join(f'<{k} unit="m">1.0</{k}>' for k in ("X", "Y", "Z"))
       + "".join(f'<{k} unit="m/s">1.0</{k}>' for k in ("VX", "VY", "VZ")) + "<Quality>0000000000000</Quality></OSV>")
eof = ("<Earth_Observation_File><Earth_Observation_Header><Fixed_Header>"
       "<File_Name>BIO_AUX_ORB____20260510T220000_20260511T220000_01_DR96NI</File_Name>"
       "<File_Description>Restituted orbit</File_Description><Notes></Notes><Mission>BIOMASS</Mission>"
       "<File_Class>OPER</File_Class><File_Type>AUX_RESORB</File_Type><Validity_Period>"
       "<Validity_Start>UTC=2026-05-10T22:00:00</Validity_Start><Validity_Stop>UTC=2026-05-11T22:00:00</Validity_Stop>"
       "</Validity_Period><File_Version>0001</File_Version><EOFFS_Version>3.0</EOFFS_Version><Source>"
       "<System>FOS</System><Creator>FOS</Creator><Creator_Version>1.0</Creator_Version>"
       "<Creation_Date>UTC=2026-05-11T23:00:00</Creation_Date></Source></Fixed_Header><Variable_Header>"
       "<Ref_Frame>EARTH_FIXED</Ref_Frame><Time_Reference>UTC</Time_Reference></Variable_Header>"
       '</Earth_Observation_Header><Data_Block type="xml"><List_of_OSVs count="2">'
       + osv.format("2026-05-11T05:07:50.000000") + osv.format("2026-05-11T05:08:00.500000")
       + "</List_of_OSVs></Data_Block></Earth_Observation_File>")
res = {}
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "BIO_AUX_ORB____20260510T220000_20260511T220000_01_DR96NI.EOF"
    f.write_text(eof)
    for module, (old, new) in fixes.items():
        path = importlib.util.find_spec(module).origin
        src = Path(path).read_text()
        before = src if old in src else src.replace(new, old)  # the image's envs have the fix in already
        for when, text in (("before", before), ("after", before.replace(old, new))):
            mod = sys.modules[f"{module}_{when}"] = types.ModuleType(f"{module}_{when}")  # dataclasses need it
            exec(compile(text, path, "exec"), mod.__dict__)
            try:
                o = mod.EOOrbit(str(f))
                res[f"{module} {when}"] = [str(o.start_time), str(o.stop_time), str(o.reference_time),
                                           float(o.delta_time)]
            except Exception as e:
                res[f"{module} {when}"] = f"{type(e).__name__}: {e}"
print(json.dumps(res))
"""


@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5"])
def test_44x_orbit_readers(manifest, version):
    readers = {"bps." + f[2][:-3].replace("/", "."): (f[3], f[4]) for f in FIXES[2:4]}
    py = Path(manifest["versions"][version]["bin"]) / "python"
    r = subprocess.run([str(py), "-I", "-c", ORBITS], input=json.dumps(readers), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    error = "AttributeError: 'PreciseDateTime' object has no attribute 'set_from_utc_string'"
    times = ["10-MAY-2026 22:00:00.000000000000", "11-MAY-2026 22:00:00.000000000000",
             "11-MAY-2026 05:07:50.000000000000", 10.5]
    assert json.loads(r.stdout) == {  # the error of the job on ESA MAAP Processing, then the file's times
        "bps.l1_framing_processor.orbit.eoorbit before": error, "bps.l1_framing_processor.orbit.eoorbit after": times,
        "bps.transcoder.orbit.eoorbit before": error, "bps.transcoder.orbit.eoorbit after": times}
