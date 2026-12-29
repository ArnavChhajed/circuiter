"""Core LLM Agent Loop: Prompt -> Python Builder API -> KiCad 8 -> ERC/DRC Auto-Fix -> Explanation.

Every attempt is recorded in `AgentRunResult.attempts` so verified traces
(prompt, generated code, ERC/DRC outcomes, final IR) are ready for Day 5's
dataset logger and future custom PCB model fine-tuning.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from circuiter.agent.board_rag import build_board_rag_context
from circuiter.agent.explainer import explain_circuit_markdown
from circuiter.agent.providers import LLMMessage, LLMProvider, create_provider
from circuiter.agent.sandbox import SandboxError, execute_builder_code, extract_python_code
from circuiter.builder.blocks import ALL_BLOCKS
from circuiter.checks.datasheet import DatasheetCheckReport, run_datasheet_checks
from circuiter.ir.diff import CircuitDiff, diff_circuits
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import VerificationReport, find_kicad_cli, run_drc, run_erc
from circuiter.kicad.generator import GeneratedProject, generate_kicad_project
from circuiter.parts.datasheet_rag import build_rag_context
from circuiter.parts.verified_library import list_verified_parts


class AgentAttempt(BaseModel):
    """One iteration of code generation + sandbox execution + KiCad ERC/DRC verification."""

    attempt: int
    code: str
    error: Optional[str] = None
    erc_passed: Optional[bool] = None
    erc_errors: int = 0
    drc_layout_errors: int = 0
    succeeded: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


class AgentRunResult(BaseModel):
    """Final deliverable from `CircuitAgent.design(...)` or `CircuitAgent.edit(...)`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    prompt: str
    mode: Literal["design", "edit"] = "design"
    provider: str
    model: str
    succeeded: bool
    ir: Optional[CircuitIR] = None
    explanation_md: str = ""
    diff: Optional[CircuitDiff] = None
    erc: Optional[VerificationReport] = None
    drc: Optional[VerificationReport] = None
    datasheet_report: Optional[DatasheetCheckReport] = None
    out_dir: str
    schematic_path: Optional[str] = None
    pcb_path: Optional[str] = None
    explanation_path: Optional[str] = None
    code_path: Optional[str] = None
    attempts: list[AgentAttempt] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


def _build_system_prompt() -> str:
    """Build a compact system prompt describing the CircuitBuilder API and verified parts."""
    parts_lines: list[str] = []
    for tmpl in list_verified_parts():
        pin_names = ", ".join(f"{p.number}:{p.name}" for p in tmpl.pins)
        parts_lines.append(
            f"- `{tmpl.key}` ({tmpl.name}, {tmpl.footprint}, default LCSC {tmpl.default_lcsc}): pins [{pin_names}]"
        )
    parts_block = "\n".join(parts_lines)

    block_names = ", ".join(sorted(ALL_BLOCKS))
    return (
        "You are Circuiter, an expert hardware & PCB design engineer.\n"
        "Respond ONLY with a single ```python ... ``` code block that constructs a `CircuitIR` named `ir` "
        "using the pre-imported `CircuitBuilder` API. Do NOT write imports or raw KiCad files.\n\n"
        "Available pre-imported objects:\n"
        "- `CircuitBuilder(project_name, summary_simple='', width_mm=50.0, height_mm=40.0)`\n"
        "- `CircuitBuilder.from_ir(existing_ir)` (for editing an existing board)\n"
        "- `b.add_verified_part(ref, part_key, value=None, lcsc_override=None, role_simple=None, placement_hint=None)`\n"
        "- `b.add_component(ref, name, value, category, footprint, pins=[PinSpec(...)], sourcing=PartSourcing(...), role_simple=...)`\n"
        "- `b.remove_component(ref)`\n"
        "- `b.add_power_rail(net_name, voltage_v, max_current_ma, source_ref, endpoints=[...])`\n"
        "- `b.add_decoupling(ic_ref, power_net, gnd_net='GND', *, value='100nF', ref=None, lcsc_part='C14663')`\n"
        "- `b.connect(net_name, (ref, pin_name_or_number), ..., is_power=False, voltage_v=None, description_simple='')`\n"
        "- `b.explain(topic, choice, why_simple, tradeoffs='', datasheet_ref=None)`\n"
        "- `b.add_copper_pour(net_name='GND', layer='B.Cu')`, `b.add_mounting_holes(hole_diameter_mm=3.2)`, `b.add_silkscreen_label(text)`, `b.set_4layer_stackup()`\n"
        f"- Verified sub-circuit blocks (all take `b` as first arg): {block_names}\n"
        "- `ir = b.build()`\n\n"
        "Hard rules:\n"
        "1. Low-voltage DC only (<= 24V). Never design mains AC, high voltage, or bare Li-ion BMS.\n"
        "2. Never guess IC pinouts: always use built-in verified parts below or explicitly verified datasheet pins.\n"
        "3. Every power rail must have a valid `POWER_OUT` driver (e.g. USB-C VBUS or LDO VOUT) and GND must have a `POWER_OUT` source so KiCad ERC passes with 0 errors.\n"
        "4. Always add plain-English `role_simple` and `b.explain(...)` entries.\n\n"
        "Built-in verified parts (`part_key`):\n"
        f"{parts_block}\n"
    )


