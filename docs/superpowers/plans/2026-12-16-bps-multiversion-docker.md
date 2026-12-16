# BPS multi-version Docker image Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One public Docker image, with BPS 4.4.2, 4.4.3, 4.4.4 and 4.4.5 preinstalled, that turns a polygon and six parameters into BIOMASS L2B FH, FD or AGB tiles on the user's own machine.

**Architecture:** A small Python package, `bpsrun`, runs in its own conda env. It validates the input file, works out the tiles and the stacks that cover them from the MAAP catalogue, and freezes all of that in `plan.json`. It downloads each stack once, runs L2A once per stack, then runs L2B per tile (FH, FD) or per 3×3 block (AGB) from exactly the stacks the plan lists. Each BPS version lives in its own conda env, and all envs are installed from committed lockfiles in one Docker layer.

**Tech Stack:**
- Python 3.12, stdlib, `requests`, `shapely>=2`, `pytest`
- micromamba 2.x with explicit lockfiles
- Debian slim, `tini`
- GitHub Actions with buildx, publishing to GHCR

**Spec:** `docs/superpowers/specs/2026-12-16-bps-multiversion-docker-design.md` (approved 16 Dec 2026). Read it before any task. The plan argues from it.

## Global Constraints

**BPS versions and environments**
- BPS versions: exactly `4.4.2`, `4.4.3`, `4.4.4`, `4.4.5`, from channel `biomass-bps` with deps from `conda-forge`, `--override-channels`.
- Each BPS env holds `python=3.12` and only `bps-l2a_processor`, `bps-l2b_fh_processor`, `bps-l2b_fd_processor` and `bps-l2b_agb_processor` pinned to the version.
- Env names are `orchestrator` and `bps-<version>`, under `MAMBA_ROOT_PREFIX=/opt/conda`.
- Processor tag rule: `vM.m.p → 0M.mp`, so 4.4.2→`04.42`, 4.4.3→`04.43`, 4.4.4→`04.44`, 4.4.5→`04.45`. Both `Processor_Version` and `Task_Version` carry it.

**Container paths**
- `/home/worker/workDir` holds `WPS-INPUT.properties`, `inDir/` and `outDir/`.
- Resources are read-only at `/home/worker/resources`, with `FNF/`, `LCM/` and `CAL_AB/` inside. The fallback location is `workDir/resources`.
- Env var names are kept from the old image: `IN_DIR`, `OUT_DIR`, `WPS_PROPS`.

**Catalogue and MAAP access**
- Catalogue: `https://catalog.maap.eo.esa.int/catalogue/`.
- Collections: `BiomassLevel1c`, `BiomassAux` and `BiomassLevel2a`.
- L1C filter: `product:type='Sx_STA__1S' and eofeos:mission_phase='<PHASE>' and eofeos:global_coverage_id='<N>' and version='<BB>'`, with `filter-lang=cql2-text`.
- Download URL: `item.assets["product"].href`.
- IAM: `https://iam.maap.eo.esa.int/realms/esa-maap/protocol/openid-connect/token`, with `grant_type=refresh_token`, `client_id=offline-token`, the client secret ESA publishes on its "Using the long lasting token" page (the same value as the old `find_aux_files.py`), and `scope=offline_access openid`.

**Tiles and stacks**
- Tile ID `[N|S]DD[E|W]DDD` comes from the lower-left corner, the same convention as BPS `dgg_utils` (S70 covers −70..−69).
- AGB block centre: `(3·floor(lat/3)+1, 3·floor(lon/3)+1)`. Block = 3×3 around the centre; search area = 5×5.
- A stack holds 2 to 8 acquisitions. Stacks outside that range are skipped and logged.

**Memory and limits**
- Memory: below 20 GB stop. Warn below 30 GB for L2A (FH, FD) and below 64 GB for AGB.
- `max_download_gb` defaults to 500, and `keep_l1c` defaults to false.

**Exit codes**
- BPS processors exit 0 on success and 128 on failure; 137 means out of memory.
- `bpsrun` exits 0 when every tile is done or no data. It exits 2 when some tiles failed and at least one is done. It exits 1 on an input, preflight or plan error, or when every tile with data failed.

**Security**
- The token never appears in a log, an exception message, `plan.json`, `run_report.json` or the image.
- `.dockerignore` lets in only the paths the Dockerfile copies.

**Image**
- The image runs as non-root `worker` uid 1000 and must also work with `--user <any uid>`.
- Set `HOME=/tmp`, `NUMBA_CACHE_DIR=/tmp/numba`, `MPLCONFIGDIR=/tmp/mpl` and `HDF5_USE_FILE_LOCKING=FALSE`.
- Image name `ghcr.io/joseph2207/bps-multiversion`; tags `YYYY.MM.N` plus `latest`.

**Calls this plan makes on top of the spec**
- `pystac-client` is dropped: paging a GET search is 10 lines with `requests`, and the all-or-nothing retries have to be ours anyway.
- The report records image tag, commit and lock hash, not the digest, because the digest cannot be known inside the image.
- AGB outputs go to `L2B_AGB/<central_tile_id>/`.
- The run stops with exit 1 if the first stack's L2A fails (the first-stack gate).

## Review Focus

1. **AOI that yields no tiles or no stacks:** a polygon outside ±70° latitude, or over an area with no `STA__1S` for that phase, coverage and baseline, should stop the run with a plain message and exit 1 before any download (Task 8).
2. **Input file written on Windows or pasted from a web page:** a UTF-8 BOM, CRLF line endings, quotes, spaces around `=`, a token containing `=`, or lat/lon swapped in the WKT should parse correctly, or fail with a message that never contains the token (Task 2).
3. **Rerun after a kill mid-download or mid-L2A:** `.part` files and output folders without `.complete` should be cleaned and redone. Finished stacks should never be redone (Task 11).
4. **Zip layouts:** a zip with one top-level folder named differently from the STAC id, files at the zip root, or `../` entries should always end up in `inDir/.../<product_id>/`, with nothing written outside it (Task 9).
5. **Bind mount not writable** (Linux without `--user`): the run should stop in preflight with a message that tells the user to add `--user "$(id -u):$(id -g)"` (Task 10).

---

## File structure

