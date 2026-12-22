# BPS L0 to L2B image: design

Date: 19 Dec 2026, revised 20 Dec 2026 after three reviews (BPS processing, catalogue selection, software
and operations). Repository: joseph2207/BPS-L0-to-L2B, seeded from joseph2207/BPS-multi-versions at 48eb4fe
(with its history). Status: delivery 2 (L1C) built; for Joseph to check: frame knowledge comes from the L1A search only (the L1C search joins in delivery 3), and a 7-date TOM stack from L0 needs about 76 GB. Joseph answered the review's five questions on
20 Dec (decisions 10 to 14).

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

- ARM images. The channel has no linux-aarch64 packages for the L1 framing, L1 and stack processors.
- Any change to BPS-multi-versions or to its MAAP Processing service.
- New inputs other than force_l0: no date range, no frame list, no manual frame choice.
- Delivering catalogue products as outputs: the output level is always made by the job.
- Starting from L1B (DGM__1S) or other L1 products.

Anti-goals (a failure even if the rest works):

- The MAAP token appears in any log, message, plan, report, JobOrder, image layer or output.
- A stack mixes L1 products from different processing runs (catalogue L1A beside L1 made by the job), or
  products made by different BPS versions.
- The job uses catalogue L1A or L1C without saying so, which would mislead a version comparison.
- A BPS fallback changes a product silently: L1 on the ellipsoid instead of the DEM, a stack without the
  FNF mask.
- A run fails after hours for something it could have checked at the start: a missing resource folder,
  an AUX type the chosen version can't read, too little memory or disk for a step, an input with no
  products.
- The L1C to L2B steps behave differently from BPS-multi-versions today.

## 3. Decisions (Joseph, 19 and 20 Dec 2026)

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
| 9 | L0 access | Not every MAAP account may download L0, but every BPS user (whoever runs the job) may. |
| 10 | AUX outside validity | When no AUX_INS, AUX_PP1 or AUX_PPS that the chosen version can read is valid for the dates, use the newest readable one, with a warning, as today for AUX_PP2. |
| 11 | Major cycles still being acquired | Below L1C, stacks are made only for complete major cycles. |
| 12 | Version comparisons | A fresh catalogue search per run is enough. |
| 13 | ESA packages, images and data | Fine to include in the public image: Joseph has the rights to use ESA's packages, images and data. |
| 14 | MAAP Processing service | A second service beside BPSmultiversion. Users decide whether to run BPS multiversion or the new L0 to L2B implementation. |

### Calls I made (for Joseph to check)

1. Decision 4 read as: for FH, FD and AGB a stack without L1C still falls back to L1A, then L0, and covers
   the whole tile or block (6.2).
2. L1, L1C and L2A outputs cover the stacks and frames that touch the AOI itself; tiles stay for L2B (6.2).
3. Catalogue L1C stacks are used as they are; only L1A is compared with L0 for missing dates (6.2).
4. With force_l0, catalogue L1A and L1C only tell the job frame numbers and footprints (6.2).
5. AUX_INS and AUX_PP1 are chosen per L0 product and AUX_PPS per stack, with today's ranking and the
   chosen version's own readers; AUX_INS follows the schemaVersion rule of 6.6.
6. Cycles whose L1 inputs aren't all in the catalogue are left out and don't count against L1A (6.3).
7. Units of work: a stack when it starts at L1C or L1A, a pass (swath, global coverage, major cycle,
   track) when it starts from L0. The first unit of each start level is a gate (6.8).
8. A failed L1 date drops out of its stack, which goes ahead with 2 or more dates, except in a gate,
   where any failed date stops the run (6.8).
9. Memory and disk: the job computes the stack processor's own forecasts at the start and refuses a run
   the container can't hold; the 20 GB floor stays (6.8).
10. No separate L0 access check (decision 9): a refused L0 download stops the run with a clear message.
11. One framing record per swath, frame and cycle; the first date is the reference for the 0.7 overlap;
    frames are kept or dropped with all their dates (6.4).
12. Everything the job makes is stored per BPS version, and its markers record the version (6.8).
13. The 4.4.x environments get the 4.5.0 framing libraries package, because no 4.4.x package ships the
    EOCFI libraries their framing loads (4, 6.10).
14. The DEM is required unless AUX_PP1 asks for the ellipsoid, whatever its fallback flag says; the FNF
    is checked with BPS's own reader (6.11).
15. L0, L1A and L1C come from the main collections only, as today's L1C search; the IOC collections are
    left out (6.2).

## 4. Constraints

- **Platform:** linux/amd64 only. The compiled parts of bps-l1_framing_processor, bps-l1_processor and
  bps-stack_processor exist only for linux-64.
