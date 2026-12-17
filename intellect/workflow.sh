#!/bin/bash
# Entrypoint of the ESA MAAP Processing (Insula Intellect) service: runs the BPS orchestrator on the
# job's inputs (WPS_PROPS) and saves the results into outDir/products and outDir/report.
exec /opt/conda/envs/orchestrator/bin/tini -g -- /opt/conda/envs/orchestrator/bin/python -m bpsrun "$@"
