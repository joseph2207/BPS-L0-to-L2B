import io
import json
import logging
import os
import signal
import threading
import zipfile
from pathlib import Path

import pytest
from shapely.geometry import box

from bpsrun import download, runner
from bpsrun.plan import _gb, remaining_gb
from bpsrun.config import Config
from bpsrun.runner import Context, RunError, exit_code, explain, run_all, run_processor, ver_dir
from bpsrun.versions import tag_for
from tests.fakeserver import serve

SECRET = "SECRET123"
PHASE = {"I": "INTERFEROMETRIC", "T": "TOMOGRAPHIC"}
AUX = {"FH": "AUX_PP2_FH", "FD": "AUX_PP2_FD", "AGB": "AUX_PP2_AB"}
FH_TARGETS = {"N05W061": ["STACK_A"], "N05W060": ["STACK_A", "STACK_B"]}


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(download, "BACKOFF", 0)


@pytest.fixture(autouse=True)
def aux_readable(monkeypatch):
    """BPS's own AUX check needs a real AUX file (tests/test_auxcheck.py): here BPS reads them all."""
    monkeypatch.setattr(runner, "aux_error", lambda python, kind, product: None)


class FakeToken:
    def bearer(self):
        return SECRET

    def invalidate(self):
        pass


class Srv:
    """Serves one zip per product and records which product ids were fetched."""

    def __init__(self, base, routes):
        self.base, self.routes, self.hits = base, routes, []

    def product(self, pid):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr(f"{pid}/data.bin", "x")
        data = b.getvalue()

        def h(r):
            self.hits.append(pid)
            r.send_response(200)
            r.send_header("Content-Type", "application/zip")
            r.send_header("Content-Length", str(len(data)))
            r.end_headers()
            r.wfile.write(data)

        self.routes[("GET", f"/{pid}.zip")] = h
        return {"id": pid, "href": f"{self.base}/{pid}.zip", "size": len(data),
                "collection": "c", "start": "2017-01-01T06:03:00Z"}


@pytest.fixture
def srv():
    routes = {}
    with serve(routes) as base:
        yield Srv(base, routes)


def sta(stack, i, phase):
    return (f"BIO_S1_STA__1S_20170101T06030{i}_20170101T060332_{phase}_G03_M03_C03_T000_F003"
            f"_02_D{stack}{i:04d}")


def make_plan(srv, output="FH", phase="I", targets=FH_TARGETS, prev=(), kind="tile"):
    sids = sorted({s for v in targets.values() for s in v})
    stacks = {sid: {"swath": "S1",
                    "products": [srv.product(sta(sid[-1], i, phase)) for i in range(2)],
                    "footprint_wkt": "POLYGON EMPTY",
                    "prev_fd": srv.product(f"BIO_FP_FD__L2A_PREV_{sid}") if sid in prev else None}
              for sid in sids}
    tl = [{"id": t, "kind": kind, "tiles": [t], "aoi_tiles": [t], "stacks": s}
          for t, s in targets.items()]
    aux = {"AUX_PP2_2A": srv.product("BIO_AUX_PP2_2A_X"), AUX[output]: srv.product(f"BIO_{AUX[output]}_X")}
    return {"schema": 2, "targets": tl, "stacks": stacks, "aoi_tiles": list(targets),
            "aux": aux, "aux_candidates": {k: [p] for k, p in aux.items()},
            "skipped_stacks": [], "warnings": [], "download_gb": 1.0}


def make_ctx(tmp_path, plan, bin_dir, version="4.4.5", output="FH", phase="I", keep=False,
             log=None):
    work = tmp_path / "workDir"
    res = {n: tmp_path / "res" / n for n in ("FNF", "LCM", "CAL_AB")}
    for p in res.values():
        p.mkdir(parents=True, exist_ok=True)
    cfg = Config(aoi=box(-61, 5, -59, 6), bps_version=version, mission_phase=PHASE[phase],
                 desired_output=output, token=SECRET, baseline="02", global_coverage=2,
                 keep_l1c=keep)
    return Context(cfg=cfg, plan=plan, in_dir=work / "inDir", out_dir=work / "outDir",
                   resources=res, bin_dir=bin_dir, tag=tag_for(version),
                   cpu=2, ram_mb=int(32 * 1024 * 0.9), token=FakeToken(),
                   log=log or logging.getLogger("bpsrun.test"), work_root=tmp_path / "bpswork")


