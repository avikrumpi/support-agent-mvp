"""
Synthetic CRM data generator.

Regenerates `mock_crm.json` with a richer account roster than the original
three hand-written demo accounts (which are kept, unchanged, since the
README's "try it" walkthrough and the eval dataset reference them by name).
The additional accounts are deterministic (seeded) so re-running this
script doesn't churn the fixture data on every commit, and cover a spread
of plan tiers and order statuses (delayed, delivered, processing, shipped,
cancelled) so the CRM-grounding agent and the demo have more than one
"shape" of account to react to.

None of this is real customer data -- it's templated/randomized locally,
which sidesteps any confidentiality/licensing concern with using real CRM
records in a public demo repo.

Usage:
    cd backend && python -m app.data.generate_mock_crm
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

random.seed(11)

OUT_PATH = Path(__file__).parent / "mock_crm.json"

# The three original accounts referenced by name in README.md and
# eval_dataset.jsonl -- kept verbatim so existing docs/eval rows still work.
_ORIGINAL_ACCOUNTS = {
    "amara.olusanya@example.com": {
        "name": "Amara Olusanya", "plan": "Pro", "member_since": "2023-02-11",
        "orders": [
            {"order_id": "ORD-10021", "item": "Wireless Keyboard", "status": "shipped", "eta": "2026-07-29"},
            {"order_id": "ORD-10098", "item": "USB-C Hub", "status": "delivered", "eta": "2026-07-20"},
        ],
    },
    "j.tanaka@example.com": {
        "name": "Junichi Tanaka", "plan": "Basic", "member_since": "2024-11-03",
        "orders": [
            {"order_id": "ORD-11054", "item": "Noise-Cancelling Headphones", "status": "processing", "eta": "2026-08-02"},
        ],
    },
    "priya.desai@example.com": {
        "name": "Priya Desai", "plan": "Enterprise", "member_since": "2021-06-30",
        "orders": [
            {"order_id": "ORD-09873", "item": "Laptop Stand", "status": "delayed", "eta": "2026-08-10"},
        ],
    },
}

_FIRST_NAMES = ["Diego", "Fatima", "Lena", "Kwame", "Mei", "Oliver", "Sofia", "Aroha", "Noah", "Ingrid"]
_LAST_NAMES = ["Torres", "Al-Sayed", "Novak", "Mensah", "Zhang", "Bennett", "Ricci", "Wiremu", "Klein", "Berg"]
_PLANS = ["Basic", "Pro", "Pro", "Enterprise"]  # weighted toward Pro, matching a typical funnel
_ITEMS = [
    "Wireless Mouse", "27-inch Monitor", "Mechanical Keyboard", "Webcam 1080p", "Laptop Sleeve",
    "Portable SSD 1TB", "Bluetooth Speaker", "Ergonomic Chair Cushion", "Docking Station", "Power Bank 20000mAh",
]
_STATUSES = ["processing", "shipped", "delivered", "delayed", "cancelled"]


def _random_date(days_back_min: int, days_back_max: int) -> str:
    today = dt.date.today()
    delta = random.randint(days_back_min, days_back_max)
    return (today - dt.timedelta(days=delta)).isoformat()


def _random_future_date(days_ahead_max: int = 14) -> str:
    today = dt.date.today()
    delta = random.randint(-3, days_ahead_max)  # a few "eta" dates intentionally in the past (delayed orders)
    return (today + dt.timedelta(days=delta)).isoformat()


def generate_synthetic_accounts(n: int, start_order_seq: int = 12000) -> dict:
    accounts = {}
    order_seq = start_order_seq
    for i in range(n):
        first, last = _FIRST_NAMES[i % len(_FIRST_NAMES)], _LAST_NAMES[i % len(_LAST_NAMES)]
        email = f"{first.lower()}.{last.lower()}@example.com"
        n_orders = random.randint(1, 3)
        orders = []
        for _ in range(n_orders):
            order_seq += 1
            orders.append({
                "order_id": f"ORD-{order_seq}",
                "item": random.choice(_ITEMS),
                "status": random.choice(_STATUSES),
                "eta": _random_future_date(),
            })
        accounts[email] = {
            "name": f"{first} {last}",
            "plan": random.choice(_PLANS),
            "member_since": _random_date(60, 1400),
            "orders": orders,
        }
    return accounts


def build_full_dataset(n_synthetic: int = 7) -> dict:
    accounts = dict(_ORIGINAL_ACCOUNTS)
    accounts.update(generate_synthetic_accounts(n_synthetic))
    return {"accounts": accounts}


if __name__ == "__main__":
    dataset = build_full_dataset()
    OUT_PATH.write_text(json.dumps(dataset, indent=2) + "\n")
    print(f"Wrote {len(dataset['accounts'])} accounts to {OUT_PATH}")
