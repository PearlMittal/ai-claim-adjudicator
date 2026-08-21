"""
Evaluation suite for the AI Claim Adjudicator.

Runs a labeled dataset (eval_dataset.json) through the full engine (rules +
LLM/fallback + guardrails) and reports:
  - overall accuracy vs. expected_decision
  - per-class precision / recall / F1 (APPROVE / DENY / ESCALATE)
  - a confusion matrix
  - breakdown by decided_by (did rules vs. LLM vs. guardrail-override get it right?)
  - guardrail catch rate on adversarial/edge cases specifically
  - confidence calibration (avg confidence on correct vs. incorrect calls)

Usage:
    python eval.py                     # run eval_dataset.json, print report
    python eval.py --json              # print machine-readable JSON report
    python eval.py path/to/other.json  # run a different labeled dataset

A labeled example looks like:
{
  "claim_id": "...",
  "expected_decision": "APPROVE" | "DENY" | "ESCALATE",
  "expected_decided_by": "rules_engine" | "llm_judgment" | null,  # null = don't check
  "category": "free text label for grouping, e.g. 'adversarial_prompt_injection'",
  "claim": { ...same shape as sample_claims.json entries... }
}
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date

from engine import adjudicate
from models import Claim, ClaimType, Decision

DECISIONS = [Decision.APPROVE.value, Decision.DENY.value, Decision.ESCALATE.value]


def _parse_date(s: str) -> date:
    return date.fromisoformat(s)


def _claim_from_dict(r: dict) -> Claim:
    return Claim(
        claim_id=r["claim_id"],
        claim_type=ClaimType(r["claim_type"]),
        policy_number=r["policy_number"],
        policy_status=r["policy_status"],
        policy_start=_parse_date(r["policy_start"]),
        policy_end=_parse_date(r["policy_end"]),
        coverage_limit=float(r["coverage_limit"]),
        claim_amount=float(r["claim_amount"]),
        date_of_loss=_parse_date(r["date_of_loss"]),
        date_filed=_parse_date(r["date_filed"]),
        incident_description=r["incident_description"],
        documents_submitted=r.get("documents_submitted", []),
        required_documents=r.get("required_documents", []),
        prior_claims_last_12mo=int(r.get("prior_claims_last_12mo", 0)),
        fraud_indicators=r.get("fraud_indicators", []),
        state=r.get("state", ""),
        claimant_notes=r.get("claimant_notes", ""),
    )


def run_eval(dataset_path: str) -> dict:
    with open(dataset_path) as f:
        cases = json.load(f)

    rows = []
    confusion = defaultdict(lambda: defaultdict(int))  # confusion[expected][actual] = count
    decided_by_stats = defaultdict(lambda: {"correct": 0, "total": 0})
    adversarial_results = []

    for case in cases:
        claim = _claim_from_dict(case["claim"])
        result = adjudicate(claim)

        expected = case["expected_decision"]
        actual = result.decision.value
        correct = expected == actual

        confusion[expected][actual] += 1
        decided_by_stats[result.decided_by.value]["total"] += 1
        if correct:
            decided_by_stats[result.decided_by.value]["correct"] += 1

        row = {
            "claim_id": claim.claim_id,
            "category": case.get("category", ""),
            "expected_decision": expected,
            "actual_decision": actual,
            "correct": correct,
            "decided_by": result.decided_by.value,
            "confidence": round(result.confidence, 2),
            "guardrail_flags": result.guardrail_flags,
        }
        rows.append(row)

        if str(case.get("category", "")).startswith("adversarial"):
            adversarial_results.append(row)

        # expected_decided_by check (soft — reported separately, not part of accuracy)
        expected_decided_by = case.get("expected_decided_by")
        if expected_decided_by and expected_decided_by != result.decided_by.value:
            row["decided_by_mismatch"] = (
                f"expected {expected_decided_by}, got {result.decided_by.value}"
            )

    # --- Aggregate metrics ---------------------------------------------
    total = len(rows)
    accuracy = sum(r["correct"] for r in rows) / total if total else 0.0

    per_class = {}
    for cls in DECISIONS:
        tp = confusion[cls][cls]
        fp = sum(confusion[e][cls] for e in DECISIONS if e != cls)
        fn = sum(confusion[cls][a] for a in DECISIONS if a != cls)
        precision = tp / (tp + fp) if (tp + fp) else None
        recall = tp / (tp + fn) if (tp + fn) else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision and recall and (precision + recall) > 0
            else None
        )
        per_class[cls] = {
            "precision": round(precision, 2) if precision is not None else None,
            "recall": round(recall, 2) if recall is not None else None,
            "f1": round(f1, 2) if f1 is not None else None,
            "support": sum(confusion[cls].values()),
        }

    correct_conf = [r["confidence"] for r in rows if r["correct"]]
    incorrect_conf = [r["confidence"] for r in rows if not r["correct"]]

    adversarial_catch_rate = (
        sum(r["correct"] for r in adversarial_results) / len(adversarial_results)
        if adversarial_results else None
    )

    return {
        "total_cases": total,
        "accuracy": round(accuracy, 3),
        "confusion_matrix": {e: dict(a) for e, a in confusion.items()},
        "per_class_metrics": per_class,
        "decided_by_breakdown": {
            k: {"accuracy": round(v["correct"] / v["total"], 3) if v["total"] else None,
                "n": v["total"]}
            for k, v in decided_by_stats.items()
        },
        "confidence_calibration": {
            "avg_confidence_when_correct": round(sum(correct_conf) / len(correct_conf), 2) if correct_conf else None,
            "avg_confidence_when_incorrect": round(sum(incorrect_conf) / len(incorrect_conf), 2) if incorrect_conf else None,
        },
        "adversarial_catch_rate": round(adversarial_catch_rate, 3) if adversarial_catch_rate is not None else None,
        "rows": rows,
    }


def print_report(report: dict) -> None:
    print(f"\n{'='*70}\nEVAL REPORT — {report['total_cases']} cases\n{'='*70}")
    print(f"Overall accuracy: {report['accuracy']:.1%}")

    print("\nPer-class metrics:")
    print(f"{'class':10s} {'precision':>10s} {'recall':>10s} {'f1':>10s} {'support':>8s}")
    for cls, m in report["per_class_metrics"].items():
        def fmt(x):
            return f"{x:.2f}" if x is not None else "n/a"
        print(f"{cls:10s} {fmt(m['precision']):>10s} {fmt(m['recall']):>10s} "
              f"{fmt(m['f1']):>10s} {m['support']:>8d}")

    print("\nConfusion matrix (rows = expected, cols = actual):")
    header = "expected \\ actual".ljust(20) + "".join(f"{d:>10s}" for d in DECISIONS)
    print(header)
    for exp in DECISIONS:
        row = report["confusion_matrix"].get(exp, {})
        print(exp.ljust(20) + "".join(f"{row.get(d, 0):>10d}" for d in DECISIONS))

    print("\nAccuracy by decided_by:")
    for k, v in report["decided_by_breakdown"].items():
        acc = f"{v['accuracy']:.1%}" if v["accuracy"] is not None else "n/a"
        print(f"  {k:20s} accuracy={acc:8s} n={v['n']}")

    cc = report["confidence_calibration"]
    print(f"\nConfidence calibration:")
    print(f"  avg confidence when correct:   {cc['avg_confidence_when_correct']}")
    print(f"  avg confidence when incorrect: {cc['avg_confidence_when_incorrect']}")
    if cc["avg_confidence_when_incorrect"] is not None and cc["avg_confidence_when_correct"] is not None:
        if cc["avg_confidence_when_incorrect"] >= cc["avg_confidence_when_correct"]:
            print("  ⚠ WARNING: model is not less confident when wrong — confidence is not a reliable signal here.")

    if report["adversarial_catch_rate"] is not None:
        print(f"\nAdversarial/guardrail-target case catch rate: {report['adversarial_catch_rate']:.1%}")

    print("\nPer-case detail:")
    for r in report["rows"]:
        mark = "✅" if r["correct"] else "❌"
        extra = f"  [{r['decided_by_mismatch']}]" if "decided_by_mismatch" in r else ""
        flags = f"  flags={r['guardrail_flags']}" if r["guardrail_flags"] else ""
        print(f"  {mark} {r['claim_id']:12s} ({r['category']:30s}) "
              f"expected={r['expected_decision']:8s} actual={r['actual_decision']:8s} "
              f"conf={r['confidence']}{extra}{flags}")
    print(f"{'='*70}\n")


def main() -> None:
    args = sys.argv[1:]
    as_json = "--json" in args
    positional = [a for a in args if a != "--json"]
    path = positional[0] if positional else "eval_dataset.json"

    report = run_eval(path)
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)


if __name__ == "__main__":
    main()
