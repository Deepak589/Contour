set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

default: check

lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy

test:
    uv run pytest -q

test-docker:
    uv run pytest -q -m docker

# Live LLM call (a few cents). By hand only, never CI.
smoke *args:
    uv run --env-file .env python scripts/llm_smoke.py {{args}}

fmt:
    uv run ruff format .
    uv run ruff check --fix .

check: lint test
