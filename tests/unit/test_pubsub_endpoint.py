import base64
import json

from fastapi.testclient import TestClient

from app.fast_api_app import app, normalize_subscription


def test_normalize_subscription():
    assert (
        normalize_subscription(
            "projects/my-gcp-project/subscriptions/expense-approvals-sub"
        )
        == "expense-approvals-sub"
    )
    assert (
        normalize_subscription("projects/123456789/subscriptions/emea-expenses")
        == "emea-expenses"
    )
    assert normalize_subscription("short-sub") == "short-sub"
    assert normalize_subscription(None) == "pubsub-trigger"
    assert normalize_subscription("") == "pubsub-trigger"


def test_pubsub_endpoint_auto_approved():
    client = TestClient(app)

    # Expense under $100 in Pub/Sub base64 format
    expense = {
        "amount": 42.50,
        "submitter": "bob@corp.com",
        "category": "Office",
        "description": "Stationery supplies",
        "date": "2026-06-01",
    }
    b64_data = base64.b64encode(json.dumps(expense).encode("utf-8")).decode("ascii")

    push_payload = {
        "message": {
            "data": b64_data,
            "messageId": "msg-101",
            "publishTime": "2026-06-01T10:00:00Z",
        },
        "subscription": "projects/my-org/subscriptions/corp-expenses-sub",
    }

    response = client.post("/pubsub", json=push_payload)
    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "success"
    # Verify gotcha: subscription normalized to short name
    assert data["user_id"] == "corp-expenses-sub"
    assert data["message_id"] == "msg-101"
    assert data["hitl_paused"] is False
    assert data["outcome"]["status"] == "AUTO_APPROVED"
    assert data["outcome"]["expense"]["amount"] == 42.50


def test_pubsub_endpoint_root_post():
    client = TestClient(app)

    expense = {
        "amount": 25.00,
        "submitter": "alice@corp.com",
        "category": "Meals",
        "description": "Working lunch",
        "date": "2026-06-02",
    }

    # Direct push to root '/' as Cloud Run push subscription default
    push_payload = {
        "message": {
            "data": json.dumps(expense),
            "messageId": "msg-102",
        },
        "subscription": "projects/acme-cloud/subscriptions/receipts-sub",
    }

    response = client.post("/", json=push_payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["user_id"] == "receipts-sub"
    assert data["outcome"]["status"] == "AUTO_APPROVED"


def test_canonical_trigger_and_session_subscription():
    with TestClient(app) as client:
        response = client.post(
            "/apps/app/trigger/pubsub",
            json={
                "subscription": "projects/local/subscriptions/expenses",
                "message": {"data": '{"amount": 12}', "messageId": "canonical-1"},
            },
        )
        assert response.status_code == 200
        result = response.json()
        assert result["dev_ui_url"] == (
            f"/dev-ui/?app=app&userId=expenses&session={result['session_id']}"
        )
        session = client.get(
            f"/apps/app/users/expenses/sessions/{result['session_id']}"
        )
        assert session.status_code == 200
        assert session.json()["userId"] == "expenses"
        assert session.json()["events"]


def test_invalid_pubsub_envelopes():
    client = TestClient(app)
    for payload in [[], None, {}, {"message": {}}, {"subscription": 123}]:
        assert client.post("/pubsub", json=payload).status_code == 400
    assert client.post("/pubsub", content="not-json").status_code == 400


def test_production_hides_trusted_interfaces(monkeypatch):
    monkeypatch.delenv("ENABLE_TRUSTED_INTERFACES", raising=False)
    monkeypatch.delenv("ENABLE_DEV_UI", raising=False)
    client = TestClient(app)
    for path in [
        "/apps",
        "/list-apps",
        "/run",
        "/run_sse",
        "/a2a/app/",
        "/apps/app/users/expenses/sessions",
    ]:
        assert client.get(path).status_code == 404
    assert client.post("/run", json={}).status_code == 404
    assert client.get("/healthz").status_code == 200


def test_oversized_body_is_rejected():
    client = TestClient(app)
    assert client.post("/pubsub", content="x" * 262145).status_code == 413


def test_redelivery_returns_same_session_and_expense():
    client = TestClient(app)
    payload = {
        "subscription": "projects/test/subscriptions/dedup",
        "message": {"messageId": "dedup-1", "data": {"amount": 25}},
    }
    first = client.post("/pubsub", json=payload)
    second = client.post("/pubsub", json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    payload["message"]["data"]["amount"] = 50
    assert client.post("/pubsub", json=payload).status_code == 409


def test_missing_message_id_is_rejected():
    response = TestClient(app).post(
        "/pubsub", json={"message": {"data": {"amount": 1}}}
    )
    assert response.status_code == 400


def test_log_metadata_cannot_contain_control_characters():
    client = TestClient(app)
    for subscription, message_id in [
        ("expenses\nforged", "x"),
        ("expenses", "x\rforged"),
        ("x" * 513, "x"),
    ]:
        response = client.post(
            "/pubsub",
            json={
                "subscription": subscription,
                "message": {"messageId": message_id, "data": {"amount": 1}},
            },
        )
        assert response.status_code == 400
