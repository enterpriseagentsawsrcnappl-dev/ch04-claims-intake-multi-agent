"""MCP server exposing the intake specialists (Model Context Protocol, FastMCP).

Run over stdio for an MCP client:  python -m app.mcp_server
Approving or denying a claim is not exposed: no tool here sets a decision. The insurer id is the one
the host verified; every tool checks that the claim or policy belongs to it.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from app import tools as claims_tools
from app.agent import IntakeAgent
from app.config import Settings, get_settings
from app.llm import SummaryModel, build_model
from app.store import Store, build_store

mcp = FastMCP("claims-intake")
_ctx: dict[str, Any] = {}


def bind(store: Store, model: SummaryModel, settings: Settings) -> None:
    _ctx.update(store=store, model=model, settings=settings)


def _ensure() -> None:
    if "store" not in _ctx:
        settings = get_settings()
        bind(build_store(settings.database_url), build_model(settings), settings)


@mcp.tool(name="document.extract")
def document_extract(doc_id: str, text: str) -> dict[str, Any]:
    """Extract the claim form fields from a document's text. Each field keeps its line as a source."""
    _ensure()
    return claims_tools.extract_fields(doc_id, text)


@mcp.tool(name="policy.lookup")
def policy_lookup(insurer_id: str, policy_id: str) -> dict[str, Any] | None:
    """A policy of the verified insurer, or None."""
    _ensure()
    return claims_tools.lookup_policy(_ctx["store"], insurer_id, policy_id)


@mcp.tool(name="claim.intake")
def claim_intake(insurer_id: str, claim_id: str) -> dict[str, Any]:
    """Run the intake team on a claim. Returns the summary, findings with sources and the queue."""
    _ensure()
    return IntakeAgent(_ctx["store"], _ctx["model"], _ctx["settings"]).run(insurer_id, claim_id)


if __name__ == "__main__":
    mcp.run()