def statuses(rep):
    return {t["id"]: t["status"] for t in rep["targets"]}


def test_aux_bps_cannot_read_is_replaced_by_an_older_one(tmp_path, srv, stub_bin, monkeypatch, caplog):
    # AUX files made for BPS 4.5.0 fail the check of BPS 4.4.x: the run uses the next file it can read
    plan = make_plan(srv)
    for k in plan["aux"]:
        plan["aux_candidates"][k] = [srv.product(f"BIO_{k}_NEW"), srv.product(f"BIO_{k}_OLD")]
        plan["aux"][k] = plan["aux_candidates"][k][0]
    calls = []

    def check(python, kind, product):
        calls.append((python, kind, product.name))
        return "'schemaVersion' attribute not allowed for element" if product.name.endswith("_NEW") else None
    monkeypatch.setattr(runner, "aux_error", check)
    ctx = make_ctx(tmp_path, plan, stub_bin())
    with caplog.at_level(logging.WARNING, logger="bpsrun.test"):
        rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    assert rep["aux"] == {"AUX_PP2_2A": "BIO_AUX_PP2_2A_OLD", "AUX_PP2_FH": "BIO_AUX_PP2_FH_OLD"}
    assert calls[:2] == [(ctx.bin_dir / "python", "AUX_PP2_2A", "BIO_AUX_PP2_2A_NEW"),
                         (ctx.bin_dir / "python", "AUX_PP2_2A", "BIO_AUX_PP2_2A_OLD")]
    assert sorted(p.name for p in (ctx.in_dir / "AUX").iterdir()) == [  # the NEW ones were removed
        "BIO_AUX_PP2_2A_OLD", "BIO_AUX_PP2_2A_OLD.complete",
        "BIO_AUX_PP2_FH_OLD", "BIO_AUX_PP2_FH_OLD.complete"]
    jos = " ".join(j.read_text() for j in (ver_dir(ctx) / "joborders").glob("*.xml"))
    assert "_OLD<" in jos and "_NEW" not in jos
    assert ("BPS 4.4.5 cannot read BIO_AUX_PP2_FH_NEW ('schemaVersion' attribute not allowed for element), "
            "so the next AUX_PP2_FH file is tried.") in caplog.text
    assert "Using BIO_AUX_PP2_FH_OLD instead: BPS 4.4.5 can read it." in caplog.text


def test_aux_none_readable_stops_before_the_stacks(tmp_path, srv, stub_bin, monkeypatch):
    monkeypatch.setattr(runner, "aux_error", lambda *a: "'schemaVersion' attribute not allowed for element")
    ctx = make_ctx(tmp_path, make_plan(srv), stub_bin())
    with pytest.raises(RunError, match=r"^BPS 4\.4\.5 cannot read any AUX_PP2_2A file in the catalogue "
                                       r"\(1 tried, see run\.log\)"):
        run_all(ctx)
    assert srv.hits == ["BIO_AUX_PP2_2A_X"] and not (ctx.in_dir / "AUX" / "BIO_AUX_PP2_2A_X").exists()


def test_fh_end_to_end(tmp_path, srv, stub_bin):
    ctx = make_ctx(tmp_path, make_plan(srv), stub_bin())
    rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    assert rep["exit_code"] == exit_code(rep) == 0
    assert json.loads((ctx.out_dir / "run_report.json").read_text()) == rep
    assert rep["tag"] == "04.45" and rep["inputs"]["bps_version"] == "4.4.5"
    assert rep["bps_fixes"] == ["L2B FH quick-look mask (from BPS 4.5.0)", "L2B FD quick-look masks (from BPS 4.5.0)",
                                "L1 framing orbit times (from BPS 4.5.0)", "L1 product orbit times (from BPS 4.5.0)",
                                "stack calibration Doppler time (from BPS 4.5.0)"]
    vd = ver_dir(ctx)
    jos = sorted((vd / "joborders").glob("*.xml"))
    assert len(jos) == 4
    assert all("<Processor_Version>04.45</Processor_Version>" in j.read_text() for j in jos)
    assert (vd / "joborders" / "L2B_FH_N05W060.xml").read_text().count("BIO_FP_FH__L2A_") == 2
    assert not any((ctx.in_dir / "L1C").iterdir())
    t = rep["targets"][0]
    assert [Path(p).name for p in t["products"]] == ["BIO_FP_FH__L2B_I_G01_TN05W061_B001_02_D00001"]
    assert Path(t["products"][0]).parent == vd / "L2B_FH" / "N05W061"


