"""Tests for Studio v2 Hardware Advisor chatbot, enriched PCB pin geometry, and UI routes."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.web.server import create_app


def test_advisor_asks_questions_with_recommendations(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    res = client.post(
        "/api/chat/advise",
        json={"message": "I want to build a small smart desk monitor", "provider": "demo"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "design"
    assert data["ready_to_build"] is True
    assert len(data["questions"]) >= 2
    assert data["suggested_prompt"]
    # Every question should have at least one recommended option
    for q in data["questions"]:
        assert q["topic"]
        assert q["question"]
        assert any(opt["recommended"] for opt in q["options"])


def test_advisor_refuses_mains_and_suggests_safe_dc(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    res = client.post(
        "/api/chat/advise",
        json={"message": "Design a 240V AC mains wall dimmer", "provider": "demo"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ready_to_build"] is False
    assert "24V" in data["reply"]
    assert any(q["id"] == "safe_power" for q in data["questions"])


def test_advisor_reviews_existing_board_and_geometry_has_pin_names(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    design = client.post(
        "/api/design",
        json={
            "prompt": "USB-C 5V to 3.3V ESP32-C3 temperature sensor board with BME280 and green status LED",
            "provider": "demo",
            "auto_route": True,
        },
    )
    assert design.status_code == 200
    board = design.json()
    board_id = board["board_id"]

    # Enriched pcb_geometry includes category + pin_name on pads
    geom_comps = board["pcb_geometry"]["components"]
    assert len(geom_comps) >= 5
    named_pads = [
        p["pin_name"]
        for c in geom_comps
        for p in c.get("pads", [])
        if p.get("pin_name")
    ]
    assert len(named_pads) >= 4
    assert any("category" in c for c in geom_comps)

    # Advisor reviews the existing board in edit mode
    adv = client.post(
        "/api/chat/advise",
        json={
            "message": "Review my current board and suggest improvements",
            "board_id": board_id,
            "provider": "demo",
        },
    )
    assert adv.status_code == 200
    adata = adv.json()
    assert adata["mode"] == "edit"
    assert len(adata["questions"]) >= 1


def test_studio_v2_ui_elements_served(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    html = client.get("/studio").text
    for marker in (
        'data-chatmode="advisor"',
        'data-chatmode="build"',
        'data-canvas="schematic"',
        'data-canvas="pcb"',
        'data-canvas="split"',
        'id="quick-find"',
        'id="btn-measure"',
        'id="lyr-pins"',
        'data-tab="prefab"',
        'id="comp-inspector"',
    ):
        assert marker in html, f"Missing Studio v2 marker: {marker}"


def test_without_mounting_holes_leaves_board_undrilled(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    design = client.post(
        "/api/design",
        json={
            "prompt": "USB-C 5V to 3.3V ESP32-C3 sensor board with BME280, compact PCB without mounting holes",
            "provider": "demo",
            "auto_route": False,
        },
    )
    assert design.status_code == 200
    board = design.json()
    assert board["ir"]["board"]["mounting_holes"] == []
