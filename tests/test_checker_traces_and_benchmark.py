"""Tests for Day 5: Datasheet sanity checker, opt-in training trace logger, and 20-task benchmark."""

from __future__ import annotations

import json
from pathlib import Path

from circuiter import (
    BENCHMARK_TASKS,
    CircuitAgent,
    CircuitBuilder,
    TraceLogger,
    export_sft_jsonl,
    run_benchmark,
    run_datasheet_checks,
)
from circuiter.cli import main as cli_main
from circuiter.data.benchmark import _build_base_esp32_sensor_ir


def test_datasheet_checker_passes_clean_esp32_sensor_board() -> None:
    ir = _build_base_esp32_sensor_ir()
    report = run_datasheet_checks(ir)
    assert report.passed is True
    assert report.error_count == 0


def test_datasheet_checker_catches_abs_max_ldo_dropout_i2c_usb_cc_en_and_led_bugs() -> None:
    b = CircuitBuilder("buggy_board", "Intentional datasheet violations")

    # USB-C without 5.1k CC pull-downs
    b.add_verified_part("J1", "usb_c_power_6p")
    # AMS1117-3.3 fed with only 3.8V (< 3.3V + 1.1V dropout)
    b.add_verified_part("U1", "ams1117_3v3")
    # BME280 accidentally wired to 5V (exceeds 3.6V abs max) + I2C without pull-ups
    b.add_verified_part("U3", "bme280")
    # ESP32 with unconnected EN pin
    b.add_verified_part("U2", "esp32_c3_mini_1")
    # LED wired directly across 5V and GND without a resistor
    b.add_verified_part("D1", "led_0603_green")

    b.add_power_rail("5V", 5.0, 500, source_ref="J1")
    b.add_power_rail("3V3", 3.3, 500, source_ref="U1")
    b.add_power_rail("3V8", 3.8, 500, source_ref="J1")

    b.connect("5V", ("J1", "VBUS"), ("J1", "VBUS_2"))
    b.connect("GND", ("J1", "GND"), ("J1", "GND_2"))
    b.connect("3V8", ("U1", "VIN"))
    b.connect("3V3", ("U1", "VOUT"))
    b.connect("GND", ("U1", "GND"))
    b.connect("5V", ("U3", "VDD"), ("U3", "VDDIO"))
    b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"))
    b.connect("I2C_SDA", ("U3", "SDI"))
    b.connect("I2C_SCL", ("U3", "SCK"))
    b.connect("3V3", ("U2", "3V3"))
    b.connect("GND", ("U2", "GND"))
    b.connect("5V", ("D1", "A"))
    b.connect("GND", ("D1", "K"))

    report = run_datasheet_checks(b.build())
    assert report.passed is False
    found_rules = {f.rule_id for f in report.findings if f.severity == "error"}
    assert "USB_C_CC_PULLDOWNS" in found_rules
    assert "LDO_DROPOUT" in found_rules
    assert "ABS_MAX_VOLTAGE" in found_rules
    assert "I2C_PULLUPS" in found_rules
    assert "ESP32_EN_PULLUP" in found_rules
    assert "LED_CURRENT_LIMIT" in found_rules


def test_trace_logger_enforces_opt_in_and_exports_sft_jsonl(tmp_path: Path) -> None:
    # 1. Default opt_in=False MUST NEVER write any file
    private_trace = tmp_path / "private_traces.jsonl"
    private_logger = TraceLogger(private_trace)
    agent_private = CircuitAgent(provider_name="demo", trace_logger=private_logger)
    res1 = agent_private.design("USB-C 3.3V power board with green status LED", tmp_path / "run_priv")
    assert res1.succeeded is True
    assert not private_trace.exists()

    # 2. Explicit opt_in=True logs verified trace and exports chat-SFT JSONL
    optin_trace = tmp_path / "verified_traces.jsonl"
    optin_logger = TraceLogger(optin_trace, opt_in=True)
    agent_optin = CircuitAgent(provider_name="demo", trace_logger=optin_logger)
    res2 = agent_optin.design("ESP32-C3 Wi-Fi board with BME280 sensor", tmp_path / "run_optin")
    assert res2.succeeded is True
    assert optin_trace.exists()

    sft_path = tmp_path / "sft_dataset.jsonl"
    n_exported = export_sft_jsonl(optin_trace, sft_path)
    assert n_exported == 1
    row = json.loads(sft_path.read_text(encoding="utf-8").strip())
    assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
    assert "CircuitBuilder" in row["messages"][2]["content"]


