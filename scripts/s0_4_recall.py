"""S0-4: offline recall bench (S3-4 prep): recall@5/@20, tokens-to-first-gold, F0 ceiling.

Runs the F selector's recall against gold symbols over a frozen CodeGraph DB, plus
the F0 pool-ceiling approximation (ADDONS §5.5). Offline only: no network, no live
API. Never fits parameters; study numbers and `test_core` tasks are out of scope.

Task sources:
  --tasks-json FILE   [{"task_id", "problem" or "query", "gold_symbols": [...]}, ...]
  --from-census       derive from s0_3_census records (HuggingFace cache, offline),
                      filtered with --repo / --base-prefix, ordered by task id.
                      Restricted to dev150 membership by default (S3-4 contract:
                      dev150 only, never fit on test-pool tasks); --all-tasks opts
                      out and must be labelled diagnostic.

Query sets: "issue" (task problem text) and "agent" (logged explore queries from
--agent-logs JSONL lines {"task_id", "query"}; format provisional until S2-7).

Rankers: `f` (the selector) plus the `bm25` and `lexical` baseline rows, unless
--no-baselines is given. `--source-root` (default: inferred from --index) supplies the
checkout used for L1 sizes when the side DB is absent.

Examples:
    uv run python scripts/s0_4_recall.py --index $EVALH_CACHE/trees/.../codegraph.db \\
        --from-census --repo django/django --limit 20 --label DIAGNOSTIC-machinery-smoke
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from s0_3_census import load_tasks, split_feasibility, tag  # noqa: E402

from evalh.plugins.indexes.common import codegraph_db as cg  # noqa: E402
from evalh.plugins.indexes.recall.bench import (  # noqa: E402
    RANKERS,
    TOP,
    Bench,
    RecallRow,
    load_index,
)
from evalh.plugins.indexes.recall.queries import issue_query  # noqa: E402


def load_task_json(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit(f"--tasks-json must be a JSON list: {path}")
    return data


def json_objects(path: Path) -> Iterator[dict[str, Any]]:
    """Yield the JSON objects of a JSONL file, skipping blank and unparseable lines."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def dev_task_ids(tasks: list[Any]) -> set[str]:
    """dev150 membership (seed 246), re-derived because census.json keeps counts only."""
    for task in tasks:
        tag(task)
    pool = [task for task in tasks if not task.tags.get("post_cutoff")]
    return {task.id for task in pool} - set(split_feasibility(tasks)["test_ids"])


def tasks_from_census(
    repo: str, base_prefix: str | None, limit: int, *, dev150_only: bool = True
) -> list[dict[str, Any]]:
    """Deterministically pick census tasks for `repo`, preferring a matching commit."""
    tasks, _stats = load_tasks()
    allowed = dev_task_ids(tasks) if dev150_only else None
    picked = sorted(
        (t for t in tasks if t.repo == repo.casefold() and (allowed is None or t.id in allowed)),
        key=lambda t: t.id,
    )
    if base_prefix:
        matched = [t for t in picked if t.base_commit.startswith(base_prefix)]
        if matched:
            picked = matched
    rows = [
        {"task_id": t.id, "query": issue_query(t.problem), "gold_symbols": list(t.gold_symbols)}
        for t in picked
    ]
    return rows[:limit] if limit else rows


