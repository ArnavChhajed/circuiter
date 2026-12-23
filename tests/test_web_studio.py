"""Day 6 tests: FastAPI web studio backend, PCB geometry serializer, edit diffs, downloads, and security."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.web import create_app


def test_web_studio_health_index_and_verified_parts(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "Circuiter Studio" in r_home.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_verified = client.get("/api/parts/verified")
    assert r_verified.status_code == 200
    keys = {p["key"] for p in r_verified.json()["parts"]}
    assert {"ams1117_3v3", "esp32_c3_mini_1", "bme280", "usb_c_power_6p"}.issubset(keys)


def test_web_studio_design_edit_route_check_and_downloads(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    # 1. Design a board from a plain-English prompt with auto-routing enabled
    r_design = client.post(
        "/api/design",
        json={
            "prompt": "ESP32-C3 Wi-Fi board with BME280 temperature and humidity sensor",
            "provider": "demo",
            "auto_route": True,
            "opt_in_traces": False,
        },
    )
    assert r_design.status_code == 200, r_design.text
    board = r_design.json()
    board_id = board["board_id"]
    assert board["version"] == 1
    assert board["erc"]["error_count"] == 0
    assert board["datasheet_report"]["passed"] is True
    assert board["route_stats"]["segments_added"] > 0
    assert len(board["pcb_geometry"]["components"]) >= 10
    assert len(board["pcb_geometry"]["segments"]) > 0
    assert not (tmp_path / "opt_in_verified_traces.jsonl").exists()

    # 2. Download Gerbers ZIP, BOM CSV, CPL CSV, and KiCad PCB
    for key in ("gerbers_zip", "bom_csv", "cpl_csv", "kicad_pcb", "kicad_sch"):
        r_dl = client.get(f"/api/boards/{board_id}/download/{key}")
        assert r_dl.status_code == 200
        assert len(r_dl.content) > 20

    # 3. Edit the board and verify PR-style hardware diff is returned
    r_edit = client.post(
        f"/api/boards/{board_id}/edit",
        json={
            "instruction": "Add a green 3.3V status LED indicator",
            "provider": "demo",
            "auto_route": True,
        },
    )
    assert r_edit.status_code == 200, r_edit.text
    edited = r_edit.json()
    assert edited["version"] == 2
    assert edited["diff"] is not None
    added = [c["ref"] for c in edited["diff"]["component_changes"] if c["change_type"] == "added"]
    assert "D_STATUS" in added

    # 4. List boards and re-check datasheet endpoint
    r_list = client.get("/api/boards")
    assert r_list.status_code == 200
    assert any(b["board_id"] == board_id for b in r_list.json()["boards"])

    r_chk = client.post(f"/api/boards/{board_id}/check")
    assert r_chk.status_code == 200
    assert r_chk.json()["passed"] is True


def test_web_studio_rejects_invalid_board_id_and_unknown_artifact(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    assert client.get("/api/boards/..%2Fetc/download/kicad_pcb").status_code in (400, 404)
    assert client.get("/api/boards/not-valid-id").status_code == 400
    assert client.get("/api/boards/0123456789ab").status_code == 404


def test_web_studio_works_gracefully_without_kicad_cli(tmp_path: Path, monkeypatch) -> None:
    from circuiter.web import server as web_server

    monkeypatch.setattr(web_server, "find_kicad_cli", lambda: None)
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    r = client.post(
        "/api/design",
        json={
            "prompt": "USB-C 3.3V sensor board with BME280 and LED",
            "provider": "demo",
            "auto_route": True,
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["erc"] is None
    assert data["drc"] is None
    assert data["datasheet_report"]["passed"] is True
    assert len(data["pcb_geometry"]["components"]) >= 5
    assert len(data["pcb_geometry"]["segments"]) > 0
    assert client.get(f"/api/boards/{data['board_id']}/download/bom_csv").status_code == 200
    assert client.get(f"/api/boards/{data['board_id']}/download/cpl_csv").status_code == 200
    assert client.post(f"/api/boards/{data['board_id']}/export-fab").status_code == 400
