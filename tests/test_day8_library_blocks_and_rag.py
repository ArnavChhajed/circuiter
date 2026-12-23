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


def test_day8_review_regressions(tmp_path: Path) -> None:
    from circuiter.kicad.generator import _default_pad_specs_for_component
    from circuiter.parts.verified_library import get_verified_part

    # 1. Single-row through-hole pads for 1x4 pin headers (2.54mm and fine-pitch 1.27mm)
    oled_comp = resolve_verified_part("J_OLED", "ssd1306_oled_hdr", live_sourcing=False)
    pads = _default_pad_specs_for_component(oled_comp)
    assert len(pads) == 4
    assert all(p.pad_type == "thru_hole" and p.drill_mm == 1.0 and p.y_mm == 0.0 for p in pads)
    assert round(pads[1].x_mm - pads[0].x_mm, 2) == 2.54

    fine_hdr = oled_comp.model_copy(update={"footprint": "PinHeader_1x04_P1.27mm"})
    fine_pads = _default_pad_specs_for_component(fine_hdr)
    assert fine_pads[0].width_mm < 1.27 - 0.2

    # 2. Standalone OLED demo design (no MCU/sensor mentioned) includes controller + I2C pull-ups
    agent = CircuitAgent(provider_name="demo")
    res_oled = agent.design("USB-C board with an OLED display", tmp_path / "oled_only")
    assert res_oled.succeeded and res_oled.ir is not None
    assert "U2" in {c.ref for c in res_oled.ir.components}
    assert res_oled.datasheet_report is not None and res_oled.datasheet_report.passed

    # 3. Alarm-without-LED keyword still emits red alert LED
    res_alarm = agent.design("temperature sensor with an alarm above 30C", tmp_path / "temp_alarm")
    assert res_alarm.succeeded and res_alarm.ir is not None
    assert "D_ALERT" in {c.ref for c in res_alarm.ir.components}

    # 4. ESP32-S3-WROOM-1 native USB pad numbers (Table 3: D-=13, D+=14)
    s3_pins = {p.name: p.number for p in get_verified_part("esp32_s3_wroom_1").pins}
    assert s3_pins["GPIO19_USB_DN"] == "13"
    assert s3_pins["GPIO20_USB_DP"] == "14"

    # 5. RP2040 includes core power & QSPI flash pins
    rp_pins = {p.name for p in get_verified_part("rp2040").pins}
    assert {"DVDD_1", "DVDD_2", "VREG_IN", "VREG_VOUT", "QSPI_SCLK", "QSPI_SS_N", "QSPI_SD0", "QSPI_SD3"}.issubset(rp_pins)

    # 6. Custom I2C pull-up resistance does not inherit 4.7k LCSC code C23162
    b = CircuitBuilder(project_name="custom_i2c", summary_simple="Custom I2C pullups")
    add_i2c_pullups(b, value="2.2k")
    ir = b.build()
    for ref in ("R_I2C_SDA", "R_I2C_SCL"):
        comp = ir.component_by_ref(ref)
        assert comp is not None and comp.value == "2.2k"
        assert comp.sourcing.lcsc_part is None
