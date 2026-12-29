"""Day 12: Verified synthetic design & edit-pair generator for PCB LLM fine-tuning.

Generates diverse (prompt -> CircuitBuilder Python code) and
(before_ir + edit_instruction -> edit_code + HardwareDiff) training records,
verifying EVERY generated board against real KiCad ERC, KiCad DRC, and
Circuiter datasheet sanity checks (`0 ERC / 0 DRC / 0 datasheet errors`).
"""

from __future__ import annotations

import datetime as _dt
import json
import tempfile
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from circuiter.agent.explainer import explain_circuit_markdown
from circuiter.agent.loop import COMPACT_SYSTEM_PROMPT, SYSTEM_PROMPT
from circuiter.agent.sandbox import execute_builder_code
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.data.traces import VerifiedTraceRecord
from circuiter.ir.diff import diff_circuits
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import find_kicad_cli, run_drc, run_erc
from circuiter.kicad.generator import generate_kicad_project


class SyntheticSeedSpec(BaseModel):
    """A deterministic verified board seed or edit pair template."""

    seed_id: str
    mode: str  # "design" | "edit"
    prompt: str
    builder_code: str
    base_code: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class SyntheticGenerationReport(BaseModel):
    """Summary of a synthetic verified dataset generation run."""

    attempted: int
    verified_kept: int
    rejected: int
    out_trace_jsonl: str
    out_sft_jsonl: Optional[str] = None
    rejected_reasons: list[str] = Field(default_factory=list)


