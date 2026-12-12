# Tool-container runner (D10): one image for F0, A-E and F. CodeGraph layer is upstream, untouched.
# Bookworm ships Python 3.11, so 3.12 comes from a pinned uv-managed CPython (same as local dev).
# S1-6 adds the evalh tool server (stdlib + mcp only), pinned from uv.lock via requirements.txt:
#   uv export --frozen --no-hashes --no-dev --no-emit-project -o all.txt
#   echo mcp | uv pip compile - -c all.txt --python-version 3.12 --python-platform linux \
#       --no-header --no-annotate -o docker/runner/requirements.txt
# Build from the repo root (needs evalh/codegraph:f72c9d2 built first):
#   docker build --platform linux/arm64,linux/amd64 -f docker/runner/Dockerfile -t evalh/runner:s1-6 .
FROM ghcr.io/astral-sh/uv:0.12.5 AS uv

FROM evalh/codegraph:f72c9d2

ARG PYTHON_VERSION=3.12.14

RUN apt-get update \
 && apt-get install -y --no-install-recommends ripgrep \
 && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install "$PYTHON_VERSION" \
 && ln -s "$(uv python find "$PYTHON_VERSION")" /usr/local/bin/python3.12

COPY docker/runner/requirements.txt /opt/evalh/requirements.txt
RUN uv venv --python "$PYTHON_VERSION" /opt/evalh/venv \
 && uv pip install --python /opt/evalh/venv/bin/python --no-deps -r /opt/evalh/requirements.txt
COPY evalh /opt/evalh/src/evalh
ENV PYTHONPATH=/opt/evalh/src

# Each server is launched by explicit argv (docker_env.py); no default entrypoint.
ENTRYPOINT []
CMD []
WORKDIR /repo
