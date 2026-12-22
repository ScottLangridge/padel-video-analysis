# syntax=docker/dockerfile:1
# Padel Video Coach: one image for the web app and the pipeline (meta/ENVIRONMENT.md "Docker").
# The code is NOT copied in: compose.yaml bind-mounts the repo (with data/, work/, assets/) at its host path.
# Base ubuntu:24.04 = the host's OS, so ffmpeg (6.1.1) and python (3.12.3) match the host exactly.
FROM node:24.14.1-bookworm-slim AS node
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM ubuntu:24.04
ARG UID=1000 GID=1000 USER=scott
# The host's locale and time zone: local timestamps (astra.py, ASTRA_USAGE) and sort order stay as on the host
ARG LANG=en_GB.UTF-8 TZ=Europe/London
ENV DEBIAN_FRONTEND=noninteractive LANG=$LANG TZ=$TZ
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3.12 ffmpeg git ca-certificates locales tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && sed -i "s/^# *$LANG/$LANG/" /etc/locale.gen && locale-gen

# Node 24 (app server, node tests) and npm (only to install codex below)
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

# Python env OUTSIDE the repo; compose.yaml sets PYTHON=/opt/venv/bin/python (scripts/lib/python.sh, run.py PY),
# and it is first on PATH (python3, ruff).
COPY --from=uv /uv /usr/local/bin/uv
COPY requirements.txt requirements-dev.txt uv.toml /tmp/req/
RUN cd /tmp/req && uv venv --python /usr/bin/python3.12 /opt/venv \
 && VIRTUAL_ENV=/opt/venv uv pip install --no-cache -r requirements.txt -r requirements-dev.txt \
 && rm -rf /tmp/req
ENV PATH=/opt/venv/bin:$PATH VIRTUAL_ENV=/opt/venv

# codex CLI: the version pipeline/astra.py and meta/ASTRA.md were tested with
RUN npm install -g @openai/codex@0.178.0 && npm cache clean --force

# claude CLI (Claude Code), pinned: pipeline/claude_cli.py runs it headless for the AI calibration first pass
# (pipeline/calib_ai.py). Login: compose.yaml mounts the host's ~/.claude read-only and claude_cli.py seeds the
# credential into CLAUDE_CONFIG_DIR before each call. No self-update inside a container.
RUN npm install -g @anthropic-ai/claude-code@2.1.353 && npm cache clean --force
ENV DISABLE_AUTOUPDATER=1

# Run as the host user so files in data/ and work/ stay owned by it (ubuntu:24.04 ships uid 1000 as "ubuntu")
RUN userdel -r ubuntu 2>/dev/null; groupadd -g $GID $USER && useradd -u $UID -g $GID -m -d /home/$USER -s /bin/bash $USER
USER $UID:$GID
ENV HOME=/home/$USER
