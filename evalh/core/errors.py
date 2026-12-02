"""Failure classes (§4). The runner tags a run `infra` when it catches InfraError, else `agent`."""

from __future__ import annotations


class InfraError(Exception):
    """Shared infra outside the variant failed; the run is retried up to `infra_retries`."""
