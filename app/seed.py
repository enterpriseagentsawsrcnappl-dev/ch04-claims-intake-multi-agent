"""Demo data: a synthetic insurer, synthetic policies and synthetic claims. No real policyholders.

Documents are plain text forms ("Label: value" lines), the shape the document specialist reads.
"""

from __future__ import annotations

from app.store import Store

INSURER = {"id": "INS-SYNTH-01", "name": "Synthetic Mutual (demo)", "status": "active"}

POLICIES = [
    {"id": "POL-2001", "insurer_id": INSURER["id"], "status": "active", "start_date": "2025-01-01",
     "end_date": "2027-01-01", "covers": ["collision", "water", "theft", "fire"], "limit": 15000, "excess": 250},
    {"id": "POL-2002", "insurer_id": INSURER["id"], "status": "lapsed", "start_date": "2023-01-01",
     "end_date": "2024-01-01", "covers": ["water"], "limit": 5000, "excess": 100},
]


def form_text(claim_id: str, loss_type: str, loss_date: str, amount: int, description: str, policy_id: str,
              claimant: str = "Sample Claimant") -> str:
    return (f"Claim number: {claim_id}\nPolicy number: {policy_id}\nClaimant name: {claimant}\n"
            f"Loss type: {loss_type}\nLoss date: {loss_date}\nClaimed amount: {amount}\nDescription: {description}\n")


CLAIMS = [
    {"id": "CLM-1001", "policy_id": "POL-2001", "claimant": "Sample Claimant A", "loss_type": "collision",
     "loss_date": "2026-03-10", "amount": 2400, "description": "Rear bumper damaged in a car park, photos attached."},
    {"id": "CLM-1002", "policy_id": "POL-2001", "claimant": "Sample Claimant B", "loss_type": "theft",
     "loss_date": "2025-01-20", "amount": 9800, "description": "Urgent cash-only payout requested, no receipts available."},
]


def seed(store: Store) -> None:
    if store.get("insurer", INSURER["id"]) is not None:
        return
    store.put("insurer", INSURER)
    for policy in POLICIES:
        store.put("policy", policy)
    for claim in CLAIMS:
        store.put("claim", {**claim, "insurer_id": INSURER["id"], "status": "received",
                            "documents": [{"id": f"DOC-{claim['id']}", "text": form_text(
                                claim["id"], claim["loss_type"], claim["loss_date"], claim["amount"],
                                claim["description"], claim["policy_id"], claim["claimant"])}]})


def synthetic_forms(n: int) -> list[dict]:
    """n synthetic forms with known field values, used to measure extraction accuracy."""
    types = ["collision", "water", "theft", "fire"]
    forms = []
    for i in range(1, n + 1):
        expected = {"claim_number": f"CLM-S{i:04d}", "policy_number": "POL-2001", "loss_type": types[i % 4],
                    "loss_date": f"2026-0{1 + i % 9}-{10 + i % 15:02d}", "claimed_amount": str(500 * i)}
        text = (f"Claim number: {expected['claim_number']}\nPolicy number: {expected['policy_number']}\n"
                f"Loss type: {expected['loss_type']}\nLoss date: {expected['loss_date']}\n"
                f"Claimed amount: {expected['claimed_amount']}\nDescription: synthetic form {i}\n")
        forms.append({"expected": expected, "text": text})
    return forms