```
Dockerfile                      image build (Task 13)
.dockerignore                   allow-list (Task 13)
.github/workflows/image.yml     CI and publishing (Task 14)
README.md                       user guide (Task 15)
envs/orchestrator.txt           specs for the orchestrator env (Task 1)
scripts/lock.py                 writes locks/*.lock (Task 1)
locks/<env>-<platform>.lock     explicit lockfiles, committed (Task 1)
bpsrun/__init__.py              empty
bpsrun/__main__.py              CLI, logging, exit codes, signals (Task 12)
bpsrun/config.py                input file (Task 2)
bpsrun/tiles.py                 tiles, AGB blocks, neighbourhoods (Task 3)
bpsrun/joborder.py              render templates, check with BPS parser (Task 4)
bpsrun/templates/{l2a,l2b_fh,l2b_fd,l2b_agb}.xml   (Task 4)
bpsrun/versions.py              manifest, tag rule (Task 5)
bpsrun/buildcheck.py            build-time checks, writes manifest (Task 5)
bpsrun/auth.py                  MAAP token (Task 6)
bpsrun/catalogue.py             search, Latest rule, stacks, membership, AUX, previous FD (Task 7)
bpsrun/plan.py                  plan.json, disk and size checks (Task 8)
bpsrun/download.py              downloads (Task 9)
bpsrun/preflight.py             resources, memory, CPU, writable dirs (Task 10)
bpsrun/runner.py                L2A, L2B, markers, gate, report (Task 11)
tests/conftest.py               shared fixtures (manifest, fake server)
tests/fakeserver.py             threaded stdlib HTTP server with routes (Task 6)
tests/stub_bps.py               stub processor using the real BPS parser (Task 11)
tests/fixtures/stac/*.json      catalogue pages (Task 7)
tests/test_<module>.py          one per module
```

The dev setup is the same everywhere: micromamba on PATH, envs created from `locks/*linux-64.lock` with `micromamba create -p <dir> --file <lock>`, and the manifest written by `python -m bpsrun.buildcheck --envs-root <dir> --out <dir>/versions.json`. Tests that need real BPS read `BPSRUN_MANIFEST` (default `/opt/bps/versions.json`) and are skipped when it is missing. Run all tests with `<orchestrator>/bin/python -m pytest -q tests`.

---

### Task 1: Lockfiles

**Files:**
- Create: `envs/orchestrator.txt`, `scripts/lock.py`, `locks/` (10 files)

**Interfaces:**
- Produces:
  - `locks/orchestrator-<platform>.lock` and `locks/bps-<version>-<platform>.lock` for platform in `linux-64`, `linux-aarch64`. The format is micromamba explicit: the first line is `@EXPLICIT`, then one `url#md5` line per package, sorted by name.
  - `python scripts/lock.py [--micromamba PATH]` regenerates all 10 files.

- [ ] **Step 1:** Get micromamba if it is not on PATH. Download the newest `micromamba-*.tar.bz2` from `https://conda.anaconda.org/conda-forge/linux-64/`, then extract `bin/micromamba`. Run `micromamba --version`; expect `2.x`.
- [ ] **Step 2:** Write `envs/orchestrator.txt` with one spec per line: `python=3.12`, `requests`, `shapely>=2`, `pytest`.
- [ ] **Step 3:** Implement `scripts/lock.py`. For each env and platform it runs `micromamba create -n lock --dry-run --json -y --override-channels -c biomass-bps -c conda-forge --platform <p> <specs>`. It takes `actions.LINK` and writes `@EXPLICIT` plus `url#md5` lines. It fails if any entry lacks `url` or `md5`. BPS specs: `python=3.12 bps-l2a_processor=<v> bps-l2b_fh_processor=<v> bps-l2b_fd_processor=<v> bps-l2b_agb_processor=<v>`. Use `MAMBA_ROOT_PREFIX` set to a temp dir.
- [ ] **Step 4:** Run `python scripts/lock.py`. Expect 10 files, each starting with `@EXPLICIT` and about 270 to 290 lines for the BPS envs. Then `grep -c biomass-bps locks/bps-4.4.5-linux-64.lock` should print 4.
- [ ] **Step 5:** Smoke-test one lock: `micromamba create -y -p /tmp/e445 --file locks/bps-4.4.5-linux-64.lock && /tmp/e445/bin/bps_l2a_processor --version`. Expect `bps_l2a_processor, version 4.4.5`. This was measured on 16 Dec 2026: a 4 s create from cache, and 272 packages on aarch64.
- [ ] **Step 6:** Create the dev envs (`orchestrator` and the 4 BPS versions) under `/tmp/envs/` from the linux-64 locks for the following tasks.
- [ ] **Step 7:** Commit with `git add envs scripts locks && git commit -m "Add lockfiles for orchestrator and BPS 4.4.2-4.4.5"`.

### Task 2: Input file

**Files:**
- Create: `bpsrun/__init__.py`, `bpsrun/config.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class InputError(Exception)`: its message is shown to the user as is.
  - `@dataclass(frozen=True) class Config` with fields:
    - `aoi: shapely.geometry.base.BaseGeometry`
    - `bps_version: str`
    - `mission_phase: str` (`"TOMOGRAPHIC"` or `"INTERFEROMETRIC"`)
    - `desired_output: str` (`"FH"`, `"FD"` or `"AGB"`)
    - `token: str` (`field(repr=False)`)
    - `baseline: str` (two digits)
    - `global_coverage: int`
    - `plan_only: bool = False`, `keep_l1c: bool = False`, `max_download_gb: float = 500.0`, `refresh_plan: bool = False`
    - `Config.public_dict() -> dict`: every field except `token`, with `aoi` as WKT.
  - `load_config(path: Path, installed: list[str]) -> tuple[Config, list[str]]` returns the config and the warnings.
  - `write_template(path: Path) -> None` writes a commented example with every key.

- [ ] **Step 1: Write the failing tests** in `tests/test_config.py`. Each test writes a file to `tmp_path` and calls `load_config(p, ["4.4.2","4.4.3","4.4.4","4.4.5"])`.
  - `test_minimal_valid`: the 7 required keys give `cfg.baseline == "02"` (input `2`), `cfg.mission_phase == "INTERFEROMETRIC"` (input `INT`), `cfg.desired_output == "FH"` (input `fh`), `cfg.keep_l1c is False` and `cfg.max_download_gb == 500.0`.
  - `test_windows_file`: bytes `b"\xef\xbb\xbf"` + CRLF lines, the value `"4.4.5"` in double quotes, `key = value` with spaces, and `token=abc==def` all parse. Assert `cfg.token == "abc==def"`.
  - `test_errors_never_contain_token`: for each bad input, `pytest.raises(InputError)` and `"SECRET123" not in str(exc)`. Bad inputs: `bps_version=4.5.0`, `mission_phase=X`, `desired_output=XX`, `global_coverage=0`, `baseline=abc`, missing `aoi`, and `aoi=POINT(1 1)`.
  - `test_version_error_lists_installed`: the message contains `4.4.2, 4.4.3, 4.4.4, 4.4.5`.
  - `test_fd_rules`: FD with `TOM` raises a message containing `INTERFEROMETRIC`. FD with `global_coverage=1` raises a message containing `2 or more`.
  - `test_swapped_latlon`: `POLYGON((-3.4 -148.6, ...))`, with any |lat|>90, raises a message containing `lon lat`.
  - `test_invalid_polygon_repaired`: a bow-tie polygon loads, `cfg.aoi.is_valid`, and a warning mentions `repaired`.
  - `test_unknown_and_iono_keys_warn`: `foo=1` and `iono_correction=true` each give one warning and no error.
  - `test_public_dict_has_no_token`: `"token" not in cfg.public_dict()`.
  - `test_template_roundtrip`: `write_template(p)` writes every key name of `Config` into `p`.
