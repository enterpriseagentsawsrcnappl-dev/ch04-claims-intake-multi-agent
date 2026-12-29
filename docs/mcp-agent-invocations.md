# MCP and agent tool invocations

This sequence shows how an MCP host reaches the intake tools in `app/mcp_server.py` and how the agent checks each tool against `TOOL_PERMISSIONS` in `app/tools.py` before calling it. The `claim.intake` tool runs the same `IntakeAgent` as the REST route, so the same scope and decision-field checks apply. No MCP tool sets a claim decision, and the only write is the intake record.

```mermaid
sequenceDiagram
  participant H as MCP host
  participant MCP as app/mcp_server.py
  participant T as app/tools.py
  participant A as app/agent.py IntakeAgent
  participant S as app/store.py Store
  H->>MCP: document.extract(doc_id, text)
  MCP->>T: extract_fields, source kept per field
  MCP-->>H: fields and sources
  H->>MCP: policy.lookup(insurer_id, policy_id)
  MCP->>T: lookup_policy
  T->>S: read policy
  MCP-->>H: policy or null
  H->>MCP: claim.intake(insurer_id, claim_id)
  MCP->>A: run, each tool checked against TOOL_PERMISSIONS
  loop each specialist and record step
    A->>A: _call(tool), denied if scope missing
    A->>T: run tool
  end
  A->>S: record_intake writes intake and queue
  A-->>MCP: result with route, summary and findings
  MCP-->>H: result
```
