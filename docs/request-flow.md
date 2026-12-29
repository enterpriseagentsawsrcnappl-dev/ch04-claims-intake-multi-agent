# Request flow: running intake on one claim

This sequence follows one `POST /v1/claims/{id}/intake` request from the insurer header check through the specialists to the routed queue and the response. The document specialist runs first, then the fraud and coverage specialists run in parallel and join at the supervisor. The intake is stored only through `record_intake`, and the response carries the findings with their sources.

```mermaid
sequenceDiagram
  participant C as Client
  participant API as app/main.py
  participant A as app/agent.py IntakeAgent
  participant T as app/tools.py
  participant M as app/llm.py SummaryModel
  participant S as app/store.py Store
  C->>API: POST /v1/claims/CLM-1002/intake with X-Account-Id
  API->>A: run(insurer_id, claim_id)
  A->>T: lookup_policy, claim load
  T->>S: read claim and policy
  alt claim not of this insurer or no policy
    A-->>API: denied or refused
    API-->>C: 404, 403 or 422
  else policy found
    A->>T: extract_fields from documents
    par fraud specialist
      A->>T: score_fraud_signals
    and coverage specialist
      A->>T: check_coverage
    end
    A->>A: supervisor strips decision fields and builds findings
    A->>M: summarise facts
    A->>T: record_intake(route)
    T->>S: store intake and claim status
    A-->>API: routed with findings and sources
    API-->>C: 200 IntakeOut
  end
```
