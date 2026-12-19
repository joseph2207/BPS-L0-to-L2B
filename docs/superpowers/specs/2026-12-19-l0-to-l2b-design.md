# BPS L0 to L2B image: design

Date: 19 Dec 2026. Repository: joseph2207/BPS-L0-to-L2B, seeded from joseph2207/BPS-multi-versions at
48eb4fe (with its history). Status: draft for Joseph's approval.

## 1. Intent

Users of ESA MAAP, on MAAP Processing (Insula Intellect) or with podman/docker, want Biomass products
from L0 up to L2B for their own area, processed with the BPS version they choose, without knowing BPS.
Comparing BPS versions is one of the main reasons to choose one.

BPS-multi-versions already does L1C to L2B on Intel and ARM. This repository extends the chain down to
L0 in a separate image, so BPS-multi-versions stays unchanged. A user sets an area and a desired output;
the job finds the highest level the MAAP catalogue offers for each stack, makes everything below the
output with the chosen BPS version, and selects every input product and AUX file itself.

## 2. Goals, non-goals, anti-goals

Goals:

- One image for linux/amd64 with BPS 4.4.2, 4.4.3, 4.4.4, 4.4.5 and 4.5.0. Each version has one
  environment with all seven processors: L1 framing, L1, stack, L2A, L2B FH, L2B FD and L2B AGB.
- desired_output accepts L1, L1C, L2A, FH, FD and AGB.
- Each stack starts from the highest level the catalogue has, strictly below the output (section 6.2).
- A new optional input, force_l0, makes every stack start from L0.
- Every input comes from the MAAP catalogue automatically: RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, AUX_TEC,
  AUX_INS, AUX_PP1, AUX_PPS, L1A (SCS__1S), L1C (STA__1S), the AUX_PP2 files and the previous FD, as
  today.
- The same ways to run as today: the CLI (run, plan, versions, check), plan_only, and the Intellect
  service with outDir/products (one zip per product) and outDir/report (one zip).

Non-goals:

- ARM images. The channel has no linux-aarch64 packages for the L1 framing, L1 and stack binaries.
- Any change to BPS-multi-versions.
- New inputs other than force_l0: no date range, no frame list, no manual frame choice.
- Delivering catalogue products as outputs: the output level is always made by the job.
- Starting from L1B (DGM__1S) or other L1 products.

Anti-goals (a failure even if the rest works):

- The MAAP token appears in any log, message, plan, report, image layer or output.
- A stack mixes L1 products from different processing runs (catalogue L1A beside L1 made by the job).
- The job uses catalogue L1A or L1C without saying so, which would mislead a version comparison.
- A run fails after hours for something it could have checked at the start: a missing resource folder,
  an AUX type the chosen version can't read, an input with no products.
- The L1C to L2B steps behave differently from BPS-multi-versions today.

## 3. Decisions (Joseph, 19 Dec 2026)

| # | Topic | Decision |
| --- | --- | --- |
| 1 | AUX_INS, AUX_PP1, AUX_PPS | They are in the MAAP catalogue. The job takes them from there, with the version check of section 6.6. |
| 2 | Partial L1A stacks | When L1A misses a date that L0 has, the whole stack is made from L0. |
| 3 | Intellect limits | No limits on time or computing to design for. plan_only still shows estimates. |
| 4 | L2B coverage | As today: every stack over the tile or block, whatever level it starts from. L1C is expected to exist in most L2B cases. |
| 5 | Dates for L1 | Every date a stack would use: all repeat cycles of the chosen global coverage and mission phase over the area. plan_only shows the count first. |
| 6 | Products delivered | Every product of the output level, one zip each. |
| 7 | force_l0 | Yes: an optional input, false by default. |
| 8 | Repository | BPS-L0-to-L2B, seeded from BPS-multi-versions with its history. Image ghcr.io/joseph2207/bps-l0-l2b. |

### Calls I made (for Joseph to check)

1. Decision 4 read as: for FH, FD and AGB a stack without L1C still falls back to L1A, then L0, and covers
   the whole tile or block (6.2).