- [ ] **Step 2:** Run `pytest tests/test_config.py -q`. Expect FAIL (module missing).
- [ ] **Step 3: Implement `bpsrun/config.py`.**
  - Read the file with `read_text(encoding="utf-8-sig")` and `splitlines()`. Skip blank lines and lines starting with `#` or `!`. Use `partition("=")`, strip both sides, and strip one pair of matching quotes.
  - Phase aliases: `TOM`/`TOMOGRAPHIC` and `INT`/`INTERFEROMETRIC`.
  - Booleans accept `true/false/yes/no/1/0`.
  - Geometry: `shapely.wkt.loads`, which must give a Polygon or MultiPolygon. Repair invalid shapes with `shapely.make_valid` and keep the result whatever its type, because `aoi_tiles` handles zero area.
  - Every `InputError` names the key and what to do.
- [ ] **Step 4:** Run `pytest tests/test_config.py -q`. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Parse and validate WPS-INPUT.properties"` (bpsrun/ and tests/ only).

### Task 3: Tiles and AGB blocks

**Files:**
- Create: `bpsrun/tiles.py`, `tests/test_tiles.py`

**Interfaces:**
- Produces:
  - `tile_id(lat: int, lon: int) -> str` and `parse_tile_id(t: str) -> tuple[int, int]` (lower-left corner)
  - `tile_box(t: str) -> shapely.Polygon`
  - `aoi_tiles(aoi: BaseGeometry) -> tuple[list[str], list[str]]` returns the sorted tiles and the warnings
  - `block_of(t: str) -> str`: the AGB centre tile
  - `neighbourhood(centre: str, radius: int) -> list[str]`: the same order and rules as BPS `agb_commands._build_neighborhood` (skip |lat|>90, wrap lon)
  - `agb_blocks(tiles: list[str]) -> dict[str, list[str]]` maps each centre to the touched tiles of the AOI

- [ ] **Step 1: Write the failing tests:**

```python
def test_tile_id():
    assert tile_id(-4, -49) == "S04W049" and tile_id(0, 0) == "N00E000"
    assert tile_id(-1, -1) == "S01W001" and tile_id(0, -180) == "N00W180"
    assert parse_tile_id("S04W049") == (-4, -49)

def test_exact_not_bbox():   # L-shape: its bbox touches 4 tiles, the shape only 3
    l = wkt.loads("POLYGON((0.5 0.5,1.5 0.5,1.5 0.9,0.9 0.9,0.9 1.5,0.5 1.5,0.5 0.5))")
    assert aoi_tiles(l)[0] == ["N00E000", "N00E001", "N01E000"]

def test_edge_aligned():
    assert aoi_tiles(wkt.loads("POLYGON((10 0,11 0,11 1,10 1,10 0))"))[0] == ["N00E010"]

def test_zero_area_on_meridian():  # a degenerate AOI on lon=10 gets both neighbours
    assert aoi_tiles(LineString([(10, 0.2), (10, 0.8)]))[0] == ["N00E009", "N00E010"]

def test_antimeridian():
    p = wkt.loads("POLYGON((179.5 0.2,-179.5 0.2,-179.5 0.8,179.5 0.8,179.5 0.2))")
    assert aoi_tiles(p)[0] == ["N00E179", "N00W180"]

def test_outside_dgg():
    tiles, warns = aoi_tiles(wkt.loads("POLYGON((10 75,11 75,11 76,10 76,10 75))"))
    assert tiles == [] and "70" in warns[0]

def test_blocks():
    assert block_of("S04W049") == "S05W050" and block_of("N00E000") == "N01E001"
    assert block_of("N02E002") == "N01E001" and block_of("S01W001") == "S02W002"
    assert agb_blocks(["S04W049", "S04W048"]) == {"S05W050": ["S04W049"], "S05W047": ["S04W048"]}

def test_neighbourhood_matches_bps():
    n = neighbourhood("S05W050", 2)
    assert len(n) == 25 and n[0] == "S07W052" and n[-1] == "S03W048"
    assert "N00W180" in neighbourhood("N01E179", 1)
```

- [ ] **Step 2:** Run `pytest tests/test_tiles.py -q`. Expect FAIL.
- [ ] **Step 3: Implement.**
  - Zero area means buffer by `1e-9`.
  - Antimeridian: if `maxx - minx > 180`, shift lon<0 by +360, then iterate lon cells and wrap them back with `((lon+180)%360)-180`.
  - Keep a cell when `tile_box ∩ aoi` has area > 0.
  - Keep lat in −70..69 (the BPS DGG grid) and warn about the cells dropped.
- [ ] **Step 4:** Run `pytest tests/test_tiles.py -q`. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Tiles, AGB blocks and neighbourhoods"`.

### Task 4: JobOrder templates

