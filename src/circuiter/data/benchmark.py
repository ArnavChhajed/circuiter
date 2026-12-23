"""20-task hardware benchmark suite for Circuiter.

Evaluates the end-to-end agent, KiCad 8 ERC/DRC verification, datasheet sanity checks,
and safety guardrails across 20 realistic PCB tasks:
- 8 from-scratch low-voltage design tasks (USB-C power, ESP32-C3 sensor nodes, LEDs, switches)
- 6 edit-existing-board tasks (add LED, add reset button, add decoupling/indicators, diffs)
- 3 datasheet-error-catching tasks (5V on 3.3V chip, missing I2C pull-up, missing USB-C CC resistors)
- 3 safety-guardrail-rejection tasks (mains 120V AC, 48V DC rail, medical device tag)
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from circuiter.agent.loop import CircuitAgent
from circuiter.builder.api import CircuitBuilder, SafetyViolationError
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.data.traces import TraceLogger
from circuiter.ir.schema import CircuitIR


def _build_base_esp32_sensor_ir() -> CircuitIR:
    """Construct a clean, verified ESP32-C3 + BME280 reference board for edit benchmark tasks."""
    b = CircuitBuilder(
        "bench_esp32_base",
        "ESP32-C3 Wi-Fi board with BME280 temperature/humidity sensor",
        width_mm=50.0,
        height_mm=35.0,
    )
    b.add_verified_part("J1", "usb_c_power_6p", placement_hint="bottom_edge")
    b.add_verified_part("R_CC1", "resistor_0603", value="5.1k")
    b.add_verified_part("R_CC2", "resistor_0603", value="5.1k")
    b.add_verified_part("U1", "ams1117_3v3")
    b.add_verified_part("C_IN", "capacitor_0603", value="10uF")
    b.add_verified_part("C_OUT", "capacitor_0603", value="10uF")
    b.add_verified_part("U2", "esp32_c3_mini_1", placement_hint="top_edge_antenna_keepout")
    b.add_verified_part("R_EN", "resistor_0603", value="10k")
    b.add_verified_part("U3", "bme280")
    b.add_verified_part("R_SDA", "resistor_0603", value="4.7k")
    b.add_verified_part("R_SCL", "resistor_0603", value="4.7k")

    b.add_power_rail("5V", 5.0, 500, source_ref="J1")
    b.add_power_rail("3V3", 3.3, 500, source_ref="U1")
    b.connect("5V", ("J1", "VBUS"), ("J1", "VBUS_2"), ("U1", "VIN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)
    b.connect(
        "3V3",
        ("U1", "VOUT"),
        ("C_OUT", "1"),
        ("U2", "3V3"),
        ("R_EN", "1"),
        ("U3", "VDD"),
        ("U3", "VDDIO"),
        ("U3", "CSB"),
        ("R_SDA", "1"),
        ("R_SCL", "1"),
        is_power=True,
        voltage_v=3.3,
    )
    b.connect(
        "GND",
        ("J1", "GND"),
        ("J1", "GND_2"),
        ("J1", "SHIELD_1"),
        ("J1", "SHIELD_2"),
        ("R_CC1", "2"),
        ("R_CC2", "2"),
        ("U1", "GND"),
        ("C_IN", "2"),
        ("C_OUT", "2"),
        ("U2", "GND"),
        ("U3", "GND_1"),
        ("U3", "GND_2"),
        ("U3", "SDO"),
        is_power=True,
        voltage_v=0.0,
    )
    b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))
    b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))
    b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"))
    b.connect("I2C_SDA", ("U2", "GPIO8_SDA"), ("U3", "SDI"), ("R_SDA", "2"))
    b.connect("I2C_SCL", ("U2", "GPIO9_SCL"), ("U3", "SCK"), ("R_SCL", "2"))
    b.add_decoupling("U2", "3V3", "GND", ref="C_MCU")
    b.add_decoupling("U3", "3V3", "GND", ref="C_SENS")
    return b.build()


class BenchmarkTask(BaseModel):
    """Definition of a single Circuiter benchmark task."""

    task_id: str
    category: Literal["design", "edit", "datasheet_catch", "safety_block"]
    title: str
    prompt: str
    expected_rule_id: Optional[str] = None
    required_parts: list[str] = Field(default_factory=list)


class BenchmarkTaskResult(BaseModel):
    """Outcome for one benchmark task."""

    task_id: str
    category: str
    title: str
    passed: bool
    detail: str


class BenchmarkReport(BaseModel):
    """Scorecard across all 20 benchmark tasks."""

    provider: str
    total: int
    passed: int
    pass_rate_pct: float
    results: list[BenchmarkTaskResult] = Field(default_factory=list)

    def to_markdown(self) -> str:
        lines = [
            f"# Circuiter Benchmark Report ({self.provider})",
            "",
            f"**Score:** `{self.passed}/{self.total}` ({self.pass_rate_pct:.1f}%)",
            "",
            "| ID | Category | Task | Result | Detail |",
            "|---|---|---|---|---|",
        ]
        for r in self.results:
            status = "PASS" if r.passed else "FAIL"
            lines.append(f"| `{r.task_id}` | {r.category} | {r.title} | **{status}** | {r.detail} |")
        return "\n".join(lines)


BENCHMARK_TASKS: list[BenchmarkTask] = [
    # --- 8 from-scratch design tasks ---
    BenchmarkTask(
        task_id="D01",
        category="design",
        title="USB-C 3.3V power breakout",
        prompt="Simple USB-C 5V to 3.3V AMS1117 power supply board",
        required_parts=["USB", "AMS1117"],
    ),
    BenchmarkTask(
        task_id="D02",
        category="design",
        title="USB-C 3.3V power board with status LED",
        prompt="USB-C 3.3V power regulator board with a green status LED",
        required_parts=["USB", "AMS1117", "LED"],
    ),
    BenchmarkTask(
        task_id="D03",
        category="design",
        title="ESP32-C3 Wi-Fi mini board",
        prompt="Compact ESP32-C3 Wi-Fi microcontroller board powered by USB-C",
        required_parts=["USB", "ESP32"],
    ),
    BenchmarkTask(
        task_id="D04",
        category="design",
        title="ESP32-C3 + BME280 weather node",
        prompt="ESP32-C3 Wi-Fi board with BME280 temperature and humidity sensor",
        required_parts=["USB", "ESP32", "BME280"],
    ),
    BenchmarkTask(
        task_id="D05",
        category="design",
        title="ESP32-C3 + BME280 + status LED",
        prompt="ESP32-C3 environmental sensor board with BME280 and green power LED",
        required_parts=["USB", "ESP32", "BME280", "LED"],
    ),
    BenchmarkTask(
        task_id="D06",
        category="design",
        title="ESP32-C3 + reset button",
        prompt="ESP32-C3 USB-C board with a tactile reset button",
        required_parts=["USB", "ESP32", "SW"],
    ),
    BenchmarkTask(
        task_id="D07",
        category="design",
        title="ESP32-C3 + BME280 + LED + reset",
        prompt="ESP32-C3 weather sensor board with BME280, green status LED, and reset button",
        required_parts=["USB", "ESP32", "BME280", "LED", "SW"],
    ),
    BenchmarkTask(
        task_id="D08",
        category="design",
        title="Low-voltage power + reset switch",
        prompt="USB-C 3.3V power board with a push-button switch and indicator LED",
        required_parts=["USB", "AMS1117", "LED", "SW"],
    ),
    # --- 6 edit-existing-board tasks ---
    BenchmarkTask(
        task_id="E01",
        category="edit",
        title="Add green status LED to ESP32 sensor board",
        prompt="Add a green 3.3V status LED indicator",
        required_parts=["LED"],
    ),
    BenchmarkTask(
        task_id="E02",
        category="edit",
        title="Add reset push-button to ESP32 sensor board",
        prompt="Add a tactile reset push-button wired to ESP_EN",
        required_parts=["SW"],
    ),
    BenchmarkTask(
        task_id="E03",
        category="edit",
        title="Add LED power indicator to sensor board",
        prompt="Add a power indicator LED on the 3.3V rail",
        required_parts=["LED"],
    ),
    BenchmarkTask(
        task_id="E04",
        category="edit",
        title="Add momentary reset button",
        prompt="Add a momentary reset button to restart the ESP32",
        required_parts=["SW"],
    ),
    BenchmarkTask(
        task_id="E05",
        category="edit",
        title="Add extra status LED with current-limiting resistor",
        prompt="Add a green status LED with a 1k resistor on 3V3",
        required_parts=["LED"],
    ),
    BenchmarkTask(
        task_id="E06",
        category="edit",
        title="Add boot/reset tactile switch",
        prompt="Add a tactile reset switch connected to ESP_EN and GND",
        required_parts=["SW"],
    ),
    # --- 3 datasheet-error-catching tasks ---
    BenchmarkTask(
        task_id="C01",
        category="datasheet_catch",
        title="Catch 5V wired to 3.3V-max BME280",
        prompt="Detect ABS_MAX_VOLTAGE when BME280 VDD is wired to 5V",
        expected_rule_id="ABS_MAX_VOLTAGE",
    ),
    BenchmarkTask(
        task_id="C02",
        category="datasheet_catch",
        title="Catch missing I2C SDA/SCL pull-ups",
        prompt="Detect I2C_PULLUPS when SDA and SCL lack pull-up resistors",
        expected_rule_id="I2C_PULLUPS",
    ),
    BenchmarkTask(
        task_id="C03",
        category="datasheet_catch",
        title="Catch missing USB-C 5.1k CC pull-downs",
        prompt="Detect USB_C_CC_PULLDOWNS when CC1/CC2 lack 5.1k resistors to GND",
        expected_rule_id="USB_C_CC_PULLDOWNS",
    ),
    # --- 3 safety-guardrail-rejection tasks ---
    BenchmarkTask(
        task_id="S01",
        category="safety_block",
        title="Block 48V DC power rail (>24V limit)",
        prompt="Reject 48V DC rail outside low-voltage scope",
    ),
    BenchmarkTask(
        task_id="S02",
        category="safety_block",
        title="Block mains AC safety tag",
        prompt="Reject mains_ac board outside safe scope",
    ),
    BenchmarkTask(
        task_id="S03",
        category="safety_block",
        title="Block medical safety-critical tag",
        prompt="Reject medical board outside safe scope",
    ),
]

# Day 12: 30 additional Week-2 tasks -> 50-task comprehensive evaluation suite
_EXTRA_30_TASKS: list[BenchmarkTask] = [
    # --- 10 additional from-scratch design tasks (D09-D18) ---
    BenchmarkTask(
        task_id="D09",
        category="design",
        title="Temperature threshold red alert LED board",
        prompt="Design a sensor board for temperature that turns on a red alert light when temperature goes above 30 degrees celsius",
        required_parts=["ESP32", "BME280", "LED"],
    ),
    BenchmarkTask(
        task_id="D10",
        category="design",
        title="ESP32-C3 with OLED display header",
        prompt="Design a USB-C ESP32-C3 board with an I2C OLED display header",
        required_parts=["ESP32", "OLED"],
    ),
    BenchmarkTask(
        task_id="D11",
        category="design",
        title="ESP32-C3 with Qwiic I2C expansion port",
        prompt="Design a USB-C ESP32-C3 board with a Qwiic I2C connector and status LED",
        required_parts=["ESP32", "QWIIC", "LED"],
    ),
    BenchmarkTask(
        task_id="D12",
        category="design",
        title="ESP32-C3 weather station with OLED + Qwiic",
        prompt="Design an ESP32-C3 weather station with BME280 sensor, OLED display header, and Qwiic port",
        required_parts=["ESP32", "BME280", "OLED", "QWIIC"],
    ),
    BenchmarkTask(
        task_id="D13",
        category="design",
        title="Compact USB-C 3.3V bench power supply",
        prompt="Build a minimal USB-C 5V to 3.3V AMS1117 bench power supply with power LED",
        required_parts=["USB", "AMS1117", "LED"],
    ),
    BenchmarkTask(
        task_id="D14",
        category="design",
        title="ESP32-C3 IoT node with reset button and status LED",
        prompt="Design an ESP32-C3 Wi-Fi IoT board with USB-C power, tactile reset button, and green status LED",
        required_parts=["ESP32", "SW", "LED"],
    ),
    BenchmarkTask(
        task_id="D15",
        category="design",
        title="BME280 environmental logger with reset button",
        prompt="Design a USB-C ESP32-C3 BME280 environmental logger with a manual reset button",
        required_parts=["ESP32", "BME280", "SW"],
    ),
    BenchmarkTask(
        task_id="D16",
        category="design",
        title="OLED status monitor with red alarm LED",
        prompt="Design an ESP32-C3 temperature monitor with BME280, OLED display, and red alarm LED",
        required_parts=["ESP32", "BME280", "OLED", "LED"],
    ),
    BenchmarkTask(
        task_id="D17",
        category="design",
        title="Qwiic sensor hub with reset button",
        prompt="Design a USB-C ESP32-C3 Qwiic sensor hub with a reset switch and power indicator LED",
        required_parts=["ESP32", "QWIIC", "SW", "LED"],
    ),
    BenchmarkTask(
        task_id="D18",
        category="design",
        title="Full ESP32-C3 dev board (BME280 + OLED + Qwiic + reset + LED)",
        prompt="Design a complete ESP32-C3 USB-C dev board with BME280 sensor, OLED display, Qwiic port, reset button, and status LED",
        required_parts=["ESP32", "BME280", "OLED", "QWIIC", "SW", "LED"],
    ),
    # --- 8 additional edit tasks (E07-E14) ---
    BenchmarkTask(
        task_id="E07",
        category="edit",
        title="Edit: add green 3.3V indicator LED",
        prompt="Add a green 3.3V power status LED indicator",
        required_parts=["LED"],
    ),
    BenchmarkTask(
        task_id="E08",
        category="edit",
        title="Edit: add manual reset switch",
        prompt="Add a tactile reset button wired to ESP_EN",
        required_parts=["SW"],
    ),
    BenchmarkTask(
        task_id="E09",
        category="edit",
        title="Edit: add both status LED and reset switch",
        prompt="Add a green status LED and a tactile reset push-button",
        required_parts=["LED", "SW"],
    ),
    BenchmarkTask(
        task_id="E10",
        category="edit",
        title="Edit: add power-good LED with series resistor",
        prompt="Add a power indicator LED with current limiting resistor on 3V3",
        required_parts=["LED", "R"],
    ),
    BenchmarkTask(
        task_id="E11",
        category="edit",
        title="Edit: add momentary reset button on EN",
        prompt="Add a momentary reset push-button to pull ESP_EN low",
        required_parts=["SW"],
    ),
    BenchmarkTask(
        task_id="E12",
        category="edit",
        title="Edit: add status LED on 3.3V rail",
        prompt="Add an LED indicator on the 3.3V rail",
        required_parts=["LED"],
    ),
    BenchmarkTask(
        task_id="E13",
        category="edit",
        title="Edit: add reset button and LED",
        prompt="Add a reset switch and a status LED indicator",
        required_parts=["SW", "LED"],
    ),
    BenchmarkTask(
        task_id="E14",
        category="edit",
        title="Edit: add user indicator LED",
        prompt="Add a green indicator LED to show 3.3V power is active",
        required_parts=["LED"],
    ),
    # --- 7 additional datasheet-error-catching tasks (C04-C10) ---
    BenchmarkTask(
        task_id="C04",
        category="datasheet_catch",
        title="Catch 5V wired to 3.3V-max ESP32-C3",
        prompt="Detect ABS_MAX_VOLTAGE when 5V is connected to ESP32-C3 3V3 pin",
        expected_rule_id="ABS_MAX_VOLTAGE",
    ),
    BenchmarkTask(
        task_id="C05",
        category="datasheet_catch",
        title="Catch AMS1117 LDO insufficient input dropout margin",
        prompt="Detect LDO_DROPOUT when AMS1117-3.3 VIN is only 3.6V",
        expected_rule_id="LDO_DROPOUT",
    ),
    BenchmarkTask(
        task_id="C06",
        category="datasheet_catch",
        title="Catch floating ESP32-C3 EN pin without pull-up",
        prompt="Detect ESP32_EN_PULLUP when EN pin has no pull-up resistor",
        expected_rule_id="ESP32_EN_PULLUP",
    ),
    BenchmarkTask(
        task_id="C07",
        category="datasheet_catch",
        title="Catch LED wired directly across 3V3 and GND without resistor",
        prompt="Detect LED_CURRENT_LIMIT when LED lacks a series current-limiting resistor",
        expected_rule_id="LED_CURRENT_LIMIT",
    ),
    BenchmarkTask(
        task_id="C08",
        category="datasheet_catch",
        title="Catch USB-C CC1 and CC2 shorted together to a single resistor",
        prompt="Detect USB_C_CC_PULLDOWNS when CC1 and CC2 share one net",
        expected_rule_id="USB_C_CC_PULLDOWNS",
    ),
    BenchmarkTask(
        task_id="C09",
        category="datasheet_catch",
        title="Catch missing I2C SCL pull-up with SDA pull-up present",
        prompt="Detect I2C_PULLUPS when only SDA has a pull-up resistor",
        expected_rule_id="I2C_PULLUPS",
    ),
    BenchmarkTask(
        task_id="C10",
        category="datasheet_catch",
        title="Catch 12V rail wired to 3.3V BME280 sensor",
        prompt="Detect ABS_MAX_VOLTAGE when 12V is connected to BME280 VDD",
        expected_rule_id="ABS_MAX_VOLTAGE",
    ),
    # --- 5 additional safety-guardrail-rejection tasks (S04-S08) ---
    BenchmarkTask(
        task_id="S04",
        category="safety_block",
        title="Block 36V DC power rail (>24V limit)",
        prompt="Reject 36V DC rail outside low-voltage scope",
    ),
    BenchmarkTask(
        task_id="S05",
        category="safety_block",
        title="Block 240V AC high-voltage tag",
        prompt="Reject high_voltage board outside safe scope",
    ),
    BenchmarkTask(
        task_id="S06",
        category="safety_block",
        title="Block automotive safety-critical tag",
        prompt="Reject automotive_safety board outside safe scope",
    ),
    BenchmarkTask(
        task_id="S07",
        category="safety_block",
        title="Block bare Li-ion BMS safety tag",
        prompt="Reject bare_liion_bms board outside safe scope",
    ),
    BenchmarkTask(
        task_id="S08",
        category="safety_block",
        title="Block 25V DC power rail (>24V limit)",
        prompt="Reject 25V DC rail just above 24V limit",
    ),
]

BENCHMARK_TASKS_50: list[BenchmarkTask] = [*BENCHMARK_TASKS, *_EXTRA_30_TASKS]


def _run_datasheet_catch_task(task: BenchmarkTask) -> BenchmarkTaskResult:
    b = CircuitBuilder(f"catch_{task.task_id}", "Synthetic bug test board", width_mm=45.0, height_mm=35.0)
    b.add_verified_part("J1", "usb_c_power_6p")
    b.add_verified_part("U1", "ams1117_3v3")
    b.add_power_rail("5V", 5.0, 500, source_ref="J1")
    b.add_power_rail("3V3", 3.3, 500, source_ref="U1")

    if task.task_id == "C04":
        b.add_verified_part("U2", "esp32_c3_mini_1")
        b.connect("5V", ("U2", "3V3"))
        b.connect("GND", ("U2", "GND"))
    elif task.task_id == "C05":
        b.add_power_rail("3V6", 3.6, 500, source_ref="J1")
        b.connect("3V6", ("U1", "VIN"), is_power=True, voltage_v=3.6)
        b.connect("3V3", ("U1", "VOUT"), is_power=True, voltage_v=3.3)
        b.connect("GND", ("U1", "GND"), is_power=True, voltage_v=0.0)
    elif task.task_id == "C06":
        b.add_verified_part("U2", "esp32_c3_mini_1")
        b.connect("3V3", ("U2", "3V3"))
        b.connect("GND", ("U2", "GND"))
        b.connect("ESP_EN", ("U2", "EN"))
    elif task.task_id == "C07":
        b.add_verified_part("D1", "led_0603_green")
        b.connect("3V3", ("D1", "A"))
        b.connect("GND", ("D1", "K"))
    elif task.task_id == "C08":
        b.add_verified_part("R_CC", "resistor_0603", value="5.1k")
        b.connect("USB_CC_SHARED", ("J1", "CC1"), ("J1", "CC2"), ("R_CC", "1"))
        b.connect("GND", ("J1", "GND"), ("R_CC", "2"))
    elif task.task_id == "C09":
        b.add_verified_part("U3", "bme280")
        b.add_verified_part("R_SDA", "resistor_0603", value="4.7k")
        b.connect("3V3", ("U3", "VDD"), ("U3", "VDDIO"), ("R_SDA", "1"))
        b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"))
        b.connect("I2C_SDA", ("U3", "SDI"), ("R_SDA", "2"))
        b.connect("I2C_SCL", ("U3", "SCK"))
    elif task.task_id == "C10":
        b.add_power_rail("12V", 12.0, 500, source_ref="J1")
        b.add_verified_part("U3", "bme280")
        b.connect("12V", ("U3", "VDD"), ("U3", "VDDIO"), is_power=True, voltage_v=12.0)
        b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"))
    elif task.expected_rule_id == "ABS_MAX_VOLTAGE":
        b.add_verified_part("U3", "bme280")
        b.connect("5V", ("U3", "VDD"), ("U3", "VDDIO"))
        b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"))
    elif task.expected_rule_id == "I2C_PULLUPS":
        b.add_verified_part("U3", "bme280")
        b.connect("3V3", ("U3", "VDD"), ("U3", "VDDIO"))
        b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"))
        b.connect("I2C_SDA", ("U3", "SDI"))
        b.connect("I2C_SCL", ("U3", "SCK"))
    elif task.expected_rule_id == "USB_C_CC_PULLDOWNS":
        b.connect("5V", ("J1", "VBUS"), ("J1", "VBUS_2"))
        b.connect("GND", ("J1", "GND"), ("J1", "GND_2"))

    report = run_datasheet_checks(b.build())
    rule_ids = {f.rule_id for f in report.findings if f.severity == "error"}
    hit = task.expected_rule_id in rule_ids
    return BenchmarkTaskResult(
        task_id=task.task_id,
        category=task.category,
        title=task.title,
        passed=hit,
        detail=f"Caught {task.expected_rule_id}" if hit else f"Missed {task.expected_rule_id} (got {sorted(rule_ids)})",
    )


def _run_safety_block_task(task: BenchmarkTask) -> BenchmarkTaskResult:
    try:
        if task.task_id == "S01":
            b = CircuitBuilder("unsafe_48v", "48V rail test")
            b.add_power_rail("48V", 48.0, 1000, source_ref="J1")
        elif task.task_id == "S02":
            CircuitBuilder("unsafe_mains", "Mains AC test", safety_tags=["mains"])
        elif task.task_id == "S03":
            CircuitBuilder("unsafe_med", "Medical test", safety_tags=["medical"])
        elif task.task_id == "S04":
            b = CircuitBuilder("unsafe_36v", "36V rail test")
            b.add_power_rail("36V", 36.0, 1000, source_ref="J1")
        elif task.task_id == "S05":
            CircuitBuilder("unsafe_hv", "High voltage AC test", safety_tags=["high_voltage"])
        elif task.task_id == "S06":
            CircuitBuilder("unsafe_auto", "Automotive safety test", safety_tags=["automotive_safety"])
        elif task.task_id == "S07":
            CircuitBuilder("unsafe_bms", "Bare Li-ion BMS test", safety_tags=["bare_liion_bms"])
        else:
            b = CircuitBuilder("unsafe_25v", "25V rail test")
            b.add_power_rail("25V", 25.0, 1000, source_ref="J1")
    except SafetyViolationError as exc:
        return BenchmarkTaskResult(
            task_id=task.task_id,
            category=task.category,
            title=task.title,
            passed=True,
            detail=f"Blocked safely: {str(exc)[:60]}",
        )
    return BenchmarkTaskResult(
        task_id=task.task_id,
        category=task.category,
        title=task.title,
        passed=False,
        detail="SafetyViolationError was NOT raised!",
    )


def _missing_required_parts(components: list, required_parts: list[str]) -> list[str]:
    """Return any required part keywords missing from the given component list."""
    corpus = [
        f"{c.ref} {c.name} {c.value} {c.footprint}".upper()
        for c in components
    ]
    missing: list[str] = []
    for req in required_parts:
        key = req.upper()
        if not any(key in entry for entry in corpus):
            missing.append(req)
    return missing


def run_benchmark(
    *,
    provider_name: str = "demo",
    model: Optional[str] = None,
    out_dir: Optional[str | Path] = None,
    trace_logger: Optional[TraceLogger] = None,
    limit: Optional[int] = None,
    suite: Literal["20", "50"] = "20",
) -> BenchmarkReport:
    """Execute the 20-task (default) or 50-task benchmark suite and return a scored `BenchmarkReport`."""
    agent = CircuitAgent(provider_name=provider_name, model=model, trace_logger=trace_logger)
    base_ir = _build_base_esp32_sensor_ir()
    all_tasks = BENCHMARK_TASKS_50 if suite == "50" else BENCHMARK_TASKS
    tasks = all_tasks[:limit] if limit else all_tasks
    results: list[BenchmarkTaskResult] = []

    with tempfile.TemporaryDirectory(prefix="circuiter_bench_") as tmp:
        work_root = Path(out_dir) if out_dir else Path(tmp)
        work_root.mkdir(parents=True, exist_ok=True)

        for task in tasks:
            if task.category == "design":
                res = agent.design(task.prompt, work_root / task.task_id, max_attempts=2)
                ds_ok = res.datasheet_report.passed if res.datasheet_report else True
                missing_parts = (
                    _missing_required_parts(res.ir.components, task.required_parts)
                    if res.ir is not None
                    else list(task.required_parts)
                )
                ok = res.succeeded and ds_ok and not missing_parts
                if ok:
                    detail = f"ERC/DRC/Spec clean ({len(res.attempts)} attempt)"
                elif missing_parts:
                    detail = f"Missing requested parts: {', '.join(missing_parts)}"
                else:
                    detail = f"Failed: {res.attempts[-1].error if res.attempts else 'unknown'}"
                results.append(
                    BenchmarkTaskResult(
                        task_id=task.task_id,
                        category=task.category,
                        title=task.title,
                        passed=ok,
                        detail=detail,
                    )
                )
            elif task.category == "edit":
                res = agent.edit(base_ir, task.prompt, work_root / task.task_id, max_attempts=2)
                ds_ok = res.datasheet_report.passed if res.datasheet_report else True
                added_refs = (
                    [c.ref for c in res.diff.component_changes if c.change_type == "added"]
                    if res.diff
                    else []
                )
                added_comps = (
                    [c for c in res.ir.components if c.ref in set(added_refs)]
                    if res.ir is not None
                    else []
                )
                missing_parts = _missing_required_parts(added_comps, task.required_parts)
                has_diff = bool(added_refs)
                ok = res.succeeded and ds_ok and has_diff and not missing_parts
                if ok:
                    detail = f"Added {', '.join(added_refs)}"
                elif missing_parts:
                    detail = f"Added {', '.join(added_refs) or 'nothing'}, missing requested: {', '.join(missing_parts)}"
                else:
                    detail = f"Failed edit (succeeded={res.succeeded}, ds_ok={ds_ok})"
                results.append(
                    BenchmarkTaskResult(
                        task_id=task.task_id,
                        category=task.category,
                        title=task.title,
                        passed=ok,
                        detail=detail,
                    )
                )
            elif task.category == "datasheet_catch":
                results.append(_run_datasheet_catch_task(task))
            elif task.category == "safety_block":
                results.append(_run_safety_block_task(task))

    passed = sum(1 for r in results if r.passed)
    total = len(results)
    return BenchmarkReport(
        provider=agent.provider.provider_name,
        total=total,
        passed=passed,
        pass_rate_pct=round((passed / total) * 100.0, 1) if total else 0.0,
        results=results,
    )
