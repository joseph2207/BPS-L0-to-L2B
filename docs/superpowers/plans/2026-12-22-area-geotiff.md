# The area as GeoTIFF (`tiff_only`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `tiff_only=true` with `desired_output` L1A, L1B or L1C delivers GeoTIFF files with exactly the area's borders,
made of unchanged BPS samples from the newest products that cover the area. BPS runs only when ESA's archive does not
have what is needed.

**Architecture:** `tiffplan.py` searches ESA's products, narrows their footprints, chooses what to use level by level, and
freezes the choice in `plan.json` in the shape that today's `run_l1` and `run_l1c` already read. `tiffrun.py` downloads
ESA's products or calls one of those two runs, and then runs `geotiff.py` with the chosen BPS version's python, which
joins the products on the area's grid through BPS's own latitude and longitude tables.

**Tech Stack:** Python 3.12, shapely 2 and requests (orchestrator env); GDAL 3.10, netCDF4 and numpy from each BPS env;
pytest; GitHub Actions. Nothing new is installed: no lock or Dockerfile change.

**Spec:** `docs/superpowers/specs/2026-12-22-area-geotiff-design.md` (section numbers below are the spec's).

## Global Constraints

- "The values are the ones BPS wrote: no filter, no calibration, no averaging." Nearest neighbour everywhere, also in
  the overviews. No-data is -9999.
- Levels, in this order: L1A: ESA's L1A, L0. L1B: ESA's L1B, L0 (never L1A). L1C: ESA's L1C, stacks from ESA's L1A,
  stacks from L0. `force_l0=true`: L0 only.
- Numbers: the area is covered from 99.9%; a product is used when it adds 0.1% of the area; a second direction, or a
  lower level, must add more than 1%. Footprints are narrowed by 3 km per side (L1A, L1B, L1A in stacks) and 6 km (ESA's
  L1C); L0 by 18 km on the far side and 5 km on the near side. A stack has 3 to 7 dates that overlap one of them by 0.7:
  the one that most others overlap, the newest of equals.
  Pixels are at most 6 m (L1A, L1C) or 18 m (L1B). Where L1C products join, their outermost 8 samples
  and 16 lines go below.
- A stack never mixes baselines or BPS versions. Every tie breaks the same way every time.
- Without `tiff_only` nothing changes, except the catalogue time-out (60 to 20 seconds). Existing tests stay as they
  are, except the exact input messages named in Task 1.
- `bpsrun/geotiff.py` and `tests/tiffcheck.py` run with `-I` in a BPS env: they import only the standard library, GDAL,
  netCDF4 and numpy, never `bpsrun`.
- The MAAP token never appears in any log, message, plan, report, TIFF tag or output.
- Exit codes from `runner.exit_code`: 0, 2 (some failed), 1 (nothing delivered). Messages are short, plain sentences.
- Style of the neighbouring modules: up to 120 columns, a one-line docstring per function that needs one, no new option
  besides `tiff_only`, no helper with a single trivial use.
- Tests, from the repository root: `BPSRUN_MANIFEST=/tmp/envs/versions.json BPSRUN_ENVS_ROOT=/tmp/envs
  /tmp/envs/orchestrator/bin/python -m pytest -q <files>`. The whole suite is run once per task, at the end, one process
  per test file and four at a time.
- Commits by path, with the attribution lines that the controller gives:
  `git add -- <paths> && git commit -m "<subject>" -m "<attribution>" -- <paths>`.

## Review Focus

1. An area of about one pixel: the file has the area's borders and its value. (GDAL leaves an output of a single pixel
   empty, found while writing this plan.) Test: Task 2, `check_small_areas`.
2. An area of several parts, and one that the repair of a crossed polygon turned into surfaces and lines: one file with
   the borders of the whole, empty between the parts, and the share counts the parts only. Tests: Task 2,
   `check_free_form`; Task 1, `test_tiff_only_keeps_the_surfaces_of_a_repaired_area`.
3. A saved plan whose ESA product is no longer in the archive: the job stops with exit code 1, names the product and says
   that `refresh_plan=true` searches again. Test: Task 5, `test_a_product_that_cannot_be_downloaded_stops_the_run`.
4. The TIFF step is killed, or the disk fills, after hours of BPS: no half-written file stays, and the BPS products are
   delivered. Test: Task 5, `test_bps_products_are_delivered_when_the_tiff_step_fails`.
5. A second run over the same folder, after a stopped one or with another BPS version: left-over `.part` files never
   become a result, and an earlier run's TIFFs are neither overwritten nor delivered as this run's. Test: Task 5,
   `test_a_second_run_over_the_same_folder`.

## Calls in this plan (for Joseph to check)

1. An area more than 180 degrees wide is taken as one that crosses the 180th meridian, and is refused with `tiff_only`.
2. When ESA made the products, `run_report.json` has `bps_version: null`, so that nobody reads it as the maker.
3. `keep_l1c=true` also keeps ESA's L1A, L1B and L1C downloads of a `tiff_only` run (`inDir/ESA`). By default they are
   deleted once the files are made.
4. In a run with BPS, `run_report.json` lists the BPS products under `made`, with the inputs of each, because only the
   TIFFs are results.

## Files

- Create: `bpsrun/geotiff.py`, `bpsrun/tiffplan.py`, `bpsrun/tiffrun.py`, `tests/tiffcheck.py`, `tests/test_geotiff.py`,
  `tests/test_tiffplan.py`, `tests/test_tiffrun.py`, `tests/fixtures/tiff/{scs,dgm}_{lut.nc,annot.xml.gz}` (crops of real
  tables, from the `tiff-only` branch), `tests/fixtures/stac/areas.json` (ESA's catalogue records of 22 Dec 2026 over
  three areas).
