# One GeoTIFF of the area (`tiff_only`), and L1A and L1B outputs: design

Status: revised after three reviews (SAR science, software and operations, build plan) and checked on one real
Borneo SCS__1S and DGM__1S (annotation and LUT files, section 14), 2026-12-22. Joseph answered Q1 and Q2 (section 11). Builds on release 2026.12.5 (`main` at b22b369). Parent design:
`docs/superpowers/specs/2026-12-19-l0-to-l2b-design.md`; its decisions hold unless section 13 lists them as replaced.

## 1. Intent

Joseph's words (22 Dec):

- "If tiff_only is True, the final output of the processing shall be one single .tiff file of the selected area
  (aoi). If tiff_only is False, the job gives as output one unique .zip folder containing all the processed
  products."
- "desired_output should contain both L1A and L1B, to differentiate between Level 1A (SCS) and Level 1B (DGM)
  products."
- On what the TIFF holds he chose option C (each band the average of one swath's dates), extended: "The important
  thing is that all the selected aoi is fully covered. So, it can be that S1 only covers 90% of the aoi, S2 5% and
  S3 the remaining 5%. In this case, apply C to S1, S2 and S3 in order to produce one single .tiff file that is
  fully covered by the 3 swaths. If there are not enough products to fully cover the aoi, produce a .tiff file
  with the maximum coverage achievable, filling the uncovered area with black pixels."
- "deliver a final solution that is scientifically and technically consistent."

Why: a user who selects an area wants an image of that area, ready to open in a GIS, not a set of radar-geometry
products to geocode and mosaic themselves.

## 2. Goals, non-goals, anti-goals

Goals (this release)
- A `tiff_only` input (true or false, default false) on the L0 to L2B service.
- `desired_output` accepts L1A, L1B, L1C, FH, FD and AGB. L1A and L1B replace L1.
- `tiff_only=false`: one zip with every product the run made, for every desired_output.
- `tiff_only=true` with L1A or L1B: one GeoTIFF over the area, covering as much of it as the acquisitions allow.

Next release (Joseph, Q1)
- `tiff_only=true` with L1C, FH, FD and AGB (outline in 5.6). Until then config refuses the combination.

Non-goals
- L2A as a desired_output (delivery 3 of the parent design).
- A full radiometric terrain flattening (illuminated-area integration), a noise model or a geolocation of our
  own: the TIFF uses BPS's calibration (beta nought), and the gamma nought table, incidence angles and geolocation
  BPS writes in each product's LUT file.
- Balancing the seams between swaths empirically.
- Phase, coherence or polarimetric decompositions.

Anti-goals (a failure even if it runs)
- Mixing the incidence angles or dates of different passes in one pixel.
- A pixel that cannot be traced to the pass and dates it came from.
- Counting one acquisition twice in a mean.
- A products zip that loses earlier products when the disk fills.
- A run that stops early and delivers nothing it had finished.
- Any change to the processing for `tiff_only=false` (packaging only).

## 3. Inputs

- `tiff_only`: parsed like `force_l0` (`config._bool`). Not part of `inputs_hash`: the plan does not depend on it.
- `desired_output`: L1A, L1B, L1C, FH, FD or AGB. `L1` is refused: "desired_output=L1 is now L1A (the SCS
  products) or L1B (the DGM products)."
- `config.level(out)` returns "L1" for L1A and L1B and `out` otherwise. Every place that dispatches on the
  processing level uses it: the plan's build and limits, `inputs_hash`, the runner's dispatch, the resource-folder
  and memory checks (`__main__.py`, `preflight.check_memory`) and the `force_l0` check. Only delivery (section 4)
  and messages read L1A or L1B. L1A and L1B therefore share `plan.json` and the pass markers, and plans made for
  L1 stay valid.
- `force_l0` works with L1A, L1B and L1C.
- `tiff_only=true` is refused with L1C, FH, FD and AGB: "tiff_only works with desired_output L1A or L1B in this
  release; L1C, FH, FD and AGB come in the next one."
- `tiff_only=true` is refused for an area across the antimeridian (a MultiPolygon split at ±180°): its bounding
  box would span the globe.
- `plan_only` with `tiff_only=true` also prints the TIFF's grid size and its size in MB.

