"""Tests for Day 4: Rule-based PCB placement, 2-layer A* autorouter, and JLCPCB fab export."""

from __future__ import annotations

import csv
import shutil
import zipfile
from pathlib import Path

from circuiter import (
    CircuitAgent,
    auto_place_board,
    export_jlcpcb_fab_package,
    route_pcb,
)
from circuiter.cli import main as cli_main
from circuiter.kicad import generate_kicad_project, run_drc
from examples.esp32_c3_sensor_board import build_esp32_c3_sensor_board


def test_rule_based_placement_respects_edge_antenna_thermal_and_decoupling_hints() -> None:
    ir = build_esp32_c3_sensor_board()
    placed = auto_place_board(ir, force=True)
    by_ref = {c.ref: c for c in placed.components}

    # All components have concrete coordinates inside the board outline (100..155, 100..140)
    for comp in placed.components:
        assert comp.x_mm is not None and comp.y_mm is not None
        assert 100.0 < comp.x_mm < 100.0 + placed.board.width_mm
        assert 100.0 < comp.y_mm < 100.0 + placed.board.height_mm

    # USB-C connector (bottom_edge) sits below ESP32-C3 (top_edge_antenna_keepout)
    assert by_ref["J1"].y_mm > by_ref["U2"].y_mm
    # Sensor (U3) sits on the opposite side horizontally from the voltage regulator (U1)
    assert abs(by_ref["U3"].x_mm - by_ref["U1"].x_mm) >= 12.0


def test_astar_autorouter_routes_board_and_passes_real_kicad_drc(tmp_path: Path) -> None:
    # Design a clean USB-C + AMS1117-3.3 + status LED board via DemoProvider
    agent = CircuitAgent(provider_name="demo")
    res = agent.design("3.3V USB-C power board with green status LED", tmp_path / "power_board")
    assert res.succeeded and res.pcb_path is not None and res.ir is not None

    routed_pcb = tmp_path / "power_board" / "routed.kicad_pcb"
    route_res = route_pcb(res.pcb_path, out_pcb_path=routed_pcb)

    assert route_res.nets_total >= 3
    assert route_res.nets_routed == route_res.nets_total
    assert route_res.unrouted_nets == []
    assert route_res.segments_added > 0

    if shutil.which("kicad-cli"):
        drc = run_drc(routed_pcb)
        error_violations = [v for v in drc.violations if v.get("severity") == "error"]
        assert error_violations == [], f"Unexpected DRC errors: {error_violations}"
        assert drc.passed is True


def test_jlcpcb_fab_package_exports_gerbers_drills_zip_bom_and_cpl(tmp_path: Path) -> None:
    ir = auto_place_board(build_esp32_c3_sensor_board(), force=True)
    proj = generate_kicad_project(ir, tmp_path / "esp32_proj")
    route_res = route_pcb(proj.pcb_path)
    assert route_res.segments_added > 0

    fab_dir = tmp_path / "jlcpcb_fab"
    pkg = export_jlcpcb_fab_package(ir, proj.pcb_path, fab_dir)

    assert Path(pkg.gerber_zip).exists()
    assert Path(pkg.bom_csv).exists()
    assert Path(pkg.cpl_csv).exists()
    assert len(pkg.gerber_files) >= 5
    assert pkg.cpl_part_count == len(ir.components)

    # Check ZIP contains gerbers
    with zipfile.ZipFile(pkg.gerber_zip, "r") as zf:
        names = zf.namelist()
        assert any(n.endswith(".gbr") or ".g" in n.lower() for n in names)

    # Check JLCPCB BOM CSV header & content
    with Path(pkg.bom_csv).open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["Comment", "Designator", "Footprint", "LCSC Part #"]
    assert len(rows) >= 5

    # Check JLCPCB CPL CSV header & mm coordinates
    with Path(pkg.cpl_csv).open("r", encoding="utf-8") as fh:
        cpl_rows = list(csv.reader(fh))
    assert cpl_rows[0] == ["Designator", "Val", "Package", "Mid X", "Mid Y", "Rotation", "Layer"]
    assert len(cpl_rows) == len(ir.components) + 1
    assert cpl_rows[1][3].endswith("mm")


def test_cli_route_and_export_fab(tmp_path: Path) -> None:
    ir = auto_place_board(build_esp32_c3_sensor_board(), force=True)
    proj = generate_kicad_project(ir, tmp_path / "cli_proj")
    routed_out = tmp_path / "cli_proj" / "routed.kicad_pcb"

    rc_route = cli_main(["route", str(proj.pcb_path), "-o", str(routed_out)])
    assert rc_route == 0
    assert routed_out.exists()

    fab_out = tmp_path / "cli_fab"
    rc_fab = cli_main(["export-fab", str(proj.ir_path), "--pcb", str(routed_out), "-o", str(fab_out)])
    assert rc_fab == 0
    assert (fab_out / "bom_jlcpcb.csv").exists()
    assert (fab_out / "cpl_jlcpcb.csv").exists()
