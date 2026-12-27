import errno
import io
import json
import os
import shutil
import signal
import subprocess
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import __main__ as cli
from bpsrun import download, plan as plan_mod, preflight, runner, tiffrun
from bpsrun.auth import AuthError, Token
from tests.test_intellect import all_bytes, report_text
from tests.test_l1run import FULL, told, units_raise
from tests.test_runner import make_plan, srv  # noqa: F401  (srv is a fixture)
from tests.test_tiffplan import esa, plan_of, raw
from tests.test_tiffrun import Step

PROPS = """aoi=POLYGON((-60.5 5.2, -60.2 5.2, -60.2 5.4, -60.5 5.4, -60.5 5.2))
bps_version=4.4.5
mission_phase=INT
desired_output=FH
token=SECRET123
baseline=02
global_coverage=2
"""


@pytest.fixture
def env(tmp_path, monkeypatch, manifest, stub_bin):
    """Paths in tmp_path, a manifest pointing at the stub processors, no network."""
    m = {"versions": {v: dict(i) for v, i in manifest["versions"].items()}, "image": {"tag": "t"}}
    m["versions"]["4.4.5"]["bin"] = str(stub_bin("4.4.5"))
    mf = tmp_path / "versions.json"
    mf.write_text(json.dumps(m))
    monkeypatch.setenv("BPSRUN_MANIFEST", str(mf))
    monkeypatch.setattr(preflight, "memory_gb", lambda: 32.0)
    monkeypatch.setattr(Token, "bearer", lambda self: "tok")
    monkeypatch.setattr(download, "BACKOFF", 0)
    monkeypatch.setattr(runner, "aux_error", lambda python, kind, product: None)  # stub AUX files
    work = tmp_path / "workDir"
    (work / "resources").mkdir(parents=True)
    for n in ("FNF", "LCM", "CAL_AB"):
        (work / "resources" / n).mkdir()
    return {"WORK_DIR": str(work), "RESOURCES_DIR": str(tmp_path / "none"),
            "work": work, "plan_calls": []}


def test_versions_table_names_the_fixes():
    m = {"versions": {"4.4.4": {"tag": "04.44", "bin": "/b4", "fixes": ["A (from BPS 4.5.0)", "B (from BPS 4.5.0)"]},
                      "4.5.0": {"tag": "04.50", "bin": "/b5", "fixes": []}}}
    assert cli._versions_table(m).splitlines() == [
        "4.4.4  04.44  /b4  with fixes: A (from BPS 4.5.0), B (from BPS 4.5.0)", "4.5.0  04.50  /b5"]


def with_plan(env, monkeypatch, plan):
    def fake(cfg, out_dir):
        env["plan_calls"].append(1)
        plan["inputs"] = cfg.public_dict()
        return plan, False
    monkeypatch.setattr(plan_mod, "load_or_build", fake)


def go(env, *args, props=PROPS):
    if props is not None:
        (env["work"] / "WPS-INPUT.properties").write_text(props)
    return cli.main(list(args), env={k: v for k, v in env.items() if k.isupper()})


def test_missing_props_writes_template(env, capsys):
    assert go(env, props=None) == 1
    assert (env["work"] / "WPS-INPUT.properties").is_file()
    out = capsys.readouterr().out
    assert "template" in out and "(my-run/WPS-INPUT.properties on your computer; if it is not " \
        "there, the -v ...:/home/worker/workDir line is missing)" in out


def test_versions(env, capsys):
    assert go(env, "versions", props=None) == 0
    out = capsys.readouterr().out
    assert [line.split()[:2] for line in out.splitlines()] == [
        ["4.4.2", "04.42"], ["4.4.3", "04.43"], ["4.4.4", "04.44"], ["4.4.5", "04.45"], ["4.5.0", "04.50"]]


def test_bad_input_exit1_fast(env, monkeypatch, capsys):
    with_plan(env, monkeypatch, {})
    assert go(env, props=PROPS.replace("4.4.5", "4.9.9")) == 1
    assert "not installed" in capsys.readouterr().out and not env["plan_calls"]


def test_check_stops_after_preflight(env, monkeypatch):
    with_plan(env, monkeypatch, {})
    assert go(env, "check") == 0 and not env["plan_calls"]


def test_the_area_is_named_before_the_inputs(env, capsys):
    aoi = "POLYGON((-48.6 -3.4, -48.5 -3.4, -48.5 -3.3, -48.6 -3.3, -48.6 -3.4))"
    assert go(env, "check", props=PROPS.replace(PROPS.splitlines()[0], f"aoi={aoi}")) == 0
    said = capsys.readouterr().out
    assert said.index("Area: centre 3.350 S, 48.550 W, 11.11 x 11.13 km\n") < said.index("Inputs: ")
    assert cli._where(box(112.28, -0.15, 113.18, 0.74)) == "centre 0.295 N, 112.730 E, 100.19 x 99.07 km"
    assert cli._where(box(-179.9, 0, 179.9, 1)) == "on both sides of the 180th meridian"


def test_a_run_removes_the_report_of_an_earlier_run(env, monkeypatch, srv):
    with_plan(env, monkeypatch, make_plan(srv))
    report = env["work"] / "outDir" / "run_report.json"
    report.parent.mkdir()
    report.write_text("old")
    assert go(env, "check") == 0 and go(env, "plan") == 0 and go(env, props=PROPS + "plan_only=true\n") == 0
    assert go(env, props=PROPS.replace("4.4.5", "4.9.9")) == 1
    assert report.read_text() == "old"

    def refused(self):
        raise AuthError("Your MAAP token is invalid or expired (HTTP 400).")
    monkeypatch.setattr(Token, "bearer", refused)
    assert go(env) == 1 and not report.exists()


