# One GeoTIFF of the area (`tiff_only`), and L1A and L1B outputs: design

Status: draft for Joseph's review, 2026-12-22. Builds on release 2026.12.5 (`main` at b22b369).
Parent design: `docs/superpowers/specs/2026-12-19-l0-to-l2b-design.md` (its decisions still hold unless this
document changes them).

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

Goals
- A `tiff_only` input (true or false, default false) on the L0 to L2B service.
- `desired_output` accepts L1A, L1B, L1C, FH, FD and AGB. L1A and L1B replace L1.
- `tiff_only=false`: one zip with every product the run made.
- `tiff_only=true`: one GeoTIFF over the area, covering as much of it as the acquisitions allow.

Non-goals
- L2A as a desired_output (still delivery 3 of the parent design).
- New calibration or geolocation algorithms: the TIFF uses BPS's own calibration and geolocation tables.
- Phase, coherence or polarimetric decompositions in the TIFF.

Anti-goals (a failure even if it runs)
- Radiometric steps at swath joins caused by mosaicking a quantity that depends on the incidence angle.
- Pixels that cannot be traced to the swath and dates they came from.
- A broken products zip that loses a whole run's output.
- Any change for `tiff_only=false` runs beyond packaging (same products, same processing).

## 3. Inputs

- `tiff_only`: true or false, default false, parsed like `force_l0` (`config._bool`).
- `desired_output`: L1A, L1B, L1C, FH, FD or AGB. `L1` is refused: "desired_output=L1 is now L1A (the SCS
  products) or L1B (the DGM products)."
- `force_l0` works with L1A, L1B and L1C (today: L1 and L1C).
- L1A and L1B run the same processing as today's L1: framing and L1 runs produce SCS__1S, SCS__1M and DGM__1S
  together (`l1run.L1_TYPES`). They differ only in what is delivered.
- `plan_only` with `tiff_only=true` shows the passes in the order the TIFF would use them (section 6).

## 4. Outputs

Today on Intellect (`INTELLECT_OUTPUTS=1`): `outDir/products` holds one zip per product, `outDir/report` holds
`BPS_report_<UTC time>.zip` (`intellect.py`). Local runs keep products as folders in `outDir`.

`tiff_only=false`
- Intellect: `outDir/products` holds one file, `BPS_products_<UTC time>.zip` (ZIP_STORED, the rasters are
  compressed already), with each product folder at the top of the zip. L1A delivers SCS__1S and SCS__1M, L1B
  delivers DGM__1S, L1C the STA__1S, FH, FD and AGB the L2B products (as today).
- Each product is appended to the zip as soon as it is final, the zip is closed after each product, then the
  product folder is deleted: the same points and the same disk as today's per-product zips. The zip is valid after
  every product. Known ceiling: a kill during the seconds of one append leaves the zip unreadable by standard tools
  (repairable with `zip -FF`); today's `.part` trick cannot apply to a file that grows.
- Local runs: unchanged (folders).

`tiff_only=true`
- The TIFF is made in both modes: Intellect puts it in `outDir/products` as the only file there; a local run
  writes it to `outDir`. Name: `BPS_<desired_output>_<UTC time>.tif`.
- The products it was made from are not delivered: on Intellect they are deleted once the TIFF is written.
- If the TIFF step fails or no product covers the area, the products are delivered as with `tiff_only=false`, and
  the report says why. The run's work is never lost to the TIFF step.
- The report zip is unchanged and also lists, per pass, the dates and products the TIFF used.

## 5. What the TIFF holds

### 5.1 L1A and L1B

Output bands (float32):

| Band | Content |
|------|---------|
| 1-4 | HH, HV, VH, VV: gamma nought, linear power, the mean over every date of one pass that reaches the pixel |
| 5 | Which pass the pixel came from: its rank in the TIFF's metadata list (1 = the pass covering most of the area), 0 = not covered |
| 6 | How many dates were averaged at the pixel |

A pass is one swath of one major cycle on one track, as in the plan (`S1_G01_M05_T029`). Its dates are the repeat
cycles of that pass (7 in TOMOGRAPHIC, 3 in INTERFEROMETRIC), all the frames of a date included.

Mosaic rule. Passes are ranked by how much of the area the union of their dates covers, most first; ties go to the
pass with more dates over the area, then the most recent. Each pixel takes the highest-ranked pass that has at
least one date there. Passes are never averaged together: different incidence angles and dates are not mixed in
one pixel. Joseph's example (S1 90%, S2 5%, S3 5%) gives S1 wherever S1 reaches, S2 in the part only S2 reaches,
then S3.

