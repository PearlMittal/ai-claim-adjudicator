"""
LLM judgment for claims that clear the hardcoded rule chain without a decisive
outcome (i.e. genuinely ambiguous cases). Uses the Groq API (OpenAI-compatible)
when an API key is available; otherwise falls back to a transparent heuristic
so the prototype still runs end-to-end without credentials.

Set GROQ_API_KEY in the environment to use the real model.
"""
from __future__ import annotations

import json
import os
from typing import List
from dotenv import load_dotenv
from models import Claim, Decision, RuleHit

load_dotenv()

# Groq deprecated its older Llama chat models (llama-3.3-70b-versatile, etc.).
# openai/gpt-oss-120b is Groq's current recommended general-purpose/reasoning
# model as of writing. Override via the GROQ_MODEL env var if you want a
# different one (see https://console.groq.com/docs/models for the current list).
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = """You are a claims adjudication assistant. You only see claims that have
already passed a hardcoded business-rules engine with no decisive outcome — meaning
policy status, coverage limits, filing deadlines, document completeness, and fraud
thresholds were all fine. Your job is to judge genuinely ambiguous or judgment-call
cases using the claim narrative and context.

Be conservative: if you are not confident, ESCALATE to a human rather than guessing.
Respond ONLY with a JSON object, no other text, in this exact shape:
{
  "decision": "APPROVE" | "DENY" | "ESCALATE",
  "confidence": <float 0.0-1.0>,
  "reasoning": "<2-4 sentences explaining the decision, referencing specific claim facts>"
}
"""


def _build_user_prompt(claim: Claim, rule_trace: List[RuleHit]) -> str:
    passed_checks = "\n".join(f"- {rh.rule_name}: {rh.explanation}" for rh in rule_trace)
    return f"""Claim details:
- Claim ID: {claim.claim_id}
- Type: {claim.claim_type.value}
- Claim amount: ${claim.claim_amount:,.2f} (coverage limit ${claim.coverage_limit:,.2f})
- Date of loss: {claim.date_of_loss}
- Date filed: {claim.date_filed}
- Prior claims (12mo): {claim.prior_claims_last_12mo}
- Fraud indicators: {claim.fraud_indicators or "none"}
- State: {claim.state}
- Incident description: {claim.incident_description}
- Claimant notes: {claim.claimant_notes}

Rule-chain checks already passed (none were decisive):
{passed_checks}

Given all of this, make an adjudication decision."""


def judge_with_llm(claim: Claim, rule_trace: List[RuleHit]) -> dict:
    """
    Returns the RAW, un-guardrailed {"decision": Decision, "confidence": float,
    "reasoning": str} from the model (or heuristic fallback). Callers MUST run
    this through guardrails.validate_llm_output() before treating it as a
    decision — this function does not enforce any safety constraints itself.
    """
    api_key = os.environ.get("GROQ_API_KEY")
    if api_key:
        try:
            return _call_groq(claim, rule_trace, api_key)
        except Exception as exc:  # noqa: BLE001 - fall back on any failure
            return _heuristic_fallback(claim, rule_trace, note=f"(LLM call failed: {exc})")
    return _heuristic_fallback(claim, rule_trace)


def _call_groq(claim: Claim, rule_trace: List[RuleHit], api_key: str) -> dict:
    from groq import Groq  # imported lazily so the module works without the package installed

    model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model=model,
        max_tokens=500,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(claim, rule_trace)},
        ],
    )
    text = response.choices[0].message.content.strip()
    text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    parsed = json.loads(text)
    return {
        "decision": Decision(parsed["decision"]),
        "confidence": float(parsed["confidence"]),
        "reasoning": parsed["reasoning"],
    }


def _heuristic_fallback(claim: Claim, rule_trace: List[RuleHit], note: str = "") -> dict:
    """
    A deterministic stand-in for the LLM so the prototype is runnable without an
    API key. Mirrors the *shape* of an LLM judgment call but should be replaced
    by the real model call in production.
    """
    prefix = "[GROQ_API_KEY not set — heuristic fallback used instead of LLM] "
    if note:
        prefix += note + " "

    amount_ratio = claim.claim_amount / claim.coverage_limit if claim.coverage_limit else 1.0
    if amount_ratio > 0.75:
        return {
            "decision": Decision.ESCALATE,
            "confidence": 0.55,
            "reasoning": prefix + (
                f"Claim amount ${claim.claim_amount:,.2f} is {amount_ratio:.0%} of the "
                f"coverage limit — large enough relative to the policy that a human "
                f"should confirm before payout."
            ),
        }
    return {
        "decision": Decision.APPROVE,
        "confidence": 0.6,
        "reasoning": prefix + (
            "Claim cleared every hardcoded rule (active policy, timely filing, within "
            "coverage limit, no fraud indicators, complete documentation) and the claim "
            "amount is a modest fraction of the coverage limit."
        ),
    }
