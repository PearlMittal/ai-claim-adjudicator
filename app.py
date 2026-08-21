"""
AI Claim Adjudicator — HTTP service.

Wraps engine.adjudicate() behind a small API, instruments every call with
Prometheus metrics + an audit log (observability.py), and exposes:

  POST /adjudicate         single claim -> AdjudicationResult
  POST /adjudicate/batch   list of claims -> list of AdjudicationResult
  GET  /health             liveness/readiness probe
  GET  /metrics            Prometheus exposition format
  GET  /metrics/summary    JSON summary for dashboard.html

Run locally:
    uvicorn app:app --reload --port 8000

Run in the container: see Dockerfile (same command, no --reload).
"""
from __future__ import annotations

import os
import time
from datetime import date
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from engine import adjudicate
from models import Claim, ClaimType
from observability import audit_logger

app = FastAPI(
    title="AI Claim Adjudicator",
    description="Rule-based + LLM-judged claim adjudication with guardrails.",
    version="1.0.0",
)

# Demo-friendly CORS so dashboard.html (opened as a local file or served
# separately) can call this API from the browser. Tighten this to your
# actual dashboard origin before deploying anywhere real.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class ClaimIn(BaseModel):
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
    documents_submitted: List[str] = Field(default_factory=list)
    required_documents: List[str] = Field(default_factory=list)
    prior_claims_last_12mo: int = 0
    fraud_indicators: List[str] = Field(default_factory=list)
    state: str = ""
    claimant_notes: str = ""

    def to_claim(self) -> Claim:
        return Claim(**self.model_dump())


def _adjudicate_and_record(claim: Claim) -> dict:
    start = time.perf_counter()
    result = adjudicate(claim)
    latency = time.perf_counter() - start
    audit_logger.record(result, latency)
    return result.to_dict()


@app.post("/adjudicate")
def adjudicate_claim(claim_in: ClaimIn) -> dict:
    try:
        claim = claim_in.to_claim()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Invalid claim payload: {exc}") from exc
    return _adjudicate_and_record(claim)


@app.post("/adjudicate/batch")
def adjudicate_batch(claims_in: List[ClaimIn]) -> List[dict]:
    results = []
    for claim_in in claims_in:
        try:
            claim = claim_in.to_claim()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=422, detail=f"Invalid claim payload ({claim_in.claim_id}): {exc}"
            ) from exc
        results.append(_adjudicate_and_record(claim))
    return results


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_configured": bool(os.environ.get("GROQ_API_KEY")),
        "groq_model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
    }


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/metrics/summary")
def metrics_summary() -> dict:
    return audit_logger.summary()