- Modify: `config.py`, `plan.py`, `catalogue.py`, `l0plan.py`, `l1cplan.py`, `l1run.py`, `l1crun.py`, `runner.py`,
  `__main__.py` and `intellect.py` in `bpsrun/`, `tests/catitems.py`, `tests/conftest.py`, the tests of those modules,
  `README.md`, `intellect/workflow.sh` (a comment), `.github/workflows/image.yml`.

Tasks 2 and 3 start from trial code that was checked on 25 real products, on ESA's live catalogue and against deliberate
breakages. The controller hands it to the implementer, who makes it final.

---

### Task 1: The input, and what the existing modules must allow

**Files:**
- Modify: `bpsrun/config.py`, `bpsrun/plan.py`, `bpsrun/catalogue.py`, `bpsrun/l0plan.py`, `bpsrun/l1cplan.py`,
  `bpsrun/l1run.py`, `bpsrun/l1crun.py`, `bpsrun/runner.py`, `tests/catitems.py`
- Test: the test files of those modules

**Interfaces (produced):**
- `Config.tiff_only: bool = False` (last field) and the property `Config.date_limits -> tuple[int, int]`: `(3, 7)` with
  `tiff_only`, else `(MIN_DATES, MAX_DATES)`. `config.OUTPUTS == ("L1A", "L1B", "L1", "L1C", "FH", "FD", "AGB")`,
  `config.TIFF_OUTPUTS == ("L1A", "L1B", "L1C")`. `MIN_DATES, MAX_DATES = 2, 8` move from `l1cplan` to `config`
  (`l1cplan` imports them, so its importers stay as they are).
- `plan.inputs_hash(cfg)`: as today, with `True` appended to the hashed list only when `cfg.tiff_only`.
- `catalogue.parse_id(pid, drift=False)`: with `drift=True` it also reads ids with `_CDR_`, as `cycle` 0. Without it
  they stay unrecognised. `catalogue._get` waits 20 seconds.
- `l0plan.find_passes(aoi, phase, coverage, baseline, search=…, tiff=False)`: with `tiff=True` the complete-cycle rule
  is skipped, and a cycle without AUX_TEC is left out with the reason `no AUX_TEC`. Every entry gains `direction`
  (`sat:orbit_state`, else `"unknown"`) and `acquisition` (`eopf:datatake_id`, else `<pass id>_<cycle>`).
- `l0plan.l1_estimates(passes) -> dict`: the `estimates` of `build_l1_plan`, from entries that have `est_runs`.
  `l0plan.aux_candidates(types, search) -> dict[str, list]`: PlanError `No <types> found in the catalogue.` as today.
  `l0plan.SIZE_GB["STA__1S"] == 0.5`.
- `l1cplan.l1c_estimates(passes, l1a) -> dict`: what `_estimates` returns, from entries that have `est_runs`.
  `l1cplan.l1c_remaining(plan, out_dir, version) -> tuple[float, float]`: GB still to download and GB of disk, which
  `check_l1c_limits` passes on.
- `l1crun.stacks_of_pass(pid, results, limits=(MIN_DATES, MAX_DATES))`. `l1run.run_pass`, `l1crun._pass` and
  `l1crun.run_l1c` use `ctx.cfg.date_limits` in their conditions and texts (`a stack needs 3 to 7 dates: 2 could be
  made`, `L0 has 2 dates of it and a stack needs 3 to 7`).
- `runner.explain(code, ram_mb, log_path, need_gb=30, who="BPS")`: `who` replaces "BPS" in its messages.
- `tests.catitems.item(pid, geometry=None, start=None, stop=None, direction=None, datatake=None, bps=None)`: with
  `direction`, the properties `sat:orbit_state`, `eopf:datatake_id` and `processing:software` (`{"BPS": bps}`); reads
  drift ids.

- [ ] **Step 1: Write the failing tests**

`tests/test_config.py` (`load()` is its helper; update the three tests that hold the old texts):

```python
TIFF = {"tiff_only": "true", "desired_output": "L1A", "mission_phase": "TOM"}

@pytest.mark.parametrize("out", ["L1A", "L1B", "L1C"])
def test_tiff_only(tmp_path, out):
    cfg, _ = load(tmp_path, **TIFF | {"desired_output": out, "force_l0": "true"})
    assert cfg.tiff_only and cfg.force_l0 and cfg.date_limits == (3, 7) and cfg.public_dict()["tiff_only"] is True
    assert load(tmp_path, desired_output="L1C")[0].date_limits == (2, 8)

@pytest.mark.parametrize("over, message", [
    ({"tiff_only": "true", "desired_output": "FH"}, "tiff_only works with desired_output L1A, L1B or L1C in this release."),
    ({"tiff_only": "true", "desired_output": "L1"}, "tiff_only works with desired_output L1A, L1B or L1C in this release."),
    ({"desired_output": "L1A"}, "desired_output=L1A needs tiff_only=true. For the BPS products themselves use desired_output=L1."),
    ({"desired_output": "L1B"}, "desired_output=L1B needs tiff_only=true. For the BPS products themselves use desired_output=L1."),
    ({"desired_output": "L2A"}, "desired_output must be L1A, L1B, L1, L1C, FH, FD or AGB (L2A comes in the next release)."),
    ({"force_l0": "true"}, "force_l0 works with desired_output L1A, L1B, L1 or L1C in this release; L2A, FH, FD and AGB "
                           "from L0 come in the next release."),
    (TIFF | {"aoi": "MULTIPOLYGON(((179 0,180 0,180 1,179 0)),((-180 0,-179 0,-180 1,-180 0)))"},
     "With tiff_only the area cannot lie on both sides of the 180th meridian. Run it as two areas."),
    (TIFF | {"aoi": "POLYGON((0 0, 1 1, 0 0, 0 0))"}, "aoi has no surface.")])
def test_tiff_only_messages(tmp_path, over, message): ...  # str(e.value) == message

def test_tiff_only_keeps_the_surfaces_of_a_repaired_area(tmp_path):
    spike = "POLYGON((0 0, 1 0, 1 1, 0 1, 0 0, -1 0, 0 0))"
    cfg, warns = load(tmp_path, **TIFF | {"aoi": spike})
    assert cfg.aoi.geom_type == "Polygon" and cfg.aoi.bounds == (0, 0, 1, 1) and any("repaired" in w for w in warns)
```

