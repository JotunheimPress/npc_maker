# syntax=docker/dockerfile:1
# Python 3.13: pytincture (the new page, PYTINCTURE_PLAN.md) needs 3.13+. Every other
# requirement was checked to install on it (2026-10-26).
ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim

# ── wapyt, the new page's widgetset: not on PyPI, so built from GitHub at a pinned commit.
# Two wheels: 0.3.0 for the server's Python (pytincture's widgetset discovery reads it) and
# 99.99.99 for the BROWSER, with its asset manifest regenerated for that version
# (pytincture hash-checks every widget asset). Same recipe and commit as ai-stack/stack-ui
# and ~/Development/Pytinc/basilisk_wapyt. Local checkout instead:
#   podman build --build-context wapyt-src=../../Pytinc/wa_pytincture_widgetset .
FROM ${PYTHON_IMAGE} AS wapyt-git
ARG WAPYT_REPO=https://github.com/WAwesome-AI/wa_pytincture_widgetset.git
ARG WAPYT_REF=c6b8d5e8842d0a9b6f3b681c5745766431d742e2
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$WAPYT_REPO" /src \
    && git -C /src checkout --quiet "$WAPYT_REF" \
    && rm -rf /src/.git

FROM scratch AS wapyt-src
COPY --from=wapyt-git /src /

FROM ${PYTHON_IMAGE} AS wapyt-wheels
COPY --from=wapyt-src / /wapyt
RUN set -eu; \
    pip wheel --no-cache-dir --no-deps /wapyt -w /wheels/server; \
    cp -r /wapyt /dev-src; \
    sed -i 's/^version = ".*"$/version = "99.99.99"/' /dev-src/pyproject.toml; \
    grep -q "pytincture-assets.json" /dev-src/MANIFEST.in \
        || sed -i '1i include wapyt/pytincture-assets.json' /dev-src/MANIFEST.in; \
    python /wapyt/scripts/generate_assets_manifest.py /dev-src; \
    pip wheel --no-cache-dir --no-deps /dev-src -w /wheels/browser; \
    ls /wheels/server/wapyt-*.whl /wheels/browser/wapyt-99.99.99-py3-none-any.whl

# ── Muninn, the shared package (../muninn). Its own repo, used by
# Whimsy and Rhapsode. Public under MIT. Builds pass a local checkout when there is one
# (run-podman.sh uses ../muninn); the pinned clone below is the
# fallback. MUNINN_REF records the version tested:
#   podman build --build-context muninn-src=../muninn .
FROM ${PYTHON_IMAGE} AS muninn-git
ARG MUNINN_REPO=https://github.com/JotunheimPress/muninn.git
ARG MUNINN_REF=13c6c047e393ac5833fe5c53e8673c5059acd4dc
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$MUNINN_REPO" /src \
    && git -C /src checkout --quiet "$MUNINN_REF" \
    && rm -rf /src/.git

FROM scratch AS muninn-src
COPY --from=muninn-git /src /

# ── Bifrost, the shared auth package (../bifrost; N2_PLAN.md D-15), public under MIT:
# run-podman.sh passes a local checkout when there is one; the pinned clone is the fallback.
#   podman build --build-context bifrost-src=../bifrost .
FROM ${PYTHON_IMAGE} AS bifrost-git
ARG BIFROST_REPO=https://github.com/JotunheimPress/bifrost.git
ARG BIFROST_REF=0bc8b2f866023b2e5279969f4993c1705b3f9198
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$BIFROST_REPO" /src \
    && git -C /src checkout --quiet "$BIFROST_REF" \
    && rm -rf /src/.git

FROM scratch AS bifrost-src
COPY --from=bifrost-git /src /

# ── npc_maker ─────────────────────────────────────────────────────────────────
FROM ${PYTHON_IMAGE}

LABEL org.opencontainers.image.title="npc_maker"
LABEL org.opencontainers.image.description="A GM's tool for creating casts of NPCs (FastAPI + KoboldCPP)"

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=wapyt-wheels /wheels/server/ /tmp/wapyt/
RUN pip install --no-cache-dir /tmp/wapyt/wapyt-*.whl && rm -rf /tmp/wapyt

# Muninn: services/kobold.py uses its reply clean-up (N1_PLAN.md D-12).
COPY --from=muninn-src / /tmp/muninn
RUN pip install --no-cache-dir /tmp/muninn && rm -rf /tmp/muninn
# Bifrost: signing in through jp-auth and checking its tokens (N2_PLAN.md S-2).
COPY --from=bifrost-src / /tmp/bifrost
RUN pip install --no-cache-dir "/tmp/bifrost[fastapi,hub]" && rm -rf /tmp/bifrost
COPY main.py run.py manage.py service.py ./
COPY models/ ./models/
COPY services/ ./services/
COPY migrations/ ./migrations/
# The page (pytincture): browser code + BFF classes, and its server-side helpers.
COPY pantheon_web/ ./pantheon_web/
COPY appcode/ ./appcode/
COPY --from=wapyt-wheels /wheels/browser/wapyt-99.99.99-py3-none-any.whl ./appcode/

RUN mkdir -p /app/data

# KoboldCPP URL — override with -e KOBOLD_URL=http://... at runtime.
ENV KOBOLD_URL=http://koboldcpp:5001

# Binds all interfaces INSIDE the container so a published port reaches it; run-podman.sh
# publishes it on 127.0.0.1 only, because the login is loopback-only.
# PANTHEON_PORT must equal the published host port: it is also the page's origin.
ENV PANTHEON_BIND=0.0.0.0 \
    PANTHEON_PORT=7865

EXPOSE 7865

# HEALTHCHECK is a docker-format field with no OCI slot, so podman drops it unless the build
# passes --format docker (run-podman.sh does). Without that flag this block is silently inert.
#
# Probes /api/health: public, and true whenever the server answers, so a KoboldCPP outage
# does not mark npc_maker unhealthy. 127.0.0.1, not localhost (localhost is redirected).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fs http://127.0.0.1:${PANTHEON_PORT}/api/health || exit 1

CMD ["python3", "service.py"]