2. L1, L1C and L2A outputs cover the stacks and frames that touch the AOI itself; tiles stay for L2B (6.2).
3. Catalogue L1C stacks are used as they are; only L1A is compared with L0 for missing dates (6.2).
4. With force_l0, catalogue L1A and L1C only tell the job frame numbers and footprints (6.2).
5. AUX_INS and AUX_PP1 are chosen per L0 product and AUX_PPS per stack, by validity, taking the newest file
   the chosen version can read, as ESA's JOBuilder does (6.3, 6.6).
6. Cycles whose L1 inputs aren't all in the catalogue are left out and don't count against L1A (6.3).
7. The run goes stack by stack, and the first stack of each start level is a gate that stops the run if it
   fails (6.8).
8. A failed L1 date drops out of its stack; the stack goes ahead with 2 or more dates (6.8).
9. Memory: refuse under 20 GB and warn below ESA's container figures (64 GB for stacking), as today (6.8).
10. When a run needs L0, the job checks at the start that the account may download it (6.8).
11. One product per frame and cycle; the first date is the reference for the 0.7 overlap (6.4).
12. The stack JobOrder gets the stack's real global coverage, cycle and grid values (6.5).

## 4. Constraints

- **Platform:** linux/amd64 only. The compiled parts of bps-l1_framing_processor, bps-l1_processor and
  bps-stack_processor exist only for linux-64.
- **Environments:** one micromamba lockfile per version: python=3.12 plus the seven processors pinned
  to that version, channels biomass-bps then conda-forge, platform linux-64. Dry-run solves on 19 Dec:
  323 packages for 4.4.2 to 4.4.5 and 324 for 4.5.0, about 0.51 GB to download each, Python 3.12.16,
  numpy 2.5.5, GDAL 3.10.3.
- **Catalogue:** MAAP STAC at https://catalog.maap.eo.esa.int/catalogue/. Searching needs no token;
  downloads need it. Collections: BiomassLevel0, BiomassLevel1a and BiomassLevel1c with their IOC
  twins, BiomassAux, BiomassAuxIOC, BiomassAuxRest, and BiomassLevel2a for the previous FD (today).
- **Catalogue properties** (as ESA's BPS_inputs_download.py uses them): product:type, version (the
  baseline, a two-digit string), eofeos:mission_phase, eofeos:global_coverage_id, eofeos:major_cycle_id,
  track, frame, eofeos:stack_id (L1C), start_datetime, end_datetime, and the asset "product" for the
  download. Product types: `<swath>_RAW__0S`, `<swath>_RAW__0M`, `<swath>_SCS__1S`, `<swath>_STA__1S`
  with swath S1, S2 or S3; AUX_ORB___, AUX_ATT___, AUX_TEC___, AUX_INS___, AUX_PP1___, AUX_PPS___.
  These come from ESA's scripts and haven't been checked against the live catalogue from this
  workspace. The catalogue check cell in the planning doc records real items to test against.
- **Product ids** carry the same numbers at every level, for example
  `BIO_S1_RAW__0S_<start>_<stop>_T_G01_M01_C03_T017_F004_01_<code>`: mission phase letter (T or I),
  global coverage, major cycle, repeat cycle, track, frame, baseline and a generation code. ESA's scripts
  read the repeat cycle from the id (`_PATTERN` in BPS_inputs_download.py).
- **Frame numbers:** an L0 product's track and frame are not the L1 frame numbers. The framing processor
  puts L1 frames on a fixed grid of 310 frames per orbit (one every 19.0 s, 21 s long with overlap). A
  nominal L0 product is 117 s: 5 frames plus overlaps, so it gives 5 frames, all NOMINAL. Frames at the
  start or end of a datatake can come out PARTIAL, MERGED or INCOMPLETE (checked in the 4.5.0 framing
  code). In Joseph's notebook, L0 frame F004 gave L1 frames 016 to 020.
