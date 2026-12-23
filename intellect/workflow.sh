#!/bin/bash
# Entrypoint of the ESA MAAP Processing (Insula Intellect) service: runs the BPS orchestrator on the
# job's inputs (WPS_PROPS) and saves the results into outDir/products (one zip per product, L1 or L2B; with
# tiff_only the GeoTIFF files as they are) and outDir/report (one zip with the report and the logs).
# Arguments are ignored, as in the old deployment: an argument added by the platform must not stop the job.
# -s: on ESA MAAP Processing the platform starts this script as a child process, so tini is not PID 1
# and must register as subreaper to reap BPS's orphaned processes.
# -e 1 -e 2: the platform saves outDir only after a job that ends with exit code 0, so a failed (1) or
# partial (2) run ends with 0 too; its result is in run_report.json and run.log in the report zip.
exec /opt/conda/envs/orchestrator/bin/tini -s -g -e 1 -e 2 -- /opt/conda/envs/orchestrator/bin/python -m bpsrun run
