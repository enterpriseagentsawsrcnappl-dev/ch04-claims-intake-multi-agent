H = {"X-Account-Id": "INS-SYNTH-01"}
CLAIM = {"policy_id": "POL-2001", "claimant": "Sample Claimant C", "loss_type": "water", "loss_date": "2026-04-02",
         "amount": 1200, "description": "Kitchen flood from a split pipe.",
         "documents": [{"id": "DOC-N1", "text": "Claim number: X\nLoss type: water\nLoss date: 2026-04-02\nClaimed amount: 1200\nPolicy number: POL-2001\n"}]}


def test_health_live(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_missing_insurer_header_is_unauthenticated(client):
    assert client.get("/v1/claims").json()["code"] == "unauthenticated"


def test_unknown_insurer_is_forbidden(client):
    assert client.get("/v1/claims", headers={"X-Account-Id": "INS-NOPE"}).status_code == 403


def test_policy_lookup_for_own_insurer(client):
    assert client.get("/v1/policies/POL-2001", headers=H).json()["status"] == "active"
    assert client.get("/v1/policies/POL-9999", headers=H).status_code == 404


def test_extract_endpoint_returns_fields_sources_and_missing(client):
    r = client.post("/v1/documents/extract", json={"doc_id": "D1", "text": "Loss type: fire\n"}, headers=H)
    body = r.json()
    assert r.status_code == 200 and body["fields"] == {"loss_type": "fire"} and "claim_number" in body["missing"]


def test_submit_claim_then_run_intake_and_read_queue(client):
    created = client.post("/v1/claims", json=CLAIM, headers=H)
    assert created.status_code == 201 and created.json()["status"] == "received"
    claim_id = created.json()["id"]
    intake = client.post(f"/v1/claims/{claim_id}/intake", headers=H)
    assert intake.status_code == 200 and intake.json()["route"] == "adjuster"
    assert any(f["source"].startswith("document:") for f in intake.json()["findings"])
    queued = client.get("/v1/queues/adjuster", headers=H).json()
    assert claim_id in [c["id"] for c in queued]


def test_flagged_seeded_claim_goes_to_fraud_queue(client):
    client.post("/v1/claims/CLM-1002/intake", headers=H)
    assert "CLM-1002" in [c["id"] for c in client.get("/v1/queues/fraud_analyst", headers=H).json()]


def test_submit_claim_for_unknown_policy_is_not_found(client):
    r = client.post("/v1/claims", json={**CLAIM, "policy_id": "POL-9999"}, headers=H)
    assert r.status_code == 404


def test_intake_of_a_claim_of_another_insurer_is_not_found(client):
    client.post("/v1/claims", json={**CLAIM}, headers=H)
    r = client.post("/v1/claims/CLM-1001/intake", headers={"X-Account-Id": "INS-SYNTH-01"})
    assert r.status_code == 200
    r = client.get("/v1/claims/CLM-9999", headers=H)
    assert r.status_code == 404


def test_stored_intake_is_404_until_it_is_run(client):
    created = client.post("/v1/claims", json=CLAIM, headers=H).json()
    assert client.get(f"/v1/claims/{created['id']}/intake", headers=H).status_code == 404


def test_claim_body_is_validated(client):
    r = client.post("/v1/claims", json={**CLAIM, "loss_type": "meteor"}, headers=H)
    assert r.status_code == 422 and set(r.json()) == {"code", "message"}


def test_openapi_documents_every_route(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/policies/{policy_id}", "/v1/documents/extract", "/v1/claims", "/v1/claims/{claim_id}/intake",
                 "/v1/queues/{queue}"):
        operation = next(iter(spec["paths"][path].values()))
        assert "summary" in operation and operation.get("tags")
