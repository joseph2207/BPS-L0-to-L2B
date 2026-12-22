"""Read AUX_INS, AUX_PP1 and AUX_PPS, and find the FNF product, with a BPS version's own code.
Two sides in one file: the orchestrator imports read_aux, which runs this file as a script with that
version's python (-I: only the standard library and `bps` are importable there)."""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

INS_SCHEMA = "3.7.0"


def _v(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


def ins_schema_error(version: str, schema_version: str | None) -> str | None:
    """4.5.0 and later need schemaVersion="3.7.0" on the instrument file's root; older versions need none."""
    if _v(version) >= (4, 5, 0):
        if schema_version != INS_SCHEMA:
            return f'BPS {version} needs schemaVersion="{INS_SCHEMA}" on the instrument file, found {schema_version!r}'
    elif schema_version is not None:
        return f"BPS {version} reads the old instrument format, found schemaVersion={schema_version!r}"
    return None


def read_aux(python: Path, kind: str, product: Path, version: str, dem_root: Path | None = None) -> dict:
    """Run this file under python (a BPS env's) and return its JSON answer."""
    from bpsrun import versions  # orchestrator side only
    cmd = [str(python), "-I", str(Path(__file__).resolve()), kind, str(product), version]
    if dem_root is not None:
        cmd.append(str(dem_root))
    p = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=versions.bps_env(Path(python).parent.parent))
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        err = [ln for ln in p.stderr.strip().splitlines() if ln.strip()]
        return {"ok": False, "error": err[-1] if err else f"exit {p.returncode} without output"}


def _read_pp1(product: Path, dem_root: Path | None) -> dict:
    from bps.l1_processor.core.parsing import parse_aux_pp1
    from bps.l1_processor.processor_interface import dem_db
    from bps.l1_processor.processor_interface.aux_pp1_product import AuxPP1Product
    from bps.l1_processor.processor_interface.xsd_validation import validate_aux_pp1
    f = AuxPP1Product.from_product(product).aux_pp1_file
    validate_aux_pp1(f)
    pp1 = parse_aux_pp1(f.read_text())
    pp1.raise_if_inconsistent()
    pp1.general.height_model_fallback_flag = False
    requested = pp1.general.requested_height_model
    try:
        dem = dem_db.select_dem(SimpleNamespace(dem_database_entry_point=dem_root), pp1)
    except RuntimeError:
        missing = (f"{dem_root or '<resources>/dem'}/{dem_db._DEM_DB_SUBDIR[requested]}/"
                   f"{pp1.general.height_model_version.split()[0]}")
        return {"ok": True, "iono": pp1.is_ionospheric_calibration_enabled(), "dem": None, "dem_missing": missing}
    return {"ok": True, "iono": pp1.is_ionospheric_calibration_enabled(),
            "dem": str(dem) if dem else None, "dem_missing": None}


def _read_ins(product: Path, version: str) -> dict:
    from bps.l1_pre_processor.aux_ins.aux_ins import AuxInsProduct
    from bps.l1_pre_processor.io.parsing import parse_aux_ins
    f = AuxInsProduct.from_product(product).instrument_file
    text = f.read_text()
    parse_aux_ins(text)
    error = ins_schema_error(version, ET.fromstring(text).get("schemaVersion"))
    return {"ok": False, "error": error} if error else {"ok": True}


def _read_pps(product: Path) -> dict:
    # the calls run_stack_processor.py makes
    from bps.common.common import retrieve_aux_product_data_single_content
    from bps.stack_processor.interface.external.aux_pps import validate_aux_pps_parameters, validate_aux_pps_xsd_schema
    from bps.stack_processor.interface.external.parsing import parse_aux_pps
    f = retrieve_aux_product_data_single_content(product)
    validate_aux_pps_xsd_schema(f)
    pps = parse_aux_pps(f.read_text(encoding="utf-8"))
    validate_aux_pps_parameters(pps)
    azf, skp = pps.azimuth_spectral_filtering, pps.skp_phase_calibration
    return {"ok": True, "azf": azf.azimuth_spectral_filtering_flag, "azf32": azf.use_32bit_flag,
            "skp": skp.skp_phase_estimation_flag, "skp32": skp.use_32bit_flag}


def _read_fnf(folder: Path) -> dict:
    from bps.common.fnf_utils import retrieve_fnf_content
    fnf = retrieve_fnf_content(folder)
    return {"ok": True, "fnf": str(fnf)} if fnf else {"ok": False, "error": f"BPS finds no FNF product in {folder}"}


def main(argv: list[str]) -> None:
    kind, product, version = argv[0], Path(argv[1]), argv[2]
    dem_root = Path(argv[3]) if len(argv) > 3 else None
    try:
        if kind == "AUX_PP1___":
            out = _read_pp1(product, dem_root)
        elif kind == "AUX_PPS___":
            out = _read_pps(product)
        elif kind == "FNF":
            out = _read_fnf(product)
        else:
            out = _read_ins(product, version)
    except ImportError as e:  # this version has no such reader
        out = {"ok": False, "import_error": f"{type(e).__name__}: {e}"}
    except Exception as e:  # BPS refuses the file: say why, never crash
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1:])
