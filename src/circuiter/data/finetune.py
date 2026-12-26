"""Day 12: Reproducible LoRA / QLoRA fine-tuning harness for 14B-20B open-weight models.

Validates, deduplicates, and splits verified chat-SFT JSONL datasets (synthetic +
mined permissive OSS KiCad + opt-in verified traces), writes reproducible
LoRA hyperparameter configs, and pairs with `scripts/train_lora.py`.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

LORA_MODEL_PRESETS: dict[str, dict[str, Any]] = {
    "qwen2.5-coder-14b": {
        "base_model": "Qwen/Qwen2.5-Coder-14B-Instruct",
        "max_seq_len": 4096,
        "lora_r": 32,
        "lora_alpha": 64,
        "learning_rate": 1.5e-4,
        "batch_size": 1,
        "grad_accum_steps": 16,
    },
    "deepseek-coder-v2-lite-16b": {
        "base_model": "deepseek-ai/DeepSeek-Coder-V2-Lite-Instruct",
        "max_seq_len": 4096,
        "lora_r": 32,
        "lora_alpha": 64,
        "learning_rate": 1.2e-4,
        "batch_size": 1,
        "grad_accum_steps": 16,
    },
    "qwen2.5-coder-7b": {
        "base_model": "Qwen/Qwen2.5-Coder-7B-Instruct",
        "max_seq_len": 4096,
        "lora_r": 16,
        "lora_alpha": 32,
        "learning_rate": 2.0e-4,
        "batch_size": 2,
        "grad_accum_steps": 8,
    },
    "qwen2.5-coder-3b-t4": {
        "base_model": "Qwen/Qwen2.5-Coder-3B-Instruct",
        "max_seq_len": 2048,
        "lora_r": 16,
        "lora_alpha": 32,
        "learning_rate": 2.5e-4,
        "batch_size": 1,
        "grad_accum_steps": 8,
    },
    "qwen2.5-coder-7b-t4": {
        "base_model": "Qwen/Qwen2.5-Coder-7B-Instruct",
        "max_seq_len": 2048,
        "lora_r": 16,
        "lora_alpha": 32,
        "learning_rate": 2.0e-4,
        "batch_size": 1,
        "grad_accum_steps": 8,
    },
    "llama-3.1-8b": {
        "base_model": "meta-llama/Llama-3.1-8B-Instruct",
        "max_seq_len": 4096,
        "lora_r": 16,
        "lora_alpha": 32,
        "learning_rate": 2.0e-4,
        "batch_size": 2,
        "grad_accum_steps": 8,
    },
}


class LoRAConfig(BaseModel):
    """Reproducible QLoRA/LoRA fine-tuning configuration for Circuiter SFT."""

    preset: str = "qwen2.5-coder-14b"
    base_model: str = "Qwen/Qwen2.5-Coder-14B-Instruct"
    quantization: Literal["4bit_nf4", "8bit", "bf16"] = "4bit_nf4"
    lora_r: int = Field(default=32, ge=4, le=256)
    lora_alpha: int = Field(default=64, ge=4, le=512)
    lora_dropout: float = Field(default=0.05, ge=0.0, le=0.5)
    target_modules: list[str] = Field(
        default_factory=lambda: [
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ]
    )
    max_seq_len: int = Field(default=4096, ge=512, le=32768)
    epochs: int = Field(default=3, ge=1, le=20)
    learning_rate: float = Field(default=1.5e-4, gt=0.0)
    warmup_ratio: float = Field(default=0.05, ge=0.0, le=0.5)
    batch_size: int = Field(default=1, ge=1, le=64)
    grad_accum_steps: int = Field(default=16, ge=1, le=256)
    seed: int = 42
    output_dir: str = "out/lora_circuiter_14b"

    @classmethod
    def from_preset(cls, preset: str, *, output_dir: Optional[str] = None) -> "LoRAConfig":
        if preset not in LORA_MODEL_PRESETS:
            raise ValueError(f"Unknown LoRA preset '{preset}'. Available: {', '.join(sorted(LORA_MODEL_PRESETS))}")
        data = dict(LORA_MODEL_PRESETS[preset])
        data["preset"] = preset
        if output_dir:
            data["output_dir"] = output_dir
        return cls(**data)


class DatasetPreparationReport(BaseModel):
    """Summary of validated, deduplicated train/val SFT dataset preparation."""

    input_files: list[str]
    total_raw_records: int
    invalid_records: int
    duplicate_records: int
    train_count: int
    val_count: int
    train_jsonl: str
    val_jsonl: str
    config_json: str
    manifest_json: str


def _validate_sft_record(obj: Any) -> Optional[str]:
    """Validate chat-SFT record structure and return canonical dedup hash, or None if invalid."""
    if not isinstance(obj, dict):
        return None
    msgs = obj.get("messages")
    if not isinstance(msgs, list) or len(msgs) < 2:
        return None
    roles = [m.get("role") for m in msgs if isinstance(m, dict)]
    if "user" not in roles or "assistant" not in roles:
        return None
    for m in msgs:
        if not isinstance(m, dict) or not isinstance(m.get("content"), str) or not m["content"].strip():
            return None
    canonical = json.dumps(msgs, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def prepare_sft_dataset(
    input_jsonls: list[str | Path],
    out_dir: str | Path,
    *,
    preset: str = "qwen2.5-coder-14b",
    val_ratio: float = 0.1,
    seed: int = 42,
) -> DatasetPreparationReport:
    """Merge, validate, deduplicate, and split chat-SFT JSONL files for LoRA training."""
    if not (0.0 <= val_ratio < 0.5):
        raise ValueError("val_ratio must be in [0.0, 0.5).")

    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)

    seen_hashes: set[str] = set()
    valid_records: list[dict[str, Any]] = []
    total_raw = 0
    invalid = 0
    duplicates = 0
    in_files: list[str] = []

    for raw_path in input_jsonls:
        p = Path(raw_path)
        if not p.exists():
            raise FileNotFoundError(f"SFT input JSONL not found: {p}")
        in_files.append(str(p))
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s:
                continue
            total_raw += 1
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                invalid += 1
                continue
            digest = _validate_sft_record(obj)
            if digest is None:
                invalid += 1
                continue
            if digest in seen_hashes:
                duplicates += 1
                continue
            seen_hashes.add(digest)
            valid_records.append(obj)

    rng = random.Random(seed)
    rng.shuffle(valid_records)

    n = len(valid_records)
    val_n = int(round(n * val_ratio)) if n >= 2 and val_ratio > 0 else 0
    if val_ratio > 0 and n >= 2 and val_n == 0:
        val_n = 1
    val_set = valid_records[:val_n]
    train_set = valid_records[val_n:]

    train_path = dst / "train.jsonl"
    val_path = dst / "val.jsonl"
    train_path.write_text("\n".join(json.dumps(r) for r in train_set) + ("\n" if train_set else ""), encoding="utf-8")
    val_path.write_text("\n".join(json.dumps(r) for r in val_set) + ("\n" if val_set else ""), encoding="utf-8")

    cfg = LoRAConfig.from_preset(preset, output_dir=str(dst / "adapters"))
    cfg.seed = seed
    cfg_path = dst / "lora_config.json"
    cfg_path.write_text(cfg.model_dump_json(indent=2) + "\n", encoding="utf-8")

    manifest = {
        "input_files": in_files,
        "total_raw_records": total_raw,
        "invalid_records": invalid,
        "duplicate_records": duplicates,
        "train_count": len(train_set),
        "val_count": len(val_set),
        "preset": preset,
        "seed": seed,
        "train_jsonl": str(train_path),
        "val_jsonl": str(val_path),
        "config_json": str(cfg_path),
    }
    manifest_path = dst / "dataset_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return DatasetPreparationReport(
        input_files=in_files,
        total_raw_records=total_raw,
        invalid_records=invalid,
        duplicate_records=duplicates,
        train_count=len(train_set),
        val_count=len(val_set),
        train_jsonl=str(train_path),
        val_jsonl=str(val_path),
        config_json=str(cfg_path),
        manifest_json=str(manifest_path),
    )
