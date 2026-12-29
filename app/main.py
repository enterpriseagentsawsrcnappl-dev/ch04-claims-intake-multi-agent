"""HTTP API for the claims intake team. Swagger UI at /docs, OpenAPI at /openapi.json.

The insurer comes from the X-Account-Id header set by the gateway, never from the body.
Claims are routed to a fraud analyst or to an adjuster; no endpoint approves or denies a claim.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mcp_server
from app import tools as claims_tools
from app.agent import IntakeAgent
from app.config import Settings, get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store

app = FastAPI(
    title="Insurance Claims Intake with Specialist Agents (ch04)",
    version="0.1.0",
    description="A supervisor agent with document, fraud-signal and coverage specialists prepares one intake "
                "summary per claim with sources, and routes it. It never approves or denies. "
                "PRD: PRD-CH04-CLAIMS-INTAKE-MULTI-AGENT.",
)


class ErrorOut(BaseModel):
    code: str
    message: str


class DocumentIn(BaseModel):
    id: str = Field(min_length=1, max_length=40, examples=["DOC-NEW-1"])
    text: str = Field(min_length=1, max_length=20000, description="Form text, one 'Label: value' per line.")


class ClaimIn(BaseModel):
    policy_id: str = Field(min_length=1, max_length=40, examples=["POL-2001"])
    claimant: str = Field(min_length=1, max_length=120, examples=["Sample Claimant C"])
    loss_type: Literal["collision", "water", "theft", "fire"]
    loss_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", examples=["2026-05-02"])
    amount: int = Field(ge=0, le=10_000_000)
    description: str = Field(default="", max_length=2000)
    documents: list[DocumentIn] = Field(default_factory=list, max_length=10)


class ClaimOut(BaseModel):
    id: str
    policy_id: str
    loss_type: str
    loss_date: str
    amount: int
    status: str = Field(description="received, awaiting_fraud_analyst or awaiting_adjuster")


class ExtractIn(BaseModel):
    doc_id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=20000)


class ExtractOut(BaseModel):
    fields: dict[str, str]
    sources: dict[str, str]
    missing: list[str]


class FindingOut(BaseModel):
    specialist: str
    finding: str
    source: str = Field(description="Where the finding comes from: a document line, a policy field or a claim field.")


class IntakeOut(BaseModel):
    status: str
    route: str | None = None
    summary: str | None = None
    findings: list[FindingOut] = []
    blocked_fields: list[str] = []
    trace: list[str] = Field(default_factory=list)
    elapsed_s: float | None = None
    error: str | None = None


_state: dict[str, Any] = {}


def get_store() -> Store:
    return _state["store"]


def get_insurer_id(request: Request) -> str:
    insurer_id = request.headers.get("X-Account-Id")
    if not insurer_id:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Account-Id header is required"})
    insurer = get_store().get("insurer", insurer_id)
    if insurer is None or insurer.get("status") != "active":
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "insurer is not allowed"})
    return insurer_id


def _claim_out(c: dict[str, Any]) -> ClaimOut:
    return ClaimOut(id=c["id"], policy_id=c["policy_id"], loss_type=c["loss_type"], loss_date=c["loss_date"],
                    amount=c["amount"], status=c["status"])


@app.on_event("startup")
def startup() -> None:
    settings: Settings = get_settings()
    store = build_store(settings.database_url)
    seed(store)
    model = build_model(settings)
    _state.update(store=store, settings=settings, model=model)
    mcp_server.bind(store, model, settings)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"code": "validation_error", "message": "request body is invalid"})


@app.get("/health/live", tags=["health"], summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Readiness probe")
def ready() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "model": settings.model_provider, "store": "postgres" if settings.database_url else "memory"}


@app.get("/v1/policies/{policy_id}", tags=["policies"], summary="A policy of the verified insurer",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def policy(policy_id: str, insurer_id: str = Depends(get_insurer_id)) -> dict[str, Any]:
    found = claims_tools.lookup_policy(get_store(), insurer_id, policy_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "policy not found"})
    return {k: found[k] for k in ("id", "status", "start_date", "end_date", "covers", "limit", "excess")}


@app.post("/v1/documents/extract", response_model=ExtractOut, tags=["documents"],
          summary="Document specialist: extract claim fields from form text",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def extract(body: ExtractIn, insurer_id: str = Depends(get_insurer_id)) -> ExtractOut:
    out = claims_tools.extract_fields(body.doc_id, body.text)
    return ExtractOut(**out)


@app.post("/v1/claims", response_model=ClaimOut, status_code=201, tags=["claims"],
          summary="Submit a claim with its documents",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def submit_claim(body: ClaimIn, insurer_id: str = Depends(get_insurer_id)) -> ClaimOut:
    if claims_tools.lookup_policy(get_store(), insurer_id, body.policy_id) is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "policy not found"})
    claim_id = f"CLM-{uuid.uuid4().hex[:8].upper()}"
    record = get_store().put("claim", {
        "id": claim_id, "insurer_id": insurer_id, "policy_id": body.policy_id, "claimant": body.claimant,
        "loss_type": body.loss_type, "loss_date": body.loss_date, "amount": body.amount,
        "description": body.description, "status": "received",
        "documents": [d.model_dump() for d in body.documents]})
    return _claim_out(record)


@app.get("/v1/claims", response_model=list[ClaimOut], tags=["claims"], summary="Claims of the verified insurer",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def list_claims(insurer_id: str = Depends(get_insurer_id)) -> list[ClaimOut]:
    return [_claim_out(c) for c in get_store().list("claim") if c["insurer_id"] == insurer_id]


@app.get("/v1/claims/{claim_id}", response_model=ClaimOut, tags=["claims"], summary="One claim of the verified insurer",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def get_claim(claim_id: str, insurer_id: str = Depends(get_insurer_id)) -> ClaimOut:
    c = get_store().get("claim", claim_id)
    if c is None or c["insurer_id"] != insurer_id:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "claim not found"})
    return _claim_out(c)


@app.post("/v1/claims/{claim_id}/intake", response_model=IntakeOut, tags=["intake"],
          summary="Run the intake team: findings with sources, a summary and a routing queue",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut},
                     422: {"model": ErrorOut}, 500: {"model": ErrorOut}})
def run_intake(claim_id: str, insurer_id: str = Depends(get_insurer_id)) -> IntakeOut:
    agent = IntakeAgent(get_store(), _state["model"], _state["settings"])
    result = agent.run(insurer_id, claim_id)
    if result["status"] == "denied":
        raise HTTPException(status_code=404 if "not found" in result.get("error", "") else 403,
                            detail={"code": "denied", "message": result.get("error", "denied")})
    if result["status"] == "refused":
        raise HTTPException(status_code=422, detail={"code": "refused", "message": result.get("error", "refused")})
    if result["status"] == "failed":
        raise HTTPException(status_code=500, detail={"code": "intake_failed", "message": result.get("error", "failed")})
    return IntakeOut(**{**result, "findings": [FindingOut(**f) for f in result["findings"]]})


@app.get("/v1/claims/{claim_id}/intake", response_model=IntakeOut, tags=["intake"],
         summary="The stored intake for a claim",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def get_intake(claim_id: str, insurer_id: str = Depends(get_insurer_id)) -> IntakeOut:
    c = get_store().get("claim", claim_id)
    stored = get_store().get("intake", claim_id) if c and c["insurer_id"] == insurer_id else None
    if stored is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no intake for this claim"})
    return IntakeOut(status="routed", route=stored["route"], summary=stored["summary"],
                     findings=[FindingOut(**f) for f in stored["findings"]],
                     blocked_fields=stored["blocked_fields"], trace=[])


@app.get("/v1/queues/{queue}", response_model=list[ClaimOut], tags=["queues"],
         summary="Claims waiting for a fraud analyst or an adjuster",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def queue(queue: Literal["fraud_analyst", "adjuster"], insurer_id: str = Depends(get_insurer_id)) -> list[ClaimOut]:
    wanted = "awaiting_fraud_analyst" if queue == "fraud_analyst" else "awaiting_adjuster"
    return [_claim_out(c) for c in get_store().list("claim") if c["insurer_id"] == insurer_id and c["status"] == wanted]
