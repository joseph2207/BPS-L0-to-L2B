# BPS L0 to L2B: Biomass products from a polygon

This Docker image turns a polygon and a few settings into ESA BIOMASS products on your own computer. It makes **L1** products (SCS__1S, SCS__1M and DGM__1S) from **L0**, **L1C** stacks (STA__1S and STA__1M) from ESA's L1A or from L0, and **L2B** forest height (FH), forest disturbance (FD) or above-ground biomass (AGB) from L1C. It also delivers L1A, L1B and L1C as **GeoTIFF files with exactly your area's borders**, ready for QGIS (see [The area as GeoTIFF](#the-area-as-geotiff)). It has BPS 4.4.2, 4.4.3, 4.4.4, 4.4.5 and 4.5.0 inside, each with all seven processors (L1 framing, L1, stack, L2A, L2B FH, L2B FD and L2B AGB). You pick one version per run.

You do not need to know BPS, conda or JobOrder files. You write one small text file and run one command. The image finds and downloads the data from the MAAP catalogue, runs BPS, and writes the results to a folder on your computer.

The same image also runs as a service on ESA MAAP Processing, where users fill in a form in the browser instead (see "Run on ESA MAAP Processing (Intellect)").

Image: `ghcr.io/joseph2207/bps-l0-l2b` (tags like `YYYY.MM.N`, and `latest`). The built image is about 4.9 GB (4,882,990,174 bytes).
Code: <https://github.com/joseph2207/BPS-L0-to-L2B>

**Platform: linux/amd64 only.** ESA builds the L1 framing, L1 and stack processors only for that platform, so there is no arm64 image. On a Mac with Apple Silicon, add `--platform linux/amd64` to the `docker pull` and `docker run` commands. It runs through emulation and is slow, so for real work prefer ESA MAAP Processing.

## What you need

- A computer with **Docker**: Docker Desktop on Mac and Windows, Docker Engine on Linux. **Podman** works too (see "Your first run"). The image runs on **linux/amd64** (Intel, AMD) only. On Apple Silicon see the note above.
- **Memory**: BPS needs at least 20 GB, and the run stops if Docker has less. 20 GB is the minimum for L1. Use 32 GB or more for FH and FD, and 64 GB for AGB. L1C can need more: a 7-date TOMOGRAPHIC stack needs about 49 GB, or about 76 GB when it is made from L0 (see "L1C").
- **Disk**: the plan tells you how much before it downloads anything. For L1, L1C and `tiff_only`, read its `Disk needed` line (see "Check before you commit to a long run"). For FH and FD, a single stack is about 1.5 GB (INTERFEROMETRIC: about 3 products of about 0.5 GB) or 3.5 GB (TOMOGRAPHIC: about 7 products). One AGB block can need about 350 GB.
- A **MAAP account** and its offline token (see below).
- The **BPS resource folders**. They are not inside the image. Get them from ESA.
  - For `desired_output=L1`: `DEM`, `GMF` and `IRI`. GMF and IRI are used only for the ionospheric calibration, which the AUX_PP1 file chosen for the run may turn on.
  - For `desired_output=L1C`: `FNF`, and also `DEM`, `GMF` and `IRI` when a stack is made from L0.
  - For FH and FD: `FNF`. For AGB also `LCM` and `CAL_AB`, each holding the unzipped AUX product folder (`BIO_AUX_L2_LCM_...`, `BIO_AUX_CAL_AB_...`).

With `tiff_only=true` you need the resource folders and the 20 GB of memory only when BPS must run: the folders of L1 for L1A and L1B, those of L1C for L1C. Without BPS, about 4 GB of memory is enough, and you can leave the `bps-resources` line out of the run command. The plan tells you whether BPS must run.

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
docker pull ghcr.io/joseph2207/bps-l0-l2b:latest
```

To see which BPS versions are inside, and the tag each one enforces:

```
docker run --rm ghcr.io/joseph2207/bps-l0-l2b versions
```

You should see five lines, one per version, such as `4.4.5  04.45  ...`. The 4.4.x lines end with the fixes the image adds to that version (see [BPS fixes in this image](#bps-fixes-in-this-image)).

### 3. Make your two folders

```
my-run/            your working folder (you create it)
bps-resources/     the ESA resource folders (you put them here)
├── DEM/           needed for L1 and for L1C from L0, see below
├── GMF/           needed for L1 and for L1C from L0
├── IRI/           needed for L1 and for L1C from L0
├── FNF/           needed for L1C, FH, FD and AGB
├── LCM/           only needed for AGB, holds BIO_AUX_L2_LCM_<dates>_<version>/
└── CAL_AB/        only needed for AGB, holds BIO_AUX_CAL_AB_<dates>_<version>/
```

For L1 (and L1C from L0), BPS looks for the DEM in `DEM/<copernicus or srtm>/<version>`. The AUX_PP1 file the run chooses names the DEM and its version. If that folder does not exist, the run stops before it downloads any L0 and tells you which one is missing. The folders `DEM`, `GMF` and `IRI` work in upper or lower case.

The image fills `my-run/` with `WPS-INPUT.properties` (the file you write), `inDir/` (catalogue downloads only. FH, FD and AGB delete each stack's download unless `keep_l1c=true`; L1 and L1C delete the L0 of a pass when the pass is done, and L1C deletes a stack's L1A download once it is stacked) and `outDir/` (results, logs, report).

If you do not want two mounts, put the folders in `my-run/resources/` instead. The image looks there when `bps-resources/` is not mounted.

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
  ghcr.io/joseph2207/bps-l0-l2b:latest
```

On Mac, leave out the `--user` line. On Linux it is needed so you can read and delete the files the container writes. Without it, the run stops at once and tells you to add it.

**Windows, recommended (WSL 2)**:

1. In Docker Desktop, open Settings, Resources, WSL integration. Turn on your Ubuntu distro and apply.
2. Open the Ubuntu terminal from the Start menu and make the folders in the Linux home:

```
cd ~
mkdir -p my-run bps-resources
```

Put the resource folders (`DEM`, `GMF`, `IRI` for L1 and for L1C from L0; `FNF` for L1C, FH, FD and AGB; `LCM`, `CAL_AB` for AGB) in `~/bps-resources`. From Windows Explorer you can reach them at `\\wsl$\Ubuntu\home\<you>\bps-resources`.

3. Run the **Mac, and Linux** command above, with the `--user` line, in that Ubuntu terminal, and change `/path/to/bps-resources` to `$HOME/bps-resources`.
4. Fill in the input file the first run writes. From the Ubuntu terminal, run `cd ~/my-run && notepad.exe WPS-INPUT.properties`. Or, in Windows Explorer, open `\\wsl$\Ubuntu\home\<you>\my-run\WPS-INPUT.properties`.

**Windows, alternative (PowerShell)**: works, but is slower, and downloads are large, so keep plenty of free space on `C:`. These commands are for PowerShell (the blue window). In cmd, use `%cd%` instead of `${PWD}` and `^` instead of the backtick at the end of each line.

```
docker run --rm -it `
  -v "${PWD}/my-run:/home/worker/workDir" `
  -v "C:/path/to/bps-resources:/home/worker/resources:ro" `
  ghcr.io/joseph2207/bps-l0-l2b:latest
```

**Podman** (for example the ESA MAAP JupyterHub terminal): use `podman` in place of `docker`, and `--user 0:0` in place of the `--user` line. Create `my-run` first:

```
mkdir -p my-run
podman run --rm -it \
  --user 0:0 \
  -v "$PWD/my-run:/home/worker/workDir" \
  -v "/path/to/bps-resources:/home/worker/resources:ro" \
  ghcr.io/joseph2207/bps-l0-l2b:latest
```

Rootless podman runs root inside the container as your own user, so with `--user 0:0` the run writes to `my-run` as you, and the files belong to you. Without it, the image's own user cannot write to `my-run` and the run stops. `--userns=keep-id` works too, but the first run of each image then waits a minute or more, with nothing printed, while podman copies the image. If podman fails with an error about `slirp4netns`, `pasta` or `/dev/net/tun`, add `--network host`. Podman keeps images in your home folder (`~/.local/share/containers`), so leave about 5 GB free there for the image (it is about 4.9 GB).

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
| `desired_output` | yes | `FH` | `L1A`, `L1B`, `L1`, `L1C`, `FH`, `FD` or `AGB`. `L1` makes the L1 products over your area from L0 (see "L1 from L0"). `L1C` makes the stacks over your area (see "L1C"). `L1A` and `L1B` need `tiff_only=true`. FD needs INTERFEROMETRIC. |
| `token` | yes | `<paste your MAAP token here>` | Your MAAP offline token. |
| `baseline` | yes | `02` | One or two digits. `2` becomes `02`. For FH, FD and AGB the L1C products must have this baseline. For L1C, ESA's L1A of this baseline is used if it is complete (see "L1C"). For the AUX files, the newest one with this baseline is used, or the newest of another baseline if there is none (`run.log` says so). If the chosen BPS version cannot read that file (BPS 4.4.x cannot read AUX files made for BPS 4.5.0, and 4.5.0 cannot read older ones), the run uses the next newest one it can read, and `run.log` says which. |
| `global_coverage` | yes | `2` | Whole number, 1 or more. FD needs 2 or more, because it compares with the coverage before. |
| `plan_only` | no | `false` | `true` prints the plan and stops. Nothing is downloaded. |
| `keep_l1c` | no | `false` | For FH, FD and AGB: `false` deletes each stack's L1C download once its L2A is done, to save disk. Rerunning with another BPS version then downloads again. `true` keeps it. With `tiff_only` it does the same for the products of ESA that the files are drawn from. L1 and L1C without `tiff_only` do not use it. |
| `force_l0` | no | `false` | `true` starts from L0 even where ESA has the products: every L1C stack, and with `tiff_only` also L1A and L1B. L1 is always made from L0, so it changes nothing there. With `FH`, `FD` or `AGB` the run refuses it. |
| `tiff_only` | no | `false` | `true` delivers GeoTIFF files with exactly your area's borders in place of the BPS products. Only with `desired_output=L1A`, `L1B` or `L1C`. It also changes how some of the other keys work (see [The area as GeoTIFF](#the-area-as-geotiff)). |
| `max_download_gb` | no | `500` | The run refuses a plan that needs to download more than this. |
| `refresh_plan` | no | `false` | `true` ignores the saved plan and searches the catalogue again. |

Yes/no values accept `true`, `false`, `yes`, `no`, `1`, `0`. An old `iono_correction` line is ignored with a notice. Any other unknown key gives a warning and is ignored.

Good to know:

- **Tiles**: your polygon selects 1 degree by 1 degree tiles. Each tile it touches gets a full product, including the part outside your polygon. Tile names look like `S04W049`: the lower-left corner of the tile.
- **L1 and L1C** cover complete major cycles only, the dates a stack would use. A major cycle counts as complete when the catalogue has all its cycles (7 in TOMOGRAPHIC, 3 in INTERFEROMETRIC), or holds L0 acquired 24 days (TOMOGRAPHIC) or 12 days (INTERFEROMETRIC) after its newest acquisition. Major cycles still being acquired are listed in the plan under `Major cycles still being acquired:` and are not processed.
- **`tiff_only`** knows no tiles: its files end at your area's borders. It does not wait for complete major cycles, so passes still being acquired are used too (see [Which products are used](#which-products-are-used)).
- **FD** uses ESA's published FD from the previous coverage. With `global_coverage=1` it is refused.
- **AGB** works on blocks of 3 by 3 tiles on a fixed world grid, and BPS writes one product for each tile of the block. Tiles outside your polygon are included and marked `"in_aoi": false` in the report.
- With **TOMOGRAPHIC**, FH is made by the standard FH processor; the tomographic FH product is not available.

## L1 from L0

With `desired_output=L1` the run finds every pass over your area, downloads the L0 (RAW_0S and RAW_0M) and the AUX files it needs (AUX_ORB, AUX_ATT, AUX_TEC, AUX_INS and AUX_PP1), and works pass by pass: framing, choosing the frames that touch your area, and BPS L1 for each frame and date. It delivers three products per frame and date: `<swath>_SCS__1S`, `<swath>_SCS__1M` and `<swath>_DGM__1S` (for example `S3_SCS__1S`).

- The run needs the `DEM`, `GMF` and `IRI` folders (see "What you need"). It checks them, and the AUX files, at the start, before it downloads any L0.
- The run also searches ESA's catalogue L1A, to learn where frames lie. A frame that ESA's L1A knows is judged on ESA's footprint: if that misses your area, the frame is not processed. Any other frame is first chosen on an estimated footprint. BPS then makes the date nearest your area first: if its real footprint misses your area, the frame's other dates are not processed. Otherwise every date is processed, and the real footprints decide: if every one misses your area, the products are deleted. A dropped frame is not delivered, and the report lists it, and why, under the pass's dropped frames. That is not a failure.
- The first pass is a check: if anything in it fails, the run stops with BPS's reason. The second pass starts downloading as soon as the first pass has made its first L1 product.
- If framing finds no frame in an L0 product, the report says `framing found no frame in this L0 product` and the pass goes on.
- If BPS L1 ends without an `<swath>_SCS__1S`, the unit fails with `BPS finished without <swath>_SCS__1S.` (for example `S3_SCS__1S`).
- The run is safe to stop and start again: finished passes and units are skipped. If the catalogue changed meanwhile (for example a newer AUX_PP1 is chosen), a rerun picks that up only with `refresh_plan=true` (otherwise it reuses the saved plan), and then only the L1 runs whose inputs changed run again. A pass with a failed unit keeps its L0 on disk until a rerun finishes it, so plan the disk for that.
- Everything goes under `outDir/v<version>/`, and a result made by another BPS version or tag is never reused.

## L1C

With `desired_output=L1C` the run makes, for every stack over your area, one `<swath>_STA__1S` per date and one `<swath>_STA__1M` (for example `S3_STA__1S`). A stack is one frame of a swath, seen on 2 to 8 dates of one major cycle. With more than 8 dates, the latest 8 are used. A stack id looks like `S1_G01_M05_T029_F002`: swath, global coverage, major cycle, track and frame.

- **Where each stack starts.** From ESA's catalogue L1A when that L1A is complete, that is, when it has every date that L0 has of that frame. The chosen `baseline` is used if its L1A is complete and has 2 or more dates. If not, the most recent baseline with complete L1A is used (the chosen one among them first), and a baseline whose cycles are a strict subset of another baseline's cycles gives way. If no baseline is complete, the whole stack is made from L0: BPS L1 for each date, then stacking. A stack never mixes baselines. `force_l0=true` makes every stack from L0. With `desired_output=L1C`, ESA's own L1C is used only if you also set `tiff_only=true` (see [The area as GeoTIFF](#the-area-as-geotiff)).
- `run.log` says where each stack started:

```
Stack <stack id> starts from catalogue L1A (baseline <xx>), made by ESA's processing; stacking uses BPS <version>.
Stack <stack id> is made from L0 with BPS <version> (<why>).
```

`<why>` is for example `force_l0`, `no L1A in the catalogue` or `L1A baseline 02 lacks cycle 3, which L0 has`. The reason `no L1A in the catalogue` appears only in `run.log`: the plan has no line for a stack whose frame ESA's L1A does not know.

- `run.log` also says what was left out, and why:

```
Frame <frame> of <pass>: left out, <reason>.
Pass <pass> left out: L0 has 1 date of it, and a stack needs 2 to 8.
```

`<reason>` is for example `L0 has 1 date of it and a stack needs 2 to 8`. The `Pass` line appears when a pass has L0 on only one date, for example after the other dates were dropped for a missing AUX_TEC. Nothing of that pass's L0 is downloaded.

- **Resources**: `FNF`. When a stack is made from L0, also `DEM`, `GMF` and `IRI`, as for L1.
- **Memory**: stacking needs more than the 20 GB minimum. A 7-date TOMOGRAPHIC stack of 21 s frames needs about 49 GB, and one made from L0 about 76 GB, when the AUX_PPS file turns SKP on in 64-bit. The run chooses the AUX_PPS file at its start and, before it downloads any L1A or L0, stops if the memory is too small for the largest stack. `plan` does not stop on the stacks' memory (only below the 20 GB minimum): its `Memory for stacking` line assumes AUX_PPS's heaviest steps are on.
- **Disk** holds one pass with its L1 products, the stacking working space and every stack made. Read the `Disk needed` line of the plan. A stack's L1A download is deleted once it is stacked, and a pass's L1 products once all its stacks are done. An L1C run deletes the L1 products it has stacked, including ones an earlier L1 run left in the same `outDir`, so use another output folder to keep them.
- The first L1A stack and the first pass are checks: if anything in them fails, the run stops with BPS's reason. In later stacks made from L0, a date whose L1 run failed drops out, and the stack is made from the other dates if 2 or more remain (`dropped_dates` in the report). If fewer remain, the stack is `failed`.
- A frame that L0 has on fewer than 2 dates is left out before any L1 run and listed in the report. That is not a failure. A stack made from L0 with a date that overlaps the first date by less than 0.7 (ESA's rule) is also left out and listed.
- The run is safe to stop and start again: finished stacks and passes are skipped. A stack that is made again (for example with another AUX_PPS file, after `refresh_plan=true`) removes the zips of its earlier products from `outDir/products`.

## The area as GeoTIFF

With `tiff_only=true` and `desired_output=L1A`, `L1B` or `L1C` you get GeoTIFF files in place of the BPS products. They end exactly at your area's borders and lie in the right place in QGIS. The job uses the products that ESA has already made, which takes minutes. BPS runs only when they do not cover your area.

### The files

| `desired_output` | What the files show | Files | Pixel |
|---|---|---|---|
| `L1A` | `SCS__1S`, the complex image in slant range | two: absolute values and phase | at most 6 m |
| `L1B` | `DGM__1S`, the detected image in ground range | one: absolute values, because BPS writes no phase in L1B | at most 18 m |
| `L1C` | `STA__1S`, the newest date of each stack | two: absolute values and phase | at most 6 m |

- **Values** are exactly those that BPS wrote, without any filter, correction or averaging. A pixel holds the BPS sample nearest to its centre. In L1B, up to 3 pixels in 100 hold a neighbour of this sample. The phase is in radians.
- **Bands**: one per polarisation, in the order `HH`, `HV`, `VH`, `XX`, `VV`. Only some L1C products have `XX`, the mean of HV and VH, in place of these two. When a file joins both kinds, each part of it has only its own bands.
- **Position**: longitude and latitude (EPSG:4326). It comes from the tables inside the BPS product, which follow the terrain.
- **Empty pixels** hold the no-data value -9999, also those outside an area that is not a rectangle. An area of several parts gives files around all parts together. If the parts lie far apart, these files are large and need much disk, so run each part on its own, one after the other.
- **Tags** in the files name the products from top to bottom, with date, direction and BPS version. QGIS shows them in the properties of the layer, under Information.

The file name, for example `L1A_N0129_E11385_20260813_20261024_ESA_abs.tiff`, holds the `desired_output`, the centre of the area (here 1.29 N, 113.85 E), the oldest and the newest date in the file, who made the products (`ESA`, or your BPS version such as `BPS4.5.0`), and `abs` or `phase`. Two areas with the same centre to 0.01 degrees and the same dates get the same names, so use another `my-run` folder for another area, or the second run overwrites the files of the first one.

### Which products are used

| `desired_output` | Where the job looks, in this order |
|---|---|
| `L1A` | ESA's L1A, then raw data (L0) |
| `L1B` | ESA's L1B, then raw data, because BPS cannot make L1B from L1A |
| `L1C` | ESA's L1C, then stacks that BPS makes from ESA's L1A, then stacks that BPS makes from raw data. A stack has 3 to 7 dates |

The first source that covers the whole area is used alone. When ESA's products leave a part empty, BPS makes the whole area from the next source, if that adds more than 1% of the area. When no source covers everything, the job uses the one that covers most and leaves the rest empty. Raw data is needed very rarely, because ESA publishes its L1A soon after the auxiliary files that BPS needs. If BPS must run and there is too little memory or a resource folder is missing, the job says so and stops. It then makes no files, not even of the part that ESA's products cover. To get that part, choose a smaller area that they cover completely.

A pass is one swath on one track in one major cycle, for example `S2_G01_M05_T029`. A name with `_DR` and a date at its end, such as `_DR20260420`, stands for a single date from a period of orbit drift. The job chooses passes like this:

- When a single pass covers the area, the newest one that does is used alone, even if a newer pass, or a newer date of the same pass, covers a part. The plan then names the newer one.
- Otherwise the job joins as many passes as the area needs, each with its newest date. In L1A and L1B, older dates of the passes fill what the newest dates leave empty, below the newer ones. All passes have the same direction, ascending or descending, unless both directions together cover at least 1% more of the area.
- Where passes overlap, the newest is on top, and all bands of a pixel come from the same product. In L1C the outermost 8 samples and 16 lines of a product, where BPS fades it out, show only where no other product has data.

These settings work differently with `tiff_only`:

- `bps_version` counts only when BPS runs. ESA made its products with BPS 4.2.2 to 4.5.0, and the plan names the version of each one. The files go to the folder of your `bps_version` in any case, for example `outDir/v4.5.0/TIFF/`.
- `baseline` is a preference among ESA's products: where ESA has a date only in other baselines, the highest one is used. A stack never mixes baselines: it takes yours if at least 3 dates have it, else the one with the most dates. Raw data has a baseline of its own, today always 01. So with `baseline=02` a plan from raw data warns `baseline 02 is not in every cycle: baseline 01, which is, is used`. That is normal, and says nothing about the products that BPS makes.
- `global_coverage` and `mission_phase` are strict: products of another coverage or phase are never used, not even to fill a gap.
- `force_l0=true` leaves out ESA's products. The job starts from raw data and uses your `bps_version`.

### The plan

Run `plan` first (see "Check before you commit to a long run"). It names the products before anything is downloaded. This example is shortened:

```
GeoTIFF of the area, L1A: 100.0% covered by ESA's L1A
Passes, the newest on top:
  2026-10-24 S2_G01_M05_T029 F002, ascending: BIO_S2_SCS__1S_20261024T221409_..._DZUNAI (BPS 4.4.5)
  ...
  2026-08-13 S2_G01_M04_T029 F002, ascending: BIO_S2_SCS__1S_20260813T220925_..._DW510B (BPS 4.4.5)
bps_version=4.5.0 is not used, because ESA made these products. With force_l0=true the job starts from L0 and uses BPS 4.5.0.
Files: 2 of 18373 x 2816 pixels, about 0.7 GB
To download: 2.0 GB
Disk needed: 9.7 GB
Time: about 4 to 10 minutes
Not used, because it flies in the other direction: S1_G01_M06_T036 of 2026-12-15, descending, over 33% of the area.
Catalogue searched at 2026-12-23 07:03 UTC; refresh_plan=true searches again.
```

When BPS must run, the first line says so, for example `covered by what BPS 4.5.0 makes from L0`. The plan then also gives the number of BPS runs (`About 4 L1 runs`) and the memory for stacks (`Memory for stacking: up to 48 GB`).

### In QGIS

Drop the files on a map with a satellite layer. They lie in the right place, and the satellite layer shows through where there is no data. QGIS shows the first three bands as red, green and blue. The phase looks like coloured noise, which is normal (see below).

To see the absolute values in dB, open Raster, then Raster Calculator, and enter this line with the name of your layer. The number after `@` is the band, here 1 for `HH`.

```
20 * log10("L1A_N0129_E11385_20260813_20261024_ESA_abs@1")
```

Tick `Create on-the-fly raster instead of writing layer to disk` if you want a virtual raster in place of a new file.

### Reading the values

- **Absolute values** are the square root of beta nought, so the formula above gives beta nought in dB. They are not sigma nought or gamma nought: from geometry alone, the same forest differs by 1.8 dB between 23 and 33 degrees of incidence.
- **The phase** of a single image looks like noise and does not continue from one pass to the next. The phase differences between the polarisations of one pixel do have a meaning.
- **L1C files hold one date of each stack**, so they have no phase differences between dates. Interferometry and tomography need the whole stacks: use `desired_output=L1C` without `tiff_only`.
- **Steep slopes**: where a slope that faces the radar is steeper than the incidence angle (layover), several points on the ground share one sample. Their position is unreliable and some pixels are empty. Nothing is filled in.
- **Steps in brightness** where two passes meet are normal: the passes differ in date, incidence angle and moisture.
- **Statistics**: one L1A sample fills about 8 pixels, so statistics over pixels count each sample several times.
- **Forest lies too far from the radar**, by 35 to 50 m in our tests (bare mountains by 5 to 17 m). The likely reason is that P band sees the ground below the trees, while the elevation model that BPS uses includes the trees. The files keep BPS's position.

### If something fails

- When a product cannot be placed on the map, or BPS fails on a pass or stack after the first one, the files are made from the other products, and that part of the area can stay empty.
- When BPS fails on a single date of a stack, in a pass after the first one, the stack is made from the other dates if at least 3 are left. The files then show the newest date that is left, which can be older than the one in the plan.
- When BPS has run and the files cannot be made, you get the BPS products instead. You also get a single BPS product that cannot be placed on the map, next to the files. On ESA MAAP Processing these are zips in `products`. In a local run they are folders in `L1` or `L1C`.

In all these cases `run_report.json` says what is missing and why, and the exit code is 2 as long as you get something. It is 1 when you get nothing:

- The run stops, because one of ESA's products for the files cannot be downloaded, or because BPS must run and its first pass or stack fails.
- No file can be made, and BPS has made no product that you could get instead. For example, ESA's only product is damaged, or has no data in your area.

## Check before you commit to a long run

Three extra commands go after the image name. Use the same `-v` lines as above.

```
... ghcr.io/joseph2207/bps-l0-l2b:latest check
```

`check` takes a few seconds. It reads your input file, finds the resources, checks memory and folders, and tests your token. It downloads nothing. With `tiff_only=true` it leaves out the resources and the memory, because only the plan knows whether BPS must run.

```
... ghcr.io/joseph2207/bps-l0-l2b:latest plan
```

`plan` does everything in `check`, then searches the catalogue and prints the tiles, the stacks, the files, the GB to download, the disk needed and the RAM needed. It saves `outDir/plan.json`. It downloads nothing. (`plan_only=true` in the input file does the same.)

For `desired_output=L1`, `plan` prints these lines. Read them before a run:

```
L1 from L0: <n> passes, <n> L0 products, about <n> L1 runs (frames over the area x dates, estimated)
To download: <x> GB
Disk needed: <x> GB
Time: about <x> to <y> hours
```

One `Pass ...` line per pass follows, then, when they apply, the lists `Left out:`, `Major cycles still being acquired:` and `Ids not understood`, and `Warning:` lines. The figures are estimates.

For `desired_output=L1C`, `plan` prints these lines:

```
L1C: <n> stack(s) from ESA's L1A, about <n> made from L0 (<n> passes, <n> L0 products, about <n> L1 runs)
To download: <x> GB
Disk needed: <x> GB
Memory for stacking: up to <n> GB (with AUX_PPS's heaviest steps on; the run checks the AUX_PPS it chooses)
Time: about <x> to <y> hours
Stack <stack id>: from ESA's L1A, baseline <xx>, <n> dates
Stack <stack id>: from L0 (<why>)
Pass <pass>: <L0 products> (frames from ESA's L1A: <frames>)
Skipped stack <stack id>: <reason>
No AUX_TEC yet for <pass> C<cycle>: that date is made only if AUX_PP1 turns the ionospheric calibration off, and it doesn't count against ESA's L1A.
```

There is one `Stack` line for each stack whose frame ESA's L1A knows. A stack of that kind that is left out gets a `Skipped stack` line instead. Stacks of other frames have no line: they are only counted in `about <n> made from L0`, so over an area with no L1A the plan lists no stacks. There is one `Pass` line per pass that needs L0 and has it on 2 or more dates. The same lists and `Warning:` lines as for L1 follow. A pass with L0 on only one date is not planned, and gets this warning:

```
Warning: Pass <pass> left out: L0 has 1 date of it, and a stack needs 2 to 8.
```

With `tiff_only=true`, `plan` prints other lines (see [The plan](#the-plan)).

```
... ghcr.io/joseph2207/bps-l0-l2b:latest versions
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
    ├── L1/<pass>_F<frame>_C<cycle>/  BIO_*_SCS__1S_*, BIO_*_SCS__1M_*, BIO_*_DGM__1S_*   (when desired_output=L1)
    ├── L1C/<stack id>/  BIO_*_STA__1S_*, BIO_*_STA__1M_*   (when desired_output=L1C)
    ├── TIFF/            L1A_*.tiff, L1B_*.tiff or L1C_*.tiff   (when tiff_only=true)
    ├── L2A/<stack_id>/  intermediate L2A products
    ├── L2B_FH/<tile_id>/    BIO_FP_FH__L2B_*   (when desired_output=FH)
    ├── L2B_FD/<tile_id>/    BIO_FP_FD__L2B_*   (when desired_output=FD)
    ├── L2B_AGB/<central_tile_id>/  BIO_FP_AGB_L2B_*   (when desired_output=AGB)
    ├── framing/         BPS framing of each L0 product (L1, and L1C from L0)
    ├── joborders/
    └── logs/            one log per BPS call
```

Your results are the products in `L1`, `L1C`, `L2B_FH`, `L2B_FD` or `L2B_AGB`, or with `tiff_only=true` the files in `TIFF`. If BPS made products for these files, they stay in `L1` or `L1C`. On ESA MAAP Processing you get the results only: each product as one zip, each GeoTIFF file as it is (see below).

The run is safe to stop and start again. Press Ctrl-C or run `docker stop`: the run stops and says "Stopped. Rerun the same command to continue." Run the same command again: the run goes on, and finished work is not redone. Only a finished `tiff_only` run that you start again draws its files again, and downloads ESA's products again unless `keep_l1c=true`.

Run only one job at a time in a `my-run` folder. Two jobs at once delete each other's unfinished files, so give each its own folder.

With `desired_output=L1C`, L1A downloads go to `my-run/inDir/L1A/<stack id>/`, and the `L1` folder holds only the L1 products of passes that are not finished. With `tiff_only=true`, ESA's products go to `my-run/inDir/ESA/`.

A saved plan is reused when you rerun with the same inputs. Set `refresh_plan=true` if you want a new catalogue search.

### Status of each tile

At the end the run prints one line per tile (or per AGB block; for L1, per frame and date; for L1C, per stack; with `tiff_only`, one line for the files and one for each product that is not in them) and writes the same to `run_report.json`:

| Status | Meaning |
|---|---|
| `done` | The product was made. Its path is listed. For an L1C stack: all its `STA__1S` and `STA__1M`. For the files of `tiff_only`, the message gives the share of your area that has data. |
| `no_data` | BPS finished with no output, for example no forest, or no stack covers this tile. For FD also: no stack of the tile has a previous FD. Not an error. If every tile is `no_data`, the run says "No product was made". |
| `failed` | Something went wrong. The message says what. A tile is never built from a partial set of stacks, so if one of its stacks failed, the tile is `failed`. |

The report also lists the BPS version and tag, the image tag, commit and lock hash, the BPS fixes in the image (`bps_fixes`), the AUX files used, the timings and your inputs (without the token). For L1C it also lists where each stack started (`starts`), the stacks that were skipped (`skipped`), and the AUX_PPS file of each stack or pass (`aux_pps`).

With `tiff_only` the report has these keys too:

| Key | What it holds |
|---|---|
| `tiff` | The source of the files (`level`), the share of the area that the products cover according to the catalogue (`share_on_paper`) and in the files (`share_with_data`), and the products in the files from top to bottom (`products`). Each has its pass, date, direction, BPS version, who made it, its outline and a typical value (`typical`, the median of the absolute values of HH). |
| `made` | Only when BPS has run: its products that are in the files, with their inputs. |

When ESA made the products, `bps_version` is `null`, and what concerns BPS is missing, such as `tag`, `bps_fixes` and `aux`.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Every tile (or L1 frame and date, or L1C stack) is `done` or `no_data`. With `tiff_only`: the files are made, and nothing failed. Also: `check`, `plan` and `versions` succeeded. |
| 2 | Some tiles failed, and at least one is `done`. With `tiff_only`: see [If something fails](#if-something-fails). |
| 1 | Setup, input or plan problem, or every tile with data failed. With `tiff_only`: nothing could be delivered (see [If something fails](#if-something-fails)). Also the exit code after writing the template. |
| 130 | You stopped the run (Ctrl-C or `docker stop`). |

## BPS fixes in this image

BPS 4.4.2 to 4.4.5 stop at the very end of L2B FH and L2B FD when a tile has more than one L2A input, which is almost always the case. The error in the L2B log is `could not broadcast input array from shape (601,601,18) into shape (601,601)` (18 is the number of inputs). ESA fixed this in BPS 4.5.0, which the image runs as ESA released it.

When the image is built, it puts ESA's 4.5.0 code for that step into its 4.4.x versions. Only the mask that makes the quick-look PNGs transparent outside the data changes: a pixel is now shown when any input covers it. The measurement and annotation files are made by the unchanged 4.4.x code. `versions`, `run.log` and `run_report.json` list the fixes of the chosen version. The code is in `bpsrun/bpsfixes.py`.

## Common problems

| You see | What to do |
|---|---|
| `Missing required key 'aoi' in the input file.` | Fill in all the required keys. The message names the missing one. |
| `bps_version '4.9.9' is not installed. Choose one of: ...` | Use one of the listed versions. |
| `aoi coordinates are out of range: WKT order is lon lat ...` | You probably swapped latitude and longitude. Write `lon lat`. An area across the 180th meridian must be run as two areas, one on each side. |
| `desired_output=FD needs mission_phase=INTERFEROMETRIC.` or `... needs global_coverage 2 or more` | FD is only for INTERFEROMETRIC and coverage 2 or more. |
| `Stacking <stack or pass> (<n> dates) needs <n> MB of memory, but BPS gets <n> MB here (90% of the container's memory). Give the container at least <n> GB.` | L1C only. Raise Docker's memory to at least that. |
| `BPS <version> finds no FNF product in ...` | L1C only. Put the unzipped FNF product folder (`BIO_AUX_FNF_<start>_<end>_...`) inside `FNF`. |
| `BPS stacked without the FNF mask; see ...` | L1C only. The stack is `failed`. Check that the `FNF` product covers your area; the BPS log has the details. |
| `BPS wrote <n> <swath>_STA__1S for <n> dates.` or `BPS finished without <swath>_STA__1M.` | L1C only. The stack is `failed`; see its BPS log in `outDir/v<version>/logs/`. |
| `force_l0 works with desired_output L1A, L1B, L1 or L1C in this release; ...` | Remove `force_l0`, or set it to `false`, for FH, FD and AGB. |
| `tiff_only works with desired_output L1A, L1B or L1C in this release.` | Choose one of these three, or remove `tiff_only`. |
| `desired_output=L1A needs tiff_only=true. ...` (or `L1B`) | Add `tiff_only=true` for GeoTIFF files. For the BPS products use `desired_output=L1`, which makes L1A and L1B together. |
| `With tiff_only the area cannot lie on both sides of the 180th meridian. Run it as two areas.` | Draw one area on each side and run them one after the other. |
| `aoi has no surface.` | Your area is only a line or a point. Draw it again. |
| `No <phase> data for desired_output=... over the area of interest for global_coverage ... (looked at ...).` and then `Try another mission_phase ...` or `Not usable: ...` | `tiff_only` only. Neither ESA's products nor raw data cover your area, or L1C has fewer than 3 dates there. Try what the message says, or another area. After `Not usable:` come dates whose raw data lacks a file that BPS needs: try again some days later. |
| `Could not download ... If ESA has replaced this product, run again with refresh_plan=true.` | `tiff_only` only. Run the same command again: products already on your disk are not downloaded twice. If it stops there again, set `refresh_plan=true`. On ESA MAAP Processing just start a new job, because each job searches the catalogue again. |
| `It cannot be placed on the map: ...` or `No product can be placed on the map.` | `tiff_only` only. The product is incomplete or damaged, and the message says how. If ESA made it, `force_l0=true` makes it again from raw data. See also [If something fails](#if-something-fails). |
| `No pixel of the area has data.` or `BPS made no product over the area of interest.` | `tiff_only` only. The images end before your area, although their outlines in the catalogue reach it. Choose a larger area or another `global_coverage`. For L1C the second message also comes when too few dates were left for a stack. `run.log` then says what was left out, and a larger area does not help. |
| `BPS finished without <swath>_DGM__1S.` | `L1B` with `tiff_only` only. The frame is missing in the file; see its BPS log in `outDir/v<version>/logs/`. |
| `The files were not finished.` | `tiff_only` only. The run was stopped while it made the files. Run the same command again. |
| `... holds values far too large (typical absolute value ...). It is delivered as it is.` | A warning, `tiff_only` only. Some of ESA's products of baseline 01 hold values about a million times too large. Use `baseline=02`: ESA has made nearly all of these dates again. |
| `The TIFF step could not run: ...` or `The TIFF step exited with code ...; see ...` | `tiff_only` only. If the message says that no space is left, see `The disk is full` below. Otherwise send the end of `outDir/v<version>/logs/TIFF.log` to the maintainer. |
| `No <phase> stack can be made for global_coverage ... over the area of interest: ...` or `No <phase> L1A or L0 found for global_coverage ...` | L1C only. The message gives the reason for each stack. Try another `global_coverage`, phase or area. |
| `Docker has only 15.7 GB of memory; BPS needs at least 20 GB.` | Raise Docker's memory (Mac: Settings, Resources. Windows: `.wslconfig`, then `wsl --shutdown`). |
| `Memory is 24.0 GB; 30 GB is recommended for FH ...` | A warning. The run continues, but may run out of memory. Below 30 GB for FH and FD, and below 64 GB for AGB (Docker's setting; the container sees a little less, which is allowed for), you get this warning. L1 and L1C give none: L1 needs 20 GB, and L1C checks the memory of its stacks. |
| `Folder ... is not writable (Permission denied). On Linux add --user "$(id -u):$(id -g)" ...` | Add the `--user` line (Linux). With podman, add `--user 0:0` instead. If Docker created `my-run` because it did not exist, it belongs to root: delete it, create it yourself, and run again. |
| `Folder ... is not writable (Read-only file system). Remove :ro from the my-run mount ...` | Only the resources mount ends in `:ro`. Remove `:ro` from the `my-run` line. |
| `Resource folders not found. Looked in: ...` | Mount `bps-resources` as in the run command, or put `FNF` (for L1C, FH, FD and AGB; and `LCM`, `CAL_AB` for AGB) in `my-run/resources/`. |
| `DEM folder not found: ... (asked for by AUX_PP1 ...)` | L1, and L1A, L1B and L1C from L0. Add the DEM to `DEM/<copernicus or srtm>/<version>`, the one AUX_PP1 names. |
| `GMF folder not found in the resources ...` or `IRI folder not found ...` | L1, and L1A, L1B and L1C from L0. The chosen AUX_PP1 turns the ionospheric calibration on, so add `GMF` and `IRI` to the resources. |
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
| `The disk is full (writing ...).` or `GDAL could not write the files (...). Is the disk or the memory full?` | The disk filled up during the run. Free space, or move `my-run/` to a bigger disk, and run the same command again. Finished work is kept. If the message says `cannot allocate ... bytes`, it was the memory: raise Docker's memory instead. |
| `... is a folder, probably created by Docker ...` | You mounted the file, and it did not exist. Delete that folder and mount the whole `my-run` folder. |
| `Could not download the first ...` or `BPS <version> could not process the first ...` (a stack, or a pass when BPS starts from L0), `so the run stops.` | The first stack or pass is tried alone before the rest, so a version that cannot read the data fails after a few GB, not hundreds. Try another `bps_version`, and see `outDir/run.log`. |
| `BPS ran out of memory (limit X GB, needs about Y GB); raise Docker's memory.` or `The TIFF step ran out of memory ...` | Raise Docker's memory and run again. Finished work is kept. |
| `BPS reported a failure; see ...` | BPS exited with code 128. The message shows the error lines of the BPS log (the lines marked `[E]`), or its last lines if it has none. The full log is in `outDir/v<version>/logs/`. |
| `Unexpected error, see outDir/run.log` | Something not planned for. Send the end of `run.log` (it has no token) to the maintainer. |

## Disk tips

- `inDir/` is the download cache. With `keep_l1c=false` (the default) the big L1C files are deleted once each stack is processed, so only a few stacks are on disk at one time. L1C deletes each L1A download once its stack is made. `tiff_only` needs all of ESA's products on disk until its files are made.
- To clean up, delete `inDir/` when a run is finished. Delete `outDir/` only when you no longer need the results.
- On Windows, use the WSL 2 route: keep `my-run/` in the Linux home, not on `C:\`.

---

## Run on ESA MAAP Processing (Intellect)

On ESA MAAP Processing (Insula Intellect) the image runs as a processing service. The service is the two small files in `intellect/`, on top of the published image.

### Set up the service (once, needs the Expert User role)

1. In Intellect, open **Integrate your own algorithm**, then **Processing services**. Click **+**, then choose **Processor** and **Empty**. Give it a name of letters and numbers only, for example `BPSL0L2B`.
2. In the **Sources** tab, create `Dockerfile` and `workflow.sh` with the contents of [`intellect/Dockerfile`](intellect/Dockerfile) and [`intellect/workflow.sh`](intellect/workflow.sh). Tick **Executable** for `workflow.sh`.
3. Add these inputs. The IDs are the keys of the input file, so they must be written exactly like this.

| ID | Type | Values (default) | Required |
|---|---|---|---|
| `aoi` | AOI | polygon drawn on the map | yes |
| `bps_version` | enum | 4.4.2, 4.4.3, 4.4.4, 4.4.5, 4.5.0 (4.4.5) | yes |
| `mission_phase` | enum | INTERFEROMETRIC, TOMOGRAPHIC (INTERFEROMETRIC) | yes |
| `desired_output` | enum | L1A, L1B, L1, L1C, FH, FD, AGB (FH) | yes |
| `token` | string | the user's MAAP offline token | yes |
| `baseline` | string | two digits (02) | yes |
| `global_coverage` | string | a whole number, 1 or more (1) | yes |
| `plan_only` | enum | false, true (false) | no |
| `max_download_gb` | number | (500) | no |
| `force_l0` | enum | false, true (false) | no |
| `tiff_only` | enum | false, true (false) | no |

`global_coverage` is a string input, like `baseline`, so the job gets exactly what the user typed (a number input could arrive as `1.0`, which is not accepted).

4. Add two outputs, both with the format "Any other format": `products` (one zip per product: L1, L1C or L2B; the GeoTIFF files of `tiff_only` as they are) and `report` (one zip, `BPS_report_<UTC date and time>.zip`, with `run_report.json`, `plan.json`, `run.log` and the BPS logs).
5. Under **Required resources**, set Memory and Storage. Both are set once for the service and apply to every job. Memory: 20 GB is the minimum for every job that runs BPS (L1 included); 64 GB covers FH, FD and AGB; with 32 GB, FH and FD run normally and an AGB job runs with a low-memory warning. L1C jobs need what their stacks need: about 49 GB for a 7-date TOMOGRAPHIC stack of 21 s frames, about 76 GB for one made from L0 (see "L1C"). Storage must hold the disk needed that a `plan_only=true` job reports in `run.log` (it is there even when that job stops because the disk is too small), plus room for the products. L1 products are zipped one by one as they are made and their folders deleted; L1C products likewise, stack by stack. For L1C, Storage holds one pass with its L1 products, the stacking working space and every stack kept. BPS's working folder for every job (L1, L1C, FH, FD and AGB) is `<workDir>/work`, so Storage must hold it too. A pass with a failed unit keeps its L0 on disk until a rerun finishes it. Size it for the largest area your users will process.
6. The BPS resource folders must be in the job's work folder. For L1, and for L1A and L1B when BPS must run: `/home/worker/workDir/dem`, `gmf` and `iri` (the DEM as `dem/<copernicus or srtm>/<version>`). For L1C: `/home/worker/workDir/fnf`, and `dem`, `gmf` and `iri` when stacks are made from L0. For FH, FD and AGB: `/home/worker/workDir/fnf`, and for AGB also `lcm` and `cal_ab`, each with its unzipped AUX product folder inside (`lcm/BIO_AUX_L2_LCM_...`, `cal_ab/BIO_AUX_CAL_AB_...`). Upper or lower case both work. `run.log` lists the folders the job used.
7. In `intellect/Dockerfile` set `ARG BASE_IMAGE=ghcr.io/joseph2207/bps-l0-l2b:<release>` to the release you want (`latest` is the default).
8. Click **Build**. It downloads the published image, so it takes a minute or two. If it stops because it cannot download `ghcr.io/joseph2207/bps-l0-l2b`, the Intellect builder cannot reach GitHub's registry: contact the maintainer.

To move the service to a new release, change the tag in the service's `ARG BASE_IMAGE=...` line and click **Build** again. If the table above has inputs or values that your service lacks (`tiff_only`, and `L1A` and `L1B` for `desired_output`), add them too.

### For users of the service

1. Open the service, draw your area on the map and fill in the form. Paste your MAAP offline token (see "Get your MAAP token").
2. For a new area, run once with `plan_only=true`. Nothing is downloaded, and `run.log` in the `report` zip lists the tiles, the stacks or the products, the GB to download and the disk and memory needed.
3. Run again with `plan_only=false`. The `products` output has one zip per product (L1, L1C or L2B). With `tiff_only=true` it has the GeoTIFF files, ready for QGIS. The `report` output is one zip with `run_report.json` (the status of each tile), `plan.json` and all the logs.

A job shows as successful in ESA MAAP Processing even when the processing failed, because the platform saves the outputs of successful jobs only. So always open the `report` zip: `run_report.json` has the status of each tile, and if something failed, the reason is at the end of `run.log`. The report names each product by its folder inside the job, which is gone when the job ends: in `products`, a zip has the name of this folder plus `.zip`, and a GeoTIFF file has the same name as in the report. A job stopped from the platform saves no outputs.

The token is a job input like the others, so it is saved with the job. It is never written to the outputs.

## For maintainers

### Layout

- `bpsrun/`: the program (runs in its own `orchestrator` conda env; it starts `auxread.py` and `geotiff.py` with the python of the chosen BPS version, which has BPS's readers and GDAL).
- `locks/`: one explicit lockfile per env for `linux-64`, committed. The image is built from these only.
- `envs/orchestrator.txt`: package list of the orchestrator env.
- `scripts/lock.py`: makes the lockfiles. BPS envs are `python=3.12` plus the seven processors pinned to the version (the 4.4.x envs also get `bps-l1-framing-processor-libs 4.5.0`).
- `Dockerfile`, `.dockerignore`, `.github/workflows/image.yml`.

### Regenerate the lockfiles

Needs `micromamba` and internet. From the repository root:

```
python scripts/lock.py --micromamba /path/to/micromamba
```

It rewrites `locks/*.lock` for every env (linux-64) (or only the envs named after `--only`), and stops if a package has no URL or md5. Commit the changed files.

### Add a BPS version (for example 4.5.1)

Add the number everywhere the versions are listed:

1. `scripts/lock.py`: the `VERSIONS` list. Then lock only the new env, so the other envs stay as they are: `python scripts/lock.py --micromamba /path/to/micromamba --only bps-4.5.1`. The tag rule `vM.m.p -> 0M.mp` in `bpsrun/versions.py` needs no change (4.5.1 gives `04.51`).
2. `Dockerfile`: the `for e in orchestrator bps-4.4.2 ...` loop, and the `bps.versions` label.
3. `.github/workflows/image.yml`: the "Five versions listed" step (its name, the version list in the `for v in ...` line, and the count `= 5`), and "Seven processors per version".
4. `bpsrun/config.py`: the comment lines in `TEMPLATE` (the installed-versions line and the default `bps_version`).
5. Tests that list the versions (`tests/test_config.py`, `tests/test_versions.py`, `tests/test_cli.py`, `tests/test_joborder.py`, `tests/test_auxcheck.py`, `tests/test_geotiff.py`), and this README.

To find every place, run `grep -rn "4\.5\.0" .` and check each hit.

The image build runs `bpsrun/buildcheck.py`. It first applies the fixes in `bpsrun/bpsfixes.py` to the versions released before each fix, and stops if a file does not contain the code a fix replaces (then check whether that version still needs the fix). Then it fails unless each processor prints the expected `--version`, the tag the package enforces matches the tag rule (4.4.x; 4.5.0 enforces none), each JobOrder template passes that version's own parser, and BPS's own CRS helper works in the environment the runner gives the processors (`versions.bps_env`: the variables `conda activate` would set; without `PROJ_DATA`, PROJ cannot open its database and no GeoTIFF is written). The user-facing list of versions comes from the manifest this step writes (`/opt/bps/versions.json`), so there is no separate list in the code.

### Build locally

```
docker build --platform linux/amd64 -t bps-l0-l2b:dev .
```

`podman build -t bps-l0-l2b:dev .` works too (podman needs a lowercase name; add `--network host` if its network fails). Then use `bps-l0-l2b:dev` as the image name in the run commands.

### Release

Push a tag of the form `YYYY.MM.N` (or create a release with that tag on GitHub):

```
git tag 2026.12.1
git push origin 2026.12.1
```

CI (`.github/workflows/image.yml`):

- On every push and pull request it builds the image and runs the tests inside it, on **linux/amd64**. It also builds `intellect/Dockerfile` on top of that image and runs it on a fake Intellect job folder.
- On a tag push it then publishes the image it just tested (`linux/amd64`) to `ghcr.io/joseph2207/bps-l0-l2b` as `YYYY.MM.N` and `latest`.
- CI logs in to Docker Hub to avoid pull rate limits. It needs the repository secrets `DOCKERHUB_USER` and `DOCKERHUB_TOKEN` (Settings → Secrets and variables → Actions). A Docker Hub personal access token with **Public Repo Read-only** scope is enough, since CI only pulls from Docker Hub. Without the secrets CI still runs but may hit Docker Hub's rate limit.

After a release, set the default tag in `intellect/Dockerfile` (`ARG BASE_IMAGE=...`) to the new tag, and change it in the Intellect service too (see "Run on ESA MAAP Processing (Intellect)").

### Make the package public (once)

After the first tag push, GHCR keeps the package private. So users can pull without logging in: GitHub, Packages, `bps-l0-l2b`, Package settings, Change visibility, Public. In the same Package settings, under "Manage Actions access", give the repository BPS-L0-to-L2B the Write role, so CI can publish new tags.

### Before a release

Real runs need MAAP access and a large machine, so CI cannot do them. Before each release, do a plan-only run on a real polygon, one real FH tile (32 GB or more), one FD run and one AGB block (64 GB), and compare with ESA's published L2B where available.

### Check that the new image gives the same FH results as today ("as today")

1. Run the same FH job, over an area with L1C, in the old MAAP Processing service (`BPSmultiversion`, image release 2026.12.7) and in the new one (same inputs, same `bps_version`).
2. From each job, download the `products` output and the `report` output into one folder per job (for example `old/products/*.zip` and `old/report/BPS_report_<time>.zip`, and the same under `new/`). The script reads the run report from the report zip.
3. Run `python3 scripts/compare_runs.py <old outDir> <new outDir>` (Python 3 only, nothing to install).

It prints whether the status of every stack and target is the same, and lists the product files that are identical and those that are different. Files are matched with the 6-character creation code removed from their names, and compared by sha256; a `.tif` is compared by its image data only (the strips or tiles it holds), because BPS writes the processing time into its tags. On MAAP downloads the comparison covers the L2B product zips in `products/` (only L2B is zipped); the L2A files are compared only when `v<version>/L2A` folders are present, as in a local run. The run report is read from `run_report.json` in the folder, or else from the newest `report/BPS_report_*.zip`. XML annotations are expected to differ, because they hold creation times. The exit code is 0 when the statuses match and every `.tif` is identical, otherwise 1.
