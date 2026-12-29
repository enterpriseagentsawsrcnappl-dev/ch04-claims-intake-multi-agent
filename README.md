# Insurance Claims Intake with Specialist Agents (ch04)

A supervisor agent with three specialists prepares one intake summary per property claim:
a document specialist extracts the claim fields, a fraud-signal specialist and a coverage specialist run
in parallel, and the supervisor merges their findings with a source for each one. Flagged claims go to a
fraud analyst; the rest go to the adjuster. Nothing here approves or denies a claim.

All policies, claimants and forms are synthetic.

## Architecture and flow diagrams

Full diagrams, each with a short description, are in `docs/`: [architecture](docs/architecture.md), [request flow](docs/request-flow.md), [agentic flow](docs/agentic-flow.md), [MCP and agent invocations](docs/mcp-agent-invocations.md).

```mermaid
flowchart LR
  API["REST API app/main.py"] --> Agent["IntakeAgent app/agent.py"]
  MCP["MCP server app/mcp_server.py"] --> Agent
  Agent --> Specialists["document, fraud and coverage specialists"]
  Specialists --> Store["app/store.py Store"]
```

```mermaid
sequenceDiagram
  participant C as Client
  participant API as app/main.py
  participant A as IntakeAgent
  C->>API: POST /v1/claims/{id}/intake with X-Account-Id
  API->>A: run(insurer_id, claim_id)
  A-->>API: routed, refused, denied or failed
  API-->>C: IntakeOut or error
```

```mermaid
stateDiagram-v2
  [*] --> Load
  Load --> Documents: policy found
  Documents --> Fraud
  Documents --> Coverage
  Fraud --> Supervisor
  Coverage --> Supervisor
  Supervisor --> Record
  Record --> Routed
  Routed --> [*]
```

```mermaid
sequenceDiagram
  participant H as MCP host
  participant MCP as app/mcp_server.py
  participant A as IntakeAgent
  H->>MCP: claim.intake(insurer_id, claim_id)
  MCP->>A: run, each tool checked against TOOL_PERMISSIONS
  A-->>MCP: route, summary and findings
  MCP-->>H: result
```

## Architecture

```
POST /v1/claims/{id}/intake
  agent.py IntakeAgent, a LangGraph StateGraph:

  START -> load --(policy found)--> documents --> fraud      --+
              |                         |        +--> coverage --+--> supervisor -> record -> END
              +--(no policy)--> END     |
                                        (document specialist: extract_fields, sources per field)

  supervisor: strips decision-like keys from every specialist output (DECISION_FIELDS),
              builds findings with a source each, routes (fraud_analyst if score >= 2, else adjuster),
              writes one summary sentence through llm.py (masked)
  record:     stores the intake and moves the claim to awaiting_fraud_analyst or awaiting_adjuster
```

- Document specialist: reads `Label: value` lines; each value keeps its line as the source.
- Fraud specialist: weighted rule signals (`early_claim` 1, `high_amount` 1, `urgency_language` 2). It flags; it never rejects.
- Coverage specialist: policy status, cover for the loss type, loss date inside the period, and a payable
  estimate (`min(limit, amount - excess)`). The output is an estimate, not a decision.
- Textract: `textract_text` is available when `CLAIMS_TEXTRACT_ENABLED` is set; it is not called in tests.

## Endpoints

Swagger UI: `http://localhost:19004/docs`. OpenAPI: `/openapi.json`. The insurer comes from `X-Account-Id`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live`, `/health/ready` | Health probes |
| GET | `/v1/policies/{policy_id}` | A policy of the insurer |
| POST | `/v1/documents/extract` | Document specialist on form text |
| POST | `/v1/claims` | Submit a claim with its documents (201) |
| GET | `/v1/claims`, `/v1/claims/{id}` | List and read claims |
| POST | `/v1/claims/{id}/intake` | Run the intake team (200; 422 when refused; 500 when failed) |
| GET | `/v1/claims/{id}/intake` | The stored intake |
| GET | `/v1/queues/{queue}` | Claims waiting for `fraud_analyst` or `adjuster` |

## MCP tools

`python -m app.mcp_server`: `document.extract`, `policy.lookup`, `claim.intake`. No tool sets a decision.

## Run with Docker Compose

```
docker compose up --build
curl -s -X POST -H "X-Account-Id: INS-SYNTH-01" http://localhost:19004/v1/claims/CLM-1002/intake
curl -s -H "X-Account-Id: INS-SYNTH-01" http://localhost:19004/v1/queues/fraud_analyst
docker compose down
```

Ports: API `19004`, PostgreSQL (pgvector) `25004`.

## Tests

```
python -m pytest -q tests/unit --cov=app --cov-report=term
```

Measured: **39 passed**. Coverage of `app/`: **90%** in total; **92%** with `app/store.py` left out.

Acceptance criteria turned into tests:

- Field extraction accuracy of at least 90% on 50 forms: `test_fifty_synthetic_forms_extract_at_least_90_percent_of_fields`
  (measured 250 of 250 fields). **Caveat:** the forms share one template written for this project; this is not
  accuracy on real Textract output.
- Every intake summary lists the source of each finding: `test_every_intake_finding_lists_its_source`.
- The supervisor cannot set a decision field: `test_supervisor_cannot_set_a_decision_field`, `test_supervisor_output_has_no_approval_or_denial_field`.
- Average intake time under 2 minutes: `test_average_intake_time_is_under_two_minutes` (offline, 50 claims).
- Fraud and coverage run in parallel: `test_fraud_and_coverage_specialists_run_in_parallel` (two 0.5 s specialists finish under 0.9 s).

Safety rules as tests: flagged claims never reach the adjuster queue; unknown insurer and cross-insurer
claims are denied; a claim without a policy is refused; an agent without `intake:write` cannot record;
a storage failure is reported as `failed`, never as routed; masking of card numbers and email in summaries.

## Verified with Docker Compose

Run on this machine: `/health/live` returned 200, `/health/ready` returned `{"status":"ok","model":"offline","store":"postgres"}`,
`POST /v1/claims/CLM-1002/intake` returned `routed` to `fraud_analyst` with findings that each carry a source,
`GET /v1/queues/fraud_analyst` listed `CLM-1002`, and `GET /v1/policies/POL-2001` returned the active policy.

## Not exercised

- Amazon Bedrock multi-agent collaboration: it is one AWS option for this design. This project runs the supervisor and specialists
  as LangGraph nodes. `BedrockModel` (summary wording) is code only and was not called.
- Amazon Textract (`textract_text`): not called; the offline extractor reads text.
- AWS Step Functions (an intake workflow option): LangGraph plays this role here.
- Amazon S3 (documents), Amazon DynamoDB (claim state; PostgreSQL stands in), Amazon Comprehend (entity checks; not implemented).
- The fraud model is rules only; real fraud-model training is out of scope.
- Average intake time was measured offline, not on AWS.
- Production readiness is not claimed.
