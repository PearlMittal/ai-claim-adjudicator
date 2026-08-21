"""
Data models for the AI Claim Adjudicator.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import List, Optional


class ClaimType(str, Enum):
    AUTO = "auto"
    PROPERTY = "property"
    HEALTH = "health"
    LIABILITY = "liability"


class Decision(str, Enum):
    APPROVE = "APPROVE"
    DENY = "DENY"
    ESCALATE = "ESCALATE"


class DecidedBy(str, Enum):
    RULES_ENGINE = "rules_engine"
    LLM_JUDGMENT = "llm_judgment"
    HUMAN_REQUIRED = "human_required"      # escalated by the LLM itself
    GUARDRAIL_OVERRIDE = "guardrail_override"  # LLM output was overridden by a guardrail


@dataclass
class Claim:
    claim_id: str
    claim_type: ClaimType
    policy_number: str
    policy_status: str                 # "active" | "lapsed" | "cancelled"
    policy_start: date
    policy_end: date
    coverage_limit: float
    claim_amount: float
    date_of_loss: date
    date_filed: date
    incident_description: str
    documents_submitted: List[str] = field(default_factory=list)
    required_documents: List[str] = field(default_factory=list)
    prior_claims_last_12mo: int = 0
    fraud_indicators: List[str] = field(default_factory=list)
    state: str = ""
    claimant_notes: str = ""


@dataclass
class RuleHit:
    rule_name: str
    outcome: Optional[Decision]        # None means "rule passed, no forcing outcome"
    explanation: str


@dataclass
class AdjudicationResult:
    claim_id: str
    decision: Decision
    decided_by: DecidedBy
    confidence: float                  # 0.0 - 1.0
    reasoning: List[str]
    rule_trace: List[RuleHit]
    guardrail_flags: List[str] = field(default_factory=list)
    raw_llm_output: Optional[dict] = None   # unmodified model output, kept for audit

    def to_dict(self) -> dict:
        return {
            "claim_id": self.claim_id,
            "decision": self.decision.value,
            "decided_by": self.decided_by.value,
            "confidence": round(self.confidence, 2),
            "reasoning": self.reasoning,
            "guardrail_flags": self.guardrail_flags,
            "rule_trace": [
                {
                    "rule": rh.rule_name,
                    "outcome": rh.outcome.value if rh.outcome else "PASS",
                    "explanation": rh.explanation,
                }
                for rh in self.rule_trace
            ],
            "raw_llm_output": self.raw_llm_output,
        }
