# BPS multi-version Docker image: design

16 Dec 2026 · Joseph

One public Docker image with BPS 4.4.2, 4.4.3, 4.4.4 and 4.4.5 preinstalled turns a polygon and six parameters into BIOMASS L2B FH, FD or AGB tiles on the user's own machine. The user writes one input file, mounts one folder, runs one command. A small Python orchestrator finds and downloads each L1C stack once, runs L2A once per stack, then builds each tile's L2B from exactly the stacks that cover it. Measured: the four versions install side by side in 2.5 GB, and each one enforces its own processor tag (04.42 to 04.45).

## Intent and scope

The goal is to let a MAAP user with no BPS experience produce L2B tiles for their own area on their own machine, with no installs, notebooks or JobOrders.

Goals:
- One public image, all four BPS versions preinstalled, version chosen per run.
- Inputs: polygon, BPS version, mission phase, desired output, MAAP offline token, baseline, global coverage.
- Automatic discovery and download of S1/S2/S3 `STA__1S` stacks, the `AUX_PP2_*` files and (for FD) the previous coverage's L2A FD.
- Same input/output logic as the old image: `WPS-INPUT.properties` in, `outDir` out, under `/home/worker/workDir`.
- Safe to interrupt and rerun; finished work is never redone.
- Fails in seconds with a plain message on bad input or an under-sized machine; never reports a failure as success.

Not in v1: L0 to L1C processing; L3; a GUI; several outputs in one run (a second run with another output reuses all downloads and L2A); FD fed into FH or AGB; the AGB second iteration; tomographic FH.

Would count as failure even if it runs: a tile's L2B silently built from an incomplete set of stacks; hours of downloading before an invalid version, token or combination is found; results left inside the container; a token in logs, outputs or the image; a user needing conda or JobOrder knowledge.

## Decisions

| Decision | By | Reason |
|---|---|---|
| Approach B: lean orchestrator with one shared stack store | Joseph | Stack = unit of download and L2A, tile = unit of L2B; no stack missed or fetched twice |
| BPS installed from the `biomass-bps` conda channel, versions 4.4.2, 4.4.3, 4.4.4, 4.4.5 | Joseph | |
| Internal resources (FNF, LCM, CAL_AB) come from a local folder the user mounts; not shipped | Joseph | |
| The polygon selects 1°×1° tiles; each touched tile gets a complete L2B, including parts outside the polygon | Read back, not corrected | L2B products are per tile |
| FD + TOMOGRAPHIC refused | Read back, not corrected | Manual §5.3.3.4: L2B FD only in INTERFEROMETRIC |
| FD uses ESA's published L2A FD of coverage N-1 for each stack; FD with coverage 1 refused | Joseph (picks) | Without it BPS runs FD "first cycle" and writes an all-no-data map |
| AGB runs on non-overlapping 3×3 blocks of a fixed global grid; all products BPS writes are delivered, touched tiles flagged | Joseph (picks) | One AGB run writes a product for each tile of its 3×3 block |
| FH and AGB always use the "without FD" processors; no AGB second iteration | Joseph (picks) | Same as the reference notebook; keeps v1 small |
| TOMOGRAPHIC FH = standard FH | Joseph (picks) | The tomographic FH product has no published format yet (marked "not available" in BPS 4.5.0) |
| First-stack gate: the first stack is downloaded and processed before any other is fetched; if its L2A fails, the run stops | Joseph (picks) | Catches a version that can't read the catalogue's L1C after ~3 GB, not 300 GB |
| Image published to GitHub Container Registry, built by GitHub Actions | Joseph (picks) | |
| Calls marked **[call]** below | Claude | Changeable without touching the architecture |

## Approaches considered