def test_check_logs_the_bps_fixes(env, monkeypatch, capsys):
    with_plan(env, monkeypatch, {})
    assert go(env, "check") == 0
    line = ("BPS 4.4.5 includes ESA's fixes from a later BPS release: "
            "L2B FH quick-look mask (from BPS 4.5.0), L2B FD quick-look masks (from BPS 4.5.0), "
            "L1 framing orbit times (from BPS 4.5.0), L1 product orbit times (from BPS 4.5.0), "
            "stack calibration Doppler time (from BPS 4.5.0)")
    assert line in capsys.readouterr().out and line in (env["work"] / "outDir" / "run.log").read_text()


def test_plan_only_no_download(env, monkeypatch, srv):
    with_plan(env, monkeypatch, make_plan(srv))
    assert go(env, "plan") == 0 and env["plan_calls"] and not srv.hits
    assert go(env, props=PROPS + "plan_only=true\n") == 0 and not srv.hits


def test_full_run_exit0(env, monkeypatch, srv, capsys):
    with_plan(env, monkeypatch, make_plan(srv))
    assert go(env) == 0
    out = capsys.readouterr().out
    assert "N05W061: done" in out and "SECRET123" not in out
    log = (env["work"] / "outDir" / "run.log").read_text()
    assert "----- run " in log and "SECRET123" not in log and "04.45" in log
    assert (env["work"] / "outDir" / "run_report.json").is_file()


def test_all_no_data_says_nothing_was_made(env, monkeypatch, srv, capsys):
    monkeypatch.setenv("STUB_NO_OUTPUT", "1")
    with_plan(env, monkeypatch, make_plan(srv))
    assert go(env) == 0
    assert "No product was made: every tile is no_data." in capsys.readouterr().out


def test_unexpected_error_hides_traceback(env, monkeypatch, capsys):
    def boom(cfg, out_dir):
        raise ZeroDivisionError("secret detail")
    monkeypatch.setattr(plan_mod, "load_or_build", boom)
    assert go(env) == 1
    assert "secret detail" not in capsys.readouterr().out
    assert "ZeroDivisionError" in (env["work"] / "outDir" / "run.log").read_text()


def test_template_dir_not_writable_shows_user_hint(env, monkeypatch, capsys):
    def denied(*dirs):
        raise preflight.PreflightError('Folder x is not writable. Add --user "$(id -u):$(id -g)".')
    monkeypatch.setattr(preflight, "check_writable", denied)
    assert go(env, props=None) == 1
    assert "--user" in capsys.readouterr().out


def test_props_is_directory(env, capsys):
    (env["work"] / "WPS-INPUT.properties").mkdir()
    assert go(env, props=None) == 1
    out = capsys.readouterr().out
    assert "is a folder" in out and "my-run:/home/worker/workDir" in out


def test_error_before_logging_does_not_claim_run_log(env, monkeypatch, capsys):
    def boom(*a):
        raise PermissionError(13, "Permission denied", "/x/y")
    monkeypatch.setattr(preflight, "check_writable", boom)
    assert go(env) == 1
    cap = capsys.readouterr()
    assert "run.log" not in cap.out and "PermissionError: Permission denied: /x/y" in cap.out
    assert "Traceback" in cap.err


def test_error_after_logging_setup_reaches_run_log(env, monkeypatch, capsys):
    def boom():
        raise RuntimeError("boom")
    monkeypatch.setattr(preflight, "cpus", boom)
    assert go(env) == 1
    assert "see outDir/run.log" in capsys.readouterr().out
    assert "RuntimeError: boom" in (env["work"] / "outDir" / "run.log").read_text()


def test_sigterm(env, monkeypatch, srv):
    with_plan(env, monkeypatch, make_plan(srv))
    part = env["work"] / "inDir" / "L1C" / "STACK_A" / "x.part"

    def killed(*a):
        part.write_text("x")
        os.kill(os.getpid(), signal.SIGTERM)

    def hard(code):
        raise SystemExit(code)

    monkeypatch.setattr(runner, "run_processor", killed)
    monkeypatch.setattr(cli, "_hard_exit", hard)
    with pytest.raises(SystemExit) as e:
        go(env)
    assert e.value.code == 130 and not part.exists()
    assert "Stopped. Rerun" in (env["work"] / "outDir" / "run.log").read_text()


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])
def test_disk_full_is_plain(env, monkeypatch, capsys, code):
    def full(cfg, out_dir):
        raise OSError(code, os.strerror(code), "/w/inDir/L1C/x.zip.part")

    def hard(c):
        raise SystemExit(c)
    monkeypatch.setattr(plan_mod, "load_or_build", full)
    monkeypatch.setattr(cli, "_hard_exit", hard)  # the prefetch thread must not hold the exit
    l1c = env["work"] / "inDir" / "L1C" / "STACK_A"
    l1c.mkdir(parents=True)
    (l1c / "x.zip").write_text("x")
    with pytest.raises(SystemExit) as e:
        go(env)
    out = capsys.readouterr().out
    assert e.value.code == 1 and "Unexpected" not in out
    assert "The disk is full (writing /w/inDir/L1C/x.zip.part)" in out and "finished work is kept" in out
    assert (l1c / "x.zip").is_file()  # locally the downloads are kept for the rerun


def test_resources_in_work_folder(env):
    # Intellect keeps the resources in the work folder itself, in lower case (work/fnf)
    (env["work"] / "resources" / "FNF").rename(env["work"] / "fnf")
    assert go(env, "check") == 0
    assert f"Resources: FNF={env['work'] / 'fnf'}" in (env["work"] / "outDir" / "run.log").read_text()


