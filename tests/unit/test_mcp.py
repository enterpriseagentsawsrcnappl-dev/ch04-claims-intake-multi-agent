import asyncio

from app import mcp_server


def _call(name, args):
    return asyncio.run(mcp_server.mcp.call_tool(name, args))


def test_mcp_exposes_extraction_lookup_and_intake_but_no_decision_tool():
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert names == {"document.extract", "policy.lookup", "claim.intake"}


def test_mcp_intake_runs_on_the_bound_store(store, settings):
    from app.llm import OfflineModel
    mcp_server.bind(store, OfflineModel(), settings)
    assert "routed" in str(_call("claim.intake", {"insurer_id": "INS-SYNTH-01", "claim_id": "CLM-1001"}))


def test_mcp_policy_lookup_respects_the_insurer(store, settings):
    from app.llm import OfflineModel
    mcp_server.bind(store, OfflineModel(), settings)
    assert "POL-2001" in str(_call("policy.lookup", {"insurer_id": "INS-SYNTH-01", "policy_id": "POL-2001"}))
    assert "None" in str(_call("policy.lookup", {"insurer_id": "INS-OTHER", "policy_id": "POL-2001"}))