| | Approach | Verdict |
|---|---|---|
| A | Patch the old image: keep JOBuilder.py, the biofetch env, set_environment.bash and per-tile folders; switch to conda; add L2B | Rejected: the per-tile layout causes the missing-stack bug, and fixing the 25 issues found in review means rewriting most of it |
| B | New lean orchestrator with one shared stack store | Chosen |
| C | B's image with the pipeline as a Snakemake workflow | Rejected: catalogue results make the workflow dynamic (fragile), timestamp-based reruns misfire on Mac/Windows mounts, errors unreadable for non-experts. B keeps its two good ideas: a plan-only mode and one heavy step at a time |

## What the user does

One-time: install Docker (Docker Desktop on Mac and Windows), give it enough memory (see Errors and machine sizing), pull the image.

Folders on the host:

```
my-run/                     → mounted as /home/worker/workDir
├── WPS-INPUT.properties    ← the only file the user writes
├── inDir/                  ← created by the image: downloads (cache)
└── outDir/                 ← created by the image: products, logs, report

bps-resources/              → mounted read-only as /home/worker/resources
├── FNF/
├── LCM/
└── CAL_AB/
```

**[call]** If `/home/worker/resources` is not mounted, the image looks in `workDir/resources`, so a user can use a single mount.

Run:

```
docker run --rm -it \
  -v "$PWD/my-run:/home/worker/workDir" \
  -v "/path/to/bps-resources:/home/worker/resources:ro" \
  ghcr.io/<owner>/bps-multiversion:<tag>
```

Linux users add `--user "$(id -u):$(id -g)"`. If `WPS-INPUT.properties` is missing, the image writes a commented template into `my-run/` and exits with a message. Extra commands as the first argument: `versions` (installed versions and tags), `plan` (plan only), `check` (preflight only).

Input file (`key=value`, quotes allowed, `#` comments, Windows line endings tolerated):

| Key | Required | Example | Rule |
|---|---|---|---|
| `aoi` | yes | `POLYGON((-48.6 -3.4, …))` | WKT Polygon or MultiPolygon, lon/lat (EPSG:4326); invalid geometry repaired and logged |
| `bps_version` | yes | `4.4.5` | One of the installed versions; the error lists them |
| `mission_phase` | yes | `INTERFEROMETRIC` | TOMOGRAPHIC or INTERFEROMETRIC (TOM, INT accepted) |
| `desired_output` | yes | `FH` | FH, FD or AGB; FD needs INTERFEROMETRIC |
| `token` | yes | MAAP offline token | Exchanged during preflight; never logged or copied |
| `baseline` | yes | `02` | Two digits (`2` becomes `02`) |
| `global_coverage` | yes | `2` | Positive integer; FD needs 2 or more |
| `plan_only` | no | `false` | Print the plan and stop |
| `keep_l1c` | no | `false` | **[call]** Default false: a stack's L1C is deleted once its L2A is done, so disk use stays at a few stacks (one AGB neighbourhood is ~350 GB). Rerunning with another version re-downloads |
| `max_download_gb` | no | `500` | **[call]** Refuse plans larger than this |
| `refresh_plan` | no | `false` | **[call]** Force a new catalogue search instead of reusing the saved plan |

`iono_correction` from the old file is accepted and ignored with a notice.

## Pipeline

Each step writes a completion marker only after checking its outputs, so a rerun with the same inputs skips finished work.

1. **Preflight** (seconds, no downloads)
    - Validate the input file. Unknown keys give a warning.
    - Resolve the BPS env and check that the tag rule `vM.m.p → 0M.mp` matches the tag the package enforces.
    - Find FNF (always) and LCM, CAL_AB (AGB); a missing folder gives an error naming it.
    - Exchange the token at MAAP IAM; failure says the token is invalid or expired and how to get a new one.
    - Check that `inDir` and `outDir` are writable.
    - Read memory and CPU limits from cgroup. **[call]** Below 20 GB (manual minimum) the run stops with instructions to raise Docker's memory; below the step's reference (L2A 30 GB, AGB 64 GB) it warns and continues. Thresholds are revised after the validation runs.