- **JobOrders:** from ESA's templates in MAAP_BPS_scripts/CODING/SCRIPTS/CONFIGURATION_FILE/JO_TEMPLATE:

  | Processor | Runs once per | Inputs | Outputs | Cores, memory, disk declared |
  | --- | --- | --- | --- | --- |
  | L1F_P (framing) | L0 product | RAW_0S, RAW_0M, AUX_ORB | CPF_L1VFRA files: frame id, frame status, start, stop | 6, 10,240 MB, 4,096 MB |
  | L1_P | frame and date | RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, AUX_TEC, AUX_INS, AUX_PP1; config DEM, GMF, IRI | SCS__1S, SCS__1M, DGM__1S | 6, 10,240 MB, 6,144 MB |
  | STA_P (stack) | stack | SCS__1S of every date, AUX_PPS; config FNF | one STA__1S per date, STA__1M | 7, 58,440 MB, 56,320 MB |
  | L2A_P, L2B | as today | as today | as today | as today |

  Measured in Joseph's notebook run (TOM, one frame): framing 21 s for 6 L0 products, L1 263 s per
  frame and date, stack 483 s, L2A 208 s.
- **Resources:** DEM, GMF, IRI, FNF, LCM, CAL_AB. On Intellect in /home/worker/workDir/dem, gmf, iri,
  fnf, lcm and cal_ab; elsewhere under the resources folder that today's find_resources searches. The L1
  processor reads the DEM at `<dem>/<copernicus or srtm>/<first word of the height model version>`, as
  AUX_PP1 names them, and stops if that folder is missing unless AUX_PP1 sets heightModelFallbackFlag or
  asks for the ellipsoid (`select_dem` in dem_db.py, the same in 4.4.2, 4.4.4 and 4.5.0). GMF and IRI are
  read only when AUX_PP1 turns on the ionospheric calibration, and then a missing IRI folder stops the run
  (run_l1_processor.py, 4.5.0).
- **Intellect** (as today): inputs in WPS_PROPS; outDir/products and outDir/report; the job ends with exit
  code 0 when INTELLECT_OUTPUTS=1 so the platform saves outDir.
- **Security** (as today): the token is read from the inputs file, used only in download requests, and
  never written anywhere. The inputs file is never exported.

## 5. Approaches

| Approach | Good | Costs |
| --- | --- | --- |
| **A. New repository seeded from BPS-multi-versions** (chosen) | Starts from its 204 tests, CI, Intellect service and every fix that works today | A fix to the L1C to L2B code has to be copied between the two repositories by hand |
| B. Build FROM today's image and add the L1 processors | Small repository | Re-solves the tested environments; the base is multi-arch but L1 is amd64 only; the orchestrator is patched from outside |
| C. Shared Python package used by both repositories | No copied code | Changes BPS-multi-versions and adds a second release to keep in step |

Joseph chose A on 19 Dec ("go with your pick").

## 6. Design

### 6.1 Inputs

The inputs stay as today (aoi, bps_version, mission_phase, desired_output, token, baseline,
global_coverage, plan_only, keep_l1c), with two changes:

- desired_output: L1, L1C, L2A, FH, FD or AGB. FD keeps today's rules (INTERFEROMETRIC, global_coverage 2
  or more).
- force_l0: true or false, default false. When true, every stack starts from L0.

keep_l1c keeps the L1C products, downloaded or made, after L2A, as today. It does nothing when
desired_output is L1 or L1C.

### 6.2 Where each output starts

| desired_output | Area | Delivers, one zip per product | Starts from the first of |
| --- | --- | --- | --- |
| L1 | the AOI | SCS__1S, SCS__1M and DGM__1S of every frame and date | L0 |
| L1C | the AOI | STA__1S of every date and STA__1M, for every stack | L1A in full, then L0 |
| L2A | the AOI | every product the L2A processor writes, for every stack | L1C, then L1A in full, then L0 |
| FH, FD, AGB | today's tiles and AGB blocks | the L2B products, as today | L1C, then L1A in full, then L0 |

