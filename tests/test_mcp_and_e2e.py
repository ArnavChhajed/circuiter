"""Day 7 tests: Circuiter MCP server (JSON-RPC 2.0 stdio + FastAPI /mcp) and 5-board E2E validation."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.mcp import CircuiterMCPServer
from circuiter.web import create_app


def test_mcp_http_protocol_and_all_hardware_tools(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path)
    client = TestClient(app)

    # 1. initialize
    r_init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r_init.status_code == 200
    init_body = r_init.json()
    assert init_body["result"]["serverInfo"]["name"] == "circuiter-mcp"

    # 2. tools/list has all 8 PCBEditor-class hardware tools
    r_list = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert r_list.status_code == 200
    tool_names = {t["name"] for t in r_list.json()["result"]["tools"]}
    expected_tools = {
        "design_board",
        "edit_board",
        "route_board",
        "review_board",
        "run_drc",
        "search_parts",
        "import_kicad",
        "export_board",
    }
    assert expected_tools.issubset(tool_names)

    # 3. design_board
    r_design = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "design_board",
                "arguments": {
                    "prompt": "ESP32-C3 Wi-Fi board with BME280 temperature and humidity sensor",
                    "provider": "demo",
                    "auto_route": True,
                },
            },
        },
    )
    assert r_design.status_code == 200
    design_res = r_design.json()["result"]
    assert design_res["isError"] is False
    board = design_res["structuredContent"]
    board_id = board["board_id"]
    assert board["erc_errors"] == 0
    assert board["drc_layout_errors"] == 0
    assert board["datasheet_passed"] is True
    assert Path(board["gerbers_zip"]).exists()

    # 4. review_board
    r_rev = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "review_board", "arguments": {"board_id": board_id}},
        },
    )
    rev = r_rev.json()["result"]["structuredContent"]
    assert rev["erc_errors"] == 0
    assert rev["drc_layout_errors"] == 0
    assert rev["datasheet_report"]["passed"] is True

    # 5. run_drc + route_board
    r_drc = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "run_drc", "arguments": {"board_id": board_id}},
        },
    )
    assert r_drc.json()["result"]["structuredContent"]["passed"] is True

    r_route = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "route_board", "arguments": {"board_id": board_id}},
        },
    )
    assert r_route.json()["result"]["structuredContent"]["drc_layout_errors"] == 0

    # 6. edit_board -> adds status LED and returns diff
    r_edit = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "edit_board",
                "arguments": {
                    "board_id": board_id,
                    "instruction": "Add a green 3.3V status LED with a 1k current-limiting resistor",
                    "provider": "demo",
                    "auto_route": True,
                },
            },
        },
    )
    edit_sc = r_edit.json()["result"]["structuredContent"]
    assert edit_sc["version"] == 2
    assert edit_sc["datasheet_passed"] is True
    assert "D_STATUS" in edit_sc["diff_markdown"]

    # 7. export_board
    r_exp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "export_board", "arguments": {"board_id": board_id}},
        },
    )
    exp_sc = r_exp.json()["result"]["structuredContent"]
    assert exp_sc["gerber_count"] >= 6
    assert exp_sc["bom_rows"] >= 5
    assert exp_sc["cpl_rows"] >= 10

    # 8. import_kicad round-trip from the generated KiCad files
    sch_files = list((tmp_path / board_id).glob("*.kicad_sch"))
    pcb_files = list((tmp_path / board_id).glob("*.kicad_pcb"))
    assert sch_files and pcb_files
    r_imp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "import_kicad",
                "arguments": {
                    "schematic_path": str(sch_files[0]),
                    "pcb_path": str(pcb_files[0]),
                },
            },
        },
    )
    imp_sc = r_imp.json()["result"]["structuredContent"]
    assert imp_sc["board_id"] != board_id
    assert imp_sc["component_count"] >= 10


def test_mcp_stdio_cli_handshake(tmp_path: Path) -> None:
    req_lines = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "circuiter.cli", "mcp", "--workspace", str(tmp_path)],
        input=req_lines,
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    responses = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(responses) == 2
    assert responses[0]["id"] == 1
    assert responses[0]["result"]["serverInfo"]["name"] == "circuiter-mcp"
    assert len(responses[1]["result"]["tools"]) >= 9


def test_e2e_five_reference_boards_pass_erc_drc_datasheet_and_fab(tmp_path: Path) -> None:
    """End-to-end validation across 5 distinct reference boards from prompt to JLCPCB fab ZIP."""
    prompts = [
        "USB-C 5V to 3.3V AMS1117 power supply breakout board",
        "USB-C 3.3V power breakout with a green power status LED",
        "ESP32-C3 Wi-Fi mini board powered by USB-C",
        "ESP32-C3 Wi-Fi weather sensor node with BME280 temperature and humidity sensor",
        "ESP32-C3 + BME280 sensor board with green status LED and tactile reset button",
    ]
    mcp = CircuiterMCPServer(workspace_dir=tmp_path)

    for idx, prompt in enumerate(prompts, start=1):
        res = mcp.call_tool("design_board", {"prompt": prompt, "provider": "demo", "auto_route": True})
        assert res["erc_errors"] == 0, f"Board {idx} ERC failed: {prompt}"
        assert res["drc_layout_errors"] == 0, f"Board {idx} DRC layout failed: {prompt}"
        assert res["datasheet_passed"] is True, f"Board {idx} datasheet check failed: {prompt}"
        assert res["route_stats"]["segments_added"] >= 1, f"Board {idx} produced no traces: {prompt}"

        zip_path = Path(res["gerbers_zip"])
        assert zip_path.exists()
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            assert any(n.endswith(".gbr") or n.endswith(".gtl") or n.endswith(".gbl") for n in names)
            assert any(n.endswith(".drl") for n in names)

        assert Path(res["bom_csv"]).read_text(encoding="utf-8").startswith("Comment,Designator,Footprint,LCSC Part #")
        assert Path(res["cpl_csv"]).read_text(encoding="utf-8").startswith("Designator,Val,Package,Mid X,Mid Y,Rotation,Layer")