def test_agb_resources_in_work_folder(env, monkeypatch):
    # as on ESA MAAP Processing: work/fnf, work/lcm and work/cal_ab, each AUX product folder inside
    monkeypatch.setattr(preflight, "memory_gb", lambda: 64.0)
    w = env["work"]
    lcm = w / "lcm" / "BIO_AUX_L2_LCM_20200101T000000_20201231T000000_AFRS00"
    cal = w / "cal_ab" / "BIO_AUX_CAL_AB_20190417T000000_20230316T000000_AFRS01"
    for d in (w / "fnf", lcm, cal):
        d.mkdir(parents=True)
    for n in ("FNF", "LCM", "CAL_AB"):
        (w / "resources" / n).rmdir()
    assert go(env, "check", props=PROPS.replace("desired_output=FH", "desired_output=AGB")) == 0
    assert f"Resources: FNF={w / 'fnf'}, LCM={lcm}, CAL_AB={cal}" in (w / "outDir" / "run.log").read_text()


def test_fstep_inputs_file_is_used(env):
    # the Insula docs name the job's inputs file FSTEP-WPS-INPUT.properties
    (env["work"] / "FSTEP-WPS-INPUT.properties").write_text(PROPS)
    assert go(env, "check", props=None) == 0
    assert not (env["work"] / "WPS-INPUT.properties").exists()  # no template written


def test_wps_props_wins_over_fstep(env):
    (env["work"] / "FSTEP-WPS-INPUT.properties").write_text("broken")
    assert go(env, "check") == 0


def _report_products(work):
    rep = json.loads((work / "outDir" / "run_report.json").read_text())
    return [p for t in rep["targets"] if t["status"] == "done" for p in t["products"]]


def test_intellect_full_run_exports(env, monkeypatch, srv, capsys):
    with_plan(env, monkeypatch, make_plan(srv))
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env) == 0
    out = env["work"] / "outDir"
    zips = sorted(p.name for p in (out / "products").glob("*.zip"))
    assert zips and zips == sorted(Path(p).name + ".zip" for p in _report_products(env["work"]))
    assert "bpsrun: BPS 4.4.5" in report_text(out) and json.loads(report_text(out, "run_report.json"))["targets"]
    assert f"Saved {len(zips)} product{'' if len(zips) == 1 else 's'} to outDir/products and the report " \
        "to outDir/report/BPS_report_" in capsys.readouterr().out


def test_intellect_failed_run_still_exports_log(env, monkeypatch):
    monkeypatch.setattr(preflight, "memory_gb", lambda: 8.0)
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env) == 1
    assert "8.0 GB" in report_text(env["work"] / "outDir")


def test_intellect_export_error_keeps_exit_code(env, monkeypatch, srv, capsys):
    def boom(out_dir):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr("bpsrun.intellect.export_outputs", boom)
    with_plan(env, monkeypatch, make_plan(srv))
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env) == 0
    msg = "Could not save the Intellect outputs: [Errno 28] No space left on device"
    assert msg in capsys.readouterr().out
    assert msg in report_text(env["work"] / "outDir")  # the small report zip is tried again, with the reason


def test_no_export_without_switch(env, monkeypatch, srv):
    with_plan(env, monkeypatch, make_plan(srv))
    assert go(env) == 0
    out = env["work"] / "outDir"
    assert not (out / "products").exists() and not (out / "report").exists()


def test_intellect_bad_input_reason_is_saved(env):
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env, props=PROPS.replace("POLYGON((-60.5", "POLYGON((x")) == 1
    out = env["work"] / "outDir"
    assert "aoi is not valid WKT" in report_text(out)
    assert not any(b"SECRET123" in b for b in all_bytes(out))


def test_intellect_no_saved_message_without_log(env, capsys):
    env["INTELLECT_OUTPUTS"] = "1"
    (env["work"] / "outDir").mkdir()  # the platform may create it before the job starts
    assert go(env, props=None) == 1
    assert "Saved" not in capsys.readouterr().out


def test_intellect_export_error_is_in_report_log(env, monkeypatch, srv):
    def full(folder, dest):
        raise OSError(errno.ENOSPC, "No space left on device", str(dest))
    monkeypatch.setattr("bpsrun.intellect._zip_folder", full)
    with_plan(env, monkeypatch, make_plan(srv))
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env) == 0
    out = env["work"] / "outDir"
    assert "Could not save the Intellect outputs: [Errno 28] No space left on device" in report_text(out)
    assert not list((out / "products").iterdir())  # no half-written zip


def test_intellect_disk_full_saves_report(env, monkeypatch):
    l1c = env["work"] / "inDir" / "L1C" / "STACK_A"
    l1c.mkdir(parents=True)
    (l1c / "x.zip").write_text("x")
    out = env["work"] / "outDir"
    seen = {}
    others = [env["work"] / "inDir" / "L0", env["work"] / "inDir" / "L1A", env["work"] / "work"]
    for d in others:
        d.mkdir(parents=True)
        (d / "x").write_text("x")

    def full(cfg, out_dir):
        raise OSError(errno.ENOSPC, "No space left on device", "/w/inDir/L1C/x.zip.part")

    def hard(c):  # the real os._exit skips the finally: look before the process would end
        seen["log"] = report_text(out) if list(out.glob("report/*.zip")) else ""
        seen["l1c"] = l1c.exists() or any(d.exists() for d in others)
        raise SystemExit(c)
    monkeypatch.setattr(plan_mod, "load_or_build", full)
    monkeypatch.setattr(cli, "_hard_exit", hard)
    env["INTELLECT_OUTPUTS"] = "1"
    with pytest.raises(SystemExit) as e:
        go(env)
    assert e.value.code == 1 and not seen["l1c"]  # the job's folder is thrown away: room for the report
    assert "The disk is full (writing /w/inDir/L1C/x.zip.part)" in seen["log"]
    assert "finished work is kept" not in seen["log"]


