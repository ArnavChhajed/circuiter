"""Tests for Google OAuth, saved chats, per-user hardware memory, owner analytics, and self-improvement."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from circuiter.agent.board_rag import build_board_rag_context
from circuiter.agent.memory import (
    apply_memory_defaults_to_prompt,
    extract_hardware_preferences,
    extract_prompt_tags,
    format_memory_context,
    get_user_rag_trace_paths,
    record_verified_self_improvement,
)
from circuiter.web.server import create_app


def _login_via_google(client: TestClient, *, google_sub: str, email: str, display_name: str) -> None:
    start = client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    state_cookie = client.cookies.get("circuiter_oauth_state")
    assert state_cookie
    fake_profile = {
        "google_sub": google_sub,
        "email": email,
        "display_name": display_name,
        "avatar_url": "https://example.com/avatar.png",
    }
    with patch("circuiter.web.server.exchange_google_code", return_value=fake_profile):
        cb = client.get(f"/api/auth/google/callback?code=good-code&state={state_cookie}", follow_redirects=False)
    assert cb.status_code == 302
    assert cb.headers["location"] == "/studio"


def test_google_oauth_flow_csrf_admin_revocation_and_email_linking(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-google-client-secret")
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "owner@example.com")

    app = create_app(workspace_dir=tmp_path, require_auth=True)
    client = TestClient(app)

    # Unauthenticated user sees google_oauth_enabled=True and require_auth=True
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["require_auth"] is True
    assert me.json()["google_oauth_enabled"] is True
    assert me.json()["user"]["authenticated"] is False

    # Protected routes are gated before login
    assert client.get("/api/chats").status_code == 401
    assert client.get("/api/memory").status_code == 401

    # Unverified password registration with owner's email NEVER grants admin access
    squatter = TestClient(app)
    reg = squatter.post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "squatterpassword123", "display_name": "Squatter"},
    )
    assert reg.status_code == 200
    assert reg.json()["user"]["is_admin"] is False
    assert squatter.get("/api/admin/analytics").status_code == 403

    # Start OAuth sets CSRF state cookie and rejects mismatched state
    start = client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    assert "accounts.google.com/o/oauth2/v2/auth" in start.headers["location"]
    bad_cb = client.get("/api/auth/google/callback?code=abc&state=wrong-state", follow_redirects=False)
    assert bad_cb.status_code == 400

    # Valid Google callback grants admin to verified owner email AND revokes prior unverified password & sessions
    _login_via_google(client, google_sub="google-sub-12345", email="owner@example.com", display_name="Arnav Owner")
    me2 = client.get("/api/auth/me").json()
    assert me2["user"]["authenticated"] is True
    assert me2["user"]["email"] == "owner@example.com"
    assert me2["user"]["auth_provider"] == "google"
    assert me2["user"]["is_admin"] is True

    # Squatter's old session AND old password are both invalidated after Google claims the verified email
    assert squatter.get("/api/chats").status_code == 401
    assert (
        squatter.post(
            "/api/auth/login",
            json={"email": "owner@example.com", "password": "squatterpassword123"},
        ).status_code
        == 401
    )

    # Removing owner from CIRCUITER_ADMIN_EMAILS immediately revokes analytics access
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "")
    assert client.get("/api/admin/analytics").status_code == 403
    assert client.get("/api/auth/me").json()["user"]["is_admin"] is False


def test_anonymous_local_mode_cannot_access_owner_analytics(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, require_auth=False)
    client = TestClient(app)
    assert client.get("/api/admin/analytics").status_code == 403
    landing_html = client.get("/").text
    assert "/studio?auth=login" in landing_html and "/studio?auth=register" in landing_html
    studio_html = client.get("/studio").text
    assert 'id="btn-login"' in studio_html and 'id="btn-signup"' in studio_html


def test_saved_chats_memory_isolation_staged_edits_and_owner_analytics(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-google-client-secret")
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "admin@example.com")
    app = create_app(workspace_dir=tmp_path, require_auth=True)

    admin_client = TestClient(app)
    _login_via_google(admin_client, google_sub="google-admin-1", email="admin@example.com", display_name="Admin")
    assert admin_client.get("/api/auth/me").json()["user"]["is_admin"] is True

    user_client = TestClient(app)
    reg_user = user_client.post(
        "/api/auth/register",
        json={"email": "maker@example.com", "password": "strongpassword123", "display_name": "Maker"},
    )
    assert reg_user.status_code == 200
    assert reg_user.json()["user"]["is_admin"] is False
    # Self-improvement is strictly opt-in by default
    assert reg_user.json()["user"]["self_improve_opt_in"] is False

    # Non-admin cannot access owner analytics
    assert user_client.get("/api/admin/analytics").status_code == 403

    # Maker creates a saved chat and runs Advisor + Design
    chat = user_client.post("/api/chats", json={"title": "My Sensor Chat", "mode": "advisor"}).json()
    thread_id = chat["thread_id"]

    adv = user_client.post(
        "/api/chat/advise",
        json={
            "message": "Design a USB-C powered ESP32-C3 BME280 weather board with M3 mounting holes and JLCPCB Basic parts",
            "provider": "demo",
            "thread_id": thread_id,
        },
    )
    assert adv.status_code == 200
    assert len(adv.json().get("learned_memories", [])) >= 2

    # Maker's saved chat persisted both user and assistant messages with advisor metadata
    loaded_chat = user_client.get(f"/api/chats/{thread_id}").json()
    assert loaded_chat["message_count"] == 2
    assert loaded_chat["messages"][0]["role"] == "user"
    assert loaded_chat["messages"][1]["role"] == "assistant"
    assert loaded_chat["messages"][1]["meta"]["mode"] == "advisor"
    assert "suggested_prompt" in loaded_chat["messages"][1]["meta"]

    # Strict user isolation: Admin cannot read Maker's private chat thread
    assert admin_client.get(f"/api/chats/{thread_id}").status_code == 404

    # Maker's hardware memory captured ESP32-C3 & USB-C automatically
    mems = user_client.get("/api/memory").json()["memories"]
    keys = {m["key"]: m["value"] for m in mems}
    assert keys.get("preferred_mcu") == "ESP32-C3"
    assert keys.get("preferred_power") == "USB-C 5V"

    # Manual memory edit is preserved and not overwritten by auto-extraction
    user_client.post(
        "/api/memory",
        json={"category": "mcu", "key": "preferred_mcu", "value": "ESP32-S3 custom"},
    )
    user_client.post(
        "/api/chat/advise",
        json={"message": "Design an RP2040 board", "provider": "demo", "thread_id": thread_id},
    )
    mems_after = {m["key"]: m["value"] for m in user_client.get("/api/memory").json()["memories"]}
    assert mems_after["preferred_mcu"] == "ESP32-S3 custom"

    # Before opting in, design is NOT recorded into self-improvement traces
    design_opt_out = user_client.post(
        "/api/design",
        json={
            "prompt": "Design a USB-C 5V to 3.3V power breakout board with green status LED",
            "provider": "demo",
            "auto_route": True,
        },
    )
    assert design_opt_out.status_code == 200
    assert design_opt_out.json()["self_improved"]["recorded"] is False
    assert design_opt_out.json()["self_improved"]["reason"] == "opt_out"

    # User explicitly opts in to verified self-improvement
    pref = user_client.patch("/api/auth/preferences", json={"self_improve_opt_in": True})
    assert pref.status_code == 200
    assert pref.json()["user"]["self_improve_opt_in"] is True

    # Maker designs a real KiCad-verified board -> recorded in verified self-improvement traces & user-only Board RAG
    design = user_client.post(
        "/api/design",
        json={
            "prompt": "Design a USB-C powered ESP32-C3 temperature sensor board with BME280 and M3 mounting holes",
            "provider": "demo",
            "auto_route": True,
            "thread_id": thread_id,
        },
    )
    assert design.status_code == 200
    design_payload = design.json()
    board_id = design_payload["board_id"]
    assert design_payload["self_improved"]["recorded"] is True

    # Live Few-Shot Board RAG picks up ONLY this user's own verified trace (never leaked to other users)
    maker_id = reg_user.json()["user"]["id"]
    admin_id = admin_client.get("/api/auth/me").json()["user"]["id"]
    trace_paths = get_user_rag_trace_paths(tmp_path, maker_id)
    assert len(trace_paths) == 1
    assert get_user_rag_trace_paths(tmp_path, admin_id) == []
    rag_ctx = build_board_rag_context("ESP32-C3 temperature sensor BME280", extra_trace_paths=trace_paths)
    assert "VERIFIED REFERENCE BOARDS" in rag_ctx

    # Staged edit -> accepting persists edit turn to saved chat and records telemetry
    staged = user_client.post(
        f"/api/boards/{board_id}/edit",
        json={
            "instruction": "Add a tactile reset button",
            "provider": "demo",
            "auto_route": True,
            "staged": True,
            "thread_id": thread_id,
        },
    )
    assert staged.status_code == 200
    accepted = user_client.post(f"/api/boards/{board_id}/diff/accept")
    assert accepted.status_code == 200
    chat_after_accept = user_client.get(f"/api/chats/{thread_id}").json()
    assert any("Add a tactile reset button" in m["content"] for m in chat_after_accept["messages"])

    # Owner Analytics shows both users, prompts, boards, chats, top topics, and self-improvement traces
    analytics = admin_client.get("/api/admin/analytics").json()
    assert analytics["summary"]["total_users"] == 2
    assert analytics["summary"]["total_prompts"] >= 5
    assert analytics["summary"]["total_boards"] == 2
    assert analytics["summary"]["total_chats"] == 1
    assert analytics["self_improve"]["verified_traces"] >= 1
    assert len(analytics["top_topics"]) >= 1

    # Owner can export verified self-improvement traces to compact SFT JSONL for LoRA retraining
    export_res = admin_client.post("/api/admin/self-improve/export-sft")
    assert export_res.status_code == 200
    assert export_res.json()["exported"] >= 1
    assert Path(export_res.json()["sft_file"]).is_file()


def test_memory_extraction_defaults_and_unchecked_trace_rejection(tmp_path: Path) -> None:
    # Polite English "Can you..." must NOT create a CAN bus preference
    polite_prefs = extract_hardware_preferences("Can you add a green status LED?")
    assert not any("CAN bus" in v for _, _, v, _ in polite_prefs)

    prefs = extract_hardware_preferences(
        "Build a 4-layer STM32F103 CAN bus controller powered by 12V buck without mounting holes"
    )
    as_map = {k: v for _, k, v, _ in prefs}
    assert as_map["preferred_mcu"] == "STM32F103"
    assert as_map["preferred_power"] == "12V/24V Buck"
    assert "CAN bus" in as_map["preferred_interfaces"]
    assert "4-layer" in as_map["preferred_layers"]
    assert "No mounting holes" in as_map["mounting_holes"]

    tags = extract_prompt_tags("ESP32-S3 OLED weather monitor with BME280 and USB-C")
    assert "ESP32-S3" in tags and "BME280" in tags and "OLED/SSD1306" in tags

    ctx = format_memory_context(
        [
            {"category": "mcu", "key": "preferred_mcu", "value": "ESP32-S3"},
            {"category": "power", "key": "preferred_power", "value": "USB-C 5V"},
            {"category": "mechanical", "key": "mounting_holes", "value": "M2 corner holes"},
            {"category": "sourcing", "key": "parts_preference", "value": "Prefer extended DigiKey parts"},
        ]
    )
    assert "USER HARDWARE MEMORY" in ctx and "ESP32-S3" in ctx

    # Memory defaults apply to missing categories verbatim without overriding explicit user requests
    enriched = apply_memory_defaults_to_prompt("Design a BME280 weather monitor", ctx)
    assert "ESP32-S3" in enriched and "USB-C 5V" in enriched
    assert "M2 corner holes" in enriched and "Prefer extended DigiKey parts" in enriched
    explicit = apply_memory_defaults_to_prompt("Design an RP2040 weather monitor powered by 12V buck without corner holes", ctx)
    assert "ESP32-S3" not in explicit and "USB-C 5V" not in explicit and "M2 corner holes" not in explicit

    # MCU-less power boards do not receive a remembered MCU, while regulated alarms do
    breakout = apply_memory_defaults_to_prompt("Design a USB-C 5V to 3.3V power breakout board", ctx)
    assert "ESP32-S3" not in breakout
    reg_hdr = apply_memory_defaults_to_prompt("Design a standalone 3.3V regulator with an output header", ctx)
    assert "ESP32-S3" not in reg_hdr
    pwr_btn = apply_memory_defaults_to_prompt("Design a 5V power board with a push-button switch", ctx)
    assert "ESP32-S3" not in pwr_btn
    alarm = apply_memory_defaults_to_prompt("Design a 3.3V regulator LED alarm board", ctx)
    assert "ESP32-S3" in alarm

    # Mechanical preferences pass through verbatim without injecting unrequested drilling text
    mech_ctx = format_memory_context(
        [
            {"category": "mechanical", "key": "board_outline", "value": "50 mm square outline"},
            {"category": "mechanical", "key": "mounting_holes", "value": "Skip screw holes"},
        ]
    )
    mech_prompt = apply_memory_defaults_to_prompt("Design a BME280 weather monitor", mech_ctx)
    assert "50 mm square outline" in mech_prompt and "Skip screw holes" in mech_prompt
    assert "(mounting holes)" not in mech_prompt

    # Builds without KiCad ERC/DRC reports are rejected from verified self-improvement
    skipped = record_verified_self_improvement(
        tmp_path,
        user_id="usr_test",
        prompt="Test board",
        code="ir = b.build()",
        ir={"components": []},
        erc_checked=False,
        drc_checked=False,
        opt_in=True,
    )
    assert skipped["recorded"] is False
    assert skipped["reason"] == "checks_skipped"