def test_rerun_skips_done(tmp_path, srv, stub_bin, monkeypatch):
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    ctx = make_ctx(tmp_path, make_plan(srv), stub_bin())
    first = run_all(ctx)
    calls, hits = count.read_text(), len(srv.hits)
    assert calls.split() == ["L2A", "L2A", "FH", "FH"]
    second = run_all(ctx)
    assert count.read_text() == calls and len(srv.hits) == hits
    assert second["targets"] == first["targets"] and second["stacks"] == first["stacks"]


def test_resume_after_kill(tmp_path, srv, stub_bin):
    plan = make_plan(srv)
    ctx = make_ctx(tmp_path, plan, stub_bin(), keep=True)
    pid = plan["stacks"]["STACK_A"]["products"][0]["id"]
    l1c = ctx.in_dir / "L1C" / "STACK_A"
    l1c.mkdir(parents=True)
    (l1c / f"{pid}.zip.part").write_bytes(b"half")
    (l1c / "BIO_OLD.zip.part").write_bytes(b"half")
    stale = ver_dir(ctx) / "L2A" / "STACK_A" / "BIO_FP_FH__L2A_stale"
    stale.mkdir(parents=True)
    stale_b = ver_dir(ctx) / "L2B_FH" / "N05W061" / "BIO_FP_FH__L2B_stale"
    stale_b.mkdir(parents=True)
    rep = run_all(ctx)
    assert rep["stacks"]["STACK_A"]["status"] == "done"
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    assert not list(l1c.glob("*.part")) and (l1c / f"{pid}.complete").exists()
    assert not stale.exists() and not stale_b.exists()
    assert (ver_dir(ctx) / "L2A" / "STACK_A" / ".complete").exists()


BPS_LOG = """\
2026-12-17T18:16:36.482000 node L2B_FH_P 04.44 L2B_FH_P [0000002601]: [I]     Output product heat map, COG MAX Z ERROR: 0.0001
2026-12-17T18:16:36.785000 node L2B_FH_P 04.44 L2B_FH_P [0000002601]: [I]     Output product acquisition id image, COG compression factor: 5
2026-12-17T18:16:37.062000 node L2B_FH_P 04.44 L2B_FH_P [0000002601]: [E] ValueError: could not broadcast input array from shape (601,601,18) into shape (601,601)
2026-12-17T18:16:37.069000 node L2B_FH_P 04.44 L2B_FH_P [0000002601]: [E] Biomass L2b FH Processor abnormal termination

"""


def test_explain_shows_the_bps_error_lines(tmp_path):
    # BPS marks errors with [E]; "COG MAX Z ERROR" is an info line
    log = tmp_path / "L2B_FH_N04E010.log"
    log.write_text(BPS_LOG)
    assert explain(128, 0, log).splitlines() == [
        f"BPS reported a failure; see {log}",
        "ValueError: could not broadcast input array from shape (601,601,18) into shape (601,601)",
        "Biomass L2b FH Processor abnormal termination"]


def test_explain_without_bps_error_lines_shows_the_last_lines(tmp_path):
    log = tmp_path / "x.log"
    log.write_text("".join(f"line {i}\n" for i in range(9)) + "Traceback (most recent call last):\n"
                   "  File \"x.py\", line 1\nMemoryError\n\n")
    assert explain(1, 0, log).splitlines() == [
        f"BPS exited with code 1; see {log}",
        "line 7", "line 8", "Traceback (most recent call last):", '  File "x.py", line 1', "MemoryError"]
    assert explain(1, 0, tmp_path / "missing.log") == f"BPS exited with code 1; see {tmp_path / 'missing.log'}"


