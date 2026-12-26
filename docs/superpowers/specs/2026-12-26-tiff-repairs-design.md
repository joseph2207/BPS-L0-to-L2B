# Repairs and three new rules for `tiff_only`: design

Date: 26 Dec 2026. Repository: joseph2207/BPS-L0-to-L2B at release 2026.12.6. Status: waits for Joseph's approval.
It builds what Joseph chose on 26 Dec from the report "BPS job: all use cases and their criticalities". Codes such as T1
or S3 are the numbers of that report. What is not named here stays as in the design of 22 Dec
(`2026-12-22-area-geotiff-design.md`).

## 1. Intent

For L1A, L1B and L1C with `tiff_only=true`:

1. **BPS makes only what ESA lacks** (decision 1). This replaces Joseph's answer of 22 Dec, "remake the whole area".
2. **An optional third file** holds BPS's own incidence angle and gamma nought table (decision 2).
3. **One image that covers the area alone** is used only if it is at most 60 days older than the newest (decision 3).
4. **Repairs**: a failure no longer loses finished work, an incomplete file says so in its name, BPS never runs for
   nothing, and the plan and the report say what matters.

The first two files keep BPS's values unchanged: no filter, no correction, no averaging.

It would be a failure if finished work is lost because something else failed, if an incomplete file can be taken for a
complete one, if a file does not say which products ESA made and which the job made, or if BPS makes a product that ESA
already has.

## 2. One question for Joseph: how old may the images of one direction be?

Decision 3 was tried on ESA's L1A of 22 Dec. **Alone it does not repair the example that I gave for it.** In that area
of the Amazon the newest image flies in the other direction, so Joseph's answer of 22 Dec ("one direction when
possible") brings old images back: the file shows 29 January 2026 and 30 December 2025 in place of 24 December 2025,
although an image of 21 December 2026 covers 98% of the area.

So one direction needs a limit too. **I propose 180 days**: images of one direction are used alone only if no image of
the other direction is more than 180 days newer. The example then shows 21 December 2026, and an older image only in
the remaining 2%.

For random areas in Borneo, the Amazon and the Congo (about 600 of 30 km and of 50 km, 270 of 100 km), the table gives
two shares. "Old": the file shows images that are on average more than 60 days older than the newest one there.
"Both": the file holds images of both directions, which lie about 100 m apart on forested hills (S1).

| Rule | 30 km | 50 km | 100 km |
| --- | --- | --- | --- |
| Today | old 14%, both 1% | old 10%, both 2% | old 20%, both 7% |
| 60 days for one image, any age for one direction | old 4%, both 1% | old 9%, both 2% | old 20%, both 7% |
| **60 days for one image, 180 for one direction** | old 1%, both 4% | old 4%, both 9% | old 4%, both 26% |
| 60 days for both | old 0%, both 7% | old 0%, both 15% | old 0%, both 36% |

- This matters at times like now, when Biomass has just come back over many areas in the other direction. On four dates
  that I tried, from 15 June to 1 October 2026, the limit for one direction changed no file.
- The price of 180 days: an area of 50 km in the Congo shows 23 July and 10 August, although an image of 14 December of
  the other direction covers 99% of it.
- On 22 December, cases 1 and 2 show the same images as today under each of these rules. With 60 days for both, case 1
  mixes the two directions from the first descending image after 23 December. With 180 days it stays in one
  direction at least until 22 April 2027.

## 3. The difference on a real area

L1C, 100 x 99 km in Borneo (112.28 to 113.18 E, 0.15 S to 0.74 N), with ESA's catalogue of 22 Dec:

| | Today | New |
| --- | --- | --- |
| ESA's L1C covers | 83.6% | 83.6% |
| ESA's L1C in the file | none | 6 products |
| BPS makes | 7 stacks from ESA's L1A, 1.2 to 4.2 hours | the 1 stack that ESA lacks, 10 to 36 minutes |
| The file covers | 100% | 100% |

The new planner was also tried on random areas, on ESA's real footprints:

- **Less work, same ground.** Where L1C needs BPS, it makes on average 1.3 stacks instead of 2.3 (areas of 50 km), 1.3
  instead of 5.5 (100 km) and 1.7 instead of 13.6 (200 km). The ground that the file covers stays the same within 2% of
  the area.
- **More ground when products are missing.** With 30% of ESA's L1A, L1C and L0 taken away from the catalogue, files of
  100 km that need BPS hold on average 97% instead of 92% for L1C, and 96% instead of 92% for L1A.
