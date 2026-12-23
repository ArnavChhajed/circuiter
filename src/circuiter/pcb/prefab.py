"""Day 13: Pre-fabrication JLCPCB sign-off checklist.

Evaluates electrical, layout, sourcing, manufacturability, and artifact checks
before a user submits Gerbers + BOM + CPL to JLCPCB.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import find_kicad_cli, run_drc, run_erc


class PreFabCheckItem(BaseModel):
    """Single item in the pre-fabrication sign-off checklist."""

    check_id: str
    title: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class PreFabChecklistReport(BaseModel):
    """Overall pre-fab manufacturing readiness sign-off report."""

    project_name: str
    ready_to_order: bool
    passed_count: int
    warn_count: int
    fail_count: int
    checks: list[PreFabCheckItem] = Field(default_factory=list)


def run_prefab_checklist(
    ir: CircuitIR,
    *,
    sch_path: Optional[str | Path] = None,
    pcb_path: Optional[str | Path] = None,
    fab_dir: Optional[str | Path] = None,
) -> PreFabChecklistReport:
    """Run all pre-fabrication sign-off checks and return a structured report."""
    checks: list[PreFabCheckItem] = []

    # 1. Datasheet & electrical sanity checks
    ds = run_datasheet_checks(ir)
    if ds.error_count == 0 and ds.warning_count == 0:
        checks.append(PreFabCheckItem(check_id="DATASHEET", title="Datasheet & electrical sanity", status="pass", detail="0 errors, 0 warnings."))
    elif ds.error_count == 0:
        checks.append(PreFabCheckItem(check_id="DATASHEET", title="Datasheet & electrical sanity", status="warn", detail=f"0 errors, {ds.warning_count} warning(s)."))
    else:
        checks.append(PreFabCheckItem(check_id="DATASHEET", title="Datasheet & electrical sanity", status="fail", detail=f"{ds.error_count} error(s) must be fixed before fab."))

    # 2. KiCad ERC & DRC
    has_kicad = find_kicad_cli() is not None
    if sch_path and Path(sch_path).exists() and has_kicad:
        erc = run_erc(sch_path)
        checks.append(
            PreFabCheckItem(
                check_id="KICAD_ERC",
                title="KiCad schematic ERC",
                status="pass" if erc.passed and erc.error_count == 0 else "fail",
                detail=f"{erc.error_count} error(s), {erc.warning_count} warning(s).",
            )
        )
    else:
        checks.append(
            PreFabCheckItem(
                check_id="KICAD_ERC",
                title="KiCad schematic ERC",
                status="warn",
                detail="Skipped (schematic path or kicad-cli unavailable).",
            )
        )

    if pcb_path and Path(pcb_path).exists() and has_kicad:
        drc = run_drc(pcb_path)
        unconn = sum(1 for v in drc.violations if v.get("type") == "unconnected_items")
        if drc.passed and drc.error_count == 0 and unconn == 0:
            checks.append(PreFabCheckItem(check_id="KICAD_DRC", title="KiCad PCB DRC & routing completeness", status="pass", detail="0 DRC errors, 0 unconnected nets."))
        else:
            checks.append(
                PreFabCheckItem(
                    check_id="KICAD_DRC",
                    title="KiCad PCB DRC & routing completeness",
                    status="fail",
                    detail=f"{drc.error_count} DRC error(s), {unconn} unconnected item(s). Route board cleanly before ordering.",
                )
            )
    else:
        checks.append(
            PreFabCheckItem(
                check_id="KICAD_DRC",
                title="KiCad PCB DRC & routing completeness",
                status="warn",
                detail="Skipped (PCB path or kicad-cli unavailable).",
            )
        )

    # 3. JLCPCB / LCSC BOM sourcing coverage
    non_mech = [c for c in ir.components if c.category != "mechanical"]
    missing_lcsc = [c.ref for c in non_mech if not c.sourcing.lcsc_part]
    if not missing_lcsc:
        checks.append(PreFabCheckItem(check_id="LCSC_SOURCING", title="LCSC part numbers assigned", status="pass", detail=f"All {len(non_mech)} BOM parts have LCSC part numbers."))
    else:
        checks.append(
            PreFabCheckItem(
                check_id="LCSC_SOURCING",
                title="LCSC part numbers assigned",
                status="warn",
                detail=f"{len(missing_lcsc)} part(s) missing LCSC ID: {', '.join(missing_lcsc[:6])}.",
            )
        )

    # 4. Board dimensions & JLCPCB fab limits (min 10x10 mm, max 400x500 mm)
    w, h = ir.board.width_mm, ir.board.height_mm
    if pcb_path and Path(pcb_path).exists():
        from circuiter.pcb.fab_export import detect_pcb_bounds

        bounds = detect_pcb_bounds(pcb_path)
        if bounds is not None:
            w = round(max(0.0, bounds[2] - bounds[0]), 6)
            h = round(max(0.0, bounds[3] - bounds[1]), 6)
    if 10.0 <= w <= 400.0 and 10.0 <= h <= 500.0:
        checks.append(
            PreFabCheckItem(
                check_id="BOARD_DIMS",
                title="Board dimensions & stackup",
                status="pass",
                detail=f"{w:.1f} x {h:.1f} mm, {ir.board.layers}-layer FR-4 ({ir.board.thickness_mm} mm).",
            )
        )
    else:
        checks.append(
            PreFabCheckItem(
                check_id="BOARD_DIMS",
                title="Board dimensions & stackup",
                status="fail",
                detail=f"{w:.1f} x {h:.1f} mm is outside standard JLCPCB bounds (10x10 to 400x500 mm).",
            )
        )

    # 5. Low-voltage safety scope check (<= 24V DC)
    max_v = max((r.voltage_v for r in ir.power_rails), default=0.0)
    if max_v <= 24.0:
        checks.append(PreFabCheckItem(check_id="SAFETY_VOLTAGE", title="Low-voltage DC safety scope", status="pass", detail=f"Max rail voltage {max_v:.1f}V DC (<= 24V DC limit)."))
    else:
        checks.append(PreFabCheckItem(check_id="SAFETY_VOLTAGE", title="Low-voltage DC safety scope", status="fail", detail=f"Rail voltage {max_v:.1f}V exceeds 24V DC safety scope."))

    # 6. Fabrication output files check (required for ready_to_order)
    if fab_dir is not None:
        fd = Path(fab_dir)
        has_gerber_zip = any(fd.glob("*gerbers*.zip")) if fd.exists() else False
        has_bom = any(fd.glob("*bom*.csv")) if fd.exists() else False
        has_cpl = any(fd.glob("*cpl*.csv")) if fd.exists() else False
        if has_gerber_zip and has_bom and has_cpl:
            checks.append(PreFabCheckItem(check_id="FAB_ARTIFACTS", title="JLCPCB Gerbers + BOM + CPL package", status="pass", detail="Gerbers ZIP, BOM CSV, and CPL CSV are present."))
        else:
            missing = [
                name
                for name, ok in (("Gerbers ZIP", has_gerber_zip), ("BOM CSV", has_bom), ("CPL CSV", has_cpl))
                if not ok
            ]
            checks.append(
                PreFabCheckItem(
                    check_id="FAB_ARTIFACTS",
                    title="JLCPCB Gerbers + BOM + CPL package",
                    status="warn",
                    detail=f"Missing: {', '.join(missing)}. Run Export Fab before ordering.",
                )
            )
    else:
        checks.append(
            PreFabCheckItem(
                check_id="FAB_ARTIFACTS",
                title="JLCPCB Gerbers + BOM + CPL package",
                status="warn",
                detail="No fab package directory provided. Run Export Fab before ordering.",
            )
        )

    passed_count = sum(1 for c in checks if c.status == "pass")
    warn_count = sum(1 for c in checks if c.status == "warn")
    fail_count = sum(1 for c in checks if c.status == "fail")
    by_id = {c.check_id: c.status for c in checks}
    required_passed = all(by_id.get(cid) == "pass" for cid in ("KICAD_ERC", "KICAD_DRC", "FAB_ARTIFACTS"))

    return PreFabChecklistReport(
        project_name=ir.project_name,
        ready_to_order=(fail_count == 0 and required_passed),
        passed_count=passed_count,
        warn_count=warn_count,
        fail_count=fail_count,
        checks=checks,
    )
