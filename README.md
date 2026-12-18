# BPS multi-version: Biomass L2B maps from a polygon

This Docker image turns a polygon and a few settings into ESA BIOMASS **L2B** products on your own computer: forest height (FH), forest disturbance (FD) or above-ground biomass (AGB). It has BPS 4.4.2, 4.4.3, 4.4.4, 4.4.5 and 4.5.0 inside. You pick one version per run.

You do not need to know BPS, conda or JobOrder files. You write one small text file and run one command. The image finds and downloads the data from the MAAP catalogue, runs BPS, and writes the results to a folder on your computer.

The same image also runs as a service on ESA MAAP Processing, where users fill in a form in the browser instead (see "Run on ESA MAAP Processing (Intellect)").

Image: `ghcr.io/joseph2207/bps-multiversion` (tags like `2026.12.1`, and `latest`).
Code: <https://github.com/joseph2207/BPS-multi-versions>

## What you need

- A computer with **Docker**: Docker Desktop on Mac and Windows, Docker Engine on Linux. **Podman** works too (see "Your first run"). The image runs on amd64 (Intel, AMD) and arm64 (Apple Silicon). arm64 is **experimental** until a validation run matches amd64.
- **Memory**: BPS needs at least 20 GB, and the run stops if Docker has less. Use 32 GB or more for FH and FD, and 64 GB for AGB.
- **Disk**: the plan tells you how much before it downloads anything. A single stack is about 1.5 GB (INTERFEROMETRIC: about 3 products of about 0.5 GB) or 3.5 GB (TOMOGRAPHIC: about 7 products). One AGB block can need about 350 GB.
- A **MAAP account** and its offline token (see below).
- The **BPS resource folders** `FNF`, and for AGB also `LCM` and `CAL_AB`. They are not inside the image. Get them from ESA. `LCM` and `CAL_AB` each hold the unzipped AUX product folder (`BIO_AUX_L2_LCM_...`, `BIO_AUX_CAL_AB_...`).

## One-time setup

### 1. Give Docker enough memory

**Mac**: open Docker Desktop, then Settings, Resources, Memory. Set it to 32 GB or more (64 GB for AGB). Apply and restart.

**Windows**: Docker uses WSL 2. Create or edit the file `%UserProfile%\.wslconfig` and add:

```
[wsl2]
memory=32GB
```

Then, in PowerShell, run `wsl --shutdown` and start Docker Desktop again.

**Linux**: Docker uses the memory of the machine. Nothing to set.

### 2. Pull the image

```
docker pull ghcr.io/joseph2207/bps-multiversion:latest
```

To see which BPS versions are inside, and the tag each one enforces:

```
docker run --rm ghcr.io/joseph2207/bps-multiversion versions
```

