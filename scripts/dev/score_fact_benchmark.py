#!/usr/bin/env python3
"""Score one system's answers against a fact-benchmark question set."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant_brain.core.fact_benchmark import load_answers, load_questions, score

METRIC_ORDER = (
    "arithmetic_correctness",
    "compatible_fact_precision",
    "required_evidence_recall",
    "correct_refusal",
    "over_refusal_rate",
    "answerable_abstention_rate",
    "useful_answer_coverage",
    "unsupported_numeric_conclusions",
    "supported_claim_rate",
)


def _ratio_text(metric: dict) -> str:
    if metric["denominator"] == 0:
        return "n/a (empty denominator)"
    return f"{metric['numerator']}/{metric['denominator']}"


def _print_table(result: dict, system: str | None) -> None:
    if result["synthetic"]:
        print("SYNTHETIC FIXTURE: these numbers are not a result.")
    print(f"metric_version {result['metric_version']}  system {system or 'unnamed'}")
    for split, block in result["splits"].items():
        unanswered = block["unanswered"]
        print()
        print(
            f"== {split}: {block['questions']} questions "
            f"({block['answerable']} answerable, {block['must_refuse']} must_refuse); "
            f"unanswered: {unanswered['missing']} missing, {unanswered['error']} error; "
            f"unassessed claims: {block['claims_unassessed']}; "
            f"disagreements: {len(block['adjudication_disagreements'])}"
        )
        print(f"{'metric':<34}{'num/den':<24}value")
        for name in METRIC_ORDER:
            metric = block["metrics"][name]
            value = "n/a" if metric["value"] is None else f"{metric['value']:.4f}"
            print(f"{name:<34}{_ratio_text(metric):<24}{value}")
        guard = block["gate"]["refuse_everything_guard"]
        precision = block["gate"]["precision_gate"]
        print(f"gate refuse_everything_guard: {'passed' if guard['passed'] else 'FAILED'} - {guard['reason']}")
        print(f"gate precision_gate: {precision['status']} - {precision['reason']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", required=True, type=Path, help="Question set JSON")
    parser.add_argument("--answers", required=True, type=Path, help="System answers JSON")
    parser.add_argument("--json", type=Path, dest="json_out", help="Write the full scorecard JSON here")
    args = parser.parse_args()
    # Exit codes: 0 scored; 1 invalid or unreadable input or output (message on stderr); 2 usage error.

    try:
        question_set = load_questions(args.questions)
        answer_set = load_answers(args.answers)
        result = score(question_set, answer_set.answers)
        if args.json_out is not None:
            args.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError, RecursionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    _print_table(result, answer_set.system)
    return 0


if __name__ == "__main__":
    sys.exit(main())
