# Run the image as an ESA MAAP Processing (Insula Intellect) service — design

Short design, agreed with Joseph on 2026-12-17.

## Intent

The final deployment target is ESA MAAP Processing, which runs on Insula Intellect. Users start BPS from the Intellect job form instead of running Docker themselves. The same image and code serve both uses: a thin Intellect layer adapts inputs, resources and outputs.

## Constraints

- Intellect service sources are text files typed into the service's Sources tab. The minimum is a Dockerfile plus an entrypoint script named by `ENTRYPOINT`. The image is built from the UI. ([Insula docs](https://cgi-italy.github.io/insula/docs/components/intellect/develop.html))
- Literal inputs are written to the job's properties file as `ID=VALUE`. Joseph: inputs are stored under `WPS_PROPS`. The Insula docs name the file `/home/worker/workDir/FSTEP-WPS-INPUT.properties`; the old deployment used `/home/worker/workDir/WPS-INPUT.properties`.
- Outputs: only folders inside `/home/worker/workDir/outDir` named after an output ID are saved.
- Internal resources are in `/home/worker/workDir`, in lower case: `fnf` (and `lcm`, `cal_ab` for AGB). Joseph: "Just read the files from there."
- The old Dockerfile shows the Intellect builder can download from Docker Hub and GitHub. Whether it reaches ghcr.io is not verified.

## Approaches

1. **Thin service on the published image (chosen).** The Intellect Dockerfile starts `FROM ghcr.io/joseph2207/bps-multiversion:<tag>`; two short files in the Sources tab; builds in a minute or two; runs the exact image CI tested. Needs the builder to reach ghcr.io.
2. Paste the whole source (about 20 files: lockfiles, `bpsrun`, templates) and build the conda envs in Intellect. Self-contained, but tedious to keep in sync, slow to build, and the Dockerfile would need a variant without BuildKit features.
3. An Intellect Dockerfile that downloads the tagged source from GitHub and builds the envs. Two files, no ghcr.io, but slow builds and the same BuildKit-free variant. This is the fallback if ghcr.io is unreachable from the builder.

## Design

- **Job form** (Intellect inputs, same names as today): `aoi` (AOI, WKT), `bps_version` (enum 4.4.2, 4.4.3, 4.4.4, 4.4.5), `mission_phase` (enum INTERFEROMETRIC, TOMOGRAPHIC), `desired_output` (enum FH, FD, AGB), `token`, `baseline`, `global_coverage`, `plan_only`, `max_download_gb`. Quoted values and extra keys are already accepted.
- **Inputs file:** read `WPS_PROPS`; if that file does not exist and `workDir/FSTEP-WPS-INPUT.properties` does, read that.
- **Resources:** also look in the work folder itself, and match the folder names `FNF`, `LCM`, `CAL_AB` in upper or lower case. Search order: `RESOURCES_DIR` (`/home/worker/resources`), `workDir/resources`, `workDir`.
- **Outputs**, only when `INTELLECT_OUTPUTS=1`, after every run that got far enough to have an output folder, whatever its exit code:
  - `outDir/products/`: one zip per L2B product folder (`<product name>.zip`). My call: Intellect saves "the content" of the output folder and a product is a folder tree, so one file per product is unambiguous to save and download. Stored, not compressed: the rasters are already compressed.
  - `outDir/report/`: `run_report.json`, `plan.json`, `run.log` and the BPS logs, as flat files.
  - Intermediate L2A data is not exported, to save storage.
  - A failure while exporting is reported and does not change the run's exit code.
- **Service files** in the repo under `intellect/`: `Dockerfile` (`ARG BASE_IMAGE=ghcr.io/joseph2207/bps-multiversion:<tag>`, `FROM ${BASE_IMAGE}`, `USER root` like the old deployment, `ENV INTELLECT_OUTPUTS=1`, entrypoint `workflow.sh`) and `workflow.sh` (execs tini and `python -m bpsrun`). The default tag is the release that contains this change.
- **Tests:** unit tests for the three code changes; CI builds `intellect/Dockerfile` on top of the CI image and runs it on a fake Intellect work folder (inputs only in `FSTEP-WPS-INPUT.properties`, resources in `fnf`), expecting it to get past the input file and resources and to export `report/run.log`. Locally, the same with podman.
- **Docs:** a README section for setting up the service (files, inputs table, outputs, resources, required memory and storage, updating to a new tag) and for users of the job form.

## Non-goals

- Map previews in the Intellect viewer (a GeoTIFF output per product). Possible later.
- Changing how the local Docker use works.

## Left to the builder

Module layout, exact log file naming in `report/`, test names.