You should see five lines, one per version, such as `4.4.5  04.45  ...`. The 4.4.x lines end with the fixes the image adds to that version (see [BPS fixes in this image](#bps-fixes-in-this-image)).

### 3. Make your two folders

```
my-run/            your working folder (you create it)
bps-resources/     the ESA resource folders (you put them here)
├── FNF/
├── LCM/           only needed for AGB, holds BIO_AUX_L2_LCM_<dates>_<version>/
└── CAL_AB/        only needed for AGB, holds BIO_AUX_CAL_AB_<dates>_<version>/
```

The image fills `my-run/` with `WPS-INPUT.properties` (the file you write), `inDir/` (downloads, deleted after each stack unless `keep_l1c=true`) and `outDir/` (results, logs, report).

If you do not want two mounts, put the three folders in `my-run/resources/` instead. The image looks there when `bps-resources/` is not mounted.

**Windows users**: use the WSL 2 route (recommended) and keep both folders in the Linux home, not on `C:\`. It is much faster and avoids disk-space surprises. Steps are under "Your first run".

### 4. Get your MAAP token

1. Sign in to the ESA MAAP portal: <https://portal.maap.eo.esa.int>.
2. Open the page "Using the long lasting token to access and download data" and generate your **long lasting token** (also called the offline token). It is valid for 90 days.
3. You will paste it into `WPS-INPUT.properties` in the next step.

Treat the token like a password. **Do not share `WPS-INPUT.properties`**, and do not paste it into emails, tickets or chats. The program never writes your token to the log, the plan or the report, but the input file itself holds it.

## Your first run

Run this from the folder that contains `my-run/`. Replace `/path/to/bps-resources` with the real path.

**Mac, and Linux** (Linux: also add the `--user` line):

```
docker run --rm -it \
  --user "$(id -u):$(id -g)" \
  -v "$PWD/my-run:/home/worker/workDir" \
  -v "/path/to/bps-resources:/home/worker/resources:ro" \
  ghcr.io/joseph2207/bps-multiversion:latest
```

On Mac, leave out the `--user` line. On Linux it is needed so you can read and delete the files the container writes. Without it, the run stops at once and tells you to add it.

**Windows, recommended (WSL 2)**:

1. In Docker Desktop, open Settings, Resources, WSL integration. Turn on your Ubuntu distro and apply.
2. Open the Ubuntu terminal from the Start menu and make the folders in the Linux home:

```
cd ~
mkdir -p my-run bps-resources
```

Put the `FNF` (and `LCM`, `CAL_AB`) folders in `~/bps-resources`. From Windows Explorer you can reach them at `\\wsl$\Ubuntu\home\<you>\bps-resources`.

3. Run the **Mac, and Linux** command above, with the `--user` line, in that Ubuntu terminal, and change `/path/to/bps-resources` to `$HOME/bps-resources`.
4. Fill in the input file the first run writes. From the Ubuntu terminal, run `cd ~/my-run && notepad.exe WPS-INPUT.properties`. Or, in Windows Explorer, open `\\wsl$\Ubuntu\home\<you>\my-run\WPS-INPUT.properties`.

**Windows, alternative (PowerShell)**: works, but is slower, and downloads are large, so keep plenty of free space on `C:`. These commands are for PowerShell (the blue window). In cmd, use `%cd%` instead of `${PWD}` and `^` instead of the backtick at the end of each line.

```
docker run --rm -it `
  -v "${PWD}/my-run:/home/worker/workDir" `
  -v "C:/path/to/bps-resources:/home/worker/resources:ro" `
  ghcr.io/joseph2207/bps-multiversion:latest
```

**Podman** (for example the ESA MAAP JupyterHub terminal): use `podman` in place of `docker`, and `--user 0:0` in place of the `--user` line. Create `my-run` first:

```
mkdir -p my-run
podman run --rm -it \
  --user 0:0 \
  -v "$PWD/my-run:/home/worker/workDir" \
  -v "/path/to/bps-resources:/home/worker/resources:ro" \
  ghcr.io/joseph2207/bps-multiversion:latest
```

Rootless podman runs root inside the container as your own user, so with `--user 0:0` the run writes to `my-run` as you, and the files belong to you. Without it, the image's own user cannot write to `my-run` and the run stops. `--userns=keep-id` works too, but the first run of each image then waits a minute or more, with nothing printed, while podman copies the image. If podman fails with an error about `slirp4netns`, `pasta` or `/dev/net/tun`, add `--network host`. Podman keeps images in your home folder (`~/.local/share/containers`), so leave about 3 GB free there for the image.

The first time, `my-run/` has no input file. The image writes a template and stops:

```
No input file found. A template was written to /home/worker/workDir/WPS-INPUT.properties (my-run/WPS-INPUT.properties on your computer; if it is not there, the -v ...:/home/worker/workDir line is missing).
Fill in aoi, token, baseline and global_coverage (check the other lines), then run again.
```

That is normal (exit code 1). Open `my-run/WPS-INPUT.properties`, fill it in (next section), and run the same command again.

Always mount the whole `my-run` folder, never just the file. If you mount a file that does not exist, Docker makes a folder with that name and the run stops with a message about it.

## The input file

Each line is `key=value`. Lines starting with `#` are comments. Quotes, spaces around `=` and Windows line endings are fine.

| Key | Required | Example | What it means |
|---|---|---|---|
| `aoi` | yes | `POLYGON((-48.6 -3.4, -48.5 -3.4, -48.5 -3.3, -48.6 -3.3, -48.6 -3.4))` | Your area, as WKT Polygon or MultiPolygon. Order is **lon lat** (EPSG:4326). A self-intersecting polygon is repaired and the run says so. BIOMASS does not acquire over Europe and North America. |
| `bps_version` | yes | `4.4.5` | `4.4.2`, `4.4.3`, `4.4.4`, `4.4.5` or `4.5.0`. 4.5.0 is the newest. It reads only the AUX files made for it, and 4.4.x read only the older ones (see `baseline`). |
| `mission_phase` | yes | `INTERFEROMETRIC` | `TOMOGRAPHIC` or `INTERFEROMETRIC` (`TOM` and `INT` also work). |
| `desired_output` | yes | `FH` | `FH`, `FD` or `AGB`. FD needs INTERFEROMETRIC. |
| `token` | yes | `<paste your MAAP token here>` | Your MAAP offline token. |
| `baseline` | yes | `02` | One or two digits. `2` becomes `02`. The L1C products must have this baseline. For the AUX files, the newest one with this baseline is used, or the newest of another baseline if there is none (`run.log` says so). If the chosen BPS version cannot read that file (BPS 4.4.x cannot read AUX files made for BPS 4.5.0, and 4.5.0 cannot read older ones), the run uses the next newest one it can read, and `run.log` says which. |
| `global_coverage` | yes | `2` | Whole number, 1 or more. FD needs 2 or more, because it compares with the coverage before. |
| `plan_only` | no | `false` | `true` prints the plan and stops. Nothing is downloaded. |
| `keep_l1c` | no | `false` | `false` deletes each stack's L1C download once its L2A is done, to save disk. Rerunning with another BPS version then downloads again. `true` keeps it. |
| `max_download_gb` | no | `500` | The run refuses a plan that needs to download more than this. |
| `refresh_plan` | no | `false` | `true` ignores the saved plan and searches the catalogue again. |

Yes/no values accept `true`, `false`, `yes`, `no`, `1`, `0`. An old `iono_correction` line is ignored with a notice. Any other unknown key gives a warning and is ignored.

Good to know:

- **Tiles**: your polygon selects 1 degree by 1 degree tiles. Each tile it touches gets a full product, including the part outside your polygon. Tile names look like `S04W049`: the lower-left corner of the tile.
- **FD** uses ESA's published FD from the previous coverage. With `global_coverage=1` it is refused.
- **AGB** works on blocks of 3 by 3 tiles on a fixed world grid, and BPS writes one product for each tile of the block. Tiles outside your polygon are included and marked `"in_aoi": false` in the report.
- With **TOMOGRAPHIC**, FH is made by the standard FH processor; the tomographic FH product is not available.

## Check before you commit to a long run

Three extra commands go after the image name. Use the same `-v` lines as above.

```
... ghcr.io/joseph2207/bps-multiversion:latest check
```

`check` takes a few seconds. It reads your input file, finds the resources, checks memory and folders, and tests your token. It downloads nothing.

```
... ghcr.io/joseph2207/bps-multiversion:latest plan
```

`plan` does everything in `check`, then searches the catalogue and prints the tiles, the stacks, the files, the GB to download, the disk needed and the RAM needed. It saves `outDir/plan.json`. It downloads nothing. (`plan_only=true` in the input file does the same.)

```
... ghcr.io/joseph2207/bps-multiversion:latest versions
```

`versions` lists the installed BPS versions.

Run `plan` first for every new area. It stops with a clear message if there is no data, if the download is above `max_download_gb`, or if the disk is too small.

## What you get

```
my-run/outDir/
├── plan.json            what will be done (no token)
├── run_report.json      what happened
├── run.log              full log
└── v4.4.5/              one folder per BPS version, so versions never mix
    ├── L2A/<stack_id>/  intermediate L2A products
    ├── L2B_FH/<tile_id>/    BIO_FP_FH__L2B_*   (when desired_output=FH)
    ├── L2B_FD/<tile_id>/    BIO_FP_FD__L2B_*   (when desired_output=FD)
    ├── L2B_AGB/<central_tile_id>/  BIO_FP_AGB_L2B_*   (when desired_output=AGB)
    ├── joborders/
    └── logs/            one log per BPS call
```

Your results are the files in `L2B_FH`, `L2B_FD` or `L2B_AGB`.

The run is safe to stop and start again. Press Ctrl-C or run `docker stop`: the run stops and says "Stopped. Rerun the same command to continue." Run the same command again and finished work is not redone.

A saved plan is reused when you rerun with the same inputs. Set `refresh_plan=true` if you want a new catalogue search.

### Status of each tile

At the end the run prints one line per tile (or per AGB block) and writes the same to `run_report.json`:

| Status | Meaning |
|---|---|
| `done` | The product was made. Its path is listed. |
| `no_data` | BPS finished with no output, for example no forest, or no stack covers this tile. For FD also: no stack of the tile has a previous FD. Not an error. If every tile is `no_data`, the run says "No product was made". |
| `failed` | Something went wrong. The message says what. A tile is never built from a partial set of stacks, so if one of its stacks failed, the tile is `failed`. |

The report also lists the BPS version and tag, the image tag, commit and lock hash, the BPS fixes in the image (`bps_fixes`), the AUX files used, the timings and your inputs (without the token).

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Every tile is `done` or `no_data`. Also: `check`, `plan` and `versions` succeeded. |
| 2 | Some tiles failed, and at least one is `done`. |
| 1 | Setup, input or plan problem, or every tile with data failed. Also the exit code after writing the template. |
| 130 | You stopped the run (Ctrl-C or `docker stop`). |

## BPS fixes in this image

BPS 4.4.2 to 4.4.5 stop at the very end of L2B FH and L2B FD when a tile has more than one L2A input, which is almost always the case. The error in the L2B log is `could not broadcast input array from shape (601,601,18) into shape (601,601)` (18 is the number of inputs). ESA fixed this in BPS 4.5.0, which the image runs as ESA released it.

When the image is built, it puts ESA's 4.5.0 code for that step into its 4.4.x versions. Only the mask that makes the quick-look PNGs transparent outside the data changes: a pixel is now shown when any input covers it. The measurement and annotation files are made by the unchanged 4.4.x code. `versions`, `run.log` and `run_report.json` list the fixes of the chosen version. The code is in `bpsrun/bpsfixes.py`.

## Common problems

| You see | What to do |
|---|---|
| `Missing required key 'aoi' in the input file.` | Fill in all the required keys. The message names the missing one. |
| `bps_version '4.9.9' is not installed. Choose one of: ...` | Use one of the listed versions. |
| `aoi coordinates are out of range: WKT order is lon lat ...` | You probably swapped latitude and longitude. Write `lon lat`. |
| `desired_output=FD needs mission_phase=INTERFEROMETRIC.` or `... needs global_coverage 2 or more` | FD is only for INTERFEROMETRIC and coverage 2 or more. |
| `Docker has only 15.7 GB of memory; BPS needs at least 20 GB.` | Raise Docker's memory (Mac: Settings, Resources. Windows: `.wslconfig`, then `wsl --shutdown`). |
| `Memory is 24.0 GB; 30 GB is recommended for FH ...` | A warning. The run continues, but may run out of memory. Below 30 GB for FH and FD, and below 64 GB for AGB (Docker's setting; the container sees a little less, which is allowed for), you get this warning. |
| `Folder ... is not writable (Permission denied). On Linux add --user "$(id -u):$(id -g)" ...` | Add the `--user` line (Linux). With podman, add `--user 0:0` instead. If Docker created `my-run` because it did not exist, it belongs to root: delete it, create it yourself, and run again. |
| `Folder ... is not writable (Read-only file system). Remove :ro from the my-run mount ...` | Only the resources mount ends in `:ro`. Remove `:ro` from the `my-run` line. |
| `Resource folders not found. Looked in: ...` | Mount `bps-resources` as in the run command, or put `FNF` (and `LCM`, `CAL_AB` for AGB) in `my-run/resources/`. |
| `No CAL_AB product in ...` or `No LCM product in ...` | BPS reads the AUX product folder itself, so put the unzipped `BIO_AUX_CAL_AB_...` folder inside `CAL_AB` and `BIO_AUX_L2_LCM_...` inside `LCM`. If a folder holds several, the run takes the one valid until the latest date. `run.log` names the folders it uses. |
| `Your MAAP token is invalid or expired (HTTP ...)` | Get a new token at the MAAP portal (they last 90 days) and paste it into the input file. Make sure you pasted all of it. |
| `MAAP IAM could not be reached. Check your internet connection.` | Check your network, proxy or VPN, and try again. |
| `The area of interest covers no BPS tile` | The grid covers latitude -70 to 70. Use an area inside it. |
| `No INTERFEROMETRIC stacks found for global_coverage ... and baseline ... over the area of interest.` | There is no data for that phase, coverage and baseline here. Try other values. |
| `No ... AUX file found in the catalogue.` | The MAAP catalogue has no AUX file of that type. Try again later. |
| `BPS X cannot read any AUX_... file in the catalogue ...` | Usually all AUX files of that type are made for another BPS version. `run.log` gives BPS's reason for each file. With 4.4.x, try `bps_version=4.5.0`. Otherwise the image needs a newer BPS version: tell the maintainer. |
| `No previous FD found for any stack` | FD needs finished FD products from the coverage before. Check `global_coverage`. |
| `The run needs to download X GB, more than max_download_gb=500.` | Choose a smaller area, or raise `max_download_gb`. |
| `Not enough disk space: X GB needed, Y GB free on the input folder.` | Free space, or move `my-run/` to a bigger disk. |
| `The disk is full (writing ...).` | The disk filled up during the run. Free space, or move `my-run/` to a bigger disk, and run the same command again. Finished work is kept. |
| `... is a folder, probably created by Docker ...` | You mounted the file, and it did not exist. Delete that folder and mount the whole `my-run` folder. |
| `Could not download / could not process the first stack ..., so the run stops.` | The first stack is tried alone before the rest, so a version that cannot read the data fails after a few GB, not hundreds. Try another `bps_version`, and see `outDir/run.log`. |
| `BPS ran out of memory (limit X GB, needs about Y GB); raise Docker's memory.` | Raise Docker's memory and run again. Finished work is kept. |
| `BPS reported a failure; see ...` | BPS exited with code 128. The message shows the error lines of the BPS log (the lines marked `[E]`), or its last lines if it has none. The full log is in `outDir/v<version>/logs/`. |
| `Unexpected error, see outDir/run.log` | Something not planned for. Send the end of `run.log` (it has no token) to the maintainer. |

## Disk tips

- `inDir/` is the download cache. With `keep_l1c=false` (the default) the big L1C files are deleted once each stack is processed, so only a few stacks are on disk at one time.
- To clean up, delete `inDir/` when a run is finished. Delete `outDir/` only when you no longer need the results.
- On Windows, use the WSL 2 route: keep `my-run/` in the Linux home, not on `C:\`.

---

## Run on ESA MAAP Processing (Intellect)

On ESA MAAP Processing (Insula Intellect) the image runs as a processing service. The service is the two small files in `intellect/`, on top of the published image.

### Set up the service (once, needs the Expert User role)

1. In Intellect, open **Integrate your own algorithm**, then **Processing services**. Click **+**, then choose **Processor** and **Empty**. Give it a name of letters and numbers only, for example `BPSmultiversion`.
2. In the **Sources** tab, create `Dockerfile` and `workflow.sh` with the contents of [`intellect/Dockerfile`](intellect/Dockerfile) and [`intellect/workflow.sh`](intellect/workflow.sh). Tick **Executable** for `workflow.sh`.
3. Add these inputs. The IDs are the keys of the input file, so they must be written exactly like this.

| ID | Type | Values (default) | Required |
|---|---|---|---|
| `aoi` | AOI | polygon drawn on the map | yes |
| `bps_version` | enum | 4.4.2, 4.4.3, 4.4.4, 4.4.5, 4.5.0 (4.4.5) | yes |
| `mission_phase` | enum | INTERFEROMETRIC, TOMOGRAPHIC (INTERFEROMETRIC) | yes |
| `desired_output` | enum | FH, FD, AGB (FH) | yes |
| `token` | string | the user's MAAP offline token | yes |
| `baseline` | string | two digits (02) | yes |
| `global_coverage` | string | a whole number, 1 or more (1) | yes |
| `plan_only` | enum | false, true (false) | no |
| `max_download_gb` | number | (500) | no |

`global_coverage` is a string input, like `baseline`, so the job gets exactly what the user typed (a number input could arrive as `1.0`, which is not accepted).

4. Add two outputs, both with the format "Any other format": `products` (one zip per L2B product) and `report` (one zip, `BPS_report_<UTC date and time>.zip`, with `run_report.json`, `plan.json`, `run.log` and the BPS logs).
5. Under **Required resources**, set Memory and Storage. Both are set once for the service and apply to every job. Memory: 64 GB covers FH, FD and AGB; with 32 GB, FH and FD run normally and an AGB job runs with a low-memory warning. Storage must hold the disk needed that a `plan_only=true` job reports in `run.log` (it is there even when that job stops because the disk is too small), plus room for the products, which stay in the work folder and are zipped once more at the end of the job. Size it for the largest area your users will process.
6. The BPS resource folders must be in the job's work folder: `/home/worker/workDir/fnf`, and for AGB also `lcm` and `cal_ab`, each with its unzipped AUX product folder inside (`lcm/BIO_AUX_L2_LCM_...`, `cal_ab/BIO_AUX_CAL_AB_...`). Upper or lower case both work. `run.log` lists the folders the job used.
7. Click **Build**. It downloads the published image, so it takes a minute or two. If it stops because it cannot download `ghcr.io/joseph2207/bps-multiversion`, the Intellect builder cannot reach GitHub's registry: contact the maintainer.

To move the service to a new release, change the tag in the service's `ARG BASE_IMAGE=...` line and click **Build** again.

### For users of the service

1. Open the service, draw your area on the map and fill in the form. Paste your MAAP offline token (see "Get your MAAP token").
2. For a new area, run once with `plan_only=true`. Nothing is downloaded, and `run.log` in the `report` zip lists the tiles, the stacks, the GB to download and the disk and memory needed.
3. Run again with `plan_only=false`. The `products` output has one zip per L2B product. The `report` output is one zip with `run_report.json` (the status of each tile), `plan.json` and all the logs.

A job shows as successful in ESA MAAP Processing even when the processing failed, because the platform saves the outputs of successful jobs only. So always open the `report` zip: `run_report.json` has the status of each tile, and if something failed, the reason is at the end of `run.log`. A job stopped from the platform saves no outputs.

The token is a job input like the others, so it is saved with the job. It is never written to the outputs.

## For maintainers

### Layout

- `bpsrun/`: the program (runs in its own `orchestrator` conda env).
- `locks/`: one explicit lockfile per env and platform (`linux-64`, `linux-aarch64`), committed. The image is built from these only.
- `envs/orchestrator.txt`: package list of the orchestrator env.
- `scripts/lock.py`: makes the lockfiles. BPS envs are `python=3.12` plus the four processors pinned to the version.
- `Dockerfile`, `.dockerignore`, `.github/workflows/image.yml`.

### Regenerate the lockfiles

Needs `micromamba` and internet. From the repository root:

```
python scripts/lock.py --micromamba /path/to/micromamba
```

It rewrites `locks/*.lock` for every env and both platforms (or only the envs named after `--only`), and stops if a package has no URL or md5. Commit the changed files.

### Add a BPS version (for example 4.5.1)

Add the number everywhere the versions are listed:

1. `scripts/lock.py`: the `VERSIONS` list. Then lock only the new env, so the other envs stay as they are: `python scripts/lock.py --micromamba /path/to/micromamba --only bps-4.5.1`. The tag rule `vM.m.p -> 0M.mp` in `bpsrun/versions.py` needs no change (4.5.1 gives `04.51`).
2. `Dockerfile`: the `for e in orchestrator bps-4.4.2 ...` loop, and the `bps.versions` label.
3. `.github/workflows/image.yml`: the "Five versions listed" step (its name, the version list in the `for v in ...` line, and the count `= 5`).
4. `bpsrun/config.py`: the comment lines in `TEMPLATE` (the installed-versions line and the default `bps_version`).
5. Tests that list the versions (`tests/test_config.py`, `tests/test_versions.py`, `tests/test_cli.py`, `tests/test_joborder.py`, `tests/test_auxcheck.py`), and this README.

To find every place, run `grep -rn "4\.5\.0" .` and check each hit.

The image build runs `bpsrun/buildcheck.py`. It first applies the fixes in `bpsrun/bpsfixes.py` to the versions released before each fix, and stops if a file does not contain the code a fix replaces (then check whether that version still needs the fix). Then it fails unless each processor prints the expected `--version`, the tag the package enforces matches the tag rule (4.4.x; 4.5.0 enforces none), each JobOrder template passes that version's own parser, and BPS's own CRS helper works in the environment the runner gives the processors (`versions.bps_env`: the variables `conda activate` would set; without `PROJ_DATA`, PROJ cannot open its database and no GeoTIFF is written). The user-facing list of versions comes from the manifest this step writes (`/opt/bps/versions.json`), so there is no separate list in the code.

### Build locally

```
docker build -t bps-multiversion:dev .
```

`podman build -t bps-multiversion:dev .` works too (podman needs a lowercase name; add `--network host` if its network fails). Then use `bps-multiversion:dev` as the image name in the run commands.

### Release

Push a tag of the form `YYYY.MM.N` (or create a release with that tag on GitHub):

```
git tag 2026.12.1
git push origin 2026.12.1
```

CI (`.github/workflows/image.yml`):

- On every push and pull request it builds the image and runs the tests inside it, on **amd64 and arm64, each on its own native runner**. It also builds `intellect/Dockerfile` on top of that image and runs it on a fake Intellect job folder.
- On a tag push it then builds and publishes `linux/amd64` and `linux/arm64` (arm64 experimental until a validation run matches amd64) to `ghcr.io/joseph2207/bps-multiversion` as `YYYY.MM.N` and `latest`.
- The free arm64 runners are free **only while the repository is public**. If the repository goes private, that job is billed or stops.
- CI logs in to Docker Hub to avoid pull rate limits. It needs the repository secrets `DOCKERHUB_USER` and `DOCKERHUB_TOKEN` (Settings → Secrets and variables → Actions). A Docker Hub personal access token with **Public Repo Read-only** scope is enough, since CI only pulls from Docker Hub. Without the secrets CI still runs but may hit Docker Hub's rate limit.

After a release, set the default tag in `intellect/Dockerfile` (`ARG BASE_IMAGE=...`) to the new tag, and change it in the Intellect service too (see "Run on ESA MAAP Processing (Intellect)").

### Make the package public (once)

After the first tag push, GHCR keeps the package private. So users can pull without logging in: GitHub, Packages, `bps-multiversion`, Package settings, Change visibility, Public.

### Before a release

Real runs need MAAP access and a large machine, so CI cannot do them. Before each release, do a plan-only run on a real polygon, one real FH tile (32 GB or more), one FD run and one AGB block (64 GB), and compare with ESA's published L2B where available.
