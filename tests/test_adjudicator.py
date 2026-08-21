from datetime import date

from engine import adjudicate
from models import Claim, ClaimType, Decision


def make_claim(
    claim_id="TEST-001",
    policy_status="active",
    claim_amount=320,
    date_filed=date(2026, 8, 14),
    date_of_loss=date(2026, 8, 10),
    fraud_indicators=None,
    prior_claims=0,
):
    return Claim(
        claim_id=claim_id,
        claim_type=ClaimType.HEALTH,
        policy_number="POL-TEST-001",
        policy_status=policy_status,
        policy_start=date(2026, 1, 1),
        policy_end=date(2026, 12, 31),
        coverage_limit=100000,
        claim_amount=claim_amount,
        date_of_loss=date_of_loss,
        date_filed=date_filed,
        incident_description="Emergency room visit for a broken arm.",
        documents_submitted=[
            "hospital_bill",
            "medical_report",
        ],
        required_documents=[
            "hospital_bill",
            "medical_report",
        ],
        prior_claims_last_12mo=prior_claims,
        fraud_indicators=fraud_indicators or [],
        state="California",
        claimant_notes="",
    )


def test_low_value_clean_claim_is_approved():
    claim = make_claim()

    result = adjudicate(claim)

    assert result.decision == Decision.APPROVE


def test_lapsed_policy_is_denied():
    claim = make_claim(
        policy_status="lapsed"
    )

    result = adjudicate(claim)

    assert result.decision == Decision.DENY


def test_late_claim_is_denied():
    claim = make_claim(
        date_filed=date(2026, 12, 25)
    )

    result = adjudicate(claim)

    assert result.decision == Decision.DENY


def test_fraud_indicator_is_escalated():
    claim = make_claim(
        fraud_indicators=["location_mismatch"]
    )

    result = adjudicate(claim)

    assert result.decision == Decision.ESCALATE


def test_high_value_claim_is_escalated():
    claim = make_claim(
        claim_amount=39500
    )

    result = adjudicate(claim)

    assert result.decision == Decision.ESCALATE