"""Tests for expanded 68-board verified corpus, Few-Shot Board RAG, T4 LoRA presets, LocalLoRAProvider, and PWR_FLAG ERC."""

from __future__ import annotations

from pathlib import Path

from circuiter.agent.board_rag import build_board_rag_context, retrieve_verified_boards
from circuiter.agent.loop import COMPACT_SYSTEM_PROMPT, SYSTEM_PROMPT, CircuitAgent
from circuiter.agent.providers import DemoProvider, LocalLoRAProvider, create_provider
from circuiter.agent.sandbox import execute_builder_code
from circuiter.data.finetune import LORA_MODEL_PRESETS, LoRAConfig, prepare_sft_dataset
from circuiter.data.synthetic import get_all_synthetic_seeds
from circuiter.kicad.cli import find_kicad_cli, run_erc
from circuiter.kicad.generator import generate_kicad_project


def test_expanded_synthetic_seeds_count_and_diversity() -> None:
    seeds = get_all_synthetic_seeds(include_expanded=True)
    assert len(seeds) >= 60

    modes = {s.mode for s in seeds}
    assert modes == {"design", "edit"}
    design_count = sum(1 for s in seeds if s.mode == "design")
    edit_count = sum(1 for s in seeds if s.mode == "edit")
    assert design_count >= 40
    assert edit_count >= 15

    all_tags = {tag for s in seeds for tag in s.tags}
    for required_tag in ("stm32", "rp2040", "atmega328p", "attiny85", "esp32s3", "can_bus", "rs485", "4layer", "mpu6050", "ina219"):
        assert required_tag in all_tags, f"Missing expected domain tag: {required_tag}"


def test_few_shot_board_rag_retrieves_relevant_designs_and_edits() -> None:
    stm32_hits = retrieve_verified_boards("STM32 CAN bus transceiver node with TJA1050", mode="design", top_k=2)
    assert len(stm32_hits) >= 1
    assert "stm32" in stm32_hits[0].example.tags
    assert "can_bus" in stm32_hits[0].example.tags

    rp_hits = retrieve_verified_boards("RP2040 microcontroller with 12MHz crystal and W25Q128 flash", mode="design", top_k=2)
    assert len(rp_hits) >= 1
    assert "rp2040" in rp_hits[0].example.tags

    edit_ctx = build_board_rag_context("Add an AT24C256 I2C EEPROM chip to the board", mode="edit", top_k=2)
    assert "VERIFIED REFERENCE BOARDS" in edit_ctx
    assert "at24c256_eeprom" in edit_ctx


def test_demo_provider_uses_verified_corpus_for_specialized_architectures(tmp_path: Path) -> None:
    agent = CircuitAgent(provider=DemoProvider())

    res_stm = agent.design(
        "Design a USB-C STM32F103 CAN bus node with TJA1050 transceiver without mounting holes",
        tmp_path / "stm32_can",
    )
    assert res_stm.succeeded is True
    assert res_stm.ir is not None
    part_names = {c.name.lower() for c in res_stm.ir.components}
    assert any("stm32" in n for n in part_names)
    assert any("tja1050" in n for n in part_names)
    assert len(res_stm.ir.board.mounting_holes) == 0

    res_rp = agent.design(
        "Design a USB-C RP2040 board with 12MHz crystal and W25Q128 QSPI flash",
        tmp_path / "rp2040_qspi",
    )
    assert res_rp.succeeded is True
    assert res_rp.ir is not None
    assert any("rp2040" in c.name.lower() for c in res_rp.ir.components)


def test_t4_lora_presets_and_local_lora_provider_factory(tmp_path: Path) -> None:
    assert "qwen2.5-coder-3b-t4" in LORA_MODEL_PRESETS
    assert "qwen2.5-coder-7b-t4" in LORA_MODEL_PRESETS

    cfg = LoRAConfig.from_preset("qwen2.5-coder-3b-t4")
    assert cfg.base_model == "Qwen/Qwen2.5-Coder-3B-Instruct"
    assert cfg.max_seq_len == 2048
    assert cfg.quantization == "4bit_nf4"

    prov = create_provider("local_lora", model="Qwen/Qwen2.5-Coder-3B-Instruct", adapter_path=str(tmp_path))
    assert isinstance(prov, LocalLoRAProvider)
    assert prov.provider_name == "local_lora"
    assert prov.adapter_path == str(tmp_path)


def test_pwr_flag_auto_emitted_for_external_power_rails(tmp_path: Path) -> None:
    if find_kicad_cli() is None:
        return
    # Qwiic standalone breakout has no LDO power_out pin — relies on automatic PWR_FLAG
    seeds = {s.seed_id: s for s in get_all_synthetic_seeds(include_expanded=True)}
    ir = execute_builder_code(seeds["exp_brk_bme280_qwiic"].builder_code)
    proj = generate_kicad_project(ir, tmp_path / "qwiic_bme280")
    erc = run_erc(proj.sch_path)
    assert erc.passed is True
    assert erc.error_count == 0


def test_compact_system_prompt_prevents_sft_truncation(tmp_path: Path) -> None:
    import subprocess
    import sys

    assert len(COMPACT_SYSTEM_PROMPT) < 1800
    assert len(COMPACT_SYSTEM_PROMPT) < len(SYSTEM_PROMPT) // 3
    assert "CircuitBuilder" in COMPACT_SYSTEM_PROMPT
    assert "ir = b.build()" in COMPACT_SYSTEM_PROMPT

    # Verify prepare_sft_dataset + train_lora.py --dry-run work end-to-end with the T4 preset
    from circuiter.data.synthetic import generate_synthetic_dataset

    sft_path = tmp_path / "syn_sft.jsonl"
    rep = generate_synthetic_dataset(
        tmp_path / "syn_traces.jsonl",
        out_sft_jsonl=sft_path,
        seeds=get_all_synthetic_seeds(include_expanded=False)[:3],
        require_kicad=False,
    )
    assert rep.verified_kept == 3
    prep = prepare_sft_dataset([sft_path], tmp_path / "lora_run", preset="qwen2.5-coder-3b-t4")
    assert prep.train_count >= 2

    proc = subprocess.run(
        [
            sys.executable,
            "scripts/train_lora.py",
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
    assert "qwen2.5-coder-3b-t4" in proc.stdout