# --- desired_output=L1: the whole chain against a fake catalogue and download server, with the BPS stub ---

L1_PROPS = PROPS.replace("INT", "TOMOGRAPHIC").replace("desired_output=FH", "desired_output=L1") \
                .replace("baseline=02", "baseline=01").replace("global_coverage=2", "global_coverage=1") \
                .replace("POLYGON((-60.5 5.2, -60.2 5.2, -60.2 5.4, -60.5 5.4, -60.5 5.2))",
                         "POLYGON((-79.8 9.0, -79.5 9.0, -79.5 9.3, -79.8 9.3, -79.8 9.0))")

@pytest.fixture
def l1_catalogue(env, monkeypatch):
    """Two passes of two dates, their RAW_0M and AUX, served as STAC items and as zips by one local server."""
    from bpsrun import auxread
    from tests import test_l0plan as t0
    from tests.catitems import FakeCatalogue, aux_id, item
    from tests.fakeserver import serve
    from tests.test_l1run import PASSES, VALID

    routes, hits, l0, aux = {}, [], [], {}
    with serve(routes) as base:
        def served(it, files={}):
            """files: what the product holds besides data.bin, by name."""
            pid = it["id"]
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                for name, content in ({"data.bin": "x"} | files).items():
                    z.writestr(f"{pid}/{name}", content)
            data = b.getvalue()

            def h(r):
                hits.append(pid)
                r.send_response(200)
                r.send_header("Content-Type", "application/zip")
                r.send_header("Content-Length", str(len(data)))
                r.end_headers()
                r.wfile.write(data)
            routes[("GET", f"/{pid}.zip")] = h
            it["assets"]["product"] |= {"href": f"{base}/{pid}.zip", "file:size": len(data)}
            return it

        for track, day1 in (PASSES[p] for p in sorted(PASSES)):
            for c in (1, 2):
                s = t0.raw0s(c, secs=114, day1=day1, track=track, frame=4)
                p = s["properties"]
                l0.append(served(s, {"annotation.xml": VALID.format(p["start_datetime"], p["end_datetime"])}))
                l0.append(served(t0.raw0m(c, day1=day1, track=track)))
                d = (day1 + timedelta(days=3 * (c - 1))).strftime("%Y%m%d")
                for t in ("AUX_ORB___", "AUX_ATT___", "AUX_TEC___"):
                    a = item(aux_id(t, f"{d}T000000", f"{d}T235959"))
                    aux[a["id"]] = served(a)
        for t in ("AUX_INS___", "AUX_PP1___"):
            a = item(aux_id(t, "20260101T000000", "20270101T000000"))
            aux[a["id"]] = served(a)
        later = served(dict(t0.LATER))
        cat = FakeCatalogue({"BiomassLevel0": l0 + [later], "BiomassAux": list(aux.values())})
        routes[("GET", "/search")] = cat.route()
        env["served"], env["catalogue"], env["routes"] = served, cat, routes
        monkeypatch.setenv("BPSRUN_STAC_URL", base)

        dem = env["work"] / "resources" / "DEM"
        (dem / "copernicus" / "V1").mkdir(parents=True)
        # the fake AUX files cannot be read by BPS's own readers: they answer as in tests/test_l1run.py
        monkeypatch.setattr(auxread, "read_aux", lambda python, kind, product, version, dem_root=None: (
            {"ok": True, "iono": False, "dem": str(dem / "copernicus" / "V1"), "dem_missing": None}
            if kind == "AUX_PP1___" else {"ok": True}))
        env["hits"] = hits
        yield env


def l1(env, extra=""):
    return go(env, props=L1_PROPS + extra)


def l1_report(env):
    return json.loads((env["work"] / "outDir" / "run_report.json").read_text())


def test_l1_plan_only_prints_the_summary(l1_catalogue, capsys):
    env = l1_catalogue
    assert l1(env, "plan_only=true\n") == 0
    assert "L1 from L0: 2 passes, 4 L0 products, about " in capsys.readouterr().out
    assert "L1 from L0: 2 passes" in (env["work"] / "outDir" / "run.log").read_text()
    assert not env["hits"] and not (env["work"] / "inDir" / "L0").exists()


def test_l1_twice_in_one_folder_over_two_areas(l1_catalogue, monkeypatch):
    env = l1_catalogue
    assert l1(env) == 0
    monkeypatch.setenv("STUB_FOOTPRINT", "6.7 -79.9 6.7 -79.4 8 -79.4 8 -79.9")
    south = L1_PROPS.replace("-79.8 9.0, -79.5 9.0, -79.5 9.3, -79.8 9.3, -79.8 9.0",
                             "-79.8 7.0, -79.5 7.0, -79.5 7.3, -79.8 7.3, -79.8 7.0")
    assert south != L1_PROPS and go(env, props=south) == 0
    assert {t["id"][-8:-4] for t in l1_report(env)["targets"]} == {"F016"}


def test_l1_with_every_cycle_left_out_names_the_reason(l1_catalogue, monkeypatch):
    from bpsrun import auxread, l1run
    env = l1_catalogue
    res = env["work"] / "resources"
    for n in ("GMF", "IRI"):
        (res / n).mkdir()
    monkeypatch.setattr(auxread, "read_aux", lambda python, kind, product, version, dem_root=None: (
        {"ok": True, "iono": True, "dem": str(res / "DEM" / "copernicus" / "V1"), "dem_missing": None}
        if kind == "AUX_PP1___" else {"ok": True}))
    real = l1run.drop_cycles_without_tec

    def no_tec(plan, choices):
        for ps in plan["passes"].values():
            for e in ps["cycles"]:
                e["tec"] = []
        return real(plan, choices)
    monkeypatch.setattr(l1run, "drop_cycles_without_tec", no_tec)
    assert l1(env) == 0
    log = (env["work"] / "outDir" / "run.log").read_text()
    assert "Left out: S3_G01_M05_T030 L0 frame 4 cycle 1: no AUX_TEC" in log
    assert 'No L1 product was made: every L0 product was left out (see "Left out" above), for example: no AUX_TEC' in log
    assert "No L1 frame over the area" not in log


