# The area as GeoTIFF (`tiff_only`) for L1A, L1B and L1C: design

Date: 22 Dec 2026. Repository: joseph2207/BPS-L0-to-L2B at release 2026.12.5. Status: approved by Joseph on 22 Dec, with
their answers to the three open questions in 3.2. Build plan: `docs/superpowers/plans/2026-12-22-area-geotiff.md`. The
design answers Joseph's seven use cases of 22 Dec and does not build on the earlier `tiff-only` branch.

Independent reviews (radar science, BPS and GDAL, catalogue, software, and a builder's reading) looked for problems in
a first version. The corrected version was then tried on 25 real ESA products. Section 4 lists what was found. The rules
in section 5 already include the fixes.

## 1. Intent

A user draws an area, chooses L1A, L1B or L1C, sets `tiff_only=true`, and gets GeoTIFF files that open in QGIS at
the right place on a satellite map, with exactly the area as borders. The values are the ones BPS wrote: no filter,
no calibration, no averaging. The job finds the products itself, newest first, and runs BPS only when ESA's archive
does not have what is needed.

Success: the seven cases below work on ESA MAAP, and the report says which products, dates and BPS versions each file
holds.

It would be a failure, even if everything else works, if:

- a pixel holds a value BPS did not write, or the absolute value and the phase of a pixel come from different samples;
- a file is misplaced on the map, or its borders differ from the area;
- the job spends hours in BPS and gains no ground, or its choice leaves a hole that an available product could fill;
- hours of BPS work are lost because the last step failed;
- the user believes `bps_version` made the data when ESA's version did.

## 2. The seven cases

The rules of section 5 were tried on the catalogue of 22 Dec 2026 (`TOMOGRAPHIC`, coverage 1), on Joseph's two areas:

- case 1 area: `POLYGON ((113.353447 1.369376,113.353447 1.218164,114.340541 1.218164,114.340541 1.369376,113.353447 1.369376))`
- case 2 area: `POLYGON ((114.58558 0.60956,114.58558 0.52828,114.731194 0.52828,114.731194 0.60956,114.58558 0.60956))`

| Case | What the job does | On the real area |
| --- | --- | --- |
| 1. L1A, several passes | Newest L1A date of each pass needed, joined in one grid | 4 products: S2 of 24 Oct, S1 of 3 Oct, S3 of 3 Sep, S2 of 13 Aug. They cover 100% |
| 2. L1A, one pass | The newest L1A that covers the area alone | 1 product: S2 of 21 Dec. It covers 100% |
| 3. L1A, none in the catalogue | Newest L0 of the pass that contains the area, then BPS L1 | Case 2 area with `force_l0=true`: S2 of 21 Dec, one L1 run |
| 4. L1A, none, several passes | Newest L0 of each pass needed, then BPS L1 for each | Case 1 area with `force_l0=true`: the four passes of case 1 |
| 5. L1A, partly covered | ESA's L1A is set aside and the area is made from L0 | Not found today in 1,245 areas (4, no. 2), so tested on a simulated catalogue |
| 6. L1B | As L1A. When L1B does not cover, the job goes to L0 (4, no. 1) | Case 1 area: the same four passes. Case 2 area: the same product |
| 7. L1C | ESA's L1C, else stacks from 3 to 7 L1A dates, else stacks from L0. The files show the newest date of each stack | Case 1 area: ESA's L1C of the same four passes and dates, 100%. Central Sulawesi (121.36 to 121.44 E, 2.35 to 2.27 S): no L1C on 22 Dec, one stack from 7 L1A dates, 100% |

L1A and L1C give two files (absolute values and phase). L1B gives one, because BPS writes no phase in L1B.

The files of cases 1, 2, 6 and 7 were made on 22 Dec from ESA's real products, with trial code (5.5).

## 3. Decisions

### 3.1 Joseph's (22 Dec)

1. `tiff_only` is a new input, on top of release 2026.12.5.
2. L1A and L1C give two TIFF files, absolute and phase. L1B gives one.
3. The files open correctly in QGIS on a satellite map, and their borders are the area's borders.
4. The most recent product of each pass is used, and as many passes as the area needs.
5. A level that does not cover the whole area is set aside, and the job steps back one level.
6. An L1C made by the job uses 3 to 7 L1A products.
7. ESA's own L1A, L1B and L1C are used when they cover the area. Until now the job always made the output level itself.
8. FH, FD and AGB come later.
9. No filter or correction of any kind.

### 3.2 Joseph's answers to the open questions (22 Dec, evening)

1. **What the L1C files hold**: only the newest date of the stack. The two files have the same bands as for L1A.
2. **Which passes to join when no single pass covers the area**: passes of one direction (ascending or descending) when
   they can cover it, both directions only when needed. For the case 1 area these are four ascending passes from 13 Aug
   to 24 Oct.
3. **When ESA's products cover only part of the area**: the whole area is remade from the level below. For L1C this can
   take many hours. In a test on 360 areas, ESA's archive already had 116 of the 178 stacks to make.

### 3.3 Calls I made (for Joseph to check)

Which products:

1. A pass is one swath in one major cycle on one track. "The newest S1, S2 and S3" alone would leave a gap in the
   case 1 area.
2. One pass that covers the area alone is preferred to newer passes joined together, as in case 2. The same holds for
   the dates of one pass: in a test on random areas, 12% of the one-pass plans used an older date alone, where the newest
   date covers 93 to 95% of the area (median). The plan names the newer one.
3. When no level covers the whole area, the job delivers what exists, leaves the rest empty, and reports the share.
4. The job steps back a level only when that reaches more than 1% of the area that the level above does not (5.3).
5. For L1C the newest stack of each pass is used, also when it has fewer than 7 dates (3 are enough), because the files
   show only its newest date.
6. Two rules of 19 Dec do not apply with `tiff_only`: "complete major cycles only", which would hide the newest product
   of case 2, and "a stack goes to L0 when L1A misses a date that L0 has", because ESA's L1A follows a day later.
   The rule that a stack never mixes baselines or BPS versions stays.
7. Products of the orbit drift periods (`CDR` in their names, 3% of L1A) are used for L1A and L1B, as passes with one
   date. They are never stacked.

The files:

8. The newest pass is drawn on top, so each point shows the most recent pass used there.
9. Pixels are square on the ground, about 6 m for L1A and L1C (BPS's azimuth spacing is 6.7 m) and about 18 m for L1B
   (BPS's is 22.4 by 25 m), small enough to keep every BPS sample in the file on ground without layover. EPSG:4326, so
   that the borders can match the area exactly.
10. Where passes join in L1C, the outermost 8 samples and 16 lines of a product are used only if no other product has
    data there (4, no. 21).
11. A product whose values are far too large (4, no. 11) is delivered as it is, with a warning.
12. The TIFFs are delivered as they are, not zipped. If the TIFF step fails after BPS has run, the BPS products are
    delivered as zips instead, so the work is not lost.
13. `desired_output` gains `L1A` and `L1B`, only with `tiff_only=true`. `L1` and `L1C` without `tiff_only` stay as they
    are (`L1C` keeps its 2 to 8 dates).

## 4. Criticalities

### Where the result differs from what the cases may suggest

| # | What was found | What the design does |
| --- | --- | --- |
| 1 | BPS cannot make L1B from L1A. In every version the L1 processor accepts only raw data, and writes L1A and L1B in the same run. | Case 6 steps back to L0 |
| 2 | Cases 3, 4 and 5 will almost never start by themselves. BPS L1 needs four auxiliary files besides the raw data, and ESA publishes its L1A about half an hour after them. No area out of 1,245 needed the step back to L0. | The step exists and works. `force_l0=true` starts from L0 on purpose, and is how to test it |
| 3 | When ESA's products are used, `bps_version` has no effect. ESA's archive holds products of BPS 4.2.2 to 4.5.0. | Plan, report and TIFF tags name the version of each product and say that `bps_version` was not used. `force_l0=true` uses it |

### What the values mean (for the README too)

| # | What was found | What the design does |
| --- | --- | --- |
| 4 | The absolute values are the square root of beta nought, so dB is 20·log10(value). They are not sigma or gamma nought: the same forest differs by 1.8 dB between 23 and 33 degrees of incidence, from geometry alone. | Units in the tags. No correction |
| 5 | The phase of one L1A image looks like noise and does not continue from one pass to the next. Phase differences between polarizations of the same pixel are meaningful. | Said in the README |
| 6 | An L1C file with one date shows the phase of one image, which looks like noise as in L1A. What L1C adds, the phase differences between dates, is not in the file. | Said in the README: interferometry and tomography need the L1C products (`desired_output=L1C` without `tiff_only`) |
| 7 | Where a slope facing the radar is steeper than the incidence angle (layover), several points share one sample: the position is unreliable and some pixels can be empty. | Nothing is filled in. Said in the README |
| 8 | Passes differ in date, incidence angle and moisture, so brightness steps show at their borders. | Passes of one direction when possible (3.2). The report lists them |
| 9 | One L1A sample fills about 8 pixels, so statistics over pixels count samples several times. | Said in the README |
| 10 | Over the forest of the two areas, everything lies 35 to 50 m too far from the radar, in both flight directions. On bare mountains in Chile the same check gives 5 to 17 m. The likely reason: P band sees the ground below the trees, and the elevation model in BPS's tables includes the trees. | No correction, because this is BPS's own geometry. Said in the README |
| 11 | Some products of baseline 01 hold absolute values about a million times too large: 5 of 100 sampled products of BPS 4.2.2 and 4.3.1 (dates from November 2025 to January 2026), none of 172 of later versions. The catalogue does not show it. | With the default `baseline=02` they are avoided: ESA has made 97% of those dates again as baseline 02. Nothing is rescaled. The report gives the typical value of each product, and the log warns above 100 (normal values are 0.04 to 0.9) |

### Coverage and catalogue

| # | What was found | What the design does |
| --- | --- | --- |
| 12 | L0 footprints in the catalogue are 10 to 18 km too wide on the far side of the swath, and up to 5 km on the near side. S1 and S2 of the case 1 area cover 99.999% on paper and 92% in reality. Their sides are straight while the pass curves: from 55 degrees of latitude part of the swath lies outside them, up to 54% of a frame at 70 degrees. | L0 is judged on ESA's L1A footprints of the same pass, or on a trimmed L0 footprint (5.2). Where ESA has no L1A of a pass beyond 55 degrees, part of a file made from L0 can stay empty |
| 13 | Swaths drift by 0.9 km per date, 5 to 6 km over 7 dates. The L1C footprint in the catalogue is the one of the reference date, but L1C has data only where all dates do. In 25 real products the data of L1A and L1B end within 2.4 km of the catalogue footprint (3.2 km in the Himalaya), those of L1C up to 4.7 km inside it. | Footprints are narrowed before the choice (5.2), and the real share is counted on the pixels |
| 14 | A simple "newest first" choice keeps products that the others make useless: 395 instead of 290 over 131 areas. | Useless ones are dropped after the choice (5.2) |
| 15 | The track number of one acquisition changes near 0.5 S. From late November 2025 to April 2026 ESA's L1A exists in two baselines. | One acquisition is recognised by its datatake id. For one date the chosen baseline is used, else the highest |
| 16 | One catalogue request in 16 hangs until its time-out, and works at the second try. | The time-out goes from 60 to 20 seconds |

### BPS, GDAL and the job

| # | What was found | What the design does |
| --- | --- | --- |
| 17 | The TIFFs inside BPS products are in radar geometry with a few tie points. QGIS cannot place them correctly on terrain. | Each pixel is found through BPS's own latitude and longitude tables, which include the terrain (5.5) |
| 18 | L1C may have 3 polarizations (HH, the mean of HV and VH, VV) instead of 4. GDAL pairs bands by number, so joining the two kinds would put values in the wrong band. | Bands are read from each product's annotation. Every product is first described with all the bands of the output, the missing ones empty |
| 19 | Today's stack export zips and deletes each stack at once, before the TIFFs could be made. | The export is off with `tiff_only`, and nothing is deleted before both TIFFs are finished |
| 20 | GDAL works out which part of an image it needs from 529 points only, and can lose pixels at the edge of a pass: 1,523 of 51 million with little memory. | It looks at every pixel instead (5.5). The file is then the same whatever the memory |
| 21 | BPS's L1C images fade to zero over 5 samples (about 250 m) and 5 lines on one side, and the border of their data can slant by 3 samples and 7 lines (7 real products). On top of another pass the fade shows as dark lines. | Where passes join, the outermost 8 samples and 16 lines (about 400 m and 110 m) are used only if no other product has data there |
| 22 | A 7-date stack needs about 49 GB of memory from L1A and 76 GB from L0. Today memory is checked before the plan exists. | With `tiff_only` it is checked after the plan is printed, and only if BPS has to run |
| 23 | GDAL needs temporary files to place an image. Where it can write none, it goes on and leaves holes: 2 to 7% of the pixels of the test areas, in the folder where the tests run in the Docker image. The job's own folder can be written. | They are kept in memory, and an error of GDAL, or a lack of memory, ends the TIFF step with its message |

Still to check on MAAP: the BPS runs that this job starts (cases 3, 4 and 5, and a stack of case 7) and their times.

## 5. Rules

### 5.1 Inputs

- `tiff_only`: `true` or `false` (default). With `true`, `desired_output` must be L1A, L1B or L1C, or the job stops with
  "tiff_only works with desired_output L1A, L1B or L1C in this release."
- `desired_output=L1A` or `L1B` with `tiff_only=false` stops with "desired_output=L1A needs tiff_only=true. For the BPS
  products themselves use desired_output=L1."
- `force_l0=true` also works with L1A and L1B: the job starts from L0 and uses `bps_version`.
- An area with parts on both sides of the 180th meridian is refused with `tiff_only`. It can be run as two areas.
- `mission_phase`, `global_coverage`, `baseline`, `plan_only` and `refresh_plan` work as today.

### 5.2 Which products

1. **Search** the level's product type in the chosen phase and coverage, in a box 0.1 degrees wider than the area. For
   one acquisition and frame, take the chosen baseline, else the highest, then the newest creation.
2. **Narrow each footprint** on its two range sides: 3 km for L1A and L1B, 6 km for ESA's L1C. For a stack the job would
   make, take the ground common to its dates, narrowed by 3 km. For L0, use the footprints of ESA's L1A of the same pass
   (any date) that the raw slice makes, narrowed by 3 km. Where ESA has none, cut the L0 footprint by 18 km on the far
   side and 5 km on the near side. Far is west for an ascending pass and east for a descending one, since Biomass looks
   left. Raw slices overlap by 22 seconds, and BPS makes frames 5n - 4 to 5n from slice n. So a frame of ESA's L1A counts
   for the slice that its number names, if at least a third of it lies there (a slice can be cut short, and see 4, no. 12).
   A slice does not count for the ground of any other frame, also not for the last frame of the track before.
3. **One pass alone** (case 2): if one acquisition covers the area, take the newest such one, and only the frames that
   touch the area.
4. **Joined passes** (case 1): otherwise go through the newest date of each pass, newest pass first, and add a product
   when it covers ground still missing. If ground is still missing, add among the older dates the product that covers
   most of it, and repeat. Then drop, oldest first, every product whose ground the others cover, but never one that an
   older date of its own pass would replace.
5. **Direction**: step 4 runs on the ascending passes alone and on the descending passes alone. If one of
   them covers the area, it is used (if both do, the one with the newer product). Otherwise the better one is used,
   unless both together cover at least 1% more of the area.
6. **Slices**: where a chosen raw slice and the one flown just before or after it overlap in the area, and ESA has no
   L1A that shows which of them gives the frame, both are used. BPS still makes each frame once.

The area counts as covered from 99.9%, and a product is added when it brings at least 0.1% of the area. For L1C the
units are stacks with at least 3 dates, and the date of a stack is its newest one.

### 5.3 Which level

| Output | Levels, in this order |
| --- | --- |
| L1A | ESA's L1A, then L0 |
| L1B | ESA's L1B, then L0 |
| L1C | ESA's L1C, then stacks from ESA's L1A, then stacks from L0 |

- The first level that covers the area is used alone.
- A level that does not cover the area is set aside for a lower one if the lower one covers more of the area, and
  reaches more than 1% of it that the levels above cannot deliver. Making the same pass again gives no new ground, so
  what they have of that pass counts with its full footprint, and what they have of other passes with the narrowed one.
  For L1C only stacks of at least 3 dates count. Every level is looked at until one covers the area. If none does, the
  best one is used with the rest left empty.
- `force_l0=true` uses L0 only.
- If no level has anything over the area, the job stops with a message, as today. If the chosen level needs BPS and BPS
  cannot run here (memory, DEM or FNF folders), the job stops and says why. It does not fall back to a worse level.

### 5.4 Making products

- **L1A or L1B from L0**: for each pass chosen, the newest date that has its RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC. Dates
  without them are listed in the plan as not usable yet. Framing and BPS L1 run as with `desired_output=L1` today.
- **L1C from L1A**: for each pass and frame chosen, the L1A dates of one major cycle, one baseline and one BPS version
  (the chosen baseline if it has 3 such dates, else the set with the most dates), the newest 7. A date whose footprint
  overlaps the others by less than 70% is left out, also when it is the newest. Stacking runs as with
  `desired_output=L1C` today.
- **L1C from L0**: every date of the pass (3 to 7, the newest 7), BPS L1 for each, then stacking, as today.
- **ESA's L1C**: only the newest date of each stack is downloaded.

BPS L1 takes 5.5 to 7.3 minutes per run on MAAP. The plan gives the number of runs and the time.

### 5.5 The GeoTIFF

- **Grid**: EPSG:4326, north up. The borders are the area's west, south, east and north limits, exactly. A whole number
  of pixels fits between them, so the pixel is at most 6 m (L1A, L1C) or 18 m (L1B), measured at the area's latitude
  nearest the equator. For an area that is not a rectangle, pixels outside it are no-data.
- **Position**: from the `geometry/latitude` and `geometry/longitude` tables of each product (`*_lut.nc`), placed on the
  image by their azimuth and slant range times. For L1B, the ground range columns are converted with the product's
  own `groundToSlantCoefficients`, at every column. GDAL's geolocation arrays do the inverse, with `errorThreshold=0`,
  `SAMPLE_GRID=YES` and `SAMPLE_STEPS=ALL`. Empty table nodes are declared as no-data.
- **Value**: the BPS sample at the pixel centre (nearest neighbour), for the absolute values, the phase and every band
  alike. No averaging, also in the overviews. No-data is -9999, as in BPS.
- **Order**: products are drawn oldest first, so the newest is on top. A pixel takes all its bands from one product
  (`UNIFIED_SRC_NODATA=YES`). When an L1C file joins several products, they are drawn whole first, and then once more
  without the outermost 8 samples and 16 lines of their data.
- **Bands**: the polarizations as BPS names them (`HH`, `HV`, `VH`, `VV`, and `XX` for the mean of HV and VH in L1C).
- **Units**: absolute values are linear, the square root of beta nought. Phase is in radians.
- **File**: float32, tiles of 512, DEFLATE (lossless), bands stored separately, BigTIFF when needed, internal overviews.
  The file is made in blocks of 4096 pixels, up to four at a time, with all passes joined in each block, so each tile is
  compressed once and no temporary file is needed.
- **Tags**: level, units, products from top to bottom (id, date, direction, BPS version, made by ESA or by the job),
  share of the area with data, what was left out, and "nearest BPS sample, no filter or correction".

Checked on 22 Dec with trial code:

- **Right sample**: with images whose samples hold their own line and column number, 100% of the pixels hold the nearest
  sample in L1A and L1C, and 97 to 100% in L1B (the others hold its neighbour, on steep slopes).
- **Real products**, 18 of ESA's (cases 1 and 2 at the three levels, and bare mountains in Chile): the borders are off
  by 0, every value is a BPS sample, and the absolute value and the phase of a pixel come from the same sample. The four
  passes of case 1 cover 100% of the area and fit together within 10 m.
- **Position**, against the slopes of the Copernicus elevation model: within 17 m on bare ground, for ascending and
  descending passes, L1A and L1B. For forest see 4, no. 10.
- **QGIS** 4.4.1 shows the files in place over a satellite image, with the names of the bands and the no-data value.
- **Versions**: products of the seven BPS versions in ESA's archive (4.2.2 to 4.5.0) have the same format.

Measured for the case 1 area (18373 x 2816 pixels, 4 bands, 4 processors): about 0.34 GB per L1A or L1C file and 0.08 GB
for L1B, 69 seconds for the two L1A files, 94 seconds for the two L1C files and 26 seconds for L1B, 3 to 4 GB of memory.
The downloads are 2.4 GB for L1A, 0.7 GB for L1B, 2.3 GB for L1C, and 7.2 GB for L1A or L1B from L0.

### 5.6 Outputs and report

- File names: level, centre of the area, first and last date, who made the data, and the content, for example
  `L1A_N0129_E11385_20260813_20261024_ESA_abs.tiff` and `..._ESA_phase.tiff`. The maker is `ESA` or, for instance,
  `BPS4.5.0`, so that runs with different versions do not overwrite each other.
- On Insula they are in the `products` output. In a local run they are in `outDir/v<version>/TIFF/`.
- `run_report.json` gains `tiff`: the level used, the share that each level covers on paper, the share of pixels with
  data, the products from top to bottom with pass, date, direction, BPS version, typical value (the median of HH) and
  outline (for L1C also the dates of the stack), and a newer pass that is not used: of the other direction, or of any
  direction when one pass covers the area alone.
- The plan prints the same before anything is downloaded, with the number of BPS runs, the size of the files and the
  date of the catalogue search. A saved plan is used again as today, and `refresh_plan=true` searches again. The disk
  check counts the TIFFs at their size before compression.
- BPS products are not exported, except one that cannot be placed on the map (5.7). In a local run, those the job made
  stay in `outDir/v<version>/`.

### 5.7 When something fails

| What happens | What the job does | Exit code |
| --- | --- | --- |
| An ESA product cannot be downloaded | Stops with the reason. In a local run, running again continues from there | 1 |
| An ESA product has no usable geolocation table | Leaves it out, names it, delivers the rest | 2 |
| A product that the job made has no usable geolocation table | Leaves it out, names it, delivers the rest, and this product as a zip | 2 |
| BPS fails on the first pass or stack | Stops with the reason, as today | 1 |
| BPS fails on a later one, or on one date of a stack | Leaves it out, names it, delivers the rest | 2 |
| The TIFF step fails after BPS has run | Delivers the BPS products as zips, with the reason in the report | 2 |
| No pixel of the area has data | Says so, delivers no TIFF. After a BPS run it delivers the BPS products, as in the row above | 1, after a BPS run 2 |

The job does not look for a substitute when a product fails: the hole stays empty, and the report says why.

## 6. Approaches

1. **Read BPS's tables and let GDAL place the samples (proposed).** GDAL and netCDF4 are already in every BPS
   environment. It uses BPS's own terrain geometry, and it is the version checked in 5.5.
2. **Give QGIS the BPS TIFFs with their tie points.** Almost no code, but the points are too few for terrain, the
   borders would not be the area's, and passes could not be joined.
3. **Compute positions again from the orbit and a DEM.** Independent of BPS's tables, but it needs the DEM folders for
   every job and would no longer be BPS's geometry.

For the products, the alternative to choosing was to take every pass over the area and draw the newest on top. It is
simpler for ESA's products, but it would cost hours of BPS per useless pass from L0 or L1A.

## 7. Code changes

| File | Change |
| --- | --- |
| `config.py` | `tiff_only`, `L1A` and `L1B` in `OUTPUTS`, the messages of 5.1, the limits on dates as properties (3 to 7 with `tiff_only`, else 2 to 8), the template |
| `tiffplan.py` (new) | Search, narrowing, choice, level decision, grid, estimates, plan text |
| `geotiff.py` (new) | Runs with the chosen BPS version's Python, as `auxread.py` does: reads the tables, describes each pass or stack with all output bands, warps, cuts the polygon, adds overviews and tags, returns the share of pixels with data |
| `tiffrun.py` (new) | Downloads ESA's products or calls `run_l1` or `run_l1c` on the plan's passes and stacks with the export off, then `geotiff` into temporary files, then the final names and the report. The report on disk says "failed" until the TIFFs exist |
| `plan.py` | Three calls to `tiffplan`. `tiff_only` enters `inputs_hash` only when true, so saved plans of other runs stay valid |
| `l0plan.py` | `find_passes` can skip the complete-cycle rule and can require AUX_TEC. A default size for `STA__1S` |
| `l1cplan.py`, `l1run.py`, `l1crun.py` | The limits on dates from the inputs in place of the constants. For L1B, a run without its L1B product counts as failed |
| `catalogue.py` | Request time-out of 20 seconds. Reads the ids of the orbit drift products, which the other outputs keep leaving out |
| `runner.py`, `__main__.py` | Call `tiffrun`. With `tiff_only`, folders and memory are checked after the plan is printed, and only if it needs BPS. The `check` command says that it cannot know this yet |
| `intellect.py` | TIFFs in the report go to `products` as they are |
| README, `intellect/` | The input, the outputs, how to view them in QGIS, and the limits of section 4 |

L1, L1C, FH, FD and AGB without `tiff_only` keep their behaviour, except for the catalogue time-out.

For Joseph's service on Insula: a new input `tiff_only` (`false`, `true`), and `L1A` and `L1B` in `desired_output`.

## 8. Checks and tests

- **Choice of products and levels**: one test per case on real catalogue records of the two areas, plus simulated holes,
  both directions, two baselines, a useless product, a track number that changes, stacks with 2, 3 and 7 dates, and a
  level below that gains nothing.
- **GeoTIFF**, in CI with the Python of every BPS version: a small crop of a real BPS table (only this test data is
  copied from the `tiff-only` branch) with images whose values are their own line and column, so a test can say which
  sample each pixel holds. Borders, a free-form area, two overlapping products, the edges of L1C, L1B columns, L1C with
  3 and with 4 polarizations, holes in the table, the same file with little and with much memory, a product with values
  that are too large.
- **The run**: the BPS stand-in used by today's tests, from ESA's products, from L0 and from L1A, with each failure of
  5.7.
- **On MAAP, by Joseph**, each file over a satellite map in QGIS: `plan_only=true` for all cases, then case 2 (L1A and
  L1B), case 1, case 3 (one L1 run), case 7 with ESA's L1C on the case 2 area, case 7 with a stack made by the job, then
  case 4 (at least 4 L1 runs). ESA publishes L1C 4 to 9 days after the last date, so the area for the stack is chosen on
  the test day.

## 9. Not in this delivery

FH, FD and AGB as TIFF; date ranges; a choice of pixel size, map projection or polarization; decibels; interferograms.
