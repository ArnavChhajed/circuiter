"""End-to-end tests: CircuitBuilder -> KiCad 8 files -> kicad-cli ERC/DRC -> Parser round-trip."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

# Allow importing the example board
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from examples.esp32_c3_sensor_board import build_esp32_c3_sensor_board

from circuiter.kicad import (
    export_gerbers,
    generate_kicad_project,
    parse_kicad_project,
    run_drc,
    run_erc,
)

HAS_KICAD_CLI = shutil.which("kicad-cli") is not None


@pytest.mark.skipif(not HAS_KICAD_CLI, reason="kicad-cli is not installed")
def test_esp32_c3_board_passes_real_kicad_erc_and_roundtrips(tmp_path: Path) -> None:
    ir = build_esp32_c3_sensor_board()
    proj = generate_kicad_project(ir, tmp_path / "esp32_board")

    assert proj.pro_path.exists()
    assert proj.sch_path.exists()
    assert proj.pcb_path.exists()
    assert proj.ir_path.exists()

    # 1. Real KiCad 8 Electrical Rules Check (ERC)
    erc = run_erc(proj.sch_path)
    assert erc.error_count == 0, f"Unexpected ERC errors: {erc.violations}"
    assert erc.passed

    # 2. Real KiCad 8 Design Rules Check (DRC) — verifies valid PCB file & non-overlapping pads
    drc = run_drc(proj.pcb_path)
    # Note: Before Day 4 autorouting, unconnected_items warnings/errors are expected;
    # check that there are zero clearance/overlap/malformed-board errors.
    non_unconnected_errors = [
        v
        for v in drc.violations
        if v.get("severity") == "error" and v.get("type") != "unconnected_items"
    ]
    assert non_unconnected_errors == [], f"Unexpected DRC layout errors: {non_unconnected_errors}"

    # 3. Export Gerbers via kicad-cli
    gerber_dir = export_gerbers(proj.pcb_path, tmp_path / "gerbers")
    gerber_files = list(gerber_dir.glob("*.g*"))
    assert len(gerber_files) >= 5

    # 4. Parse the generated KiCad project back into compact CircuitIR
    parsed = parse_kicad_project(proj.sch_path, proj.pcb_path, use_kicad_cli=True)
    assert parsed.project_name == ir.project_name
    assert len(parsed.components) == len(ir.components)
    assert {c.ref for c in parsed.components} == {c.ref for c in ir.components}
    assert parsed.board.width_mm == pytest.approx(ir.board.width_mm)
    assert parsed.board.height_mm == pytest.approx(ir.board.height_mm)

    # Every net from the original IR should survive the KiCad schematic -> netlist round-trip
    orig_nets = {n.name: {(e.ref, e.pin) for e in n.endpoints} for n in ir.nets}
    parsed_nets = {n.name: {(e.ref, e.pin) for e in n.endpoints} for n in parsed.nets}
    assert parsed_nets == orig_nets

    # 5. Pure-Python schematic fallback (no kicad-cli, no PCB) must also recover all nets
    sch_only = tmp_path / "sch_only"
    sch_only.mkdir()
    copied_sch = sch_only / proj.sch_path.name
    copied_sch.write_text(proj.sch_path.read_text(encoding="utf-8"), encoding="utf-8")
    parsed_fallback = parse_kicad_project(copied_sch, use_kicad_cli=False)
    fallback_nets = {n.name: {(e.ref, e.pin) for e in n.endpoints} for n in parsed_fallback.nets}
    assert fallback_nets == orig_nets

    # 6. Verify SOT-223-3 footprint includes 3 leads + thermal tab (4 pads total, 2 for pin 2)
    pcb_text = proj.pcb_path.read_text(encoding="utf-8")
    assert '(footprint "circuiter:SOT-223-3"' in pcb_text
    assert "(size 3.800 2.000)" in pcb_text


@pytest.mark.skipif(not HAS_KICAD_CLI, reason="kicad-cli is not installed")
def test_cli_verify_fails_on_drc_errors_and_missing_explicit_pcb(tmp_path: Path) -> None:
    from circuiter.cli import main as cli_main

    ir = build_esp32_c3_sensor_board()
    proj = generate_kicad_project(ir, tmp_path / "cli_board")

    # Missing explicit --pcb must fail
    assert cli_main(["verify", str(proj.sch_path), "--pcb", str(tmp_path / "nope.kicad_pcb")]) == 1

    # Unrouted board has DRC unconnected errors -> verify must return non-zero
    assert cli_main(["verify", str(proj.sch_path), "--pcb", str(proj.pcb_path)]) == 1

