# The scan's agent (security-harness/compose.scan.yml, service agent): Claude Code run headless, Python for the agent's
# own requests and the reproduction scripts, paho-mqtt for the broker. Built from security-harness/ (the build context).
# Every base image is pinned by digest (the same ones as docker/testrunner.Dockerfile), the Python package by hash, the
# Claude Code release by version. Nothing here is part of a farm's server.
FROM node:22-bookworm-slim@sha256:e9f565d32859f0cbfb52125eafe8be39390f24dac302dc3cdf566e8ba3ab21ee AS node

FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
# Node for Claude Code, copied from its official image (no package manager run, no other source)
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && node --version && npm --version
# The Claude Code release the scan was written for; a new one is a change of this line (read its release notes first:
# the flags run-area.sh passes, the tools it names and the stream-json result it reads are this release's).
ARG CLAUDE_CODE_VERSION=2.1.358
RUN npm install -g --no-fund --no-audit "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force \
 && claude --version
COPY agent/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt && rm /tmp/requirements.txt
RUN useradd --uid 10003 --user-group --home-dir /home/scan --shell /bin/bash scan \
 && mkdir -p /harness /work /src /scan
COPY agent/farmscan.py /harness/lib/farmscan.py
COPY agent/run-area.sh agent/run-repros.sh /harness/
COPY report.py finding.schema.json /harness/
ENV PYTHONPATH=/harness/lib PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/home/scan
USER scan
WORKDIR /work
ENTRYPOINT ["/bin/bash"]
