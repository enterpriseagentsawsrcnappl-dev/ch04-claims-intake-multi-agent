from app.seed import synthetic_forms
from app.tools import (check_coverage, extract_fields, lookup_policy, mask_sensitive, record_intake,
                       score_fraud_signals, strip_decision_fields)
from app.seed import INSURER, POLICIES

POLICY = POLICIES[0]
CLEAN = {"id": "CLM-X", "loss_type": "collision", "loss_date": "2026-03-10", "amount": 2400, "description": "bumper"}
URGENT = {"id": "CLM-Y", "loss_type": "theft", "loss_date": "2025-01-20", "amount": 9800,
          "description": "Urgent cash-only payout requested, no receipts available."}


def test_extract_reads_fields_and_keeps_the_line_as_source():
    out = extract_fields("DOC-1", "Claim number: CLM-1\nLoss type: water\n")
    assert out["fields"] == {"claim_number": "CLM-1", "loss_type": "water"}
    assert out["sources"]["loss_type"] == "document:DOC-1:line:2"


def test_extract_reports_missing_required_fields():
    assert "claimed_amount" in extract_fields("DOC-2", "Loss type: fire")["missing"]


def test_policy_of_another_insurer_is_not_found(store):
    assert lookup_policy(store, INSURER["id"], "POL-2001") is not None
    assert lookup_policy(store, "INS-OTHER", "POL-2001") is None


def test_active_policy_covers_a_collision_in_period():
    cover = check_coverage(POLICY, CLEAN)
    assert cover["covered"] and cover["in_period"] and cover["payable_estimate"] == 2150


def test_lapsed_policy_covers_nothing():
    lapsed = POLICIES[1]
    assert check_coverage(lapsed, {**CLEAN, "loss_type": "water", "loss_date": "2023-06-01"})["covered"] is False


def test_payable_estimate_is_capped_at_the_limit():
    assert check_coverage(POLICY, {**CLEAN, "amount": 90000})["payable_estimate"] == POLICY["limit"]


def test_urgent_cash_claim_scores_fraud_signals_and_clean_claim_scores_none():
    urgent = score_fraud_signals(POLICY, URGENT)
    assert urgent["score"] == 4 and {s["code"] for s in urgent["signals"]} == {"early_claim", "high_amount", "urgency_language"}
    assert score_fraud_signals(POLICY, CLEAN)["score"] == 0


def test_decision_fields_are_stripped_and_reported():
    clean, blocked = strip_decision_fields({"route": "adjuster", "decision": "approved", "approved": True})
    assert clean == {"route": "adjuster"} and blocked == ["approved", "decision"]


def test_mask_removes_card_and_email():
    text = mask_sensitive("pay 4111 1111 1111 1111 to claimant@example.com")
    assert "4111 1111 1111 1111" not in text and "claimant@example.com" not in text


def test_record_intake_sets_a_queue_status_and_no_decision(store):
    intake = {"summary": "s", "route": "fraud_analyst", "findings": [], "blocked_fields": [], "model_version": "m"}
    record_intake(store, INSURER["id"], "CLM-1002", intake)
    assert store.get("claim", "CLM-1002")["status"] == "awaiting_fraud_analyst"
    assert "decision" not in store.get("claim", "CLM-1002")


def test_synthetic_forms_extract_with_known_values():
    forms = synthetic_forms(3)
    assert extract_fields("DOC-S", forms[0]["text"])["fields"]["claim_number"] == forms[0]["expected"]["claim_number"]
