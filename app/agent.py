"""Claims intake: a supervisor agent with three specialists, as a LangGraph StateGraph.

  START -> load --(policy found)--> documents --> fraud     --+
                       |                    +--> coverage  --+--> supervisor -> record -> END
                       +--(refused)--> END

The document specialist runs first. The fraud and coverage specialists run in parallel after it and
join at the supervisor. The supervisor merges their findings with a source for each one, routes
flagged claims to a fraud analyst (otherwise to the adjuster), and strips any decision-like field.
Nothing in this graph approves or denies a claim.
"""

from __future__ import annotations

import operator
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.llm import SummaryModel
from app.store import Store
from app.tools import (ALL_SCOPES, REQUIRED_FIELDS, TOOL_PERMISSIONS, check_coverage, extract_fields,
                       lookup_policy, mask_sensitive, record_intake, score_fraud_signals, strip_decision_fields)


class IntakeState(TypedDict, total=False):
    insurer_id: str
    claim_id: str
    claim: dict[str, Any]
    policy: dict[str, Any]
    extracted: dict[str, Any]
    fraud: dict[str, Any]
    coverage: dict[str, Any]
    findings: list[dict[str, Any]]
    blocked_fields: list[str]
    summary: str
    route: str
    trace: Annotated[list[str], operator.add]
    result: dict[str, Any]


class ToolDenied(Exception):
    pass


class IntakeAgent:
    def __init__(self, store: Store, model: SummaryModel, settings: Settings, scopes: frozenset[str] = ALL_SCOPES) -> None:
        self._store = store
        self._model = model
        self._settings = settings
        self._scopes = frozenset(scopes)
        self._graph = self._build()

    def _call(self, tool: str) -> str:
        permission = TOOL_PERMISSIONS.get(tool)
        if permission is None or permission not in self._scopes:
            raise ToolDenied(tool)
        return f"tool:{tool}"

    # ---- nodes ----------------------------------------------------------------
    def _load(self, state: IntakeState) -> dict[str, Any]:
        trace = [self._call("lookup_policy")]
        claim = self._store.get("claim", state["claim_id"])
        if claim is None or claim["insurer_id"] != state["insurer_id"]:
            return {"trace": trace + ["deny:claim_not_found"], "result": {"status": "denied", "error": "claim not found"}}
        policy = lookup_policy(self._store, state["insurer_id"], claim["policy_id"])
        if policy is None:
            return {"claim": claim, "trace": trace + ["deny:policy_not_found"],
                    "result": {"status": "refused", "error": "no policy for this claim"}}
        return {"claim": claim, "policy": policy, "trace": trace}

    def _documents(self, state: IntakeState) -> dict[str, Any]:
        trace = [self._call("extract_fields")]
        fields: dict[str, str] = {}
        sources: dict[str, str] = {}
        for doc in state["claim"].get("documents", []):
            out = extract_fields(doc["id"], doc["text"])
            for key, value in out["fields"].items():
                fields.setdefault(key, value)
                sources.setdefault(key, out["sources"][key])
        missing = [f for f in REQUIRED_FIELDS if f not in fields]
        return {"extracted": {"fields": fields, "sources": sources, "missing": missing}, "trace": trace}

    def _fraud(self, state: IntakeState) -> dict[str, Any]:
        trace = [self._call("score_fraud_signals")]
        return {"fraud": score_fraud_signals(state["policy"], state["claim"]), "trace": trace}

    def _coverage(self, state: IntakeState) -> dict[str, Any]:
        trace = [self._call("check_coverage")]
        return {"coverage": check_coverage(state["policy"], state["claim"]), "trace": trace}

    def _supervisor(self, state: IntakeState) -> dict[str, Any]:
        # Each specialist output passes the decision-field filter before the supervisor reads it.
        fraud, blocked_f = strip_decision_fields(state["fraud"])
        coverage, blocked_c = strip_decision_fields(state["coverage"])
        blocked = sorted(set(blocked_f) | set(blocked_c))
        extracted = state["extracted"]
        findings = []
        for key in REQUIRED_FIELDS:
            if key in extracted["fields"]:
                findings.append({"specialist": "document", "finding": f"{key} = {extracted['fields'][key]}",
                                 "source": extracted["sources"][key]})
            else:
                findings.append({"specialist": "document", "finding": f"{key} missing from documents",
                                 "source": f"claim:{state['claim_id']}"})
        for source_text in coverage["sources"]:
            findings.append({"specialist": "coverage", "finding": f"covered={coverage['covered']}, payable estimate {coverage['payable_estimate']}",
                             "source": source_text})
        if fraud["signals"]:
            for signal in fraud["signals"]:
                findings.append({"specialist": "fraud", "finding": f"signal {signal['code']} (weight {signal['weight']})",
                                 "source": signal["source"]})
        else:
            findings.append({"specialist": "fraud", "finding": "no fraud signals", "source": f"claim:{state['claim_id']}"})
        route = "fraud_analyst" if fraud["score"] >= self._settings.fraud_flag_score else "adjuster"
        facts = [f"loss type {extracted['fields'].get('loss_type', 'unknown')} on {extracted['fields'].get('loss_date', 'unknown')}",
                 f"policy {'covers' if coverage['covered'] else 'does not cover'} this loss",
                 f"fraud score {fraud['score']}", f"routed to {route.replace('_', ' ')}"]
        summary = mask_sensitive(self._model.summarise(facts))
        trace = [f"blocked:{','.join(blocked)}"] if blocked else ["supervisor:merged"]
        return {"findings": findings, "route": route, "summary": summary, "blocked_fields": blocked,
                "fraud": fraud, "coverage": coverage, "trace": trace}

    def _record(self, state: IntakeState) -> dict[str, Any]:
        trace = [self._call("record_intake")]
        intake = {"summary": state["summary"], "route": state["route"], "findings": state["findings"],
                  "blocked_fields": state["blocked_fields"], "model_version": self._model.name}
        record_intake(self._store, state["insurer_id"], state["claim_id"], intake)
        return {"trace": trace, "result": {"status": "routed", **intake}}

    @staticmethod
    def _after_load(state: IntakeState) -> str:
        return "stop" if state.get("result") else "continue"

    def _build(self):
        g = StateGraph(IntakeState)
        for name, fn in (("load", self._load), ("documents", self._documents), ("fraud", self._fraud),
                         ("coverage", self._coverage), ("supervisor", self._supervisor), ("record", self._record)):
            g.add_node(name, fn)
        g.add_edge(START, "load")
        g.add_conditional_edges("load", self._after_load, {"stop": END, "continue": "documents"})
        g.add_edge("documents", "fraud")
        g.add_edge("documents", "coverage")
        g.add_edge(["fraud", "coverage"], "supervisor")
        g.add_edge("supervisor", "record")
        g.add_edge("record", END)
        return g.compile()

    def run(self, insurer_id: str, claim_id: str) -> dict[str, Any]:
        started = time.monotonic()
        try:
            out = self._graph.invoke({"insurer_id": insurer_id, "claim_id": claim_id, "trace": []})
        except ToolDenied as exc:
            return {"status": "denied", "error": f"tool not granted: {exc}", "trace": [f"denied:{exc}"], "elapsed_s": 0.0}
        except Exception as exc:  # reported as failed, never as routed
            return {"status": "failed", "error": f"{type(exc).__name__}", "trace": [], "elapsed_s": round(time.monotonic() - started, 3)}
        result = out["result"]
        return {**result, "trace": out["trace"], "elapsed_s": round(time.monotonic() - started, 3)}