2. **Tiles**
    - FH/FD: 1°×1° cells whose area intersects the polygon (exact, not the bounding box). Tile ID `[N|S]DD[E|W]DDD` from the lower-left corner. Polygons crossing ±180° are split; points and lines on whole degrees still get their tile.
    - AGB: the touched tiles are grouped into 3×3 blocks of a fixed global grid. Block centres sit at latitude `3·floor(lat/3)+1` and longitude `3·floor(lon/3)+1` (tile lower-left corners), so a tile always falls in the same block. Each block's centre is a `central_tile_id`; its search area is the 5×5 tiles around it (latitude clamped, longitude wrapped).
3. **Catalogue search** per search tile and swath (S1, S2, S3) on `BiomassLevel1c`, filter `product:type`, `eofeos:mission_phase`, `eofeos:global_coverage_id`, `version` (= baseline). Every page is followed; no silent cap. A tile's search is all-or-nothing, with retries on 429, 5xx and network errors; if it still fails, the run stops. Each found stack is re-queried by `eofeos:stack_id` so stacks crossing tile edges come back complete.
4. **Group**: drop duplicate items; for two items of the same acquisition keep the latest processing (manual "Latest" rule); group by stack id; footprint = union of item geometries; stacks with fewer than 2 or more than 8 acquisitions are logged and skipped.
5. **Membership**: stack S belongs to tile T when the area of footprint(S) ∩ T is greater than zero. FH/FD for T use T's stacks; AGB for a block uses the stacks of its 25 tiles.
6. **AUX** (`AUX_PP2_2A`, plus `AUX_PP2_FH`, `_FD` or `_AB`) from `BiomassAux`. **[call]** Prefer the requested baseline, then a validity window covering the acquisitions, then the newest generation. No item with the requested baseline stops the run with the available baselines listed (the old code silently fell back).
7. **Previous FD (FD only)**: for each stack, the `FP_FD__L2A` of coverage N-1 with the same mission phase, swath, track and frame from `BiomassLevel2a`, latest processing. Stacks without one are listed in the plan and their area stays no-data; if no stack has one, the run stops before downloading.
8. **Plan**: everything above is frozen in `outDir/plan.json`. The printout shows tiles, stacks, products, GB to download (asset sizes, 0.5 GB per product when unknown), peak disk and RAM. Free space on `inDir` is checked (largest stack ×2 plus margin when `keep_l1c=false`, otherwise the total). Over `max_download_gb` or over free space stops the run. `plan_only` stops here. A rerun with the same inputs reuses the plan.
9. **Download**, one stack at a time into `inDir/L1C/<stack_id>/`: `.part` file, Bearer token refreshed before expiry and once on 401, Content-Type not HTML, size equal to the STAC asset size when given, zip test, extract to a temp folder, rename, `.complete` marker, 5 retries with backoff. **[call]** One download at a time, overlapping the previous stack's L2A once the first-stack gate has passed.
10. **L2A**, once per stack and version: JobOrder from the list-based L2A template (`L2A_P`, version tag, FNF folder, all `STA__1S` of the stack, `AUX_PP2_2A`, previous FD when present, output `outDir/v<version>/L2A/<stack_id>/`, requested baseline, CPU and RAM from the container limits). Checks: no `{{…}}` left, XML parses. Run `<env>/bin/bps_l2a_processor --working-dir <tmp> <JobOrder>`, one heavy processor at a time. Success = exit 0 and the expected `FP_FH__L2A`, `FP_GN__L2A` (and `FP_FD__L2A` in INT) present; exit 0 with no output = "no forest / no data". Then the L1C is deleted unless `keep_l1c`.
11. **L2B**, per tile (FH, FD) or block (AGB), with inputs from the plan, never from scanning folders:
    - FH: `L2B_FH_P_withoutFD`, `tile_id`, the member stacks' `FP_FH__L2A`, `AUX_PP2_FH`.
    - FD: `L2B_FD_P`, `tile_id`, the member stacks' `FP_FD__L2A`, `AUX_PP2_FD`.
    - AGB: `L2B_AGB_P_withoutFD_withoutAGB`, `central_tile_id`, the block's `FP_GN__L2A`, `AUX_PP2_AB`, LCM and CAL_AB folders.
    - A tile that depends on a failed stack is marked failed, never built from a partial set. A tile with no stacks is "no data".
