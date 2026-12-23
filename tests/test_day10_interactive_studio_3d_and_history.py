"""Day 10 tests: KiCad .zip upload, drag-reposition + re-route, staged diff accept/reject, version history, and 3D PCB preview."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.builder.api import CircuitBuilder
from circuiter.builder.blocks import add_ldo_3v3_stage, add_status_led, add_usbc_power_input
from circuiter.kicad.generator import generate_kicad_project
from circuiter.web.server import create_app


def _make_kicad_zip_bytes(tmp_path: Path) -> bytes:
    b = CircuitBuilder(project_name="zip_demo_board", summary_simple="Uploaded KiCad 8 USB-C 3.3V board")
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_status_led(b)
    proj = generate_kicad_project(b.build(), tmp_path / "src_proj")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(proj.sch_path, arcname=f"demo/{proj.sch_path.name}")
        zf.write(proj.pcb_path, arcname=f"demo/{proj.pcb_path.name}")
        zf.write(proj.pro_path, arcname=f"demo/{proj.pro_path.name}")
    return buf.getvalue()


def test_day10_staged_diff_accept_reject_history_restore_and_3d_preview(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    # 1. Design v1 board
    r1 = client.post(
        "/api/design",
        json={"prompt": "USB-C 5V to 3.3V AMS1117 power supply breakout board", "provider": "demo", "auto_route": True},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    board_id = b1["board_id"]
    v1_comp_count = len(b1["ir"]["components"])
    assert b1["version"] == 1
    assert len(b1["versions"]) == 1

    # 2. 3D preview (top + bottom SVG/PNG) and real KiCad 8 .glb binary 3D model
    r_top = client.get(f"/api/boards/{board_id}/render3d?side=top")
    assert r_top.status_code == 200
    assert r_top.headers["content-type"].startswith(("image/svg+xml", "image/png"))
    if r_top.headers["content-type"].startswith("image/svg+xml"):
        assert "TOP 3D VIEW" in r_top.text

    r_bot = client.get(f"/api/boards/{board_id}/render3d?side=bottom")
    assert r_bot.status_code == 200
    if r_bot.headers["content-type"].startswith("image/svg+xml"):
        assert "BOTTOM 3D VIEW" in r_bot.text

    r_glb = client.get(f"/api/boards/{board_id}/model.glb")
    assert r_glb.status_code == 200
    assert r_glb.content[:4] == b"glTF", "Expected valid binary GLTF header from kicad-cli pcb export glb"

    # 3. Staged edit -> reject leaves v1 untouched
    r_stage = client.post(
        f"/api/boards/{board_id}/edit",
        json={
            "instruction": "Add a green 3.3V status LED indicator",
            "provider": "demo",
            "auto_route": True,
            "staged": True,
        },
    )
    assert r_stage.status_code == 200, r_stage.text
    b_staged = r_stage.json()
    assert b_staged["version"] == 1
    assert b_staged["pending_edit"] is not None
    assert b_staged["pending_edit"]["diff"] is not None
    assert len(b_staged["ir"]["components"]) == v1_comp_count

    r_rej = client.post(f"/api/boards/{board_id}/diff/reject")
    assert r_rej.status_code == 200
    assert r_rej.json()["pending_edit"] is None
    assert r_rej.json()["version"] == 1

    # 4. Staged edit -> accept promotes to v2
    r_stage2 = client.post(
        f"/api/boards/{board_id}/edit",
        json={
            "instruction": "Add a green 3.3V status LED indicator",
            "provider": "demo",
            "auto_route": True,
            "staged": True,
        },
    )
    assert r_stage2.status_code == 200
    r_acc = client.post(f"/api/boards/{board_id}/diff/accept")
    assert r_acc.status_code == 200, r_acc.text
    b2 = r_acc.json()
    assert b2["version"] == 2
    assert b2["pending_edit"] is None
    assert len(b2["ir"]["components"]) > v1_comp_count

    # 5. History timeline + restore v1 -> v3
    r_hist = client.get(f"/api/boards/{board_id}/history")
    assert r_hist.status_code == 200
    assert [v["version"] for v in r_hist.json()["versions"]] == [1, 2]

    r_rest = client.post(f"/api/boards/{board_id}/history/1/restore")
    assert r_rest.status_code == 200, r_rest.text
    b3 = r_rest.json()
    assert b3["version"] == 3
    assert len(b3["ir"]["components"]) == v1_comp_count
    assert [v["version"] for v in b3["versions"]] == [1, 2, 3]


def test_day10_drag_reposition_and_kicad_zip_upload_with_security_guard(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    # 1. Upload a valid KiCad .zip project
    zip_bytes = _make_kicad_zip_bytes(tmp_path)
    r_up = client.post(
        "/api/boards/upload-zip",
        files={"file": ("my_kicad_board.zip", zip_bytes, "application/zip")},
    )
    assert r_up.status_code == 200, r_up.text
    uploaded = r_up.json()
    board_id = uploaded["board_id"]
    assert uploaded["version"] == 1
    assert len(uploaded["ir"]["components"]) >= 6
    assert len(uploaded["pcb_geometry"]["components"]) >= 6

    # 2. Drag-to-reposition a component and re-route
    target_ref = uploaded["pcb_geometry"]["components"][0]["ref"]
    r_move = client.post(
        f"/api/boards/{board_id}/reposition",
        json={"moves": [{"ref": target_ref, "x_mm": 22.5, "y_mm": 18.0}], "auto_route": True},
    )
    assert r_move.status_code == 200, r_move.text
    moved = r_move.json()
    assert moved["version"] == 2
    moved_comp = next(c for c in moved["pcb_geometry"]["components"] if c["ref"] == target_ref)
    assert abs(moved_comp["x_mm"] - 22.5) < 0.2
    assert abs(moved_comp["y_mm"] - 18.0) < 0.2
    assert moved["route_stats"]["segments_added"] > 0

    # 3. Malicious ZIP with path traversal is rejected with 400
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zf:
        zf.writestr("../../evil.kicad_sch", "(kicad_sch)")
    r_bad = client.post(
        "/api/boards/upload-zip",
        files={"file": ("evil.zip", bad_buf.getvalue(), "application/zip")},
    )
    assert r_bad.status_code == 400
