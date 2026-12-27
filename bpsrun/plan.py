"""Freeze targets, stacks, products, AUX and previous FD into plan.json."""
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from bpsrun import catalogue, tiles as T
from bpsrun.config import Config

UNKNOWN_GB = 0.5  # per product of unknown size
AUX_TYPES = {"FH": "AUX_PP2_FH", "FD": "AUX_PP2_FD", "AGB": "AUX_PP2_AB"}
RAM_GB = {"FH": 30, "FD": 30, "AGB": 64}
SCHEMA = 4  # 4: L1C plans and force_l0; 3: L1 plans; 2: aux_candidates (plans of another schema are rebuilt)


class PlanError(Exception):
    """Message is shown to the user as is."""


def inputs_hash(cfg: Config) -> str:
    d = [cfg.aoi.wkt, cfg.mission_phase, cfg.desired_output, cfg.baseline, cfg.global_coverage,
         cfg.force_l0] + [2] * cfg.tiff_only  # 2: the form of tiff_only's plans; without it, saved hashes stay
    return hashlib.sha256(json.dumps(d).encode()).hexdigest()


def _gb(p) -> float:
    return (p["size"] / 1e9) if p.get("size") is not None else UNKNOWN_GB


def _utc(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def build_plan(cfg: Config, search=catalogue.search) -> dict:
    if cfg.aoi.is_empty:
        raise PlanError("The area of interest is empty.")
    if cfg.tiff_only:
        from bpsrun import tiffplan  # tiffplan imports this module
        return tiffplan.build_tiff_plan(cfg, search)
    out = cfg.desired_output
    if out == "L1":
        from bpsrun import l0plan  # l0plan imports this module
        return l0plan.build_l1_plan(cfg, search)
    if out == "L1C":
        from bpsrun import l1cplan  # l1cplan imports this module
        return l1cplan.build_l1c_plan(cfg, search)
    aoi, warnings = T.aoi_tiles(cfg.aoi)
    if not aoi:
        raise PlanError("The area of interest covers no BPS tile "
                        "(the grid covers latitude -70 to 70).")
    if out == "AGB":
        blocks = T.agb_blocks(aoi)
        raw = [(c, "block", T.neighbourhood(c, 1), ts, T.neighbourhood(c, 2))
               for c, ts in blocks.items()]
    else:
        raw = [(t, "tile", [t], [t], [t]) for t in aoi]
    search_tiles = sorted({t for r in raw for t in r[4]})
    stacks, skipped = catalogue.find_stacks(
        search_tiles, cfg.mission_phase, cfg.global_coverage, cfg.baseline, search=search)
    mem = catalogue.membership(stacks, search_tiles)
    targets = [{"id": i, "kind": k, "tiles": tl, "aoi_tiles": al,
                "stacks": sorted({s for t in area for s in mem[t]})}
               for i, k, tl, al, area in sorted(raw)]
    used = {s for t in targets for s in t["stacks"]}
    if not used:
        raise PlanError(
            f"No {cfg.mission_phase} stacks found for global_coverage {cfg.global_coverage} "
            f"and baseline {cfg.baseline} over the area of interest.")
    stacks = {s: dict(stacks[s]) for s in sorted(used)}
    for s in stacks.values():
        s["prev_fd"] = None
        if out == "FD":
            s["prev_fd"] = catalogue.previous_fd(
                s, cfg.mission_phase, cfg.global_coverage, search=search)
    if out == "FD" and not any(s["prev_fd"] for s in stacks.values()):
        raise PlanError("No previous FD found for any stack: check global_coverage "
                        f"({cfg.global_coverage - 1} must have FD products).")
    times = [_utc(p["start"]) for s in stacks.values() for p in s["products"]]
    cands = {pt: catalogue.aux_candidates(pt, cfg.baseline, times, search=search)
             for pt in ("AUX_PP2_2A", AUX_TYPES[out])}
    aux = {pt: c[0] for pt, c in cands.items()}
    plan = {"schema": SCHEMA, "inputs_hash": inputs_hash(cfg), "inputs": cfg.public_dict(),
            "aoi_tiles": aoi, "targets": targets, "stacks": stacks, "aux": aux,
            "aux_candidates": cands, "skipped_stacks": skipped, "warnings": warnings}
    extra = {p["id"]: p for p in [*aux.values(), *(s["prev_fd"] for s in stacks.values())] if p}
    plan["download_gb"] = (sum(_gb(p) for s in stacks.values() for p in s["products"])
                           + sum(_gb(p) for p in extra.values()))
    return plan


def load_or_build(cfg: Config, out_dir: Path, search=catalogue.search) -> tuple[dict, bool]:
    path = Path(out_dir) / "plan.json"
    if not cfg.refresh_plan and path.is_file():
        try:
            old = json.loads(path.read_text())
            if old.get("schema") == SCHEMA and old.get("inputs_hash") == inputs_hash(cfg):
                old["inputs"] = cfg.public_dict()  # inputs outside the hash may differ
                _write(path, old)
                return old, True
        except ValueError:
            pass  # damaged file: rebuild
    plan = build_plan(cfg, search)
    _write(path, plan)
    return plan, False


def _write(path: Path, plan: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(plan, indent=2))
    os.replace(tmp, path)


def marker(d: Path, inputs: list[str]) -> dict | None:
    """d's .complete if it was made from these inputs; a torn or stale marker counts as absent."""
    try:
        m = json.loads((Path(d) / ".complete").read_text())
    except (OSError, ValueError):
        return None
    return m if m.get("inputs") == inputs else None


def l2a_marker(out_dir: Path, version: str, sid: str, stack: dict, output: str) -> dict | None:
    """The stack's L2A marker if that L2A serves this output. FD needs L2A made with the plan's
    previous FD (L2A made without one is BPS's first cycle); FH and AGB need only the same STA."""
    m = marker(Path(out_dir) / f"v{version}" / "L2A" / sid, sorted(p["id"] for p in stack["products"]))
    prev = stack["prev_fd"]["id"] if stack["prev_fd"] else None
    return m if m and (output != "FD" or m.get("prev_fd") == prev) else None


def remaining_gb(plan, in_dir: Path, out_dir: Path, version: str) -> float:
    total, any_left = 0.0, False
    seen = set()
    for sid, s in plan["stacks"].items():
        if l2a_marker(out_dir, version, sid, s, plan["inputs"]["desired_output"]):
            continue
        any_left = True
        for p in s["products"]:
            if not (Path(in_dir) / "L1C" / sid / f"{p['id']}.complete").exists():
                total += _gb(p)
        if s["prev_fd"] and s["prev_fd"]["id"] not in seen:
            seen.add(s["prev_fd"]["id"])
            total += _gb(s["prev_fd"])
    if any_left:
        total += sum(_gb(p) for p in plan["aux"].values())
    return total


def _need_gb(plan, remaining: float, keep_l1c: bool) -> float:
    largest = max(sum(_gb(p) for p in s["products"]) for s in plan["stacks"].values())
    if keep_l1c:
        return remaining + largest
    return 2 * largest + sum(_gb(p) for p in plan["aux"].values()) + 5


def check_limits(plan, cfg: Config, in_dir: Path, out_dir: Path) -> None:
    if "tiff" in plan:
        from bpsrun import tiffplan
        return tiffplan.check_tiff_limits(plan, cfg, in_dir, out_dir)
    if cfg.desired_output == "L1":
        from bpsrun import l0plan
        return l0plan.check_l1_limits(plan, cfg, in_dir, out_dir)
    if cfg.desired_output == "L1C":
        from bpsrun import l1cplan
        return l1cplan.check_l1c_limits(plan, cfg, in_dir, out_dir)
    rem = remaining_gb(plan, in_dir, out_dir, cfg.bps_version)
    if rem > cfg.max_download_gb:
        raise PlanError(f"The run needs to download {rem:.1f} GB, more than "
                        f"max_download_gb={cfg.max_download_gb:g}. Raise max_download_gb "
                        "or choose a smaller area.")
    need = _need_gb(plan, rem, cfg.keep_l1c)
    probe = Path(in_dir)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1e9
    if free < need:
        raise PlanError(f"Not enough disk space: {need:.1f} GB needed, "
                        f"{free:.1f} GB free on the input folder.")


def format_plan(plan) -> str:
    if "tiff" in plan:
        from bpsrun import tiffplan
        return tiffplan.format_tiff_plan(plan)
    if plan["inputs"]["desired_output"] == "L1":
        from bpsrun import l0plan
        return l0plan.format_l1_plan(plan)
    if plan["inputs"]["desired_output"] == "L1C":
        from bpsrun import l1cplan
        return l1cplan.format_l1c_plan(plan)
    L = [f"Tiles in the area of interest: {len(plan['aoi_tiles'])} ({', '.join(plan['aoi_tiles'])})"]
    for t in plan["targets"]:
        L.append(f"{t['kind']} {t['id']}: {len(t['stacks'])} stack(s)")
        for sid in t["stacks"]:
            s = plan["stacks"][sid]
            L.append(f"  stack {sid} ({s['swath']}): " + ", ".join(p["id"] for p in s["products"]))
    L.append("AUX: " + ", ".join(p["id"] for p in plan["aux"].values()))
    if older := [p["id"] for c in plan["aux_candidates"].values() for p in c[1:]]:
        L.append(f"Older AUX files, used in this order if BPS {plan['inputs']['bps_version']} "
                 "cannot read one above: " + ", ".join(older))
    L.append(f"To download: {plan['download_gb']:.1f} GB")
    L.append(f"Disk needed: {_need_gb(plan, plan['download_gb'], plan['inputs']['keep_l1c']):.1f} GB")
    L.append(f"RAM for {plan['inputs']['desired_output']}: "
             f"{RAM_GB[plan['inputs']['desired_output']]} GB")
    if plan["inputs"]["desired_output"] == "FD":
        miss = [sid for sid, s in plan["stacks"].items() if not s["prev_fd"]]
        if miss:
            L.append("Stacks without a previous FD: " + ", ".join(miss))
    for k in plan["skipped_stacks"]:
        L.append(f"Skipped stack {k['stack_id']}: {k['reason']}")
    L += [f"Warning: {w}" for w in plan["warnings"]]
    return "\n".join(L)
