#!/usr/bin/env python3
"""Write locks/<env>-<platform>.lock (micromamba explicit format). Stdlib only."""
import argparse, json, os, pathlib, subprocess, sys, tempfile, urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS = ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"]
PLATFORMS = ["linux-64"]
PROCS = ["bps-l1_framing_processor", "bps-l1_processor", "bps-stack_processor", "bps-l2a_processor",
         "bps-l2b_fh_processor", "bps-l2b_fd_processor", "bps-l2b_agb_processor"]
LIBS = "bps-l1-framing-processor-libs=4.5.0"


def specs(version):
    vt = tuple(int(x) for x in version.split("."))
    return ["python=3.12"] + [f"{p}={version}" for p in PROCS] + ([LIBS] if vt < (4, 5, 0) else [])


def read_lock(path):
    """Package name -> URL without #md5."""
    return parse(pathlib.Path(path).read_text())


def parse(text):
    out = {}
    for line in text.splitlines():
        if line.startswith("http"):
            url = line.split("#")[0]
            out[urllib.parse.unquote(url.rsplit("/", 1)[1]).rsplit("-", 2)[0]] = url
    return out


def pins(old):
    """name=version=build for every package of a lock (file names are URL-decoded: epochs are %21)."""
    res = []
    for url in old.values():
        fn = urllib.parse.unquote(url.rsplit("/", 1)[1])
        for ext in (".tar.bz2", ".conda"):
            fn = fn.removesuffix(ext)
        res.append("=".join(fn.rsplit("-", 2)))
    return res


def changed(old, new):
    return [n for n in old if n in new and old[n] != new[n]]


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
        envs[f"bps-{v}"] = specs(v)
    if a.only:
        unknown = set(a.only) - set(envs)
        if unknown:
            sys.exit(f"unknown env(s) {sorted(unknown)}; known: {sorted(envs)}")
        envs = {k: envs[k] for k in a.only}
    (ROOT / "locks").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as root:
        for name, spec in envs.items():
            for plat in PLATFORMS:
                out = ROOT / "locks" / f"{name}-{plat}.lock"
                old = read_lock(out) if out.exists() else {}
                text = solve(mm, plat, spec + pins(old), root)
                bad = changed(old, parse(text))
                if bad:
                    sys.exit(f"{out.name}: packages moved: {bad}")
                out.write_text(text)
                n = len(old)
                print(f"{out.name}: kept {n} of {n} packages, {len(text.splitlines()) - 1 - n} added")


if __name__ == "__main__":
    main()