def test_l1_full_run_delivers_every_product(l1_catalogue):
    env = l1_catalogue
    assert l1(env) == 0
    rep = l1_report(env)
    assert len(rep["targets"]) == 8 and {t["status"] for t in rep["targets"]} == {"done"}
    out = env["work"] / "outDir" / "v4.4.5" / "L1"
    assert all(len(t["products"]) == 3 and all(Path(p).parent.parent == out for p in t["products"])
               for t in rep["targets"])
    assert "The disk is full" not in (env["work"] / "outDir" / "run.log").read_text()


def test_l1_run_resumes_after_an_interruption(l1_catalogue, monkeypatch, tmp_path):
    env = l1_catalogue
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    monkeypatch.setenv("STUB_FAIL", "S3_G01_M05_T031_F018_C01")
    assert l1(env) == 2
    assert {t["id"]: t["status"] for t in l1_report(env)["targets"]}["S3_G01_M05_T031_F018_C01"] == "failed"
    count.unlink()
    monkeypatch.delenv("STUB_FAIL")
    assert l1(env) == 0
    assert {t["status"] for t in l1_report(env)["targets"]} == {"done"}
    # the first pass is done: only the second pass's framing and L1 ran again
    assert count.read_text().split().count("L1") <= 4 and count.read_text().split().count("L1F") <= 2


@pytest.mark.parametrize("service", [True, False])
def test_a_full_disk_in_a_run_ends_with_the_results(l1_catalogue, monkeypatch, service):
    env, first = l1_catalogue, "S3_G01_M05_T030"
    if service:
        env["INTELLECT_OUTPUTS"] = "1"
    units_raise(monkeypatch, FULL, f"{first}_F018_C02")
    monkeypatch.setattr(cli, "_hard_exit", lambda code: pytest.fail("the job was cut short"))
    assert l1(env) == 2
    out, l0 = env["work"] / "outDir", env["work"] / "inDir" / "L0"
    assert told(l1_report(env)["targets"]) == dict.fromkeys(
        [f"{first}_F017_C01", f"{first}_F017_C02", f"{first}_F018_C01"], "done") | {
        f"{first}_F018_C02": "The disk is full.", "S3_G01_M05_T031": "Not tried, because the disk is full."}
    log = (out / "run.log").read_text()
    room = "The disk is full. Choose a smaller area, or ask the owner of the service to raise its Storage.\n"
    again = ("The disk is full. Free space or move my-run to a bigger disk, then run the same command again; finished "
             "work is kept.\n")
    assert (room in log, again in log) == (service, not service)
    if service:  # frame 17 was zipped at once, the date of frame 18 at the end
        assert len(list((out / "products").glob("*.zip"))) == 9 and room in report_text(out)
        assert not l0.exists() and not (env["work"] / "work").exists()
    else:
        assert not (out / "products").exists() and (l0 / first).is_dir()


def test_l1_intellect_job_exports_each_product_and_the_report(l1_catalogue):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    assert l1(env) == 0
    out = env["work"] / "outDir"
    assert len(list((out / "products").glob("*.zip"))) == 24 and len(list((out / "report").glob("*.zip"))) == 1
    assert not any(out.glob("v4.4.5/L1/*/BIO_*"))  # zipped, then deleted


def test_token_is_never_written_anywhere(l1_catalogue):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    assert l1(env) == 0
    props = env["work"] / "WPS-INPUT.properties"
    for f in env["work"].rglob("*"):
        if f.is_file() and f != props and f.suffix != ".zip":
            assert b"SECRET123" not in f.read_bytes(), f
    for z in (env["work"] / "outDir").rglob("*.zip"):
        with zipfile.ZipFile(z) as zf:
            assert not any(b"SECRET123" in zf.read(n) for n in zf.namelist()), z
    assert not list((env["work"] / "outDir").rglob("WPS-INPUT*"))


def test_bps_works_under_the_work_folder(l1_catalogue, monkeypatch):
    env, seen = l1_catalogue, []
    real = runner.run_processor
    monkeypatch.setattr(runner, "run_processor", lambda exe, jo, work, log: seen.append((exe.name, work)) or real(exe, jo, work, log))
    assert l1(env) == 0
    assert len(seen) == 2 * 2 + 8  # 4 framing runs and 8 L1 runs
    assert all((env["work"] / "work") in w.parents for _, w in seen)


L1C_PROPS = L1_PROPS.replace("desired_output=L1", "desired_output=L1C")


@pytest.fixture
def l1c_catalogue(l1_catalogue, monkeypatch):
    """l1_catalogue plus two L1A stacks of 2 dates on other tracks and AUX_PPS."""
    from bpsrun import auxread
    from tests import test_l0plan as t0
    from tests.catitems import aux_id, item

    env = l1_catalogue
    l1a = [t0.scs(frame=10, cycle=c, track=track) for track in (40, 41) for c in (1, 2)]
    for it in l1a:
        it["properties"]["sat:orbit_state"] = "ascending"  # unlike the passes, which so stay
    env["catalogue"].items["BiomassLevel1a"] = [env["served"](it) for it in l1a]
    env["catalogue"].items["BiomassAux"].append(
        env["served"](item(aux_id("AUX_PPS___", "20260101T000000", "20270101T000000"))))
    read = auxread.read_aux
    monkeypatch.setattr(auxread, "read_aux", lambda python, kind, product, version, dem_root=None: (
        read(python, kind, product, version, dem_root) | {"azf": True, "azf32": False, "skp": True, "skp32": False}))
    # the plan asks for about 33 GB of free disk, whatever this machine has
    monkeypatch.setattr(shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 0, 10**12))
    return env


