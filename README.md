# AI Claim Adjudicator (Prototype)

A claim adjudication engine that combines **hardcoded business rules** with
**LLM judgment for ambiguous cases**, producing an approve / deny / escalate
decision with a full, auditable reasoning trail.

## How it works

```
Claim  →  Rule Chain (rules.py)  →  decisive?  →  yes → APPROVE/DENY/ESCALATE (deterministic)
                                        │
                                        no (ambiguous, all rules passed clean)
                                        ▼
                              LLM Judgment (llm_judge.py)
                                        │
                                        ▼
                        APPROVE / DENY / ESCALATE + reasoning + confidence
```

Every decision — rule-based or LLM-based — comes back as an `AdjudicationResult`
with the **full rule trace** and **plain-English reasoning**, so nothing is a
black box.

### Rule chain (`rules.py`)
Runs in order, stops at the first decisive hit:
1. `policy_active_on_loss_date` — deny if lapsed/cancelled or loss falls outside the policy period
2. `late_filing` — deny if filed too long after the loss (configurable window)
3. `amount_within_coverage_limit` — deny if claim exceeds the policy limit
4. `fraud_indicators` — deny at 2+ indicators, escalate at 1
5. `required_documents` — escalate if anything required is missing
6. `high_value_claim` — escalate above a configurable dollar threshold
7. `prior_claims_pattern` — escalate if too many recent claims (possible pattern)
8. `fast_track_approval` — auto-approve small, clean claims

All thresholds are constants at the top of `rules.py` — tune them to your
actual underwriting policy.

### LLM judgment (`llm_judge.py`)
Only reached when a claim clears every rule without a decisive outcome — i.e.
a genuinely ambiguous, judgment-call case. Sends the claim + the rule trace to
Groq (OpenAI-compatible API) and asks for a structured decision. **Set
`GROQ_API_KEY`** to use the real model; without it, a clearly-labeled
heuristic fallback keeps the prototype runnable end-to-end. This function
returns a *raw*, unvalidated result — it is never treated as a final decision
on its own.

Default model is `openai/gpt-oss-120b` (Groq's current general-purpose
recommendation — they deprecated the old `llama-3.3-70b-versatile` line).
Override with the `GROQ_MODEL` env var if you want a different one; see
https://console.groq.com/docs/models for the current list.

### Guardrails (`guardrails.py`)
Every LLM (or fallback) output is validated here before it can become a real
decision. Checks include: valid decision/confidence schema, non-empty and
claim-specific reasoning, a confidence floor, a hard ceiling that blocks
APPROVE above the coverage limit (defense in depth, redundant with the rule
chain), and a prompt-injection scan on claimant-controlled free text. Any
violation forces `ESCALATE` — the fail-safe direction is always toward human
review, never toward an automatic APPROVE or DENY. See `FAILURE_MODES.md` for
the full breakdown of what each guardrail catches and doesn't.

### Evaluation suite (`eval.py` + `eval_dataset.json`)
A labeled dataset of 12 cases — one per rule, a clean ambiguous case, and two
guardrail-target cases (a prompt-injection attempt and a near-coverage-limit
judgment call) — run through the full engine. Reports accuracy, per-class
precision/recall/F1, a confusion matrix, accuracy broken down by which layer
made the decision (rules vs. LLM vs. guardrail override), confidence
calibration (is the model actually less confident when wrong?), and a
specific catch rate for the adversarial cases. Supports `--min-accuracy` and
`--min-adversarial-catch-rate` for CI gating (exits non-zero if unmet) — see
"CI/CD pipeline" below.

### Service (`app.py`) + observability (`observability.py`)
A FastAPI wrapper around `engine.adjudicate()` for running this as a real
service rather than a CLI. Every request is instrumented:

- `POST /adjudicate` — single claim in, `AdjudicationResult` out
- `POST /adjudicate/batch` — list of claims in, list of results out
- `GET /health` — liveness probe; also reports whether `GROQ_API_KEY` is set
- `GET /metrics` — Prometheus exposition format
- `GET /metrics/summary` — JSON summary (decision counts, guardrail flags,
  recent decisions) for `dashboard.html`

Every decision is written to an append-only JSONL audit log
(`AUDIT_LOG_PATH`, default `./data/audit_log.jsonl`) with claim ID, decision,
confidence, and any guardrail flags — independent of Prometheus's retention
window, and the artifact you'd hand an auditor.

## Running it

```bash
pip install -r requirements.txt
export GROQ_API_KEY=gsk_...   # optional — falls back to a heuristic without it
# export GROQ_MODEL=openai/gpt-oss-120b   # optional, this is already the default

python main.py                      # readable report on sample_claims.json
python main.py --json               # structured JSON output
python main.py my_claims.json       # run your own claims file

python eval.py                      # readable eval report on eval_dataset.json
python eval.py --json               # structured JSON eval report
python eval.py my_labeled_set.json  # run your own labeled dataset
python eval.py --min-accuracy 0.9 --min-adversarial-catch-rate 1.0  # CI gate mode

pytest tests/ -v                    # unit tests for rules + guardrails

uvicorn app:app --reload --port 8000   # run the service locally
```

## Running it in Docker

```bash
docker build -t claim-adjudicator .
docker run -p 8000:8000 -e GROQ_API_KEY=gsk_... claim-adjudicator
```

Or the full stack (app + Prometheus + Grafana) with `docker-compose`:

```bash
cp .env.example .env        # fill in your real GROQ_API_KEY
docker compose up --build
```

- App: http://localhost:8000 (try `POST /adjudicate` with a body from
  `sample_claims.json`, or `GET /health`)
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000 (login `admin` / whatever you set in `.env`)
  — the "AI Claim Adjudicator" dashboard is pre-provisioned, no manual setup