- **No search of L0 for nothing**: 0 instead of 16 in 108 areas.

## 4. Rules

### 4.1 Which images are shown

As in section 5.2 of the design of 22 Dec, with these changes. For very large areas "1% of the area" is at most 500 km²
and "0.1% of the area" at most 50 km², today without such a limit (T7).

1. One acquisition that covers the area alone is used only if no other image there is more than 60 days newer, except on
   at most 1% of the area.
2. Images of one direction alone are used only if no image of the other direction there is more than 180 days newer,
   except on at most 1% of the area (section 2).
3. When passes are joined, an earlier date of a pass is also added where it is more than 60 days newer than the image
   that shows there. A product whose ground the others cover is dropped only if they show nothing there that is more
   than 60 days older than it. Both count only on more than 1% of the area.
4. Of the possible stacks of one frame, those with at least 3 dates come first, then the chosen baseline, then the set
   with the newest date, no longer the one with the most dates (S8).

### 4.2 What BPS makes

1. The levels are looked at in the same order as today: ESA's products of the output first, then, for L1C, stacks from
   ESA's L1A, then L0. The job stops looking when the area is covered.
2. BPS makes a stack or a frame only if it brings ground that ESA's products of the levels above do not have, at least
   0.1% of the area. From an L0 slice it skips the frames that ESA has of that date.
3. Then the choice of 4.1 is made from ESA's products and these additions together.
4. A level is added only if it brings more than 1% of the area that the levels above cannot give, as today.
5. The outline of the raw data loses 3 seconds (about 20 km) at each end, where BPS makes no frame that ESA lacks (T3).
6. `force_l0=true` works as today, with the choice of 4.1: BPS makes everything from L0. It is the way to a file of one
   BPS version.

A file can now hold products of ESA and of the job. The name says so (`ESA_BPS4.5.0`), and the plan, the report and the
tags name the maker and the BPS version of each product. `bps_version` counts only for what the job makes.

### 4.3 The third file

`tiff_angles=true` (default `false`, only with `tiff_only=true`) adds `..._angles.tiff` with the same borders and
pixels. Each pixel has the tables of the product that the other files show there, and is empty where they are empty.

| Band | BPS's table | Meaning |
| --- | --- | --- |
| 1 `incidenceAngle` | `geometry/incidenceAngle` | Degrees, without the slope of the terrain |
| 2 `gammaNought` | `radiometry/gammaNought` | Factor that includes the slope: gamma nought = absolute value² x factor, in dB 20·log10(absolute value) + 10·log10(factor) |

- BPS writes these tables at points 40 to 165 m apart. Between them the values are interpolated linearly, as BPS does
  when it uses such tables. Only this file is interpolated.
- The job applies nothing: the user decides whether to use the factor. The file is not called "gamma", because it does
  not hold gamma nought.
- It is made after the other two, in a step of its own. If that fails, the first two files stay as they are.
- Tried on real products in eight places, at the three levels, at the borders of L1C images and where up to four
  products overlap: the same pixels as the absolute values, without exception. The angle is within 0.005 degrees of an
  independent calculation, and the factor is off by more than 1% in at most 9 of 29,000 pixels. For the case 1 area it
  takes 32 seconds and 0.14 GB.
- In very steep terrain BPS's factor can be negative or huge (0.01% of the points, 0.25% in one product of BPS 4.2.2).
  It is delivered as it is, and the README says so. It also says that BPS counts only the slope across the flight
  direction.
- A product without these tables (none in 25 products of 7 versions) stays empty in this file.

### 4.4 When something fails (T4)

The exit code is 2 in every row, or 1 when there is nothing to deliver. The log and the report name what is missing.

| What happens | What the job does |
| --- | --- |
| A download fails, or MAAP's login does not answer | Goes on, tries it once more after everything else, then leaves it out |
| BPS fails on a pass, a stack or a date, or an unexpected error stops one of them | Goes on with the others |
| BPS makes nothing of the first two stacks from ESA's L1A | Does not run BPS again |
| BPS makes nothing of the first two passes from L0 | Does not try the other passes |
| A stack needs more memory than there is | Leaves it out and makes the others |
| BPS cannot run at all: too little memory, no DEM or other folder, no readable AUX file | Delivers ESA's part. Without such a part it stops after the plan, before any download, as today |
| The account may not download L0 | Delivers what does not need L0 |
| The disk is full | Stops BPS and draws what is ready |
| The third file cannot be made | Delivers the first two |
| The first two files cannot be made | Delivers BPS's products as they are, as today. `plan.json` names those of ESA |

