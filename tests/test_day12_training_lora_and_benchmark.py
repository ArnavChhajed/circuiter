"""Day 12 tests: verified synthetic edit-pair generator, permissive KiCad miner, LoRA harness, and 50-task benchmark."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from circuiter.agent.sandbox import execute_builder_code
from circuiter.builder import CircuitBuilder
from circuiter.builder.blocks import add_ldo_3v3_stage, add_status_led, add_usbc_power_input
from circuiter.data import (
    BENCHMARK_TASKS,
    BENCHMARK_TASKS_50,
    LORA_MODEL_PRESETS,
    LoRAConfig,
    detect_permissive_license,
    generate_synthetic_dataset,
    ir_to_builder_code,
    mine_kicad_repositories,
    prepare_sft_dataset,
)
from circuiter.data.benchmark import _run_datasheet_catch_task, _run_safety_block_task
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.generator import generate_kicad_project


def test_synthetic_generator_all_seeds_pass_kicad_erc_drc_and_datasheet(tmp_path: Path) -> None:
    trace_out = tmp_path / "syn_traces.jsonl"
    sft_out = tmp_path / "syn_sft.jsonl"
    rep = generate_synthetic_dataset(trace_out, out_sft_jsonl=sft_out, require_kicad=True)

    assert rep.attempted == 8
    assert rep.verified_kept == 8, f"Rejected seeds: {rep.rejected_reasons}"
    assert rep.rejected == 0

    trace_lines = [json.loads(l) for l in trace_out.read_text(encoding="utf-8").splitlines() if l.strip()]
    sft_lines = [json.loads(l) for l in sft_out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(trace_lines) == 8
    assert len(sft_lines) == 8

    modes = {r["mode"] for r in trace_lines}
    assert modes == {"design", "edit"}
    assert all(r["verified"] is True and r["erc_errors"] == 0 and r["drc_errors"] == 0 and r["datasheet_errors"] == 0 for r in trace_lines)
    assert all("messages" in rec and len(rec["messages"]) == 3 for rec in sft_lines)


def test_permissive_kicad_miner_license_filtering_and_verification(tmp_path: Path) -> None:
    from circuiter.pcb.router import route_pcb

    # 1. Permissive MIT repo with a real routed KiCad 8 board (0 ERC / 0 DRC)
    mit_repo = tmp_path / "mit_board_repo"
    mit_repo.mkdir()
    (mit_repo / "LICENSE").write_text(
        "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy...",
        encoding="utf-8",
    )
    b = CircuitBuilder("mit_power_board", "MIT USB-C 3.3V board", width_mm=40.0, height_mm=30.0)
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_status_led(b)
    ir = b.build()
    proj = generate_kicad_project(ir, mit_repo / "hw")
    route_pcb(proj.pcb_path)
    # Place sentinel report files to verify miner does NOT overwrite source checkout reports
    sentinel_erc = proj.sch_path.with_suffix(".erc.json")
    sentinel_drc = proj.pcb_path.with_suffix(".drc.json")
    sentinel_erc.write_text('{"sentinel": "erc"}', encoding="utf-8")
    sentinel_drc.write_text('{"sentinel": "drc"}', encoding="utf-8")

    # 2. Copyleft GPL repo -> MUST be rejected
    gpl_repo = tmp_path / "gpl_repo"
    gpl_repo.mkdir()
    (gpl_repo / "LICENSE").write_text("GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007", encoding="utf-8")
    generate_kicad_project(ir, gpl_repo / "hw")

    # 3. Unlicensed repo -> MUST be rejected
    unlic_repo = tmp_path / "unlicensed_repo"
    unlic_repo.mkdir()
    generate_kicad_project(ir, unlic_repo / "hw")

    # 4. Compound non-permissive SPDX (MIT AND CC-BY-NC-4.0) -> MUST be rejected
    nc_repo = tmp_path / "nc_repo"
    nc_repo.mkdir()
    (nc_repo / "LICENSE").write_text("SPDX-License-Identifier: MIT AND CC-BY-NC-4.0\n", encoding="utf-8")

    # 5. CERN-OHL-P-2.0 detection check
    cern_repo = tmp_path / "cern_repo"
    cern_repo.mkdir()
    (cern_repo / "LICENSE").write_text("CERN Open Hardware Licence Version 2 - Permissive (CERN-OHL-P-2.0)", encoding="utf-8")
    assert detect_permissive_license(mit_repo) == "MIT"
    assert detect_permissive_license(cern_repo) == "CERN-OHL-P-2.0"
    assert detect_permissive_license(gpl_repo) is None
    assert detect_permissive_license(unlic_repo) is None
    assert detect_permissive_license(nc_repo) is None

    sft_out = tmp_path / "mined_sft.jsonl"
    report = mine_kicad_repositories([mit_repo, gpl_repo, unlic_repo, nc_repo], out_sft_jsonl=sft_out, require_kicad=True)
    assert report.repos_scanned == 4
    assert report.repos_rejected_license == 3
    assert report.projects_discovered == 1
    assert report.projects_verified == 1
    assert report.projects_rejected == 0
    # Source checkout reports must remain untouched
    assert sentinel_erc.read_text(encoding="utf-8") == '{"sentinel": "erc"}'
    assert sentinel_drc.read_text(encoding="utf-8") == '{"sentinel": "drc"}'

    # Verify synthesized CircuitBuilder code executes cleanly in the AST sandbox and preserves pads
    code = ir_to_builder_code(ir)
    ir_roundtrip = execute_builder_code(code)
    assert isinstance(ir_roundtrip, CircuitIR)
    assert len(ir_roundtrip.components) == len(ir.components)
    for orig, rt in zip(ir.components, ir_roundtrip.components):
        assert len(rt.pads) == len(orig.pads)


def test_lora_dataset_preparation_and_dry_run_script(tmp_path: Path) -> None:
    sft_in = tmp_path / "raw_sft.jsonl"
    valid_rec = {
        "messages": [
            {"role": "system", "content": "You are Circuiter."},
            {"role": "user", "content": "Design a USB-C 3.3V board."},
            {"role": "assistant", "content": "```python\nir = b.build()\n```"},
        ]
    }
    valid_rec_2 = {
        "messages": [
            {"role": "system", "content": "You are Circuiter."},
            {"role": "user", "content": "Design an ESP32-C3 sensor board."},
            {"role": "assistant", "content": "```python\nir = b.build()\n```"},
        ]
    }
    lines = [
        json.dumps(valid_rec),
        json.dumps(valid_rec),  # duplicate
        json.dumps(valid_rec_2),
        '{"messages": [{"role": "user", "content": "missing assistant"}]}',  # invalid
        "not valid json",  # invalid
    ]
    sft_in.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "lora_out"
    prep = prepare_sft_dataset([sft_in], out_dir, preset="qwen2.5-coder-14b", val_ratio=0.25, seed=42)
    assert prep.total_raw_records == 5
    assert prep.invalid_records == 2
    assert prep.duplicate_records == 1
    assert prep.train_count + prep.val_count == 2
    assert prep.train_count >= 1 and prep.val_count >= 1

    cfg = LoRAConfig.model_validate_json(Path(prep.config_json).read_text(encoding="utf-8"))
    assert cfg.base_model == LORA_MODEL_PRESETS["qwen2.5-coder-14b"]["base_model"]
    assert cfg.quantization == "4bit_nf4"

    # Run scripts/train_lora.py --dry-run to validate CLI end-to-end without GPU
    repo_root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "train_lora.py"),
            "--config",
            prep.config_json,
            "--train",
            prep.train_jsonl,
            "--val",
            prep.val_jsonl,
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout)
    assert parsed["dry_run"] is True
    assert parsed["train_examples"] == prep.train_count


def test_50_task_benchmark_structure_and_new_rules() -> None:
    assert len(BENCHMARK_TASKS) == 20
    assert len(BENCHMARK_TASKS_50) == 50
    ids = [t.task_id for t in BENCHMARK_TASKS_50]
    assert len(set(ids)) == 50

    # Verify all 10 datasheet-catch tasks and all 8 safety-block tasks pass deterministically
    for t in BENCHMARK_TASKS_50:
        if t.category == "datasheet_catch":
            res = _run_datasheet_catch_task(t)
            assert res.passed, f"{t.task_id} failed: {res.detail}"
        elif t.category == "safety_block":
            res = _run_safety_block_task(t)
            assert res.passed, f"{t.task_id} failed: {res.detail}"
