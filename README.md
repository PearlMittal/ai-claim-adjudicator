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
specific catch rate for the adversarial cases.

## Running it

```bash
pip install groq   # only needed if you want real LLM judgment
export GROQ_API_KEY=gsk_...   # optional — falls back to a heuristic without it
# export GROQ_MODEL=openai/gpt-oss-120b   # optional, this is already the default

python main.py                      # readable report on sample_claims.json
python main.py --json               # structured JSON output
python main.py my_claims.json       # run your own claims file

python eval.py                      # readable eval report on eval_dataset.json
python eval.py --json               # structured JSON eval report
python eval.py my_labeled_set.json  # run your own labeled dataset
```

## Files
- `models.py` — `Claim`, `Decision`, `AdjudicationResult` data classes
- `rules.py` — the hardcoded rule chain
- `llm_judge.py` — LLM judgment + fallback for ambiguous cases
- `guardrails.py` — validates/constrains every LLM output; fail-safe = escalate
- `engine.py` — orchestrates rules → LLM → guardrails
- `main.py` — CLI runner + report printer
- `eval.py` — evaluation suite (metrics, confusion matrix, calibration, adversarial catch rate)
- `sample_claims.json` — 6 example claims covering every decision path
- `eval_dataset.json` — 12 labeled cases including adversarial/edge cases
- `FAILURE_MODES.md` — what happens when the LLM gets it wrong, and how the system catches it

## Extending this
- **New rule:** write a function `(claim: Claim) -> RuleHit` in `rules.py` and
  add it to `RULE_CHAIN` in the position that matches your priority order.
- **New claim fields:** add to `Claim` in `models.py` and to the loader in
  `main.py`.
- **Persistence / API:** wrap `engine.adjudicate()` in a FastAPI/Flask route,
  or swap `main.py`'s file loader for a queue/DB consumer — the engine itself
  has no I/O dependencies.
- **Human review queue:** `AdjudicationResult.decided_by == DecidedBy.HUMAN_REQUIRED`
  is your hook for routing ESCALATE-from-LLM cases into a review queue,
  separate from ESCALATE-from-rules cases if you want different SLAs.

## Notes on this prototype
- This is a starting scaffold, not a compliance-ready system. Real claims
  adjudication (especially health/auto insurance) is subject to state
  regulation, and denial/escalation logic often needs to be explainable to
  regulators and appealable by claimants — keep the rule trace and reasoning
  persisted per decision.
- The LLM should be treated as a *recommender* for ambiguous cases, not a
  final authority, until you've validated its decisions against a labeled
  dataset and have human sign-off in the loop.