def test_l1c_full_run_delivers_every_stack(l1c_catalogue):
    env = l1c_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env, props=L1C_PROPS) == 0
    out = env["work"] / "outDir"
    rep = l1_report(env)
    assert len(rep["targets"]) == 6 and {t["status"] for t in rep["targets"]} == {"done"}
    assert sorted(t["start"] for t in rep["targets"]) == ["L0"] * 4 + ["L1A"] * 2
    assert len(list((out / "products").glob("*.zip"))) == 6 * 3 and len(list((out / "report").glob("*.zip"))) == 1
    assert not any(out.glob("v4.4.5/L1/*/BIO_*")) and not any((env["work"] / "inDir" / "L1A").glob("*"))


def test_l1c_that_makes_nothing_says_so(env, monkeypatch, srv):
    monkeypatch.setattr(runner, "run_all", lambda ctx: {"targets": [], "left_out": []})
    with_plan(env, monkeypatch, {"passes": {}, "l1a": {}})
    monkeypatch.setattr(plan_mod, "format_plan", lambda plan: "")
    monkeypatch.setattr(plan_mod, "check_limits", lambda *a: None)
    res = env["work"] / "resources"
    (res / "DEM").mkdir()
    assert go(env, props=L1C_PROPS) == 0
    log = (env["work"] / "outDir" / "run.log").read_text()
    assert "No stack over the area of interest: nothing was made." in log
    assert "every tile is no_data" not in log


# --- tiff_only: BPS's folders and memory are needed only when the plan needs BPS ---

L1A_TIFF, L1C_TIFF = (L1_PROPS.replace("desired_output=L1", f"desired_output={out}") + "tiff_only=true\n"
                      for out in ("L1A", "L1C"))
ONLY_THE_PLAN_KNOWS = ("Whether BPS must run, and so whether this machine has the memory and the resource folders "
                       "for it, is known only from the plan.")


def esas_dates(env, ptype):
    """Three dates of ESA's over the area, on the catalogue and the server of l1_catalogue."""
    level = {"STA__1S": "BiomassLevel1c", "SCS__1S": "BiomassLevel1a"}[ptype]
    items = [env["served"](esa(ptype, c, baseline="01")) for c in (1, 2, 3)]
    for i in items:  # the area lies well inside
        i["geometry"] = {"type": "Polygon", "coordinates": [[[-81, 8], [-78, 8], [-78, 10], [-81, 10], [-81, 8]]]}
    env["catalogue"].items[level] = items
    return [i["id"] for i in items]


def test_tiff_only_with_esas_products_needs_no_folders_and_little_memory(l1_catalogue, monkeypatch, capsys):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    newest = esas_dates(env, "STA__1S")[-1]
    shutil.rmtree(env["work"] / "resources")
    monkeypatch.setattr(preflight, "memory_gb", lambda: 4.0)
    monkeypatch.setattr(tiffrun, "step", Step())
    assert go(env, props=L1C_TIFF) == 0
    out, said = env["work"] / "outDir", capsys.readouterr().out
    name = "L1C_N0915_W07965_20261207_20261207_ESA"
    assert env["hits"] == [newest] and f"TIFF {name}: done" in said and "Resources: " not in said
    assert sorted(p.name for p in (out / "products").iterdir()) == [f"{name}_abs.tiff", f"{name}_phase.tiff"]
    assert "Saved 2 products to outDir/products" in said and '"tiff_only": true' in report_text(out, "run_report.json")


@pytest.mark.parametrize("extra", ["", "plan_only=true\n"])
def test_tiff_only_that_needs_bps_prints_the_plan_and_then_checks_the_memory(l1_catalogue, monkeypatch, capsys, extra):
    env = l1_catalogue
    monkeypatch.setattr(preflight, "memory_gb", lambda: 4.0)
    assert go(env, props=L1A_TIFF + extra) == 1
    said = capsys.readouterr().out
    memory = "Docker has only 4.0 GB of memory; BPS needs at least 20 GB."
    assert said.index("GeoTIFF of the area, L1A: ") < said.index(memory) and not env["hits"]


def test_tiff_only_that_needs_bps_prints_the_plan_and_then_looks_for_the_folders(l1c_catalogue, capsys):
    env = l1c_catalogue
    esas_dates(env, "SCS__1S")
    (env["work"] / "resources" / "FNF").rmdir()
    assert go(env, props=L1C_TIFF) == 1
    said = capsys.readouterr().out
    assert said.index("GeoTIFF of the area, L1C: ") < said.index("Resource folders not found. ") and not env["hits"]


def test_tiff_only_from_l0_uses_the_folders_of_l1(l1_catalogue, monkeypatch, capsys):
    env = l1_catalogue
    step = Step()
    monkeypatch.setattr(tiffrun, "step", step)
    assert go(env, props=L1A_TIFF) == 0
    said, dem = capsys.readouterr().out, env["work"] / "resources" / "DEM"
    assert said.index("GeoTIFF of the area, L1A: ") < said.index(f"Resources: DEM={dem}\n")
    assert len(step.asked[0]["products"]) == 2 and l1_report(env)["tiff"]["level"] == "L0"


def test_check_says_that_only_the_plan_knows_whether_bps_must_run(env, monkeypatch, capsys):
    assert go(env, "check") == 0
    assert ONLY_THE_PLAN_KNOWS not in capsys.readouterr().out
    monkeypatch.setattr(preflight, "memory_gb", lambda: 4.0)
    shutil.rmtree(env["work"] / "resources")
    assert go(env, "check", props=L1C_TIFF) == 0
    assert f"{ONLY_THE_PLAN_KNOWS}\nChecks passed." in capsys.readouterr().out