- The start level is always below the output: catalogue L1A is never delivered as L1, catalogue L1C never
  as L1C.
- With force_l0, every stack starts from L0. The catalogue's L1A and L1C are still read, but only to learn
  frame numbers and footprints, never as inputs.
- **L1C is used as today:** a stack that the L1C search finds is used as it is (2 to 8 dates), without
  comparing it with L0. This keeps the L1C to L2B behaviour of BPS-multi-versions.
- **L1A in full:** a stack's L1A is in full when it has a product for every repeat cycle in which L0 has a
  complete L1 input set over that stack (6.3 step 5; same global coverage, major cycle and track, with an
  L0 footprint that intersects the stack's footprint). A cycle the job couldn't make from L0 either doesn't
  count. L1A that isn't in full is not used at all: the whole stack is made from L0 (decision 2).
- Stacks can start at different levels in the same run. run.log and run_report.json say where each one
  started and, for a catalogue start, that the levels below came from ESA's processing.

### 6.3 Planning

Planning reads only the catalogue. It writes plan.json (a new schema number, so old plans are rebuilt) and
is all that plan_only runs.

1. **Area.** L1, L1C and L2A use the AOI polygon: a stack or frame belongs to the run when its footprint
   intersects the AOI. FH, FD and AGB use today's targets (tiles, and AGB blocks with their neighbourhood)
   and today's membership rule.
2. **L1C stacks** (L2A, FH, FD, AGB; not with force_l0): today's find_stacks over the area's search tiles,
   kept when their footprint intersects the area.
3. **L1A stacks** (L1C, L2A, FH, FD, AGB; also with force_l0, for frame knowledge only): search
   `<swath>_SCS__1S` for S1, S2 and S3 with the mission phase, global coverage and the area's bounding box.
   Drop items whose id doesn't parse; keep the latest generation of each id (today's latest); group by
   (global coverage, major cycle, track, frame); one baseline per stack, the chosen one when the stack has
   it, else the most recent; footprint = union of the products' footprints; 2 to 8 dates.
4. **L0 groups** (every run): search `<swath>_RAW__0S` the same way. Group by (global coverage, major cycle,
   track, L0 frame). In each group keep one RAW_0S per repeat cycle (the C number in the id): the longest
   one (ESA's rule), at the most recent baseline. For each kept RAW_0S choose, as ESA's
   select_covering_product does: the RAW_0M of the same cycle, and the AUX_ORB, AUX_ATT and AUX_TEC that
   cover its start and end times, the longest when several do.
5. **Start levels.** Stacks found at L1C start there. Stacks found at L1A start there when in full, else
   from L0. Areas that L0 covers but no L1C or L1A stack does start from L0; their stacks become known
   after framing (6.4). force_l0 sends everything to L0. A cycle counts as available in L0 only when its
   whole L1 input set is in the catalogue (RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, AUX_TEC). Cycles without it
   are left out of stacks made from L0, don't count against L1A in full, and plan_only lists them (my
   call).
6. **AUX candidates.** As today for AUX_PP2_2A and the L2B type. AUX_INS and AUX_PP1 are chosen per L0
   product, from the files valid over its sensing times, as ESA's JOBuilder does (find_matching). AUX_PPS
   is chosen per stack, from the files valid over all its dates. Candidates are ordered as today (the
   chosen baseline first, then the most recent), and the version check in 6.6 picks among them. (My call:
   per acquisition rather than one file per run, so no date is processed with a file that isn't valid for
   it. One global coverage can span several major cycles and months.)
7. **plan_only** prints, as today plus: stacks per start level, dates, L0 products, the estimated number of
   L1 runs, download size and an estimated time. L1 runs for frames the catalogue knows (from L1A or L1C)
   are exact; for other L0 coverage the job estimates them from the L0 footprint and the 20 s frame
   length. Time estimates use the measured times in section 4.

Planning stops with a clear message when nothing in the catalogue matches the inputs, as today.

### 6.4 L0 to L1

For each L0 group that the run needs:

