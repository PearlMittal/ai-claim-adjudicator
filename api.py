from datetime import date

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from engine import adjudicate
from models import Claim, ClaimType


app = FastAPI(
    title="AI Claim Adjudicator",
    description="Rule-based claim adjudication with LLM judgment for ambiguous claims.",
    version="1.0.0",
)


class ClaimRequest(BaseModel):
    claim_id: str
    claim_type: ClaimType
    policy_number: str
    policy_status: str
    policy_start: date
    policy_end: date
    coverage_limit: float
    claim_amount: float
    date_of_loss: date
    date_filed: date
    incident_description: str
    documents_submitted: list[str] = []
    required_documents: list[str] = []
    prior_claims_last_12mo: int = 0
    fraud_indicators: list[str] = []
    state: str = ""
    claimant_notes: str = ""


@app.get("/")
def home():
    return {
        "message": "AI Claim Adjudicator API is running"
    }


@app.post("/adjudicate")
def adjudicate_claim(request: ClaimRequest):

    try:
        claim = Claim(
            claim_id=request.claim_id,
            claim_type=request.claim_type,
            policy_number=request.policy_number,
            policy_status=request.policy_status,
            policy_start=request.policy_start,
            policy_end=request.policy_end,
            coverage_limit=request.coverage_limit,
            claim_amount=request.claim_amount,
            date_of_loss=request.date_of_loss,
            date_filed=request.date_filed,
            incident_description=request.incident_description,
            documents_submitted=request.documents_submitted,
            required_documents=request.required_documents,
            prior_claims_last_12mo=request.prior_claims_last_12mo,
            fraud_indicators=request.fraud_indicators,
            state=request.state,
            claimant_notes=request.claimant_notes,
        )

        result = adjudicate(claim)

        return result.to_dict()

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )