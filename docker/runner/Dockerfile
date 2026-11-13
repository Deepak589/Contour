# Tool-container runner (D10): one image for F0, A-E and F. CodeGraph layer is upstream, untouched.
# Bookworm ships Python 3.11, so 3.12 comes from a pinned uv-managed CPython (same as local dev).
# evalh code and A-E/F server deps are added in S1-6 when those servers exist.
# Build:  docker build -t evalh/runner:s1-5 docker/runner
#         (needs evalh/codegraph:f72c9d2 built first; amd64: add --platform linux/amd64)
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

# Each server is launched by explicit argv (docker_env.py); no default entrypoint.
ENTRYPOINT []
CMD []
WORKDIR /repo