## 4. Outputs

Today on Intellect (`INTELLECT_OUTPUTS=1`): `outDir/products` holds one zip per product, `outDir/report` holds
`BPS_report_<UTC time>.zip` (`intellect.py`). Local runs keep products as folders in `outDir`.

On Intellect, in both modes
- Each final product is appended, as soon as it is final, to one zip,
  `outDir/products/BPS_products_<UTC time>.zip` (ZIP_STORED, the rasters are compressed already), with the product
  folder at the top of the zip; then its folder is deleted. Same points and same disk as today's per-product zips:
  L1A and L1B per frame (`l1run.run_pass`), L1C per stack (`l1crun`), FH, FD and AGB at the end
  (`intellect.export_outputs`).
- What is delivered follows desired_output, through one helper `delivered(products, desired_output)` used by every
  export, the end-of-run export included: L1A gives SCS__1S and SCS__1M, L1B gives DGM__1S, L1C gives STA__1S and
  STA__1M, FH, FD and AGB give their L2B products. The folders of the types L1A or L1B leave out are deleted when
  their pass is done.
- Append with rollback: before appending, keep the offset where the zip's central directory starts and the bytes
  from there to the end. On any error, a full disk included, write them back at that offset and truncate, so the
  zip is exactly as before, then raise. A zip that does not open is never appended to (`zipfile` would start a new
  archive at its end and hide the earlier members without an error): log it and start a new zip with a new name.
  Names already in the zip are skipped, so exporting twice changes nothing. An existing `BPS_products_*.zip` in
  `outDir/products` is reused. ZIP64 covers zips over 4 GB and over 65,535 members.
- `_export`'s "Saved N products" counts the zip's members.

`tiff_only=false`
- `outDir/products` holds the products zip. Local runs: unchanged (folders).

