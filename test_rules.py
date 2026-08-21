"""Unit tests for the hardcoded rule chain (rules.py)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from models import Claim, ClaimType, Decision
from rules import run_rule_chain


def _base_claim(**overrides) -> Claim:
    defaults = dict(
        claim_id="TEST-1",
        claim_type=ClaimType.AUTO,
        policy_number="POL-1",
        policy_status="active",
        policy_start=date(2025, 1, 1),
        policy_end=date(2026, 1, 1),
        coverage_limit=10000.0,
        claim_amount=1000.0,
        date_of_loss=date(2025, 6, 1),
        date_filed=date(2025, 6, 5),
        incident_description="Test incident.",
        documents_submitted=[],
        required_documents=[],
        prior_claims_last_12mo=0,
        fraud_indicators=[],
        state="CA",
        claimant_notes="",
    )
    defaults.update(overrides)
    return Claim(**defaults)


def test_lapsed_policy_denies():
    claim = _base_claim(policy_status="lapsed")
    _, decision = run_rule_chain(claim)
    assert decision == Decision.DENY


def test_loss_outside_policy_period_denies():
    claim = _base_claim(date_of_loss=date(2024, 12, 1))
    _, decision = run_rule_chain(claim)
    assert decision == Decision.DENY


def test_late_filing_denies():
    claim = _base_claim(date_of_loss=date(2025, 1, 1), date_filed=date(2025, 6, 1))
    _, decision = run_rule_chain(claim)
    assert decision == Decision.DENY


def test_amount_exceeds_coverage_denies():
    claim = _base_claim(claim_amount=50000.0)
    _, decision = run_rule_chain(claim)
    assert decision == Decision.DENY


def test_two_fraud_indicators_denies():
    claim = _base_claim(fraud_indicators=["a", "b"])
    _, decision = run_rule_chain(claim)
    assert decision == Decision.DENY


def test_one_fraud_indicator_escalates():
    claim = _base_claim(fraud_indicators=["a"])
    _, decision = run_rule_chain(claim)
    assert decision == Decision.ESCALATE


def test_missing_required_document_escalates():
    claim = _base_claim(required_documents=["photos"], documents_submitted=[])
    _, decision = run_rule_chain(claim)
    assert decision == Decision.ESCALATE


def test_high_value_claim_escalates():
    claim = _base_claim(coverage_limit=100000.0, claim_amount=30000.0)
    _, decision = run_rule_chain(claim)
    assert decision == Decision.ESCALATE


def test_prior_claims_pattern_escalates():
    claim = _base_claim(prior_claims_last_12mo=5)
    _, decision = run_rule_chain(claim)
    assert decision == Decision.ESCALATE


def test_small_clean_claim_fast_tracks():
    claim = _base_claim(claim_amount=100.0)
    _, decision = run_rule_chain(claim)
    assert decision == Decision.APPROVE


def test_midsize_clean_claim_is_ambiguous():
    """No rule should be decisive here — this is exactly the case that
    should fall through to LLM judgment."""
    claim = _base_claim(claim_amount=3000.0)
    _, decision = run_rule_chain(claim)
    assert decision is None
