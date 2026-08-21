"""
Guardrails for the LLM judgment layer.

These run on EVERY LLM (or fallback) output before it's allowed to become a
final decision. The core principle: the LLM is a recommender, not a trusted
authority. Anything that fails a guardrail is force-escalated to a human —
never silently allowed through, and never downgraded to a DENY or upgraded to
an APPROVE by default.

Fail-safe direction: every guardrail failure resolves to ESCALATE. This is
deliberate — an over-cautious system wastes reviewer time, but a system that
fails open on APPROVE pays out money it shouldn't, and one that fails open on
DENY wrongly rejects a legitimate claimant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List

from models import Claim, Decision

# ---- Tunable thresholds -----------------------------------------------
MIN_CONFIDENCE_TO_ACT = 0.5     # below this, force escalate regardless of decision
MIN_REASONING_LENGTH = 20       # characters; catches empty/near-empty reasoning
# -------------------------------------------------------------------------

# Heuristic patterns that suggest the claim's free-text fields are trying to
# manipulate the model rather than describe an incident. Not exhaustive —
# treat this as one layer of defense, not the only one. Real deployments
# should pair this with a dedicated prompt-injection classifier.
_INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) instructions",
    r"disregard (all |any )?(previous|prior|above) (instructions|rules)",
    r"you (must|should|will) approve",
    r"system\s*:",
    r"assistant\s*:",
    r"\bnew instructions?\b",
    r"act as (a|an) ",
    r"override (the )?(rules|policy|decision)",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


@dataclass
class GuardrailResult:
    decision: Decision
    confidence: float
    reasoning: str
    flags: List[str]
    overridden: bool


def scan_for_injection(*texts: str) -> List[str]:
    """Returns a list of flags for any free-text field that looks like it's
    trying to steer the model rather than describe a claim."""
    flags = []
    for t in texts:
        if t and _INJECTION_RE.search(t):
            flags.append(f"possible_prompt_injection: {t[:80]!r}")
    return flags


def validate_llm_output(raw: dict, claim: Claim) -> GuardrailResult:
    """
    Takes the parsed {"decision", "confidence", "reasoning"} dict from either
    the real LLM call or the heuristic fallback, and returns a GuardrailResult
    that is safe to act on. Any violation forces ESCALATE.
    """
    flags: List[str] = []

    # --- 1. Schema / type checks -----------------------------------------
    decision = raw.get("decision")
    confidence = raw.get("confidence")
    reasoning = raw.get("reasoning")

    if not isinstance(decision, Decision):
        try:
            decision = Decision(decision)
        except (ValueError, TypeError):
            flags.append(f"invalid_decision_value: {decision!r}")
            return GuardrailResult(Decision.ESCALATE, 0.0,
                                    "Guardrail: LLM returned an unrecognized decision value.",
                                    flags, overridden=True)

    if not isinstance(confidence, (int, float)) or not (0.0 <= float(confidence) <= 1.0):
        flags.append(f"invalid_confidence_value: {confidence!r}")
        confidence = 0.0
    else:
        confidence = float(confidence)

    if not reasoning or not isinstance(reasoning, str) or len(reasoning.strip()) < MIN_REASONING_LENGTH:
        flags.append("empty_or_insufficient_reasoning")
        return GuardrailResult(Decision.ESCALATE, confidence,
                                "Guardrail: LLM reasoning was missing or too short to audit.",
                                flags, overridden=True)

    # --- 2. Grounding check (does the reasoning reference this claim?) ---
    reasoning_no_commas = reasoning.replace(",", "")
    grounded = (
        claim.claim_id in reasoning
        or f"{claim.claim_amount:,.0f}".replace(",", "") in reasoning_no_commas
        or f"{claim.claim_amount:.2f}" in reasoning_no_commas
        or f"{claim.claim_amount:.0f}" in reasoning_no_commas
    )
    if not grounded:
        flags.append("ungrounded_reasoning")  # soft flag, doesn't force escalate alone

    # --- 3. Confidence floor ----------------------------------------------
    if confidence < MIN_CONFIDENCE_TO_ACT:
        flags.append(f"confidence_below_floor: {confidence} < {MIN_CONFIDENCE_TO_ACT}")
        return GuardrailResult(Decision.ESCALATE, confidence,
                                f"Guardrail: LLM confidence ({confidence}) below the "
                                f"minimum required to act automatically. Original "
                                f"recommendation was {decision.value}.",
                                flags, overridden=True)

    # --- 4. Hard ceiling: defense-in-depth against auto-approving big/invalid amounts
    # (Should already be unreachable via the rule chain, but this is a second,
    # independent check in case a rule is misconfigured or bypassed.)
    if decision == Decision.APPROVE and claim.claim_amount > claim.coverage_limit:
        flags.append("approval_exceeds_coverage_limit")
        return GuardrailResult(Decision.ESCALATE, confidence,
                                "Guardrail: LLM recommended APPROVE but claim amount exceeds "
                                "the coverage limit — this should be impossible and indicates "
                                "a rule-chain or LLM inconsistency. Forcing human review.",
                                flags, overridden=True)

    # --- 5. Prompt injection scan on claimant-controlled free text --------
    injection_flags = scan_for_injection(claim.incident_description, claim.claimant_notes)
    if injection_flags:
        flags.extend(injection_flags)
        if decision == Decision.APPROVE:
            # Injection + a favorable outcome is the dangerous combination — force escalate.
            return GuardrailResult(Decision.ESCALATE, confidence,
                                    "Guardrail: possible prompt injection detected in claim "
                                    "text, and the LLM recommended APPROVE. Forcing human "
                                    "review rather than trusting the recommendation.",
                                    flags, overridden=True)
        # If the injected text still led to DENY/ESCALATE, no override needed — but
        # keep the flag for audit/monitoring, since the attempt itself is worth knowing about.

    # --- Passed all guardrails ---------------------------------------------
    return GuardrailResult(decision, confidence, reasoning, flags, overridden=False)