SYSTEM_PROMPT = _build_system_prompt()


def _build_compact_system_prompt() -> str:
    """Compact (~220-token) system prompt for QLoRA fine-tuning and local LoRA inference.

    Keeps full prompt + verified CircuitBuilder completion well under 2048 tokens so
    training never truncates assistant code and local inference runs ~5x faster on T4 GPUs.
    """
    block_names = ", ".join(sorted(ALL_BLOCKS))
    return (
        "You are Circuiter, an expert hardware & PCB design engineer.\n"
        "Respond ONLY with a single ```python ... ``` code block that constructs `ir = b.build()` "
        "using the pre-imported `CircuitBuilder` API. Do NOT write imports or raw KiCad files.\n"
        "Pre-imported blocks: " + block_names + ".\n"
        "Core API: `CircuitBuilder(name, summary, width_mm, height_mm)`, `CircuitBuilder.from_ir(existing_ir)`, "
        "`b.add_verified_part(ref, part_key, value=...)`, `b.add_decoupling(ic_ref, power_net, 'GND')`, "
        "`b.connect(net, (ref, pin), ..., is_power=..., voltage_v=...)`, `b.add_copper_pour(net, layer=...)`, "
        "`b.add_mounting_holes()`, `b.add_silkscreen_label(text, x_mm, y_mm)`, `b.set_4layer_stackup()`, "
        "`b.explain(topic, choice, why_simple)`, `ir = b.build()`.\n"
        "Safety: low-voltage DC (<=24V) only; zero ERC/DRC/datasheet errors."
    )


COMPACT_SYSTEM_PROMPT = _build_compact_system_prompt()


