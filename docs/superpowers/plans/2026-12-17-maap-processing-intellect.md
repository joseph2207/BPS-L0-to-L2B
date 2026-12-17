# ESA MAAP Processing (Intellect) Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The published image runs unchanged as an Insula Intellect processing service: it reads the job's inputs file, finds the resource folders in the work folder, and saves its results into Intellect output folders.

**Architecture:** Three small changes in `bpsrun` (resource lookup, inputs-file fallback, output export behind `INTELLECT_OUTPUTS=1`) plus a two-file Intellect layer in `intellect/` that starts `FROM` the published image. CI builds that layer on top of the CI image and runs it on a fake Intellect work folder.

**Tech Stack:** Python 3.12 standard library (`zipfile`, `shutil`, `json`, `pathlib`), pytest, Docker/BuildKit in GitHub Actions, podman for the local check.

**Spec:** `docs/superpowers/specs/2026-12-17-maap-processing-intellect-design.md`

## Global Constraints

- No new dependencies in the orchestrator env.
- The MAAP token must never be written to an exported file, a log or a message. The inputs file is never exported.
- Env switch: `INTELLECT_OUTPUTS=1` (exact value `"1"`); any other value or absence means no export.
- Output folders: `outDir/products/` (one `<product folder name>.zip` per L2B product of a `done` target, `ZIP_STORED`) and `outDir/report/` (`run_report.json`, `plan.json`, `run.log`, and every `v*/logs/*.log`, flat).
- Fallback inputs file name: `FSTEP-WPS-INPUT.properties` in the work folder, used only when the `WPS_PROPS` file does not exist.
- Resource search order: `RESOURCES_DIR` (default `/home/worker/resources`), `workDir/resources`, `workDir`; folder names `FNF`, `LCM`, `CAL_AB` matched case-insensitively.
- Intellect Dockerfile: `ARG BASE_IMAGE=ghcr.io/joseph2207/bps-multiversion:2026.12.2`, `FROM ${BASE_IMAGE}`, `USER root`, `ENV INTELLECT_OUTPUTS=1`, `COPY workflow.sh /opt/bps/workflow.sh`, `RUN chmod 755 /opt/bps/workflow.sh`, `ENTRYPOINT ["/opt/bps/workflow.sh"]`.
- Test command: `BPSRUN_MANIFEST=/tmp/envs/versions.json BPSRUN_ENVS_ROOT=/tmp/envs /tmp/envs/orchestrator/bin/python -m pytest -q -W error -p no:cacheprovider tests`
- Commit messages end with the two trailer lines `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01Fyttck67kXmkdQTgTci18V`.

## Review Focus

1. Resource folders with mixed-case names (`Fnf`) or only some in lower case: found, not reported missing. Test in Task 1.
2. Both inputs files present: `WPS_PROPS` wins, so a local user is never surprised. Test in Task 2.
3. A run that fails before any report exists (memory, bad input): `report/run.log` is still exported and the exit code stays 1. Test in Task 3.
4. Export after a rerun in the same work folder: existing zips are replaced, no error. Test in Task 3.
5. The export itself fails (disk full, permissions): a message is printed and the run's exit code is unchanged. Test in Task 3.

---

### Task 1: Resource folders in the work folder

**Files:**
- Modify: `bpsrun/preflight.py` (`find_resources`)
- Modify: `bpsrun/__main__.py` (`res_roots` in `_run`)
- Test: `tests/test_preflight.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `find_resources(kind: str, roots: list[Path]) -> dict[str, Path]` keeps its signature; keys stay upper case (`"FNF"`, `"LCM"`, `"CAL_AB"`), values are the real folders (any case).

- [ ] **Step 1: Write the failing tests**

```python
def test_resources_lower_and_mixed_case(tmp_path):
    for n in ("fnf", "Lcm", "cal_ab"):
        (tmp_path / n).mkdir()
    assert find_resources("AGB", [tmp_path / "none", tmp_path]) == {
        "FNF": tmp_path / "fnf", "LCM": tmp_path / "Lcm", "CAL_AB": tmp_path / "cal_ab"}

