"""Day 14 Beta QA: landing page, deployment configs, and 10-board end-to-end KiCad 8 verification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from circuiter.agent import CircuitAgent, DemoProvider
from circuiter.builder import CircuitBuilder
from circuiter.builder.blocks import (
    add_bme280_sensor,
    add_esp32_c3_core,
    add_i2c_pullups,
    add_ldo_3v3_stage,
    add_status_led,
    add_usbc_power_input,
)
from circuiter.kicad.generator import generate_kicad_project
from circuiter.pcb import estimate_jlcpcb_cost, export_jlcpcb_fab_package, route_pcb, run_prefab_checklist
from circuiter.web import create_app


_NINE_AGENT_PROMPTS = [
    ("01_power_breakout", "Design a USB-C 5V to 3.3V regulated power breakout board with green status LED"),
    ("02_esp32_core", "Design a USB-C powered ESP32-C3 Wi-Fi board with reset button and status LED"),
    ("03_bme280_sensor", "Design a USB-C powered ESP32-C3 board with BME280 temperature sensor"),
    ("04_temp_red_alert", "Design a temperature sensor board that turns on a red alert light above 30C"),
    ("05_oled_controller", "Design a USB-C powered OLED display controller board with ESP32-C3"),
    ("06_qwiic_hub", "Design a USB-C powered ESP32-C3 Qwiic I2C sensor expansion hub"),
    ("07_weather_station", "Design an ESP32-C3 weather station with BME280 sensor, OLED display, and Qwiic port"),
    ("08_power_with_reset", "Design a USB-C 5V to 3.3V power breakout with reset button and status LED"),
    ("09_sensor_reset_led", "Design a USB-C ESP32-C3 BME280 board with reset button and blue status LED"),
]


def test_landing_page_and_studio_routes(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws")
    client = TestClient(app)

    r_land = client.get("/")
    assert r_land.status_code == 200
    assert "Circuiter Studio" in r_land.text
    assert "/studio" in r_land.text

    r_studio = client.get("/studio")
    assert r_studio.status_code == 200
    assert "Circuiter Studio" in r_studio.text
    assert 'id="pcb-svg"' in r_studio.text


def test_deployment_configs_and_guide_present() -> None:
    root = Path(__file__).resolve().parents[1]
    fly = (root / "fly.toml").read_text(encoding="utf-8")
    render = (root / "render.yaml").read_text(encoding="utf-8")
    railway = json.loads((root / "railway.json").read_text(encoding="utf-8"))
    guide = (root / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")

    assert "/api/health" in fly and 'destination = "/data"' in fly
    assert "healthCheckPath: /api/health" in render and "mountPath: /data" in render
    assert railway["deploy"]["healthcheckPath"] == "/api/health"
    assert "Fly.io" in guide and "Render" in guide and "Railway" in guide


@pytest.mark.parametrize("slug,prompt", _NINE_AGENT_PROMPTS)
def test_beta_qa_nine_agent_boards_end_to_end(tmp_path: Path, slug: str, prompt: str) -> None:
    out_dir = tmp_path / slug
    agent = CircuitAgent(provider=DemoProvider())
    res = agent.design(prompt, out_dir)

    assert res.succeeded, f"{slug} failed agent loop: {res.attempts}"
    assert res.ir is not None
    assert res.erc is not None and res.erc.passed and res.erc.error_count == 0
    assert res.explanation_path is not None and Path(res.explanation_path).exists()
    assert len(Path(res.explanation_path).read_text(encoding="utf-8")) > 100
    assert res.schematic_path is not None and res.pcb_path is not None

    # Route, export JLCPCB fab package, estimate cost, and verify full pre-fab sign-off
    route_res = route_pcb(res.pcb_path)
    assert route_res.unrouted_nets == []
    assert route_res.segments_added > 0

    fab_dir = out_dir / "fab"
    pkg = export_jlcpcb_fab_package(res.ir, res.pcb_path, fab_dir)
    assert Path(pkg.gerber_zip).exists() and Path(pkg.bom_csv).exists() and Path(pkg.cpl_csv).exists()

    cost = estimate_jlcpcb_cost(res.ir, quantity=5, include_assembly=True)
    assert cost.estimated_total_usd > 0 and cost.estimated_per_board_usd > 0

    prefab = run_prefab_checklist(res.ir, sch_path=res.schematic_path, pcb_path=res.pcb_path, fab_dir=fab_dir)
    assert prefab.ready_to_order is True, f"{slug} failed pre-fab checklist: {prefab.model_dump()}"
    assert prefab.fail_count == 0


def test_beta_qa_board_10_4layer_pours_and_mounting_holes_end_to_end(tmp_path: Path) -> None:
    b = CircuitBuilder("beta_4layer_sensor", "4-layer ESP32-C3 + BME280 sensor board", width_mm=58.0, height_mm=44.0)
    b.set_4layer_stackup()
    b.add_mounting_holes(hole_diameter_mm=3.2)
    b.add_silkscreen_label("CIRCUITER BETA 4L", x_mm=29.0, y_mm=3.0)
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_esp32_c3_core(b)
    add_bme280_sensor(b)
    add_i2c_pullups(b)
    add_status_led(b)
    b.add_copper_pour("GND", layer="In1.Cu")
    b.add_copper_pour("3V3", layer="In2.Cu")
    ir = b.build()

    proj = generate_kicad_project(ir, tmp_path / "board10")
    route_pcb(proj.pcb_path)
    fab_dir = tmp_path / "board10" / "fab"
    pkg = export_jlcpcb_fab_package(ir, proj.pcb_path, fab_dir)
    assert Path(pkg.gerber_zip).exists() and Path(pkg.bom_csv).exists() and Path(pkg.cpl_csv).exists()

    cost = estimate_jlcpcb_cost(ir, quantity=5, include_assembly=True)
    assert cost.pcb_fab_usd == 7.00  # 4-layer JLCPCB prototype tier

    prefab = run_prefab_checklist(ir, sch_path=proj.sch_path, pcb_path=proj.pcb_path, fab_dir=fab_dir)
    assert prefab.ready_to_order is True, f"Board 10 failed pre-fab checklist: {prefab.model_dump()}"
    assert prefab.fail_count == 0
