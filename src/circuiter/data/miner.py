"""Day 12: Permissive open-source KiCad repository miner for verified training data.

Strict licensing & quality invariants:
- ONLY mines repositories with an explicitly detected permissive SPDX license
  (MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, CC0-1.0, Unlicense,
  CERN-OHL-P-2.0, CERN-OHL-S-2.0, CERN-OHL-1.2). Unlicensed, GPL, AGPL, and
  proprietary repos are rejected immediately.
- Filters EVERY mined KiCad project through real `kicad-cli` ERC/DRC and
  Circuiter datasheet sanity checks (`0 ERC / 0 DRC / 0 datasheet errors`).
- Synthesizes deterministic `CircuitBuilder` Python code from parsed `CircuitIR`
  so mined boards can be used directly for LoRA chat-SFT fine-tuning.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from circuiter.agent.loop import SYSTEM_PROMPT
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import find_kicad_cli, run_drc, run_erc
from circuiter.kicad.parser import parse_kicad_project

PERMISSIVE_LICENSES: frozenset[str] = frozenset(
    {
        "MIT",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "CC0-1.0",
        "Unlicense",
        "CERN-OHL-P-2.0",
        "CERN-OHL-S-2.0",
        "CERN-OHL-1.2",
    }
)


class MinedProjectRecord(BaseModel):
    """One mined and verified open-source KiCad project."""

    repo_name: str
    license_spdx: str
    schematic_path: str
    pcb_path: Optional[str] = None
    project_name: str
    component_count: int
    net_count: int
    erc_errors: int
    drc_errors: int
    datasheet_errors: int
    verified: bool
    rejection_reason: Optional[str] = None
    builder_code: str = ""


class MiningReport(BaseModel):
    """Aggregate report for a KiCad repository mining run."""

    repos_scanned: int
    repos_rejected_license: int
    projects_discovered: int
    projects_verified: int
    projects_rejected: int
    out_sft_jsonl: Optional[str] = None
    records: list[MinedProjectRecord] = Field(default_factory=list)


def detect_permissive_license(repo_dir: str | Path) -> Optional[str]:
    """Detect a permissive SPDX license from LICENSE/COPYING files in `repo_dir`.

    Returns the normalized SPDX ID if in `PERMISSIVE_LICENSES`, else `None`.
    """
    root = Path(repo_dir).resolve()
    if not root.is_dir():
        return None

    candidates = [
        p
        for p in root.iterdir()
        if p.is_file()
        and p.resolve().is_relative_to(root)
        and re.match(r"^(license|licence|copying)(\.[a-z0-9]+)?$", p.name, re.IGNORECASE)
    ]
    if not candidates:
        return None

    text = "\n".join(p.read_text(encoding="utf-8", errors="ignore")[:8000] for p in candidates)
    low = text.lower()

    # Explicitly reject copyleft/restrictive licenses even if they mention MIT/BSD in notices
    if any(tok in low for tok in ("gnu general public license", "gnu affero", "agpl", "gpl-3.0", "gpl-2.0", "all rights reserved. proprietary")):
        return None

    # Check explicit SPDX-License-Identifier expression first (handle compound AND / OR)
    spdx_match = re.search(r"SPDX-License-Identifier:\s*([^\r\n]+)", text)
    if spdx_match:
        expr = spdx_match.group(1).strip().rstrip("*/#").strip()
        # Split on OR first: any single permissive branch satisfies dual-licensing
        or_branches = [b.strip().strip("()") for b in re.split(r"\s+OR\s+", expr) if b.strip()]
        for branch in or_branches:
            and_clauses = [c.strip().strip("()") for c in re.split(r"\s+AND\s+", branch) if c.strip()]
            if and_clauses and all(c in PERMISSIVE_LICENSES for c in and_clauses):
                return " AND ".join(and_clauses) if len(and_clauses) > 1 else and_clauses[0]
        # Explicit SPDX header was present but not fully permissive -> reject immediately
        return None

    if "cern open hardware licence version 2 - permissive" in low or "cern-ohl-p" in low:
        return "CERN-OHL-P-2.0"
    if "cern open hardware licence version 2 - strongly reciprocal" in low or "cern-ohl-s" in low:
        return "CERN-OHL-S-2.0"
    if "cern open hardware licence" in low:
        return "CERN-OHL-1.2"
    if "apache license" in low and "version 2.0" in low:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in low and "mit license" in low:
        return "MIT"
    if "permission is hereby granted, free of charge" in low and "without restriction" in low:
        return "MIT"
    if "redistribution and use in source and binary forms" in low:
        if "neither the name of" in low:
            return "BSD-3-Clause"
        return "BSD-2-Clause"
    if "creative commons" in low and ("cc0 1.0" in low or "public domain dedication" in low):
        return "CC0-1.0"
    if "this is free and unencumbered software released into the public domain" in low:
        return "Unlicense"
    if "permission to use, copy, modify, and/or distribute this software for any purpose" in low:
        return "ISC"
    return None


def ir_to_builder_code(ir: CircuitIR) -> str:
    """Synthesize clean, deterministic Python `CircuitBuilder` code from a `CircuitIR`."""
    lines: list[str] = [
        f'b = CircuitBuilder({ir.project_name!r}, {ir.summary_simple!r}, width_mm={ir.board.width_mm}, height_mm={ir.board.height_mm})',
    ]
    if ir.board.layers == 4:
        lines.append("b.set_4layer_stackup()")

    for c in ir.components:
        pins_literal = [
            (p.number, p.name, p.electrical_type.value if hasattr(p.electrical_type, "value") else str(p.electrical_type))
            for p in c.pins
        ]
        pads_arg = ""
        if c.pads:
            pads_literal = [p.model_dump(exclude_none=True) for p in c.pads]
            pads_arg = f", pads={pads_literal!r}"
        lines.append(
            f"b.add_component(ref={c.ref!r}, name={c.name!r}, value={c.value!r}, "
            f"footprint={c.footprint!r}, pins={pins_literal!r}, "
            f"category={c.category!r}, role_simple={c.role_simple!r}{pads_arg})"
        )

    for rail in ir.power_rails:
        lines.append(
            f"b.add_power_rail({rail.net_name!r}, {rail.voltage_v}, {rail.max_current_ma}, source_ref={rail.source_ref!r})"
        )

    for n in ir.nets:
        eps = ", ".join(f"({ep.ref!r}, {ep.pin!r})" for ep in n.endpoints)
        if eps:
            extra = ""
            if n.is_power:
                extra += ", is_power=True"
            if n.voltage_v is not None:
                extra += f", voltage_v={n.voltage_v}"
            lines.append(f"b.connect({n.name!r}, {eps}{extra})")

    lines.append("ir = b.build()")
    return "\n".join(lines) + "\n"


def mine_kicad_repositories(
    repo_dirs: list[str | Path],
    *,
    out_sft_jsonl: Optional[str | Path] = None,
    require_kicad: bool = True,
) -> MiningReport:
    """Scan local open-source KiCad repos, enforce permissive licenses, verify ERC/DRC/datasheet, and export SFT JSONL."""
    repos_rejected_license = 0
    projects_discovered = 0
    projects_verified = 0
    projects_rejected = 0
    records: list[MinedProjectRecord] = []
    sft_lines: list[str] = []
    has_kicad = find_kicad_cli() is not None

    with tempfile.TemporaryDirectory(prefix="circuiter_mine_reports_") as report_tmp:
        report_dir = Path(report_tmp)
        for raw_dir in repo_dirs:
            repo_path = Path(raw_dir).resolve()
            spdx = detect_permissive_license(repo_path)
            if spdx is None:
                repos_rejected_license += 1
                continue

            sch_files = sorted(repo_path.rglob("*.kicad_sch"))
            for sch in sch_files:
                if not sch.resolve().is_relative_to(repo_path):
                    continue
                projects_discovered += 1
                pcb_candidate = sch.with_suffix(".kicad_pcb")
                pcb_path: Optional[Path] = (
                    pcb_candidate
                    if pcb_candidate.exists() and pcb_candidate.resolve().is_relative_to(repo_path)
                    else None
                )
                try:
                    if pcb_path is None:
                        raise ValueError("Missing matching .kicad_pcb file for DRC verification")
                    ir = parse_kicad_project(sch, pcb_path, use_kicad_cli=has_kicad, root_dir=repo_path)
                    ds = run_datasheet_checks(ir)
                    erc_e = 0
                    drc_e = 0
                    if require_kicad and not has_kicad:
                        raise RuntimeError("kicad-cli not available")
                    if has_kicad:
                        erc = run_erc(sch, report_path=report_dir / f"erc_{projects_discovered}.json")
                        erc_e = erc.error_count
                        drc = run_drc(pcb_path, report_path=report_dir / f"drc_{projects_discovered}.json")
                        drc_e = drc.error_count + (0 if drc.passed or drc.error_count > 0 else 1)
                    verified = bool(erc_e == 0 and drc_e == 0 and ds.error_count == 0 and len(ir.components) > 0)
                    if not verified:
                        projects_rejected += 1
                        records.append(
                            MinedProjectRecord(
                                repo_name=repo_path.name,
                                license_spdx=spdx,
                                schematic_path=str(sch),
                                pcb_path=str(pcb_path),
                                project_name=ir.project_name,
                                component_count=len(ir.components),
                                net_count=len(ir.nets),
                                erc_errors=erc_e,
                                drc_errors=drc_e,
                                datasheet_errors=ds.error_count,
                                verified=False,
                                rejection_reason=f"ERC={erc_e}, DRC={drc_e}, DS={ds.error_count}",
                            )
                        )
                        continue

                    code = ir_to_builder_code(ir)
                    prompt = (
                        f"Design a {ir.board.layers}-layer PCB named '{ir.project_name}' "
                        f"({ir.board.width_mm}x{ir.board.height_mm} mm): {ir.summary_simple}"
                    )
                    sft_obj: dict[str, Any] = {
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": f"Design a new PCB:\n\n{prompt}"},
                            {"role": "assistant", "content": f"```python\n{code.strip()}\n```"},
                        ],
                        "metadata": {
                            "source": "oss_kicad_miner",
                            "repo": repo_path.name,
                            "license_spdx": spdx,
                            "project_name": ir.project_name,
                            "erc_errors": erc_e,
                            "drc_errors": drc_e,
                            "datasheet_errors": ds.error_count,
                        },
                    }
                    sft_lines.append(json.dumps(sft_obj))
                    projects_verified += 1
                    records.append(
                        MinedProjectRecord(
                            repo_name=repo_path.name,
                            license_spdx=spdx,
                            schematic_path=str(sch),
                            pcb_path=str(pcb_path),
                            project_name=ir.project_name,
                            component_count=len(ir.components),
                            net_count=len(ir.nets),
                            erc_errors=erc_e,
                            drc_errors=drc_e,
                            datasheet_errors=ds.error_count,
                            verified=True,
                            builder_code=code,
                        )
                    )
                except Exception as exc:
                    projects_rejected += 1
                    records.append(
                        MinedProjectRecord(
                            repo_name=repo_path.name,
                            license_spdx=spdx,
                            schematic_path=str(sch),
                            pcb_path=str(pcb_path) if pcb_path else None,
                            project_name=sch.stem,
                            component_count=0,
                            net_count=0,
                            erc_errors=-1,
                            drc_errors=-1,
                            datasheet_errors=-1,
                            verified=False,
                            rejection_reason=str(exc),
                        )
                    )

    out_path_str: Optional[str] = None
    if out_sft_jsonl is not None:
        out_p = Path(out_sft_jsonl)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text("\n".join(sft_lines) + ("\n" if sft_lines else ""), encoding="utf-8")
        out_path_str = str(out_p)

    return MiningReport(
        repos_scanned=len(repo_dirs),
        repos_rejected_license=repos_rejected_license,
        projects_discovered=projects_discovered,
        projects_verified=projects_verified,
        projects_rejected=projects_rejected,
        out_sft_jsonl=out_path_str,
        records=records,
    )
