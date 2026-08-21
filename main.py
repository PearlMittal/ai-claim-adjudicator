"""
CLI entrypoint for the AI Claim Adjudicator prototype.

Usage:
    python main.py                          # run sample_claims.json
    python main.py path/to/claims.json       # run a custom claims file
    python main.py --json                    # print raw JSON results instead of the report

Set GROQ_API_KEY in the environment to use the real LLM for ambiguous
cases; otherwise a transparent heuristic fallback is used (clearly labeled
in the output) so this runs out of the box.
"""
from __future__ import annotations

import json
import sys
from datetime import date

from engine import adjudicate_batch
from models import Claim, ClaimType


def _parse_date(s: str) -> date:
    return date.fromisoformat(s)


def load_claims(path: str) -> list[Claim]:
    with open(path) as f:
        raw = json.load(f)
    claims = []
    for r in raw:
        claims.append(Claim(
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
        ))
    return claims


def print_report(results) -> None:
    icon = {"APPROVE": "✅", "DENY": "❌", "ESCALATE": "🔺"}
    for res in results:
        d = res.to_dict()
        print(f"\n{icon.get(d['decision'], '•')} {d['claim_id']}  →  {d['decision']}  "
              f"(decided by: {d['decided_by']}, confidence: {d['confidence']})")
        for line in d["reasoning"]:
            print(f"   reasoning: {line}")
        if d["guardrail_flags"]:
            print(f"   ⚠ guardrail flags: {d['guardrail_flags']}")
        print("   rule trace:")
        for rt in d["rule_trace"]:
            marker = "★" if rt["outcome"] != "PASS" else "·"
            print(f"     {marker} [{rt['outcome']:8s}] {rt['rule']}: {rt['explanation']}")

    counts = {}
    for res in results:
        counts[res.decision.value] = counts.get(res.decision.value, 0) + 1
    print(f"\n{'='*60}\nSummary: {counts}\n{'='*60}")


def main() -> None:
    args = sys.argv[1:]
    as_json = "--json" in args
    positional = [a for a in args if a != "--json"]
    path = positional[0] if positional else "sample_claims.json"

    claims = load_claims(path)
    results = adjudicate_batch(claims)

    if as_json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        print_report(results)


if __name__ == "__main__":
    main()
