"""Tests for Google OAuth, saved chats, per-user hardware memory, owner analytics, and self-improvement."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from circuiter.agent.board_rag import build_board_rag_context
from circuiter.agent.memory import (
    extract_hardware_preferences,
    extract_prompt_tags,
    format_memory_context,
    get_user_rag_trace_paths,
)
from circuiter.web.server import create_app


def test_google_oauth_flow_and_csrf_protection(tmp_path: Path, monkeypatch) -> None:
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

    # Start OAuth sets CSRF state cookie and redirects to Google
    start = client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    assert "accounts.google.com/o/oauth2/v2/auth" in start.headers["location"]
    state_cookie = client.cookies.get("circuiter_oauth_state")
    assert state_cookie

    # Mismatched CSRF state is rejected
    bad_cb = client.get("/api/auth/google/callback?code=abc&state=wrong-state", follow_redirects=False)
    assert bad_cb.status_code == 400

    # Valid callback exchanges code, creates Google user, sets session cookie, and grants admin to owner email
    fake_profile = {
        "google_sub": "google-sub-12345",
        "email": "owner@example.com",
        "display_name": "Arnav Owner",
        "avatar_url": "https://example.com/avatar.png",
    }
    with patch("circuiter.web.server.exchange_google_code", return_value=fake_profile):
        cb = client.get(f"/api/auth/google/callback?code=good-code&state={state_cookie}", follow_redirects=False)
    assert cb.status_code == 302
    assert cb.headers["location"] == "/studio"

    me2 = client.get("/api/auth/me").json()
    assert me2["user"]["authenticated"] is True
    assert me2["user"]["email"] == "owner@example.com"
    assert me2["user"]["auth_provider"] == "google"
    assert me2["user"]["is_admin"] is True


def test_saved_chats_memory_isolation_and_owner_analytics(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "admin@example.com")
    app = create_app(workspace_dir=tmp_path, require_auth=True)

    admin_client = TestClient(app)
    reg_admin = admin_client.post(
        "/api/auth/register",
        json={"email": "admin@example.com", "password": "strongpassword123", "display_name": "Admin"},
    )
    assert reg_admin.status_code == 200
    assert reg_admin.json()["user"]["is_admin"] is True

    user_client = TestClient(app)
    reg_user = user_client.post(
        "/api/auth/register",
        json={"email": "maker@example.com", "password": "strongpassword123", "display_name": "Maker"},
    )
    assert reg_user.status_code == 200
    assert reg_user.json()["user"]["is_admin"] is False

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

    # Maker's saved chat persisted both user and assistant messages
    loaded_chat = user_client.get(f"/api/chats/{thread_id}").json()
    assert loaded_chat["message_count"] == 2
    assert loaded_chat["messages"][0]["role"] == "user"
    assert loaded_chat["messages"][1]["role"] == "assistant"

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

    # Maker designs a real KiCad-verified board -> recorded in verified self-improvement traces & Board RAG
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
    assert design_payload["self_improved"]["recorded"] is True

    # Live Few-Shot Board RAG picks up the user's verified trace immediately
    maker_id = reg_user.json()["user"]["id"]
    trace_paths = get_user_rag_trace_paths(tmp_path, maker_id)
    assert len(trace_paths) == 2
    rag_ctx = build_board_rag_context("ESP32-C3 temperature sensor BME280", extra_trace_paths=trace_paths)
    assert "VERIFIED REFERENCE BOARDS" in rag_ctx

    # Opt-out prevents further self-improvement trace recording
    pref = user_client.patch("/api/auth/preferences", json={"self_improve_opt_in": False})
    assert pref.status_code == 200
    assert pref.json()["user"]["self_improve_opt_in"] is False
    design2 = user_client.post(
        "/api/design",
        json={
            "prompt": "Design a USB-C 5V to 3.3V power breakout board with green status LED",
            "provider": "demo",
            "auto_route": True,
        },
    )
    assert design2.status_code == 200
    assert design2.json()["self_improved"]["recorded"] is False
    assert design2.json()["self_improved"]["reason"] == "opt_out"

    # Owner Analytics shows both users, prompts, boards, chats, top topics, and self-improvement traces
    analytics = admin_client.get("/api/admin/analytics").json()
    assert analytics["summary"]["total_users"] == 2
    assert analytics["summary"]["total_prompts"] >= 4
    assert analytics["summary"]["total_boards"] == 2
    assert analytics["summary"]["total_chats"] == 1
    assert analytics["self_improve"]["verified_traces"] == 1
    assert len(analytics["top_topics"]) >= 1

    # Owner can export verified self-improvement traces to compact SFT JSONL for LoRA retraining
    export_res = admin_client.post("/api/admin/self-improve/export-sft")
    assert export_res.status_code == 200
    assert export_res.json()["exported"] == 1
    assert Path(export_res.json()["sft_file"]).is_file()


def test_memory_extraction_and_prompt_formatting() -> None:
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

    ctx = format_memory_context([{"category": "mcu", "key": "preferred_mcu", "value": "ESP32-S3"}])
    assert "USER HARDWARE MEMORY" in ctx and "ESP32-S3" in ctx