1. **Download** the group's RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC.
2. **Framing:** one L1F_P run per RAW_0S. Its CPF_L1VFRA files give each frame's id, status, start and
   stop.
3. **Frame choice:**
   - A frame the catalogue knows (an L1A or L1C stack with the same global coverage, major cycle, track
     and frame id) takes that stack's footprint.
   - Any other frame gets an estimated footprint: the part of the RAW_0S footprint between the frame's
     start and stop times, found by interpolating along track between the footprint's first and last
     edges, then widened by a margin. Start with a quarter of a frame (about 5 s along track) and tune it
     on recorded L0 items.
   - A frame is kept when its footprint touches the area and no stack starting at L1C or L1A in full
     already covers it (with force_l0, every frame over the area is kept). At the edge of the area, err on
     the side of running.
   - One product per frame and cycle: if two L0 products give the same frame id in one cycle, keep
     NOMINAL over MERGED over PARTIAL, then the longer (my call; nominal L0 products don't overlap in
     frames, so this only matters at datatake ends).
4. **L1:** one L1_P run per kept frame and date, from ESA's L1 template: frame id and status from framing,
   the DEM, GMF and IRI folders, the AUX files, output baseline = the RAW_0S baseline (as ESA's
   JOBuilder).
5. **Real footprints:** after L1, read each SCS__1S footprint from its main annotation (as ESA's
   BiomassProduct reads footprint_polygon) and drop the frames whose real footprint misses the area. The
   run log names each dropped frame.
6. **Stacks made from L0:** group the SCS__1S products by frame id within (global coverage, major cycle,
   track). As in ESA's createJOSTA_chain, every date must overlap the reference footprint by at least 0.7,
   with overlap = intersection area divided by the smaller footprint's area, else the stack is skipped
   with a message. ESA takes the reference before sorting, so it depends on file order; the job uses the
   first date (my call). A stack needs 2 to 8 dates.

When desired_output is L1, the run stops after step 5 and delivers the L1 products.

### 6.5 L1A to L1C

For each stack that starts at L1A or was made from L0: one STA_P run from ESA's stack template, with the
SCS__1S of every date sorted by date, AUX_PPS, the FNF folder, the mission phase, the swath, output types
`<swath>_STA__1S` and `<swath>_STA__1M`, and output baseline = the first date's SCS__1S baseline (as ESA's
JOBuilder). ESA's template fixes globalCoverageID, majorCycleID, wrsLongitudeGrid and wrsLatitudeGrid at 1.
BPS doesn't use them for the outputs, which take those values from the SCS products (l1c_export.py,
4.5.0), but the job fills in the stack's real values so the JobOrder in the report is truthful. When
desired_output is L1C the run stops here and delivers the stack products.

### 6.6 AUX files that depend on the BPS version

AUX_INS, AUX_PP1 and AUX_PPS change format between versions, like AUX_PP2 did: the AUX_PP1 schema, the
AUX_PPS schema and the AUX_INS models are the same in 4.4.2 and 4.4.4 but differ in 4.5.0 (compared in the
conda packages on 19 Dec). So the job treats them like AUX_PP2 today (runner._aux): try the candidates
newest first, download each, check it with the chosen version's own reader, keep the first one it reads, and
stop at the start of the run, before any L0 download, when none is readable. This runs at the start for
every L0 product and stack in the plan; the distinct files are few and small. If any of them has no
readable valid file, the run stops at the start and names the type, the version and the dates. The readers:

- AUX_PP1: `bps.l1_processor.processor_interface.xsd_validation.validate_aux_pp1(<main XML file of the
  product>)`, present in 4.4.2, 4.4.4 and 4.5.0.
- AUX_PPS: the stack processor's reader in `bps/stack_processor/interface/external/translate_aux_pps.py`
  (the schema is bio-aux-pps.xsd).
- AUX_INS: the L1 pre-processor's reader in `bps/l1_pre_processor/aux_ins/translate_aux_ins.py`.

