import errno
import json
import os
import signal
from pathlib import Path

import pytest

from bpsrun import __main__ as cli
from bpsrun import download, plan as plan_mod, preflight, runner
from bpsrun.auth import Token
from tests.test_intellect import all_bytes, report_text
from tests.test_runner import make_plan, srv  # noqa: F401  (srv is a fixture)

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


def test_check_logs_the_bps_fixes(env, monkeypatch, capsys):
    with_plan(env, monkeypatch, {})
    assert go(env, "check") == 0
    line = ("BPS 4.4.5 includes ESA's fixes from a later BPS release: "
            "L2B FH quick-look mask (from BPS 4.5.0), L2B FD quick-look masks (from BPS 4.5.0)")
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

    def full(cfg, out_dir):
        raise OSError(errno.ENOSPC, "No space left on device", "/w/inDir/L1C/x.zip.part")

    def hard(c):  # the real os._exit skips the finally: look before the process would end
        seen["log"] = report_text(out) if list(out.glob("report/*.zip")) else ""
        seen["l1c"] = l1c.exists()
        raise SystemExit(c)
    monkeypatch.setattr(plan_mod, "load_or_build", full)
    monkeypatch.setattr(cli, "_hard_exit", hard)
    env["INTELLECT_OUTPUTS"] = "1"
    with pytest.raises(SystemExit) as e:
        go(env)
    assert e.value.code == 1 and not seen["l1c"]  # the job's folder is thrown away: room for the report
    assert "The disk is full (writing /w/inDir/L1C/x.zip.part)" in seen["log"]
    assert "finished work is kept" not in seen["log"]
