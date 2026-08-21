"""
AI Claim Adjudicator — orchestration layer.

Flow for each claim:
  1. Run the hardcoded rule chain (rules.py).
  2. If a rule is decisive (approve/deny/escalate) -> that's the final decision.
  3. If every rule passes without forcing an outcome -> genuinely ambiguous case,
     hand off to the LLM for judgment (llm_judge.py).
  4. Return a structured AdjudicationResult with a full audit trail either way.
"""
from __future__ import annotations

from models import AdjudicationResult, Claim, DecidedBy, Decision
from rules import run_rule_chain
from llm_judge import judge_with_llm
from guardrails import validate_llm_output


def adjudicate(claim: Claim) -> AdjudicationResult:
    rule_trace, decision = run_rule_chain(claim)

    if decision is not None:
        decisive_hit = rule_trace[-1]
        return AdjudicationResult(
            claim_id=claim.claim_id,
            decision=decision,
            decided_by=DecidedBy.RULES_ENGINE,
            confidence=1.0,  # hardcoded rules are deterministic
            reasoning=[decisive_hit.explanation],
            rule_trace=rule_trace,
        )

    # No rule was decisive -> ambiguous case -> LLM judgment
    raw_llm_result = judge_with_llm(claim, rule_trace)
    raw_for_audit = {
        "decision": getattr(raw_llm_result.get("decision"), "value", raw_llm_result.get("decision")),
        "confidence": raw_llm_result.get("confidence"),
        "reasoning": raw_llm_result.get("reasoning"),
    }

    guardrail_result = validate_llm_output(raw_llm_result, claim)

    if guardrail_result.overridden:
        decided_by = DecidedBy.GUARDRAIL_OVERRIDE
    elif guardrail_result.decision == Decision.ESCALATE:
        decided_by = DecidedBy.HUMAN_REQUIRED
    else:
        decided_by = DecidedBy.LLM_JUDGMENT

    reasoning = [guardrail_result.reasoning]
    if guardrail_result.flags:
        reasoning.append(f"Guardrail flags: {', '.join(guardrail_result.flags)}")

    return AdjudicationResult(
        claim_id=claim.claim_id,
        decision=guardrail_result.decision,
        decided_by=decided_by,
        confidence=guardrail_result.confidence,
        reasoning=reasoning,
        rule_trace=rule_trace,
        guardrail_flags=guardrail_result.flags,
        raw_llm_output=raw_for_audit,
    )


def adjudicate_batch(claims: list[Claim]) -> list[AdjudicationResult]:
    return [adjudicate(c) for c in claims]
