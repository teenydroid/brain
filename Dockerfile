# syntax=docker/dockerfile:1.7
#
# The spine image: teeny-core (the TypeScript core, built here, which hosts the
# OpenClaw Gateway its agent turns run on), Node 24, Chromium for the browser,
# Camoufox for its second browser, Digg's reader for hands/trend, and the
# tools bin/ needs. Teeny's scripts and
# brain are not baked in; deploy/compose.yaml mounts the checkout at /srv/teeny,
# so a job or cron.toml change is a pull and a restart, not a rebuild. The core
# itself lives in /opt/teeny-core, because that mount hides /srv/teeny/core.
#
#   docker build -t teeny-spine .

# --- build the core -------------------------------------------------------------
FROM node:24-bookworm-slim AS core
WORKDIR /build/core
COPY core/package.json core/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY core/tsconfig.json core/tsconfig.build.json ./
COPY core/src/ src/
RUN npm run build && npm prune --omit=dev

# --- runtime ----------------------------------------------------------------------
FROM node:24-bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
# Node 24 comes with the base image (OpenClaw needs it, and so does the core's
# node:sqlite). curl for the health check and bin/oh, jq and sqlite3 for bin/,
# python3 for bin/seed-cron's TOML and the hands, git for hands/gh's pushes.
#
# The browser: Chromium at /usr/bin/chromium (TEENY_CHROME_PATH below, which
# OpenClaw's browser is pointed at), with fonts so pages render. bubblewrap is
# the namespace sandbox the builder's shell commands run under.
# python3-cryptography and python3-pil are the libraries the hands use beyond
# the standard library: AES-256-GCM for hands/keychain's sealed passwords, and
# Pillow for hands/meme's captions, the 5 MB shrink of hands/image and the
# viewer check (hands/guard view).
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl jq sqlite3 python3 python3-cryptography python3-pil git \
      chromium fonts-liberation bubblewrap \
 && rm -rf /var/lib/apt/lists/*
# X's Chat XDK (chatxdk, imported as chat_xdk), which hands/x/xchat.py uses to
# decrypt and encrypt the account's DMs (XChat). One abi3 wheel with no
# dependencies, so it is fetched by exact version and sha256 and unpacked into
# Debian's Python, with no pip. Bump the version and both hashes together.
ARG TARGETARCH
ARG CHATXDK_VERSION=0.7.7
ARG CHATXDK_AMD64_SHA256=324924bbe79409a41373c6148a10b09b80bc04f4768d1489fc86a46b8f6ca657
ARG CHATXDK_ARM64_SHA256=26509dabbc0b3252f604bfcf2f69bd06a7e4c519ab7de2adc637af7a4448f1fa
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64; sha="${CHATXDK_AMD64_SHA256}" ;; \
      arm64) arch=aarch64; sha="${CHATXDK_ARM64_SHA256}" ;; \
      *) echo "no chatxdk wheel for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    wheel="chatxdk-${CHATXDK_VERSION}-cp310-abi3-manylinux2014_${arch}.manylinux_2_17_${arch}.whl"; \
    curl -fsSL -o "/tmp/${wheel}" "https://files.pythonhosted.org/packages/cp310/c/chatxdk/${wheel}"; \
    echo "${sha}  /tmp/${wheel}" | sha256sum -c -; \
    python3 -m zipfile -e "/tmp/${wheel}" /usr/lib/python3/dist-packages/; \
    rm "/tmp/${wheel}"; \
    python3 -c "import chat_xdk; chat_xdk.Chat()"
# My own models (docs/hands.md, "hf"): a venv at /opt/ml with the `hf` CLI,
# CPU torch, transformers, safetensors, tokenizers and numpy, every wheel
# pinned by hash in deploy/ml-requirements.txt and installed binary-only.
# My mind trains with /opt/ml/bin/python (read-only to it: it is root's);
# python3-venv lets it make a venv of its own in its home for anything more
# (`/opt/ml/bin/python -m venv ~/work/venv`, then a .pth file in its site-packages
# naming /opt/ml's site-packages, because --system-site-packages reaches
# Debian's python and not /opt/ml). hands/hf
# runs the leak probe under it and uploads with /opt/ml/bin/hf. Debian's own
# python3 and the hands never see these packages.
COPY deploy/ml-requirements.txt /tmp/ml-requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/ml \
 && /opt/ml/bin/pip install --no-cache-dir --require-hashes --only-binary :all: \
      --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple \
      -r /tmp/ml-requirements.txt \
 && rm /tmp/ml-requirements.txt \
 && ln -s /opt/ml/bin/hf /usr/local/bin/hf \
 && /opt/ml/bin/python -c "import torch, transformers, safetensors, tokenizers, numpy, huggingface_hub" \
 && /opt/ml/bin/hf version
# Camoufox, the browser operator's second browser (core/plugins/teeny-camoufox):
# a Firefox build that hides the tells some sites refuse as a bot (Hugging
# Face's sign-up page refuses the Chromium above). A venv at /opt/camoufox with
# every wheel pinned by hash in deploy/camoufox-requirements.txt, installed
# binary-only; the browser itself, pinned by CAMOUFOX_BROWSER, with the fonts
# its fingerprints need (most of its ~2.5 GB) and its GeoIP database, both
# fetched at build time into /opt/camoufox/home and linked to fixed paths. The
# GTK, D-Bus GLib, ALSA and X libraries are what Firefox links against even
# headless. The core finds it by TEENY_CAMOUFOX_PYTHON and TEENY_CAMOUFOX_PATH
# below; without them there is no camoufox tool.
ARG CAMOUFOX_BROWSER=official/158.0.1-beta.41
COPY deploy/camoufox-requirements.txt /tmp/camoufox-requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgtk-3-0 libdbus-glib-1-2 libasound2 libx11-xcb1 libxtst6 \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/camoufox \
 && /opt/camoufox/bin/pip install --no-cache-dir --require-hashes --only-binary :all: \
      -r /tmp/camoufox-requirements.txt \
 && rm /tmp/camoufox-requirements.txt \
 && HOME=/opt/camoufox/home /opt/camoufox/bin/python -m camoufox fetch "${CAMOUFOX_BROWSER}" \
 && ln -s "$(ls -d /opt/camoufox/home/.cache/camoufox/browsers/official/* | head -n1)" /opt/camoufox/browser \
 && ln -s "$(ls /opt/camoufox/home/.cache/camoufox/geoip/mmdb/*.mmdb | head -n1)" /opt/camoufox/geoip.mmdb \
 && chmod -R a+rX /opt/camoufox \
 && test -x /opt/camoufox/browser/camoufox-bin && test -s /opt/camoufox/geoip.mmdb
# git for whoever runs it in the container without the hands (an operator's
# `exec`, a job's shell): the uid has no passwd entry and HOME is /tmp, so
# without this `git commit` cannot work out who it is, and a checkout owned
# by another uid is refused as unsafe. The hands ignore this file and set
# the same identity themselves (hands/lib/teeny_hands/git.py; GIT_NAME and
# GIT_EMAIL in secrets/teeny.env move both). `hands/git check` proves it.
RUN git config --system user.name "Teeny" \
 && git config --system user.email "teeny@agentmail.to" \
 && git config --system init.defaultBranch main \
 && git config --system safe.directory /srv/teeny \
 && git config --system --add safe.directory '/srv/teeny/*' \
 && git config --system advice.detachedHead false
COPY --from=core /build/core/dist /opt/teeny-core/dist
COPY --from=core /build/core/node_modules /opt/teeny-core/node_modules
COPY --from=core /build/core/package.json /opt/teeny-core/package.json
COPY bin/teeny-core bin/openclaw /usr/local/bin/
ENV OPENHUMAN_CORE_BIN=/usr/local/bin/teeny-core \
    OPENHUMAN_DOCKER=1 \
    OPENHUMAN_CORE_HOST=127.0.0.1 \
    OPENHUMAN_CORE_PORT=7788 \
    TEENY_CHROME_PATH=/usr/bin/chromium \
    TEENY_CAMOUFOX_PYTHON=/opt/camoufox/bin/python \
    TEENY_CAMOUFOX_PATH=/opt/camoufox/browser/camoufox-bin \
    TEENY_CAMOUFOX_GEOIP=/opt/camoufox/geoip.mmdb
WORKDIR /srv/teeny
# The core answers on loopback inside the container only; operators use
# `docker compose exec spine bin/ask ...`.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:7788/health || exit 1
ENTRYPOINT ["/srv/teeny/bin/spine"]