The builder finds the exact call for each reader and pins it with an in-image test for every version.
AUX_ORB, AUX_ATT and AUX_TEC are chosen by time coverage only, as ESA's scripts do.

### 6.7 L1C to L2B

Unchanged from BPS-multi-versions: L2A per stack, L2B per tile or block, the AUX_PP2 fallback, the previous
FD, bpsfixes and the first-stack gate. Stacks made by the job enter L2A exactly like downloaded ones. When
desired_output is L2A, the run stops after L2A and delivers every L2A product of every stack.

### 6.8 Run order, disk and failures

- **Unit of work:** the stack (for desired_output L1, the frame with all its dates). A stack's inputs come
  from an L1C download, an L1A download, or its L0 group: framing once per RAW_0S of the group (about 20 s
  each), then L1 for that frame's dates.
- **Order:** the AUX checks and the L0 access check first. Then the first stack of each start level in the
  plan, L1C first, then L1A, then L0; each runs to its last step (L2A, or the requested output) before the
  next starts. Then the other stacks, then L2B per target. While BPS works on one stack, the next stack's
  downloads run, as today's one-worker prefetch does. (My call: a level-by-level order would run hours of
  L1 before the first stacking or L2A could fail.)
- **Gates:** each of those first stacks is a gate, like today's first-stack gate: if it fails, the run stops
  with BPS's reason. A version that can't read ESA's L1C, an L1 input problem or a stacking memory problem
  shows up within the first hour.
- **Dates the job can't make:** an L1 run that fails drops that date from its stack, with BPS's reason in
  the report. The stack goes ahead when 2 or more dates remain, like catalogue stacks with a missing cycle
  today; otherwise it fails. (My call.)
- **Later failures:** a stack that fails is marked failed, the run goes on, and run_report.json lists it.
  L2B keeps today's rule that a target is never made from a partial set of its stacks. Exit codes as
  today.
- **L0 access:** when the plan needs L0, the job opens one L0 download with the token right after the AUX
  checks and reads only its status. If MAAP refuses, the run stops with a message that the account can't
  download Biomass L0, before any large download.
- **Disk:** a unit's inputs are deleted once its outputs exist: L0 after every frame of its group that the
  run needs, L1 after stacking (unless they are the output), L1C after L2A (unless keep_l1c or they are the
  output).
- **Reruns:** today's done-markers extend to framing, L1 and stack outputs, so a rerun with the same inputs
  skips finished work.
- **Memory:** today's rule stays: under 20 GB the run is refused; below the recommended figure it warns and
  continues. The recommended figures come from ESA's own container limits for BPS
  (CONFIGURATION_FILE/set_environment.bash): 2 GB for framing, 26 GB for L1, 64 GB for stacking, and today's
  figures for L2A and L2B. So a run that stacks recommends 64 GB. BPS gets the container's memory times
  RAM_SHARE, as today.

### 6.9 Outputs and report

- outDir/products: one zip per product of the output level (section 6.2).
- outDir/report: one zip, as today, with run_report.json, plan.json, run.log and every BPS log.
- run_report.json adds, per stack: the start level, where each input level came from (a catalogue id or
  made by the job), the BPS version of each step, and the dates dropped and why; per L0 group: frames
  found, frames processed, frames dropped and why.
- run.log says it plainly when a stack started from catalogue products, for example: "Stack X starts from
  catalogue L1A, made by ESA's processing; stacking and the later steps use BPS 4.4.4."

### 6.10 Image, build check and CI

- Dockerfile as today, built for linux/amd64 only, environments from `locks/bps-<version>-linux-64.lock`.
- scripts/lock.py: the three processors join PROCS; platform linux-64 only.
- versions.PROCESSORS gains L1F = bps_l1_framing_processor, L1 = bps_l1_processor and STA =
  bps_stack_processor (the packages' entry points in 4.5.0; the build check confirms them in every
  version).