def test_failed_stack_fails_its_tiles_only(tmp_path, srv, stub_bin, monkeypatch):
    plan = make_plan(srv)
    monkeypatch.setenv("STUB_FAIL", plan["stacks"]["STACK_B"]["products"][1]["id"])
    ctx = make_ctx(tmp_path, plan, stub_bin())
    rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "done", "N05W060": "failed"}
    b = rep["stacks"]["STACK_B"]
    assert b["status"] == "failed"
    assert b["message"].splitlines()[1:] == ["stub: failing on request"]
    assert rep["exit_code"] == exit_code(rep) == 2
    assert (ctx.in_dir / "L1C" / "STACK_B").is_dir()  # kept for the rerun
    assert not (ver_dir(ctx) / "L2A" / "STACK_B" / ".complete").exists()


def test_gate_stops_run(tmp_path, srv, stub_bin, monkeypatch):
    plan = make_plan(srv)
    monkeypatch.setenv("STUB_FAIL", plan["stacks"]["STACK_A"]["products"][0]["id"])
    with pytest.raises(RunError, match="could not process the first stack STACK_A"):
        run_all(make_ctx(tmp_path, plan, stub_bin()))
    b_ids = {p["id"] for p in plan["stacks"]["STACK_B"]["products"]}
    assert srv.hits and not b_ids & set(srv.hits)


def test_no_output_is_no_data(tmp_path, srv, stub_bin, monkeypatch):
    monkeypatch.setenv("STUB_NO_OUTPUT", "1")
    ctx = make_ctx(tmp_path, make_plan(srv), stub_bin())
    rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "no_data", "N05W060": "no_data"}
    assert {s["status"] for s in rep["stacks"].values()} == {"no_data"}
    assert rep["exit_code"] == 0
    assert (ver_dir(ctx) / "L2A" / "STACK_B" / ".complete").exists()


@pytest.mark.parametrize("st,code", [(["done", "no_data"], 0), (["done", "failed"], 2),
                                     (["failed", "no_data"], 1), ([], 0)])
def test_exit_code(st, code):
    assert exit_code({"targets": [{"status": s} for s in st]}) == code


def test_oom_message(tmp_path, srv, stub_bin, monkeypatch):
    monkeypatch.setenv("STUB_EXIT", "137")
    with pytest.raises(RunError, match=r"out of memory \(limit 32 GB, needs about 30 GB\)"):
        run_all(make_ctx(tmp_path, make_plan(srv), stub_bin()))


def test_agb_block_products(tmp_path, srv, stub_bin):
    plan = make_plan(srv, "AGB", targets={"N04W062": ["STACK_A", "STACK_B"]}, kind="block")
    plan["targets"][0].update(tiles=[], aoi_tiles=["N05W061", "N04W061"])
    ctx = make_ctx(tmp_path, plan, stub_bin(), output="AGB")
    rep = run_all(ctx)
    t = rep["targets"][0]
    assert t["status"] == "done" and len(t["products"]) == 9
    assert {p["tile"] for p in t["products"] if p["in_aoi"]} == {"N05W061", "N04W061"}
    assert all(Path(p["path"]).parent == ver_dir(ctx) / "L2B_AGB" / "N04W062" for p in t["products"])
    jo = (ver_dir(ctx) / "joborders" / "L2B_AGB_N04W062.xml").read_text()
    assert jo.count("BIO_FP_GN__L2A_") == 2 and str(ctx.resources["CAL_AB"]) in jo


def test_fd_previous_in_joborder(tmp_path, srv, stub_bin):
    plan = make_plan(srv, "FD", prev={"STACK_A"})
    ctx = make_ctx(tmp_path, plan, stub_bin(), output="FD")
    rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    jo = ver_dir(ctx) / "joborders"
    a, b = (jo / "L2A_STACK_A.xml").read_text(), (jo / "L2A_STACK_B.xml").read_text()
    assert "<Input_ID>FP_FD__L2A</Input_ID>" in a
    assert str(ctx.in_dir / "L2A_PREV" / "BIO_FP_FD__L2A_PREV_STACK_A") in a
    assert "<Input_ID>FP_FD__L2A</Input_ID>" not in b
    assert (jo / "L2B_FD_N05W060.xml").read_text().count("BIO_FP_FD__L2A_") == 2


