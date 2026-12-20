"""L1 from L0, at the start of a run: choose the AUX_INS and AUX_PP1 file of each RAW_0S with the chosen
BPS version's own readers, and check the resource folders that AUX_PP1 asks for."""
from __future__ import annotations

from bpsrun import auxread, catalogue, download
from bpsrun.preflight import PreflightError
from bpsrun.runner import Context, RunError

KINDS = ("AUX_INS___", "AUX_PP1___")


def _raws(plan: dict) -> dict[str, dict]:
    return {e["raw0s"]["id"]: e["raw0s"] for ps in plan["passes"].values() for e in ps["cycles"]}


def choose_aux(ctx: Context) -> dict[str, dict]:
    dest, v, py = ctx.in_dir / "AUX", ctx.cfg.bps_version, ctx.bin_dir / "python"
    dem_root = ctx.resources.get("DEM")
    verdicts: dict[str, dict] = {}  # each file is downloaded and read once

    def verdict(kind: str, p: dict) -> dict:
        if p["id"] not in verdicts:
            try:
                download.fetch(p, dest, ctx.token)
            except download.DownloadError as e:
                raise RunError(f"Could not download the AUX files: {e}") from None
            r = auxread.read_aux(py, kind, dest / p["id"], v, dem_root)
            if not r["ok"]:
                ctx.log.warning("BPS %s cannot read %s (%s), so the next %s file is tried.", v, p["id"], r["error"], kind)
                download.remove(dest, p["id"])
            verdicts[p["id"]] = r
        return verdicts[p["id"]]

    out = {}
    for rid, raw in sorted(_raws(ctx.plan).items()):
        times = [catalogue._utc(raw["start"]), catalogue._utc(raw["end"])]
        c = {"warnings": []}
        for kind in KINDS:
            cands = catalogue.rank_aux(ctx.plan["aux_candidates"][kind], ctx.cfg.baseline, times)
            for p in cands:
                r = verdict(kind, p)
                if r["ok"]:
                    break
            else:
                raise RunError(f"BPS {v} cannot read any {kind} file in the catalogue ({len(cands)} tried, see "
                               "run.log): ask the image maintainer for a BPS version that can.")
            c[kind] = p
            if not all(catalogue._utc(p["start"]) <= t <= catalogue._utc(p["end"]) for t in times):
                c["warnings"].append(f"{p['id']} is not valid on {times[0].date()}: BPS {v} can read no {kind} "
                                     "file valid then, so the newest one it can read is used.")
            if kind == "AUX_PP1___":
                c.update({k: r[k] for k in ("iono", "dem", "dem_missing")})
        out[rid] = c
    return out


def check_l1_resources(choices: dict, resources: dict) -> None:
    problems = []
    for c in choices.values():
        pid = c["AUX_PP1___"]["id"]
        if c["dem_missing"]:
            problems.append(f"DEM folder not found: {c['dem_missing']} (asked for by AUX_PP1 {pid})")
        if c["iono"]:
            problems += [f"{n} folder not found in the resources (AUX_PP1 {pid} turns the ionospheric calibration on)"
                         for n in ("GMF", "IRI") if n not in resources]
    if problems:
        raise PreflightError("\n".join(dict.fromkeys(problems)))


def drop_cycles_without_tec(plan: dict, choices: dict) -> list[dict]:
    rows = []
    for pid, ps in plan["passes"].items():
        keep = []
        for e in ps["cycles"]:
            if choices[e["raw0s"]["id"]]["iono"] and not e["tec"]:
                rows.append({"pass": pid, "l0_frame": e["raw0s"]["id"], "cycle": e.get("cycle"),
                             "reason": "no AUX_TEC, which AUX_PP1 needs for the ionospheric calibration"})
            else:
                keep.append(e)
        ps["cycles"] = keep
    return rows