L1A is made from SCS__1S (single-look), L1B from DGM__1S (BPS's multilooked ground-range product).

### 5.2 Radiometry

- **Gamma nought, not beta nought.** L1 rasters hold beta nought (`biomass_l1product_writer.py:680`,
  `PixelQuantityType.BETA_NOUGHT`), which depends strongly on the incidence angle, so swaths in beta nought do not
  join. Gamma nought varies far less with incidence angle over vegetation, which is what makes a mosaic of swaths
  consistent. BPS's own table gives it: `gammaNought = tan(theta)`, `sigmaNought = sin(theta)`, with theta the
  incidence angle corrected for the range terrain slope from the DEM (`l1_lut_writer.compute_geometric_lut`).
  BPS L2A multiplies power by the table (`fh_commands.py:1429`), so: gamma0 = |DN|^2 * tan(theta).
- **Noise.** BPS's per-polarization denoising table is the noise in sigma nought (L2A computes
  `power * sigmaNought - denoising`, `fh_commands.py:1427-1430`). Per date: gamma0 = (|DN|^2 * sin(theta) - N) /
  cos(theta). Noise changes across the swath, so without this the cross-polarizations show steps at swath joins.
  Joseph decides (question Q1). Means that end at or below zero are set to 1e-5 (-50 dB), so 0 keeps meaning "no
  data".
- **Averaging in linear power**, never in amplitude or dB, so the mean is not biased by speckle.
- **Output in linear power**, float32. Band descriptions name the quantity and polarization.

### 5.3 Geocoding