- **Environments:** one micromamba lockfile per version: python=3.12 plus the seven processors pinned
  to that version, channels biomass-bps then conda-forge, platform linux-64. Today's locks have 283
  packages (Python 3.12.16, numpy 2.5.5, GDAL 3.10.3, numba 0.68.1, scipy 1.18.1). Solves on 20 Dec
  with those 283 pinned to their exact builds, plus the framing libraries for 4.4.x: 324 packages for
  every version, none of the 283 changed and 41 added.
- **Framing libraries (checked 20 Dec):** every version's framing opens ESA's EOCFI libraries with
  ctypes when its orbit module loads (`orbit/loader.py`: libproj.so.14, libgeotiff.so.2, libCfiEECommon,
  libCfiFileHandling, libCfiDataHandling, libCfiLib, libCfiOrbit, libCfiPointing).
  - 4.5.0's framing depends on `bps-l1-framing-processor-libs 4.5.0` (4.5 MB, depends only on
    libgcc-ng). It puts the libraries in `<env>/lib/bps-l1-framing-processor-libs/` and adds that folder
    to LD_LIBRARY_PATH in an activate.d script, which today's runner doesn't run.
  - The 4.4.x framing packages (68 KB) ship no libraries and depend on no libs package; ESA's bundle
    supplied them. 4.4.4 framing fails without them ("libproj.so.14: cannot open shared object file")
    and loads all eight from the 4.5.0 package. The code that calls them (loader.py, eocfiorbit.py,
    orbit.py, l1_framer.py) is identical in 4.4.4 and 4.5.0.
- **Catalogue:** MAAP STAC at https://catalog.maap.eo.esa.int/catalogue/. Searching needs no token;
  downloads need it. Collections: BiomassLevel0, BiomassLevel1a and BiomassLevel1c with their IOC
  twins, BiomassAux, BiomassAuxIOC, BiomassAuxRest, and BiomassLevel2a for the previous FD (today).
  The catalogue gives no product sizes (all null in the real N04E010 plan).
- **Catalogue properties** (as ESA's BPS_inputs_download.py uses them): product:type, version (the
  baseline, a two-digit string), eofeos:mission_phase, eofeos:global_coverage_id, eofeos:major_cycle_id,
  track, frame, eofeos:stack_id (L1C), start_datetime, end_datetime, and the asset "product" for the
  download. Product types: `<swath>_RAW__0S`, `<swath>_RAW__0M`, `<swath>_SCS__1S`, `<swath>_STA__1S`
  with swath S1, S2 or S3; AUX_ORB___, AUX_ATT___, AUX_TEC___, AUX_INS___, AUX_PP1___, AUX_PPS___. ESA
  filters L0 and L1A with unquoted integers; today's L1C filter quotes them and works in production.
  These come from ESA's scripts and haven't been checked against the live catalogue from this
  workspace. The catalogue check cell in the planning doc records real items to test against.
- **Product ids** carry the same numbers at every level, for example
  `BIO_S1_RAW__0S_<start>_<stop>_T_G01_M01_C03_T017_F004_01_<code>`: mission phase letter (T or I),
  global coverage, major cycle, repeat cycle, track, frame, baseline and a generation code. ESA's
  patterns accept only T; INTERFEROMETRIC ids are expected to carry I (not yet seen).
- **Major cycles are sequential:** the satellite acquires one major cycle after another, so L0 of a later
  major cycle in the catalogue means the earlier ones are no longer being acquired. Joseph's notebook
  shows L0 of G01 M06 acquired on 30 Nov 2026, while the real N04E010 plan has L1C only for M01, M02,
  M04 and M05.
- **Swaths share numbers:** S1, S2 and S3 use the same track and frame numbers. In the real N04E010 plan,
  all 8 (global coverage, major cycle, track, frame) keys hold stacks of two or three swaths. Every
  grouping key in this design includes the swath.
- **Frame numbers:** an L0 product's track and frame are not the L1 frame numbers. The framing processor
  puts L1 frames on a fixed grid of 310 frames per orbit (one every 19.0 s, 21 s long with overlap). A
  nominal L0 product is 117 s: 5 frames plus overlaps, so it gives 5 frames, all NOMINAL. Frames at the
  start or end of a datatake can come out PARTIAL, MERGED or INCOMPLETE (4.5.0 framing code). In
  Joseph's notebook, L0 frame F004 gave L1 frames 016 to 020, which fits "slice n gives frames 5n-4 to
  5n" (one data point; verify on recorded items).
