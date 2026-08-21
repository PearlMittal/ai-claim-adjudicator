"""
Hardcoded business rules for claim adjudication.

Each rule function takes a Claim and returns a RuleHit.
- RuleHit.outcome = Decision.DENY / Decision.APPROVE  -> rule is DECISIVE, engine stops here
- RuleHit.outcome = None                              -> rule passed, doesn't force an outcome,
                                                          but may still contribute a "soft flag"
                                                          that pushes the case toward the LLM.

Tune the thresholds/constants below to match your actual underwriting policy.
"""
from __future__ import annotations

from typing import List, Tuple

from models import Claim, Decision, RuleHit

# ---- Tunable thresholds -----------------------------------------------
FAST_TRACK_MAX_AMOUNT = 500.0          # auto-approve below this, if squeaky clean
HIGH_VALUE_THRESHOLD = 25_000.0        # always escalate above this, regardless of anything else
LATE_FILING_DAYS = 60                  # claims filed more than this many days after loss -> deny
FRAUD_INDICATOR_DENY_COUNT = 2         # 2+ fraud indicators -> deny outright
FRAUD_INDICATOR_ESCALATE_COUNT = 1     # exactly 1 -> escalate to human
PRIOR_CLAIMS_ESCALATE_THRESHOLD = 3    # 3+ claims in 12mo -> escalate (possible pattern)
# -------------------------------------------------------------------------


def rule_policy_active_on_loss_date(claim: Claim) -> RuleHit:
    name = "policy_active_on_loss_date"
    if claim.policy_status != "active":
        return RuleHit(name, Decision.DENY,
                        f"Policy status is '{claim.policy_status}', not active — no coverage in force.")
    if not (claim.policy_start <= claim.date_of_loss <= claim.policy_end):
        return RuleHit(name, Decision.DENY,
                        f"Date of loss {claim.date_of_loss} falls outside policy period "
                        f"({claim.policy_start} to {claim.policy_end}).")
    return RuleHit(name, None, "Policy was active and in force on the date of loss.")


def rule_late_filing(claim: Claim) -> RuleHit:
    name = "late_filing"
    days_to_file = (claim.date_filed - claim.date_of_loss).days
    if days_to_file > LATE_FILING_DAYS:
        return RuleHit(name, Decision.DENY,
                        f"Claim filed {days_to_file} days after loss, exceeding the "
                        f"{LATE_FILING_DAYS}-day filing window.")
    return RuleHit(name, None, f"Filed {days_to_file} days after loss — within window.")


def rule_amount_within_coverage(claim: Claim) -> RuleHit:
    name = "amount_within_coverage_limit"
    if claim.claim_amount > claim.coverage_limit:
        return RuleHit(name, Decision.DENY,
                        f"Claim amount ${claim.claim_amount:,.2f} exceeds coverage limit "
                        f"${claim.coverage_limit:,.2f}.")
    return RuleHit(name, None, "Claim amount is within the policy's coverage limit.")


def rule_fraud_indicators(claim: Claim) -> RuleHit:
    name = "fraud_indicators"
    n = len(claim.fraud_indicators)
    if n >= FRAUD_INDICATOR_DENY_COUNT:
        return RuleHit(name, Decision.DENY,
                        f"{n} fraud indicators present ({', '.join(claim.fraud_indicators)}) — "
                        f"meets denial threshold of {FRAUD_INDICATOR_DENY_COUNT}.")
    if n >= FRAUD_INDICATOR_ESCALATE_COUNT:
        return RuleHit(name, Decision.ESCALATE,
                        f"{n} fraud indicator present ({', '.join(claim.fraud_indicators)}) — "
                        f"requires human review.")
    return RuleHit(name, None, "No fraud indicators flagged.")


def rule_required_documents(claim: Claim) -> RuleHit:
    name = "required_documents"
    missing = [d for d in claim.required_documents if d not in claim.documents_submitted]
    if missing:
        return RuleHit(name, Decision.ESCALATE,
                        f"Missing required documentation: {', '.join(missing)}.")
    return RuleHit(name, None, "All required documents were submitted.")


def rule_high_value_claim(claim: Claim) -> RuleHit:
    name = "high_value_claim"
    if claim.claim_amount >= HIGH_VALUE_THRESHOLD:
        return RuleHit(name, Decision.ESCALATE,
                        f"Claim amount ${claim.claim_amount:,.2f} meets/exceeds the "
                        f"${HIGH_VALUE_THRESHOLD:,.2f} high-value review threshold.")
    return RuleHit(name, None, "Claim amount is below the high-value review threshold.")


def rule_prior_claims_pattern(claim: Claim) -> RuleHit:
    name = "prior_claims_pattern"
    if claim.prior_claims_last_12mo >= PRIOR_CLAIMS_ESCALATE_THRESHOLD:
        return RuleHit(name, Decision.ESCALATE,
                        f"{claim.prior_claims_last_12mo} prior claims in the last 12 months — "
                        f"possible pattern, needs human review.")
    return RuleHit(name, None,
                    f"{claim.prior_claims_last_12mo} prior claims in 12mo — not a pattern concern.")


def rule_fast_track_approval(claim: Claim) -> RuleHit:
    """Only reached if every prior rule passed cleanly (see engine ordering)."""
    name = "fast_track_approval"
    if claim.claim_amount <= FAST_TRACK_MAX_AMOUNT:
        return RuleHit(name, Decision.APPROVE,
                        f"Claim amount ${claim.claim_amount:,.2f} is at/under the "
                        f"${FAST_TRACK_MAX_AMOUNT:,.2f} fast-track limit with a clean record — "
                        f"auto-approved.")
    return RuleHit(name, None, "Above fast-track auto-approval limit; needs further judgment.")


# Order matters: decisive/disqualifying checks first, soft/escalation checks next,
# fast-track approval last (it should only fire once everything else has passed clean).
RULE_CHAIN = [
    rule_policy_active_on_loss_date,
    rule_late_filing,
    rule_amount_within_coverage,
    rule_fraud_indicators,
    rule_required_documents,
    rule_high_value_claim,
    rule_prior_claims_pattern,
    rule_fast_track_approval,
]


def run_rule_chain(claim: Claim) -> Tuple[List[RuleHit], Decision | None]:
    """
    Runs rules in order. Stops at the first decisive hit (APPROVE/DENY/ESCALATE)
    and returns the trace up to and including that hit, plus the decision.
    If no rule is decisive, returns the full trace and None (case is ambiguous ->
    hand off to LLM judgment).
    """
    trace: List[RuleHit] = []
    for rule_fn in RULE_CHAIN:
        hit = rule_fn(claim)
        trace.append(hit)
        if hit.outcome is not None:
            return trace, hit.outcome
    return trace, None
