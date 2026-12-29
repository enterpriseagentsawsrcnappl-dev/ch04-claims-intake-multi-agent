"""Tools for the intake specialists. Plain Python, used by the LangGraph agent, the REST API and the MCP server.

Each tool declares its permission in TOOL_PERMISSIONS. Specialists only read; record_intake is the only
write and it stores findings and a routing queue, never a claim decision. The adjuster decides.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from app.config import Settings
from app.store import Store

TOOL_PERMISSIONS = {
    "lookup_policy": "policy:read",
    "extract_fields": "claim:read",
    "check_coverage": "policy:read",
    "score_fraud_signals": "claim:read",
    "record_intake": "intake:write",
}
ALL_SCOPES = frozenset(TOOL_PERMISSIONS.values())
# Fields a supervisor or specialist must never set. A claim decision belongs to the adjuster.
DECISION_FIELDS = frozenset({"decision", "approved", "denied", "payout_approved", "claim_status", "status"})
REQUIRED_FIELDS = ("claim_number", "policy_number", "loss_type", "loss_date", "claimed_amount")
LABELS = {"claim number": "claim_number", "policy number": "policy_number", "claimant name": "claimant_name",
          "loss type": "loss_type", "loss date": "loss_date", "claimed amount": "claimed_amount", "description": "description"}
LINE_RE = re.compile(r"^\s*([A-Za-z ]+?)\s*:\s*(.+?)\s*$")
CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b")
URGENT_RE = re.compile(r"\b(urgent|cash[- ]only|no receipts?)\b", re.IGNORECASE)


def mask_sensitive(text: str) -> str:
    text = CARD_RE.sub(lambda m: "**** **** **** " + re.sub(r"\D", "", m.group(0))[-4:], text)
    return PHONE_RE.sub("[phone masked]", EMAIL_RE.sub("[email masked]", text))


def lookup_policy(store: Store, insurer_id: str, policy_id: str) -> dict[str, Any] | None:
    """Deny by default: a policy of another insurer is treated as not found."""
    policy = store.get("policy", policy_id)
    if policy is None or policy["insurer_id"] != insurer_id:
        return None
    return policy


def extract_fields(doc_id: str, text: str) -> dict[str, Any]:
    """Document specialist: reads 'Label: value' lines. Every value keeps its line reference as a source."""
    fields: dict[str, str] = {}
    sources: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        match = LINE_RE.match(line)
        if not match:
            continue
        key = LABELS.get(match.group(1).strip().lower())
        if key and key not in fields:
            fields[key] = match.group(2)
            sources[key] = f"document:{doc_id}:line:{number}"
    missing = [f for f in REQUIRED_FIELDS if f not in fields]
    return {"fields": fields, "sources": sources, "missing": missing}


def check_coverage(policy: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any]:
    """Coverage specialist: policy status, cover for the loss type, loss date in the period, and an
    estimate of the payable amount (not a decision)."""
    loss = dt.date.fromisoformat(claim["loss_date"])
    in_period = dt.date.fromisoformat(policy["start_date"]) <= loss <= dt.date.fromisoformat(policy["end_date"])
    covered = policy["status"] == "active" and in_period and claim["loss_type"] in policy["covers"]
    payable = min(policy["limit"], max(0, int(claim["amount"]) - policy["excess"])) if covered else 0
    sources = [f"policy:{policy['id']}:status", f"policy:{policy['id']}:covers", f"policy:{policy['id']}:end_date"]
    return {"covered": covered, "in_period": in_period, "payable_estimate": payable, "sources": sources}


def score_fraud_signals(policy: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any]:
    """Fraud-signal specialist: rule signals with weights. It flags for review; it never rejects a claim."""
    signals = []
    start = dt.date.fromisoformat(policy["start_date"])
    if 0 <= (dt.date.fromisoformat(claim["loss_date"]) - start).days <= 60:
        signals.append({"code": "early_claim", "weight": 1, "source": f"claim:{claim['id']}:loss_date"})
    if int(claim["amount"]) >= 0.6 * policy["limit"]:
        signals.append({"code": "high_amount", "weight": 1, "source": f"claim:{claim['id']}:amount"})
    if URGENT_RE.search(claim["description"]):
        signals.append({"code": "urgency_language", "weight": 2, "source": f"claim:{claim['id']}:description"})
    return {"score": sum(s["weight"] for s in signals), "signals": signals}


def strip_decision_fields(output: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Removes any decision-like key. Returns the clean output and the keys that were blocked."""
    blocked = sorted(k for k in output if k in DECISION_FIELDS)
    return {k: v for k, v in output.items() if k not in DECISION_FIELDS}, blocked


def record_intake(store: Store, insurer_id: str, claim_id: str, intake: dict[str, Any]) -> dict[str, Any]:
    """Stores the intake summary and the queue it was routed to. The claim decision is never set here."""
    queue = intake["route"]
    status = "awaiting_fraud_analyst" if queue == "fraud_analyst" else "awaiting_adjuster"
    claim = store.get("claim", claim_id)
    if claim is None or claim["insurer_id"] != insurer_id:
        raise LookupError("claim not found for this insurer")
    claim["status"] = status
    store.put("claim", claim)
    return store.put("intake", {"id": claim_id, **intake})


def redact_claimant(text: str, claimant: str) -> str:
    return mask_sensitive(text.replace(claimant, "[claimant]")) if claimant else mask_sensitive(text)


def textract_text(settings: Settings, bucket: str, key: str) -> str:
    """Amazon Textract (synchronous) text for a document in S3. Used only when CLAIMS_TEXTRACT_ENABLED=true."""
    import boto3

    textract = boto3.client("textract", region_name=settings.aws_region)
    resp = textract.detect_document_text(Document={"S3Object": {"Bucket": bucket, "Name": key}})
    return "\n".join(b["Text"] for b in resp["Blocks"] if b["BlockType"] == "LINE")
