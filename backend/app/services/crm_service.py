"""
Mock CRM adapter.

In a real deployment this module is the only thing that would change to
point at Salesforce/Zendesk/Shopify/etc. -- everything upstream (the intent
classifier, the response generator) talks to `CRMService`, never to the raw
JSON file, so swapping the data source later is a one-file change.
"""
import json
from pathlib import Path
from typing import Optional

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_crm.json"


class CRMService:
    def __init__(self) -> None:
        with open(_DATA_PATH, encoding="utf-8") as f:
            self._db = json.load(f)

    def get_account(self, email: Optional[str]) -> Optional[dict]:
        if not email:
            return None
        return self._db["accounts"].get(email.lower().strip())

    def get_order(self, email: Optional[str], order_id: str) -> Optional[dict]:
        account = self.get_account(email)
        if not account:
            return None
        for order in account["orders"]:
            if order["order_id"].lower() == order_id.lower():
                return order
        return None


# Module-level singleton -- the mock data is read-only and tiny, no reason to
# re-parse the JSON file on every request.
crm_service = CRMService()
