# Agentic flow: the intake team graph

This state diagram shows the states of the LangGraph `IntakeAgent` in `app/agent.py`, taken from the graph edges and the node results. The load step can end the run early, the fraud and coverage specialists run in parallel, and the claim is routed to the fraud analyst or the adjuster queue only after the record step stores the intake. Any scope check failure or other error ends the run without a routed result.

```mermaid
stateDiagram-v2
  [*] --> Load
  Load --> Denied: claim not of this insurer
  Load --> Refused: no policy for this claim
  Load --> Documents: policy found
  Documents --> Fraud
  Documents --> Coverage
  state join_specialists <<join>>
  Fraud --> join_specialists
  Coverage --> join_specialists
  join_specialists --> Supervisor
  Supervisor --> Record: score at or above flag threshold, route fraud_analyst
  Supervisor --> Record: score below threshold, route adjuster
  Record --> Routed: record_intake granted
  Record --> Failed: storage error
  Load --> Denied: scope missing
  Documents --> Denied: scope missing
  Fraud --> Denied: scope missing
  Coverage --> Denied: scope missing
  Record --> Denied: scope missing
  Routed --> [*]
  Refused --> [*]
  Denied --> [*]
  Failed --> [*]
```
