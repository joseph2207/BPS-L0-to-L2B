#!/usr/bin/env python3
"""Write locks/<env>-<platform>.lock (micromamba explicit format). Stdlib only."""
import argparse, json, os, pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS = ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"]
PLATFORMS = ["linux-64", "linux-aarch64"]
PROCS = ["bps-l2a_processor", "bps-l2b_fh_processor", "bps-l2b_fd_processor", "bps-l2b_agb_processor"]


def solve(mm, platform, specs, root):
    cmd = [mm, "create", "-n", "lock", "--dry-run", "--json", "-y", "--override-channels",
           "-c", "biomass-bps", "-c", "conda-forge", "--platform", platform, *specs]
    env = {**os.environ, "MAMBA_ROOT_PREFIX": root}
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode:
        sys.exit(f"solve failed ({platform} {specs}):\n{r.stdout}\n{r.stderr}")
    links = json.loads(r.stdout)["actions"]["LINK"]
    bad = [p.get("name") for p in links if not p.get("url") or not p.get("md5")]
    if bad:
        sys.exit(f"missing url/md5 for {bad}")
    lines = [f"{p['url']}#{p['md5']}" for p in sorted(links, key=lambda p: p["name"])]
    return "@EXPLICIT\n" + "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--micromamba", default="micromamba")
    ap.add_argument("--only", nargs="+", metavar="ENV", help="lock only these envs, e.g. bps-4.5.0 "
                    "(the other lockfiles stay as they are)")
    a = ap.parse_args()
    mm = a.micromamba
    envs = {"orchestrator": (ROOT / "envs/orchestrator.txt").read_text().split()}
    for v in VERSIONS:
        envs[f"bps-{v}"] = ["python=3.12"] + [f"{p}={v}" for p in PROCS]
    if a.only:
        unknown = set(a.only) - set(envs)
        if unknown:
            sys.exit(f"unknown env(s) {sorted(unknown)}; known: {sorted(envs)}")
        envs = {k: envs[k] for k in a.only}
    (ROOT / "locks").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as root:
        for name, specs in envs.items():
            for plat in PLATFORMS:
                out = ROOT / "locks" / f"{name}-{plat}.lock"
                out.write_text(solve(mm, plat, specs, root))
                print(out.name)


if __name__ == "__main__":
    main()
