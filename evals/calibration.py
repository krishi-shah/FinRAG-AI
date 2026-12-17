"""Calibrate the LLM judge against human labels before trusting its scores.

    python -m evals.calibration export --results evals/results/<run>/results.jsonl --out labels.csv
    (fill in human_correctness, 1 to 5, for 30 to 50 rows, without looking at the judge column)
    python -m evals.calibration score --labels labels.csv

Reports Cohen's kappa on pass/fail (score >= 4) and on the exact 1 to 5 score, plus raw agreement.
Rough guide: kappa above 0.6 is substantial agreement; below 0.4 means fix the rubric before relying on the judge.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

from evals.metrics import cohen_kappa


def export(results: Path, out: Path, n: int, seed: int) -> None:
    rows = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [r for r in rows if r.get("judge")]
    random.Random(seed).shuffle(rows)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "question", "answer", "human_correctness", "judge_correctness"])
        for r in rows[:n]:
            w.writerow([r["id"], r["question"], r["answer"], "", r["judge"]["correctness"]])
    print(f"wrote {min(n, len(rows))} rows to {out}; fill in human_correctness (1 to 5)")


def score(labels: Path) -> dict[str, float]:
    with labels.open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["human_correctness"].strip()]
    human = [int(r["human_correctness"]) for r in rows]
    judge = [int(r["judge_correctness"]) for r in rows]
    result = {
        "n": float(len(rows)),
        "kappa_pass_fail": cohen_kappa([h >= 4 for h in human], [j >= 4 for j in judge]),
        "kappa_exact": cohen_kappa(human, judge),
        "agreement_within_one": sum(1 for h, j in zip(human, judge, strict=True) if abs(h - j) <= 1)
        / len(rows),
    }
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--results", required=True)
    e.add_argument("--out", default="labels.csv")
    e.add_argument("-n", type=int, default=40)
    e.add_argument("--seed", type=int, default=7)
    s = sub.add_parser("score")
    s.add_argument("--labels", required=True)
    args = p.parse_args()
    if args.cmd == "export":
        export(Path(args.results), Path(args.out), args.n, args.seed)
    else:
        print(json.dumps(score(Path(args.labels)), indent=2))


if __name__ == "__main__":
    main()