`tiff_only=true` (L1A or L1B)
- After the last pass, the TIFF step reads the products from the zip (on Intellect, one product at a time,
  extracted into the TIFF step's temp folder and deleted after use) or from their folders (local runs).
- The TIFF is written in the work folder and moved into `outDir/products` (Intellect) or `outDir` (local runs)
  only once complete. On Intellect the products zip is then deleted, so `products` holds the TIFF alone.
- Name: `BPS_<desired_output>_<UTC time>.tif`. A local rerun replaces an earlier `BPS_<desired_output>_*.tif`.
- If the TIFF step fails, the products zip stays and is delivered instead, and the report says why. This needs no
  extra code: the zip is already complete.
- If no product reaches the area (every frame was dropped as outside it), there is no TIFF and no zip. The run
  ends `no_data` and `run.log` says so.
- The report zip also holds the TIFF step's log, its job file and its result.

## 5. What the TIFF holds (L1A and L1B)

### 5.1 Bands and the mosaic

Output bands, float32:

| Band | Content |
|------|---------|
| 1-4 | HH, HV, VH, VV: gamma nought from BPS's own table (5.2), linear power, the mean over the dates of one pass at the pixel |
| 5 | Source pass: its index in the TIFF's metadata list of passes; 0 = not covered |
| 6 | Number of dates averaged at the pixel |
| 7 | Local incidence angle used for gamma nought, degrees (atan of BPS's table), the mean over those dates |

A pass is one swath of one major cycle on one track, as in the plan (`S1_G01_M05_T029`). Its dates are its repeat
cycles (7 in TOMOGRAPHIC, 3 in INTERFEROMETRIC).

Per pass:
1. Each product is geocoded onto the output grid (5.3).
2. The products of one date, the frames of one acquisition, are merged first. Where two frames overlap (2 s, about
   14 km along track: `FRAME_OVERLAP` in `transcoder/utils/constants.py`), their values are averaged into one
   sample, so a date counts once.
3. The pass's value is the mean of its dates in linear power. Band 6 counts distinct dates.

Mosaic, one rule, applied once all passes are geocoded:
- A pass holds a cell when at least half its dates reach it, rounded up (4 of 7, 2 of 3). Near a pass's edge the
  orbit baselines shift the dates' footprints, so only some dates reach there; such cells are not held.
- Passes are ranked by the share of the area they hold, then by their number of dates, then by their most recent
  date, then by pass id, so the order is always the same.
- Each cell takes the highest-ranked pass that holds it. A cell that no pass holds takes the pass with the most
  dates there (ties by rank). A cell that no date reaches is uncovered.
- Passes are never averaged together. Joseph's example (S1 90%, S2 5%, S3 5%) gives S1 wherever S1 holds, S2 where
  only S2 does, then S3.

L1A is made from SCS__1S, L1B from DGM__1S.

### 5.2 Radiometry

- BPS writes beta nought (`biomass_l1product_writer.py`, `PixelQuantityType.BETA_NOUGHT`; line 680 in 4.5.0, 684
  in 4.4.x): beta0 = |DN|^2 for SCS (complex) and DN^2 for DGM, whose pixels are amplitudes (the Borneo DGM's
  annotation: `pixelRepresentation` Abs, `pixelQuantity` Beta-Nought; BPS's quick-look and ESA's scripts square
  them). Borneo's L1A and L1B TIFFs agreeing within about 0.1 dB on
  average confirms it on real data (section 10).
- Beta nought depends strongly on the incidence angle and on the terrain, so swaths in beta nought do not join.
  The TIFF holds gamma0 = beta0 * gammaNought, with BPS's own `gammaNought` table from the product's LUT file,
  interpolated to the product's pixels in radar geometry before geocoding, as BPS L2A applies its `sigmaNought`
  table. On the Borneo product the table equals tan(`incidenceAngle` - `rangeTerrainSlope`) to 1e-5: the local
  incidence angle corrected for the range slope from the DEM (`l1_lut_writer.compute_geometric_lut`). Azimuth
  slopes are not in it.
- The table is fine enough. On the real Borneo product (AUX_PP1 as used in Joseph's run) the LUT nodes lie every 2
  SCS range samples and 12 SCS lines: 40 m in slant range and 80 m in azimuth, 75 to 86 m on the ground. BPS's
  built-in default (every 20 samples and 120 lines, `biomass_l1product._default_lut_parameters`) would put them a
  few hundred metres apart, which was the reviews' concern; the real file does not bear it out.
- It matters in Joseph's area: heights 155 to 1702 m, range slopes -30° to +20°, local incidence 8° to 57° (1st to
  99th percentile), so the terrain changes gamma nought by -5.7 to +4.7 dB compared with an ellipsoid-only version.
  Correcting the range slopes removes most of what makes neighbouring swaths, which see the slopes at different
  angles, disagree in hills.
- Cells where the table is 0 or less (local incidence 0° or less: layover) or where the local incidence is 85° or
  more (near shadow, where the correction multiplies noise) are no data for that product. In Joseph's area that is
  2 of 76,595 LUT nodes.
- Band descriptions and metadata say "gamma nought from BPS's LUT (local incidence from the range slope), not
  terrain-flattened by area integration".
- Thermal noise: not subtracted (Joseph, Q2). BPS never denoises SCS, and denoises DGM only when AUX_PP1's thermal
  denoising flag is on; the product's `thermalDenoisingFlag` says which, and the TIFF's metadata records it. Both
  Borneo products have it false.
- Averaging is in linear power, never in amplitude or dB (averaging single-look data in dB biases it low by about
  2.5 dB). Output in linear power. With no noise subtracted every value is positive, so 0 can only mean "no data"
  and no floor is needed.
- Inputs: NaN and the products' no-data value (-9999, in the focusing margins and as the LUT's fill value) are
  masked in the rasters and in every LUT layer used, before squaring or interpolating. NaN is the no-data value in
  between. BPS's reader writes the file's no-data value back with its default fill
  (`biomass_l1product_reader.py:89` in 4.5.0), so the TIFF step masks it itself, the same way in every version.
- Products made without the DEM are left out of the TIFF and listed in the report. Their annotation has
  `heightModelUsedFlag` false: BPS fell back to the ellipsoid, which misplaces hilly terrain by about 1 km per
  500 m of height. (Both Borneo products have it true, with the Copernicus DEM GLO-90.)

### 5.3 Geocoding

- Geolocation comes from each product's LUT latitude and longitude, which BPS computes with the DEM: the same
  geolocation BPS L2A geocodes from (`l2a_common_functionalities.geocoding`). The GeoTIFFs' GCPs are not used: they
  are much sparser, and their spacing differs between versions.
- LUT axes: the `geometry` and `radiometry` layers use the RGC axes (`slantRangeTimeRGC`, `relativeAzimuthTimeRGC`),
  regular, with azimuth times relative to the file's `startTime`, the product's first line. The SCS and DGM of one
  frame carry the same layers, each referenced to its own start (49 ms apart in Borneo, consistent to the
  microsecond). The nodes reach beyond the product, about 2.3 s before and after in azimuth.
- Node to pixel: for SCS, pixel = (node slant-range time - `firstSampleSlantRangeTime`) / `rangeTimeInterval`, and
  line = relative azimuth time / `azimuthTimeInterval` (Borneo: every 2 samples and 12 lines). For DGM, the line
  likewise, and the ground-range pixel by inverting the product's one ground-to-slant polynomial
  (`groundToSlantCoefficients`: slant-range time as a polynomial of ground range in metres from `gr0`) and dividing
  by `rangePixelSpacing`. The node columns sit at the same pixels on every line.
- Warping uses GDAL 3.10, present in every BPS environment: per product, geolocation arrays on a regular grid of
  pixels (latitude and longitude interpolated from the LUT nodes, at about the node spacing), each sample at a pixel
  centre (`PIXEL_OFFSET` and `LINE_OFFSET` 0.5 with the default `TOP_LEFT_CORNER` convention: `PIXEL_CENTER` would
  put the samples (step - 1) / 2 pixels off, as a spike on GDAL 3.10.3 showed), warped onto the output grid with
  `average` for gamma nought and the local incidence angle, NaN as source and destination no-data. The spike placed
  values to 0.08 pixel and warped a full SCS frame in about 7 s.
- Accuracy, stated in the TIFF's metadata and the README: as BPS L2A's. With nodes 75 to 86 m apart, interpolating
  between them adds little even in hills, so about one cell (46 m) is expected; the DEM BPS used (Copernicus GLO-90
  in Borneo) sets the limit. Layover and near-shadow cells are left out by the table rule (5.2).
- Output grid: EPSG:4326 on BPS's DGG lattice at half its 3" spacing (`transcoder/utils/dgg_utils.py`): 1.5" in
  latitude (about 46 m), and in longitude 1.5" between 50°S and 50°N, 2.25" up to 60° and 3" beyond, with pixel
  centres on the lattice. The TIFF therefore overlays FD pixel for pixel and FH and AGB two to one. The grid covers
  the area's bounding box, snapped outward to the lattice. An area across two longitude bands uses its centre's
  band. L1A and L1B use the same grid.
- Cells outside the polygon and uncovered cells are 0 in every band, and 0 is tagged as the TIFF's no-data value.
  Viewers that ignore the tag show those cells black (Joseph's "black pixels"). QGIS and statistics skip them; QGIS
  draws them transparent unless its no-data colour is set to black.

### 5.4 File

- GeoTIFF with `TILED=YES`, `COMPRESS=DEFLATE`, `PREDICTOR=3`, `BIGTIFF=IF_SAFER`.
- Metadata: per pass, its index, id, dates, the products used and those left out with the reason; per product, the
  BPS version, AUX_PP1 and AUX_INS; the notes on quantity, noise and accuracy. Band descriptions name the quantity
  and polarization.
- Size before compression: cells * 7 * 4 bytes. Borneo's area: about 576 * 591 cells, about 10 MB.

### 5.5 Seams

Seams remain, and this release does not balance them:
- HH and VV keep a few tenths of a dB between swaths several degrees apart (angle dependence that gamma nought does
  not remove); HV and VH much less.
- Passes up to 10 weeks apart can differ by 0.5 to 1 dB at P-band (moisture, rain).
- In hills, BPS's table corrects the range slopes, but not the azimuth slopes or the residual angle dependence.

Bands 5 to 7 show where each pass, date count and angle applies, so users can tell a seam from a change on the
ground.

### 5.6 Next release: L1C, FH, FD and AGB (outline; Joseph chose the next release)

- L1C: per stack, average the coregistered dates in the stack's primary geometry and warp once, so there is no
  misregistration between dates. The STA LUT's azimuth axis is relative to its first node, so its axes are rebuilt
  as L2A does (`l2a_processor/commands.py`). The bands allow XX where AUX_PPS combines HV and VH. The stacks
  themselves are the input, since `l1crun` deletes a pass's L1 products after stacking.
- FH, FD and AGB: mosaic the tiles (neighbouring tiles share one row and one column: take one), cut to the polygon,
  keep the products' grid. Layers: FH `fh` and `fhquality`; AGB `agb` and `agb_std_dev`; FD `fd` and
  `probability`, as float32. No-data -9999, not 0, since 0 is a real height, biomass or "no disturbance".

## 6. Which passes run

Every pass over the area runs, as today (`l1run.run_l1`), whatever `tiff_only` says, and the TIFF picks from all of
them (5.1). This is the simplest rule that stays consistent: the result does not depend on footprint estimates, a
pass whose products fail is covered by the next one, and the download, prefetch and marker logic do not change.

Cost: passes the TIFF ends up not using are processed anyway. In Borneo that is S2 and S3, about 10 L1 runs or 50
minutes at the logged 5 to 5.5 minutes per run. Skipping them can come later, decided per pass from the TIFF step's
own coverage.

## 7. Where the TIFF is made

- `bpsrun/tiffjob.py`, shipped in the image, runs as a subprocess of the chosen BPS version's Python
  (`envs/bps-<version>/bin/python -I tiffjob.py job.json`), with the environment from `versions.bps_env` (it sets
  `PROJ_DATA`, without which GeoTIFFs get no CRS). That environment has GDAL, numpy, scipy and netCDF4. The script reads
  the product format itself (annotation XML, LUT netCDF, `*_i_abs.tiff`), not through BPS's Python readers, whose
  API is internal and reads whole products with their orbit and attitude. It imports nothing from `bpsrun`.
- Job file: the area, the grid, the passes with their products (folder, or zip and member) and dates,
  desired_output, the output path and the temp folder. Result: a JSON file, not stdout (GDAL and numpy warn there):
  coverage per pass, bands written, products used or left out with reasons.
- `CPL_TMPDIR` and every temp file go under the work folder's `tiff/`, which Intellect's storage and the disk-full
  cleanup cover, unlike /tmp.
- The script's output goes to `v<version>/logs/TIFF_<desired_output>.log`, which the report collects, and
  `run.log` gets a summary.
- Ctrl-C is handled as `runner.run_processor` does (terminate, then kill). No timeout, like the other steps.

## 8. Report and exit code

- The TIFF is one more target in `run_report.json`: `{"id": <tif name>, "kind": "TIFF", "status": "done" |
  "failed" | "no_data", "products": [path], "message": ..., "passes": [{"id", "index", "coverage", "dates",
  "used", "left_out": [{"id", "why"}]}]}`.
- `exit_code` follows from it as for any target: a failed TIFF beside done units gives 2 (partial), `no_data`
  gives 0. The results table prints it, and `_done_products` ignores it (it is a file).
- A product that cannot be read or geocoded is left out of its pass, logged, and listed under `left_out`.

## 9. Disk and memory

- Disk on Intellect: unchanged up to the TIFF step, since products are zipped as they are made. The TIFF step adds
  one extracted product (about 0.7 GB) and the TIFF itself. The plan's disk figure adds both.
- Memory: about 50 bytes per cell per pass (sums, counts, the angle and one date in progress): Borneo's area under
  0.1 GB, a 1° by 1° area about 0.3 GB per pass, plus GDAL's warp buffers. `plan_only` prints the figure.

## 10. Testing

- The TIFF core, with synthetic arrays (power, latitude and longitude grids, incidence angles), run under every BPS
  version's Python from the orchestrator's pytest, as `tests/test_auxread.py` runs each version's AUX readers:
  constant beta0 and angle give the expected gamma0; the mean over dates; two frames of one date count once; a
  pass with fewer than half its dates there does not hold a cell; two passes give the higher-ranked one; outside
  the polygon and uncovered cells are 0; bands 5 to 7; -9999 is masked; a product made without the DEM is left out.
- A product-format contract in `buildcheck.check_env` for every environment: the BPS version's own code still
  writes what `tiffjob` reads (the LUT layer and axis names in `l1_lut_writer.py`, `PolarisationsSequence`, the
  `_i_abs.tiff`, `_annot.xml` and `_lut.nc` file names, the annotation tags in its XSDs), and the libraries import.
  A BPS version that breaks them fails the image build.
- Real Borneo files as fixtures: the two annotations (gzipped) and their LUTs cut to 40 by 30 nodes, so the readers
  are tested on what BPS 4.4.4 wrote.
- End-to-end stub runs get a `tiff.make()` seam to monkeypatch (the stub's L1 products hold no rasters).
- Zip: a full disk (`OSError` with `ENOSPC`) injected during an append's data and during its central directory
  leaves the earlier products readable and the zip as it was; a broken zip is not appended to; exporting twice adds
  nothing; ZIP64 with lowered limits (`zipfile.ZIP64_LIMIT`, `zipfile.ZIP_FILECOUNT_LIMIT`).
- Config: L1 refused with its message; L1A and L1B accepted and sharing `plan.json`; `tiff_only` parsed and refused
  with L1C, FH, FD and AGB and across the antimeridian; `force_l0` with L1A and L1B.
- CI smoke test: loop over FH, L1A, L1B and L1C, each asserting its expected stop reason, so an input error cannot
  pass unnoticed.
- On MAAP, Joseph runs Borneo with `tiff_only=true`, once with L1A and once with L1B. Checks: each TIFF opens in
  QGIS over the area; the two agree within about 0.1 dB on average (the DGM amplitude convention); seams and
  geolocation look as expected.

## 11. Joseph's answers (22 Dec)

- Q1. `tiff_only` with L1C, FH, FD and AGB: the next release ("start with L1A and L1B and doing the rest in the
  next release").
- Q2. Thermal noise: "do not remove thermal noise".

## 12. Calls I made (Joseph can overturn any)

- Gamma nought from BPS's own LUT table, with layover and near-shadow cells left out (5.2).
- Every pass runs, and the TIFF picks from them (section 6).
- A pass holds a cell only with at least half its dates there; the frames of one date merge before the mean.
- Bands 5 to 7 for traceability (source pass, number of dates, local incidence angle).
- The DGG 1.5" grid for L1A and L1B alike.
- 0 tagged as no-data.
- No TIFF when nothing reaches the area.
- Products made without the DEM are left out.
- Every product zipped as it is made, in both modes; the TIFF falls back to the products zip.
- File names `BPS_products_<UTC time>.zip` and `BPS_<desired_output>_<UTC time>.tif`.
- Not in this release: a layover and shadow flag, seam balancing, a per-date quality check.

## 13. Parent decisions this replaces

- Decision 6 ("Products delivered: all of them, one zip each"): all of them, in one zip.
- 6.1 and 6.2: desired_output L1 becomes L1A and L1B.
- 6.9 (outputs): as section 4.
- FH, FD and AGB packaging now differs from BPS-multi-versions' service (one zip, not one per product). It is
  packaging only, as Joseph asked; the processing is unchanged.

## 14. What the real Borneo product showed (22 Dec)

One SCS__1S and one DGM__1S of frame S1_G01_M05_T029_F002, cycle 1 (BPS 4.4.4), annotation and LUT files:
- LUT `geometry` and `radiometry` nodes: 2123 by 707, every 2 SCS samples and 12 SCS lines, 75 to 86 m on the
  ground. No fill values (-9999) in those layers; `faradayRotationStd` is all fill.
- `gammaNought` = tan(`incidenceAngle` - `rangeTerrainSlope`) and `sigmaNought` = sin(the same), to 1e-5.
- Heights in the area 155 to 1702 m. The table is 0 or less at 2 of 76,595 nodes there, 75 of 1.5 million in the
  frame.
- DGM: `pixelRepresentation` Abs, `pixelQuantity` Beta-Nought, 25 m by 22.4 m pixels, one ground-to-slant
  polynomial. SCS: 19.8 m in slant range by 6.7 m in azimuth, 1368 samples by 20768 lines.
- `thermalDenoisingFlag` false and `heightModelUsedFlag` true (Copernicus DEM GLO-90) in both.
- Still to check on real rasters: mean DGM^2 against mean |SCS|^2, from Joseph's L1A and L1B TIFFs over the same
  area (section 10).
