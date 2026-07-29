# Evaluation

`eval_dataset.jsonl` -- 10 hand-labeled examples covering every intent
category, a non-English message (to sanity-check language detection), a
hard-keyword escalation, a low-confidence escalation, and a gibberish input.
Small on purpose for an MVP: it's meant to catch obvious regressions, not to
be a statistically rigorous benchmark. Grow it as real conversations reveal
edge cases -- that's the intended workflow, not a one-time exercise.

## Running it

Requires a real provider key in `.env` (this hits the actual LLM, unlike
`backend/tests/` which mocks it).

```bash
cd backend
pip install -r requirements-dev.txt
python ../eval/run_eval.py
```

Outputs a summary to stdout and a full per-example report to
`eval_report.json` (intent accuracy, escalation accuracy, and an
LLM-as-judge score for helpfulness/tone/groundedness on every non-escalated
reply).

## What "good" looks like

- **Intent accuracy** below ~90% on this small set is worth investigating --
  it usually means the intent taxonomy or the classifier prompt needs a
  tweak, not that the dataset is wrong.
- **Escalation accuracy** is the more important number in production terms:
  a false negative here (should have escalated, didn't) is the failure mode
  that actually damages trust with customers.
- Treat the LLM-as-judge scores as a second opinion, not ground truth -- spot
  check a few `reply` fields in `eval_report.json` yourself, especially any
  the judge scored below 3.
