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


def test_fab_export_blocks_zip_path_traversal_and_preserves_autoplaced_cpl(tmp_path: Path) -> None:
    import pytest

    ir = build_esp32_c3_sensor_board()
    # Explicitly strip coordinates to simulate an unplaced IR passed to generate_kicad_project
    for comp in ir.components:
        comp.x_mm = None
        comp.y_mm = None
    proj = generate_kicad_project(ir, tmp_path / "unplaced_proj")

    # 1. Path traversal via zip_name or project_name must be rejected
    with pytest.raises(ValueError):
        export_jlcpcb_fab_package(ir, proj.pcb_path, tmp_path / "fab_bad_zip", zip_name="../evil.zip")

    bad_ir = ir.model_copy(deep=True)
    bad_ir.project_name = "../../evil_board"
    with pytest.raises(ValueError):
        export_jlcpcb_fab_package(bad_ir, proj.pcb_path, tmp_path / "fab_bad_proj")

    # 2. Even if unplaced `ir` is passed to export_jlcpcb_fab_package, CPL must NOT stack parts at (0, 0)
    pkg = export_jlcpcb_fab_package(ir, proj.pcb_path, tmp_path / "fab_ok")
    with Path(pkg.cpl_csv).open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))[1:]
    coords = {(r[3], r[4]) for r in rows}
    assert len(coords) == len(ir.components)
    assert ("0.000mm", "0.000mm") not in coords


def test_router_idempotent_on_reroute_and_handles_gr_line_and_rotated_pads(tmp_path: Path) -> None:
    # 1. Re-routing an already routed board must be idempotent (0 duplicate segments/vias)
    agent = CircuitAgent(provider_name="demo")
    res = agent.design("3.3V USB-C power board with green status LED", tmp_path / "reroute_board")
    assert res.succeeded and res.pcb_path is not None

    routed_once = tmp_path / "reroute_board" / "routed_once.kicad_pcb"
    r1 = route_pcb(res.pcb_path, out_pcb_path=routed_once)
    assert r1.segments_added > 0

    routed_twice = tmp_path / "reroute_board" / "routed_twice.kicad_pcb"
    r2 = route_pcb(routed_once, out_pcb_path=routed_twice)
    assert r2.segments_added == 0
    assert r2.vias_added == 0
    assert r2.nets_routed == r2.nets_total

    # 2. Board outlined with gr_line (not gr_rect) + independently rotated pad + fine-pitch shared cell
    pcb_lines = tmp_path / "line_outline.kicad_pcb"
    pcb_lines.write_text(
        """(kicad_pcb (version 20240108) (generator "test")
  (net 0 "")
  (net 1 "NET_A")
  (net 2 "NET_B")
  (gr_line (start 10 10) (end 40 10) (layer "Edge.Cuts"))
  (gr_line (start 40 10) (end 40 30) (layer "Edge.Cuts"))
  (gr_line (start 40 30) (end 10 30) (layer "Edge.Cuts"))
  (gr_line (start 10 30) (end 10 10) (layer "Edge.Cuts"))
  (footprint "Test:FP" (layer "F.Cu") (at 15 20 0)
    (property "Reference" "U1")
    (pad "1" smd rect (at 0 0 90) (size 4.0 1.0) (layers "F.Cu") (net 1 "NET_A"))
  )
  (footprint "Test:FP" (layer "F.Cu") (at 35 20 0)
    (property "Reference" "U2")
    (pad "1" smd rect (at 0 0 0) (size 1.0 1.0) (layers "F.Cu") (net 1 "NET_A"))
  )
  (footprint "Test:FinePitch" (layer "F.Cu") (at 25 15 0)
    (property "Reference" "U3")
    (pad "1" smd rect (at 0 0 0) (size 0.3 0.3) (layers "F.Cu") (net 2 "NET_B"))
    (pad "2" smd rect (at 0.1 0 0) (size 0.3 0.3) (layers "F.Cu") (net 1 "NET_A"))
  )
)
""",
        encoding="utf-8",
    )
    r_line = route_pcb(pcb_lines)
    # NET_A connects U1.1 and U2.1 inside the 10..40 x 10..30 outline; U3.2 shares a cell with U3.1 (NET_B)
    # so the router must refuse to short U3.2 onto U3.1 instead of reporting a bogus short as routed.
    assert "NET_A" in r_line.unrouted_nets