- **JobOrders:** from ESA's templates in MAAP_BPS_scripts/CODING/SCRIPTS/CONFIGURATION_FILE/JO_TEMPLATE:

  | Processor | Runs once per | Inputs | Outputs | Cores, memory, disk declared by ESA |
  | --- | --- | --- | --- | --- |
  | L1F_P (framing) | L0 product | RAW_0S, RAW_0M, AUX_ORB; TOI = the RAW_0S validity | CPF_L1VFRA files: frame id, frame status, start, stop | 6, 10,240 MB, 4,096 MB |
  | L1_P | frame and date | RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, 1 or 2 AUX_TEC, AUX_INS, AUX_PP1; config DEM, GMF, IRI; TOI = the frame's start and stop | SCS__1S, SCS__1M, DGM__1S | 6, 10,240 MB, 6,144 MB |
  | STA_P (stack) | stack | SCS__1S of every date (at most 8), AUX_PPS; config FNF | one STA__1S per date, STA__1M | 7, 58,440 MB, 56,320 MB |
  | L2A_P, L2B | as today | as today | as today | as today |

  ESA's L1 and STA templates switch intermediate outputs on; today's L2 templates switch them off.
  Measured in Joseph's notebook run (TOM, one frame): framing 21 s for 6 L0 products, L1 263 s per
  frame and date, stack 483 s, L2A 208 s. ESA's 2.1 notebook took 1,774 s for a 7-date stack.
- **Stack processor resource check:** STA_P refuses to start when the JobOrder's Amount_of_RAM or
  Disk_Space is below its own forecast (`utils/memorycheck.py`, identical in 4.4.2, 4.4.4 and 4.5.0,
  called at `run_stack_processor.py:164` and `:269`). The forecast grows with the number of dates and
  the frame duration, and depends on the steps AUX_PPS turns on. From those formulas (not measured):
  about 43 GB of RAM and 38 GB of disk for a 7-date tomographic stack of 20 s frames with SKP on in
  64-bit, and 61 to 70 GB of RAM for 7 dates of merged edge frames (29 to 33 s), above the 58,440 MB
  of ESA's own template. The L1 processor has no such check.
- **AUX_TEC:** daily files. L1_P takes one or two (two when the L0 product crosses midnight), and uses
  them only when AUX_PP1 turns the ionospheric calibration on (run_l1_processor.py:378).
- **AUX formats:** from 4.4.x to 4.5.0, bio-aux-pp1.xsd and bio-aux-pps.xsd only add a required
  `schemaVersion` attribute fixed at 3.7.0. The 4.4.x schema refuses files that carry it; the 4.5.0
  schema refuses files without it. AUX_INS has no schema; 4.5.0's model adds schema_version, and 4.4.x
  reads any AUX_INS.
- **Product sizes** (ESA notebook 1): RAW_0S 1.69 GB for 117 s, RAW_0M 26 MB, AUX_ORB, AUX_ATT and AUX_TEC
  under 1 MB, STA__1S 0.47 to 0.50 GB per date.
- **Resources:** DEM, GMF, IRI, FNF, LCM, CAL_AB. On Intellect in /home/worker/workDir/dem, gmf, iri,
  fnf, lcm and cal_ab (Joseph: the resources are available to every user); elsewhere under the resources
  folder that today's find_resources searches.
  - The L1 processor reads the DEM at `<dem>/<copernicus or srtm>/<first word of the height model
    version>`, as AUX_PP1 names them. If that folder is missing it stops, or, when AUX_PP1 sets
    heightModelFallbackFlag, silently processes on the ellipsoid (`select_dem` in dem_db.py, the same in
    4.4.2, 4.4.4 and 4.5.0).
  - GMF and IRI are read only when AUX_PP1 turns on the ionospheric calibration, and then a missing IRI
    folder stops the run (run_l1_processor.py, 4.5.0).
  - STA_P continues without the FNF mask, with a warning, when the FNF folder holds no product it
    recognises (run_stack_processor.py:283-298); the mask feeds the SKP calibration.
- **Intellect** (as today): inputs in WPS_PROPS; outDir/products and outDir/report; the job ends with exit
  code 0 when INTELLECT_OUTPUTS=1 so the platform saves outDir. A job stopped from the platform keeps
  only what is already in outDir.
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
global_coverage, plan_only, keep_l1c, max_download_gb, refresh_plan), with two changes:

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
- With force_l0, every stack starts from L0. The catalogue's L1A and L1C are still read, for every
  output, but only to learn frame numbers, times and footprints, never as inputs.
- **L1C is used as today:** a stack that the L1C search finds is used as it is (2 to 8 dates), without
  comparing it with L0. This keeps the L1C to L2B behaviour of BPS-multi-versions.
- **L0 has a cycle for a frame** when a RAW_0S of the same swath, global coverage, major cycle, track and
  cycle contains the frame's time of day (within 15 s, midnight handled), and the cycle's whole L1 input
  set is in the catalogue (6.3 step 5).
- **L1A in full:** a stack's L1A is in full when it has a product for every cycle in which L0 has that
  frame. L1A that isn't in full is not used at all: the whole stack is made from L0 (decision 2). The
  L1A baseline is the chosen one if that L1A is in full, else the most recent baseline that is in full;
  otherwise the stack starts from L0.
