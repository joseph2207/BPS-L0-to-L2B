"""Command line: python -m bpsrun [run|versions|plan|check]."""
from __future__ import annotations

import errno
import logging
import math
import os
import shutil
import signal
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from bpsrun import catalogue, download, intellect, plan as plan_mod, preflight, runner, tiffplan, versions
from bpsrun.auth import AuthError, Token
from bpsrun.config import InputError, load_config, write_template

KNOWN = (InputError, preflight.PreflightError, AuthError, plan_mod.PlanError,
         catalogue.CatalogueError, download.DownloadError, runner.RunError)
COMMANDS = ("run", "versions", "plan", "check")


class _Terse(logging.Formatter):
    def formatException(self, ei):  # tracebacks go to run.log only
        return ""


def _hard_exit(code: int):
    # the runner's prefetch thread is not a daemon: a normal return would wait for it
    logging.shutdown()
    os._exit(code)


def _on_sigterm(signum, frame):
    raise KeyboardInterrupt


def _where(aoi) -> str:
    """The middle and the size of the area, so that swapped coordinates are seen at once."""
    x0, y0, x1, y1 = aoi.bounds
    if x1 - x0 > 180:
        return "on both sides of the 180th meridian"
    lat, lon = (y0 + y1) / 2, (x0 + x1) / 2
    return (f"centre {abs(lat):.3f} {'S' if lat < 0 else 'N'}, {abs(lon):.3f} {'W' if lon < 0 else 'E'}, "
            f"{(x1 - x0) * 111.32 * math.cos(math.radians(lat)):.2f} x {(y1 - y0) * 111.32:.2f} km")


