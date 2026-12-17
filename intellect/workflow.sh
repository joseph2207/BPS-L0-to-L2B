#!/bin/bash
# Entrypoint of the ESA MAAP Processing (Insula Intellect) service: runs the BPS orchestrator on the
# job's inputs (WPS_PROPS) and saves the results into outDir/products and outDir/report.
# Arguments are ignored, as in the old deployment: an argument added by the platform must not stop the job.
exec /opt/conda/envs/orchestrator/bin/tini -g -- /opt/conda/envs/orchestrator/bin/python -m bpsrun run
