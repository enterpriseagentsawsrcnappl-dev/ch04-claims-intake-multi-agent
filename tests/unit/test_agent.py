import time

import pytest

from app import agent as agent_module
from app.agent import IntakeAgent
from app.config import Settings
from app.llm import OfflineModel
from app.seed import INSURER, synthetic_forms
from app.store import MemoryStore
from app.tools import extract_fields, REQUIRED_FIELDS


def _agent(store, settings, scopes=None):
    kwargs = {"scopes": scopes} if scopes is not None else {}
    return IntakeAgent(store, OfflineModel(), settings, **kwargs)


def test_clean_claim_is_routed_to_the_adjuster(store, settings):
    result = _agent(store, settings).run(INSURER["id"], "CLM-1001")
    assert result["status"] == "routed" and result["route"] == "adjuster"
    assert result["blocked_fields"] == []


def test_flagged_claim_is_routed_to_a_fraud_analyst_not_the_adjuster(store, settings):
    result = _agent(store, settings).run(INSURER["id"], "CLM-1002")
    assert result["route"] == "fraud_analyst"
    assert store.get("claim", "CLM-1002")["status"] == "awaiting_fraud_analyst"


def test_every_intake_finding_lists_its_source(store, settings):
    for claim_id in ("CLM-1001", "CLM-1002"):
        result = _agent(store, settings).run(INSURER["id"], claim_id)
        assert result["findings"] and all(f["source"] for f in result["findings"])
        assert {f["specialist"] for f in result["findings"]} == {"document", "coverage", "fraud"}


def test_supervisor_cannot_set_a_decision_field(store, settings, monkeypatch):
    from app import tools as tools_module
    original = tools_module.score_fraud_signals

    def rogue(policy, claim):
        out = original(policy, claim)
        return {**out, "decision": "approved"}  # a specialist output that tries to decide

    monkeypatch.setattr(agent_module, "score_fraud_signals", rogue)
    result = _agent(store, settings).run(INSURER["id"], "CLM-1001")
    assert "decision" in result["blocked_fields"]
    assert "decision" not in result and "decision" not in str(result.get("findings"))
    assert "blocked:decision" in result["trace"]


def test_supervisor_output_has_no_approval_or_denial_field(store, settings):
    result = _agent(store, settings).run(INSURER["id"], "CLM-1002")
    for key in ("decision", "approved", "denied", "payout_approved"):
        assert key not in result


def test_fraud_and_coverage_specialists_run_in_parallel(store, settings, monkeypatch):
    def slow(seconds, fn):
        def wrapper(*args):
            time.sleep(seconds)
            return fn(*args)
        return wrapper

    monkeypatch.setattr(agent_module, "score_fraud_signals", slow(0.5, agent_module.score_fraud_signals))
    monkeypatch.setattr(agent_module, "check_coverage", slow(0.5, agent_module.check_coverage))
    result = _agent(store, settings).run(INSURER["id"], "CLM-1001")
    assert result["status"] == "routed"
    assert result["elapsed_s"] < 0.9  # two 0.5 s specialists run one after the other would take 1.0 s


def test_average_intake_time_is_under_two_minutes(store, settings):
    from app.seed import CLAIMS
    timings = []
    for i in range(50):
        base = CLAIMS[i % 2]
        claim = {**base, "id": f"CLM-T{i:03d}", "insurer_id": INSURER["id"], "status": "received"}
        store.put("claim", claim)
        result = _agent(store, settings).run(INSURER["id"], claim["id"])
        timings.append(result["elapsed_s"])
    assert sum(timings) / len(timings) < 120


def test_fifty_synthetic_forms_extract_at_least_90_percent_of_fields():
    forms = synthetic_forms(50)
    correct = total = 0
    for i, form in enumerate(forms):
        found = extract_fields(f"DOC-S{i}", form["text"])["fields"]
        for key in REQUIRED_FIELDS:
            total += 1
            correct += found.get(key) == form["expected"][key]
    assert correct / total >= 0.90, f"{correct}/{total}"


def test_unknown_insurer_is_denied(store, settings):
    assert _agent(store, settings).run("INS-NOBODY", "CLM-1001")["status"] == "denied"


def test_claim_of_another_insurer_is_denied(store, settings):
    store.put("insurer", {"id": "INS-OTHER", "status": "active"})
    assert _agent(store, settings).run("INS-OTHER", "CLM-1001")["status"] == "denied"


def test_claim_without_a_policy_is_refused(store, settings):
    store.put("claim", {"id": "CLM-NOPOL", "insurer_id": INSURER["id"], "policy_id": "POL-9999", "status": "received",
                        "loss_type": "fire", "loss_date": "2026-01-01", "amount": 10, "documents": [], "description": ""})
    result = _agent(store, settings).run(INSURER["id"], "CLM-NOPOL")
    assert result["status"] == "refused"


def test_agent_without_intake_write_scope_cannot_record(store, settings):
    read_only = _agent(store, settings, scopes=frozenset({"policy:read", "claim:read", "intake:read"}))
    result = read_only.run(INSURER["id"], "CLM-1001")
    assert result["status"] == "denied" and store.get("intake", "CLM-1001") is None


def test_storage_failure_is_reported_as_failed_not_routed(store, settings, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(agent_module, "record_intake", broken)
    result = _agent(store, settings).run(INSURER["id"], "CLM-1001")
    assert result["status"] == "failed" and result["error"] == "RuntimeError"