- An invalid token stops the job at its start, as today. One that expires later counts as a failed download.
- On the MAAP service the downloads of a failed pass or stack are deleted, so that failures do not fill the disk. In a
  local run they stay for the next run.
- When MAAP or the user stops the job, nothing can be delivered: MAAP saves only the outputs of jobs that end by
  themselves. A local run continues at the next start, as today.
- These rules hold for `L1` and `L1C` without `tiff_only` too, which today stop when their first pass or stack fails.
  FH, FD and AGB follow in their own delivery (F3).

### 4.5 Files that are not complete (T5)

A file is partial when less than 99% of the area has data, or when something that the plan chose failed.

- Its name says so: `L1C_N0030_E11273_20251230_20261214_ESA_BPS4.5.0_partial_abs.tiff`. It is delivered like a
  complete one.
- The log and the report say why: which products failed, or that ESA has no data there.
- The exit code is 2 only when something failed. Where ESA simply has no data, the file is partial and the exit code
  is 0. In 120 random areas of each size this was so for 3% of L1A and 7% of L1C at 50 km, 4% and 10% at 100 km, and
  for 4% and 29% of 75 areas of 200 km.
- These count as failed: a stack that was planned and is not in the file, also one left out for too few dates, a frame
  from L0 that BPS tried and did not make, and a date that BPS could not make and that is missing from its stack.
- The log warns when the share with data is more than 1% of the area below the plan's, as in very steep mountains.

### 4.6 What the plan and the report say

For the area of section 3 the plan would begin like this:

```
GeoTIFF of the area, L1C: 100.0% covered by ESA's L1C and stacks that BPS 4.5.0 makes from ESA's L1A
Images from 2025-12-30 to 2026-12-14, baseline 02, made with BPS 4.4.5 and 4.5.0
Ascending images show 68% of the area, descending ones 32%: on forested hills they can lie about 100 m apart
Looked at, in this order: ESA's L1C 83.6%, with stacks from ESA's L1A 100.0%
Passes, the newest on top:
  2026-12-14 S1_G01_M06_T029 F001, ascending: BPS 4.5.0 makes it from 7 dates since 2026-11-26 (ESA's L1A, baseline 02)
  2026-11-14 S3_G01_M05_T029 F002, ascending: BIO_S3_STA__1S_20261114T221423_..._E16W8O (ESA, BPS 4.4.5)
  ...
About 1 stack. ESA's own stacks usually follow one to three weeks after their last date
...
desired_output=L1A needs no BPS here and shows images from 2026-11-17 to 2026-12-20.
```

New lines, each only when it applies:

- the first and last date and the BPS versions (S4, T12). The baseline and the warning for baseline 01 (S11) concern
  only ESA's products and stacks from ESA's L1A: the baseline of raw data says nothing about the images made from it;
- the share of each direction when the file holds both (S1, S2);
- for L1C: that ESA's own stacks follow (T1), and the dates that L1A would show without BPS where it covers the area as
  well, because ESA often has newer images only as L1A (T8, S9). This costs a few more requests to the catalogue;
- why nothing was found: too few dates for a stack, only dates of an orbit drift, data in the other mission phase, or
  product names that the job does not understand (T8, T12);
- the centre and the size of the area, before anything else and for every output (T10);
- progress while the catalogue is searched: a line per level, and for L0, which can take a hundred requests, a line per
  pass (T9);
- after the files: the products without BPS's correction of radio interference, read from `rfiCorrectionFlag` (S6).

### 4.7 Inputs (T10, T13)

- A setting written twice with different values stops the job with a message, as a wrong one does. Today the last one
  wins.
- An empty optional setting counts as not given.
- A run deletes the `run_report.json` of an earlier run in the same folder when its inputs are accepted. `check` and
  `plan` leave it.

### 4.8 `L1` and `L1C` without `tiff_only` (T11, T13)

- An L0 pass is left out before the download when it gives no product over the area: ESA has no frame of it there, and
  its outline over the area lies within 18 km beside ESA's frames of the same flight. For this the area counts 5 km
  longer to the north and south. The plan names the passes left out, and `force_l0=true` processes them all the same.
  Tried on 720 areas of 10 and 30 km, all 986 real passes that give a product were kept, and 874 of 876 useless ones
  were left out. With 30% of ESA's L1A taken away, 28 of 1,905 useful passes were left out too: nearly all of them show
  2% of the area or less, the largest 12%. Each useless pass costs a download of about 12 GB.