- buildcheck, per version: every processor's version, today's tag rule, every JobOrder template (the new
  l1f, l1 and sta plus today's l2a and l2b ones) rendered and read by that version's own JobOrder reader
  (L1F_P, L1_P and STA_P each have a translate_job_order module), and the three AUX readers importable.
- bpsfixes unchanged. versions.json lists the seven processors per version.
- CI: amd64 only, the same jobs (unit tests, image build, in-image tests, Intellect smoke test), publishing
  ghcr.io/joseph2207/bps-l0-l2b on release tags. The repository needs the DOCKERHUB_USER and
  DOCKERHUB_TOKEN secrets, as BPS-multi-versions has. The GHCR package must be public so Intellect can pull
  it: check after the first publish.

### 6.11 Intellect service

- intellect/Dockerfile: BASE_IMAGE=ghcr.io/joseph2207/bps-l0-l2b:<release>.
- workflow.sh: same logic. The service form gains force_l0 and the new desired_output choices.
- Resources: dem, gmf and iri join fnf, lcm and cal_ab in /home/worker/workDir, in the layout BPS expects.
  The job checks at the start, before any download, that the folders the run needs exist and aren't empty.
  For runs that start from L0 it reads the chosen AUX_PP1 with the version's own reader and checks the
  exact DEM folder BPS will open (section 4), unless AUX_PP1 allows the ellipsoid, and GMF and IRI only
  when the ionospheric calibration is on.
- README: the levels, the new input, the resources, the outputs, the time per step, and the Memory to set
  (64 GB when a run may stack).

### 6.12 Testing

- **Unit tests, no network:** catalogue grouping for L0 and L1A on recorded items (from the catalogue check
  cell; synthetic items with ESA's property names until then); start levels for every desired_output, with
  and without force_l0, as a table-driven test; the in-full rule; frame footprints from a synthetic RAW_0S
  footprint and frame times; stack grouping with the 0.7 overlap; plan_only output; outputs per level; the
  report fields; the token never in any output (today's tests extended); the run order and its gates; AUX
  chosen per L0 product and per stack; a failed L1 date dropping out of its stack and the 2-date floor; the
  message when MAAP refuses L0.
- **In the image, per version:** JobOrder templates read by each version; each AUX reader accepts a file in
  that version's format and refuses one in the other format.
- **CI smoke test:** the Intellect workflow with plan_only on recorded catalogue answers, as today.
- **On MAAP:** Joseph runs plan_only and then a real run at the end of each delivery.

### 6.13 Deliveries

Each delivery is one pull request to main with green CI, followed by a release Joseph creates.

1. **L1 from L0:** the seven-processor environments, the L0 and AUX search, framing, frame choice, L1 and
   desired_output=L1. Joseph tests L1 over a small area such as Gamboa.
2. **L1C:** the L1A search, the in-full rule, the stack step, desired_output=L1C and force_l0. Joseph tests
   L1C over an area with L1A and over one without.
3. **L2A and L2B from any level:** the L2A output and the fallback for L2A, FH, FD and AGB. Joseph tests L2A
   and FH over an area without L1C, and FH over an area with L1C, which must behave as today.

### 6.14 Left to the builder

- Module layout and names, and the plan.json fields.
- The footprint estimate's details and margin, tuned on recorded L0 items.
- The exact AUX reader calls per version.
- The time estimates in plan_only.
- How to read the SCS__1S footprint from the product.

### 6.15 Open risks

- Catalogue fields for L0 and L1A are known only from ESA's scripts until the catalogue check cell runs.
  In particular, ESA's scripts never filter L0 or L1A by eofeos:mission_phase; if those items lack it, the
  job filters on the phase letter in the product id instead.
- Whether every MAAP user may download L0. If not, runs that need L0 stop at the start with a clear
  message (6.8), and FH runs that work in BPS-multi-versions today stop too whenever a stack lacks L1C.
- What /home/worker/workDir/dem, gmf and iri contain: the job checks that they exist, not their coverage.
- How much memory stacking really uses: the JobOrder declares 57 GB and ESA's containers allow 64 GB. The
  first stacking gate shows it early if the service has too little.