12. **Report**: `outDir/run_report.json` and a printed table with each tile's status (done, failed, no data, outside polygon for AGB block extras), product paths, stacks, AUX ids, BPS version and tag, image tag and digest, lock hash, timings, and the input file without the token. **[call]** Exit code 0 when every tile is done or no data, 2 when some failed, 1 on a preflight or plan error or when nothing was produced.

## Outputs

```
outDir/
├── plan.json
├── run_report.json
├── run.log
└── v4.4.5/
    ├── L2A/<stack_id>/BIO_FP_{FH,FD,GN}__L2A_*
    ├── L2B_FH/<tile_id>/BIO_FP_FH__L2B_*
    ├── L2B_AGB/<tile_id>/BIO_FP_AGB_L2B_*
    ├── joborders/
    └── logs/
```

Each BPS version writes under its own `v<version>/`, so versions never mix.

## The image

- Base: slim Debian or Ubuntu, micromamba, `tini` as PID 1.
- `orchestrator` env: python 3.12, pystac-client, shapely ≥2, requests; JobOrders filled and checked with the standard library.
- One env per BPS version (`bps-4.4.2` … `bps-4.4.5`) with python 3.12 and only the four L2 processors, all created in one `RUN` from one package cache and cleaned in the same `RUN`, so identical files are stored once. Measured: 1.7 GB for the first version, 283 MB for each further one, 2.5 GB for all four.
- JobOrder templates from the old project, fixed: the `{{PATH_STA1S}` brace bug; L2A uses the list-based template so 3- and 7-acquisition stacks both work.
- Non-root user `worker` (uid 1000); `HOME`, `NUMBA_CACHE_DIR`, `MPLCONFIGDIR` under `/tmp`; `HDF5_USE_FILE_LOCKING=FALSE`; works with `--user`.
- `.dockerignore` lets in only what the Dockerfile names (no tokens, no `.git`).
- Reproducible: one lockfile per version and architecture (package URLs and md5), committed; the image builds only from lockfiles. A version added later = new lockfile, rebuild, tests, new tag.
- **[call]** Multi-arch `linux/amd64` and `linux/arm64`: all four versions install on ARM, so Apple Silicon runs natively. arm64 stays marked experimental until one validation run matches amd64.
- Tags `YYYY.MM.N` plus `latest`; labels list the BPS versions, build date and commit.
- Build fails unless: each processor prints the expected `--version`; the tag rule matches each package's enforced tag; each template rendered for each version passes that version's own JobOrder parser.

## Errors and machine sizing

