"""Tests for /contact feedback page, email delivery, admin export, and multi-user scale hardening."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from circuiter.web.server import create_app


def _make_admin_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, dict]:
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "owner@circuiter.dev")
    app = create_app(workspace_dir=tmp_path / "ws", require_auth=True)
    db = app.state.db
    admin_user = db.upsert_google_user(
        google_sub="google-sub-owner-1",
        email="owner@circuiter.dev",
        display_name="Owner",
    )
    token, _ = db.create_session(admin_user["id"])
    client = TestClient(app)
    return client, token, admin_user


def test_contact_pages_and_feedback_submission_with_email(tmp_path: Path, monkeypatch) -> None:
    client, admin_token, _ = _make_admin_client(tmp_path, monkeypatch)
    monkeypatch.setenv("CIRCUITER_CONTACT_EMAIL", "owner@circuiter.dev")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_123")

    for path in ("/contact", "/feedback"):
        r = client.get(path)
        assert r.status_code == 200
        assert "feedback-form" in r.text
        assert 'localStorage.getItem("circuiter_theme")' in r.text

    # Public config shows email delivery enabled without leaking secrets
    cfg = client.get("/api/feedback/config")
    assert cfg.status_code == 200
    assert cfg.json() == {"email_delivery_enabled": True}

    with patch("circuiter.web.email._send_via_resend", return_value=(True, "")) as mock_send:
        res = client.post(
            "/api/feedback",
            json={
                "name": "Alex Maker",
                "email": "alex@example.com",
                "category": "feature",
                "message": "Please add an STM32H7 verified footprint!",
                "page_url": "https://circuiter.app/studio",
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["ok"] is True
        assert body["email_sent"] is True
        mock_send.assert_called_once()
        kwargs = mock_send.call_args.kwargs
        assert kwargs["to_addr"] == "owner@circuiter.dev"
        assert kwargs["reply_to"] == "alex@example.com"
        assert "STM32H7" in kwargs["text_body"]

    # Honeypot bot submission is silently dropped without saving or emailing
    with patch("circuiter.web.email._send_via_resend", return_value=(True, "")) as mock_bot:
        bot_res = client.post(
            "/api/feedback",
            json={
                "name": "SpamBot",
                "email": "bot@spam.tld",
                "message": "Buy cheap links",
                "website": "https://spam.tld",
            },
        )
        assert bot_res.status_code == 201
        assert bot_res.json()["email_sent"] is False
        mock_bot.assert_not_called()

    # Admin inbox lists the real message (not the bot) and supports status update
    inbox = client.get("/api/admin/feedback", headers={"Authorization": f"Bearer {admin_token}"})
    assert inbox.status_code == 200
    msgs = inbox.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["email"] == "alex@example.com"
    assert msgs[0]["email_sent"] is True

    fid = msgs[0]["id"]
    upd = client.patch(
        f"/api/admin/feedback/{fid}",
        json={"status": "replied"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert upd.status_code == 200
    assert upd.json()["message"]["status"] == "replied"


def test_feedback_rate_limit_and_admin_csv_export(tmp_path: Path, monkeypatch) -> None:
    client, admin_token, _ = _make_admin_client(tmp_path, monkeypatch)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)

    # 5 submissions succeed, 6th hits 429 rate limit
    for i in range(5):
        r = client.post(
            "/api/feedback",
            json={
                "name": "=CMD|'/C calc'!A0" if i == 0 else f"User {i}",
                "email": f"u{i}@example.com",
                "message": f"Feedback message number {i}",
            },
            headers={"X-Forwarded-For": "203.0.113.42"},
        )
        assert r.status_code == 201
    r6 = client.post(
        "/api/feedback",
        json={"name": "User 6", "message": "One too many"},
        headers={"X-Forwarded-For": "203.0.113.42"},
    )
    assert r6.status_code == 429

    # Admin CSV export neutralizes spreadsheet formula injection and never exposes password_hash
    fb_csv = client.get(
        "/api/admin/export/feedback?fmt=csv",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert fb_csv.status_code == 200
    assert "'=CMD|" in fb_csv.text

    users_csv = client.get(
        "/api/admin/export/users?fmt=csv",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert users_csv.status_code == 200
    assert "password_hash" not in users_csv.text
    assert "owner@circuiter.dev" in users_csv.text


def test_health_readyz_size_guard_and_cloud_board_rehydration(tmp_path: Path, monkeypatch) -> None:
    app = create_app(workspace_dir=tmp_path / "ws", require_auth=True)
    client = TestClient(app)

    # Health & Readyz report DB status and job queue stats
    h = client.get("/api/health")
    assert h.status_code == 200
    hb = h.json()
    assert hb["status"] == "ok"
    assert hb["db_ok"] is True
    assert hb["db_backend"] == "sqlite"
    assert "jobs" in hb

    rz = client.get("/api/readyz")
    assert rz.status_code == 200
    assert rz.json()["ready"] is True

    # Oversized JSON request rejected immediately with 413
    big = client.post(
        "/api/feedback",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": str(5 * 1024 * 1024)},
    )
    assert big.status_code == 413

    # Logged-in user creates a chat, memory, and board; then local disk board dir is wiped
    reg = client.post(
        "/api/auth/register",
        json={"email": "maker@example.com", "password": "strongpassword123", "display_name": "Maker"},
    )
    assert reg.status_code == 200
    token = reg.json()["token"]
    uid = reg.json()["user"]["id"]
    hdr = {"Authorization": f"Bearer {token}"}

    # Save a chat thread + advisor message
    th = client.post("/api/chats", json={"title": "ESP32 Sensor Chat", "mode": "advisor"}, headers=hdr)
    assert th.status_code in (200, 201)
    th_body = th.json()
    tid = th_body.get("thread_id") or th_body["thread"]["thread_id"]
    adv = client.post(
        "/api/chat/advise",
        json={"message": "I want an ESP32-C3 sensor board", "provider": "demo", "thread_id": tid},
        headers=hdr,
    )
    assert adv.status_code == 200

    # Save a memory item
    mem = client.post("/api/memory", json={"category": "mcu", "key": "preferred_mcu", "value": "ESP32-C3"}, headers=hdr)
    assert mem.status_code == 200

    # Design a board
    des = client.post(
        "/api/design",
        json={"prompt": "Simple USB-C 3.3V power LED board", "provider": "demo", "auto_route": False},
        headers=hdr,
    )
    assert des.status_code == 200
    bid = des.json()["board_id"]

    # Wipe the board folder on local disk (simulating a container restart or fresh cloud replica)
    board_dir = tmp_path / "ws" / "users" / uid / bid
    assert board_dir.exists()
    shutil.rmtree(board_dir)
    assert not board_dir.exists()

    # Fresh login on a second device/session still sees chats, memory, AND auto-rehydrates the board!
    login = client.post("/api/auth/login", json={"email": "maker@example.com", "password": "strongpassword123"})
    assert login.status_code == 200
    hdr2 = {"Authorization": f"Bearer {login.json()['token']}"}

    chats2 = client.get("/api/chats", headers=hdr2)
    assert chats2.status_code == 200
    chat_list = chats2.json().get("chats") or chats2.json().get("threads") or []
    assert any(t["thread_id"] == tid for t in chat_list)

    mem2 = client.get("/api/memory", headers=hdr2)
    assert mem2.status_code == 200
    assert any(m["value"] == "ESP32-C3" for m in mem2.json()["memories"])

    board2 = client.get(f"/api/boards/{bid}", headers=hdr2)
    assert board2.status_code == 200
    assert board2.json()["board_id"] == bid
    # KiCad PCB file was automatically rehydrated on disk from PostgreSQL/DB state_json
    assert any(board_dir.glob("*.kicad_pcb"))


def test_review_hardening_proxy_chunked_smtp_prompt_export_and_rehydration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify PR #25 review fixes: proxy header trust, chunked size cap, SMTP STARTTLS, prompt export, and routed/stale rehydration."""
    monkeypatch.setenv("CIRCUITER_ADMIN_EMAILS", "owner@example.com")
    monkeypatch.delenv("CIRCUITER_TRUST_PROXY", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("CIRCUITER_CONTACT_EMAIL", "owner@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.delenv("SMTP_ALLOW_PLAINTEXT", raising=False)

    # 1. SMTP without STARTTLS refuses plaintext by default
    from circuiter.web import email as email_mod

    class _FakePlainSMTP:
        def __init__(self, host: str, port: int, timeout: int = 10) -> None:
            pass

        def __enter__(self) -> "_FakePlainSMTP":
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def ehlo(self) -> None:
            pass

        def has_extn(self, name: str) -> bool:
            return False

    monkeypatch.setattr(email_mod.smtplib, "SMTP", _FakePlainSMTP)
    sent, err = email_mod.send_feedback_email(
        feedback_id="fb_test",
        name="User",
        sender_email="u@example.com",
        category="feedback",
        message="Hello there!",
    )
    assert sent is False
    assert "STARTTLS" in err

    app = create_app(workspace_dir=tmp_path / "ws", require_auth=True)
    db = app.state.db
    client = TestClient(app)

    # 2. Spoofed X-Forwarded-For does NOT bypass feedback rate limit by default
    for i in range(5):
        r = client.post(
            "/api/feedback",
            json={"message": f"Spoofed header attempt {i}"},
            headers={"X-Forwarded-For": f"10.0.0.{i + 1}"},
        )
        assert r.status_code == 201
    r_blocked = client.post(
        "/api/feedback",
        json={"message": "6th attempt with different spoofed IP"},
        headers={"X-Forwarded-For": "10.0.0.99"},
    )
    assert r_blocked.status_code == 429

    # 3. Streaming/chunked oversized body without Content-Length is rejected with 413
    def _big_chunks():
        chunk = b"a" * (512 * 1024)
        for _ in range(5):
            yield chunk

    r_chunked = client.post(
        "/api/feedback",
        content=_big_chunks(),
        headers={"Content-Type": "application/json"},
    )
    assert r_chunked.status_code == 413

    # 4. Admin prompt export works (prompt + succeeded columns)
    owner = db.upsert_google_user(google_sub="sub-owner-exp", email="owner@example.com", display_name="Owner")
    owner_tok, _ = db.create_session(owner["id"])
    owner_hdr = {"Authorization": f"Bearer {owner_tok}"}
    des = client.post(
        "/api/design",
        json={"prompt": "Simple USB-C 3.3V power LED board", "provider": "demo", "auto_route": True},
        headers=owner_hdr,
    )
    assert des.status_code == 200
    bid = des.json()["board_id"]

    exp_prompts = client.get("/api/admin/export/prompts?fmt=csv", headers=owner_hdr)
    assert exp_prompts.status_code == 200
    assert "prompt" in exp_prompts.text and "succeeded" in exp_prompts.text

    # 5. Rehydrating a routed board restores copper segments, and newer DB version beats stale local state.json
    board_dir = tmp_path / "ws" / "users" / owner["id"] / bid
    shutil.rmtree(board_dir)
    r_rehyd = client.get(f"/api/boards/{bid}", headers=owner_hdr)
    assert r_rehyd.status_code == 200
    pcb_files = list(board_dir.glob("*.kicad_pcb"))
    assert pcb_files
    assert "(segment" in pcb_files[0].read_text(encoding="utf-8")

    # Simulate another replica updating the DB to version 2 while local state.json stays at version 1
    db_state = db.get_board(bid, user_id=owner["id"])
    assert db_state is not None
    db_state["version"] = 2
    db_state["updated_at"] = "2099-01-01T00:00:00+00:00"
    db.upsert_board(bid, owner["id"], db_state)
    r_fresh = client.get(f"/api/boards/{bid}", headers=owner_hdr)
    assert r_fresh.status_code == 200
    assert r_fresh.json()["version"] == 2