- Each product's latitude and longitude come from its own LUT file (`latitude`, `longitude`, `height` layers that
  BPS computes from the DEM). It is the same geolocation BPS L2A geocodes from (Delaunay interpolation of the
  table's latitude and longitude, `l2a_common_functionalities.geocoding`). The GCPs in the GeoTIFFs are not
  enough: they are every 125 range samples and 750 lines (`footprint_utils.py:87-88`), kilometres apart, and
  interpolating between them misplaces hilly terrain by hundreds of metres.
- LUT axes are azimuth time (from the file's reference time) and slant-range time (`l1_lut_reader.py`). They map
  to SCS pixels with the product's time axes, and to DGM pixels through the product's ground-to-slant polynomials.
  Both are read with BPS's own `BIOMASSL1ProductReader` and `read_lut_file`, present with the same calls in 4.4.2
  to 4.5.0.
- Warping uses GDAL 3.10, already in every BPS environment (the orchestrator environment has none): one VRT per
  product with geolocation arrays (latitude and longitude resampled onto a regular grid of that product's pixels),
  warped to the output grid with `average` resampling of linear power. Output pixels finer than the input are
  filled by GDAL's inverse mapping, not left empty.
- Output grid: EPSG:4326, the bounding box of the area's polygon snapped to the cell size. The cell is the larger
  of the DGM's range and azimuth pixel spacings (from its annotation), converted to degrees at the area's central
  latitude separately for x and y so cells are about square on the ground. L1A uses the same cell as L1B.
- Pixels outside the polygon and pixels no pass reaches are 0 in every band (Joseph's "black pixels").

### 5.4 L1C

Not decided (question Q3). Proposal: the same layout and rules as L1A, made from each stack's coregistered SCS
and its own LUT, one pass per stack.

### 5.5 FH, FD and AGB

The L2B products are already on a latitude-longitude grid (geotransform, no GCPs:
`biomass_l2bfhproduct_writer.py:686-693`). The TIFF holds the map and its quality layer (FH: `_i_fh.tiff` and
`_i_fhquality.tiff`; FD and AGB: their map and quality or uncertainty layers), on the products' own grid with no
resampling, cut to the area. Several tiles are mosaicked (tiles do not overlap). Uncovered pixels: see Q5.

## 6. Which passes run when `tiff_only=true` (L1A and L1B)

Today every pass over the area runs, in name order (`l1run.run_l1`). With `tiff_only=true`:

- Passes are ranked by the area their planned L0 footprints cover. The first-ranked pass is the first-pass gate.
- After each pass, the part of the area still uncovered is the area minus the union of that pass's done products'
  L1 footprints (`frames.scs_footprint`), each shrunk by 1 km, because the estimate came within about 2 km of
  BPS's footprints. The next pass runs only if its planned footprint reaches the uncovered part; otherwise it is
  skipped and logged. The TIFF's actual coverage then comes from the geocoded pixels, so a pass that turns out to
  add nothing changes nothing in the TIFF.
- The prefetch still downloads the next pass during the current one's L1 runs; a skipped pass's download is
  deleted.
- Borneo example: S1 alone covers the area, so S2 and S3 are skipped, about half of today's L1 runs.
- `tiff_only=false`, L1C, FH, FD and AGB: unchanged.
- `plan_only`: the plan lists passes in rank order with their planned coverage; its run and disk estimates still
  count every pass (an upper bound) and say so.

## 7. Where the TIFF is made

A script shipped in the image (`bpsrun/tiffjob.py`) runs as a subprocess of the chosen BPS version's Python
(`envs/bps-<version>/bin/python -I tiffjob.py job.json`): that environment has GDAL, numpy, netCDF4 and BPS's
readers for the very version that made the products. The script imports nothing from `bpsrun`. The orchestrator
writes the job file (area, products per pass with their dates, ranks, output path, desired_output) and reads a
JSON result (bands written, coverage, products used or skipped with reasons). The script's output goes to
`run.log`.

## 8. Failures

- A product that cannot be read or geocoded is left out of its pass's mean, logged and listed in the report.
- A pass with no usable product counts as uncovered, and the next pass is considered.
- No product over the area: no TIFF; products delivered as with `tiff_only=false`; the log says so.
- The TIFF step failing: the products are delivered instead; exit code as for a partial run.

## 9. Disk

- `tiff_only=true`: products stay until the TIFF is written, then are deleted. Worst case three passes, two frames
  and seven dates: 42 runs * 0.7 GB = 29 GB; Borneo: 7 * 0.7 = 4.9 GB. The plan's disk figure adds the products
  of the passes it lists.
- `tiff_only=false`: as today.

## 10. Testing

- Synthetic products (numpy arrays plus latitude and longitude grids, no BPS) for the TIFF core: constant power
  and table give the expected gamma0; the date mean; the noise subtraction and floor; two overlapping passes take
  the higher-ranked one; the uncovered part and the outside of the polygon are 0; band 5 and band 6.
- In CI, inside the image: the script runs in every BPS environment against a product written by that version's
  own BPS writer from synthetic data, and the TIFF's georeferencing is checked against the product's GCPs (each
  GCP within one cell of where its lat and lon put it).
- Config: L1 refused with its message, L1A and L1B accepted, `tiff_only` parsed, `force_l0` with L1A and L1B.
- Zip: appending keeps the zip valid after each product; an interrupted append is detected and reported.
- On MAAP: Joseph runs Borneo with L1B and `tiff_only=true` and sends the report and the TIFF.

## 11. Open questions for Joseph

- Q1. Subtract BPS's noise tables before averaging? Recommended: yes (section 5.2).
- Q2. Tag 0 as NoData in the GeoTIFF? Statistics then skip it, but QGIS shows those pixels as transparent rather
  than black. Recommended: yes.
- Q3. L1C with `tiff_only`: the same as L1A from the coregistered stacks, or one band per date? Recommended: the
  same as L1A.
- Q4. L1A and L1B will look much alike: on a map grid an SCS product's fine azimuth pixels are averaged into
  ground cells, as BPS's multilook does for DGM. Keep L1A on the DGM's cell, or a finer grid (larger file, more
  speckle)? Recommended: the DGM's cell.
- Q5. FH, FD and AGB: uncovered pixels as BPS's own NoData value rather than 0, since 0 is a real height, biomass
  or "no disturbance"? Recommended: BPS's NoData.

## 12. Calls I made (Joseph can overturn any)

- Gamma nought as the TIFF's quantity (this replaces "values as BPS writes them" from my first proposal).
- Linear power, float32, plus bands 5 and 6 for traceability.
- Pass ranking: coverage, then number of dates, then most recent.
- Cell size from the DGM's pixel spacing, for L1A and L1B alike.
- Only the passes needed for coverage run when `tiff_only=true`.
- One products zip built by appending; the TIFF falls back to the products zip when it cannot be made.
- File names `BPS_products_<UTC time>.zip` and `BPS_<desired_output>_<UTC time>.tif`.