@pytest.mark.parametrize("keep", [False, True])
def test_versions_never_mix(tmp_path, srv, stub_bin, keep):
    plan = make_plan(srv)
    l1c = sorted(p["id"] for s in plan["stacks"].values() for p in s["products"])
    reps = {}
    for v in ("4.4.2", "4.4.5", "4.5.0"):
        before = len(srv.hits)
        ctx = make_ctx(tmp_path, plan, stub_bin(v), version=v, keep=keep)
        reps[v] = run_all(ctx)
        new = sorted(srv.hits[before:])
    assert new == ([] if keep else l1c)
    for v, tag in (("4.4.2", "04.42"), ("4.4.5", "04.45"), ("4.5.0", "04.50")):
        assert reps[v]["tag"] == tag and set(statuses(reps[v]).values()) == {"done"}
        vd = ctx.out_dir / f"v{v}"
        assert all((vd / "L2A" / s / ".complete").exists() for s in plan["stacks"])
        assert all((vd / "L2B_FH" / t / ".complete").exists() for t in FH_TARGETS)
        assert all(f">{tag}<" in j.read_text() for j in (vd / "joborders").glob("*.xml"))


def test_no_token_in_outputs(tmp_path, srv, stub_bin, monkeypatch):
    plan = make_plan(srv)
    monkeypatch.setenv("STUB_FAIL", plan["stacks"]["STACK_B"]["products"][0]["id"])
    log = logging.Logger("bpsrun.token-test", logging.DEBUG)
    ctx = make_ctx(tmp_path, plan, stub_bin(), log=log)
    ctx.out_dir.mkdir(parents=True)
    h = logging.FileHandler(ctx.out_dir / "run.log")
    log.addHandler(h)
    try:
        run_all(ctx)
    finally:
        h.close()
    files = [p for p in ctx.out_dir.rglob("*") if p.is_file()]
    assert len(files) > 5 and (ctx.out_dir / "run.log").stat().st_size > 0
    assert not [p for p in files if SECRET.encode() in p.read_bytes()]


def test_run_processor_kills_child_on_interrupt(tmp_path):
    exe = tmp_path / "proc"
    exe.write_text(f'#!/bin/sh\necho "args $*"\necho "proj $PROJ_DATA"\necho $$ > {tmp_path}/pid\n'
                   'exec sleep 30\n')
    exe.chmod(0o755)
    log = tmp_path / "p.log"
    threading.Timer(1, signal.pthread_kill, (threading.main_thread().ident, signal.SIGINT)).start()
    with pytest.raises(KeyboardInterrupt):
        run_processor(exe, tmp_path / "jo.xml", tmp_path / "work", log)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)
    assert log.read_text().startswith(f"args --working-dir {tmp_path / 'work'} {tmp_path / 'jo.xml'}")
    assert f"proj {tmp_path.parent / 'share' / 'proj'}" in log.read_text()  # the env's own variables
    assert not (tmp_path / "work").exists()


def test_stack_without_needed_product_fails(tmp_path, srv, stub_bin, monkeypatch):
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    plan = make_plan(srv, "FD", prev={"STACK_A"})
    monkeypatch.setenv("STUB_OMIT", "FP_FD__L2A:" + plan["stacks"]["STACK_B"]["products"][0]["id"])
    ctx = make_ctx(tmp_path, plan, stub_bin(), output="FD")
    rep = run_all(ctx)
    b = rep["stacks"]["STACK_B"]
    assert b["status"] == "failed" and "BPS finished without FP_FD__L2A" in b["message"]
    assert statuses(rep) == {"N05W061": "done", "N05W060": "failed"}
    assert rep["exit_code"] == 2
    assert (ctx.in_dir / "L1C" / "STACK_B").is_dir()  # kept like any failed stack
    # the same L2A, evaluated for FH, is done: no processor reruns for it
    count.unlink()
    fh = make_ctx(tmp_path, make_plan(srv, "FH"), stub_bin(), output="FH")
    rep = run_all(fh)
    assert rep["stacks"]["STACK_B"]["status"] == "done"
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    assert count.read_text().split() == ["FH", "FH"]


