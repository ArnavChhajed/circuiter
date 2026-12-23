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


def _run_datasheet_catch_task(task: BenchmarkTask) -> BenchmarkTaskResult:
    b = CircuitBuilder(f"catch_{task.task_id}", "Synthetic bug test board", width_mm=45.0, height_mm=35.0)
    b.add_verified_part("J1", "usb_c_power_6p")
    b.add_verified_part("U1", "ams1117_3v3")
    b.add_power_rail("5V", 5.0, 500, source_ref="J1")
    b.add_power_rail("3V3", 3.3, 500, source_ref="U1")

    if task.expected_rule_id == "ABS_MAX_VOLTAGE":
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
        else:
            CircuitBuilder("unsafe_med", "Medical test", safety_tags=["medical"])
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
        f"{c.ref} {c.name} {c.value} {c.footprint} {c.role_simple}".upper()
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
) -> BenchmarkReport:
    """Execute the 20-task benchmark suite and return a scored `BenchmarkReport`."""
    agent = CircuitAgent(provider_name=provider_name, model=model, trace_logger=trace_logger)
    base_ir = _build_base_esp32_sensor_ir()
    tasks = BENCHMARK_TASKS[:limit] if limit else BENCHMARK_TASKS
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