The template gains `tiff_only=false`, with the comment `# GeoTIFF files with exactly the area's borders, ready for QGIS, in
place of the BPS products (true/false; L1A, L1B and L1C only)`, and its `desired_output` and `force_l0` comments name the
new outputs.

Other files, with their own helpers:

- `test_plan.py::test_tiff_only_changes_the_hash_only_when_true`: `inputs_hash(cfg())` equals the value it has today
  (compute it on the old code and paste it), and `inputs_hash(cfg(desired_output="L1C", tiff_only=True))` differs from
  the one with `tiff_only=False`.
- `test_catalogue.py`: `parse_id(<a real id>.replace("_C01_", "_CDR_"))` raises ValueError, and with `drift=True` gives
  `cycle` 0; the time-out reaches `requests.get` as 20.
- `test_l0plan.py`: `find_passes(…, tiff=True)` keeps a major cycle still being acquired, makes no request for later L0,
  leaves out a cycle without AUX_TEC as `{"pass", "l0_frame", "cycle", "reason": "no AUX_TEC"}`, and its entries have
  `direction` and `acquisition`; without these item properties they are `"unknown"` and `S3_G01_M05_T030_1`.
- `test_l1run.py` and `test_l1crun.py`: with `tiff_only=True, desired_output="L1C"`, a frame with 2 dates gets no L1 run
  and the two texts above appear.
- `test_runner.py`: `explain(-9, …, 4, who="The TIFF step")` starts with `The TIFF step ran out of memory`, and code 3
  with `The TIFF step exited with code 3`.

