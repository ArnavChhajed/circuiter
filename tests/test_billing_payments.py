"""Tests for 6-build / 10-advisor free trial, token complexity billing, Stripe webhooks, and Zelle top-ups."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from circuiter.web.billing import (
    FREE_TRIAL_ADVISOR_PROMPTS,
    FREE_TRIAL_BUILDS,
    calculate_token_cost_cents,
    classify_complexity,
    verify_stripe_webhook_signature,
)
from circuiter.web.server import create_app


def _make_stripe_sig(payload: bytes, secret: str, ts: int | None = None) -> str:
    t = ts if ts is not None else int(time.time())
    signed = f"{t}.".encode("utf-8") + payload
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={t},v1={v1}"


def test_token_complexity_and_cost_rating() -> None:
    simple = calculate_token_cost_cents(2000, 1000, kind="advisor")
    assert simple["complexity_tier"] == "simple"
    assert simple["cost_cents"] >= 2

    standard = calculate_token_cost_cents(14000, 5000, kind="design", component_count=10)
    assert standard["complexity_tier"] == "standard"
    assert standard["cost_cents"] > simple["cost_cents"]

    complex_build = calculate_token_cost_cents(32000, 12000, kind="design", attempts=3, component_count=20, layers=4)
    assert complex_build["complexity_tier"] in {"complex", "enterprise"}
    assert complex_build["cost_cents"] > standard["cost_cents"]

    assert classify_complexity(95000, kind="design") == "enterprise"


def test_pricing_page_and_public_metadata(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws", require_auth=True)
    client = TestClient(app)

    html = client.get("/pricing").text
    assert "6 Free Builds" in html
    assert "10 Free Advisor Prompts" in html
    assert "Zelle Transfer" in html
    assert "Stripe" in html

    # Public pricing endpoint works even when CIRCUITER_REQUIRE_AUTH=1
    res = client.get("/api/billing/pricing")
    assert res.status_code == 200
    data = res.json()
    assert data["free_trial"]["circuit_builds"] == FREE_TRIAL_BUILDS == 6
    assert data["free_trial"]["advisor_prompts"] == FREE_TRIAL_ADVISOR_PROMPTS == 10
    assert len(data["packs"]) >= 3


def test_free_trial_advisor_quota_and_402_then_zelle_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "owner@circuiter.test")
    monkeypatch.setenv("CIRCUITER_ZELLE_RECIPIENT", "pay@circuiter.test")
    monkeypatch.setenv("CIRCUITER_ZELLE_NAME", "Circuiter Lab")

    app = create_app(workspace_dir=tmp_path / "ws", require_auth=False)
    user_client = TestClient(app)

    # Register a normal user account
    reg = user_client.post(
        "/api/auth/register",
        json={"email": "maker@example.com", "password": "StrongPassword123!", "display_name": "Maker"},
    )
    assert reg.status_code == 200

    # Consume all 10 free advisor prompts
    for i in range(FREE_TRIAL_ADVISOR_PROMPTS):
        r = user_client.post("/api/chat/advise", json={"message": f"Recommend a 3.3V sensor MCU #{i}"})
        assert r.status_code == 200
        body = r.json()
        assert body["billing"]["used_free_trial"] is True
        assert body["billing"]["charged_cents"] == 0

    # 11th advisor prompt must return 402 Payment Required with /pricing link
    blocked = user_client.post("/api/chat/advise", json={"message": "One more advisor question"})
    assert blocked.status_code == 402
    detail = blocked.json()["detail"]
    assert detail["pricing_url"] == "/pricing"
    assert detail["trial_advisor_remaining"] == 0

    # User creates a Zelle $5 top-up request and submits sender name
    z_create = user_client.post("/api/billing/zelle/create", json={"amount_cents": 500})
    assert z_create.status_code == 200
    z_data = z_create.json()
    pid = z_data["payment"]["id"]
    assert z_data["payment"]["reference_code"].startswith("CIRC-")
    assert z_data["zelle"]["recipient"] == "pay@circuiter.test"

    z_sub = user_client.post(
        f"/api/billing/zelle/{pid}/submit",
        json={"sender_name": "Maker Person", "confirmation_note": "Zelle #99881"},
    )
    assert z_sub.status_code == 200
    assert z_sub.json()["payment"]["status"] == "submitted"

    # Non-admin user cannot approve their own payment
    forbid = user_client.post(f"/api/admin/billing/payments/{pid}/approve")
    assert forbid.status_code == 403

    # Verified Google admin approves the Zelle payment
    db = app.state.db
    admin_user = db.upsert_google_user(
        google_sub="google-admin-sub-1",
        email="owner@circuiter.test",
        display_name="Owner",
    )
    admin_token, _ = db.create_session(admin_user["id"])
    admin_client = TestClient(app)
    admin_client.cookies.set("circuiter_session", admin_token)

    q_list = admin_client.get("/api/admin/billing/payments?status=submitted")
    assert q_list.status_code == 200
    assert any(p["id"] == pid for p in q_list.json()["payments"])

    ap = admin_client.post(f"/api/admin/billing/payments/{pid}/approve")
    assert ap.status_code == 200
    assert ap.json()["payment"]["status"] == "approved"
    assert ap.json()["user_billing"]["credit_balance_cents"] == 500

    # Re-approving is idempotent and must not double-credit
    ap2 = admin_client.post(f"/api/admin/billing/payments/{pid}/approve")
    assert ap2.status_code == 200
    assert ap2.json()["user_billing"]["credit_balance_cents"] == 500

    # User can now run paid advisor prompts and balance deducts accurately
    paid = user_client.post("/api/chat/advise", json={"message": "Paid advisor prompt after Zelle top-up"})
    assert paid.status_code == 200
    bill = paid.json()["billing"]
    assert bill["used_free_trial"] is False
    assert bill["charged_cents"] >= 2
    assert bill["summary"]["credit_balance_cents"] == 500 - bill["charged_cents"]


def test_free_trial_6_builds_and_stripe_webhook_idempotency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    webhook_secret = "whsec_test_circuiter_secret_123"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", webhook_secret)

    app = create_app(workspace_dir=tmp_path / "ws", require_auth=False)
    client = TestClient(app)

    reg = client.post(
        "/api/auth/register",
        json={"email": "builder@example.com", "password": "StrongPassword123!", "display_name": "Builder"},
    )
    assert reg.status_code == 200
    uid = reg.json()["user"]["id"]

    # Fast-forward 6 completed free builds via DatabaseStore to verify exact 6-build gate
    db = app.state.db
    for i in range(FREE_TRIAL_BUILDS):
        db.record_usage_charge(
            uid,
            kind="design",
            board_id=f"b{i}",
            prompt_preview=f"Build #{i}",
            input_tokens=4000,
            output_tokens=1500,
            total_tokens=5500,
            complexity_tier="simple",
            cost_cents=5,
            used_free_trial=True,
            provider="demo",
            model="demo-v1",
        )

    # 7th build must be blocked with 402 Payment Required
    r7 = client.post("/api/design", json={"prompt": "ESP32-C3 USB-C sensor board", "auto_route": False})
    assert r7.status_code == 402
    assert r7.json()["detail"]["trial_builds_remaining"] == 0

    # Invalid Stripe signature is rejected
    event = {
        "id": "evt_test_1",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_test_abc123",
                "payment_status": "paid",
                "amount_total": 1500,
                "client_reference_id": uid,
                "metadata": {"user_id": uid, "amount_cents": "1500"},
            }
        },
    }
    raw = json.dumps(event).encode("utf-8")
    assert verify_stripe_webhook_signature(raw, "t=123,v1=bad", webhook_secret) is False
    bad_wh = client.post("/api/billing/stripe/webhook", content=raw, headers={"stripe-signature": "t=123,v1=bad"})
    assert bad_wh.status_code == 400

    # Valid Stripe webhook credits $15.00 once
    good_sig = _make_stripe_sig(raw, webhook_secret)
    ok_wh = client.post("/api/billing/stripe/webhook", content=raw, headers={"stripe-signature": good_sig})
    assert ok_wh.status_code == 200
    assert ok_wh.json()["credited"] is True

    # Replay of same webhook event must NOT double-credit
    replay_wh = client.post("/api/billing/stripe/webhook", content=raw, headers={"stripe-signature": good_sig})
    assert replay_wh.status_code == 200
    assert replay_wh.json()["credited"] is False

    status = client.get("/api/billing/status").json()
    assert status["billing"]["credit_balance_cents"] == 1500
    assert len(status["usage"]) == FREE_TRIAL_BUILDS


def test_review_fixes_mcp_quota_manual_stripe_block_reconciliation_and_async_webhook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "owner@circuiter.test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_only_no_webhook")
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)

    app = create_app(workspace_dir=tmp_path / "ws", require_auth=False)
    client = TestClient(app)

    reg = client.post(
        "/api/auth/register",
        json={"email": "mcpuser@example.com", "password": "StrongPassword123!", "display_name": "MCP"},
    )
    uid = reg.json()["user"]["id"]

    # Checkout must refuse when STRIPE_WEBHOOK_SECRET is missing
    no_wh = client.post("/api/billing/stripe/checkout", json={"amount_cents": 500})
    assert no_wh.status_code == 503

    # Exhaust 6 free builds, then verify hosted /mcp design_board is blocked with -32002
    db = app.state.db
    for i in range(FREE_TRIAL_BUILDS):
        db.record_usage_charge(
            uid,
            kind="design",
            board_id=f"m{i}",
            prompt_preview=f"M{i}",
            input_tokens=3000,
            output_tokens=1000,
            total_tokens=4000,
            complexity_tier="simple",
            cost_cents=5,
            used_free_trial=True,
            provider="demo",
            model="demo",
        )
    mcp_res = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "design_board", "arguments": {"prompt": "USB-C LED board"}},
        },
    )
    assert mcp_res.status_code == 200
    assert mcp_res.json()["error"]["code"] == -32002

    # Pending Stripe payment cannot be manually approved by admin
    stripe_req = db.create_payment_request(
        uid, method="stripe", amount_cents=1500, reference_code="STRP-TEST01", external_ref="cs_unpaid_1", status="pending"
    )
    admin_user = db.upsert_google_user(google_sub="g-admin-2", email="owner@circuiter.test", display_name="Owner")
    admin_tok, _ = db.create_session(admin_user["id"])
    admin_client = TestClient(app)
    admin_client.cookies.set("circuiter_session", admin_tok)
    bad_approve = admin_client.post(f"/api/admin/billing/payments/{stripe_req['id']}/approve")
    assert bad_approve.status_code == 400

    # Delayed Stripe async_payment_succeeded webhook credits wallet
    wh_secret = "whsec_async_test"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", wh_secret)
    async_evt = {
        "id": "evt_async_1",
        "type": "checkout.session.async_payment_succeeded",
        "data": {
            "object": {
                "id": "cs_unpaid_1",
                "payment_status": "paid",
                "amount_total": 10,
                "client_reference_id": uid,
                "metadata": {"user_id": uid, "amount_cents": "10"},
            }
        },
    }
    raw = json.dumps(async_evt).encode("utf-8")
    ok = client.post(
        "/api/billing/stripe/webhook",
        content=raw,
        headers={"stripe-signature": _make_stripe_sig(raw, wh_secret)},
    )
    assert ok.status_code == 200 and ok.json()["credited"] is True

    # Ledger charge reconciles with actual collected balance when cost exceeds balance
    # (stripe_req had amount_cents=1500 from earlier create_payment_request)
    rec = db.record_usage_charge(
        uid,
        kind="design",
        board_id="over",
        prompt_preview="Big board",
        input_tokens=50000,
        output_tokens=20000,
        total_tokens=70000,
        complexity_tier="complex",
        cost_cents=9999,
        used_free_trial=False,
        provider="demo",
        model="demo",
    )
    assert rec["cost_cents"] == 1500
    st = db.get_user_billing_state(uid)
    assert st["credit_balance_cents"] == 0
    assert st["total_spent_cents"] == 1500


def test_warm_light_default_theme_and_settings_theme_switcher(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws", require_auth=False)
    client = TestClient(app)

    for path in ("/", "/studio", "/pricing"):
        res = client.get(path)
        assert res.status_code == 200
        html = res.text
        assert 'localStorage.getItem("circuiter_theme")' in html
        assert '"dark" : "light"' in html

    studio_html = client.get("/studio").text
    assert 'id="settings-modal"' in studio_html
    assert 'id="btn-chat-settings"' in studio_html
    assert 'data-theme-choice="light"' in studio_html
    assert 'data-theme-choice="dark"' in studio_html

    css = client.get("/static/styles.css").text
    assert "--bg: #f8f4ee;" in css
    assert ':root[data-theme="dark"]' in css
    assert "--bg: #070709;" in css