Or open `dashboard.html` directly in a browser (no Docker/Grafana needed) —
it polls `GET /metrics/summary` against whatever API base URL you enter, so
it works against a local `uvicorn app:app` too.

## CI/CD pipeline (`.github/workflows/ci.yml`)

```
unit-tests  →  eval-gate  →  docker-build  →  docker-push  →  deploy
                  │              (smoke test        (main branch,   (stub — wire
                  │               via /health)        GHCR)          in your target)
             also: eval-live-model (optional, non-blocking,
             only runs if a GROQ_API_KEY secret exists)
```

- **`eval-gate` is the actual deploy gate.** It runs `eval.py` with
  `--min-accuracy 0.90 --min-adversarial-catch-rate 1.00` against the
  heuristic fallback (deterministic, no API key needed) and fails the build
  if either threshold isn't met. Nothing downstream — image build, push, or
  deploy — runs unless this passes.
- **`eval-live-model`** optionally re-runs the same suite against the real
  Groq model if you add a `GROQ_API_KEY` repository secret. It's
  `continue-on-error: true` on purpose: LLM output isn't perfectly
  deterministic, so a single low-probability miss shouldn't block a deploy.
  Treat its output as a dashboard to watch, not a hard gate, until you've
  collected enough runs to trust a threshold there too.
- **`docker-build`** builds the image and smoke-tests it by actually running
  the container and polling `/health` — catches "the image builds but the
  app crashes on boot" before it ever reaches a registry.
- **`docker-push`** only runs on pushes to `main`, and only after the gate
  and smoke test pass. Pushes to `ghcr.io/<your-repo>/claim-adjudicator`,
  tagged `latest` and the commit SHA.
- **`deploy`** is intentionally a stub — it runs against a `production`
  GitHub Environment (set one up under repo Settings → Environments if you
  want manual-approval gating), and prints what would happen. Replace the
  placeholder `run:` step with your actual target (Fly.io, ECS, Kubernetes,
  SSH+compose, etc.) — see the comments in the workflow file.

Adjust `MIN_ACCURACY` / `MIN_ADVERSARIAL_CATCH_RATE` at the top of the
workflow file as your labeled dataset grows and you build confidence in
tighter thresholds.

## Files
- `models.py` — `Claim`, `Decision`, `AdjudicationResult` data classes
- `rules.py` — the hardcoded rule chain
- `llm_judge.py` — LLM judgment + fallback for ambiguous cases
- `guardrails.py` — validates/constrains every LLM output; fail-safe = escalate
- `engine.py` — orchestrates rules → LLM → guardrails
- `observability.py` — Prometheus metrics + JSONL audit log (used by `app.py` only)
- `app.py` — FastAPI service (`/adjudicate`, `/health`, `/metrics`, `/metrics/summary`)
- `main.py` — CLI runner + report printer
- `eval.py` — evaluation suite (metrics, confusion matrix, calibration, adversarial catch rate, CI gating)
- `sample_claims.json` — 6 example claims covering every decision path
- `eval_dataset.json` — 12 labeled cases including adversarial/edge cases
- `tests/` — pytest unit tests for `rules.py` and `guardrails.py`
- `Dockerfile`, `.dockerignore` — container build
- `docker-compose.yml`, `.env.example` — local stack (app + Prometheus + Grafana)
- `monitoring/` — Prometheus scrape config + Grafana provisioning/dashboard
- `dashboard.html` — standalone monitoring dashboard, no infrastructure required
- `.github/workflows/ci.yml` — CI/CD pipeline (tests → eval gate → build → push → deploy)
- `FAILURE_MODES.md` — what happens when the LLM gets it wrong, and how the system catches it

## Extending this
- **New rule:** write a function `(claim: Claim) -> RuleHit` in `rules.py` and
  add it to `RULE_CHAIN` in the position that matches your priority order.
- **New claim fields:** add to `Claim` in `models.py`, the loader in
  `main.py`/`eval.py`, and the `ClaimIn` model in `app.py`.
- **Human review queue:** `AdjudicationResult.decided_by == DecidedBy.HUMAN_REQUIRED`
  or `GUARDRAIL_OVERRIDE` is your hook for routing escalated cases into a
  review queue — the audit log (`data/audit_log.jsonl`) already has
  everything a reviewer needs per case.
- **Real deploy target:** fill in the `deploy` job in `ci.yml`. Everything
  upstream of it (gate, build, smoke test, push) is already wired to block
  correctly if any step fails.
- **Alerting:** add alerting rules to `monitoring/prometheus.yml` (or point
  Grafana's alerting at the existing panels) for things like
  `claim_adjudicator_llm_call_failures_total` spiking or the guardrail
  override rate climbing — both are early signals something's off with the
  LLM layer specifically.

## Notes on this prototype
- This is a starting scaffold, not a compliance-ready system. Real claims
  adjudication (especially health/auto insurance) is subject to state
  regulation, and denial/escalation logic often needs to be explainable to
  regulators and appealable by claimants — keep the rule trace and reasoning
  persisted per decision (the audit log already does this).
- The LLM should be treated as a *recommender* for ambiguous cases, not a
  final authority, until you've validated its decisions against a labeled
  dataset and have human sign-off in the loop.
- CORS is wide open (`allow_origins=["*"]`) in `app.py` for demo
  convenience with `dashboard.html`. Tighten this to your actual dashboard's
  origin before deploying anywhere with real data.
- `GROQ_API_KEY` should be injected via your platform's secrets mechanism
  (GitHub Actions secrets, your orchestrator's secret store, etc.) — never
  baked into the image or committed to `.env`.