def infer_source_root(index: Path) -> Path | None:
    """The checkout a CodeGraph DB came from: `<tree>/.codegraph/codegraph.db` → `<tree>`."""
    if index.parent.name == ".codegraph":
        return index.parent.parent
    return None


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile over an ascending list of per-task milliseconds."""
    if not values:
        return None
    index_of = min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))
    return round(values[index_of], 3)


def warm(bench: Bench, rankers: Sequence[str]) -> None:
    """Build the once-per-index structures before timing (per-query cost, not index build)."""
    if "f" in rankers:
        _ = bench.pi_g
    if "bm25" in rankers:
        bench.index.bm25()


def summarise(
    args: argparse.Namespace,
    bench: Bench,
    rows: list[dict[str, Any]],
    skipped: int,
    rankers: Sequence[str],
) -> dict[str, Any]:
    groups: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in rows:
        by_ranker = groups.setdefault(str(row["query_set"]), {})
        by_ranker.setdefault(str(row["ranker"]), []).append(row)

    def block(rs: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rs)
        gold = sum(int(r["gold"]) for r in rs)
        hits = sum(int(r["recall_hits"]) for r in rs)
        hits_5 = sum(int(r["recall_hits_5"]) for r in rs)
        with_gold = sum(1 for r in rs if r["f0_hits"])
        sized = [int(r["ttfg_chars"]) for r in rs if r["ttfg_chars"] is not None]
        times = sorted(float(r["elapsed_ms"]) for r in rs)
        return {
            "n_tasks": n,
            "gold_symbols": gold,
            "recall_hits": hits,
            "macro_recall_at_5": (sum(float(r["recall_at_5"]) for r in rs) / n) if n else 0.0,
            "micro_recall_at_5": (hits_5 / gold) if gold else 0.0,
            "macro_recall_at_20": (sum(float(r["recall_at_20"]) for r in rs) / n) if n else 0.0,
            "micro_recall_at_20": (hits / gold) if gold else 0.0,
            "ttfg_tasks": len(sized),
            "mean_ttfg_chars": (sum(sized) / len(sized)) if sized else None,
            "f0_tasks_with_any_gold": with_gold,
            "f0_any_hit_rate": (with_gold / n) if n else 0.0,
            "mean_f0_pool_size": (sum(int(r["f0_pool_size"]) for r in rs) / n) if n else 0.0,
            "p50_ms": percentile(times, 0.50),
            "p95_ms": percentile(times, 0.95),
        }

    return {
        "label": args.label,
        "index": str(args.index),
        "index_sha256": cg.sha256(args.index),
        "side": str(args.side) if args.side else None,
        "source_root": str(bench.index.source_root) if bench.index.source_root else None,
        "l1_source": (
            "side" if bench.index.l1_chars else ("checkout" if bench.index.source_root else None)
        ),
        "task_source": {
            "from_census": bool(args.from_census),
            "repo": args.repo,
            "dev150_only": bool(args.from_census and not args.all_tasks),
            "n_selected": len({str(r["task_id"]) for r in rows}),
        },
        "rankers": list(rankers),
        "tau": dict(bench.tau),
        "rho": bench.rho,
        "beta": bench.beta,
        "alpha": bench.alpha,
        "top": TOP,
        "skipped_agent_lines": skipped,
        "query_sets": {
            name: {
                "n_tasks": len({str(r["task_id"]) for rs in by_ranker.values() for r in rs}),
                "rankers": {ranker: block(rs) for ranker, rs in sorted(by_ranker.items())},
            }
            for name, by_ranker in sorted(groups.items())
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--index", type=Path, required=True, help="CodeGraph codegraph.db")
    parser.add_argument("--side", type=Path, default=None, help="F side DB (symbols table)")
    parser.add_argument(
        "--source-root",
        type=Path,
        default=None,
        help="checkout for L1 sizes (default: inferred from --index)",
    )
    parser.add_argument(
        "--no-baselines",
        action="store_true",
        help="measure only F, not the bm25 / lexical baseline rows",
    )
    parser.add_argument("--tasks-json", type=Path, default=None)
    parser.add_argument("--from-census", action="store_true")
    parser.add_argument("--repo", default=None, help="census repo, e.g. django/django")
    parser.add_argument("--base-prefix", default=None, help="prefer tasks at this commit")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--all-tasks",
        action="store_true",
        help="include test-pool tasks (diagnostic only; never fit parameters on these)",
    )
    parser.add_argument("--agent-logs", type=Path, nargs="*", default=[])
    parser.add_argument("--label", default="", help="provenance label recorded on every row")
    parser.add_argument("--out", type=Path, default=Path("runs/s0-4/recall.jsonl"))
    parser.add_argument("--summary", type=Path, default=Path("runs/s0-4/recall_summary.json"))
    args = parser.parse_args(argv)

    if args.tasks_json:
        rows = load_task_json(args.tasks_json)
    elif args.from_census:
        if not args.repo:
            parser.error("--from-census needs --repo")
        rows = tasks_from_census(
            args.repo, args.base_prefix, args.limit, dev150_only=not args.all_tasks
        )
    else:
        parser.error("pass --tasks-json or --from-census")
    if not rows:
        hint = ""
        if args.from_census and not args.all_tasks:
            hint = f" (dev150 has no `{args.repo}` tasks; --all-tasks is a diagnostic-only opt-out)"
        raise SystemExit(f"no tasks selected; nothing to measure{hint}")

    gold_by_id = {r["task_id"]: list(r.get("gold_symbols", [])) for r in rows}
    bench = Bench(
        load_index(args.index, args.side, args.source_root or infer_source_root(args.index))
    )
    rankers: tuple[str, ...] = ("f",) if args.no_baselines else RANKERS
    warm(bench, rankers)
    out: list[dict[str, Any]] = []

    def record(row: RecallRow) -> None:
        out.append({"label": args.label, **row.__dict__})

    for task in rows:
        query = task.get("query") or issue_query(task.get("problem", ""))
        for ranker in rankers:
            record(
                bench.run_task(
                    task["task_id"], gold_by_id[task["task_id"]], query, "issue", ranker=ranker
                )
            )

    skipped = 0
    for log in args.agent_logs:
        for rec in json_objects(log):
            task_id = rec.get("task_id")
            query_val = rec.get("query")
            if task_id not in gold_by_id or not isinstance(query_val, str) or not query_val:
                skipped += 1
                continue
            for ranker in rankers:
                record(
                    bench.run_task(
                        task_id,
                        gold_by_id[task_id],
                        " ".join(query_val.split()),
                        "agent",
                        ranker=ranker,
                    )
                )

    summary = summarise(args, bench, out, skipped, rankers)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(r) + "\n" for r in out), encoding="utf-8")
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
