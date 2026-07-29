"""
Evaluation harness.

Three things get checked against `eval_dataset.jsonl`:

1. Intent accuracy       -- did the classifier pick the labeled intent?
2. Escalation correctness -- did the pipeline escalate exactly when the
                              dataset says it should?
3. Response quality       -- for turns that were NOT escalated, an
                              LLM-as-judge call rates the drafted reply on
                              helpfulness, tone, and groundedness (1-5 each).

This is intentionally run against the *real* configured provider (Groq/
OpenAI) rather than mocks -- unlike the unit tests in backend/tests, the
point of an eval run is to catch regressions in actual model behaviour, not
just in our own code. Requires a real API key in .env.

Usage:
    cd backend && python ../eval/run_eval.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.agents.orchestrator import handle_turn  # noqa: E402
from app.services.llm_provider import chat_completion  # noqa: E402

DATASET_PATH = Path(__file__).parent / "eval_dataset.jsonl"
REPORT_PATH = Path(__file__).parent / "eval_report.json"

_JUDGE_PROMPT = """You are grading a customer support agent's reply. Score it 1-5 on each axis.
Customer message: {message}
Agent reply: {reply}

Respond with ONLY JSON: {{"helpfulness": <1-5>, "tone": <1-5>, "groundedness": <1-5>, "notes": "<one sentence>"}}
"""


async def judge_response(message: str, reply: str) -> dict:
    result = await chat_completion(
        messages=[{"role": "user", "content": _JUDGE_PROMPT.format(message=message, reply=reply)}],
        temperature=0.0,
        json_mode=True,
    )
    try:
        return json.loads(result.content)
    except json.JSONDecodeError:
        return {"helpfulness": None, "tone": None, "groundedness": None, "notes": "judge_parse_failure"}


async def run() -> None:
    examples = [json.loads(line) for line in DATASET_PATH.read_text().splitlines() if line.strip()]

    results = []
    intent_correct = 0
    escalation_correct = 0

    for ex in examples:
        turn = await handle_turn(ex["message"], ex.get("customer_email"))

        intent_ok = turn.intent.intent == ex["expected_intent"]
        escalation_ok = turn.escalated == ex["expected_escalated"]
        intent_correct += int(intent_ok)
        escalation_correct += int(escalation_ok)

        judge = None
        if not turn.escalated:
            judge = await judge_response(ex["message"], turn.reply)

        results.append({
            "message": ex["message"],
            "expected_intent": ex["expected_intent"],
            "actual_intent": turn.intent.intent,
            "intent_correct": intent_ok,
            "expected_escalated": ex["expected_escalated"],
            "actual_escalated": turn.escalated,
            "escalation_correct": escalation_ok,
            "escalation_reason": turn.escalation_reason,
            "reply": turn.reply,
            "trace_id": turn.trace_id,
            "cost_usd": turn.total_cost_usd,
            "latency_ms": turn.total_latency_ms,
            "judge": judge,
        })

    n = len(examples)
    report = {
        "n_examples": n,
        "intent_accuracy": round(intent_correct / n, 3),
        "escalation_accuracy": round(escalation_correct / n, 3),
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 6),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in results) / n, 1),
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2))

    print(f"\nEvaluated {n} examples")
    print(f"  Intent accuracy:      {report['intent_accuracy']:.1%}")
    print(f"  Escalation accuracy:  {report['escalation_accuracy']:.1%}")
    print(f"  Total cost:           ${report['total_cost_usd']:.5f}")
    print(f"  Avg latency:          {report['avg_latency_ms']} ms")
    print(f"\nFull report written to {REPORT_PATH}")

    failures = [r for r in results if not r["intent_correct"] or not r["escalation_correct"]]
    if failures:
        print(f"\n{len(failures)} example(s) need a look:")
        for f in failures:
            print(f"  - \"{f['message'][:60]}...\" "
                  f"intent={f['actual_intent']} (expected {f['expected_intent']}), "
                  f"escalated={f['actual_escalated']} (expected {f['expected_escalated']})")


if __name__ == "__main__":
    asyncio.run(run())