def test_resources_in_work_folder(env, monkeypatch):  # tests/test_cli.py
    # env fixture puts FNF in work/resources; move it to work/fnf, as Intellect does
    (env["work"] / "resources" / "FNF").rename(env["work"] / "fnf")
    assert go(env, "check") == 0
```

The existing `test_resources_fallback_and_missing` must still pass unchanged.

- [ ] **Step 2: Run them; expect both to fail** (`KeyError`/`PreflightError: Resource folders not found`).
- [ ] **Step 3: Implement.** In `find_resources`, index each root's subfolders by `name.upper()` (skip roots that cannot be listed); in `_run`, `res_roots` becomes `[RESOURCES_DIR or /home/worker/resources, work / "resources", work]`. Add "(upper or lower case)" to the "Expected layout" line of the error.
- [ ] **Step 4: Run `tests/test_preflight.py tests/test_cli.py`; expect PASS.**
- [ ] **Step 5: Commit** `Find the resource folders in the work folder, in any case`.

### Task 2: Inputs file fallback

**Files:**
- Modify: `bpsrun/__main__.py` (`_run`)
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_fstep_inputs_file_is_used(env):
    (env["work"] / "FSTEP-WPS-INPUT.properties").write_text(PROPS)
    assert go(env, "check", props=None) == 0
    assert not (env["work"] / "WPS-INPUT.properties").exists()   # no template written

def test_wps_props_wins_over_fstep(env):
    (env["work"] / "FSTEP-WPS-INPUT.properties").write_text("broken")
    assert go(env, "check") == 0
```

- [ ] **Step 2: Run; expect the first to fail** (returns 1, template written).
- [ ] **Step 3: Implement:** after computing `props`, if it is not a file and `work / "FSTEP-WPS-INPUT.properties"` is, use the latter.
- [ ] **Step 4: Run `tests/test_cli.py`; expect PASS.**
- [ ] **Step 5: Commit** `Read FSTEP-WPS-INPUT.properties when WPS_PROPS is missing`.

### Task 3: Export results into Intellect output folders