- Memory: 32 GB or more for FH and FD, 64 GB for AGB (manual reference values). Docker Desktop's default is far lower; raise it in Settings → Resources (Mac) or `.wslconfig` (Windows).
- Disk: the plan prints it; on Windows keep `my-run/` in the WSL filesystem, not `C:\`.
- Every error says what went wrong, why, and what to do, in one or two sentences; details go to the log.
- Exit 137 or a cgroup out-of-memory event: "BPS ran out of memory (limit X GB, needs about Y GB); raise Docker's memory". Exit 128: "BPS reported a failure", the log path and its last error lines.
- Ctrl-C or `docker stop`: tini forwards the signal, the running processor is stopped, `.part` files removed, completed markers kept.

## Testing and validation

In CI, without MAAP access or a large machine:
- Unit tests: input parsing; tiles (polygon vs box, ±180°, whole-degree points, poles); AGB block grid; neighbourhoods; Latest rule; membership; tag rule; AUX and previous-FD selection; disk arithmetic; exit-code messages.
- Recorded real catalogue responses for search, paging and grouping.
- Downloads against a local fake server: 401 then refresh, truncated zip, HTML page with status 200, 5xx retries, resume after a kill.
- Full FH, FD and AGB runs with a stub processor that parses each JobOrder with the real BPS parser of the chosen version and writes correctly named dummy outputs, interrupted and resumed.

With MAAP access, before each release:
- A plan-only run on a real polygon whose tiles, stacks and GB match a manual catalogue query.
- One real FH run (one tile) on a machine with 32 GB or more, on amd64, then arm64, outputs compared.
- One real FD run (coverage 2 or more) and one real AGB block on a 64 GB machine.
- Comparison with ESA-published L2B for the same tile and version where available.

This working environment cannot reach the MAAP catalogue, IAM or data hosts. Real runs need those hosts allowed in its network settings, or runs on Joseph's machine or a rented 64 GB VM. Peak memory per step is measured there and the preflight thresholds updated.

## Verified facts

- `biomass-bps` has `bps-l2a_processor` and `bps-l2b_fh/fd/agb_processor` for 4.4.2 to 4.4.5: pure Python, MIT licence, dependencies from conda-forge (gdal ≥3.10,<3.11, opencv headless, numba, netcdf4, python ≥3.12). They install on linux-64 and linux-aarch64.
- All four L2 processors of each version run `--version` when called by full path; no activation script.
- Each version rejects a JobOrder whose `Processor_Version` is not its own tag (04.42, 04.43, 04.44, 04.45). The old code wrote 04.44 for every 4.4.x, so 4.4.2, 4.4.3 and 4.4.5 could never have run.
- All four versions target L1 product format V1.6.1.
- JobOrder contract, same in all four: L2A `L2A_P`, config `FNF` (folder) and optional `L2A_P_Conf`, optional `FP_FD__L2A` input, inputs keyed by File_Type; FH `L2B_FH_P_withoutFD|withFD` with `tile_id`; FD `L2B_FD_P` with `tile_id`; AGB `L2B_AGB_P_{withFD|withoutFD}_{withAGB|withoutAGB}` with `central_tile_id`, config `LCM`, `CAL_AB` (folders).
- FD without the previous coverage writes an all-no-data map (`l2a_processor/fd/fd_commands.py`). One AGB run writes one product per tile of the 3×3 block (`l2b_agb_processor/agb/agb_commands.py`).
- Memory reference (manual §5.3.2): L2A 30 GB, L2B FH/FD 9 GB, AGB 64 GB; BPS minimum 20 GB. BPS exit codes 0 and 128.
- Volume: about 0.5 GB per `STA__1S` product, about 3 per INT stack and 7 per TOM stack, at most 8; one reference AGB neighbourhood was about 653 products (≈350 GB).
- The review of the old image found 25 issues, among them templates that were never found, JOBuilder exiting 0 on errors, stale JobOrders re-run, downloads with no token refresh or integrity check, outputs written inside the container, an x86-only build and running as root (`old_version_review.md`).

## Open items

- During validation: real peak memory per step; property names in `BiomassLevel2a` used to match the previous FD (swath, track, frame); whether ESA's previous-coverage FD reads in each 4.4.x version; whether L1C currently in the catalogue reads in 4.4.x (the first-stack gate catches it at run time).
- Confirm the MAAP IAM offline-token client used by the old code is the one ESA documents, and the token lifetimes.
- GitHub repository for the code and image (owner and name), needed at implementation.

Left to the builder: code structure and module names, CLI parsing, log format, retry constants, fake-server and fixture tooling, the exact base image, how lockfiles are generated, the GitHub Actions layout, and README wording (must cover What the user does and Errors and machine sizing).