- **Complete major cycles only below L1C** (decision 11): stacks start from L1A or L0 only for major
  cycles that are complete. A group's major cycle is complete when it has all its nominal cycles (7 in
  TOMOGRAPHIC, 3 in INTERFEROMETRIC), or when the catalogue holds any L0 acquired 24 days (TOMOGRAPHIC)
  or 12 days (INTERFEROMETRIC) after the group's newest acquisition. A later major cycle alone (section
  4) would never complete the last major cycle of a phase. Otherwise FH would change every few days as
  dates arrive. plan_only lists the major cycles left out.
- **Collections:** levels are searched in BiomassLevel0, BiomassLevel1a and BiomassLevel1c only, as today's
  L1C search does; the IOC twins hold commissioning products, which the mission phase input leaves out.
  AUX types are searched in all three AUX collections (6.3 step 6).
- Stacks can start at different levels in the same run. run.log and run_report.json say where each one
  started and, for a catalogue start, that the levels below came from ESA's processing.

### 6.3 Planning

Planning reads only the catalogue. It writes plan.json (a new schema number, so old plans are rebuilt) and
is all that plan_only runs. force_l0 joins the inputs hash; bps_version stays out of it, so one plan can
serve every version in the same outDir.

1. **Area.** L1, L1C and L2A use the AOI polygon: a stack or frame belongs to the run when its footprint
   intersects the AOI. FH, FD and AGB use today's targets (tiles, and AGB blocks with their neighbourhood)
   and today's membership rule. Searches run per search tile, as today's find_stacks does, which also
   handles areas across ±180°.
2. **L1C stacks** (L2A, FH, FD, AGB, and with force_l0 for frame knowledge): today's find_stacks, kept
   when their footprint intersects the area.
3. **L1A stacks** (every output; for L1 and with force_l0 for frame knowledge only): search
   `<swath>_SCS__1S` for S1, S2 and S3 with the mission phase and global coverage, per search tile. Then
   query each group whole by (swath, global coverage, major cycle, track, frame) with no bbox, as ESA's
   product_search_gmtf does, so stacks at the area's edge come back complete. Keep the newest generation
   of each product; group by that key; footprint = union of the products' footprints.
