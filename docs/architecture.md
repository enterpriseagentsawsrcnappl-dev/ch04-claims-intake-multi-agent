# Architecture: claims intake with specialist agents

This diagram shows the supervisor and the three specialists of the intake team and the routes that reach them. The REST routes in `app/main.py` and the MCP server in `app/mcp_server.py` both run the LangGraph `IntakeAgent` in `app/agent.py`, which calls the tools in `app/tools.py`. The Amazon Textract, Amazon Bedrock and PostgreSQL parts are optional or stand-ins and are not called in the unit tests.

```mermaid
flowchart LR
  Client["REST client or MCP host"] --> API["app/main.py REST routes"]
  Client --> MCP["app/mcp_server.py FastMCP tools"]
  API --> Agent["app/agent.py IntakeAgent, LangGraph StateGraph"]
  MCP --> Agent
  Agent --> Doc["document specialist, extract_fields"]
  Agent --> Fraud["fraud specialist, score_fraud_signals"]
  Agent --> Cov["coverage specialist, check_coverage"]
  Agent --> Sup["supervisor, strip_decision_fields and findings"]
  Agent --> Record["record_intake"]
  Doc --> Tools["app/tools.py and TOOL_PERMISSIONS"]
  Fraud --> Tools
  Cov --> Tools
  Record --> Tools
  Sup --> Model["app/llm.py SummaryModel"]
  Tools --> Store["app/store.py Store"]
  Model --> Offline["OfflineModel, local summary"]
  Model --> Bedrock["BedrockModel, summary wording, not called in tests"]
  Store --> Postgres["PostgresStore, local stand-in for DynamoDB"]
  Store --> Memory["MemoryStore, tests and demo"]
  Doc -.-> Textract["Amazon Textract, not called"]
```