def test_changed_stack_is_redone(tmp_path, srv, stub_bin, monkeypatch):
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    plan = make_plan(srv)
    ctx = make_ctx(tmp_path, plan, stub_bin())
    run_all(ctx)
    count.unlink()
    plan["stacks"]["STACK_B"]["products"].append(srv.product(sta("B", 2, "I")))
    hits = len(srv.hits)
    rep = run_all(ctx)
    assert count.read_text().split() == ["L2A", "FH"]  # STACK_B and N05W060 only
    assert sorted(srv.hits[hits:]) == sorted(p["id"] for p in plan["stacks"]["STACK_B"]["products"])
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    jo = (ver_dir(ctx) / "joborders" / "L2B_FH_N05W060.xml").read_text()
    assert rep["stacks"]["STACK_B"]["products"]["FP_FH__L2A"] in jo


def test_torn_marker_is_redone(tmp_path, srv, stub_bin, monkeypatch):
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    plan = make_plan(srv)
    ctx = make_ctx(tmp_path, plan, stub_bin())
    run_all(ctx)
    count.unlink()
    (ver_dir(ctx) / "L2A" / "STACK_B" / ".complete").write_text("")
    (ver_dir(ctx) / "L2B_FH" / "N05W061" / ".complete").write_text('{"inp')
    hits = len(srv.hits)
    rep = run_all(ctx)
    assert sorted(count.read_text().split()) == ["FH", "FH", "L2A"]
    assert sorted(srv.hits[hits:]) == sorted(p["id"] for p in plan["stacks"]["STACK_B"]["products"])
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}


def test_fd_after_fh_redoes_l2a_with_previous_fd(tmp_path, srv, stub_bin, monkeypatch):
    """L2A made by an FH run has no previous FD (BPS's first cycle): an FD run must not reuse it."""
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    run_all(make_ctx(tmp_path, make_plan(srv, "FH"), stub_bin(), output="FH"))
    count.unlink()
    fd = make_plan(srv, "FD", prev={"STACK_A"})
    ctx = make_ctx(tmp_path, fd, stub_bin(), output="FD")
    fd["inputs"] = ctx.cfg.public_dict()
    a, prev = fd["stacks"]["STACK_A"], fd["stacks"]["STACK_A"]["prev_fd"]
    assert remaining_gb(fd, ctx.in_dir, ctx.out_dir, "4.4.5") == pytest.approx(
        sum(_gb(p) for p in [*a["products"], prev, *fd["aux"].values()]))
    hits = len(srv.hits)
    rep = run_all(ctx)
    assert count.read_text().split() == ["L2A", "FD", "FD"]  # STACK_B has no previous FD: reused
    assert prev["id"] in srv.hits[hits:]
    jo = (ver_dir(ctx) / "joborders" / "L2A_STACK_A.xml").read_text()
    assert str(ctx.in_dir / "L2A_PREV" / prev["id"]) in jo
    assert statuses(rep) == {"N05W061": "done", "N05W060": "done"}
    assert remaining_gb(fd, ctx.in_dir, ctx.out_dir, "4.4.5") == 0
    count.unlink()
    run_all(make_ctx(tmp_path, make_plan(srv, "FH"), stub_bin(), output="FH"))
    assert count.read_text().split() == ["FH", "FH"]  # FD-made L2A serves FH


def test_fd_tile_without_any_previous_fd_is_no_data(tmp_path, srv, stub_bin, monkeypatch):
    count = tmp_path / "count"
    monkeypatch.setenv("STUB_COUNT", str(count))
    ctx = make_ctx(tmp_path, make_plan(srv, "FD", prev={"STACK_B"}), stub_bin(), output="FD")
    rep = run_all(ctx)
    assert statuses(rep) == {"N05W061": "no_data", "N05W060": "done"}  # N05W061: STACK_A only
    assert rep["targets"][0]["message"] == "No previous FD for any of its stacks."
    assert count.read_text().split() == ["L2A", "L2A", "FD"]  # no all-no-data L2B for N05W061


def test_explain_names_who_failed(tmp_path):
    log = tmp_path / "x.log"
    assert explain(-9, 0, log, 4, who="The TIFF step").startswith("The TIFF step ran out of memory")
    assert explain(3, 0, log, who="The TIFF step").startswith("The TIFF step exited with code 3")
