# ESA MAAP Processing (Insula Intellect) service image. Paste this file and workflow.sh into the
# service's Sources tab (tick Executable for workflow.sh), then Build. README: "Run on ESA MAAP Processing".
ARG BASE_IMAGE=ghcr.io/joseph2207/bps-multiversion:2026.12.2
FROM ${BASE_IMAGE}
USER root
ENV INTELLECT_OUTPUTS=1
COPY workflow.sh /opt/bps/workflow.sh
RUN chmod 755 /opt/bps/workflow.sh
ENTRYPOINT ["/opt/bps/workflow.sh"]