def test_full_20_task_benchmark_passes_and_cli_check_works(tmp_path: Path) -> None:
    assert len(BENCHMARK_TASKS) == 20
    trace_file = tmp_path / "bench_traces.jsonl"
    logger = TraceLogger(trace_file, opt_in=True)

    report = run_benchmark(provider_name="demo", out_dir=tmp_path / "bench_out", trace_logger=logger)
    assert report.total == 20
    assert report.passed == 20, report.to_markdown()
    assert report.pass_rate_pct == 100.0
    assert trace_file.exists()

    # CLI `circuiter check` on a clean board returns 0
    ir_file = tmp_path / "clean.circuiter.json"
    ir_file.write_text(_build_base_esp32_sensor_ir().model_dump_json(indent=2), encoding="utf-8")
    assert cli_main(["check", str(ir_file)]) == 0


def test_review_regressions_voltage_cc_short_spi_sclk_unchecked_traces_and_required_parts(tmp_path: Path) -> None:
    from circuiter.data.benchmark import _missing_required_parts

    # 1. Unchecked KiCad runs must NOT be logged as verified training data
    unchecked_trace = tmp_path / "unchecked.jsonl"
    logger = TraceLogger(unchecked_trace, opt_in=True, verified_only=True)
    agent_unchecked = CircuitAgent(provider_name="demo", run_kicad_checks=False, trace_logger=logger)
    res = agent_unchecked.design("USB-C 3.3V power board", tmp_path / "unchecked_out")
    assert res.succeeded is True
    assert not unchecked_trace.exists()

    # 2. Explicit NetSpec.voltage_v (VCC_SENSOR=5V) caught, +2.5V NOT misread as 5V,
    #    shorted USB-C CC1/CC2 caught, SPI_SCLK passes, I2C_CLK/I2C_DATA caught.
    b = CircuitBuilder("edge_cases", "Edge case datasheet checks")
    b.add_verified_part("J1", "usb_c_power_6p")
    b.add_verified_part("R_CC", "resistor_0603", value="5.1k")
    b.add_verified_part("U3", "bme280")
    b.add_verified_part("U4", "bme280")

    # Shorted CC1 & CC2 sharing one 5.1k resistor
    b.connect("USB_CC_SHARED", ("J1", "CC1"), ("J1", "CC2"), ("R_CC", "1"))
    b.connect("GND", ("J1", "GND"), ("J1", "GND_2"), ("R_CC", "2"), ("U3", "GND_1"), ("U3", "GND_2"), ("U4", "GND_1"), ("U4", "GND_2"))
    # Explicit 5V via connect(voltage_v=5.0) without add_power_rail
    b.connect("VCC_SENSOR", ("U3", "VDD"), ("U3", "VDDIO"), is_power=True, voltage_v=5.0)
    # +2.5V rail name must NOT be misread as 5V
    b.connect("+2.5V", ("U4", "VDD"), ("U4", "VDDIO"), is_power=True)
    # SPI_SCLK must NOT trigger I2C_PULLUPS; I2C_CLK and I2C_DATA MUST trigger it
    b.connect("SPI_SCLK", ("U3", "SCK"))
    b.connect("I2C_CLK", ("U4", "SCK"))
    b.connect("I2C_DATA", ("U4", "SDI"))

    report = run_datasheet_checks(b.build())
    abs_max_comps = {c for f in report.findings if f.rule_id == "ABS_MAX_VOLTAGE" for c in f.components}
    assert "U3" in abs_max_comps
    assert "U4" not in abs_max_comps

    cc_findings = [f for f in report.findings if f.rule_id == "USB_C_CC_PULLDOWNS"]
    assert any("shorted" in f.title.lower() for f in cc_findings)

    i2c_nets = {n for f in report.findings if f.rule_id == "I2C_PULLUPS" for n in f.nets}
    assert "SPI_SCLK" not in i2c_nets
    assert {"I2C_CLK", "I2C_DATA"}.issubset(i2c_nets)

    # 3. Benchmark required-parts gate rejects missing requested parts
    base_ir = _build_base_esp32_sensor_ir()
    assert _missing_required_parts(base_ir.components, ["ESP32", "BME280"]) == []
    assert _missing_required_parts(base_ir.components, ["ESP32", "SW"]) == ["SW"]