**Files:**
- Create: `bpsrun/templates/l2a.xml`, `l2b_fh.xml`, `l2b_fd.xml`, `l2b_agb.xml`, `bpsrun/joborder.py`, `tests/test_joborder.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: the dev envs from Task 1, in tests only.
- Produces:
  - `KINDS = ("L2A", "FH", "FD", "AGB")`
  - `render(kind: str, values: dict[str, str | list[str] | None]) -> str`. A list becomes `<File_Name>…</File_Name>` lines, `None` becomes `""`, and values are XML-escaped. It raises `ValueError` if a `{{…}}` placeholder is left or the XML does not parse.
  - `fd_input_block(path: str | None) -> str`
  - `bps_parse(python: Path, kind: str, xml: str) -> str | None` returns the error text, or `None` when BPS accepts it.
  - `PLACEHOLDERS: dict[str, set[str]]`:
    - L2A: `VERSION CPU_CORES RAM_MB PATH_FNF TYPE_STA1S LIST_OF_STA_FILES PATH_AUX_PP2_2A PREVIOUS_FD_INPUT OUTPUT_DIR BASELINE`
    - FH: `VERSION CPU_CORES RAM_MB TILE_ID LIST_OF_L2A_FILES PATH_AUX_PP2_FH OUTPUT_DIR BASELINE`
    - FD: as FH with `PATH_AUX_PP2_FD`
    - AGB: `VERSION CPU_CORES RAM_MB CENTRAL_TILE_ID PATH_LCM PATH_CAL_AB LIST_OF_L2A_GN_FILES PATH_AUX_PP2_AB OUTPUT_DIR BASELINE`
  - `tests/conftest.py` fixture `envs_root()` returns `Path($BPSRUN_ENVS_ROOT or "/opt/conda/envs")`, or calls `pytest.skip` when `bps-4.4.5/` is not inside. A version's python is `envs_root/f"bps-{v}"/"bin"/"python"`.

- [ ] **Step 1:** Copy the four templates from `docs/old_version_docker` in the design materials: `BIO_L2A_ALL_TEMPLATE.xml` and `BIO_L2B_{FH,FD,AGB}_TEMPLATE.xml`. Make these changes:
  - Replace the hard-coded `Number_of_CPU_Cores` and `Amount_of_RAM` with `{{CPU_CORES}}` and `{{RAM_MB}}`.
  - Rename `{{PATH_AUX_PP2}}` to `{{PATH_AUX_PP2_2A}}`.
  - Add `{{PREVIOUS_FD_INPUT}}` as the last child of L2A `List_of_Inputs`.
  - Keep the processor names `L2A_P`, `L2B_FH_P_withoutFD`, `L2B_FD_P` and `L2B_AGB_P_withoutFD_withoutAGB`.
  - `fd_input_block(path)` returns an `<Input>` with `Input_ID` and `File_Type` both `FP_FD__L2A`, `Alternative_ID` `0001`, and one `File_Name`.
- [ ] **Step 2: Write the failing tests:**
  - `test_render_leaves_nothing`: for each kind, render with every placeholder filled. The result has no `{{` and parses with `xml.etree.ElementTree.fromstring`.
  - `test_missing_value_raises`: leaving out `TILE_ID` raises a `ValueError` naming `TILE_ID`.
  - `test_escaping`: an `OUTPUT_DIR` containing `&` gives `&amp;` in the output.
  - `test_all_versions_accept` (needs `envs_root`; tags written as literals `04.42` to `04.45`): for every version and kind, `bps_parse(python, kind, render(...)) is None`. L2A is checked both with and without `fd_input_block("/p/BIO_FP_FD__L2A_x")`. Use realistic STA names such as `/in/BIO_S1_STA__1S_20170101T060307_20170101T060332_I_G03_M03_C03_T000_F003_05_D4XNNT`, three of them, with `TYPE_STA1S="S1_STA__1S"`.
  - `test_wrong_tag_rejected` (needs `envs_root`): L2A rendered with `VERSION="04.44"` and parsed by 4.4.5 returns text containing `Invalid processor version`. This was measured on 16 Dec 2026.
- [ ] **Step 3:** Run `pytest tests/test_joborder.py -q`. Expect FAIL.
- [ ] **Step 4: Implement `bpsrun/joborder.py`.** `bps_parse` runs `[python, "-I", "-c", SNIPPET, "module:function"]` with the XML on stdin. It uses `PARSERS`:
  - `L2A`: `bps.l2a_processor.core.parsing:parse_l2a_job_order`
  - `FH`: `bps.l2b_fh_processor.core.parsing:parse_l2b_job_order`
  - `FD`: `bps.l2b_fd_processor.core.parsing:parse_l2b_job_order`
  - `AGB`: `bps.l2b_agb_processor.core.parsing:parse_l2b_job_order`

  A non-zero exit gives the last line of stderr.
- [ ] **Step 5:** Run `BPSRUN_ENVS_ROOT=/tmp/envs pytest tests/test_joborder.py -q`. Expect PASS with nothing skipped.
- [ ] **Step 6:** Commit with `git commit -m "JobOrder templates and rendering checked by each BPS parser"`.

### Task 5: Version manifest and build checks

**Files:**
- Create: `bpsrun/versions.py`, `bpsrun/buildcheck.py`, `tests/test_versions.py`

**Interfaces:**
- Consumes: `joborder.render`, `joborder.bps_parse` and `joborder.KINDS`.
- Produces:
  - `tag_for(version: str) -> str`: `"4.4.5" → "04.45"`.
  - `load_manifest(path: Path | None = None) -> dict`. The path defaults to `$BPSRUN_MANIFEST` or `/opt/bps/versions.json`. The shape is `{"versions": {"4.4.5": {"tag": "04.45", "bin": "/opt/conda/envs/bps-4.4.5/bin"}}, "image": {"tag": str, "commit": str, "lock_sha256": str}}`.
  - `PROCESSORS = {"L2A": "bps_l2a_processor", "FH": "bps_l2b_fh_processor", "FD": "bps_l2b_fd_processor", "AGB": "bps_l2b_agb_processor"}`
  - `python -m bpsrun.buildcheck --envs-root DIR --locks DIR --out FILE [--image-tag T] [--commit C]` exits non-zero on the first failed check and prints it.
  - `tests/conftest.py` fixture `manifest()` returns `load_manifest()` or calls `pytest.skip` when the file is missing. In dev, write it once with `--out /tmp/envs/versions.json` and set `BPSRUN_MANIFEST` to that path.

- [ ] **Step 1: Write the failing tests:**
  - `test_tag_rule`: `[tag_for(v) for v in ("4.4.2","4.4.3","4.4.4","4.4.5")] == ["04.42","04.43","04.44","04.45"]`.
  - `test_buildcheck_ok` (needs `envs_root`): run buildcheck on it. It exits 0, and the manifest has 4 versions with the tags above.
  - `test_buildcheck_catches_bad_env`: an envs root holding a `bps-4.4.5` dir whose `bin/bps_l2a_processor` is a script printing `version 4.4.4` makes it exit non-zero with `4.4.5` in the output.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3: Implement.** Envs are found as `<envs-root>/bps-<v>`. For each env:
  - (a) each of the 4 processors' `--version` output ends with `version <v>`;
  - (b) each processor's `bps.<pkg>.core.translate_job_order.EXPECTED_PROCESSOR_VERSION` equals `tag_for(v)`, read with `<env>/bin/python -I -c`;
  - (c) each kind rendered with that tag passes `bps_parse`.

  `lock_sha256` is the sha256 of the sorted lock files' bytes. Write the manifest only after all checks pass.
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Version manifest and build-time checks"`.

### Task 6: MAAP token

**Files:**
- Create: `bpsrun/auth.py`, `tests/fakeserver.py`, `tests/test_auth.py`

**Interfaces:**
- Produces:
  - `class AuthError(Exception)`
  - `class Token`, built as `Token(offline: str, url: str | None = None, clock=time.monotonic)`. The URL defaults to `$BPSRUN_IAM_URL` or the IAM URL above.
    - `.bearer() -> str` returns a valid access token, exchanging when none is held or when fewer than 60 s of `expires_in` remain.
    - `.invalidate() -> None` forces the next `.bearer()` to exchange.
    - `__repr__` never shows either token.
  - `tests/fakeserver.py`: `serve(routes: dict[tuple[str, str], Callable[[BaseHTTPRequestHandler], None]]) -> ContextManager[str]` yields the base URL of a `ThreadingHTTPServer` on `127.0.0.1:0`. Tasks 7, 9 and 11 reuse it.

- [ ] **Step 1: Write the failing tests** against a fake IAM:
  - `test_exchange_posts_form`: the server sees `grant_type=refresh_token`, `client_id=offline-token`, `scope=offline_access openid` and the refresh token. `bearer()` returns `"A1"`.
  - `test_refresh_before_expiry`: `expires_in=100` with a fake clock. At t=30 the token is reused; at t=50 a new exchange happens.
  - `test_invalid_token_message`: a 400 with `invalid_grant` raises `AuthError` whose text says the token is invalid or expired, links `https://portal.maap.eo.esa.int`, and does not contain the offline token.
  - `test_network_error_message`: a connection refused gives `AuthError` mentioning that MAAP IAM could not be reached.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement with `requests.post(..., timeout=30)` and 3 retries on 5xx and connection errors. Put `CLIENT_SECRET` in as a constant with a comment citing ESA's page "Using the long lasting token to access and download data" (portal.maap.eo.esa.int knowledge base).
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "MAAP offline token exchange and refresh"`.

### Task 7: Catalogue

**Files:**
- Create: `bpsrun/catalogue.py`, `tests/test_catalogue.py`, `tests/fixtures/stac/*.json`

**Interfaces:**
- Consumes: `tiles.tile_box`.
- Produces:
  - `class CatalogueError(Exception)`
  - `Product = dict` with keys `id`, `href`, `size` (int or None, from asset `file:size`), `collection` and `start` (ISO string from `start_datetime`, else `datetime`).
  - `search(collection: str, cql: str, bbox: tuple[float,float,float,float] | None = None, url: str | None = None) -> list[dict]` returns STAC item dicts. It sends GET `<url>/search` with `collections`, `filter`, `filter-lang=cql2-text`, `limit=100` and `bbox`. It follows every `rel=next` link and retries 429, 5xx and connection errors 5 times with backoff 2^n s (`BACKOFF` is a module constant, set to 0 in tests). After that it raises `CatalogueError`. The URL defaults to `$BPSRUN_STAC_URL` or the catalogue.
  - `id_tail(product_id: str) -> dict`, with keys `track`, `frame`, `baseline` and `gen`. It uses the regex `_T(\d{3}|___)_F(\d{3}|___)_(\d\d|__)_([0-9A-Z]{6})$`. `gen` is the int of the base-36 suffix, which counts seconds since 2000-01-01.
  - `latest(items: list[dict]) -> list[dict]` keeps, per `id.rsplit("_", 1)[0]`, the item with the highest `gen`.
  - `find_stacks(search_tiles: list[str], phase: str, coverage: int, baseline: str, search=search) -> tuple[dict[str, dict], list[dict]]`. It returns `stacks[stack_id] = {"swath": "S1", "products": [Product], "footprint_wkt": str}` and `skipped = [{"stack_id", "reason"}]`. It runs one search per tile and swath (`S1`, `S2`, `S3`), then a re-query per new `eofeos:stack_id` without bbox. Then it applies `latest`, groups, takes the footprint as the union of item geometries, and skips stacks with fewer than 2 or more than 8 products.
  - `membership(stacks: dict, tiles: list[str]) -> dict[str, list[str]]` maps each tile to its stack ids, kept when the intersection area is greater than 0.
  - `select_aux(product_type: str, baseline: str, acq_times: list[datetime], search=search) -> Product`. It searches `BiomassAux` with `product:type='<t>'`. It filters to `id_tail(id)["baseline"] == baseline`, otherwise raising `CatalogueError` that lists the baselines available. Next it prefers items whose `start_datetime`..`end_datetime` covers all acquisition times, then takes the highest `gen`.
  - `previous_fd(stack: dict, phase: str, coverage: int, search=search) -> Product | None`. It searches `BiomassLevel2a` with `product:type='FP_FD__L2A' and eofeos:mission_phase='<phase>' and eofeos:global_coverage_id='<coverage-1>'` and the bbox of the stack footprint. It keeps items whose `track` and `frame` equal the stack's (from its first product id) and whose geometry overlaps the footprint, then takes the highest `gen`.

- [ ] **Step 1:** Write the fixtures. Build them by hand in the shape of STAC items, with `id`, `geometry`, `properties` (`product:type`, `eofeos:stack_id`, `eofeos:mission_phase`, `eofeos:global_coverage_id`, `version`, `start_datetime`, `end_datetime`) and `assets.product.href` / `file:size`. Include:
  - two pages linked by `next`;
  - a stack crossing two tiles;
  - a duplicate acquisition with two `gen` suffixes;
  - a 1-product stack;
  - AUX items with baselines 01 and 02;
  - L2A FD items with matching and non-matching track and frame.

  Task 16 replaces these with recorded real responses.
- [ ] **Step 2: Write the failing tests:**
  - `test_paging_follows_next`: a fake server returns 2 pages, giving 2 pages' items with no duplicates.
  - `test_retry_then_fail`: 503 then 200 succeeds. Six 503s raise `CatalogueError`.
  - `test_latest`: of two ids differing only in the last 6 chars, the higher base-36 one is kept.
  - `test_stack_crossing_tiles_complete`: a search on one tile returns 2 of 3 products, and the stack_id re-query returns all 3.
  - `test_small_stack_skipped`: the reason contains `2 to 8`.
  - `test_membership_area`: a stack touching a tile only along an edge is not a member.
  - `test_aux_baseline_required`: baseline `03` raises with `01, 02` in the message. Baseline `02` returns the newest `gen` among the covering items.
  - `test_previous_fd_match`: the same track and frame are chosen, and a different frame is ignored.
- [ ] **Step 3:** Run the tests. Expect FAIL.
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** Run the tests. Expect PASS.
- [ ] **Step 6:** Commit with `git commit -m "Catalogue search, stacks, membership, AUX and previous FD"`.

### Task 8: Plan

**Files:**
- Create: `bpsrun/plan.py`, `tests/test_plan.py`

**Interfaces:**
- Consumes: `Config`, `tiles.*` and `catalogue.*`.
- Produces:
  - `class PlanError(Exception)`
  - `inputs_hash(cfg: Config) -> str`: sha256 over `aoi` WKT, `mission_phase`, `desired_output`, `baseline` and `global_coverage`. The version is not included, so one plan serves every version.
  - `build_plan(cfg: Config, search=catalogue.search) -> dict` with keys:
    - `schema` = 1
    - `inputs_hash`
    - `inputs` (`cfg.public_dict()`)
    - `aoi_tiles`
    - `targets`: a list of `{"id", "kind": "tile"|"block", "tiles", "aoi_tiles", "stacks"}`
    - `stacks`: `{id: {"swath", "products", "footprint_wkt", "prev_fd"}}`
    - `aux`: `{product_type: Product}`
    - `skipped_stacks`, `warnings` and `download_gb`
  - `load_or_build(cfg: Config, out_dir: Path, search=...) -> tuple[dict, bool]` returns the plan and whether it was reused. It reuses `out_dir/plan.json` when `inputs_hash` matches and `refresh_plan` is false; otherwise it writes a new one atomically (tmp file, then rename).
  - `remaining_gb(plan, in_dir: Path, out_dir: Path, version: str) -> float` counts only stacks with neither an L2A `.complete` marker for the version nor a complete download. Unknown sizes count 0.5 GB per product.
  - `check_limits(plan, cfg, in_dir: Path, out_dir: Path) -> None` raises `PlanError` when `remaining_gb > max_download_gb`, or when free space on `in_dir` is less than the need. Need is `2 × largest stack + AUX + 5 GB` with `keep_l1c=false`, and `remaining + largest stack` otherwise.
  - `format_plan(plan) -> str` prints tiles, stacks per target, products, GB to download, the disk need from `check_limits`, the RAM reference for the output (L2A 30 GB, AGB 64 GB), stacks without a previous FD, skipped stacks and warnings.

- [ ] **Step 1: Write the failing tests** with a fake `search` built on Task 7 fixtures:
  - `test_fh_targets_are_aoi_tiles`
  - `test_agb_targets_are_blocks`: the target id is the block centre, `tiles` has 9 entries, `aoi_tiles` lists only the touched ones, and stacks come from the 25-tile search area.
  - `test_aux_types`: FH gets `AUX_PP2_2A` and `AUX_PP2_FH`, FD gets `_FD`, and AGB gets `_AB`.
  - `test_fd_previous`: each stack has `prev_fd` or None. If all are None, `PlanError` mentions `coverage`.
  - `test_no_tiles` and `test_no_stacks`: both raise `PlanError` with a plain message. This is Review Focus 1.
  - `test_reuse_and_refresh`: the second call is reused, a changed `desired_output` gives a new plan, and `refresh_plan=True` gives a new plan.
  - `test_limits`: `max_download_gb=0.1` raises a message containing `max_download_gb`. Monkeypatch `shutil.disk_usage` to make free space too small, and the message contains `GB free`.
  - `test_plan_has_no_token`: `"SECRET123" not in json.dumps(plan)`.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement. Search tiles are the AOI tiles for FH and FD, and the union of `neighbourhood(c, 2)` over blocks for AGB. A target's stacks are the union of `membership` over its tiles: the tile itself for FH and FD, and the 25 tiles for AGB.
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Plan: targets, stacks, AUX, previous FD, limits"`.

### Task 9: Downloads

**Files:**
- Create: `bpsrun/download.py`, `tests/test_download.py`

**Interfaces:**
- Consumes: `auth.Token` and `catalogue.Product`.
- Produces:
  - `class DownloadError(Exception)`
  - `done_dir(dest: Path, product_id: str) -> Path | None` returns `dest/product_id` if `dest/product_id.complete` exists.
  - `fetch(p: Product, dest: Path, token: Token) -> Path`:
    1. If `done_dir` already gives a path, return it.
    2. Otherwise stream to `dest/<id>.zip.part`. Use a `Bearer` header, call `token.invalidate()` and retry once on 401, and refuse `Content-Type: text/html`.
    3. Check the size against `p["size"]` when given, then run `zipfile.ZipFile.testzip`.
    4. Extract into `dest/<id>.tmp/`. If the zip holds exactly one top-level folder, use that folder; otherwise use the whole tmp folder. Rename it to `dest/<id>`, write `dest/<id>.complete` and delete the zip.
    5. Make up to 5 attempts with backoff `BACKOFF*2^n`.
  - `remove(dest: Path, product_id: str) -> None` deletes the folder and the marker.
  - `cleanup_partial(dest: Path) -> None` removes `*.part`, `*.tmp/`, and folders without a `.complete` marker.

- [ ] **Step 1: Write the failing tests** against `fakeserver`:
  - `test_ok_and_cached`: the second call makes no request.
  - `test_401_refresh`: 401, then the request succeeds after `invalidate`.
  - `test_html_200_rejected`: a 200 `text/html` login page raises `DownloadError` mentioning `login page`.
  - `test_truncated`: a size mismatch is retried, then raises, and leaves no `.part`.
  - `test_zip_layouts`: (a) one top-level folder named `other/` gives `dest/<id>/file`; (b) files at the root give `dest/<id>/file`; (c) an entry `../evil` writes nothing outside `dest`. This is Review Focus 4.
  - `test_cleanup_partial`: a stale `.part`, `.tmp` and unmarked folder are removed, and marked ones are kept.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement with `requests.get(stream=True, timeout=(30, 300))` and 8 MiB chunks. `ZipFile.extractall` on Python 3.12 strips `..` and absolute paths; the test proves it.
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Downloads with token refresh, integrity checks, safe extraction"`.

### Task 10: Preflight

**Files:**
- Create: `bpsrun/preflight.py`, `tests/test_preflight.py`

**Interfaces:**
- Produces:
  - `class PreflightError(Exception)`
  - `find_resources(kind: str, roots: list[Path]) -> dict[str, Path]` returns the first root holding `FNF/`, plus `LCM/` and `CAL_AB/` for AGB. Otherwise it raises, naming the missing folder and the expected layout.
  - `memory_gb(root: Path = Path("/")) -> float` reads `<root>/sys/fs/cgroup/memory.max` (v2, `max` means unlimited), then `<root>/sys/fs/cgroup/memory/memory.limit_in_bytes` (v1), then `<root>/proc/meminfo` MemTotal. It takes the smallest that is set.
  - `cpus(root: Path = Path("/")) -> int` returns `min(len(os.sched_getaffinity(0)), ceil(quota/period) from cpu.max)`.
  - `check_memory(kind: str, gb: float) -> list[str]` raises below 20 and warns below 30 for FH or FD, and below 64 for AGB. The message says how to raise Docker's memory on Mac and Windows.
  - `check_writable(*dirs: Path) -> None` creates the dirs and writes and deletes a probe file. On `PermissionError` it raises a message containing `--user "$(id -u):$(id -g)"`.

- [ ] **Step 1: Write the failing tests** using a fake root under `tmp_path`:
  - `test_resources_fallback_and_missing`
  - `test_memory_v2`: `memory.max` = `17179869184` gives 16.0.
  - `test_memory_unlimited_uses_meminfo`
  - `test_memory_thresholds`: 16 raises, 24 FH warns, 40 AGB warns, 40 FH is silent.
  - `test_cpus_quota`: `cpu.max` = `400000 100000` gives at most 4.
  - `test_not_writable`: a `chmod 0o500` dir raises with `--user`. Skip when running as root. This is Review Focus 5.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Preflight: resources, memory, CPU, writable dirs"`.

### Task 11: Runner

**Files:**
- Create: `bpsrun/runner.py`, `tests/stub_bps.py`, `tests/test_runner.py`

**Interfaces:**
- Consumes: plan dict (Task 8), `download.*`, `joborder.render` / `fd_input_block`, `versions.PROCESSORS` and `auth.Token`.
- Produces:
  - `@dataclass class Context` with fields:
    - `cfg: Config`, `plan: dict`
    - `in_dir: Path`, `out_dir: Path`, `resources: dict[str, Path]`
    - `bin_dir: Path`, `tag: str`
    - `cpu: int`, `ram_mb: int`
    - `token: Token`, `log: logging.Logger`
    - `work_root: Path = Path("/tmp/bpswork")`
  - `ver_dir(ctx) -> Path` = `out_dir / f"v{cfg.bps_version}"`
  - `run_processor(exe: Path, joborder: Path, work: Path, log_path: Path) -> int` runs `[exe, "--working-dir", work, joborder]`, sends stdout and stderr to `log_path`, and returns the exit code. It kills the child on `KeyboardInterrupt`.
  - `l2a(ctx, stack_id) -> dict` returns the marker `{"status": "done"|"no_data"|"failed", "products": {"FP_FH__L2A": path, "FP_GN__L2A": path, "FP_FD__L2A": path}, "message": str}`.
    - Output goes to `ver_dir/L2A/<stack_id>/`; JobOrders to `ver_dir/joborders/L2A_<stack_id>.xml`; logs to `ver_dir/logs/L2A_<stack_id>.log`.
    - An output dir without `.complete` is emptied before the run.
    - `.complete` (JSON) is written only for done and no_data.
  - `l2b(ctx, target, l2a_results: dict[str, dict]) -> dict` returns `{"id", "kind", "status": "done"|"no_data"|"failed", "products": [path], "stacks": [...], "message"}`.
    - Output goes to `ver_dir/L2B_<FH|FD|AGB>/<target id>/`.
    - The target fails if any member stack failed. It is no_data if no member has the needed product: FH → `FP_FH__L2A`, FD → `FP_FD__L2A`, AGB → `FP_GN__L2A`.
    - For AGB, each product is tagged with its tile, parsed from `_T([NS]\d\d[EW]\d{3})_` in the name, and flagged `in_aoi`.
  - `run_all(ctx) -> dict` returns the report.
    1. Download AUX into `in_dir/AUX/`. Each stack's `prev_fd` goes into `in_dir/L2A_PREV/` with the stack; L1C goes into `in_dir/L1C/<stack_id>/`.
    2. First-stack gate: the first stack in sorted order is downloaded and L2A'd first. If it fails, raise `RunError("BPS <v> could not process the first stack …")`.
    3. Then, for each remaining stack, download the next stack in a `ThreadPoolExecutor(max_workers=1)` while the current one runs L2A.
    4. Delete L1C after done or no_data unless `keep_l1c`.
    5. Run L2B for each target, then write `out_dir/run_report.json` with keys `bps_version`, `tag`, `image` (manifest `image`), `inputs` (`cfg.public_dict()`), `aux` (ids), `stacks` (status per stack), `targets` (the `l2b` results), `timings` and `exit_code`.
  - `exit_code(report) -> int` follows the Global Constraints.
  - `explain(code: int, ram_mb: int, log_path: Path) -> str`: 137 → "BPS ran out of memory (limit X GB, needs about Y GB); raise Docker's memory". 128 → "BPS reported a failure", plus the log path and its last 5 lines containing `ERROR`.
  - `class RunError(Exception)`
  - `tests/stub_bps.py KIND [--working-dir D] JOBORDER`, run with a BPS env python:
    - It parses with the real BPS parser for KIND and exits 128 on error.
    - It writes products named like BPS into the JobOrder's `File_Dir`: L2A writes `BIO_FP_FH__L2A_…`, `BIO_FP_GN__L2A_…` and, for INT, `BIO_FP_FD__L2A_…`. FH and FD write `BIO_FP_FH__L2B_I_G01_T<tile>_B001_<bl>_D00001`. AGB writes one per tile of the 3×3 block.
    - It reads env `STUB_FAIL` (exit 128 if the JobOrder contains it), `STUB_NO_OUTPUT=1` (exit 0, no outputs), `STUB_EXIT` (exit with that code) and `STUB_COUNT` (a file it appends one line to per call).
  - Fixture `stub_bin(tmp_path, manifest)` makes a `bin/` with the 4 processor names as shell wrappers: `exec <bps env python> tests/stub_bps.py <KIND> "$@"`.

- [ ] **Step 1: Write the failing tests.** Each builds a plan from the fixtures and serves the products as zips from `fakeserver`.
  - `test_fh_end_to_end` (needs `manifest`): every target is done, the JobOrders hold tag `04.45`, the L1C is deleted, and the exit code is 0.
  - `test_rerun_skips_done`: on a second `run_all`, no processor runs and no download happens. Count them with a counter file written by the stub.
  - `test_resume_after_kill`: plant a `.part` and an L2A output dir without `.complete`. The rerun cleans and redoes them, and the result is done. This is Review Focus 3.
  - `test_failed_stack_fails_its_tiles_only`: `STUB_FAIL=<second stack product name>` fails only the tiles that include it, and the exit code is 2.
  - `test_gate_stops_run`: `STUB_FAIL` on the first stack raises `RunError`, and no other stack is downloaded.
  - `test_no_output_is_no_data`: `STUB_NO_OUTPUT=1` makes targets no_data, and the exit code is 0.
  - `test_oom_message`: `STUB_EXIT=137` gives a message with `out of memory`.
  - `test_agb_block_products`: there are 9 products, and `in_aoi` is true only for the touched tiles.
  - `test_fd_previous_in_joborder`: the L2A JobOrder for a stack with `prev_fd` contains `FP_FD__L2A`.
  - `test_versions_never_mix`: running 4.4.2 and then 4.4.5 on the same workDir gives `outDir/v4.4.2` and `outDir/v4.4.5`. Both are complete. With `keep_l1c=false` the second run downloads every stack again; with `keep_l1c=true` it downloads nothing.
  - `test_no_token_in_outputs`: after a run, `"SECRET123"` appears in no file under `out_dir`.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement. Running one heavy processor at a time is enforced by the sequential loop; the prefetch thread only downloads. Find L2A outputs by globbing `BIO_FP_{FH,GN,FD}__L2A_*` in the output dir.
- [ ] **Step 4:** Run the tests. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "Runner: L2A per stack, L2B per tile or block, markers, report"`.

### Task 12: Command line

**Files:**
- Create: `bpsrun/__main__.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: every module above.
- Produces: `main(argv: list[str] | None = None) -> int`, invoked as `python -m bpsrun [run|versions|plan|check]` (no argument means `run`). Paths come from env with defaults:
  - `WORK_DIR=/home/worker/workDir`
  - `IN_DIR=$WORK_DIR/inDir`, `OUT_DIR=$WORK_DIR/outDir`, `WPS_PROPS=$WORK_DIR/WPS-INPUT.properties`
  - `RESOURCES_DIR=/home/worker/resources`

  Flow:
  1. `versions` prints a table of version, tag and env, then exits 0.
  2. If the properties file is missing, write the template, explain, and exit 1.
  3. `load_config`.
  4. Manifest lookup (the version is present, its `bin` exists, and its tag equals `tag_for(version)`), then `check_writable`, `find_resources`, `memory_gb` / `check_memory`, `cpus`, and `Token.bearer()`. `check` exits 0 here.
  5. Load or build the plan, print it, then `check_limits`. `plan` (or `plan_only`) exits 0 here.
  6. `cleanup_partial`, `run_all`, a printed table of each target's status and products, then `exit_code`.

  Logging goes to stdout and appends to `outDir/run.log`, with a `----- run <UTC time> -----` header. Every known error class prints its message alone; an unexpected exception prints "Unexpected error, see run.log" and logs the traceback. SIGTERM raises `KeyboardInterrupt`, which prints "Stopped. Rerun the same command to continue." and exits 130.

- [ ] **Step 1: Write the failing tests** (in-process `main`, env pointed at `tmp_path`, catalogue and IAM monkeypatched or fake):
  - `test_missing_props_writes_template`: exit code 1, and the file exists.
  - `test_versions`: lists the 4 versions.
  - `test_bad_input_exit1_fast`: a wrong version exits 1, and no network is touched; the fake search counts zero calls.
  - `test_check_stops_after_preflight`
  - `test_plan_only_no_download`
  - `test_full_run_exit0` (needs `manifest`)
  - `test_sigterm`: send SIGTERM to self during the stub's run, expect exit 130 and no `.part` left.
- [ ] **Step 2:** Run the tests. Expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the whole suite with `pytest -q tests`. Expect PASS.
- [ ] **Step 5:** Commit with `git commit -m "CLI: run, versions, plan, check"`.

### Task 13: Docker image

**Files:**
- Create: `Dockerfile`, `.dockerignore`

**Interfaces:**
- Consumes: `locks/`, `bpsrun/` and `bpsrun.buildcheck`.
- Produces: an image where `docker run IMAGE versions` lists 4 versions, and `/opt/bps/versions.json` exists.

- [ ] **Step 1: Write the Dockerfile.**
  - `FROM debian:bookworm-slim` (pin by digest), with `ARG TARGETARCH IMAGE_TAG=dev COMMIT=unknown`.
  - `apt-get install --no-install-recommends ca-certificates tini`.
  - `COPY --from=mambaorg/micromamba:<newest 2.x, pinned by digest> /bin/micromamba /usr/local/bin/`.
  - `COPY locks /opt/bps/locks`.
  - One `RUN` maps `amd64→linux-64` and `arm64→linux-aarch64`, then runs `micromamba create -y -p /opt/conda/envs/<env> --file /opt/bps/locks/<env>-<platform>.lock` for `orchestrator` and the 4 BPS envs, then `micromamba clean -a -y`, all in that one RUN.
  - `COPY bpsrun /opt/bps/bpsrun`.
  - `RUN PYTHONDONTWRITEBYTECODE=1 /opt/conda/envs/orchestrator/bin/python -m bpsrun.buildcheck --envs-root /opt/conda/envs --locks /opt/bps/locks --out /opt/bps/versions.json --image-tag $IMAGE_TAG --commit $COMMIT`.
  - `useradd -u 1000 -m worker`, and create `/home/worker/workDir` and `/home/worker/resources`.
  - `ENV` the paths and the Global Constraints env vars, plus `PYTHONPATH=/opt/bps`.
  - `LABEL` `org.opencontainers.image.source=https://github.com/joseph2207/bps-multi-versions`, `bps.versions="4.4.2,4.4.3,4.4.4,4.4.5"`, a created date and a revision.
  - `USER worker`, `WORKDIR /home/worker/workDir`, `ENTRYPOINT ["tini","-g","--","/opt/conda/envs/orchestrator/bin/python","-m","bpsrun"]`.
- [ ] **Step 2:** Write `.dockerignore` as `*` followed by `!locks/` and `!bpsrun/`. Tests reach the image only through a bind mount.
- [ ] **Step 3:** Build with `docker buildx build --platform linux/amd64 -t bpsmv:dev --load .`. Expect success.
  - If no daemon is running in this environment, start `dockerd` first.
  - If Docker Hub is unreachable from here, rely on Task 14's CI run and say so.
- [ ] **Step 4:** Verify:
  - `docker run --rm bpsmv:dev versions` prints 4 rows with tags 04.42 to 04.45.
  - `docker image inspect` shows a size of about 3 GB. The envs layer should be about 2.5 GB, per the 16 Dec measurement; if it is much larger, hardlinks were lost.
  - `mkdir -m 777 t && docker run --rm --user 4321:4321 -v $PWD/t:/home/worker/workDir bpsmv:dev` writes the template and exits 1.
  - `docker run --rm --entrypoint /opt/conda/envs/orchestrator/bin/python -e BPSRUN_MANIFEST=/opt/bps/versions.json -v $PWD/tests:/opt/bps/tests bpsmv:dev -m pytest -q /opt/bps/tests` passes with nothing skipped.
- [ ] **Step 5:** Commit with `git commit -m "Dockerfile: four BPS versions in one layer, non-root, tini"`.

### Task 14: CI and publishing

**Files:**
- Create: `.github/workflows/image.yml`

**Interfaces:**
- Produces:
  - On every push and pull request: an amd64 build plus the full test suite inside the image, as in Task 13 Step 4.
  - On a pushed tag matching `20[0-9][0-9].[0-9][0-9].*`: a multi-arch build (`linux/amd64,linux/arm64`, QEMU) pushed to `ghcr.io/joseph2207/bps-multiversion:<tag>` and `:latest`, with `IMAGE_TAG` and `COMMIT` build args.

- [ ] **Step 1:** Write the workflow. It uses `docker/setup-qemu-action`, `docker/setup-buildx-action`, `docker/login-action` (registry `ghcr.io`, `GITHUB_TOKEN`) and `docker/build-push-action`, all pinned to major versions. Grant `permissions: contents: read, packages: write`, and cache with `type=gha`.
- [ ] **Step 2:** Push the branch and check that the run is green.
- [ ] **Step 3:** Commit with `git commit -m "CI: build, test, publish to GHCR"`.
- [ ] **Step 4 (Joseph, once):** after the first tagged push, set the GHCR package to Public under GitHub → Packages → bps-multiversion → Package settings. New packages start private.

### Task 15: README

**Files:**
- Create: `README.md`

- [ ] **Step 1:** Write the README for a non-expert. Cover:
  - what it does;
  - one-time setup: Docker, memory (Mac: Settings → Resources; Windows: `.wslconfig`), and pulling the image;
  - the two folders, `my-run/` and `bps-resources/`;
  - the input keys table, copied from the spec;
  - the run command for Mac, Windows and Linux (with `--user`);
  - the `versions`, `plan` and `check` commands;
  - outputs and `run_report.json` statuses;
  - exit codes and the common errors with their fixes;
  - disk tips (WSL filesystem on Windows);
  - a "For maintainers" section: regenerate locks, add a version, release tag, GHCR visibility.
- [ ] **Step 2:** Check that every command in the README was run in Task 13 or Task 12 tests.
- [ ] **Step 3:** Commit with `git commit -m "README"`.

### Task 16: Release validation with MAAP access (manual, Joseph's machine or a 64 GB VM)

This task closes the spec's open items. It cannot run in CI.

- [ ] **Step 1:** Record real catalogue responses, then replace the hand-written fixtures and rerun Task 7 tests:
  - one L1C tile search, with paging, per swath;
  - one stack_id re-query;
  - one AUX search per type;
  - one `BiomassLevel2a` FD search.

  Fix the property names if they differ, especially in `BiomassLevel2a`.
- [ ] **Step 2:** Run `plan` on a real polygon. Compare its tiles, stacks and GB with a manual catalogue query.
- [ ] **Step 3:** Do one real FH run (1 tile, INT, 32 GB or more) on amd64, then on arm64, and compare the outputs. Record peak memory with `docker stats`.
- [ ] **Step 4:** Do one real FD run (coverage 2 or more) and one AGB block (64 GB). This confirms that each 4.4.x reads ESA's previous-coverage FD and the catalogue's L1C.
- [ ] **Step 5:** Update the preflight thresholds and README memory figures from the measurements. Then tag the first release `YYYY.MM.1`.
