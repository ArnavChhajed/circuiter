"""Day 8 tests: 35+ verified JLCPCB parts, reusable sub-circuit blocks, and Datasheet RAG."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from circuiter.agent import CircuitAgent
from circuiter.builder import (
    ALL_BLOCKS,
    CircuitBuilder,
    add_bme280_sensor,
    add_esp32_c3_core,
    add_i2c_pullups,
    add_ldo_3v3_stage,
    add_nmos_low_side_driver,
    add_oled_display_header,
    add_qwiic_i2c_port,
    add_reset_button,
    add_status_led,
    add_usbc_power_input,
)
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.cli import main as cli_main
from circuiter.kicad.cli import run_drc, run_erc
from circuiter.kicad.generator import generate_kicad_project
from circuiter.parts import (
    DATASHEET_CARDS,
    VERIFIED_PARTS,
    build_rag_context,
    list_verified_parts,
    resolve_verified_part,
    search_datasheets,
)
from circuiter.web import create_app


def test_verified_library_has_35_plus_parts_with_valid_metadata() -> None:
    parts = list_verified_parts()
    assert len(parts) >= 35
    assert len(DATASHEET_CARDS) == len(VERIFIED_PARTS)

    categories = {p.category for p in parts}
    for expected_cat in ("mcu", "regulator", "sensor", "interface", "connector", "passive", "led"):
        assert expected_cat in categories

    for tmpl in parts:
        assert tmpl.default_lcsc.startswith("C")
        assert tmpl.datasheet_ref
        assert len(tmpl.pins) >= 2
        spec = resolve_verified_part("X1", tmpl.key, live_sourcing=False)
        assert spec.ref == "X1"
        assert len(spec.pins) == len(tmpl.pins)


def test_reusable_subcircuit_blocks_pass_real_kicad_erc_drc_and_datasheet_checks(tmp_path: Path) -> None:
    assert len(ALL_BLOCKS) >= 10
    b = CircuitBuilder(
        project_name="day8_blocks_board",
        summary_simple="Full ESP32-C3 + BME280 + OLED + Qwiic + Red Alert LED + MOSFET driver board built from verified blocks.",
        width_mm=65.0,
        height_mm=45.0,
    )
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_esp32_c3_core(b, gpio2_net="ALERT_CTRL")
    add_bme280_sensor(b)
    add_i2c_pullups(b)
    add_status_led(b, led_ref="D_PWR", r_ref="R_PWR", color="green", drive_net="3V3")
    add_reset_button(b, target_net="ESP_EN")
    add_qwiic_i2c_port(b)
    add_oled_display_header(b)
    add_nmos_low_side_driver(b, ctrl_net="ALERT_CTRL", load_neg_net="BUZZER_NEG")
    b.add_verified_part("BZ1", "buzzer_passive_5v")
    b.connect("VBUS_5V", ("BZ1", "POS"), is_power=True, voltage_v=5.0)
    b.connect("BUZZER_NEG", ("BZ1", "NEG"))

    ir = b.build()
    ds = run_datasheet_checks(ir)
    assert ds.passed, [f.model_dump() for f in ds.findings]

    proj = generate_kicad_project(ir, tmp_path)
    erc = run_erc(proj.sch_path)
    assert erc.passed and erc.error_count == 0, erc.violations

    drc = run_drc(proj.pcb_path)
    layout_errors = [
        v for v in drc.violations
        if v.get("severity") == "error" and v.get("type") != "unconnected_items"
    ]
    assert layout_errors == [], layout_errors


def test_datasheet_rag_retrieval_and_context_formatting() -> None:
    lipo_hits = search_datasheets("3.3V low dropout LiPo battery regulator", top_k=3)
    assert lipo_hits
    assert lipo_hits[0].card.part_key == "ap2112k_3v3"

    buck_hits = search_datasheets("12V step-down buck converter 3A", top_k=3)
    assert buck_hits
    assert any(h.card.part_key == "mp1584en_buck" for h in buck_hits)

    temp_hits = search_datasheets("I2C temperature sensor alert threshold", top_k=5)
    assert temp_hits
    temp_keys = {h.card.part_key for h in temp_hits}
    assert temp_keys & {"tmp102_temp", "bme280", "sht30_temp_hum"}

    ctx = build_rag_context("USB-C powered ESP32-C3 board with BME280 temperature sensor", top_k=4)
    assert "Relevant Datasheet Notes" in ctx
    assert "ESP32-C3" in ctx or "BME280" in ctx


def test_temperature_red_light_prompt_and_api_mcp_cli_endpoints(tmp_path: Path, capsys) -> None:
    agent = CircuitAgent(provider_name="demo")
    res = agent.design(
        "design a sensor board for temperature that turns on red light when temperature goes above 30 degrees celsius",
        tmp_path / "temp_alert",
    )
    assert res.succeeded and res.ir is not None
    assert res.erc is not None and res.erc.passed
    assert res.datasheet_report is not None and res.datasheet_report.passed
    refs = {c.ref for c in res.ir.components}
    assert {"U2", "U3", "D_ALERT", "R_ALERT"}.issubset(refs)

    # Studio API /api/datasheets/search + MCP search_datasheets
    app = create_app(workspace_dir=tmp_path / "ws")
    client = TestClient(app)

    r_api = client.get("/api/datasheets/search", params={"q": "MOSFET switch 3.3V GPIO", "top_k": 3})
    assert r_api.status_code == 200
    assert any(item["card"]["part_key"] == "ao3400a_nmos" for item in r_api.json()["results"])

    r_mcp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "search_datasheets", "arguments": {"query": "USB-C CC resistors", "top_k": 3}},
        },
    )
    assert r_mcp.status_code == 200
    mcp_data = json.loads(r_mcp.json()["result"]["content"][0]["text"])
    assert mcp_data["count"] >= 1
    assert any(item["card"]["part_key"] == "usb_c_power_6p" for item in mcp_data["results"])

    # CLI search-datasheets
    rc = cli_main(["search-datasheets", "BME280 temperature", "--top-k", "3"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "BME280" in out
