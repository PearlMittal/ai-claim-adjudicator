"""
Observability for the AI Claim Adjudicator service.

Two things live here:
  1. Prometheus metrics (scraped by Prometheus, visualized in Grafana) — the
     production-grade monitoring path.
  2. A lightweight JSON audit log + in-memory rolling summary, served from
     /metrics/summary — used by the standalone dashboard.html for a
     zero-infrastructure view, and as a durable per-decision audit trail
     (claim_id, decision, confidence, guardrail flags, timestamp) independent
     of Prometheus's own retention window.

Kept out of engine.py deliberately: engine.py/eval.py/main.py should not need
fastapi/prometheus_client installed to run. Only app.py imports this module.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Deque, Dict

from prometheus_client import Counter as PromCounter
from prometheus_client import Histogram

from models import AdjudicationResult

# ---- Prometheus metrics -------------------------------------------------
DECISIONS_TOTAL = PromCounter(
    "claim_adjudicator_decisions_total",
    "Total adjudication decisions made",
    ["decision", "decided_by"],
)
GUARDRAIL_FLAGS_TOTAL = PromCounter(
    "claim_adjudicator_guardrail_flags_total",
    "Total guardrail flags raised, by flag type",
    ["flag"],
)
GUARDRAIL_OVERRIDES_TOTAL = PromCounter(
    "claim_adjudicator_guardrail_overrides_total",
    "Total decisions where a guardrail overrode the LLM's recommendation",
)
LLM_CALL_FAILURES_TOTAL = PromCounter(
    "claim_adjudicator_llm_call_failures_total",
    "Total times the LLM API call failed and the system fell back to the heuristic",
)
ADJUDICATION_LATENCY_SECONDS = Histogram(
    "claim_adjudicator_adjudication_latency_seconds",
    "Time to adjudicate a single claim, end to end",
    ["decided_by"],
)
CONFIDENCE = Histogram(
    "claim_adjudicator_confidence",
    "Reported confidence of each decision",
    ["decision"],
    buckets=[0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
)

# Base flag name only (strip anything after ':') to keep Prometheus label
# cardinality bounded — e.g. "possible_prompt_injection: 'text...'" becomes
# just "possible_prompt_injection".
def _base_flag(flag: str) -> str:
    return flag.split(":", 1)[0].strip()


# ---- Audit log + in-memory rolling summary -------------------------------
AUDIT_LOG_PATH = Path(os.environ.get("AUDIT_LOG_PATH", "./data/audit_log.jsonl"))
_RECENT_MAXLEN = 200


class AuditLogger:
    """Thread-safe: appends every decision to a JSONL file and keeps a small
    in-memory rolling summary for the /metrics/summary endpoint."""

    def __init__(self, path: Path = AUDIT_LOG_PATH):
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._recent: Deque[dict] = deque(maxlen=_RECENT_MAXLEN)
        self._decision_counts: Counter = Counter()
        self._decided_by_counts: Counter = Counter()
        self._guardrail_flag_counts: Counter = Counter()
        self._confidence_sum: float = 0.0
        self._confidence_n: int = 0
        self._llm_call_failures: int = 0
        self._started_at = time.time()
        self._total = 0

    def record(self, result: AdjudicationResult, latency_seconds: float) -> None:
        entry = {
            "timestamp": time.time(),
            "claim_id": result.claim_id,
            "decision": result.decision.value,
            "decided_by": result.decided_by.value,
            "confidence": round(result.confidence, 3),
            "guardrail_flags": result.guardrail_flags,
            "latency_ms": round(latency_seconds * 1000, 1),
        }

        # Prometheus updates
        DECISIONS_TOTAL.labels(decision=result.decision.value, decided_by=result.decided_by.value).inc()
        CONFIDENCE.labels(decision=result.decision.value).observe(result.confidence)
        ADJUDICATION_LATENCY_SECONDS.labels(decided_by=result.decided_by.value).observe(latency_seconds)
        llm_failed = False
        for flag in result.guardrail_flags:
            base = _base_flag(flag)
            GUARDRAIL_FLAGS_TOTAL.labels(flag=base).inc()
        if result.reasoning and any("LLM call failed" in r for r in result.reasoning):
            llm_failed = True
            LLM_CALL_FAILURES_TOTAL.inc()
        if result.decided_by.value == "guardrail_override":
            GUARDRAIL_OVERRIDES_TOTAL.inc()

        # In-memory rolling summary (thread-safe)
        with self._lock:
            self._recent.appendleft(entry)
            self._decision_counts[result.decision.value] += 1
            self._decided_by_counts[result.decided_by.value] += 1
            for flag in result.guardrail_flags:
                self._guardrail_flag_counts[_base_flag(flag)] += 1
            self._confidence_sum += result.confidence
            self._confidence_n += 1
            self._total += 1
            if llm_failed:
                self._llm_call_failures += 1

        # Durable audit trail (append-only JSONL)
        with self._lock:
            with open(self._path, "a") as f:
                f.write(json.dumps(entry) + "\n")

    def summary(self) -> Dict:
        with self._lock:
            avg_confidence = (
                round(self._confidence_sum / self._confidence_n, 3) if self._confidence_n else None
            )
            return {
                "uptime_seconds": round(time.time() - self._started_at, 1),
                "total_decisions": self._total,
                "decision_counts": dict(self._decision_counts),
                "decided_by_counts": dict(self._decided_by_counts),
                "guardrail_flag_counts": dict(self._guardrail_flag_counts),
                "llm_call_failures": self._llm_call_failures,
                "avg_confidence": avg_confidence,
                "recent_decisions": list(self._recent)[:50],
            }


# Module-level singleton used by app.py
audit_logger = AuditLogger()