def test_a_download_of_esas_products_that_was_cut_short_is_removed(tmp_path):
    folder = tmp_path / "ESA"
    (folder / "whole").mkdir(parents=True)
    (folder / "half").mkdir()
    for name in ("whole.complete", "half.zip.part"):
        (folder / name).write_text("")
    cli._cleanup(tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == ["whole", "whole.complete"]


def test_a_full_disk_drops_esas_products_to_save_the_report(l1_catalogue, monkeypatch):
    env = l1_catalogue
    esas_dates(env, "STA__1S")

    def full(p, dest, token):
        dest.mkdir(parents=True)
        raise OSError(errno.ENOSPC, "No space left on device", str(dest / "x.zip.part"))
    monkeypatch.setattr(download, "fetch", full)
    env["INTELLECT_OUTPUTS"] = "1"
    assert go(env, props=L1C_TIFF) == 1
    assert not (env["work"] / "inDir" / "ESA").exists()
    assert "The disk is full." in report_text(env["work"] / "outDir", "run_report.json")


@pytest.mark.parametrize("extra", ["", "plan_only=true\n"])
def test_esas_part_is_delivered_where_bps_cannot_run(env, monkeypatch, srv, capsys, extra):
    area = box(-60.5, 5.2, -60.2, 5.4)
    plan = plan_of([esa(geometry=area.buffer(1))], area, "L1A")
    for u in plan["tiff"]["units"]:
        p = srv.product(u["product"]["id"])
        u["product"] |= {"href": p["href"], "size": p["size"]}
    plan["passes"] = {"S1_G01_M06_T001": {}}  # nothing may read it where BPS cannot run
    plan["tiff"]["units"].append(plan["tiff"]["units"][0] | {"product": None})
    with_plan(env, monkeypatch, plan)
    monkeypatch.setattr(preflight, "memory_gb", lambda: 4.0)
    monkeypatch.setattr(tiffrun, "step", Step())
    code = go(env, props=L1A_TIFF.replace(L1A_TIFF.splitlines()[0], PROPS.splitlines()[0]) + extra)
    said = capsys.readouterr().out
    memory = "Docker has only 4.0 GB of memory; BPS needs at least 20 GB."
    warning = f"BPS cannot run here, so only what ESA made is delivered: {memory}"
    assert said.index("GeoTIFF of the area, L1A: ") < said.index(warning)
    if extra:
        assert code == 0 and not srv.hits
        return
    rep = l1_report(env)
    t, failed = rep["targets"]
    assert code == 2 and t["id"].endswith("_ESA_partial") and len(t["products"]) == 2
    assert failed["id"] == "BPS" and failed["message"].startswith(memory)


def test_esas_other_images_are_delivered_where_bps_cannot_run(env, monkeypatch, srv, capsys):
    area = box(0, 0, 1, 1)  # ESA's L1A shows 97% of it, a newer L0 pass, which needs BPS, all of it
    plan = plan_of([esa(geometry=box(-1, -1, .97 + 3 / 111.32, 2)), raw(31, mc=6)], area, "L1A")
    (u,) = plan["tiff"]["spare"]
    p = srv.product(u["product"]["id"])
    u["product"] |= {"href": p["href"], "size": p["size"]}
    with_plan(env, monkeypatch, plan)
    monkeypatch.setattr(preflight, "memory_gb", lambda: 4.0)
    monkeypatch.setattr(tiffrun, "step", Step())
    assert go(env, props=L1A_TIFF.replace(L1A_TIFF.splitlines()[0], PROPS.splitlines()[0])) == 2
    t, failed = l1_report(env)["targets"]
    assert t["id"].endswith("_ESA_partial") and len(t["products"]) == 2 and failed["id"] == "BPS"
    assert srv.hits == [u["product"]["id"]] and "BPS did not make everything" not in capsys.readouterr().out


# --- tiff_only: the whole job, with the real geotiff.py ---

def make_products(stub_bin, folder, *names):
    """Small products that geotiff.py can draw, with these names (tiffcheck.py make)."""
    subprocess.run([stub_bin() / "python", "-I", Path(__file__).with_name("tiffcheck.py"), "make", folder, *names],
                   check=True)


def serve_products(env, stub_bin, made, *items):
    """These catalogue items as ESA's L1A, their downloads holding such products."""
    make_products(stub_bin, made, *(i["id"] for i in items))
    for i in items:
        folder = made / i["id"]
        env["served"](i, {str(f.relative_to(folder)): f.read_bytes() for f in folder.rglob("*") if f.is_file()})
    env["catalogue"].items["BiomassLevel1a"] = list(items)


def two_products(env, stub_bin, made):
    """Two of ESA's L1A, older first. Both hold the whole area, but the catalogue gives each of them one side of it,
    so both are used."""
    old, new = esa(mc=4, day=-49, geometry=box(113, 1, 113.82, 2)), esa(mc=5, day=-38, geometry=box(113.765, 1, 115, 2))
    serve_products(env, stub_bin, made, old, new)
    return old, new


# L1A_TIFF over an area inside those products
AREA_TIFF = L1A_TIFF.replace(L1A_TIFF.splitlines()[0],
                             "aoi=POLYGON((113.788 1.208, 113.796 1.208, 113.796 1.22, 113.788 1.22, 113.788 1.208))")
NAME = "L1A_N0121_E11379_20261013_20261024_ESA"


def test_tiff_only_from_the_catalogue_to_the_files(l1_catalogue, stub_bin, tmp_path):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    old, new = two_products(env, stub_bin, tmp_path / "made")
    assert go(env, props=AREA_TIFF) == 0
    out = env["work"] / "outDir"
    files = sorted((out / "products").iterdir())
    assert [f.name for f in files] == [f"{NAME}_abs.tiff", f"{NAME}_phase.tiff"]
    assert all(f.read_bytes().startswith(b"II*\0") for f in files)  # a TIFF
    tiff = json.loads(report_text(out, "run_report.json"))["tiff"]
    assert tiff["share_with_data"] == 1 and [p["id"] for p in tiff["products"]] == [new["id"], old["id"]]
    assert sum(b"SECRET123" in b for b in all_bytes(env["work"])) == 1  # the input file


def test_a_job_with_esas_products_and_bpss(l1_catalogue, stub_bin, tmp_path, monkeypatch):
    from tests import test_l0plan as t0
    from tests.test_l1run import P1, PASSES, VALID
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    # ESA's L1A has the west of the area. The raw data, of another flight, have the rest: 18 km of their west side
    # do not count
    west = esa(mc=4, day=-49, geometry=box(113, 0, 113.820, 2))
    serve_products(env, stub_bin, tmp_path / "made", west)
    track, day1 = PASSES[P1]
    s = t0.raw0s(1, secs=114, day1=day1, track=track, frame=4, geometry=box(113.629, -3, 114.6, 5))
    s["properties"]["sat:orbit_state"] = "ascending"
    valid = VALID.format(s["properties"]["start_datetime"], s["properties"]["end_datetime"])
    env["catalogue"].items["BiomassLevel0"] = [env["served"](s, {"annotation.xml": valid}),
                                               env["served"](t0.raw0m(1, day1=day1, track=track))]
    real = runner.run_processor

    def bps(exe, jo, work, log):
        """The stub's images cannot be drawn: one that can takes their place."""
        code = real(exe, jo, work, log)
        for p in (env["work"] / "outDir").glob("v4.4.5/L1/*/BIO_*_SCS__1S_*"):
            if not (p / "measurement").exists():
                shutil.rmtree(p)
                make_products(stub_bin, p.parent, p.name)
        return code
    monkeypatch.setattr(runner, "run_processor", bps)
    assert go(env, props=AREA_TIFF) == 0
    out, name = env["work"] / "outDir", "L1A_N0121_E11379_20261013_20261027_ESA_BPS4.4.5"
    assert sorted(f.name for f in (out / "products").iterdir()) == [f"{name}_abs.tiff", f"{name}_phase.tiff"]
    rep = json.loads(report_text(out, "run_report.json"))
    assert rep["tiff"]["share_on_paper"] == rep["tiff"]["share_with_data"] == 1 and not rep["tiff"]["partial"]
    assert [p["made_by"] for p in rep["tiff"]["products"]] == ["this job", "ESA"]
    assert env["hits"].count(west["id"]) == 1 and s["id"] in env["hits"]


def test_a_rerun_completes_a_partial_file(l1_catalogue, stub_bin, tmp_path):
    env = l1_catalogue
    old, new = two_products(env, stub_bin, tmp_path / "made")
    route = ("GET", f"/{new['id']}.zip")
    back = env["routes"].pop(route)  # HTTP 404
    assert go(env, props=AREA_TIFF) == 2
    folder, first = env["work"] / "outDir" / "v4.4.5" / "TIFF", "L1A_N0121_E11379_20261013_20261013_ESA_partial"
    assert sorted(f.name for f in folder.iterdir()) == [f"{first}_abs.tiff", f"{first}_phase.tiff"]
    assert env["hits"] == [old["id"]]
    env["routes"][route] = back
    assert go(env, props=AREA_TIFF) == 0
    assert env["hits"] == [old["id"], new["id"]]
    assert sorted(f.name for f in folder.iterdir()) == sorted(
        f"{n}_{c}.tiff" for n in (first, NAME) for c in ("abs", "phase"))
    assert not l1_report(env)["tiff"]["partial"]


def test_the_third_file_from_the_catalogue_to_the_files(l1_catalogue, stub_bin, tmp_path):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    two_products(env, stub_bin, tmp_path / "made")
    assert go(env, props=AREA_TIFF + "tiff_angles=true\n") == 0
    out = env["work"] / "outDir"
    names = [f"{NAME}_{c}.tiff" for c in ("abs", "angles", "phase")]
    files = sorted((out / "products").iterdir())
    assert [f.name for f in files] == names and all(f.read_bytes().startswith(b"II*\0") for f in files)
    target, = json.loads(report_text(out, "run_report.json"))["targets"]
    assert sorted(Path(p).name for p in target["products"]) == names
    assert sum(b"SECRET123" in b for b in all_bytes(env["work"])) == 1  # the input file


def test_tiff_only_from_l0_delivers_bps_products_when_they_cannot_be_drawn(l1_catalogue):
    env = l1_catalogue
    env["INTELLECT_OUTPUTS"] = "1"
    esas_dates(env, "SCS__1S")  # they cover the area, but force_l0 makes BPS run
    assert go(env, props=L1A_TIFF + "force_l0=true\n") == 2
    out = env["work"] / "outDir"
    tiff, *others = json.loads(report_text(out, "run_report.json"))["targets"]
    assert (tiff["status"], tiff["message"]) == ("failed", "No product can be placed on the map.")
    assert {t["message"] for t in others if t["status"] == "failed"} == {
        "It cannot be placed on the map: it has no latitude and longitude tables"}  # the stand-in writes none
    names = [Path(p).name for t in others if t["status"] == "done" for p in t["products"]]
    assert len(names) == 6 and sorted(f.name for f in (out / "products").iterdir()) == sorted(f"{n}.zip" for n in names)