- A date that overlaps the others by less than 70% drops out of its stack, as with `tiff_only` from ESA's L1A. Today the
  whole stack is left out after all its L1 runs. The report names the date, and it does not count as a failure.

### 4.9 README

How to average (square the values, average, then 10·log10: S5), the two directions (S1), L1C against L1A (S9), the third
file, partial files, disk, memory and time for large areas (T9), and the new input for the MAAP service. Also:

- The `bps_version` of ESA's products gives a mixed file of one version, where ESA used a version that the image has.
- A partial file of an earlier run stays beside the complete one.
- Beyond 55 degrees of latitude the outline of raw data in the catalogue can miss ground that BPS would give, today as
  well. A larger area helps there.

## 5. Approaches

1. **ESA's products first, BPS only for the ground that they lack, then one choice from both (proposed).** This is what
   "only what ESA lacks" says. A newer stack that BPS could make is left out where ESA already has an older one, so at
   200 km the images are on average 19 days older than the newest possible ones.
2. **One choice from everything that ESA has and BPS could make.** At 200 km the images are only 4 days older, but BPS
   makes one more stack per job (2.6 instead of 1.7) and also works where ESA has images.
3. **One level per file, as today, with better words.** No code for mixed files, but hours of BPS for what exists.

For the third file, the alternatives were more bands in the first file, which would change it for everybody, or a file
of gamma nought, which would be a correction made by the job.

## 6. Calls I made (for Joseph to check)

1. BPS adds no newer stack where ESA has an older one (approach 1 of section 5). The plan names the dates that L1A
   shows.
2. `partial` starts below 99% of the area, also when ESA simply has no data there.
3. The job gives up on BPS after two stacks or passes without any result, not after one as today. With a broken BPS this
   costs one more unit before the job ends: minutes for a stack from ESA's L1A, up to 2.6 hours for a pass from L0.
4. When BPS cannot run, the job delivers a partial file of ESA's products instead of nothing.
5. The job does not look for a substitute when a product fails, as today. A new job plans again. A rerun in the same
   folder keeps its plan and gets only what is missing.
6. The new input is called `tiff_angles`.
7. `L1` and `L1C` without `tiff_only` keep their own rules for the choice of passes, and still make every finished pass.
8. The comparison of 3 and 7 dates (T6) comes first on MAAP, so stacks keep up to 7 dates.

## 7. Code changes

| File | Change |
| --- | --- |
| `tiffplan.py` | The rules of 4.1 and 4.2, a level per product, estimates and limits for both makers, the lines of 4.6 |
| `tiffrun.py` | ESA's products, then BPS's, in one report. The names, `partial`, the second try, the step of the third file |
| `geotiff.py` | The two tables on the pixels of the image, the interference flag |
| `l1run.py`, `l1crun.py` | Failures of 4.4, frames to skip per date, the date that drops out of a stack |
| `l0plan.py`, `l1cplan.py` | The passes left out in 4.8, the reasons and progress lines of 4.6 |
| `download.py`, `auth.py` | A login that does not answer is a failed download, any damaged zip is downloaded again |
| `config.py`, `plan.py`, `__main__.py` | `tiff_angles`, 4.7, the area's line, ESA's part when BPS cannot run |
| README, `intellect/` | 4.9 |

FH, FD and AGB keep their behaviour, except for 4.7, the area's line, and a login that is tried longer. A saved plan of
release 2026.12.6 with `tiff_only` is made again.

For Joseph's service on MAAP: a new input `tiff_angles` (`false`, `true`).

## 8. Checks and tests

- **The choice**: a test per rule of 4.1 and 4.2 on real catalogue records, and today's tests, of which the few that
  prescribe an old rule change. Then old and new planner side by side on random real areas, as in section 3.
- **The run**: with the stand-in for BPS, each row of 4.4, a second run after a partial file, and a file from ESA's and
  BPS's products together.
- **The third file**: with the Python of every BPS version, in CI: the same pixels as the first file, also with the
  empty border of an L1C image and with two products that overlap, the tables between their points, empty points, L1B
  columns.
- **On ESA's real products** that are still on this machine: cases 1 and 2 give the same two files as release 2026.12.6.
- **On MAAP, by Joseph**: `plan_only=true` for the area of section 3, then a small L1C area where ESA lacks a stack, and
  case 1 with `tiff_angles=true`.

## 9. Not in this delivery

FH, FD and AGB (F1 to F13, decisions 4 and 5), 3 dates instead of 7 (T6), the comparison of an L1A from L0 with ESA's
(S10).
