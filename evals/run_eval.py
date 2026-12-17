"""Run the agent over eval datasets, score every answer, write a report, and gate on thresholds.

    finrag-eval --suite smoke                      # CI gate: small set, judge on, RAGAS off
    finrag-eval --suite full --ragas               # nightly: every dataset, every metric
    finrag-eval --suite full --tag dense_only --set search_mode=dense     # an ablation

Each run writes evals/results/<timestamp>_<tag>/{results.jsonl, summary.json, report.md}. With Langfuse
configured, every answer's trace is tagged "eval" and gets the deterministic, judge and RAGAS scores.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from evals.metrics import numeric_recall, refusal_correct, summarize
from finrag.config import Settings, get_settings
from finrag.observability import tracing

log = logging.getLogger("finrag.eval")

DATASETS = Path(__file__).parent / "datasets"
SUITES = {
    "smoke": ["smoke.jsonl"],
    "full": [
        "smoke.jsonl",
        "golden.jsonl",
        "unanswerable.jsonl",
        "xbrl_generated.jsonl",
        "financebench.jsonl",
    ],
}


def load_items(files: list[str], limit: int | None, include_unreviewed: bool) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for name in files:
        path = DATASETS / name
        if not path.exists():
            log.info("skipping %s (not built yet)", name)
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                item = json.loads(line)
                if item.get("needs_review") and not include_unreviewed:
                    continue
                items.append(item)
    return items[:limit] if limit else items


def _settings_with_overrides(overrides: list[str]) -> Settings:
    base = get_settings().model_dump()
    for kv in overrides:
        key, _, value = kv.partition("=")
        current = base.get(key)
        if isinstance(current, list):
            base[key] = [v for v in value.split(",") if v]
        elif isinstance(current, bool):
            base[key] = value.lower() in ("1", "true", "yes")
        elif isinstance(current, int):
            base[key] = int(value)
        else:
            base[key] = value
    return Settings(**base)


def evaluate_item(agent, item: dict[str, Any], judge_llm, ragas_suite) -> dict[str, Any]:
    from evals.judge import judge

    row: dict[str, Any] = {k: item[k] for k in ("id", "question", "category", "answerable")}
    try:
        payload = agent.ask(item["question"], tags=["eval", item["category"]])
    except Exception as e:
        log.exception("agent failed on %s", item["id"])
        return {**row, "error": f"{type(e).__name__}: {e}"}

    row.update(
        answer=payload.answer,
        verified=payload.verified,
        verification_errors=payload.verification_errors,
        insufficient_evidence=payload.insufficient_evidence,
        n_citations=len(payload.citations),
        tool_calls=payload.tool_calls,
        latency_ms=payload.latency_ms,
        cost_usd=payload.cost_usd,
        trace_id=payload.trace_id,
        numeric_recall=numeric_recall(payload.answer, item.get("expected_numbers", [])),
        refusal_correct=refusal_correct(item["answerable"], payload.insufficient_evidence),
    )

    if judge_llm is not None:
        try:
            scores = judge(
                judge_llm,
                question=item["question"],
                reference=item["reference"],
                answerable=item["answerable"],
                answer=payload.answer,
                citations=[c.model_dump() for c in payload.citations],
                calculations=[c.model_dump() for c in payload.calculations],
            )
            row["judge"] = scores.model_dump()
        except Exception as e:
            log.warning("judge failed on %s: %s", item["id"], e)

    if ragas_suite is not None and item["answerable"]:
        contexts = (
            payload.retrieved_contexts
            + [c.snippet for c in payload.citations if c.kind == "fact"]
            + [f"{c.expression} = {c.result}" for c in payload.calculations]
        )
        row["ragas"] = ragas_suite.score(
            question=item["question"], answer=payload.answer, contexts=contexts, reference=item["reference"]
        )

    if payload.trace_id:
        for name in ("numeric_recall",):
            if row.get(name) is not None:
                tracing.score(payload.trace_id, f"eval.{name}", float(row[name]))
        tracing.score(payload.trace_id, "eval.verified", 1.0 if payload.verified else 0.0)
        tracing.score(payload.trace_id, "eval.refusal_correct", 1.0 if row["refusal_correct"] else 0.0)
        for k, v in (row.get("judge") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                tracing.score(payload.trace_id, f"judge.{k}", float(v), row["judge"].get("reasons"))
        for k, v in (row.get("ragas") or {}).items():
            if v is not None:
                tracing.score(payload.trace_id, f"ragas.{k}", float(v))
    return row


def check_thresholds(summary: dict[str, Any], suite: str, path: Path) -> list[str]:
    config = yaml.safe_load(path.read_text(encoding="utf-8")).get(suite, {})
    failures = []
    for metric, rule in config.items():
        value = summary.get(metric)
        if value is None:
            continue
        if "min" in rule and value < rule["min"]:
            failures.append(f"{metric} = {value:.3f} is below {rule['min']}")
        if "max" in rule and value > rule["max"]:
            failures.append(f"{metric} = {value:.3f} is above {rule['max']}")
    return failures


def write_report(
    out_dir: Path, tag: str, settings: Settings, summary: dict[str, Any], rows, failures
) -> None:
    def fmt(v):
        return "n/a" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))

    lines = [
        f"# Eval report: {tag}",
        "",
        f"Agent model `{settings.agent_model}`, judge `{settings.judge_model}`, search `{settings.search_mode}`, "
        f"disabled tools `{settings.disabled_tools or 'none'}`.",
        "",
        "## Headline",
        "",
    ]
    for k, v in summary.items():
        if k != "by_category":
            lines.append(f"* {k}: {fmt(v)}")
    lines += ["", "## By category", ""]
    for cat, vals in summary["by_category"].items():
        lines.append(f"* {cat}: " + ", ".join(f"{k} {fmt(v)}" for k, v in vals.items()))
    lines += ["", "## Threshold check", ""]
    lines += [f"* FAIL: {f}" for f in failures] or ["* all thresholds met"]
    worst = sorted((r for r in rows if r.get("judge")), key=lambda r: r["judge"]["correctness"])[:5]
    if worst:
        lines += ["", "## Lowest judged answers", ""]
        for r in worst:
            lines.append(f"* `{r['id']}` correctness {r['judge']['correctness']}: {r['judge']['reasons']}")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="finrag-eval")
    p.add_argument("--suite", choices=sorted(SUITES), default="smoke")
    p.add_argument("--datasets", nargs="*", help="dataset files under evals/datasets (overrides --suite)")
    p.add_argument("--limit", type=int)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--ragas", action="store_true", help="also compute RAGAS metrics (more judge calls)")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--include-unreviewed", action="store_true", help="include items flagged needs_review")
    p.add_argument("--tag", default="baseline")
    p.add_argument("--set", dest="overrides", action="append", default=[], help="settings override key=value")
    p.add_argument("--thresholds", default=str(Path(__file__).parent / "thresholds.yaml"))
    p.add_argument("--out", default=str(Path(__file__).parent / "results"))
    args = p.parse_args(argv)

    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    from finrag.agent.service import build_default_agent
    from finrag.llm import build_llm

    settings = _settings_with_overrides(args.overrides)
    agent = build_default_agent(settings)
    judge_llm = None if args.no_judge else build_llm(settings)
    ragas_suite = None
    if args.ragas:
        from evals.ragas_suite import RagasSuite

        ragas_suite = RagasSuite(build_llm(settings))

    items = load_items(args.datasets or SUITES[args.suite], args.limit, args.include_unreviewed)
    if not items:
        log.error("no eval items found")
        return 2
    log.info("evaluating %d items (%s)", len(items), args.tag)

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        rows = list(pool.map(lambda it: evaluate_item(agent, it, judge_llm, ragas_suite), items))
    tracing.flush()

    summary = summarize(rows)
    failures = check_thresholds(summary, args.suite, Path(args.thresholds))
    out_dir = Path(args.out) / f"{time.strftime('%Y%m%d-%H%M%S')}_{args.tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.jsonl").write_text(
        "".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8"
    )
    (out_dir / "summary.json").write_text(
        json.dumps(
            {
                "tag": args.tag,
                "settings": settings.model_dump(exclude={"langfuse_secret_key"}),
                "summary": summary,
                "failures": failures,
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    write_report(out_dir, args.tag, settings, summary, rows, failures)
    print((out_dir / "report.md").read_text(encoding="utf-8"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
