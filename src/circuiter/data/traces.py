"""Opt-in verified training-trace logger for future custom PCB LLM fine-tuning.

Privacy & quality invariants:
- `opt_in=False` by default: user designs are NEVER logged unless explicitly opted in.
- `verified_only=True` by default: only ERC-clean, DRC-clean, and datasheet-check-clean
  traces are written to the training dataset, preventing broken circuits from poisoning SFT.
- `export_sft_jsonl(...)` converts logged traces directly into OpenAI/HuggingFace chat-SFT
  `{"messages": [...]}` JSONL records ready for LoRA fine-tuning.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from circuiter.agent.loop import AgentRunResult, COMPACT_SYSTEM_PROMPT, SYSTEM_PROMPT


class VerifiedTraceRecord(BaseModel):
    """One verified prompt -> Builder Python code -> KiCad/datasheet outcome record."""

    timestamp_utc: str
    mode: Literal["design", "edit"]
    provider: str
    model: str
    prompt: str
    before_ir_json: Optional[str] = None
    builder_code: str
    after_ir_json: str
    explanation_md: str
    attempts_used: int
    erc_errors: int
    drc_errors: int
    datasheet_errors: int
    datasheet_warnings: int
    verified: bool
    tags: list[str] = Field(default_factory=list)


class TraceLogger:
    """Append-only JSONL logger for verified Circuiter agent traces (opt-in only)."""

    def __init__(
        self,
        trace_file: str | Path,
        *,
        opt_in: bool = False,
        verified_only: bool = True,
    ) -> None:
        self.trace_file = Path(trace_file)
        self.opt_in = opt_in
        self.verified_only = verified_only

    def log_agent_run(
        self,
        result: AgentRunResult,
        *,
        before_ir_json: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> Optional[VerifiedTraceRecord]:
        """Record an `AgentRunResult` if `opt_in=True` (and verified when `verified_only=True`)."""
        if not self.opt_in:
            return None
        if not result.attempts or result.ir is None:
            return None

        last = result.attempts[-1]
        erc_ran = result.erc is not None and last.erc_passed is True
        drc_ran = result.drc is not None
        ds_ran = result.datasheet_report is not None
        ds_errors = result.datasheet_report.error_count if result.datasheet_report else 0
        ds_warnings = result.datasheet_report.warning_count if result.datasheet_report else 0
        erc_errors = last.erc_errors
        drc_errors = last.drc_layout_errors
        verified = bool(
            result.succeeded
            and erc_ran
            and drc_ran
            and ds_ran
            and erc_errors == 0
            and drc_errors == 0
            and ds_errors == 0
        )

        if self.verified_only and not verified:
            return None

        record = VerifiedTraceRecord(
            timestamp_utc=_dt.datetime.now(tz=_dt.timezone.utc).isoformat(),
            mode=result.mode,
            provider=result.provider,
            model=result.model,
            prompt=result.prompt,
            before_ir_json=before_ir_json,
            builder_code=last.code,
            after_ir_json=result.ir.model_dump_json(),
            explanation_md=result.explanation_md,
            attempts_used=len(result.attempts),
            erc_errors=erc_errors,
            drc_errors=drc_errors,
            datasheet_errors=ds_errors,
            datasheet_warnings=ds_warnings,
            verified=verified,
            tags=list(tags or []),
        )

        self.trace_file.parent.mkdir(parents=True, exist_ok=True)
        with self.trace_file.open("a", encoding="utf-8") as fh:
            fh.write(record.model_dump_json() + "\n")
        return record


def export_sft_jsonl(
    trace_file: str | Path,
    out_jsonl: str | Path,
    *,
    compact_system_prompt: bool = True,
) -> int:
    """Convert a verified trace JSONL file into chat-SFT `{"messages": [...]}` JSONL for LoRA fine-tuning."""
    src = Path(trace_file)
    dst = Path(out_jsonl)
    if not src.exists():
        raise FileNotFoundError(f"Trace file not found: {src}")

    sys_prompt = COMPACT_SYSTEM_PROMPT if compact_system_prompt else SYSTEM_PROMPT
    dst.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with src.open("r", encoding="utf-8") as fin, dst.open("w", encoding="utf-8") as fout:
        for line in fin:
            line = line.strip()
            if not line:
                continue
            rec = VerifiedTraceRecord.model_validate_json(line)
            if not rec.verified:
                continue
            if rec.mode == "edit" and rec.before_ir_json:
                user_msg = (
                    f"Edit this existing CircuitIR:\n{rec.before_ir_json}\n\n"
                    f"Instruction:\n{rec.prompt}"
                )
            else:
                user_msg = f"Design a new PCB:\n\n{rec.prompt}"

            sft_example = {
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                    {"role": "assistant", "content": f"```python\n{rec.builder_code}\n```"},
                ],
                "metadata": {
                    "mode": rec.mode,
                    "provider": rec.provider,
                    "model": rec.model,
                    "attempts_used": rec.attempts_used,
                    "tags": rec.tags,
                },
            }
            fout.write(json.dumps(sft_example) + "\n")
            count += 1
    return count
