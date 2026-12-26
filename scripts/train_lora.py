#!/usr/bin/env python3
"""Reproducible QLoRA / LoRA fine-tuning entrypoint for Circuiter PCB models (14B-20B).

Usage:
  1. Prepare verified train/val SFT splits & config:
       circuiter prepare-lora out/syn_sft.jsonl -o out/lora_run --preset qwen2.5-coder-14b
  2. Validate config & dataset without a GPU:
       python scripts/train_lora.py --config out/lora_run/lora_config.json --train out/lora_run/train.jsonl --val out/lora_run/val.jsonl --dry-run
  3. Train on a GPU box (requires `torch`, `transformers`, `peft`, `trl`, `datasets`, `bitsandbytes`):
       python scripts/train_lora.py --config out/lora_run/lora_config.json --train out/lora_run/train.jsonl --val out/lora_run/val.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from circuiter.data.finetune import LoRAConfig


def _count_jsonl(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fine-tune an open-weight PCB LLM with QLoRA/LoRA.")
    parser.add_argument("--config", type=Path, required=True, help="Path to lora_config.json")
    parser.add_argument("--train", type=Path, required=True, help="Path to train.jsonl")
    parser.add_argument("--val", type=Path, default=None, help="Optional path to val.jsonl")
    parser.add_argument("--dry-run", action="store_true", help="Validate config & datasets without launching GPU training")
    args = parser.parse_args(argv)

    cfg = LoRAConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
    n_train = _count_jsonl(args.train)
    n_val = _count_jsonl(args.val) if args.val else 0
    if n_train == 0:
        print(f"Error: training dataset is empty or missing: {args.train}", file=sys.stderr)
        return 1

    summary = {
        "base_model": cfg.base_model,
        "preset": cfg.preset,
        "quantization": cfg.quantization,
        "lora_r": cfg.lora_r,
        "lora_alpha": cfg.lora_alpha,
        "epochs": cfg.epochs,
        "learning_rate": cfg.learning_rate,
        "train_examples": n_train,
        "val_examples": n_val,
        "output_dir": cfg.output_dir,
        "dry_run": args.dry_run,
    }
    print(json.dumps(summary, indent=2))
    if args.dry_run:
        return 0

    try:
        import torch
        from datasets import load_dataset
        from peft import LoraConfig as PeftLoraConfig, get_peft_model, prepare_model_for_kbit_training
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        from trl import SFTConfig, SFTTrainer
    except ImportError as exc:
        print(
            f"Missing GPU fine-tuning dependency ({exc}). Install with:\n"
            "  pip install torch transformers peft trl datasets bitsandbytes accelerate",
            file=sys.stderr,
        )
        return 2

    # Turing GPUs (e.g. Tesla T4, sm_75) lack native BF16 tensor cores; only use BF16 on Ampere+ (sm_80+).
    use_bf16 = bool(
        torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8
    )
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    bnb_config = None
    if cfg.quantization == "4bit_nf4":
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=compute_dtype,
            bnb_4bit_use_double_quant=True,
        )
    elif cfg.quantization == "8bit":
        bnb_config = BitsAndBytesConfig(load_in_8bit=True)

    tokenizer = AutoTokenizer.from_pretrained(cfg.base_model, trust_remote_code=False)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        cfg.base_model,
        quantization_config=bnb_config,
        dtype=compute_dtype,
        device_map="auto",
        trust_remote_code=False,
    )
    if bnb_config is not None:
        model = prepare_model_for_kbit_training(model)
    if not use_bf16:
        # Ensure no leftover bfloat16 params remain (which break PyTorch FP16 GradScaler on T4)
        for param in model.parameters():
            if param.dtype == torch.bfloat16:
                param.data = param.data.to(torch.float32 if param.requires_grad else torch.float16)

    peft_cfg = PeftLoraConfig(
        r=cfg.lora_r,
        lora_alpha=cfg.lora_alpha,
        lora_dropout=cfg.lora_dropout,
        target_modules=cfg.target_modules,
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, peft_cfg)
    if not use_bf16:
        # Cast trainable LoRA weights to fp32 so PyTorch FP16 GradScaler works cleanly on Turing (T4)
        for param in model.parameters():
            if param.requires_grad and param.dtype != torch.float32:
                param.data = param.data.to(torch.float32)

    has_val = bool(args.val and n_val > 0)
    data_files = {"train": str(args.train)}
    if has_val:
        data_files["validation"] = str(args.val)
    ds = load_dataset("json", data_files=data_files)

    # Convert conversational `messages` into prompt/completion pairs so `completion_only_loss=True`
    # masks system+user tokens and focuses 100% of gradient updates on verified CircuitBuilder code.
    def _to_prompt_completion(example: dict) -> dict:
        msgs = example.get("messages") or []
        if len(msgs) >= 2 and msgs[-1].get("role") == "assistant":
            return {"prompt": msgs[:-1], "completion": [msgs[-1]]}
        return example

    ds = ds.map(_to_prompt_completion, remove_columns=[c for c in ds["train"].column_names if c != "messages"])
    if "messages" in ds["train"].column_names:
        ds = ds.remove_columns(["messages"])

    steps_per_epoch = max(1, n_train // max(1, cfg.batch_size * cfg.grad_accum_steps))
    warmup_steps = max(1, int(round(cfg.warmup_ratio * steps_per_epoch * cfg.epochs)))

    sft_cfg = SFTConfig(
        output_dir=cfg.output_dir,
        num_train_epochs=cfg.epochs,
        per_device_train_batch_size=cfg.batch_size,
        gradient_accumulation_steps=cfg.grad_accum_steps,
        learning_rate=cfg.learning_rate,
        warmup_steps=warmup_steps,
        lr_scheduler_type="cosine",
        bf16=use_bf16,
        fp16=False,
        completion_only_loss=True,
        gradient_checkpointing=True,
        max_length=cfg.max_seq_len,
        logging_steps=2,
        eval_strategy="epoch" if has_val else "no",
        save_strategy="epoch",
        seed=cfg.seed,
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=ds["train"],
        eval_dataset=ds.get("validation"),
        args=sft_cfg,
    )
    trainer.train()
    trainer.save_model(cfg.output_dir)
    tokenizer.save_pretrained(cfg.output_dir)
    print(f"Saved LoRA adapter to {cfg.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
