FROM docker.io/library/debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
ARG TARGETARCH

COPY --from=docker.io/mambaorg/micromamba:2.10.0@sha256:e1476182cd40eb1f7c0cfae4adec9bfd78f3d7f05c61368306abfdc8939c1198 /bin/micromamba /usr/local/bin/micromamba
# debian:bookworm-slim has no CA bundle and apt is not allowed: take the system bundle from the pinned micromamba image.
COPY --from=docker.io/mambaorg/micromamba:2.10.0@sha256:e1476182cd40eb1f7c0cfae4adec9bfd78f3d7f05c61368306abfdc8939c1198 /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

COPY locks /opt/bps/locks
# One RUN so identical files are hardlinked across envs. Optional secret "ca" = extra CA bundle for micromamba
# (only for builds behind a TLS-intercepting proxy; CI does not pass it).
RUN --mount=type=secret,id=ca,required=false \
    set -eu; \
    case "$TARGETARCH" in amd64) P=linux-64;; *) echo "BPS L1 processors exist only for linux/amd64: build with --platform linux/amd64" >&2; exit 1;; esac; \
    [ -f /run/secrets/ca ] && export MAMBA_SSL_VERIFY=/run/secrets/ca; \
    export MAMBA_ROOT_PREFIX=/opt/conda; \
    for e in orchestrator bps-4.4.2 bps-4.4.3 bps-4.4.4 bps-4.4.5 bps-4.5.0; do \
      micromamba create -y -p /opt/conda/envs/$e --file /opt/bps/locks/$e-$P.lock; \
    done; \
    micromamba clean -a -y

COPY bpsrun /opt/bps/bpsrun
ARG IMAGE_TAG=dev
ARG COMMIT=unknown
RUN PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/bps /opt/conda/envs/orchestrator/bin/python -m bpsrun.buildcheck \
    --envs-root /opt/conda/envs --locks /opt/bps/locks --out /opt/bps/versions.json \
    --image-tag "$IMAGE_TAG" --commit "$COMMIT" \
    --image-name ghcr.io/joseph2207/bps-l0-l2b

RUN useradd -u 1000 -m worker && mkdir -p /home/worker/workDir /home/worker/resources \
    && chown worker:worker /home/worker/workDir /home/worker/resources

ENV PYTHONPATH=/opt/bps \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    NUMBA_CACHE_DIR=/tmp/numba \
    MPLCONFIGDIR=/tmp/mpl \
    HDF5_USE_FILE_LOCKING=FALSE \
    IN_DIR=/home/worker/workDir/inDir \
    OUT_DIR=/home/worker/workDir/outDir \
    WPS_PROPS=/home/worker/workDir/WPS-INPUT.properties

ARG BUILD_DATE=unknown
LABEL org.opencontainers.image.title="BPS L0 to L2B" \
      org.opencontainers.image.description="ESA Biomass Processing Suite from L0 to L2B with a user-chosen BPS version (linux/amd64)" \
      org.opencontainers.image.source="https://github.com/joseph2207/BPS-L0-to-L2B" \
      bps.versions="4.4.2,4.4.3,4.4.4,4.4.5,4.5.0" \
      org.opencontainers.image.created="$BUILD_DATE" \
      org.opencontainers.image.revision="$COMMIT"

USER worker
WORKDIR /home/worker/workDir
ENTRYPOINT ["/opt/conda/envs/orchestrator/bin/tini", "-g", "--", "/opt/conda/envs/orchestrator/bin/python", "-m", "bpsrun"]
