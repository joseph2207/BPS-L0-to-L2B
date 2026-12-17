#!/bin/bash
# Entrypoint of the ESA MAAP Processing (Insula Intellect) service: runs the BPS orchestrator on the
# job's inputs (WPS_PROPS) and saves the results into outDir/products and outDir/report.
# Arguments are ignored, as in the old deployment: an argument added by the platform must not stop the job.
# -s: on ESA MAAP Processing the platform starts this script as a child process, so tini is not PID 1
# and must register as subreaper to reap BPS's orphaned processes.
exec /opt/conda/envs/orchestrator/bin/tini -s -g -- /opt/conda/envs/orchestrator/bin/python -m bpsrun run