def _setup_log(out_dir: Path) -> logging.Logger:
    log = logging.getLogger("bpsrun")
    log.setLevel(logging.INFO)
    for h in log.handlers[:]:
        log.removeHandler(h)
        h.close()
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(_Terse("%(message)s"))
    log.addHandler(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    f = logging.FileHandler(out_dir / "run.log", encoding="utf-8")
    f.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(f)
    with open(out_dir / "run.log", "a", encoding="utf-8") as h:
        h.write(f"----- run {datetime.now(timezone.utc).isoformat(timespec='seconds')} -----\n")
    return log


def _cleanup(in_dir: Path) -> None:
    for d in (in_dir / "AUX", in_dir / "L2A_PREV", in_dir / "ESA", *sorted((in_dir / "L1C").glob("*")),
              *sorted((in_dir / "L1A").glob("*")), *sorted((in_dir / "L0").glob("*"))):
        download.cleanup_partial(d)


def _table(rep: dict) -> str:
    rows = []
    for t in rep["targets"]:
        rows.append(f"{t['kind']} {t['id']}: {t['status']}")
        rows += [f"    {p['path'] if isinstance(p, dict) else p}" for p in t["products"]]
        if t["message"]:
            rows.append(f"    {t['message']}")
    return "\n".join(rows)


def _versions_table(m: dict) -> str:
    return "\n".join(f"{v}  {i['tag']}  {i['bin']}"
                     + (f"  with fixes: {', '.join(i['fixes'])}" if i.get("fixes") else "")
                     for v, i in m["versions"].items())


def _in_dir(env) -> Path:
    return Path(env.get("IN_DIR") or Path(env.get("WORK_DIR", "/home/worker/workDir")) / "inDir")


def _out_dir(env) -> Path:
    return Path(env.get("OUT_DIR") or Path(env.get("WORK_DIR", "/home/worker/workDir")) / "outDir")


def _work_root(env) -> Path:
    return Path(env.get("WORK_DIR", "/home/worker/workDir")) / "work"


def _append(path: Path, msg: str) -> None:
    try:  # best effort: the job's own outputs must say what went wrong
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def _export(env) -> None:
    """Put the results into the Intellect output folders; never changes the exit code."""
    out = _out_dir(env)
    try:
        n, rep = intellect.export_outputs(out)
    except Exception as e:
        msg = f"Could not save the Intellect outputs: {e}"
        print(msg)
        _append(out / "run.log", msg)
        try:  # the report zip is small: there may still be room for it, now with the reason
            intellect.export_report(out)
        except Exception:
            pass
        return
    if rep:
        print(f"Saved {n} product{'' if n == 1 else 's'} to outDir/products "
              f"and the report to outDir/report/{rep.name}.")


def _disk_full(env, where: str = "") -> str:
    """What to do about a full disk. The service throws the job's work folder away afterwards, so there the downloads
    go first: that makes room for the log, the report and the export."""
    if env.get("INTELLECT_OUTPUTS") != "1":
        return (f"The disk is full{where}. Free space or move my-run to a bigger disk, "
                "then run the same command again; finished work is kept.")
    for d in (*(_in_dir(env) / n for n in ("L1C", "L1A", "L0", "ESA")), _work_root(env)):
        shutil.rmtree(d, ignore_errors=True)
    return f"The disk is full{where}. Choose a smaller area, or ask the owner of the service to raise its Storage."


def _run(cmd: str, env, log_holder: list) -> int:
    work = Path(env.get("WORK_DIR", "/home/worker/workDir"))
    in_dir = _in_dir(env)
    out_dir = _out_dir(env)
    props = Path(env.get("WPS_PROPS") or work / "WPS-INPUT.properties")
    if not props.exists() and (work / "FSTEP-WPS-INPUT.properties").is_file():
        props = work / "FSTEP-WPS-INPUT.properties"  # the name the Insula docs give the job's inputs file
    res_roots = [Path(env.get("RESOURCES_DIR", "/home/worker/resources")), work / "resources", work]
    try:
        manifest = versions.load_manifest()
    except (OSError, ValueError):
        raise InputError("The BPS version manifest is missing; this image is broken.") from None
    if cmd == "versions":
        print(_versions_table(manifest))
        return 0
    if props.is_dir():
        raise InputError(
            f"{props} is a folder, probably created by Docker because the file did not exist "
            "when it was mounted. Delete that folder and mount the whole run folder "
            '(-v "$PWD/my-run:/home/worker/workDir"), not the file.')
    if not props.is_file():
        preflight.check_writable(props.parent)
        write_template(props)
        print(f"No input file found. A template was written to {props} "
              "(my-run/WPS-INPUT.properties on your computer; if it is not there, "
              "the -v ...:/home/worker/workDir line is missing).\n"
              "Fill in aoi, token, baseline and global_coverage (check the other lines), "
              "then run again.")
        return 1

    cfg, warns = load_config(props, list(manifest["versions"]))
    v = cfg.bps_version
    info = manifest["versions"].get(v)
    if not info or not Path(info["bin"]).is_dir() or info["tag"] != versions.tag_for(v):
        raise InputError(f"BPS {v} is not installed correctly in this image.")
    preflight.check_writable(in_dir, out_dir)
    log = log_holder[0] = _setup_log(out_dir)
    if cmd == "run" and not cfg.plan_only:  # an earlier run's: it would pass for this one's if this one stops early
        (out_dir / "run_report.json").unlink(missing_ok=True)
    kind = "L1" if cfg.desired_output in ("L1A", "L1B") else cfg.desired_output

    def bps_needs() -> dict:
        """The resource folders. Refuses a machine without them, or without the memory."""
        found = preflight.find_resources(kind, res_roots)
        warns.extend(preflight.check_memory(kind, preflight.memory_gb()))
        return found
    resources = {} if cfg.tiff_only else bps_needs()  # tiff_only: only the plan knows whether BPS must run
    gb, cpu = preflight.memory_gb(), preflight.cpus()

    image = manifest.get("image", {})
    log.info("bpsrun: BPS %s, tag %s, image %s (%s)", v, info["tag"],
             image.get("tag"), image.get("commit"))
    if info.get("fixes"):
        log.info("BPS %s includes ESA's fixes from a later BPS release: %s", v, ", ".join(info["fixes"]))
    log.info("Area: %s", _where(cfg.aoi))
    log.info("Inputs: %s", cfg.public_dict())
    if not cfg.tiff_only:
        log.info("Resources: %s", ", ".join(f"{n}={d}" for n, d in resources.items()))
    for w in warns:
        log.info("Warning: %s", w)
    token = Token(cfg.token)
    token.bearer()  # fail fast on a bad token
    if cmd == "check":
        if cfg.tiff_only:
            log.info("Whether BPS must run, and so whether this machine has the memory and the resource folders for "
                     "it, is known only from the plan.")
        log.info("Checks passed.")
        return 0

    plan, reused = plan_mod.load_or_build(cfg, out_dir)
    log.info("%s plan:\n%s", "Saved" if reused else "New", plan_mod.format_plan(plan))
    if cfg.tiff_only and tiffplan.needs_bps(plan):
        try:
            resources = bps_needs()
            log.info("Resources: %s", ", ".join(f"{n}={d}" for n, d in resources.items()))
        except preflight.PreflightError as e:
            units = [u for u in plan["tiff"]["units"] if u["product"]]
            if not units:
                raise
            log.warning("BPS cannot run here, so only what ESA made is delivered: %s", e)
            # without BPS's units, which check_limits would take for downloads
            plan = plan | {"passes": {}, "l1a": {}, "no_bps": str(e), "tiff": plan["tiff"] | {"units": units}}
    plan_mod.check_limits(plan, cfg, in_dir, out_dir)
    if cmd == "plan" or cfg.plan_only:
        log.info("Plan written to %s. Nothing was downloaded.", out_dir / "plan.json")
        return 0

    _cleanup(in_dir)
    ctx = runner.Context(cfg=cfg, plan=plan, in_dir=in_dir, out_dir=out_dir, resources=resources,
                         bin_dir=Path(info["bin"]), tag=info["tag"], cpu=cpu,
                         ram_mb=int(gb * 1024 * runner.RAM_SHARE), token=token, log=log,
                         work_root=_work_root(env), export=env.get("INTELLECT_OUTPUTS") == "1")
    rep = runner.run_all(ctx)
    if ctx.full:
        log.info(_disk_full(env))
    log.info("Results:\n%s", _table(rep))
    if cfg.desired_output in ("L1", "L1C") and not rep["targets"]:
        if rep["left_out"] and not any(ps["cycles"] for ps in plan["passes"].values()):
            log.info('No L1 product was made: every L0 product was left out (see "Left out" above), '
                     "for example: %s.", rep["left_out"][0]["reason"])
        else:
            log.info("No L1 frame over the area of interest: nothing was made." if cfg.desired_output == "L1"
                     else "No stack over the area of interest: nothing was made.")
    elif all(t["status"] == "no_data" for t in rep["targets"]):
        log.info("No product was made: every tile is no_data.")
    return runner.exit_code(rep)


def _say(holder: list, env, msg: str) -> None:
    if holder[0]:
        holder[0].info(msg)
        return
    print(msg)
    if env.get("INTELLECT_OUTPUTS") == "1":  # no run.log yet: keep the reason for the job's report
        _append(_out_dir(env) / "run.log", msg)


def main(argv: list[str] | None = None, env=os.environ) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else "run"
    if cmd not in COMMANDS:
        print(f"Unknown command '{cmd}'. Use one of: {', '.join(COMMANDS)}.")
        return 1
    old = signal.signal(signal.SIGTERM, _on_sigterm)
    holder: list = [None]
    try:
        return _run(cmd, env, holder)
    except KeyboardInterrupt:
        _say(holder, env, "Stopped. Rerun the same command to continue.")
        _cleanup(_in_dir(env))
        _hard_exit(130)
    except KNOWN as e:  # their messages never include the token
        _say(holder, env, str(e))
        return 1
    except Exception as e:
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
            advice = _disk_full(env, f" (writing {e.filename})" if e.filename else "")
            if env.get("INTELLECT_OUTPUTS") == "1":
                _say(holder, env, advice)
                _export(env)  # _hard_exit would skip it
            else:
                print(advice)  # not logged: run.log may be on the full disk; _hard_exit skips the prefetch thread
            _hard_exit(1)
        if holder[0]:
            holder[0].exception("Unexpected error")
            print("Unexpected error, see outDir/run.log")
        else:  # no run.log yet: say what happened and keep the traceback on stderr
            detail = f"{e.strerror}: {e.filename}" if isinstance(e, OSError) and e.strerror else str(e)
            print(f"Unexpected error: {type(e).__name__}: {detail}")
            traceback.print_exc()
        return 1
    finally:
        signal.signal(signal.SIGTERM, old)
        if env.get("INTELLECT_OUTPUTS") == "1" and cmd != "versions":
            _export(env)  # not reached after _hard_exit (stop, disk full)


if __name__ == "__main__":
    sys.exit(main())
