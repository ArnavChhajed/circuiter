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
