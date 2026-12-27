# Repairs and three new rules for `tiff_only` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For L1A, L1B and L1C with `tiff_only=true`, BPS makes only what ESA lacks, an old image gives way to a newer
one, an optional third file holds BPS's incidence angle and gamma nought table, and no failure loses finished work or
lets an incomplete file pass for a complete one.

**Architecture:** `tiffplan.py` puts ESA's products and what BPS can add to them into one pool and chooses once from
it. `l1run.run_units` runs the passes and stacks of `run_l1` and `run_l1c`, so that a failure stays where it happens.
`tiffrun.py` joins ESA's products and BPS's in one report and names what the files really hold. `geotiff.py` draws the
two tables of a product on the pixels of its image.

**Tech Stack:** as in the plan of 22 Dec: Python 3.12, shapely 2 and requests (orchestrator env); GDAL 3.10, netCDF4
and numpy from each BPS env; pytest; GitHub Actions. Nothing new is installed: no lock or Dockerfile change.

**Spec:** `docs/superpowers/specs/2026-12-26-tiff-repairs-design.md` (section numbers below are this spec's). What it
does not name stays as in `docs/superpowers/specs/2026-12-22-area-geotiff-design.md`.

## Global Constraints

- "The first two files keep BPS's values unchanged: no filter, no correction, no averaging." Only the third file is
  interpolated, linearly.
- Numbers: one acquisition alone is at most 60 days older than the newest image, one direction alone at most 180 days.
  A product adds at least 0.1% of the area or 50 km², a second direction or a lower level more than 1% or 500 km²,
  whichever is smaller. A file with data in less than 99% of the area is partial.
- Exit codes: 0; 2 when something failed and something is delivered; 1 when nothing is. A file that is partial only
  because ESA has no data there gives 0.
- FH, FD and AGB keep their behaviour, except for the inputs (4.7), the area's line and a login that is tried longer.
- The MAAP token never appears in any log, message, plan, report, TIFF tag or output, nor do values of the input file
  that the job does not know.
- `bpsrun/geotiff.py` and `tests/tiffcheck.py` run with `-I` in a BPS env: only the standard library, GDAL, netCDF4 and
  numpy, never `bpsrun`.
- Style of the neighbouring modules: up to 120 columns, a one-line docstring per function that needs one, no new option
  besides `tiff_angles`, no helper with a single trivial use. Messages are short, plain sentences.
- Tests, from the repository root: `env PYTHONDONTWRITEBYTECODE=1 BPSRUN_MANIFEST=/tmp/envs/versions.json
  BPSRUN_ENVS_ROOT=/tmp/envs PYTHONPATH=. /tmp/envs/orchestrator/bin/python -m pytest -p no:cacheprovider -q <files>`.
  Slow files (`test_l1run.py`, `test_l1crun.py`, `test_tiffrun.py`) run in parts side by side, at most four at a time.
  After a failure only the failed tests are run again. A task ends with the files that it names under Test; the
  controller runs the whole suite after Tasks 2, 5 and 8.
- Commits by path, with the attribution lines that the controller gives: `git add -- <paths> && git commit -m
  "<subject>" -m "<attribution>" -- <paths>`.

The controller hands each implementer a trial copy of the modules and tests, written while the design was made and
tried on ESA's real records and with the stand-in for BPS. It is a starting point, not the result: where it differs
from this plan, the plan counts.

## Review Focus

1. A second run over the same folder after a partial file: only what failed is made or downloaded again, and the new
   file does not say `partial`. Test: Task 8, `test_a_rerun_completes_a_partial_file`.
2. A saved plan of release 2026.12.6 in the folder: it is made again, never read with missing keys. Test: Task 1,
   `test_tiff_only_plans_of_an_earlier_release_are_made_again`.
3. BPS adds only frames of dates that ESA has in part: ESA's frames are not made again, and both show in the file.
   Tests: Task 2, `test_a_pass_skips_the_frames_that_esa_has_of_a_date`; Task 7,
   `test_an_l0_slice_makes_only_the_frames_that_esa_lacks`.
4. The last unit fails on the service: the downloads of failed units are gone, so that the files have room, and they
   are made. Test: Task 2, `test_failed_units_leave_no_downloads_on_the_service`.
5. A product whose tables are missing or partly empty: its pixels are empty in the third file, also where an older
   product lies below, and the first two files do not change. Tests: Task 3, `check_angles_without_tables`,
   `check_angles_with_empty_nodes`.

## Calls in this plan (for Joseph to check)

1. `tiff_angles` is not part of what a saved plan is for: a run with and one without the third file share a plan.
2. The same setting twice with the same value is accepted. Only different values stop the job.
3. In `run_report.json` the status of partial files stays `done`, so that they are delivered like complete ones. Their
   name, their message and `tiff.partial` say that they are partial.
4. ESA's downloads stay in `inDir/ESA` after a failure, so that the next run gets only what is missing.
5. An L0 pass whose longest frames (33 s) need too much memory for a stack is left out before its download, as a whole.
6. A date that BPS cannot make is a failed line of its own in the report of `L1C` too, so such a job ends with 2. Today
   the stack without that date counts as done and the job ends with 0.

## Files

- Modify: `config.py`, `auth.py`, `download.py`, `plan.py`, `__main__.py`, `runner.py`, `l1run.py`, `l1crun.py`,
  `geotiff.py`, `tiffrun.py`, `l0plan.py`, `l1cplan.py` and `tiffplan.py` in `bpsrun/`, their tests,
  `tests/tiffcheck.py`, `README.md`. `intellect.py` and `intellect/` stay as they are.
- Create: nothing.

The runs come before the planner (Tasks 2 to 4, then 5 to 7), so that each task leaves a suite that passes.

---

### Task 1: The inputs, the login and the downloads

**Files:** Modify `bpsrun/config.py`, `bpsrun/auth.py`, `bpsrun/download.py`, `bpsrun/plan.py`, `bpsrun/__main__.py`.
Test: `tests/test_config.py`, `tests/test_auth.py`, `tests/test_download.py`, `tests/test_plan.py`,
`tests/test_cli.py`.

**Interfaces (produced):**
- `Config.tiff_angles: bool = False` (last field). The template gains `tiff_angles=false` with the comment `# A third
  GeoTIFF file on the same pixels: BPS's incidence angle and its gamma nought table (true/false; with tiff_only=true)`.
- `auth.NoAnswer(AuthError)`: MAAP's login cannot be reached, or answers 429 or 5xx, after the three tries. The texts
  stay.
- `download.fetch`: a `NoAnswer` is a failed attempt like a network error. Any other AuthError becomes at once a
  DownloadError `<id>: <text>`. `zlib.error` and `EOFError` while the zip is read count as `not a valid zip`.
- `plan.inputs_hash(cfg)`: with `tiff_only` the hashed list ends with `2` in place of `True`. All other hashes stay,
  and `tiff_angles` is not in it.
- `__main__._where(aoi) -> str`: `centre 0.295 N, 112.730 E, 100.19 x 99.07 km` (longitudes times the cosine of the
  centre's latitude, 111.32 km per degree), or `on both sides of the 180th meridian` for an area wider than 180
  degrees.

- [ ] **Step 1: Write the failing tests**

```python
# test_config.py; TIFF, BASE and POLY are there. One more row for test_tiff_only_messages:
({"tiff_angles": "true"}, "tiff_angles needs tiff_only=true."),

def test_tiff_angles(tmp_path):
    assert load(tmp_path, **TIFF)[0].tiff_angles is False
    assert load(tmp_path, **TIFF | {"tiff_angles": "true"})[0].public_dict()["tiff_angles"] is True

def test_an_empty_setting_counts_as_not_given(tmp_path):
    cfg, _ = load(tmp_path, max_download_gb="", force_l0='""')
    assert (cfg.max_download_gb, cfg.force_l0) == (500.0, False)
    with pytest.raises(InputError, match="^Missing required key 'baseline' in the input file.$"):
        load(tmp_path, baseline="")

def test_a_setting_given_twice(tmp_path):
    text = "".join(f"{k}={v}\n" for k, v in BASE.items())  # 7 lines, the token on line 5
    assert load(tmp_path, f"{text}AOI={POLY}\nbaseline=\nnote=1\nnote=2\n")[0].baseline == "02"
    with pytest.raises(InputError) as e:
        load(tmp_path, text + "\nToken=OTHER456\n")
    assert str(e.value) == "token is set twice, on lines 5 and 9 of the input file. Keep one of them."

# test_plan.py
def test_tiff_only_plans_of_an_earlier_release_are_made_again(tmp_path, monkeypatch):
    # a plan.json with today's hash of these inputs ([..., force_l0, True]) and schema 4: load_or_build searches again
def test_the_third_file_shares_the_plan_of_the_other_two():
    # inputs_hash(c) == inputs_hash(dataclasses.replace(c, tiff_angles=True)); 522d3c7e… without tiff_only stays
```

| Test | Asserts |
| --- | --- |
| test_auth `a_login_that_does_not_answer` (429, 503, no connection) | `NoAnswer` after 3 calls, today's texts, no token in them |
| test_auth `a_refused_token_is_an_answer` | HTTP 400: an AuthError that is no `NoAnswer`, 1 call |
| test_download `a_login_that_does_not_answer_is_tried_like_a_network_error` | `bearer` raises `NoAnswer` twice, then works: the product is there. Always: `P1: download failed after 5 attempts: MAAP IAM returned HTTP 503. Try again later.` |
| test_download `an_expired_token_fails_at_once` | DownloadError `P1: Your MAAP token is invalid or expired …` after one call of `bearer` |
| test_download `a_damaged_zip_is_downloaded_again` | Damaged bytes in a deflated member (`zlib.error`), and `testzip` made to raise `EOFError`: the second download is used |
| test_cli `the_area_is_named_before_the_inputs` | `check` prints `Area: centre 3.350 S, 48.550 W, 11.11 x 11.13 km` before `Inputs: `, for FH too; the text for the 180th meridian |
| test_cli `a_run_removes_the_report_of_an_earlier_run` | A `run` whose token is refused leaves no `run_report.json`. `check`, `plan`, `plan_only=true` and a run with a wrong input leave the old one |

Test that changes: `test_cli.py::test_tiff_only_from_the_catalogue_to_the_files` writes `aoi` twice; it gives its own
area in place of the other.

- [ ] **Step 2: Run them and see them fail**, each for its own reason.
- [ ] **Step 3: Implement.** `_run` logs `Area: <where>` before `Inputs: …`, and removes `run_report.json` as soon as
  the log is open, for the command `run` without `plan_only`.
- [ ] **Step 4: Run the five files.** Expected: all pass.
- [ ] **Step 5: Commit** ("Accept tiff_angles, refuse a setting given twice, and try MAAP's login again").

---

### Task 2: A failure stays where it happens

**Files:** Modify `bpsrun/runner.py` (Context), `bpsrun/l1run.py`, `bpsrun/l1crun.py`, `bpsrun/tiffrun.py` (`_made` and
the last export), `bpsrun/__main__.py`. Test: `tests/test_l1run.py`, `tests/test_l1crun.py`, `tests/test_tiffrun.py`,
`tests/test_cli.py`.

**Interfaces (produced):**
- `runner.Context.full: bool = False` (last field): the disk is full, so BPS does not start again.
- `l1run.NOT_TRIED: dict[str, str]`: `stack`: `Not tried, because BPS made nothing of the first two stacks from ESA's
  L1A.`, `pass`: `Not tried, because BPS made nothing of the first two passes.`, `disk`: `Not tried, because the disk
  is full.`
- `l1run.unexpected(ctx, what: str, e: Exception) -> str`: the traceback goes to the log; ENOSPC and EDQUOT set
  `ctx.full` and give `The disk is full.`, everything else `<type>: <text>`.
- `l1run.guarded(ctx, failed: dict, step, *args)`: `step(*args)`. With `ctx.full` the step does not start and the
  answer is `failed` with `NOT_TRIED["disk"]`, after an exception `failed` with `unexpected(…)`. A failed result whose
  message holds `No space left on device` (BPS's own) sets `ctx.full`.
- `l1run.export(ctx, products) -> None`: zips those that are still folders, one by one. With `ctx.full`, or from an
  OSError on, the folders stay for the export at the end of the job.
- `l1run.run_units(ctx, order: list[str], fetch, make, stacks=()) -> dict[str, dict]`: what `make` gives for each unit,
  in this order. `fetch(uid) -> str | None` downloads and returns why it failed. `make(uid, err, prefetch_next) ->
  {"results": [...], "info"?: {...}}`; with `err` it starts no BPS and gives what an earlier run finished, else the
  failed results with this text. `stacks` are the units made from ESA's L1A; the others are passes.
- `l1crun.overlapping(dates: list, footprint) -> list`: the dates that overlap one of them by `OVERLAP_MIN`: the one
  that most of them do, the first of equals. A date without a footprint overlaps.
- `l1crun.stack_memory(ctx, uid, c) -> str | None`, in place of `check_stack_memory`: why the heaviest stack of this
  unit does not fit, with today's text.
- `plan["passes"][pid]["cycles"][i]["skip"]: list[int]` (optional): the frames that `run_pass` leaves out on this date.

How `run_units` works:

1. Stacks come before passes. One download runs ahead, today's prefetch, but only after BPS has made something of an
   earlier unit, or when `make` calls `prefetch_next`.
2. A failed download, also one with an unexpected error, goes to the end of the list and is tried once more. Then
   `make` gets its reason.
3. An error that leaves `make` gives `make(uid, unexpected(…), None)`, and counts as a unit of which BPS made nothing.
4. A unit counts as made when one of its results is done or none failed. After two stacks without a product nothing
   else is tried, after two passes no other pass, and with `ctx.full` nothing. The others get `make(uid, NOT_TRIED[…],
   None)`, after a download of theirs that still runs has ended.
5. On the service (`ctx.export`) a unit that failed loses its downloads, after its last try.

What else changes:

- `run_l1` and `run_l1c` have no gates any more. In `run_l1c`, `fetch` looks first whether the unit is done, then at
  its memory, then downloads. L0 that MAAP refuses is that pass's reason, with today's text (`L0_REFUSED`).
- `run_pass`: every framing, every L1 run, and in `l1crun` every stack, goes through `guarded`. The log says `<pass>
  frame 017: covered by <what has it>`. The pass marker holds the skipped frames per date as `"skip": [[cycle, frame,
  …], …]`.
- `run_pass` exports with `export`, `run_l1c` after each unit (not with `tiff_only`), `run_tiff` at its end. `_made`
  hands on `ctx` itself, no copy with `export=False`. A pass that has failed loses its L1 products on the service once
  its stacks are made.
- `_pass`: every failed L1 run is a target of its own, also when only its date drops out of a stack that is made (so
  `tiffrun._made` adds no targets for `dropped_dates` any more). `dropped_dates` lists `{"date", "why"}` of every date
  that is not in its stack; one that was made and overlaps too little says `It overlaps the other dates by less than
  0.7 (ESA's rule).` and is no failure. A frame with too few dates is a failed stack only if one of its dates failed,
  else it is in `left_out`, as today. When dates were lost by overlap its reason goes on: `a stack needs 2 to 8 dates:
  2 could be made, and no more than 1 of them overlap enough`.
- `__main__`: when `ctx.full` is set after `run_all`, the job deletes the downloads and the work folder on the service
  (as the handler of a full disk does; both use one function), and then logs today's advice for the service or for a
  local run.

- [ ] **Step 1: Write the failing tests** (contexts `l1ctx`, `l1cctx` and `l0ctx`; the stand-in for BPS fails on the
  text in `STUB_FAIL`, `count()` lists the processors that ran)

| Test | Asserts |
| --- | --- |
| test_l1run `a_failed_first_pass_leaves_the_second` | One unit of P1 fails: its reason, P2's four units done, exit 2 |
| `two_passes_without_any_product_end_bps` | A third pass: `NOT_TRIED["pass"]`, never downloaded, exit 1. When only one of the first two makes nothing, the third is made. A third pass that an earlier run finished counts as done |
| `a_failed_download_is_tried_once_more_at_the_end` | P1 fails once: P2 is made first, then P1, exit 0. Twice: two calls of `_download`, P1's reason, exit 2 |
| `l0_that_maap_refuses_leaves_the_others` | P1's RAW_0S gives HTTP 403: `L0_REFUSED` as P1's message, P2 done, exit 2 |
| `an_unexpected_error_stays_in_its_unit` | `_unit` raises ValueError for one frame and date: `ValueError: <text>`, the traceback in the log, the others done. The same in `_framing` |
| `a_full_disk_stops_bps_and_keeps_the_results` | `_unit` raises OSError 28 for the third unit: two done, `The disk is full.`, then `NOT_TRIED["disk"]`; P2 is not downloaded; `ctx.full`; exit 2. The same when BPS's message holds `No space left on device` |
| `failed_units_leave_no_downloads_on_the_service` | With `export` P2, the last pass, fails: `inDir/L0/P2` is gone. Without, it stays |
| `a_pass_skips_the_frames_that_esa_has_of_a_date` | `skip: [17]` on the first date: `F017_C01` is not made, the three others are; the marker holds `[[1, 17]]`; a run without `skip` makes the fourth |
| test_l1crun `stacks_come_first_and_a_failure_leaves_the_others` | Order S1, S2, P1, P2. With S1 failed, and with one of P1's stacks failed: the others done, exported when `export`, exit 2 |
| `two_stacks_without_a_result_end_bps` | S1 and S2 fail: `count() == ["STA", "STA"]`, both passes `NOT_TRIED["stack"]`, exit 1 |
| `a_stack_that_needs_too_much_memory_is_left_out` | Today's text as S1's or P1's message, nothing of it downloaded, the others done, exit 2; at exactly the needed MB it is made |
| `a_date_that_overlaps_too_little_drops_out` | Three dates, one with half the ground: a stack of two, the third in `dropped_dates`, exit 0, the pass marker is there. Of two halves the newer one stays |
| `an_error_in_a_stack_stays_there` | `sta` raises for one of P1's stacks: that one failed, exit 2 |
| `a_failed_pass_leaves_no_l1_products_on_the_service` | With `export`: P1's folders in `L1` are gone, its done stacks are zipped |
| test_cli `a_full_disk_in_a_run_ends_with_the_results` | On the service: exit 2, the products of the finished units in `products`, `inDir/L0` and the work folder gone, the advice in `run.log`. In a local run: the other advice, the downloads stay |

Tests that change, because the first unit no longer stops the job or the order is new: test_l1run
`a_failed_first_pass_stops_the_run`, `refused_l0_names_the_account_problem` (both replaced above),
`an_error_in_a_later_frame_keeps_the_products_exported_so_far` (no exception, the same 6 zips),
`frames_covered_by_l1a_are_not_processed` (the log's text); test_l1crun `stacks_of_pass_groups_by_frame…` (frame 19
makes a stack of two dates), `memory_below_the_largest_forecast_is_refused`, `a_pass_counts_33_s_frames`,
`units_run_in_gate_order`, `a_failed_first_l1a_stack_stops_the_run`, `a_failed_first_pass_stops_the_run`,
`a_failed_download_of_a_first_unit_stops_the_run`, `a_failed_l1_date_drops_out_of_its_stack` (the date is a target,
exit 2 also with 3 cycles), `the_next_unit_downloads_while_bps_stacks`, `l1c_report_lists_starts…`,
`a_rerun_with_another_aux_pps_remakes_deleted_l1`, `a_frame_left_out_after_l1_is_logged` (the reason's text);
test_tiffrun `a_failed_first_pass_stops_the_run` (now a hole, exit 2), `a_second_area_over_the_same_folder…` (no
RunError), `a_date_that_drops_out_of_its_stack_is_named` (the target has `inputs`),
`a_full_disk_while_bps_products_are_zipped_loses_nothing` (no exception, `export_outputs` still gives 12).

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `choose_aux`, `choose_pps`, `check_l1_resources` and `check_fnf` stop the run as today.
- [ ] **Step 4: Run the four files.** Expected: all pass.
- [ ] **Step 5: Commit** ("Keep a failure in L1 and L1C runs to its own pass, stack or date").

---

### Task 3: The third file

**Files:** Modify `bpsrun/geotiff.py`, `tests/tiffcheck.py` (`tests/test_geotiff.py` finds every `check_*` by itself).

**Interfaces (produced):**
- A request with `"files": {"angles": path}` alone gives one file of two bands, `incidenceAngle`
  (`geometry/incidenceAngle`) and `gammaNought` (`radiometry/gammaNought`), on the grid of the request. Tags:
  `CONTENT`: `BPS's incidence angle and gamma nought table`, `UNITS`: `degrees; factor`, `VALUES`: `BPS's tables,
  linear between their points, at the BPS sample that the other files show`; the others as today.
- In this request a product that cannot be read makes the answer `{"ok": false, "error": "<id>: <why>", …}`: the other
  files show it.
- Every answer's `products[]` gain `rfi_corrected`: `true` or `false` from the annotation's `<rfiCorrectionFlag>`,
  `null` when it has none.

Each product is warped alone, with a band of its image that says where the product has data. There the tables of the
newest product count, also where they are empty. Between their points they are interpolated on the image's lines and
samples (for L1B on its ground range columns), before the warp takes the nearest sample.

- [ ] **Step 1: Write the checks.** The helper `run` gets the wanted files as a parameter and compares the tags with
  the texts above. The crops in `tests/fixtures/tiff` hold both tables of a real product.

| Check | What it asserts |
| --- | --- |
| `angles` | L1A, L1B and L1C: data exactly where `abs` has data; each value is the table's, interpolated at the line and sample that `HH` and `HV` of `abs` show, within 1e-4 of it, and between two points it differs from both |
| `angles_of_the_product_on_top` | Two products that overlap, one with 10 degrees more: each pixel has the tables of the product that `VV` of `abs` names, also at the faded borders of L1C |
| `angles_with_empty_nodes` | Points of -9999 in one table: empty in that band only, `abs` as without them |
| `angles_without_tables` | The newer product has none of the two: ok, its pixels are empty, the older one shows only beside it |
| `angles_of_a_damaged_product` | An annotation cut in half: the answer above, no file |
| `interference` | `true`, `false` and `null`, in the answers for `abs` and for `angles` |

- [ ] **Step 2: Run them and see them fail:** `pytest tests/test_geotiff.py -k "angles or interference"`.
- [ ] **Step 3: Implement** from the trial.
- [ ] **Step 4: Run `tests/test_geotiff.py`.** Expected: all pass with the five BPS versions (19 checks, 95 tests).
- [ ] **Step 5: Commit** ("Draw BPS's incidence angle and gamma nought table on the pixels of the area").

---

### Task 4: One run for ESA's products and BPS's

**Files:** Modify `bpsrun/tiffrun.py`, `bpsrun/__main__.py`. Test: `tests/test_tiffrun.py`, `tests/test_cli.py`.

**Interfaces:**
- Consumes: Task 2's `unexpected`, `NOT_TRIED`, `export`, `ctx.full`; Task 3's request and `rfi_corrected`. In
  `plan["tiff"]["units"]` a unit with a `product` is ESA's, one without is made by BPS.
- Produces: `tiffrun.WHOLE = .99`; `tiffrun.step(ctx, request, name="TIFF") -> dict` (log `logs/<name>.log`), which
  tests replace; the plan key `no_bps: str` (never saved): why BPS cannot run here; in the report `tiff.partial: bool`
  and `tiff.products[].rfi_corrected`.

What `run_tiff` does, in order:

1. Downloads ESA's products. A failed one is noted, and the others go on. A full disk or another unexpected error
   counts as a failed download; after a full disk the rest is `NOT_TRIED["disk"]`.
2. Runs BPS if the plan needs it, except with `ctx.full`. An error that stops BPS as a whole (`RunError`,
   `PreflightError` or an unexpected one) becomes the failed target `BPS` with its text if the plan has units of ESA,
   else it leaves the job as today. `plan["no_bps"]` gives the same target. A stack left out for too few dates is a
   failed target only if `plan["starts"]` names it; the others appear only in the tag `LEFT_OUT`, as today.
3. Tries the failed downloads once more. What still fails is a failed target `<id>` with `Could not download <reason>.
   If ESA has replaced this product, run again with refresh_plan=true.`
4. Draws the first two files, as today. Without any product: `No product could be downloaded or made.`, or today's `BPS
   made no product over the area of interest.` when the plan has no unit of ESA.
5. Names them by what they hold: `…_ESA_abs.tiff`, `…_BPS4.5.0_abs.tiff` or `…_ESA_BPS4.5.0_abs.tiff`, with `_partial`
   after the maker when less than 99% of the area has data or a target failed. Then the message goes on: `87.3% of the
   area has data. The files are partial: what failed is listed below.`, or `… The files are partial: there is no data
   for the rest.` when nothing failed (`The file is partial: …` for L1B). The tag `BPS_VERSION` of a mixed file is
   `4.5.0 for what this job made. ESA made the other products`.
6. With `tiff_angles`, once those files have their names and the report is saved: a second `step` with
   `name="TIFF_angles"`, `files: {"angles": <name>_angles.part}` and only the products that were drawn. Done:
   `<name>_angles.tiff` joins the products of the target. Failed: a failed target `<name>_angles` with the error, and
   the first two files stay.
7. Deletes ESA's downloads of this run, only when nothing failed and without `keep_l1c`. Logs the products without
   BPS's correction (`Without BPS's correction of radio interference: <id>, <id>`) and a share more than 1% of the area
   below the plan's (`Only 92.1% of the area has data, but the plan said 97.4%. Very steep mountains can leave
   holes.`).

`timings.seconds` has `download` too, and `tiff` counts both steps. `__main__`: when `bps_needs()` refuses the machine
and the plan has units of ESA, the job warns `BPS cannot run here, so only what ESA made is delivered: <reason>` and
goes on with `plan | {"passes": {}, "l1a": {}, "no_bps": <reason>}`; with `plan_only` it ends with 0.

- [ ] **Step 1: Write the failing tests** (`test_tiffrun.py`; `mixedctx(out)`: `l0ctx`'s two passes and `esactx`'s two
  products of August and October in one plan; the stand-in `Step` takes the third argument)

```python
def test_products_of_esa_and_of_bps_make_one_file(mixedctx, step):
    ctx = mixedctx()
    rep = run_all(ctx)
    old, new = ids(ctx)
    assert names(step) == [old, new, *UNITS]  # oldest first; BPS's by the folder of their unit
    assert step.asked[0]["tags"] == {"BPS_VERSION": "4.4.5 for what this job made. ESA made the other products"}
    (t,) = rep["targets"]
    assert (t["id"], t["status"], rep["exit_code"]) == ("L1A_N0915_W07965_20260813_20261030_ESA_BPS4.4.5", "done", 0)
    assert [p["made_by"] for p in rep["tiff"]["products"]] == ["this job"] * 4 + ["ESA"] * 2
    assert len(rep["made"]) == 4 and rep["bps_version"] == "4.4.5" and rep["tiff"]["partial"] is False
    assert not list((ctx.in_dir / "ESA").iterdir()) and saved(ctx) == rep
```

| Test | Asserts |
| --- | --- |
| `a_product_that_cannot_be_downloaded_is_tried_again_and_left_out` | HTTP 404 for October's product. Back after BPS has run: drawn, exit 0, no `partial`. Still 404: `…_ESA_BPS4.4.5_partial`, status `done`, the target and the entry of `LEFT_OUT` with step 3's text, exit 2, August's download still there |
| `esas_part_is_delivered_when_bps_cannot_start` | `choose_aux` raises PreflightError, RunError or ValueError, and `no_bps` in the plan: `…_20260813_20261024_ESA_partial`, the target `BPS`, exit 2 |
| `without_esas_part_what_stops_bps_stops_the_job` | The same three errors leave `run_all` |
| `a_full_disk_during_a_download_leaves_bps_out` | OSError 28 for October's product: `The disk is full.` for it, `NOT_TRIED["disk"]` for `BPS`, August's is drawn, exit 2 |
| `nothing_at_all` | No download and no BPS: step 4's text, 4 failed targets, exit 1, `step` not called |
| `less_than_the_whole_area_is_partial` | Share .985: `…_ESA_partial`, `98.5% of the area has data. The files are partial: there is no data for the rest.`, exit 0; .99: neither |
| `a_planned_stack_without_enough_dates_counts_as_failed` | Its id in `plan["starts"]`: a failed target, `partial`, exit 2; else only in `LEFT_OUT`, exit 0 |
| `the_third_file_is_made_after_the_other_two` | The second request's files, products (without a skipped one) and name; the saved report then lists two files, at the end three |
| `when_the_files_fail_bpss_products_are_delivered` | The step fails: BPS's four products are done and exported, ESA's downloads stay, exit 2, no second `step` |
| `a_failed_third_file_leaves_the_first_two` | The target `<name>_angles`, exit 2, no `.part`, ESA's downloads still there |
| `what_the_log_says_of_the_files` | Both lines of step 7, and neither when nothing applies |
| test_cli `esas_part_is_delivered_where_bps_cannot_run` | `with_plan` and a mixed plan, 4 GB of memory: the warning after the plan, a `partial` file, the target `BPS`, exit 2; with `plan_only=true` exit 0 |

Tests that change: test_tiffrun `products_made_from_l0_are_drawn` (`download` in the timings),
`a_frame_without_its_l1b_product_counts_as_failed`, `a_product_that_cannot_be_placed_is_named`,
`a_product_of_bps_that_cannot_be_placed_is_delivered`, `a_failed_first_pass_stops_the_run`,
`a_later_failure_leaves_a_hole`, `a_date_that_drops_out_of_its_stack_is_named` (all: `partial`),
`a_product_that_cannot_be_downloaded_stops_the_run` (replaced above); test_cli
`a_full_disk_drops_esas_products_to_save_the_report` (the job ends by itself with 1, the report says `The disk is
full.`, `inDir/ESA` is gone).

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `runner.exit_code` and `intellect._done_products` stay as they are.
- [ ] **Step 4: Run both files.** Expected: all pass.
- [ ] **Step 5: Commit** ("Join ESA's products and BPS's in one run, and say when files are partial").

---

### Task 5: L0 passes that give nothing, and why nothing was found

**Files:** Modify `bpsrun/l0plan.py`, `bpsrun/l1cplan.py`, `bpsrun/tiffplan.py` (two constants move). Test:
`tests/test_l0plan.py`, `tests/test_l1cplan.py`, `tests/test_cli.py`.

**Interfaces (produced):**
- `l0plan.NEAR_KM, FAR_KM = 5, 18`, moved from `tiffplan`.
- `find_l1a(…)["groups"][…]["direction"]`; its tile boxes are 0.2 degrees wider on each side, so that it also sees the
  frames beside the area.
- `find_passes(…)["other"]: set[str]`: the phase letters of the L0 items of another phase whose footprint touches the
  area. It logs `Looking at pass <pass> (2 of 9)` before the auxiliary files of each pass. The set is in no plan.
- `l0plan.gives_nothing(groups: dict, ps: dict, aoi) -> bool` and `l0plan.drop_useless(passes, groups, aoi) ->
  list[str]`, which takes the useless passes out of `passes` and returns for each `Pass <pass> left out: its images lie
  beside the area.` Both planners add these lines to their warnings, and neither calls it with `force_l0`.
- `l0plan.reasons(found: dict, more: list[str] = []) -> str`: `more`, then what `found` (`left_out`, `other`,
  `dropped_ids`) says, one sentence each and only when it applies: `Not usable: <pass> C05 (no AUX_TEC), ….`, `There is
  INTERFEROMETRIC data there: try mission_phase=INTERFEROMETRIC.`, `2 product names were not understood, for example
  <id>.` (`1 product name was not …`). When there is none: `Try another mission_phase or global_coverage, and check
  that the coordinates are lon lat.`

A pass gives nothing when no frame that ESA has of it, that its slices make (slice n makes frames 5n - 4 to 5n) and
that the plan does not skip touches the area, and when its raw outline over the area, counted 5 km longer to the north
and south, lies on or within 18 km beside ESA's frames of the same swath, major cycle and direction.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
| --- | --- |
| test_l0plan `a_pass_beside_the_area_is_left_out` | ESA's frames of the pass end 1 km west of the area, the raw outline ends 17 km east of them: not in the plan, the warning's line. The pass stays when the outline ends 19 km east of them, with `force_l0`, with no L1A at all, and with frames of the other direction only |
| `a_pass_with_a_frame_over_the_area_stays` | Also when that frame touches only a corner; a frame of a slice that the pass does not have does not count |
| `a_pass_whose_frame_esa_lacks_stays` | ESA has the frames to the north and south, not the one over the area, whose neighbours reach 3 km into its place |
| `only_passes_beside_the_area` | PlanError `No TOMOGRAPHIC L0 pass gives an image of the area of interest for global_coverage 1: they all lie beside it. With force_l0=true they are processed anyway.` |
| `why_no_l0_was_found` | Each sentence of `reasons` after today's message, and the last one alone |
| `a_pass_is_named_while_it_is_looked_at` | The line per pass, in order |
| test_l1cplan `a_pass_beside_the_area_makes_no_stack` | The pass is left out with its line; a stack that only it could make is skipped with today's reason |

Tests that change: in test_l1cplan `a_pass_covered_by_l1a_in_full_is_not_planned`, `l1c_estimates`,
`stack_dates_of_l1a_stacks_and_passes`, `l1c_limits_count_only_units_without_a_marker`, `a_pass_marker_counts_only…`
and `l1c_disk_check_counts_only…` use an L1A 0.05 degrees beside the area, which now makes their pass useless.
`two_units` and the others take an L1A that lacks the north of the area (`box(-79.9, 6.0, -79.4, 9.12)`), and one
assertion stays: with `beside(0.05)` no pass is planned. In test_cli the L1A of the fixture `l1c_catalogue` flies in
the other direction (`sat:orbit_state`), so that its passes stay.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement**, with the trial's `gives_nothing`, which was tried on 2,900 real passes.
- [ ] **Step 4: Run `test_l0plan.py`, `test_l1cplan.py`, `test_plan.py`, `test_tiffplan.py` and `test_cli.py`.**
  Expected: all pass.
- [ ] **Step 5: Commit** ("Leave out L0 passes that give no image of the area, and say why nothing was found").

---

### Task 6: Which images, and what BPS adds

**Files:** Modify `bpsrun/tiffplan.py` (from its start to `decide`). Test: `tests/test_tiffplan.py`.

**Interfaces:**
- Consumes: Task 2's `l1crun.overlapping`, Task 5's constants and `find_passes(…)["other"]`.
- Produces: `COVERED = .999` (now only for the text), `ADDS, GAIN = (.001, 50), (.01, 500)` (share of the area, and at
  most this many km²), `OLD, ONE_WAY = timedelta(days=60), timedelta(days=180)`; `least(aoi, limit) -> float` in square
  degrees; `covers(units, aoi) -> bool`: no more than `ADDS` is missing; `share` and `choose` as today.
- `decide(cfg, search) -> dict`, which logs `Searching the catalogue for L1A products over the area` before each level:
  `units` (oldest first), each with its `level`; `level`: the levels of the units in the order of the search, joined
  with ` and `; `shares`: `[(level, share of the area after this level, or None when L0 adds no ground)]`; `all`: the
  whole pool; `found`: the answer of `find_passes` if a unit is of level `L0`, else None; `l1a` as today; `records`:
  ESA's L1A records around the area (for L1C always read); `other` and `left_out` as `reasons` reads them;
  `dropped_ids`. Units of level `L0` have `skip: set[int]`: the frames over the area that BPS must not make.

The rules are the spec's 4.1 and 4.2. What the tests do not fully pin:

```python
def _late(chosen, units, aoi, limit): ...
    # from the newest chosen unit down: the ground that it shows and on which any of units is more than limit newer;
    # True when these grounds together are more than GAIN
def _join(units, aoi): ...
    # today's: the newest date of each pass, newest pass first, that shows ADDS or more of new ground. Then, one at a
    # time, the older date that fills most of what is missing (at least ADDS), else the one that shows most ground where
    # the others are more than OLD older (more than GAIN). Then today's removal of units that the others cover, oldest
    # first; one stays also where the others show only images more than OLD older on more than GAIN
def choose(units, aoi): ...
    # the newest acquisition that covers the area alone, if not _late by OLD; else each direction joined, if not _late by
    # ONE_WAY: of those that cover the area the one with the newer unit; else the better of them, or both directions
    # joined where that shows at least GAIN more or no direction is left
```

A level's units join the pool only if they bring ground (`ADDS`) that the pool lacks, a pass's own ground counted with
its full footprints, and together more than `GAIN`, or when nothing above gives anything. L0 is looked at with one
search of its footprints first; `find_passes`, with its hundred requests, runs only when that can add more than `GAIN`.
The outline of raw data loses 3 s at each end where ESA has no L1A of it.

- [ ] **Step 1: Write the failing tests** (`unit(name, day, from x, to x)` on an area of one degree; `levels(d)` lists
  the level, pass and frame of the chosen units)

| Test | Asserts |
| --- | --- |
| `one_pass_alone_gives_way_to_an_image_more_than_60_days_newer` | A (day 1) covers all. B from .5 on: day 61: A; day 62: A, B. B from .991: A; from .989: A, B. With C (day 50) covering all too: C |
| `one_direction_gives_way_to_an_image_more_than_180_days_newer` | A (day 1) and B (day 2) ascending, D descending to .6: day 181: A, B; day 182: B, D; D to .009: A, B. With E (day 1, descending, the rest): E, D |
| `an_earlier_date_is_added_where_the_others_are_much_older` | A (day 100, to .4), B (day 1, from .3), an earlier A to .7: day 61: B, A100; day 62: B, A62, A100; to .409: B, A100 |
| `a_product_that_the_others_cover_stays_where_they_are_much_older` | A (day 1) to .55, C (day 5) from .5, B .3 to .5: day 61: A, C; day 62: A, C, B |
| `a_very_large_area_counts_ground_from_50_and_500_km2` | `least` of the one degree area .001 and .01; of 10 x 10 degrees 50 and 500 km² |
| `a_stack_is_made_of_the_set_with_the_newest_date` | Dates 1 to 4 of BPS 4.4.5, 5 to 7 of 4.5.0: 5 to 7. With 1 to 5 of 4.4.5: 1 to 5, because two dates make no stack |
| `bps_stacks_only_the_frames_that_esa_lacks` | ESA's L1C has frame 5, its L1A frames 5, 6 and 7 (beyond the area): `ESA's L1C` 5, `stacks from ESA's L1A` 6, share .999 or more |
| `l0_fills_what_esas_l1a_leaves` (real, case 1 with S1's L1A alone) | `ESA's L1A and L0`: S1's two products, S2 and S3 from L0, .999 or more |
| `an_older_l1c_keeps_a_newer_stack_away` | ESA's L1C covers the area, L1A has three newer dates: ESA's L1C, no search of L0 |
| `force_l0_makes_everything` | Level `L0`, `skip` empty |
| `each_level_is_named_while_it_is_searched` | For L1C the lines of L1C, L1A and L0, in this order |
| `a_level_above_that_covers_the_area_ends_the_search` (real) | Sulawesi at L1C: no request to `BiomassLevel0` |

Tests that change (their new form is in the trial's `test_tiffplan.py`):
`l1a_that_covers_part_of_the_area_is_set_aside` (replaced above), `a_stack_never_mixes_baselines_or_bps_versions`,
`a_level_below_must_add_more_than_a_hundredth…`, `dates_that_make_no_stack_do_not_hide_the_level_below`,
`a_stack_from_l0_has_the_frames_and_the_guess…`, `esas_products_cover_the_area` (6 searches for L1C) and the one on
`shares` of stacks that only look wider.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** from the trial. Until Task 7, `build_tiff_plan` needs to serve plans of one level only.
- [ ] **Step 4: Run `tests/test_tiffplan.py`, `tests/test_plan.py` and `tests/test_cli.py`.** Expected: all pass.
- [ ] **Step 5: Commit** ("Choose from ESA's products and what BPS can add, and no image much older than another").

---

### Task 7: The plan for both makers, its limits and its text

**Files:** Modify `bpsrun/tiffplan.py` (from `_product` to its end). Test: `tests/test_tiffplan.py`,
`tests/test_plan.py`, `tests/test_cli.py` (its hand-made plan of Task 4 gets the new keys).

**Interfaces:**
- Consumes: Task 6's `decide`, Task 5's `reasons`.
- Produces, in the plan: `tiff.units[].level`; `tiff.shown`: direction to the share of the area that it shows, the
  newest on top; `tiff.as_l1a`: `[first, last]` date that `desired_output=L1A` would show, where ESA's L1A covers the
  area as well as this L1C, else None. `passes`, `l1a` and `starts` hold only what BPS makes.
  `passes[pid]["cycles"][i]["skip"]` (L1A, L1B) or `passes[pid]["skip"]: {frame: what has it}` (L1C) hold the frames of
  `skip`, and `est_runs` counts none of them. `starts` says `ESA has no L1C of it`, or for L0 `ESA has neither an L1C
  nor enough L1A dates of it` or `force_l0`.
- `tiffplan.estimates(plan) -> dict`: the plan's `estimates`, now without the files, plus these: `file_gb`, their disk
  and their time. So `tiff_angles`, which a saved plan takes from the present inputs, counts: half as many bands as
  another file. ESA's products and BPS's work are added up in both, and in `check_tiff_limits`.

New lines of `format_tiff_plan`, in this order, each when it applies:

```
GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A and what BPS 4.5.0 makes from L0
Images from 2026-12-01 to 2026-12-13, baseline 02, made with BPS 4.4.5 and 4.5.0     (Image of 2026-12-13, …)
Ascending images show 34% of the area, descending ones 66%: on forested hills they can lie about 100 m apart
Looked at, in this order: ESA's L1A 57.3%, with L0 100.0%
  2026-10-24 S2_G01_M05_T029 F002, ascending: <product id> (ESA, BPS 4.4.5)
  2026-12-13 S1_G01_M06_T013 F309, ascending: BPS 4.5.0 makes it from 7 dates since 2026-11-25 (ESA's L1A, baseline 02)
  2026-12-13 S1_G01_M06_T013 L0 frame 62, ascending: BPS 4.5.0 makes it from 7 dates since 2026-11-25 (L0)
  2026-12-21 S2_G01_M06_T036 L0 frame 31, descending: BPS 4.5.0 makes it from <RAW_0S id>
About 1 stack. ESA's own stacks usually follow one to three weeks after their last date
desired_output=L1A needs no BPS here and shows images of 2026-12-13.                 (from … to …)
Warning: some images are of baseline 01, which has more faults than 02
```

The baseline names only ESA's products and stacks from ESA's L1A. The line about ESA's own stacks belongs to stacks
from ESA's L1A. The one about L1A shows when BPS must run or when L1A's last date is newer. Everything else stays as in
the plan of 22 Dec. A plan without any unit: today's message, then `reasons`, for L1C first with `ESA's L1A has at most
2 dates of a frame there, and a stack needs 3 to 7: try desired_output=L1A.` or `ESA's L1A there was taken in an orbit
drift, and such dates make no stack: try desired_output=L1A.`

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
| --- | --- |
| `the_plan_of_esas_stacks_and_bpss` | Task 6's frames 5 and 6: `l1a` and `starts` hold only frame 6, `passes` is empty, one unit with and one without `product` |
| `an_l0_slice_makes_only_the_frames_that_esa_lacks` (L1A, L1B, L1C) | ESA has frame 5 of the date: `skip` `[5]` in the entry, for L1C `{"5": "ESA's L1C"}` in the pass and `starts` only for frame 4; `est_runs` without it |
| `a_frame_that_brings_no_ground_is_not_made` | ESA's L1B of another flight has the south: frame 5 skipped, 1 run, share .999 or more |
| `the_text_of_a_file_of_both_makers_and_directions` | The first four lines above and `Passes, the newest on top:`; no line `bps_version=…` |
| `the_text_warns_about_baseline_01` | With ESA's product of baseline 01, not with L0 of 01 |
| `the_reasons_why_nothing_was_found` | Two dates; three dates of an orbit drift; the other phase; one and two names not understood |
| `the_third_file_counts_as_half_a_file` | Case 1: `file_gb` 1.25 times as large, `Files: 3 of 18373 x 2816 pixels, about 0.9 GB`; a saved plan with `tiff_angles` switched on says so without a search |
| `the_dates_that_l1a_would_show` | Sulawesi: `of 2026-12-13.`; not for case 1, where L1C is as new; with a newer L1A over the whole area, and not over a part of it |
| `limits_count_both_makers` | A mixed plan: ESA's products already in `inDir/ESA` and a finished stack do not count, against `max_download_gb` and the free disk |

Tests that change: those that hold the plan's text, `starts` or `estimates` (their new form is in the trial's
`test_tiffplan.py`), and `test_plan.py::test_a_saved_tiff_plan_is_used_again`.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** from the trial.
- [ ] **Step 4: Run the three files.** Expected: all pass.
- [ ] **Step 5: Commit** ("Plan files of ESA's products and BPS's together, and say what matters about them").

---

### Task 8: The whole job and the README

**Files:** Modify `README.md`, `tests/test_cli.py`.

- [ ] **Step 1: Write the end-to-end tests** with the real `geotiff.py`, as
  `test_tiff_only_from_the_catalogue_to_the_files` does. Where BPS must give a product that can be drawn, one that
  `tiffcheck.py make` writes stands in for it.

| Test | Asserts |
| --- | --- |
| `a_job_with_esas_products_and_bpss` | ESA's L1A has the west of the area, L0 the rest: exit 0, two files `…_ESA_BPS4.4.5_…`, share 1, both makers in the report, no zip in `products` |
| `a_rerun_completes_a_partial_file` | One of two products gives HTTP 404: exit 2, `…_partial_abs.tiff`. The second run in the same folder, with the product back: only that one is downloaded, exit 0, no `partial` in the new names, the old files still there |
| `the_third_file_from_the_catalogue_to_the_files` | `tiff_angles=true` on the service: three files in `products`, three in the report, the token nowhere |

- [ ] **Step 2: Run them; fix what they show.**
- [ ] **Step 3: README.** In "The area as GeoTIFF":
  - the third file: its two bands, the formula of 4.3 (`20 * log10(abs) + 10 * log10(gammaNought)`), that BPS's factor
    counts only the slope across the flight direction and can be negative or huge in very steep terrain;
  - "Which products are used": BPS makes only what ESA lacks, the 60 and 180 days, both directions about 100 m apart,
    the makers in the file name; the `bps_version` of ESA's products gives a mixed file of one version; `force_l0=true`
    for a file of one BPS version;
  - "The plan" with a mixed plan and its new lines; partial files, and that a partial file of an earlier run stays
    beside the complete one;
  - "Reading the values": how to average (square the values, average, then `10 * log10`), L1C against L1A;
  - "If something fails": the table of 4.4, for `L1` and `L1C` too (also in their own sections);
  - large areas: disk, memory and time; beyond 55 degrees of latitude the raw outline can miss ground, and a larger
    area helps.

  Elsewhere: `tiff_angles` in the input table and the service's inputs (enum, `false, true (false)`); a setting given
  twice, empty settings; the passes that `L1` and `L1C` leave out, the date that drops out of a stack; the report's
  keys (`partial`, `rfi_corrected`, `dropped_dates`), the exit codes; the new messages under "Common problems", and
  those that no longer exist taken out.
- [ ] **Step 4: Check every message that the README quotes** against the code (`grep -F` each one). Run
  `tests/test_cli.py`. Expected: all pass.
- [ ] **Step 5: Commit** ("tiff_only with both makers end to end, and the README").

## After the last task

1. A review of the whole branch against the spec, by a fresh reviewer.
2. Old and new planner side by side on ESA's live catalogue (at most three requests at a time): random areas of 30, 50,
   100 and 200 km in Borneo, the Amazon and the Congo, as in the spec's section 3.
3. The built code on the real products that are still on this machine: cases 1 and 2 give the same two files as release
   2026.12.6, and their third file.
4. The pull request. Joseph merges it, makes the release, adds the input `tiff_angles` to the service and tests on MAAP
   (the spec's section 8).