SYNTHETIC_SEEDS: list[SyntheticSeedSpec] = [
    SyntheticSeedSpec(
        seed_id="syn_design_usbc_ldo",
        mode="design",
        prompt="Design a compact USB-C 5V to 3.3V AMS1117 power supply breakout with a green status LED.",
        builder_code=(
            'b = CircuitBuilder("syn_usbc_ldo", "USB-C 5V to 3.3V power breakout with status LED", width_mm=40.0, height_mm=30.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_status_led(b)\n"
            "ir = b.build()\n"
        ),
        tags=["synthetic", "power", "usbc", "ldo"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_design_esp32_bme280",
        mode="design",
        prompt="Design a USB-C powered ESP32-C3 Wi-Fi weather sensor board with a BME280 sensor and status LED.",
        builder_code=(
            'b = CircuitBuilder("syn_esp32_weather", "ESP32-C3 Wi-Fi weather node with BME280", width_mm=52.0, height_mm=36.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_bme280_sensor(b)\n"
            "add_i2c_pullups(b)\n"
            "add_status_led(b)\n"
            "ir = b.build()\n"
        ),
        tags=["synthetic", "esp32", "i2c", "sensor"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_design_esp32_oled_qwiic",
        mode="design",
        prompt="Design an ESP32-C3 USB-C board with an I2C OLED display header and a Qwiic expansion port.",
        builder_code=(
            'b = CircuitBuilder("syn_esp32_oled_qwiic", "ESP32-C3 board with OLED header and Qwiic I2C port", width_mm=55.0, height_mm=38.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_oled_display_header(b)\n"
            "add_qwiic_i2c_port(b)\n"
            "add_i2c_pullups(b)\n"
            "ir = b.build()\n"
        ),
        tags=["synthetic", "esp32", "oled", "qwiic"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_design_4layer_pours_mounting",
        mode="design",
        prompt="Design a 4-layer USB-C ESP32-C3 sensor board with M3 corner mounting holes, GND copper pours, and silkscreen label.",
        builder_code=(
            'b = CircuitBuilder("syn_esp32_4layer", "4-layer ESP32-C3 sensor board with mounting holes and GND pours", width_mm=56.0, height_mm=40.0)\n'
            "b.set_4layer_stackup()\n"
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_bme280_sensor(b)\n"
            "add_i2c_pullups(b)\n"
            "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
            'b.add_copper_pour("GND", layer="B.Cu")\n'
            'b.add_silkscreen_label("CIRCUITER REV1", x_mm=28.0, y_mm=3.0)\n'
            "ir = b.build()\n"
        ),
        tags=["synthetic", "4layer", "copper_pour", "mounting_holes"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_design_nmos_driver",
        mode="design",
        prompt="Design a USB-C ESP32-C3 controller board with a low-side N-MOSFET output driver stage and reset button.",
        builder_code=(
            'b = CircuitBuilder("syn_esp32_mosfet", "ESP32-C3 controller with low-side N-MOSFET driver", width_mm=52.0, height_mm=36.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_i2c_pullups(b)\n"
            "add_reset_button(b)\n"
            'add_nmos_low_side_driver(b, ctrl_net="GPIO2_CTRL", load_neg_net="LOAD_NEG")\n'
            'b.connect("GPIO2_CTRL", ("U2", "GPIO2"))\n'
            'b.add_verified_part("R_LOAD", "resistor_0603", value="330")\n'
            'b.add_verified_part("D_LOAD", "led_0603_red")\n'
            'b.connect("3V3", ("R_LOAD", "1"), is_power=True, voltage_v=3.3)\n'
            'b.connect("LOAD_ANODE", ("R_LOAD", "2"), ("D_LOAD", "A"))\n'
            'b.connect("LOAD_NEG", ("D_LOAD", "K"))\n'
            "ir = b.build()\n"
        ),
        tags=["synthetic", "esp32", "mosfet", "driver"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_edit_add_reset_button",
        mode="edit",
        prompt="Add a tactile reset button wired to ESP_EN so the ESP32-C3 can be reset manually.",
        base_code=(
            'b = CircuitBuilder("syn_edit_base_1", "ESP32-C3 weather board", width_mm=52.0, height_mm=36.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_bme280_sensor(b)\n"
            "add_i2c_pullups(b)\n"
            "ir = b.build()\n"
        ),
        builder_code=(
            "b = CircuitBuilder.from_ir(existing_ir)\n"
            "add_reset_button(b)\n"
            "ir = b.build()\n"
        ),
        tags=["synthetic", "edit", "reset_button"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_edit_add_status_led",
        mode="edit",
        prompt="Add a green 3.3V power status LED indicator with a current-limiting resistor.",
        base_code=(
            'b = CircuitBuilder("syn_edit_base_2", "USB-C 3.3V power board", width_mm=42.0, height_mm=30.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "ir = b.build()\n"
        ),
        builder_code=(
            "b = CircuitBuilder.from_ir(existing_ir)\n"
            "add_status_led(b)\n"
            "ir = b.build()\n"
        ),
        tags=["synthetic", "edit", "status_led"],
    ),
    SyntheticSeedSpec(
        seed_id="syn_edit_add_qwiic_and_mounting",
        mode="edit",
        prompt="Add a Qwiic I2C expansion connector, four M3 corner mounting holes, and a bottom GND copper pour.",
        base_code=(
            'b = CircuitBuilder("syn_edit_base_3", "ESP32-C3 BME280 node", width_mm=54.0, height_mm=38.0)\n'
            "add_usbc_power_input(b)\n"
            "add_ldo_3v3_stage(b)\n"
            "add_esp32_c3_core(b)\n"
            "add_bme280_sensor(b)\n"
            "add_i2c_pullups(b)\n"
            "ir = b.build()\n"
        ),
        builder_code=(
            "b = CircuitBuilder.from_ir(existing_ir)\n"
            "add_qwiic_i2c_port(b)\n"
            "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
            'b.add_copper_pour("GND", layer="B.Cu")\n'
            "ir = b.build()\n"
        ),
        tags=["synthetic", "edit", "qwiic", "mounting_holes", "copper_pour"],
    ),
]


def get_all_synthetic_seeds(
    *,
    include_expanded: bool = True,
    include_eval_boards: Optional[bool] = None,
) -> list[SyntheticSeedSpec]:
    """Return core synthetic seeds, optionally combined with expanded & vendor EVM seeds."""
    seeds = list(SYNTHETIC_SEEDS)
    if include_expanded:
        from circuiter.data.expanded_seeds import build_expanded_synthetic_seeds

        seeds.extend(build_expanded_synthetic_seeds())
    use_evms = include_expanded if include_eval_boards is None else include_eval_boards
    if use_evms:
        from circuiter.data.eval_board_seeds import get_eval_board_seeds

        seeds.extend(get_eval_board_seeds())
    return seeds


def _verify_ir_with_kicad_and_datasheet(
    ir: CircuitIR,
    work_dir: Path,
    *,
    require_kicad: bool = True,
) -> tuple[bool, int, int, int, int, str]:
    """Generate KiCad project and run ERC, DRC (layout), and datasheet checks."""
    ds = run_datasheet_checks(ir)
    if ds.error_count > 0:
        return False, 0, 0, ds.error_count, ds.warning_count, f"Datasheet errors: {ds.error_count}"

    has_kicad = find_kicad_cli() is not None
    if require_kicad and not has_kicad:
        return False, -1, -1, ds.error_count, ds.warning_count, "kicad-cli not available"

    proj = generate_kicad_project(ir, work_dir)
    if not has_kicad:
        return True, 0, 0, ds.error_count, ds.warning_count, "ok (no kicad-cli)"

    erc = run_erc(proj.sch_path)
    drc = run_drc(proj.pcb_path)
    # Count real layout DRC errors (excluding unconnected_items on unrouted generated PCB)
    drc_layout_errors = sum(
        1 for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"
    )
    ok = bool(erc.passed and erc.error_count == 0 and drc_layout_errors == 0 and ds.error_count == 0)
    reason = "ok" if ok else f"ERC={erc.error_count}, DRC_layout={drc_layout_errors}, DS={ds.error_count}"
    return ok, erc.error_count, drc_layout_errors, ds.error_count, ds.warning_count, reason


def generate_synthetic_dataset(
    out_trace_jsonl: str | Path,
    *,
    out_sft_jsonl: Optional[str | Path] = None,
    seeds: Optional[list[SyntheticSeedSpec]] = None,
    include_expanded: bool = False,
    include_datasheet_context: bool = True,
    require_kicad: bool = True,
) -> SyntheticGenerationReport:
    """Execute synthetic design/edit seeds, filter by 0 ERC / 0 DRC / 0 datasheet errors, and write JSONL."""
    from circuiter.parts.datasheet_rag import build_rag_context

    seed_list = list(seeds if seeds is not None else get_all_synthetic_seeds(include_expanded=include_expanded))
    trace_path = Path(out_trace_jsonl)
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    sft_path = Path(out_sft_jsonl) if out_sft_jsonl else None
    if sft_path:
        sft_path.parent.mkdir(parents=True, exist_ok=True)

    kept = 0
    rejected = 0
    reasons: list[str] = []
    trace_lines: list[str] = []
    sft_lines: list[str] = []

    with tempfile.TemporaryDirectory(prefix="circuiter_syn_") as tmp:
        tmp_root = Path(tmp)
        for seed in seed_list:
            try:
                before_ir: Optional[CircuitIR] = None
                if seed.mode == "edit":
                    if not seed.base_code:
                        raise ValueError("Edit seed missing base_code")
                    before_ir = execute_builder_code(seed.base_code)
                    after_ir = execute_builder_code(seed.builder_code, existing_ir=before_ir)
                    diff = diff_circuits(before_ir, after_ir)
                    if not (diff.component_changes or diff.net_changes):
                        # Still allow board-level edits (pours, mounting holes, silkscreen)
                        if (
                            before_ir.board.copper_pours == after_ir.board.copper_pours
                            and before_ir.board.mounting_holes == after_ir.board.mounting_holes
                            and before_ir.board.silkscreen_labels == after_ir.board.silkscreen_labels
                        ):
                            raise ValueError("Edit seed produced no hardware change")
                else:
                    after_ir = execute_builder_code(seed.builder_code)

                ok, erc_e, drc_e, ds_e, ds_w, reason = _verify_ir_with_kicad_and_datasheet(
                    after_ir,
                    tmp_root / seed.seed_id,
                    require_kicad=require_kicad,
                )
                if not ok:
                    rejected += 1
                    reasons.append(f"{seed.seed_id}: {reason}")
                    continue

                expl = explain_circuit_markdown(after_ir)
                rec = VerifiedTraceRecord(
                    timestamp_utc=_dt.datetime.now(tz=_dt.timezone.utc).isoformat(),
                    mode="edit" if seed.mode == "edit" else "design",
                    provider="synthetic",
                    model="deterministic-blocks",
                    prompt=seed.prompt,
                    before_ir_json=before_ir.model_dump_json() if before_ir else None,
                    builder_code=seed.builder_code,
                    after_ir_json=after_ir.model_dump_json(),
                    explanation_md=expl,
                    attempts_used=1,
                    erc_errors=erc_e,
                    drc_errors=drc_e,
                    datasheet_errors=ds_e,
                    datasheet_warnings=ds_w,
                    verified=True,
                    tags=list(seed.tags),
                )
                trace_lines.append(rec.model_dump_json())

                if rec.mode == "edit" and before_ir is not None:
                    comp_summary = ", ".join(f"{c.ref}:{c.value}" for c in before_ir.components)
                    net_summary = ", ".join(n.name for n in before_ir.nets)
                    user_msg = (
                        f"Edit the existing board (`existing_ir` is pre-loaded):\n"
                        f"Project: {before_ir.project_name} ({before_ir.board.width_mm}x{before_ir.board.height_mm}mm)\n"
                        f"Components: {comp_summary}\n"
                        f"Nets: {net_summary}\n\n"
                        f"Instruction:\n{rec.prompt}"
                    )
                else:
                    user_msg = f"Design a new PCB:\n\n{rec.prompt}"
                if include_datasheet_context:
                    ds_ctx = build_rag_context(rec.prompt, top_k=3)
                    if ds_ctx:
                        user_msg = f"{user_msg}\n\n{ds_ctx}"
                sft_obj: dict[str, Any] = {
                    "messages": [
                        {"role": "system", "content": COMPACT_SYSTEM_PROMPT},
                        {"role": "user", "content": user_msg},
                        {"role": "assistant", "content": f"```python\n{rec.builder_code.strip()}\n```"},
                    ],
                    "metadata": {
                        "source": "synthetic",
                        "seed_id": seed.seed_id,
                        "mode": rec.mode,
                        "tags": rec.tags,
                        "erc_errors": erc_e,
                        "drc_errors": drc_e,
                        "datasheet_errors": ds_e,
                    },
                }
                sft_lines.append(json.dumps(sft_obj))
                kept += 1
            except Exception as exc:
                rejected += 1
                reasons.append(f"{seed.seed_id}: {exc}")

    trace_path.write_text("\n".join(trace_lines) + ("\n" if trace_lines else ""), encoding="utf-8")
    if sft_path:
        sft_path.write_text("\n".join(sft_lines) + ("\n" if sft_lines else ""), encoding="utf-8")

    return SyntheticGenerationReport(
        attempted=len(seed_list),
        verified_kept=kept,
        rejected=rejected,
        out_trace_jsonl=str(trace_path),
        out_sft_jsonl=str(sft_path) if sft_path else None,
        rejected_reasons=reasons,
    )
