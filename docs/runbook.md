# Runbook

How to set up and check the harness by hand. Commands run from the repo root.

## Images (S1-5)

Build CodeGraph first; the runner image is built on top of it. Both for arm64 (macOS) and amd64
(Linux/WSL2). One tag holding both arches needs Docker's containerd image store
(Docker Desktop: Settings → General → "Use containerd for pulling and storing images").

```bash
docker build --platform linux/arm64,linux/amd64 -t evalh/codegraph:f72c9d2 docker/codegraph
docker build --platform linux/arm64,linux/amd64 -f docker/runner/Dockerfile -t evalh/runner:s1-6 .
```

Without the containerd store, drop `--platform` to build for your own machine only.

Check (both arches; output: Python 3.12.14, ripgrep 13.0.0, 1.6.2, aarch64/x86_64):

```bash
for p in linux/arm64 linux/amd64; do
  docker run --rm --network none --platform $p evalh/runner:s1-6 \
    sh -c 'python3.12 --version; rg --version | head -1; codegraph --version; uname -m'
done
```

CodeGraph runs only in these containers (needs Node >=22.13 <25; local Node may differ).

## Cache layout

`$EVALH_CACHE` (default `~/evalh-cache`), outside the repo:

| Path | What | Made by |
|------|------|---------|
| `repos/<owner>__<name>.git` | bare blobless clone, full history | `repos.ensure_clone` |
| `trees/<owner>__<name>-<sha10>/` | checkout of one commit, no `.git`, empty `.codegraph/` | `repos.ensure_tree` |
| `spikes/` | Sprint 0 spike data; never used by runs | by hand |

Trees are shared read-only across runs. The empty `.codegraph/` is the mountpoint for the
index tmpfs (Docker can't create it inside a `:ro` mount). Delete a tree or clone to rebuild it.

## Tool containers

`evalh/infra/sandbox/docker_env.py` builds the `docker run` command: `--network none`, tree at
`/repo:ro`, tmpfs at `/repo/.codegraph` and `/tmp`, index DB bind-mounted `:ro`, named
`evalh-<run_id>`, always `docker rm -f` on exit.

Leftover containers after a crash:

```bash
docker ps -a --filter name=evalh-          # list
docker rm -f $(docker ps -aq --filter name=evalh-)   # remove
```

## Checks

```bash
just check         # lint + types + unit tests; no Docker, no API. Same as CI.
just test-docker   # real-container acceptance (needs evalh/runner:s1-6): no network,
                   # /repo read-only, no .git, index DB unchanged after an MCP session,
                   # no container left after an error. ~2 s.
just smoke         # live Mistral call, a few cents. Needs MISTRAL_API_KEY in .env.
```

`just test-docker` and `just smoke` are run by hand, never in CI.
