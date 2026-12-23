"""Day 11 tests: SQLite/Postgres persistence, accounts, API keys, per-user isolation, hosted /mcp auth, and async SSE jobs."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.db.store import DatabaseStore, hash_password, verify_password
from circuiter.web.server import create_app


def test_day11_database_store_passwords_sessions_apikeys_and_jobs(tmp_path: Path) -> None:
    hashed = hash_password("super-secret-pass")
    assert hashed.startswith("scrypt$")
    assert verify_password("super-secret-pass", hashed)
    assert not verify_password("wrong-pass", hashed)

    db = DatabaseStore(tmp_path / "circuiter.db")
    assert db.backend == "sqlite"

    user = db.create_user("alice@example.com", "password123", display_name="Alice")
    assert user["email"] == "alice@example.com"
    assert db.authenticate_user("alice@example.com", "password123") is not None
    assert db.authenticate_user("alice@example.com", "wrong") is None

    tok, _exp = db.create_session(user["id"])
    assert db.get_user_by_session(tok)["id"] == user["id"]
    db.revoke_session(tok)
    assert db.get_user_by_session(tok) is None

    created_key = db.create_api_key(user["id"], name="cursor-mcp")
    secret = created_key["api_key"]
    assert secret.startswith("circ_")
    assert db.get_user_by_api_key(secret)["id"] == user["id"]
    keys = db.list_api_keys(user["id"])
    assert len(keys) == 1 and "api_key" not in keys[0]
    assert db.revoke_api_key(user["id"], created_key["id"]) is True
    assert db.get_user_by_api_key(secret) is None


def test_day11_hosted_auth_per_user_isolation_and_mcp_api_key(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws", require_auth=True)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    # Unauthenticated calls are rejected when require_auth=True
    assert alice_client.get("/api/boards").status_code == 401
    assert alice_client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert alice_client.get("/api/health").status_code == 200

    # Register Alice & Bob (each gets their own HttpOnly session cookie)
    r_a = alice_client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "password123", "display_name": "Alice"},
    )
    assert r_a.status_code == 200
    assert r_a.json()["user"]["authenticated"] is True

    r_b = bob_client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "password456", "display_name": "Bob"},
    )
    assert r_b.status_code == 200

    # Alice designs a board in her isolated workspace
    design_res = alice_client.post(
        "/api/design",
        json={"prompt": "USB-C 5V to 3.3V AMS1117 power supply board with green status LED", "provider": "demo", "auto_route": True},
    )
    assert design_res.status_code == 200
    alice_bid = design_res.json()["board_id"]

    # Alice sees her board; Bob sees 0 boards and gets 404 on Alice's board
    assert len(alice_client.get("/api/boards").json()["boards"]) == 1
    assert len(bob_client.get("/api/boards").json()["boards"]) == 0
    assert bob_client.get(f"/api/boards/{alice_bid}").status_code == 404

    # Alice creates an API key and uses it to call hosted POST /mcp
    key_res = alice_client.post("/api/auth/api-keys", json={"name": "hosted-mcp"})
    assert key_res.status_code == 200
    api_key = key_res.json()["api_key"]
    key_id = key_res.json()["id"]

    anon = TestClient(app)
    mcp_list = anon.post(
        "/mcp",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp_list.status_code == 200
    assert len(mcp_list.json()["result"]["tools"]) >= 8

    # Also works via X-API-Key header
    mcp_ping = anon.post(
        "/mcp",
        headers={"X-API-Key": api_key},
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
    )
    assert mcp_ping.status_code == 200

    # Revoking the key immediately blocks hosted /mcp
    assert alice_client.delete(f"/api/auth/api-keys/{key_id}").status_code == 200
    assert (
        anon.post(
            "/mcp",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
        ).status_code
        == 401
    )


def test_day11_async_job_queue_and_live_sse_streaming(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws_jobs", require_auth=True)
    alice = TestClient(app)
    bob = TestClient(app)

    alice.post("/api/auth/register", json={"email": "a@test.com", "password": "password123"})
    bob.post("/api/auth/register", json={"email": "b@test.com", "password": "password123"})

    # Submit async design job -> 202 Accepted
    sub = alice.post(
        "/api/jobs/design",
        json={"prompt": "USB-C 5V to 3.3V AMS1117 power breakout with status LED", "provider": "demo", "auto_route": True},
    )
    assert sub.status_code == 202
    job_id = sub.json()["job_id"]

    # Bob cannot inspect or stream Alice's job
    assert bob.get(f"/api/jobs/{job_id}").status_code == 404
    assert bob.get(f"/api/jobs/{job_id}/events").status_code == 404

    # Stream SSE until terminal completed event
    events: list[tuple[str, dict]] = []
    with alice.stream("GET", f"/api/jobs/{job_id}/events") as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        cur_ev = ""
        for raw_line in resp.iter_lines():
            line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8")
            if line.startswith("event: "):
                cur_ev = line[7:].strip()
            elif line.startswith("data: "):
                events.append((cur_ev, json.loads(line[6:])))

    ev_names = [e[0] for e in events]
    assert "progress" in ev_names
    assert ev_names[-1] == "completed"
    completed_payload = events[-1][1]
    assert completed_payload["progress_pct"] == 100
    board_id = completed_payload["board_id"]
    assert board_id

    # Job status endpoint reflects completed state and board is persisted
    job_status = alice.get(f"/api/jobs/{job_id}").json()
    assert job_status["status"] == "completed"
    assert alice.get(f"/api/boards/{board_id}").status_code == 200

    # Submit async edit job with SSE streaming
    edit_sub = alice.post(
        f"/api/jobs/boards/{board_id}/edit",
        json={"instruction": "Add a tactile reset button", "provider": "demo", "auto_route": True, "staged": False},
    )
    assert edit_sub.status_code == 202
    edit_jid = edit_sub.json()["job_id"]
    edit_events: list[str] = []
    with alice.stream("GET", f"/api/jobs/{edit_jid}/events") as resp:
        assert resp.status_code == 200
        for raw_line in resp.iter_lines():
            line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8")
            if line.startswith("event: "):
                edit_events.append(line[7:].strip())
    assert edit_events[-1] == "completed"