- [ ] **Step 2: Run them and see them fail**, each for its own reason.
- [ ] **Step 3: Implement the interfaces above.** With `tiff_only` an invalid area is repaired
  with `shapely.make_valid(g, method="structure", keep_collapsed=False)`, which keeps surfaces only and counts parts that
  overlap once. The pass markers of a `tiff_only` run hold its area (Task 5's review; at first its date limits), so that
  another area, or a run without `tiff_only`, over the same `outDir` makes the pass again.
- [ ] **Step 4: Run the test files of the modules, then the whole suite.** Expected: all pass.
- [ ] **Step 5: Commit** ("Add the tiff_only input and what the planners and runs need for it").

---

### Task 2: The GeoTIFF step

**Files:**
- Create: `bpsrun/geotiff.py`, `tests/tiffcheck.py`, `tests/test_geotiff.py`, `tests/fixtures/tiff/*`

**Interfaces (produced):** `python -I bpsrun/geotiff.py request.json`, with

```
{"level": "L1A"|"L1B"|"L1C", "area": WKT, "grid": {"west","south","east","north","width","height"},
 "products": [{"path","made_by"}] oldest first, "left_out": [text], "tags": {name: text},
 "files": {"abs": path, "phase": path} ("abs" alone for L1B), "threads": n}
```

prints as its last line `{"ok": true, "share", "bands", "products": [{"id","start","direction","version","made_by",
"typical","outline"}] in the order drawn, "skipped": [{"id","why"}]}` or `{"ok": false, "error", "skipped"}`. A file is
complete or absent. `python -I tests/tiffcheck.py <check> <folder>` runs one check; `… make <folder> <name>…` makes small
products with these names, for Task 6.

What the code must do beyond the spec's 5.5:

- The first sample's centre is at image coordinate 0.5 (GDAL counts from its corner). Table nodes that lie
  more than 0.01 of a sample from even spacing raise, and so does an image whose size or number of bands is not the
  annotation's. Undefined nodes are declared as no-data, or GDAL places samples there.
- Every product is a virtual raster with every band of the output, the missing ones empty: `HH, HV, VH, XX, VV`.
- Blocks of 4096 pixels, `threads` at a time, are warped into memory with one row and one column more than needed (Review
  Focus 1) and written in order by the main thread, so that each tile is compressed once.
- The longitudes of a table are brought within 180 degrees of the area's middle before anything else is done with them: a
  product that crosses the 180th meridian was drawn with holes (found while building), and such an area is run as two.
- `SAMPLE_GRID=YES` and `SAMPLE_STEPS=ALL` stay, with a comment: the small checks do not notice when they are gone, but
  the real case 1 lost 1,523 pixels.
- GDAL's temporary files stay in memory (`CPL_TMPDIR=/vsimem`), and an error that it gives inside a warp, or its warning
  that memory is short, ends the step. By default it writes them in the working folder: where the tests run in the image
  it could not, went on, and left 2 to 7% of the pixels of their areas empty. `overviewLevel="NONE"` keeps it away from
  the reduced copies in BPS's images.
- `tags` are written next to `LEVEL, CONTENT, UNITS, PRODUCTS_TOP_TO_BOTTOM, AREA_WITH_DATA, LEFT_OUT, VALUES`.
- Each finished file is closed with `del` (GDAL's `Close()` frees the file twice when it fails, and the process dies) and
  read back in full, overviews included (`Band.Checksum()`, 6 seconds for case 1): when the disk is full GDAL loses the
  last bytes without an error (found while building). An error of GDAL becomes `GDAL could not write the files (<first line of its message>). Is the disk or the memory full?`
- The reason why a product is left out is a plain sentence: the text alone of a ValueError, else its type and text. A
  product without tables says `it has no latitude and longitude tables`.

- [ ] **Step 1: Write the checks.** The products hold a crop of a real table and images whose samples say where they are:
  HH its line, HV its sample, VH line + sample, VV the product's number, and the phase is the absolute value + 0.25.
  Positions are checked by reading the tables again, not with `geotiff.read`.

| Check | What it asserts |
| --- | --- |
| `right_sample` | L1A, L1B, L1C: borders equal to the area's to 1e-12, EPSG:4326, no-data -9999, share 1; the nearest sample in more than 99.99% of the pixels (L1B 98%); VH = HH + HV; phase = abs + 0.25; band names; the answer's date, direction and version; tags |
| `free_form` | Outside a triangle every pixel is empty; for an area of two parts the ground between them is empty and the share is 1 |
| `small_areas` | Areas of 1 x 1 pixels, and of 101 x 101 with blocks of 100, have share 1 |
| `newest_on_top` | Where two products overlap, every band is the newer one's; the tag lists it first |
| `faded_edges` | L1C: the outermost 8 samples and 16 lines show only where no other product has data |
| `three_polarizations` | `HH, XX, VV` next to four polarizations: five bands, every value in its own band |
| `empty_nodes` | Nodes without position leave a hole; a table without any, and a product without tables, are left out, with the reason in the answer and in `LEFT_OUT` |
| `same_whatever_the_machine` | Blocks of 512 with 4 threads give the same pixels as blocks of 4096 with 1 |
| `across_180` | L1A and L1B whose longitudes jump from 180 to -180: on both sides the same samples as elsewhere, share 1 |
| `large_values` | Values of 1e6 times the normal come out as they are, and `typical` shows them |
| `gdal_error` | An error from which GDAL goes on (no folder for its temporary files, then too little memory) is the answer, and no file |
| `nothing_there` | `No pixel of the area has data.` and no file |
| `full_disk` | With `RLIMIT_FSIZE` at 60%, 95% and 99.9% of the file's size (SIGXFSZ ignored): not ok, the message above, no file |

`tests/test_geotiff.py` runs every check with the python of every BPS version:

```python
CHECK = Path(__file__).with_name("tiffcheck.py")
CHECKS = re.findall(r"^def check_(\w+)", CHECK.read_text(), re.M)
TEMPORARY = ("CPL_TMPDIR", "TMPDIR", "TEMP")  # where GDAL looks before it takes the working folder

@pytest.mark.parametrize("version", ["4.4.2", "4.4.3", "4.4.4", "4.4.5", "4.5.0"])
@pytest.mark.parametrize("check", CHECKS)
def test_geotiff(check, version, manifest, tmp_path):
    python = Path(manifest["versions"][version]["bin"]) / "python"
    env = versions.bps_env(python.parent.parent, {k: v for k, v in os.environ.items() if k not in TEMPORARY})
    r = subprocess.run([str(python), "-I", str(CHECK), check, str(tmp_path)], capture_output=True, text=True, env=env,
                       cwd="/proc")  # as in the image: a working folder that cannot be written
    assert r.returncode == 0, r.stdout + r.stderr
```

- [ ] **Step 2: Run them without `geotiff.py` and see them fail.**
- [ ] **Step 3: Implement `bpsrun/geotiff.py`** from the trial code, plus `tags`.
- [ ] **Step 4: Run `tests/test_geotiff.py`.** Expected: 65 pass, in about a minute.
- [ ] **Step 5: Commit** ("Add the step that joins BPS products into GeoTIFFs of the area").

---

### Task 3: Which products, from which level

**Files:**
- Create: `bpsrun/tiffplan.py`, `tests/test_tiffplan.py`, `tests/fixtures/stac/areas.json`

**Interfaces:**
- Consumes: Task 1's `parse_id(…, drift=True)`, `find_passes(…, tiff=True)`, `Config.date_limits`; `l1crun.OVERLAP_MIN`.
- Produces: `tiffplan.choose(units, aoi) -> list[dict]` and `tiffplan.share(units, aoi) -> float`, where a unit has at
  least `pass, frame, date, start, direction, acquisition, full, ground` (the last two are shapely geometries: the whole
  footprint, and the ground it is trusted on). `tiffplan.decide(cfg, search=catalogue.search) -> dict` with `level`
  (`ESA's L1A`, `ESA's L1B`, `ESA's L1C`, `stacks from ESA's L1A` or `L0`), `units` (oldest first), `share`, `all` (every
  unit of that level), `shares` (`[(level, share, or None when L0 cannot add ground)]`), `found` (the answer of
  `find_passes`, or None), `l1a` (for L0: ESA's L1A records around the area) and `dropped_ids`. ESA units also have
  `item`, `version` and `baseline`; stacks have `dates` (their records, oldest first); L0 units have `dates` (their
  entries of `find_passes`), `frames` (number to footprint of the frames of ESA's L1A that the slice makes) and `guess`
  (the ground where ESA has no L1A), for a stack those of its newest date. `tiffplan.COVERED`, `ADDS`, `GAIN`, `SOURCE`.

- [ ] **Step 1: Write the failing tests.** On the real records (`CASE1`, `CASE2`: the areas of the spec's section 2;
  `SULAWESI = box(121.36, -2.35, 121.44, -2.27)`; `shown()` gives `(pass, frame, date)` of the units):

```python
FOUR = [("S2_G01_M04_T029", 2, "2026-08-13"), ("S3_G01_M04_T029", 2, "2026-09-03"),
        ("S1_G01_M05_T029", 2, "2026-10-03"), ("S2_G01_M05_T029", 2, "2026-10-24")]
ONE = [("S2_G01_M06_T036", 154, "2026-12-21")]
```

| Test | Asserts |
| --- | --- |
| `esas_products_cover_the_area` | Case 1 at L1A, L1B and L1C: `FOUR`; case 2: `ONE`, and at L1C `("S2_G01_M04_T029", 1, "2026-08-13")`; level `ESA's <output>`, share at least .999, 3 searches, L1C stacks of 7 dates |
| `without_l1a_the_area_is_made_from_l0` | L1A and L1B, without ESA's products and with `force_l0`: level `L0`; case 2 `("S2_G01_M06_T036", 31, "2026-12-21")`, case 1 the passes and dates of `FOUR` with L0 frame 1 |
| `l1a_that_covers_part_of_the_area_is_set_aside` | Only S1's L1A in the catalogue: level `L0`, and `shares` has both levels |
| `l1b_steps_back_to_l0_not_to_l1a` | Without L1B: `shares` names `ESA's L1B` and `L0` |
| `l1c_is_stacked_from_seven_l1a_dates` | Sulawesi: `ESA's L1C` 0, then `stacks from ESA's L1A` with `S1_G01_M06_T013` frame 309, cycles 1 to 7, one baseline and version |
| `l1c_from_l0` | Sulawesi with `force_l0`: 3 to 7 dates per unit, share at least .999 |

The rules, on simple grounds (an area of one degree, units given as `name, day, from x, to x`):

| Test | Asserts |
| --- | --- |
| `one_pass_that_covers_the_area_wins_over_newer_ones_that_do_not` | A (day 4) alone, not B and C (days 8, 9) that need each other; the newest date of A |
| `frames_of_one_acquisition_count_as_one_pass…` | Two frames with different passes and one datatake cover the area together |
| `passes_are_joined_newest_first_without_those_the_others_make_useless` | Also when the area is not covered in full |
| `an_older_date_fills_what_the_newest_dates_leave` | The older date that fills most, and the newest date of its pass stays, also when the older one covers its ground |
| `older_dates_wait_until_the_newest_date_of_every_pass_is_in` | A9 `0–.4`, A8 `0–.6`, B5 `.4–.9`, C4 `.6–1`: C4, B5, A9 |
| `one_direction_when_it_covers_the_area` | One covers: that one; both: the one with the newer unit; none: both together; a gain below 1%: one |
| `a_date_uses_the_chosen_baseline_else_the_highest_then_the_newest_creation` | Baselines 01, 02, 02 and 03 |
| `a_stack_needs_three_dates_and_takes_the_newest_seven` | 2, 3 and 8 dates |
| `a_stack_never_mixes_baselines_or_bps_versions` | The chosen baseline when it has 3 dates, else the most dates |
| `a_date_that_overlaps_the_others_too_little_is_left_out` | Also when it is the newest; dates without common ground make no stack |
| `orbit_drift_products_are_single_passes_and_never_stacked` | Pass `S1_G01_M05_T030_DR20261203` |
| `ids_that_are_not_understood_are_listed_and_not_used` | `dropped_ids` |
| `a_footprint_split_at_the_180th_meridian_is_made_whole` | Share 1 on both sides, for ESA's products and for L0 |
| `esas_l1a_is_known_in_l0_also_across_the_180th_meridian`, `a_tie_breaks_the_same_way` | |
| `a_level_below_that_gains_no_ground_is_not_used` | `shares[-1] == ("L0", None)` after 9 searches |
| `dates_that_make_no_stack_do_not_hide_the_level_below` | ESA's L1C with 3 dates over one part and 2 over the other, L1A with 3 over both: `stacks from ESA's L1A` |
| `l0_is_used_when_nothing_above_makes_a_stack` | L1A with 2 dates, L0 with 3 |
| `stacks_that_only_look_wider_do_not_replace_esas_l1c` | Same footprints: ESA's L1C stays |
| `a_product_that_only_grazes_the_area_does_not_hide_another_pass_below` | The area inside the edge of one pass at the level above, a second pass covers it below: the level below |
| `the_frames_of_a_pass_stay_together_when_their_newest_dates_differ` | Stacks from L1A and from L0 |
| `a_pass_from_l0_gives_its_newest_seven_dates` | L0 frames with cycles 1 to 7 and 2 to 8: cycles 2 to 8 for both, because BPS joins the dates of all L0 frames of a pass |
| `two_l0_dates_make_no_stack`, `the_newest_l0_date_needs_its_aux_files`, `nothing_anywhere` | |
| `the_l0_footprint_is_cut_on_the_far_side_where_esa_has_no_l1a` | Share `1 - 23 km`, ascending and descending; with L1A of another date, that footprint without 3 km per side |
| `each_frame_comes_from_the_slice_that_holds_it` | Two consecutive slices, small areas on both sides of the border between their frames; within a track, and slice 62 followed by slice 1 of the next track. With ESA's L1A: only the slice that the frame's number names. Without: both, oldest first, also when the first one covers the area alone, and only one far from the border |
| `a_frame_counts_for_its_own_slice_from_a_third_of_it` | Just above and just below a third of the frame in its slice; a partial frame that lies whole in two slices counts for its own only |
| `the_search_stays_inside_the_limits_of_the_catalogue`, `products_of_another_phase_or_coverage_are_not_used` | Boxes within 180 and 90 degrees; the filters |

- [ ] **Step 2: Run them and see them fail** (no module `tiffplan`).
- [ ] **Step 3: Implement** from the trial code. The one algorithm the tests do not fully pin, joining:

```python
def _join(units, aoi):
    """The newest date of each pass, newest pass first, then the older dates that fill most of what is missing."""
    # newest dates: use a unit when what is still missing overlaps its ground by at least ADDS of the area
    # older dates: while more than 1 - COVERED is missing, take the unit that covers most of it, if at least ADDS
    # then drop, oldest first, each unit whose removal keeps the share at COVERED (or, below it, within ADDS), but never
    # one while an older date of its own pass stays
```

- [ ] **Step 4: Run `tests/test_tiffplan.py`.** Expected: all pass, in seconds.
- [ ] **Step 5: Commit** ("Choose the products that cover the area, and their level").

---

### Task 4: The plan, its limits and its text

**Files:**
- Modify: `bpsrun/tiffplan.py`, `bpsrun/plan.py`
- Test: `tests/test_tiffplan.py`, `tests/test_plan.py`

**Interfaces:**
- Consumes: Task 3's `decide`; Task 1's `l1_estimates`, `l1c_estimates`, `l1c_remaining`, `aux_candidates`.
- Produces:
  - `tiffplan.grid(aoi, out) -> dict` (`west, south, east, north, width, height`): 111,700 m per degree on both axes, the
    longitudes times the cosine of the latitude of the area nearest the equator, and the whole number of pixels, rounded
    up, that makes them at most 6 m (L1B: 18 m).
  - `tiffplan.build_tiff_plan(cfg, search) -> dict`: every key of an L1C plan (`schema, inputs_hash, inputs, searched_at,
    passes, l1a, starts, skipped, left_out, incomplete, dropped_ids, warnings, aux_candidates, estimates`) and `tiff`:
    `{"level", "shares", "share", "grid", "units", "newer"}`. `units`, oldest first, are `{"pass", "frame", "direction",
    "date", "dates", "baseline", "version", "product", "l0"}`: dates as `YYYY-MM-DD`; `product` is the catalogue product
    to download (`catalogue._product`; for ESA's L1C the newest date's), or None when BPS makes it; `l0` the RAW_0S ids,
    or `[]`. `newer` is `{"pass", "date", "direction", "share", "why"}`: the newest unit over the area, newer than those
    chosen, of a direction they do not have (of any direction when one acquisition covers the area alone), with the
    reason why it is not used, or None.
  - `tiffplan.needs_bps(plan) -> bool`: the plan has passes or stacks.
  - `tiffplan.check_tiff_limits(plan, cfg, in_dir, out_dir)` and `tiffplan.format_tiff_plan(plan) -> str`, which
    `plan.check_limits` and `plan.format_plan` call for `tiff_only` plans, as `plan.build_plan` calls `build_tiff_plan`.

What goes into the keys that the runs read:

- ESA's products: `passes`, `l1a`, `starts` and `aux_candidates` are `{}`.
- Stacks from ESA's L1A: `l1a[<stack id>]` as `build_l1c_plan` makes it, with the chosen dates as `products`; `starts`
  has `L1A` and the baseline; `aux_candidates` has AUX_PPS.
- L0: `passes[<pass id>]` is the pass of `find_passes` with the chosen entries as `cycles` and `known`: frame to the
  union of its L1A footprints in `decide`'s `l1a`, as `l0plan.known_footprints` gives it, but without a frame beside the
  area that ESA has cut short on every date (under 19 s: `run_pass` then estimates it itself). An entry's `est_runs` is
  the number of its unit's `frames` that touch the area, plus the frames where BPS puts them that touch the unit's
  `guess` inside the area: 21 s every 19 s, centred in a slice of 112 s and more, each widened by 5 s, and the equal
  parts of `estimate_frames` in a shorter one (cut by the start or end of a flight, where frames reach to its end). With
  two slices of one flight that is an upper estimate. For L1C also `skip` = `{}`, and `starts` of the known frames over
  the area that the chosen slices make: `L0`, with why `force_l0` or `stacks from ESA's L1A do not cover the area`.
  `aux_candidates` has AUX_INS and AUX_PP1, and AUX_PPS for L1C.
- `left_out` has the L0 dates without their AUX files whenever `find_passes` ran, also when ESA's level is kept;
  `warnings` only what `find_passes` says about the chosen slices and about the area.

Estimates: `download_gb`, `disk_gb` and `hours` are those of `l1_estimates` or `l1c_estimates`, or for ESA's products the
sum of their sizes, that sum plus the largest plus 5, and the download at `l0plan.MBPS`. To each is added: `disk_gb` the
files before compression (pixels x 4 bands x 4 bytes x 4/3, per file), `hours` 10 to 20 s per unit and 1 to 3 s per
million pixels and file. `file_gb` is 6.6 bytes per pixel and file, for L1B 14. The limits count what is still to
download (`inDir/ESA/<id>.complete`, or Task 1's functions) and the same files.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_grid_has_the_borders_of_the_area():
    assert grid(CASE1, "L1A") == {"west": 113.353447, "south": 1.218164, "east": 114.340541, "north": 1.369376,
                                  "width": 18373, "height": 2816}
    assert [grid(CASE1, "L1B")[k] for k in ("width", "height")] == [6125, 939]
    assert [grid(box(10, 60, 10.01, 60.01), "L1C")[k] for k in ("width", "height")] == [94, 187]
    assert grid(box(10, -60, 11, 1), "L1A")["width"] == 18617  # the widest degree is at the equator
```

- `test_the_plan_of_esas_products`: case 1 at L1A: no passes, stacks or AUX; `needs_bps` is False; four units with the
  products' ids, hrefs, dates and versions; `json.dumps(plan)` works.
- `test_the_plan_from_l0_has_what_run_l1_reads`: case 2, `force_l0`: every key of `l0plan.build_l1_plan`'s plan; one pass
  with one cycle, `known` frames as strings, `est_runs` 1; `needs_bps` is True.
- `test_the_plan_of_stacks_has_what_run_l1c_reads`: Sulawesi: one stack with 7 products, oldest first, each with `cycle`
  and `baseline`; `starts`; AUX_PPS alone. With `force_l0`: `skip` is `{}`, every AUX type, `starts` says `force_l0`.
- `test_nothing_over_the_area`: PlanError `No TOMOGRAPHIC data for desired_output=L1C over the area of interest for
  global_coverage 1 (looked at ESA's L1C, stacks from ESA's L1A, L0).`, followed by ` Not usable: <pass> C<cycle> (no
  AUX_TEC).` when L0 dates were left out.
- `test_the_newer_pass_of_the_other_direction_is_named`: case 1 at L1A: `newer` is a descending pass after 2026-10-24.
- `test_tiff_limits`: more than `max_download_gb`, and more than the free disk, raise as today; products already in
  `inDir/ESA` do not count.
- `test_the_text_of_the_plan`, line by line, for case 1 (ESA's products), Sulawesi (stacks) and case 2 with `force_l0`:

```
GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A
Passes, the newest on top:
  2026-10-24 S2_G01_M05_T029 F002, ascending: <product id> (BPS 4.4.5)
bps_version=4.5.0 is not used, because ESA made these products. With force_l0=true the job starts from L0 and uses BPS 4.5.0.
Files: 2 of 18373 x 2816 pixels, about 0.7 GB
To download: <x> GB
Disk needed: <x> GB
Time: about <a> to <b> minutes                     (hours, with one decimal, from 90 minutes)
The rest of the area can stay empty.                                          (share below 99.9%)
Not used, because it flies in the other direction: <pass> of <date>, descending, over <n>% of the area.
Catalogue searched at 2026-12-22 21:14 UTC; refresh_plan=true searches again.
```

  Differences: with more than one level a second line `Looked at, in this order: ESA's L1C 0.0%, stacks from ESA's L1A
  100.0%` (an L0 without a share reads `L0 adds no ground`). The first line ends with `stacks that BPS 4.5.0 makes from
  ESA's L1A` or `what BPS 4.5.0 makes from L0`. A stack reads `<date> <pass> F309, ascending: 7 dates since 2026-11-25,
  baseline 02`, an L0 unit `<date> <pass> L0 frame 31, descending: <RAW_0S id>`, or for L1C `7 dates since <date>`. In
  place of the `bps_version` line, plans with BPS have `About <n> L1 runs`, `About <n> stacks` and `Memory for stacking:
  up to <n> GB`, each when it applies. Units of one pass stand under `Pass used:`. When one pass covers the area alone,
  the reason is `because it covers only part of the area`. `l0plan.plan_notes(plan)` comes last.

- `tests/test_plan.py::test_a_saved_tiff_plan_is_used_again`: `load_or_build` twice; the second time without a search.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run both test files, then the whole suite.**
- [ ] **Step 5: Commit** ("Plan the GeoTIFF of an area").

---

### Task 5: The run, the report and the export

**Files:**
- Create: `bpsrun/tiffrun.py`, `tests/test_tiffrun.py`
- Modify: `bpsrun/runner.py` (`run_all`), `bpsrun/__main__.py`, `bpsrun/intellect.py`
- Test: `tests/test_tiffrun.py`, `tests/test_cli.py`, `tests/test_intellect.py`

**Interfaces:**
- Consumes: Task 2's request and answer; Task 4's plan and `needs_bps`; `l1run.run_l1`, `l1crun.run_l1c`,
  `intellect.export_product`, `runner.explain(…, who=…)`.
- Produces: `tiffrun.run_tiff(ctx) -> dict` (the report, also written to `run_report.json`), which `runner.run_all` calls
  first when `ctx.cfg.tiff_only`; `tiffrun.step(ctx, request) -> dict`, the answer of `geotiff.py`, which tests replace.

What `run_tiff` does, in order:

1. Removes `*.part` in `ver_dir(ctx)/"TIFF"`.
2. Gets the products. ESA's: `download.fetch` one by one into `inDir/ESA`, a DownloadError becomes RunError `Could not
   download <reason>. If ESA has replaced this product, run again with refresh_plan=true.` BPS's: `run_l1` or `run_l1c`
   with `dataclasses.replace(ctx, export=False)`; of each done target the newest product of the wanted type (`SCS__1S`,
   `DGM__1S`, `STA__1S`); a done target without one becomes failed: `BPS finished without S3_DGM__1S.` The products
   are drawn oldest first, by the start in their names.
3. Writes the report with the TIFF target `failed` (`The files were not finished.`) next to BPS's done and failed targets.
4. Runs `step`: request in `ctx.work_root/"tiff"`, `python -I geotiff.py` of `ctx.bin_dir` in `versions.bps_env`, stderr
   in `ver_dir/logs/TIFF.log`, files `<name>_abs.part` and `<name>_phase.part`, threads `max(1, min(4, ctx.cpu,
   ctx.ram_mb // 1500))`. A process that gives no answer becomes `{"ok": False, "skipped": [], "error":
   runner.explain(code, ctx.ram_mb, log, 4, who="The TIFF step")}`. Without any product the step is not run, and the
   error is `BPS made no product over the area of interest.`
5. Done: renames the files to `<out>_<centre>_<first date>_<last date>_<ESA or BPS4.5.0>_<abs or phase>.tiff`, for
   example `L1A_N0129_E11385_20260813_20261024_ESA_abs.tiff` (centre of the borders x 100, rounded; dates of the products
   drawn). Deletes this run's products in `inDir/ESA` unless `keep_l1c`. Warns above a `typical` of 100: `<id> holds values far too large
   (typical absolute value <n>, normal values are 0.04 to 0.9). It is delivered as it is.`
6. Failed: removes the `.part` files, and with `ctx.export` zips BPS's products one by one (`export_product`). A product
   of BPS that the step could not place is zipped with the rest of its frame or stack, also when the files are made.

The report is that of `run_l1` or `run_l1c`, or for ESA's products the same keys that apply (`bps_version`: None,
`image, inputs, searched_at, inputs_fingerprint, left_out, targets, timings, exit_code`), with:

- `targets`: `{"id": <file name without its content>, "kind": "TIFF", "status", "products": [paths], "message": "100.0% of
  the area has data."}`, then the products that could not be placed (`kind` = the output, `failed`, `It cannot be placed on
  the map: <why>`), then BPS's failed targets. BPS's done targets move to `made`; when the TIFF step failed, or could not
  place a product of theirs, they stay in `targets`, so they are delivered and the exit code is 2.
- `tiff`: `level, shares, share_on_paper, share_with_data` (None without a file), `bps_version_used` (`needs_bps(plan)`),
  `newer` and `products`, from top to bottom: `id, pass, date, dates` (of an L1C stack), `direction, bps_version, made_by,
  typical, outline`.

Tags for `geotiff.py`: `BPS_VERSION`: `4.5.0`, or `bps_version=4.5.0 was not used: ESA made these products`. `made_by`:
`ESA`, `this job`, or `this job from ESA's L1A`. `left_out`: `<id>: <first line of its message>` of each failed target,
and `<stack>: <reason>` of the frames that `run_l1c` left out (`rep["passes"][…]["left_out"]`).

`__main__.py`, with `tiff_only`: `find_resources` (L1A and L1B as L1) and `check_memory` run after the plan is printed and
only if `needs_bps(plan)`, also with `plan_only`; `check` logs `Whether BPS must run, and so whether this machine has the
memory and the resource folders for it, is known only from the plan.` `_cleanup` and the disk-full clean-up include
`inDir/ESA`. `intellect.export_outputs` moves the files of done targets into `products` as they are, zips folders as
today, and counts every file there.

- [ ] **Step 1: Write the failing tests** (`tests/test_tiffrun.py`; a fake `step` that writes the files it is asked for;
  contexts from `make_l1ctx` and `make_l1cctx` with the BPS stand-in)

| Test | Asserts |
| --- | --- |
| `esas_products_are_downloaded_and_drawn` | Paths oldest first, `made_by` ESA, the two file names, the `tiff` report, `bps_version` None, exit 0, `inDir/ESA` gone, and kept with `keep_l1c` |
| `l1b_gives_one_file` | Only `abs` is asked for; from L0 the `DGM__1S` products are drawn |
| `products_made_from_l0_are_drawn` | Stand-in: one `SCS__1S` per unit, `this job`, name with `BPS4.4.5`, `made` holds the units, no zip even with `export` |
| `the_newest_date_of_each_stack_is_drawn` | Stacks from L1A and L0: the newest `STA__1S`, `dates`, `this job from ESA's L1A` |
| `a_product_that_cannot_be_downloaded_stops_the_run` | RunError with the id and `refresh_plan=true`; nothing in `TIFF` |
| `a_product_that_cannot_be_placed_is_named` | `skipped` gives a failed target, the TIFF is done, exit 2 |
| `a_failed_first_pass_stops_the_run`, `a_later_failure_leaves_a_hole` | As today, exit 1; and exit 2 with the failure in `left_out` |
| `no_product_over_the_area` | Every frame outside the area: the error above, exit 1, `step` not called |
| `bps_products_are_delivered_when_the_tiff_step_fails` | The step leaves a `.part` and answers `No space left on device`; the file is gone, BPS's products are zipped, exit 2. The same for `No pixel of the area has data.`; with ESA's products exit 1 |
| `a_second_run_over_the_same_folder` | An old `.part` is gone, a TIFF of another version stays and is not in the report or in `products` |
| `the_report_says_failed_until_the_files_exist` | Read inside the fake `step` |
| `values_far_too_large_give_a_warning` | |
| `a_step_that_dies_is_explained` | Real `step` with a `python` that exits with 3, and one killed by SIGKILL |

`tests/test_cli.py`: a `tiff_only` run with ESA's products needs no resource folders and only 4 GB of memory; one that
needs BPS prints the plan and then stops with today's memory message, also with `plan_only=true`; `check` prints the
sentence above. `tests/test_intellect.py`: a done target with two files gives those files in `products`, not zips, and the
count is 2.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the three test files, then the whole suite.**
- [ ] **Step 5: Commit** ("Run tiff_only: ESA's products or BPS, then the files and the report").

---

### Task 6: The whole job, the README and the service

**Files:**
- Modify: `tests/conftest.py`, `tests/test_cli.py`, `README.md`, `intellect/workflow.sh`, `.github/workflows/image.yml`

- [ ] **Step 1: Write the end-to-end tests** in `tests/test_cli.py`, with the real `geotiff.py`: `stub_bin` also gets a
  `python` that runs the BPS version's own with its `PROJ_DATA` and `GDAL_DATA`; `tiffcheck.py make` makes two SCS__1S
  products that the local server serves as zips; the catalogue gives them footprints around the crop.
  - `test_tiff_only_from_the_catalogue_to_the_files`: with `INTELLECT_OUTPUTS=1`: exit 0, two `.tiff` in
    `outDir/products` (their first bytes are a TIFF's) and no zip, share 1.0 in the report, the report zip, and the token
    in no file under the work folder except the inputs.
  - `test_tiff_only_from_l0_delivers_bps_products_when_they_cannot_be_drawn`: the same switch and `force_l0=true` with
    the stand-in, whose products have no tables: exit 2, the zips of the products, and the reason in the report.
- [ ] **Step 2: Run them; fix what they show.**
- [ ] **Step 3: README**: the input table (`desired_output`, `force_l0`, `keep_l1c`, the new `tiff_only`); a section "The
  area as GeoTIFF" after "L1C" (what it gives, which products and levels, what `bps_version` means, how to open the files
  in QGIS and read them in dB, and the limits of the spec's section 4, numbers 2 to 10); the plan's lines; `TIFF/` and
  the report's new keys under "What you get"; the new messages under "Common problems"; the Insula inputs (`tiff_only`:
  enum `false, true (false)`; `desired_output`: L1A, L1B, L1, L1C, FH, FD, AGB) and its `products` output.
- [ ] **Step 4: CI**: the "Intellect service image" step also runs `desired_output=L1A` with `tiff_only=true`, with the
  same checks. `workflow.sh`: its comment names the TIFFs.
- [ ] **Step 5: Run the whole suite and commit** ("tiff_only end to end, README and CI").

## After the last task

1. A review of the whole branch against the spec, by a fresh reviewer.
2. The built code on ESA's real products of the two areas, compared with the trial files.
3. The pull request. Joseph merges it, makes the release and tests on MAAP (the spec's section 8).