class CircuitAgent:
    """Orchestrates LLM generation -> sandbox -> KiCad 8 -> ERC/DRC/datasheet auto-fix -> explanation."""

    def __init__(
        self,
        provider: Optional[LLMProvider] = None,
        *,
        provider_name: str = "auto",
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        run_kicad_checks: bool = True,
        trace_logger: Optional[Any] = None,
    ) -> None:
        self.provider: LLMProvider = provider or create_provider(
            provider_name,
            model=model,
            api_key=api_key,
            base_url=base_url,
        )
        self.run_kicad_checks = run_kicad_checks and bool(find_kicad_cli())
        self.trace_logger = trace_logger

    def design(
        self,
        prompt: str,
        out_dir: str | Path,
        *,
        max_attempts: int = 3,
        user_memory_context: str = "",
        extra_rag_traces: Optional[list[Path]] = None,
    ) -> AgentRunResult:
        """Design a new circuit from a natural-language prompt and verify it with KiCad."""
        is_local_lora = getattr(self.provider, "provider_name", "") == "local_lora"
        if is_local_lora:
            mem_prefix = f"{user_memory_context}\n\n" if user_memory_context else ""
            ds_ctx = build_rag_context(prompt, top_k=3)
            user_prompt = f"{mem_prefix}Design a new PCB:\n\n{prompt}" + (
                f"\n\n{ds_ctx}" if ds_ctx else ""
            )
        else:
            effective_prompt = prompt
            if user_memory_context and getattr(self.provider, "provider_name", "") == "demo":
                from circuiter.agent.memory import apply_memory_defaults_to_prompt

                effective_prompt = apply_memory_defaults_to_prompt(prompt, user_memory_context)
            rag_ctx = build_rag_context(effective_prompt, top_k=5)
            board_rag_ctx = build_board_rag_context(
                effective_prompt,
                mode="design",
                top_k=2,
                extra_trace_paths=extra_rag_traces,
            )
            user_prompt = (
                f"Design a complete, ERC-clean low-voltage PCB for this request:\n{effective_prompt}\n\n"
                "Use built-in verified parts or sub-circuit blocks, add decoupling capacitors and pull-ups where needed, "
                "and explain every major design choice in simple terms."
                + (f"\n\n{user_memory_context}" if user_memory_context else "")
                + (f"\n\n{rag_ctx}" if rag_ctx else "")
                + (f"\n\n{board_rag_ctx}" if board_rag_ctx else "")
            )
        return self._run_loop(
            prompt=prompt,
            initial_user_message=user_prompt,
            out_dir=Path(out_dir),
            existing_ir=None,
            max_attempts=max_attempts,
        )

    def edit(
        self,
        existing_ir: CircuitIR,
        instruction: str,
        out_dir: str | Path,
        *,
        max_attempts: int = 3,
        user_memory_context: str = "",
        extra_rag_traces: Optional[list[Path]] = None,
    ) -> AgentRunResult:
        """Edit an existing CircuitIR from a natural-language instruction and produce a HardwareDiff."""
        is_local_lora = getattr(self.provider, "provider_name", "") == "local_lora"
        if is_local_lora:
            comp_summary = ", ".join(f"{c.ref}:{c.value}" for c in existing_ir.components)
            net_summary = ", ".join(n.name for n in existing_ir.nets)
            mem_prefix = f"{user_memory_context}\n\n" if user_memory_context else ""
            user_prompt = (
                f"{mem_prefix}Edit the existing board (`existing_ir` is pre-loaded):\n"
                f"Project: {existing_ir.project_name} ({existing_ir.board.width_mm}x{existing_ir.board.height_mm}mm)\n"
                f"Components: {comp_summary}\n"
                f"Nets: {net_summary}\n\n"
                f"Instruction:\n{instruction}"
            )
        else:
            existing_summary = existing_ir.model_dump_json(indent=2)
            rag_ctx = build_rag_context(instruction, top_k=4)
            board_rag_ctx = build_board_rag_context(
                instruction,
                mode="edit",
                top_k=2,
                extra_trace_paths=extra_rag_traces,
            )
            user_prompt = (
                f"Existing CircuitIR (`existing_ir` is pre-loaded in scope):\n```json\n{existing_summary}\n```\n\n"
                f"Edit instruction:\n{instruction}\n\n"
                "Start with `b = CircuitBuilder.from_ir(existing_ir)`, apply only the requested changes, "
                "add a `b.explain(...)` entry explaining what changed and why, and finish with `ir = b.build()`."
                + (f"\n\n{user_memory_context}" if user_memory_context else "")
                + (f"\n\n{rag_ctx}" if rag_ctx else "")
                + (f"\n\n{board_rag_ctx}" if board_rag_ctx else "")
            )
        return self._run_loop(
            prompt=instruction,
            initial_user_message=user_prompt,
            out_dir=Path(out_dir),
            existing_ir=existing_ir,
            max_attempts=max_attempts,
        )

    def _run_loop(
        self,
        *,
        prompt: str,
        initial_user_message: str,
        out_dir: Path,
        existing_ir: Optional[CircuitIR],
        max_attempts: int,
    ) -> AgentRunResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        is_local_lora = getattr(self.provider, "provider_name", "") == "local_lora"
        sys_prompt = COMPACT_SYSTEM_PROMPT if is_local_lora else _build_system_prompt()
        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=sys_prompt),
            LLMMessage(role="user", content=initial_user_message),
        ]

        attempts: list[AgentAttempt] = []
        last_ir: Optional[CircuitIR] = None
        last_proj: Optional[GeneratedProject] = None
        last_erc: Optional[VerificationReport] = None
        last_drc: Optional[VerificationReport] = None
        last_ds: Optional[DatasheetCheckReport] = None
        last_code = ""
        succeeded = False

        total_input_tokens = 0
        total_output_tokens = 0

        for attempt_num in range(1, max(1, max_attempts) + 1):
            resp = self.provider.generate(messages)
            est_in = max(1, sum(len(m.content) for m in messages) // 4)
            est_out = max(1, len(resp.content) // 4)
            att_in = int(resp.input_tokens) if resp.input_tokens is not None else est_in
            att_out = int(resp.output_tokens) if resp.output_tokens is not None else est_out
            total_input_tokens += att_in
            total_output_tokens += att_out
            code = extract_python_code(resp.content)
            last_code = code
            messages.append(LLMMessage(role="assistant", content=resp.content))

            try:
                ir = execute_builder_code(code, existing_ir=existing_ir)
            except SandboxError as exc:
                attempts.append(
                    AgentAttempt(
                        attempt=attempt_num,
                        code=code,
                        error=str(exc),
                        input_tokens=att_in,
                        output_tokens=att_out,
                    )
                )
                messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            f"Attempt {attempt_num} failed during execution:\n{exc}\n\n"
                            "Fix the error and return ONLY the corrected ```python ... ``` code block."
                        ),
                    )
                )
                continue

            last_ir = ir
            proj = generate_kicad_project(ir, out_dir)
            last_proj = proj

            erc_res: Optional[VerificationReport] = None
            drc_res: Optional[VerificationReport] = None
            layout_errors: list[dict] = []

            if self.run_kicad_checks:
                erc_res = run_erc(proj.sch_path)
                drc_res = run_drc(proj.pcb_path)
                last_erc = erc_res
                last_drc = drc_res
                layout_errors = [
                    v
                    for v in drc_res.violations
                    if v.get("severity") == "error" and v.get("type") != "unconnected_items"
                ]

            erc_ok = erc_res is None or (erc_res.passed and erc_res.error_count == 0)
            drc_ok = len(layout_errors) == 0
            ds_res = run_datasheet_checks(ir)
            last_ds = ds_res
            ds_ok = ds_res.passed

            if erc_ok and drc_ok and ds_ok:
                attempts.append(
                    AgentAttempt(
                        attempt=attempt_num,
                        code=code,
                        erc_passed=erc_res.passed if erc_res else None,
                        erc_errors=erc_res.error_count if erc_res else 0,
                        drc_layout_errors=0,
                        succeeded=True,
                        input_tokens=att_in,
                        output_tokens=att_out,
                    )
                )
                succeeded = True
                break

            # Build concise error feedback for the next auto-fix iteration
            feedback_parts: list[str] = []
            if not erc_ok and erc_res is not None:
                erc_msgs = [
                    f"- [{v.get('type')}] {v.get('description')}"
                    for v in erc_res.violations
                    if v.get("severity") == "error"
                ]
                feedback_parts.append("KiCad ERC errors:\n" + "\n".join(erc_msgs[:10]))
            if not drc_ok:
                drc_msgs = [
                    f"- [{v.get('type')}] {v.get('description')}"
                    for v in layout_errors[:10]
                ]
                feedback_parts.append("KiCad DRC layout errors:\n" + "\n".join(drc_msgs))
            if not ds_ok:
                ds_msgs = [
                    f"- [{f.rule_id}] {f.message_simple} (Fix: {f.fix_hint})"
                    for f in ds_res.findings
                    if f.severity == "error"
                ]
                feedback_parts.append("Datasheet / electrical sanity errors:\n" + "\n".join(ds_msgs[:10]))

            feedback = "\n\n".join(feedback_parts)
            attempts.append(
                AgentAttempt(
                    attempt=attempt_num,
                    code=code,
                    error=feedback,
                    erc_passed=erc_res.passed if erc_res else None,
                    erc_errors=erc_res.error_count if erc_res else 0,
                    drc_layout_errors=len(layout_errors),
                    succeeded=False,
                    input_tokens=att_in,
                    output_tokens=att_out,
                )
            )
            messages.append(
                LLMMessage(
                    role="user",
                    content=(
                        f"Attempt {attempt_num} produced KiCad verification errors:\n{feedback}\n\n"
                        "Fix these electrical/layout errors and return ONLY the corrected ```python ... ``` code block."
                    ),
                )
            )

        diff = diff_circuits(existing_ir, last_ir) if (existing_ir is not None and last_ir is not None) else None
        explanation_md = (
            explain_circuit_markdown(last_ir, diff=diff, erc=last_erc, drc=last_drc, datasheet_report=last_ds)
            if last_ir is not None
            else "# Design Failed\n\nAll attempts failed before producing a valid CircuitIR.\n"
        )

        explanation_path = out_dir / "EXPLANATION.md"
        explanation_path.write_text(explanation_md, encoding="utf-8")

        code_path = out_dir / "builder_code.py"
        code_path.write_text(last_code + "\n", encoding="utf-8")

        run_mode: Literal["design", "edit"] = "edit" if existing_ir is not None else "design"
        result = AgentRunResult(
            prompt=prompt,
            mode=run_mode,
            provider=self.provider.provider_name,
            model=self.provider.model,
            succeeded=succeeded,
            ir=last_ir,
            explanation_md=explanation_md,
            diff=diff,
            erc=last_erc,
            drc=last_drc,
            datasheet_report=last_ds,
            out_dir=str(out_dir),
            schematic_path=str(last_proj.sch_path) if last_proj else None,
            pcb_path=str(last_proj.pcb_path) if last_proj else None,
            explanation_path=str(explanation_path),
            code_path=str(code_path),
            attempts=attempts,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            total_tokens=total_input_tokens + total_output_tokens,
        )
        if self.trace_logger is not None:
            self.trace_logger.log_agent_run(
                result,
                before_ir_json=existing_ir.model_dump_json() if existing_ir is not None else None,
            )
        return result
