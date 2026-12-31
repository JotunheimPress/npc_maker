#!/usr/bin/env bash
# ============================================================
# npc_maker — Podman run script
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Own image, container and port, so npc_maker runs next to Whimsy (El-Iguana/companion, where its
# code came from) without replacing it. Keep in step with frontend.json.
IMAGE="localhost/npc_maker:latest"
CONTAINER="npc_maker"
NETWORK="ai-net"
# Loopback only: the login (pytincture over plain HTTP) refuses anything else. Container and
# host use the same number because it is also the page's origin.
PORT="7865"

REBUILD=0
BUILD_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild|-r) REBUILD=1; shift ;;
    --build-only) BUILD_ONLY=1; REBUILD=1; shift ;;   # build the image, start nothing (stack frontend add|update)
    --port|-p)    PORT="$2"; shift 2 ;;
    --help|-h)
      echo "Usage: $0 [--rebuild] [--build-only] [--port PORT]"
      exit 0 ;;
    *) echo "Unknown flag: $1"; exit 1 ;;
  esac
done

# The cast lives in PostgreSQL (N1_PLAN.md D-7): the login `stack db add` wrote, mounted read-only
# where the app looks for it (services/db_settings.py). It names the database by its ai-net name.
DB_ENV="${AI_ECOSYSTEM:-$SCRIPT_DIR/..}/postgres/clients/npc_maker.env"
if [[ "$BUILD_ONLY" -eq 0 && ! -f "$DB_ENV" ]]; then
  echo "npc_maker needs its database login ($DB_ENV). Run:"
  echo "    stack install postgres && stack db add npc_maker --in jotunheim"
  exit 1
fi
if [[ "$BUILD_ONLY" -eq 0 ]] && ! podman network exists "$NETWORK"; then
  echo "The $NETWORK network is missing: start the AI Ecosystem stack first (the database is on it)."
  exit 1
fi

if [[ "$REBUILD" -eq 1 ]] || ! podman image exists "$IMAGE"; then
  echo "==> Building image $IMAGE …"
  # amd64 pinned HERE (the workstation's build), not in the Containerfile. The pin keeps a
  # wrongly-cached base from slipping in: a python:3.12-slim pulled as arm64 once had
  # Iguana's container running under emulation (2026-10-27).
  # Muninn (the shared package) from the sibling checkout when there is one, so a
  # change there is in the next rebuild; otherwise the Containerfile's pinned commit.
  MUNINN_CTX=()
  if [[ -f "$SCRIPT_DIR/../muninn/pyproject.toml" ]]; then
    echo "==> Muninn from the local checkout $(cd "$SCRIPT_DIR/../muninn" && pwd)"
    MUNINN_CTX=(--build-context "muninn-src=$SCRIPT_DIR/../muninn")
  fi
  if [[ -f "$SCRIPT_DIR/../bifrost/pyproject.toml" ]]; then
    echo "==> Bifrost from the local checkout $(cd "$SCRIPT_DIR/../bifrost" && pwd)"
    MUNINN_CTX+=(--build-context "bifrost-src=$SCRIPT_DIR/../bifrost")
  fi
  podman build --format docker --platform linux/amd64 "${MUNINN_CTX[@]}" \
    -t "$IMAGE" -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
fi

[[ "$BUILD_ONLY" -eq 1 ]] && { echo "==> Built $IMAGE"; exit 0; }

if podman container exists "$CONTAINER"; then
  echo "==> Removing existing container $CONTAINER …"
  podman rm -f "$CONTAINER"
fi

mkdir -p "$SCRIPT_DIR/data"

# The Halo's content hub (jp-parent docs/spec-content-hub.md): npc_maker is the one that writes to it.
# The hub anchors to the eco root — the checkout's parent — not to $HOME: the
# dashboard starts frontends from a context whose HOME is not the host user's.
ECO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
HUB_DIR="${HUB_DIR:-$ECO_DIR/hub}"
mkdir -p "$HUB_DIR"
[[ -n "${HUB_SOURCES:-}" ]] || HUB_SOURCES='[{"name": "Halo", "path": "/hub"}]'
echo "==> Content hub: $HUB_DIR"

NET_ARG="--network=$NETWORK"
KOBOLD_URL="http://koboldcpp:5001"
echo "==> Joining network: $NETWORK (backends reachable by container name)"

# Sign-in is jp-auth's (N2_PLAN.md D-1), reached on the same network by its container name.
JP_AUTH_URL="${JP_AUTH_URL:-http://jp-auth:8080}"
echo "==> Sign-in through jp-auth at $JP_AUTH_URL"

# Portraits are drawn by ComfyUI (N3_PLAN.md S-3), on the same network.
COMFYUI_URL="${COMFYUI_URL:-http://comfyui:8188}"
echo "==> Portraits through ComfyUI at $COMFYUI_URL"

# Timezone. The container clock is NOT wrong — it shares the host kernel, so the instant
# is identical. But the image ships no TZ and /etc/localtime -> Etc/UTC, so everything the
# app renders as local time came out in UTC: `created_at` on cards and
# log lines.
# Derived from the host rather than hardcoded, so it follows the machine; override by
# exporting TZ. tzdata is present in the image, so the zone name resolves.
TZ_VAL="${TZ:-$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo UTC)}"
echo "==> Timezone: $TZ_VAL"

echo "==> Starting $CONTAINER on port $PORT …"
podman run -d \
  --name "$CONTAINER" \
  --restart unless-stopped \
  $NET_ARG \
  -p "${PORT}:${PORT}" \
  -e "PANTHEON_PORT=${PORT}" \
  -e "KOBOLD_URL=${KOBOLD_URL}" \
  -e "TZ=${TZ_VAL}" \
  -v "$SCRIPT_DIR/data:/app/data:z" \
  -v "$HUB_DIR:/hub:z" \
  -e "HUB_SOURCES=$HUB_SOURCES" \
  -v "$DB_ENV:/run/npc_maker/npc_maker.env:ro,z" \
  -e "JP_AUTH_URL=$JP_AUTH_URL" \
  -e "COMFYUI_URL=$COMFYUI_URL" \
  "$IMAGE"

echo ""
echo "✓  npc_maker is running."
echo "   Open: http://127.0.0.1:${PORT}/   (other devices: http://$(hostname -s).local:${PORT}/)"
echo "   Logs: podman logs -f $CONTAINER"
echo "   Stop: podman stop $CONTAINER"