**Files:**
- Create: `bpsrun/intellect.py`
- Modify: `bpsrun/__main__.py` (`main`, plus `_out_dir(env) -> Path` shared with `_run`)
- Test: `tests/test_intellect.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `export_outputs(out_dir: Path) -> int` in `bpsrun/intellect.py`: returns the number of product zips written; does nothing (returns 0) if `out_dir` does not exist. Product paths come from `run_report.json` targets with `status == "done"` (`products` items are path strings or dicts with `"path"`). Each zip holds `<product name>/...`. Product folders that no longer exist are skipped. Overwrites existing files.
- `main` calls it through the module (`intellect.export_outputs`, so tests can patch it) in its `finally` when `env.get("INTELLECT_OUTPUTS") == "1"` and the command is not `versions`, prints `Saved N products to outDir/products and the report to outDir/report.`, and on any exception prints `Could not save the Intellect outputs: <error>` without changing the return value. It does not run after `_hard_exit` (Ctrl-C, disk full).

- [ ] **Step 1: Write the failing tests** in `tests/test_intellect.py` (build a fake `out_dir`: `run_report.json` with one `done` target whose product folder holds `a.tif` and `sub/b.xml`, one `failed` target with a product folder, `plan.json`, `run.log`, `v4.4.5/logs/L2A_S1.log`, and an inputs file containing `SECRET123` in the work folder):
  - `test_export_zips_done_products_only`: returns 1; `products/<name>.zip` lists `<name>/a.tif` and `<name>/sub/b.xml`, stored uncompressed; no zip for the failed target.
  - `test_export_report_files_flat`: `report/` holds exactly `run_report.json`, `plan.json`, `run.log`, `L2A_S1.log`.
  - `test_export_never_copies_token`: no exported file contains `SECRET123`, and no `*.properties` is exported.
  - `test_export_twice_replaces`: a second call succeeds and leaves one zip.
  - `test_export_missing_out_dir`: returns 0 and creates nothing.
  - In `tests/test_cli.py`, with `INTELLECT_OUTPUTS="1"` in the env dict:
    - `test_intellect_full_run_exports`: full stub run returns 0; `outDir/products/*.zip` exists (one per `done` tile) and `outDir/report/run.log` exists.
    - `test_intellect_failed_run_still_exports_log`: `memory_gb` returns 8.0; returns 1; `outDir/report/run.log` exists.
    - `test_intellect_export_error_keeps_exit_code`: `intellect.export_outputs` raises `OSError(28, "No space left on device")`; full run still returns 0 and prints `Could not save the Intellect outputs`.
    - `test_no_export_without_switch`: plain full run leaves no `outDir/products` or `outDir/report`.
- [ ] **Step 2: Run; expect failures** (`ModuleNotFoundError: bpsrun.intellect`, missing folders).
- [ ] **Step 3: Implement** `export_outputs` with `zipfile.ZipFile(..., "w", zipfile.ZIP_STORED)` writing files in sorted order, and `shutil.copy2` for the report; hook it into `main` as specified.
- [ ] **Step 4: Run the full test command; expect PASS.**
- [ ] **Step 5: Commit** `Save the results into Intellect output folders (INTELLECT_OUTPUTS=1)`.

### Task 4: Intellect service files, CI check and podman check

**Files:**
- Create: `intellect/Dockerfile` (exact lines in Global Constraints, with a two-line comment on where to paste it)
- Create: `intellect/workflow.sh` (bash, executable: `exec /opt/conda/envs/orchestrator/bin/tini -g -- /opt/conda/envs/orchestrator/bin/python -m bpsrun "$@"`)
- Modify: `.github/workflows/image.yml` (test job, after "Four versions listed")

- [ ] **Step 1: Add the CI step "Intellect service image":** `docker buildx build --builder default --load --build-arg BASE_IMAGE=bpsmv:ci -t bpsmv:intellect intellect`; make a temp work folder with `fnf/` and an `FSTEP-WPS-INPUT.properties` (FH, 4.4.5, INTERFEROMETRIC, baseline 02, coverage 1, a fake token, quoted `aoi`); run `docker run --rm -v "$w:/home/worker/workDir" bpsmv:intellect`; require exit code 1, no `No input file found` and no `Resource folders not found` in the output, and a non-empty `$w/outDir/report/run.log`. (The run stops at the memory check on 16 GB runners, or at the token exchange on bigger ones; both exit 1 after the inputs and resources are found.)
- [ ] **Step 2: Run the same by hand with podman:** build the base image from this branch, build `intellect/Dockerfile` with `--build-arg BASE_IMAGE=localhost/bps-multiversion:<tag>`, run it on a fake work folder; expect the memory message, exit 1, `outDir/report/run.log`, and no template written.
- [ ] **Step 3: Commit** `Add the Intellect service files and check them in CI`.

### Task 5: README

**Files:**
- Modify: `README.md` (new section "Run on ESA MAAP Processing (Intellect)" before "For maintainers"; one line in the intro; in "Release", a line to update the default tag in `intellect/Dockerfile`)

- [ ] **Step 1: Write the section:** service setup (Processor, Empty; paste the two files; tick Executable for `workflow.sh`; Build), the inputs table (ID, type, values or default, required) for the nine inputs in the spec, the two outputs, resources in `/home/worker/workDir/fnf` (`lcm`, `cal_ab` for AGB), required memory (32 GB for FH and FD, 64 GB for AGB) and storage (what the plan reports), updating to a new tag, and a short "For users" part (run with `plan_only=true` first; results in `products`, details in `report`).
- [ ] **Step 2: Check every command and name in the section against `intellect/`, `bpsrun/config.py` `TEMPLATE` and the spec.**
- [ ] **Step 3: Commit** `README: run the image as an ESA MAAP Processing service`.