4. **L0 passes** (every run): search `<swath>_RAW__0S` the same way, keep the items whose footprint
   intersects the area polygon, then query each group whole by (swath, global coverage, major cycle,
   track, L0 frame). A pass is all the L0 groups of one (swath, global coverage, major cycle, track) over
   the area.
   - Dedupe generations of every L0 and AUX item, keeping the newest.
   - One baseline per L0 group: the chosen one if every cycle of the group has it, else the most recent
     baseline that every cycle has, else the most recent per cycle (reported).
   - One RAW_0S per cycle (the C number in the id, with either phase letter): the longest (ESA's rule).
   - For each kept RAW_0S: the RAW_0M of the same cycle and baseline, allowing 20 s past its stop (as
     ESA's JOBuilder does); AUX_ORB and AUX_ATT covering its times, allowing 10 s except for daily files
     (JOBuilder's margins), ordered closest start, then newest generation, then id; and every daily
     AUX_TEC that overlaps it, at most 2.
   - Ask for AUX in one search per type and pass, covering the pass's time span, and match locally,
     rather than three searches per RAW_0S. Ask for each RAW_0S's RAW_0M by product type and the RAW_0S's
     times only, as ESA's scripts do: a datatake runs on into the next track, and the catalogue may give
     its RAW_0M either track (ESA MAAP run, 2026-12-21: 15 L0 products left out when searched by track).
   - More than 8 cycles in a group: keep the cycles of a catalogue L1C stack with the same key if there is
     one, else the latest 8 (STA_P's maximum), and list the others.
5. **Start levels.** Stacks found at L1C start there. Stacks found at L1A start there when in full, else
   from L0. Passes that L0 covers but no L1C or L1A stack does start from L0; their frames are estimated
   now and known after framing (6.4). force_l0 sends everything to L0. A cycle counts as available in L0
   only when its whole L1 input set is in the catalogue (RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, and AUX_TEC when
   the ionospheric calibration may be on). Cycles without it are left out of stacks made from L0, don't
   count against L1A in full, and plan_only lists each with its missing input.
6. **AUX candidates.** As today for AUX_PP2_2A and the L2B type. For AUX_INS, AUX_PP1 and AUX_PPS: search
   each type in BiomassAux, BiomassAuxIOC and BiomassAuxRest, following every page, and dedupe
   generations. Rank them with today's rule: the chosen baseline first, then files valid over the
   acquisition, then the newest. The acquisition is each L0 product's sensing times for AUX_INS and
   AUX_PP1, and all of a stack's dates for AUX_PPS. Validity is a preference, as today (decision 10): when
   the file chosen isn't valid over its dates, run.log and the report say so. Candidates are stored once
   per type in plan.json and referred to by id.
7. **Frames of passes that start from L0** are estimated at planning: about 5 per nominal L0 product,
   with footprints interpolated along the RAW_0S footprint (6.4 step 3). They give plan_only its counts
   and the tiles' provisional membership. The real frames replace them after framing.
8. **plan_only** prints a summary first: stacks per start level, the L1 runs, GB to download, disk
   needed, memory needed for stacking, and hours as a range. The details follow. Sizes use the measured
   sizes per product type in section 4 when the catalogue has none. It also counts the ids it dropped
   because they didn't parse, and lists them.

Planning stops with a clear message when nothing in the catalogue matches the inputs, as today.

### 6.4 L0 to L1

For each pass that the run needs:

1. **Download** the pass's RAW_0S, RAW_0M, AUX_ORB, AUX_ATT and AUX_TEC.
2. **Framing:** one L1F_P run per RAW_0S, with the framing libraries on LD_LIBRARY_PATH (6.10). Its
   CPF_L1VFRA files give each frame's id, status, start and stop.
3. **Frame choice:**
   - A frame the catalogue knows (an L1A or L1C stack with the same swath, global coverage, major cycle,
     track and frame id) takes that stack's footprint.
   - Any other frame gets an estimated footprint: the part of the RAW_0S footprint between the frame's
     start and stop times, found by interpolating along track between the footprint's first and last
     edges, then widened by a margin. Start with a quarter of a frame (about 5 s along track) and tune it
     on recorded L0 items.
   - A frame is kept when its footprint touches the area and no stack starting at L1C or L1A in full
     already covers it (with force_l0, every frame over the area is kept). At the edge of the area, err on
     the side of running.
   - One framing record per swath, frame and cycle, whatever files or L0 products it comes from: keep
     NOMINAL over MERGED over PARTIAL, then the longer.
4. **L1:** one L1_P run per kept frame and date, from ESA's L1 template: TOI = the frame's start and stop,
   frame id and status from framing, the DEM, GMF and IRI folders, the AUX files of 6.3, output baseline =
   the RAW_0S baseline (as ESA's JOBuilder). Intermediate outputs off.
5. **Real footprints:** after L1, read each SCS__1S footprint from its main annotation (as ESA's
   BiomassProduct reads footprint_polygon). A frame is kept with all its dates when any date's real
   footprint touches the area, and dropped with all its dates otherwise. The run log names each dropped
   frame. BPS makes first the date whose margin-free estimate is nearest the area (the largest overlap, else
   the smallest distance): when its real footprint misses the area, the frame is dropped and its other dates
   are not processed. On the first MAAP run (Borneo, 3 passes) that chose the same date as BPS's own raw-data
   footprints in 5 of 6 frames, and would have left out 24 of the 42 L1 runs with the same products.
6. **Stacks made from L0:** group the SCS__1S products by (swath, global coverage, major cycle, track,
   frame id). As in ESA's createJOSTA_chain, every date must overlap the reference footprint by at least
   0.7, with overlap = intersection area divided by the smaller footprint's area, else the stack is skipped
   with a message. ESA takes the reference before sorting, so it depends on file order; the job uses the
   first date. A stack needs 2 to 8 dates.
7. **After framing**, for these stacks: look up the previous FD with today's previous_fd rule, using the
   SCS id and the real footprint; recompute the tiles' membership; and run today's "no previous FD for any
   stack" check. Stacks whose frame is known from L1A keep the lookup at planning.

When desired_output is L1, the pass stops after step 5 and delivers the L1 products.

### 6.5 L1A to L1C

For each stack that starts at L1A or was made from L0: one STA_P run from ESA's stack template, unchanged
apart from its placeholders: the SCS__1S of every date sorted by date, AUX_PPS, the FNF folder, the mission
phase, the swath, output types `<swath>_STA__1S` and `<swath>_STA__1M`, output baseline = the first date's
SCS__1S baseline (as ESA's JOBuilder), and intermediate outputs off. The JobOrder declares Amount_of_RAM =
the container's memory times RAM_SHARE, as today for L2A, and Disk_Space = the free space of the
filesystem that holds the working folder. When desired_output is L1C the run stops here and delivers the
stack products.

### 6.6 AUX files that depend on the BPS version

AUX_INS, AUX_PP1 and AUX_PPS change format between versions (section 4). The job checks each candidate
with the chosen version's own readers, run in that version's environment, and treats any exception as
unreadable:

- AUX_PP1: `AuxPP1Product.from_product`, then `validate_aux_pp1`, `parse_aux_pp1` and
  `raise_if_inconsistent`, as run_l1_processor.py does. The product's data folder can hold an RFI mask
  beside the XML, so today's `aux_error`, which refuses a data folder with more than one file, can't be
  reused as it is.
- AUX_PPS: `validate_aux_pps_xsd_schema`, then `parse_aux_pps` and `validate_aux_pps_parameters`, as
  run_stack_processor.py does.
- AUX_INS: `AuxInsProduct.from_product` and `parse_aux_ins` (l1_pre_processor). Since every version reads
  every AUX_INS, the job adds the rule the schemas enforce for the other two: 4.5.0 takes only files with
  schemaVersion 3.7.0, and 4.4.x only files without it.

For each L0 product and stack, the job takes the first candidate in the ranking of 6.3 step 6 that passes,
caching the verdict per file id. This runs at the start, before any L0 download; the distinct files are
few and small. If no candidate of a type passes, the run stops at the start and names the type and the
version, as today for AUX_PP2. The report records the file chosen for each L1 run and each stack.

AUX_ORB, AUX_ATT and AUX_TEC are chosen by time coverage only, as ESA's scripts do. After the AUX_PP1
choice, the job knows whether the ionospheric calibration is on, and so whether AUX_TEC, GMF and IRI are
needed.

### 6.7 L1C to L2B

Unchanged from BPS-multi-versions: L2A per stack, L2B per tile or block, the AUX_PP2 fallback, the previous
FD, bpsfixes and the first-stack gate. Stacks made by the job enter L2A exactly like downloaded ones, from
their own folder (6.8). When desired_output is L2A, the run stops after L2A and delivers every L2A product
of every stack.

"As today" is checked, not assumed: the new locks keep today's 283 packages at their exact versions and
builds (6.10), and delivery 1 runs FH over an area with L1C in both bps-multiversion:2026.12.7 and the new
image, expecting the same statuses and identical L2A and L2B checksums.

### 6.8 Run order, disk and failures

- **Units of work:** a stack, when it starts at L1C or L1A; a pass, when it starts from L0 (download,
  framing of every RAW_0S, frame choice, L1, then STA and L2A for each of its stacks, then delete its L0).
  For desired_output L1, a pass ends after L1.
- **Order:** the AUX checks and the resource checks first. Then the first unit of each start level in the
  plan, L1C first, then L1A, then L0; each runs to its last step before the next starts. Then the other
  units, then L2B per target. While BPS works on one unit, the next unit's downloads run, as today's
  one-worker prefetch does; the prefetch never touches files the current unit may still delete. From L0,
  the second pass starts downloading once the first pass has made an L1 product with nothing failed so far.
- **Gates:** each of those first units is a gate, like today's first-stack gate: if it fails, or any of its
  L1 dates fails, the run stops with BPS's reason. A version that can't read ESA's L1C, an L1 input
  problem or a stacking problem shows up within the first hour.
- **Dates the job can't make:** outside a gate, an L1 run that fails drops that date from its stack, with
  BPS's reason in the report. The stack goes ahead when 2 or more dates remain, like catalogue stacks with
  a missing cycle today; otherwise it fails.
- **Results:** each output has its unit of result: the frame and date for L1, the stack for L1C and L2A,
  the target for FH, FD and AGB. The report lists them in the shape of today's targets (id, status,
  products, message), so the exit code, the summary table, the no-data message and the export work for
  every output. Exit codes stay 0, 1 and 2.
- **Later failures:** a unit that fails is marked failed, the run goes on, and run_report.json lists it.
  L2B keeps today's rule that a target is never made from a partial set of its stacks.
- **Per-version storage:** everything the job makes goes under `outDir/v<version>/` (framing, L1, L1C), and
  its markers record the BPS version and tag; a marker of another version counts as not done. inDir holds
  only catalogue downloads. The L2A step takes each stack's L1C folder from the stack's record, so made
  and downloaded stacks go through the same code.
- **L0 access:** BPS users may download L0 (decision 9). If MAAP still refuses an L0 download (HTTP 401 or
  403, or a login page), the run stops with a message that the account can't download Biomass L0.
- **Memory:** at the start, after the AUX_PPS check, the job computes each stack's RAM and disk forecast
  with the chosen version's own functions (memorycheck.py), from its AUX_PPS, its number of dates and its
  frame duration (from L1A names, or 33 s for frames not yet known). If the container's memory times
  RAM_SHARE is below the largest forecast, the run is refused before any download, with the figure. The
  20 GB floor stays. plan and plan_only warn instead of refusing, so a small laptop or CI can plan, and
  they show the memory needed.
- **Disk:** BPS's working folders move from the container's /tmp to `<workDir>/work`, where the free-space
  check and Intellect Storage cover them, and each is deleted after its step. Disk needed = one pass of
  L0 and its L1, plus the stacking working space (the forecast), plus its stack outputs, plus the next
  pass prefetched, plus every product of the output level kept so far. For a tomographic tile from L0 that
  is about 90 GB at the peak for L2A or L2B, about 105 GB for desired_output L1 and about 150 GB for L1C,
  because every output product is kept (today's plan showed 13 GB for the same tile from L1C). A unit's inputs are deleted once its outputs exist: L0 at the end of its
  pass, L1 after stacking (unless they are the output), L1C after L2A (unless keep_l1c or they are the
  output). The cleanup and the disk-full handler cover the new folders.
- **Reruns:** today's done-markers extend to framing, L1 and stack outputs, so a rerun with the same inputs
  and version skips finished work.
- **Time:** a tomographic tile from L0 takes about 14 to 20 hours (126 L1 runs of about 4.4 minutes, 18
  stacks of 8 to 30 minutes, 18 L2A runs of about 7 minutes). On Intellect, finished products survive a
  failed or disk-full job because they are exported as they're made (6.9); the platform saves outputs only
  after a normal exit, so a job stopped from the platform saves none.

### 6.9 Outputs and report

- outDir/products: one zip per product of the output level (section 6.2). When INTELLECT_OUTPUTS=1, each
  product is zipped as soon as it is final and its folder deleted, so the disk never holds two copies and
  a job that fails or runs out of disk keeps what it finished.
- outDir/report: one zip, as today, with run_report.json, plan.json, run.log, every BPS log and every
  JobOrder (they hold no token).
- run_report.json adds the image name and tag, and, per stack: the start level, where each input level came from (a catalogue id or
  made by the job), the BPS version of each step, its baseline, and the dates dropped and why; per pass:
  frames found, frames processed, frames dropped and why.
- It lists every input id per step (RAW_0S, RAW_0M, AUX_ORB, AUX_ATT, AUX_TEC, AUX_INS and AUX_PP1 per L1
  run; AUX_PPS per stack; the L1A and L1C ids), the time of the catalogue search and a fingerprint of the
  selected inputs, so two runs can be compared input by input (decision 12). Every tie in the selection
  breaks the same way every time.
- After each L1 and STA run, the job looks for BPS's warnings about the ellipsoid fallback and a missing
  FNF mask, and marks the product failed if one appears.
- run.log says it plainly when a stack started from catalogue products, for example: "Stack X starts from
  catalogue L1A, made by ESA's processing; stacking and the later steps use BPS 4.4.4."

### 6.10 Image, build check and CI

- Dockerfile as today, built for linux/amd64 only, environments from `locks/bps-<version>-linux-64.lock`.
- scripts/lock.py: the three processors join PROCS; the 4.4.x environments also get
  `bps-l1-framing-processor-libs 4.5.0` (decision 13); platform linux-64 only. The solve pins today's
  283 packages at their exact versions and builds and fails if it has to change one, and a lock diff lists
  any shared package whose URL changed.
- versions.PROCESSORS gains L1F = bps_l1_framing_processor, L1 = bps_l1_processor and STA =
  bps_stack_processor (the packages' entry points in 4.5.0; the build check confirms them in every
  version).
- versions.bps_env adds `<env>/lib/bps-l1-framing-processor-libs` to LD_LIBRARY_PATH.
- buildcheck, per version: every processor's version; today's tag rule; every JobOrder template (the new
  l1f, l1 and sta plus today's l2a and l2b ones) rendered and read by that version's own JobOrder reader;
  the AUX readers of 6.6 callable; the framing libraries loaded through the orbit module under bps_env;
  ldd of the compiled parts with nothing "not found"; and no activate.d script in the environment that
  sets a variable bps_env doesn't.
- bpsfixes unchanged. versions.json lists the seven processors per version and the image name.
- The names copied from BPS-multi-versions change: the image source label, IMAGE in the workflow, the
  default BASE_IMAGE of intellect/Dockerfile, and the README.
- CI: amd64 only, the same jobs (unit tests, image build, in-image tests, Intellect smoke test). On release
  tags it publishes ghcr.io/joseph2207/bps-l0-l2b by retagging and pushing the image it tested. The Docker
  Hub secrets are optional, as today. After the first publish, check that the package grants
  BPS-L0-to-L2B write access in its Actions settings, then make it public so Intellect can pull it.
- README: amd64 machines only; on Apple Silicon, add `--platform linux/amd64`, expect it to be slow, and
  prefer MAAP Processing. Update the podman note with the measured image size.

### 6.11 Intellect service

- A second service beside BPSmultiversion (decision 14): users choose which one to run, and today's users
  aren't affected.
- intellect/Dockerfile: BASE_IMAGE=ghcr.io/joseph2207/bps-l0-l2b:<release>.
- workflow.sh: same logic. The service form gains force_l0 and the new desired_output choices.
- Resources: dem, gmf and iri join fnf, lcm and cal_ab in /home/worker/workDir, in the layout BPS expects.
  The job checks at the start, before any download, that the folders the run needs exist:
  - for runs with L1 steps, the exact DEM folder BPS will open (section 4) for every AUX_PP1 chosen,
    whatever its fallback flag says, unless AUX_PP1 asks for the ellipsoid; and GMF and IRI only when the
    ionospheric calibration is on;
  - for runs with stacking, an FNF product that the version's own `retrieve_fnf_content` finds;
  - FNF, LCM and CAL_AB for L2A and L2B, as today; L1 runs don't need FNF.
- README: the levels, the new input, the resources, the outputs, the time per step, the disk, and the
  Memory to set (plan_only prints the figure for each run).

### 6.12 Testing

- **Fixtures, before delivery 1:** recorded catalogue items for L0, L1A and the AUX types, including an
  INTERFEROMETRIC item; small real AUX_INS, AUX_PP1 and AUX_PPS files in both formats.
  They come from the catalogue check cell, run by Joseph on MAAP.
- **Unit tests, no network:** grouping with the swath in every key; L0 and L1A searches with the whole
  group re-query; the start levels for every desired_output, with and without force_l0, as a table-driven
  test; the in-full rule by frame time; complete major cycles; baselines per group; AUX ranking, the
  schemaVersion rule and verdict caching; AUX_TEC for a slice from 23:59:00 to 00:00:57; frame footprints
  from a synthetic RAW_0S footprint and frame times; one framing record per swath, frame and cycle; stack
  grouping with the 0.7 overlap; keep or drop per frame; plan_only output and its summary; outputs and
  results per level, with exit codes (an L1C run with every stack failed exits 1 and exports nothing; one
  stack done exits 2 and exports it); the memory forecast refusal; the report fields; the token never in
  any output (today's tests extended); the run order and its gates; a failed L1 date dropping out of its
  stack and the 2-date floor; the message when MAAP refuses L0; force_l0 changing the plan hash.
- **Stubs:** tests/stub_bps.py learns framing (CPF_L1VFRA files, with duplicates), L1 (SCS with a footprint
  in its main annotation) and STA. End-to-end stub runs: L0 to FH interrupted and resumed; a change of
  version between two runs in the same folder, where every framing, L1 and STA step must run again;
  INTERFEROMETRIC ids.
- **In the image, per version:** JobOrder templates read by each version; each AUX reader accepts a file
  in that version's format and refuses one in the other; the framing libraries load; ldd is clean.
- **CI smoke test:** the Intellect workflow with plan_only on recorded catalogue answers served by
  tests/fakeserver.py; plan_only warns rather than refuses on memory, so it runs on CI's 16 GB machines.
- **On MAAP:** Joseph runs plan_only and then a real run at the end of each delivery.

### 6.13 Deliveries

Each delivery is one pull request to main with green CI, followed by a release Joseph creates.

1. **L1 from L0:** the seven-processor environments with the framing libraries, the L0 and AUX search,
   framing, frame choice, L1 and desired_output=L1, per-version storage, per-unit results and per-product
   export. Joseph tests L1 over a small area such as Gamboa with 4.5.0 and with one 4.4.x version, and
   compares the 4.4.x frame ids and times with ESA's catalogue L1A. Also the "as today" check of 6.7.
   Delivery 1 has no L1A search, so every frame starts from an estimated footprint and the real SCS__1S
   footprints decide after L1.
2. **L1C:** the L1A search, the in-full rule, the stack step with its memory forecast, desired_output=L1C
   and force_l0. Joseph tests L1C over an area with L1A and over one without, in TOM and in INT.
3. **L2A and L2B from any level:** the L2A output and the fallback for L2A, FH, FD and AGB, with the
   previous FD after framing. Joseph tests L2A and FH over an area without L1C, FD from L0, and FH over an
   area with L1C, which must behave as today.

### 6.14 Left to the builder

- Module layout and names, and the plan.json fields.
- The footprint estimate's details and margin, tuned on recorded L0 items, and the frame arithmetic used
  for planning estimates.
- The exact calls of the AUX readers and memory forecasts per version.
- The time estimates in plan_only.
- How to read the SCS__1S footprint from the product.

### 6.15 Open risks

- Catalogue content is known only from ESA's scripts until the catalogue check cell runs: the L0 and L1A
  fields and their value types (quoted or not), whether their geometry follows the swath (if not,
  L0 is found by key and by time around the L1A dates), which collection holds AUX_INS, AUX_PP1 and
  AUX_PPS, whether INTERFEROMETRIC ids carry the letter I (the job filters L0 and L1A on the phase
  letter in the id, not on eofeos:mission_phase), and whether any TOMOGRAPHIC or INTERFEROMETRIC
  product sits only in an IOC collection.
- Whether 4.4.x framing with the 4.5.0 libraries gives the same frames as ESA's 4.4.x processing: the
  calling code is identical, and delivery 1 compares frame ids and times with ESA's L1A.
- Whether the catalogue holds AUX files that 4.4.x can read for recent dates. If not, 4.4.x runs from L0
  use the newest readable file outside its validity, with a warning (decision 10).
- What /home/worker/workDir/dem, gmf and iri contain on the service, and how podman and docker users get
  them: the job checks the folders BPS will open, not their coverage.
- Real memory, disk and run times of L1 and stacking on MAAP; the forecasts guard against refusals, not
  against slow runs.
