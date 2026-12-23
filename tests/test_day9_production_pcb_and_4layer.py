"""Day 9 tests: copper pours, net-class trace widths, mounting holes, silkscreen, and 4-layer PCBs."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from circuiter.builder import (
    CircuitBuilder,
    add_bme280_sensor,
    add_esp32_c3_core,
    add_i2c_pullups,
    add_ldo_3v3_stage,
    add_status_led,
    add_usbc_power_input,
)
from circuiter.cli import main as cli_main
from circuiter.kicad import generate_kicad_project, run_drc, run_erc
from circuiter.pcb import export_jlcpcb_fab_package, is_power_net_name, route_pcb, route_with_freerouting
from circuiter.web.server import extract_pcb_geometry


def _build_sensor_board(*, layers: int = 2) -> CircuitBuilder:
    b = CircuitBuilder(
        project_name=f"day9_sensor_{layers}l",
        summary_simple="Day 9 production ESP32-C3 + BME280 board",
        width_mm=60.0,
        height_mm=45.0,
        layers=layers,
    )
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_esp32_c3_core(b)
    add_bme280_sensor(b)
    add_i2c_pullups(b)
    add_status_led(b, color="green")
    b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)
    b.add_silkscreen_label("CIRCUITER REV1", x_mm=30.0, y_mm=3.0, layer="F.SilkS", size_mm=1.2)
    b.add_silkscreen_label("3.3V / USB-C 5V", x_mm=30.0, y_mm=42.0, layer="B.SilkS", size_mm=1.0)
    if layers == 2:
        b.add_copper_pour("GND", "B.Cu")
    else:
        b.set_4layer_stackup(gnd_net="GND", power_net="3V3")
    return b


def test_2layer_pours_mounting_holes_silkscreen_and_netclass_widths_pass_kicad_drc(tmp_path: Path) -> None:
    ir = _build_sensor_board(layers=2).build()
    assert ir.board.layers == 2
    assert ir.board.fab_profile == "JLCPCB_2L_STD"
    assert len(ir.board.mounting_holes) == 4
    assert len(ir.board.copper_pours) == 1
    assert len(ir.board.silkscreen_labels) == 2

    proj = generate_kicad_project(ir, tmp_path / "board_2l")
    erc = run_erc(proj.sch_path)
    assert erc.passed, f"ERC failed: {erc.violations}"

    route_res = route_pcb(proj.pcb_path, track_width_mm=0.25, power_track_width_mm=0.40)
    assert route_res.nets_routed == route_res.nets_total
    assert route_res.power_nets_routed >= 2
    assert route_res.signal_track_width_mm == 0.25
    assert route_res.power_track_width_mm == 0.40

    pcb_text = proj.pcb_path.read_text(encoding="utf-8")
    assert "(zone" in pcb_text
    assert 'MountingHole:MountingHole_3.2mm' in pcb_text
    assert 'CIRCUITER REV1' in pcb_text
    assert "(width 0.400)" in pcb_text
    assert "(width 0.250)" in pcb_text

    drc = run_drc(proj.pcb_path)
    layout_errors = [
        v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"
    ]
    assert not layout_errors, f"2L DRC layout errors: {layout_errors}"

    geom = extract_pcb_geometry(proj.pcb_path, ir)
    assert geom["layers"] == 2
    assert len(geom["copper_pours"]) == 1
    assert len(geom["mounting_holes"]) == 4
    assert len(geom["silkscreen_labels"]) == 2


def test_4layer_stackup_and_inner_copper_gerber_export_pass_real_kicad(tmp_path: Path) -> None:
    ir = _build_sensor_board(layers=4).build()
    assert ir.board.layers == 4
    assert ir.board.fab_profile == "JLCPCB_4L_STD"
    pour_layers = {(p.net_name, p.layer) for p in ir.board.copper_pours}
    assert ("GND", "In1.Cu") in pour_layers
    assert ("3V3", "In2.Cu") in pour_layers

    proj = generate_kicad_project(ir, tmp_path / "board_4l")
    erc = run_erc(proj.sch_path)
    assert erc.passed, f"4L ERC failed: {erc.violations}"

    pcb_text = proj.pcb_path.read_text(encoding="utf-8")
    assert '(1 "In1.Cu" power)' in pcb_text
    assert '(2 "In2.Cu" power)' in pcb_text

    route_res = route_pcb(proj.pcb_path)
    assert route_res.nets_routed == route_res.nets_total

    drc = run_drc(proj.pcb_path)
    layout_errors = [
        v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"
    ]
    assert not layout_errors, f"4L DRC layout errors: {layout_errors}"

    fab = export_jlcpcb_fab_package(ir, proj.pcb_path, tmp_path / "fab_4l")
    assert fab.layers == 4
    assert any("In1_Cu" in name for name in fab.gerber_files), f"Missing In1_Cu Gerber: {fab.gerber_files}"
    assert any("In2_Cu" in name for name in fab.gerber_files), f"Missing In2_Cu Gerber: {fab.gerber_files}"

    with zipfile.ZipFile(fab.gerber_zip, "r") as zf:
        names = zf.namelist()
        in1_name = next(n for n in names if "In1_Cu" in n)
        in2_name = next(n for n in names if "In2_Cu" in n)
        in1_gbr = zf.read(in1_name).decode("utf-8", errors="ignore")
        in2_gbr = zf.read(in2_name).decode("utf-8", errors="ignore")
    assert "G36*" in in1_gbr, "In1.Cu Gerber is missing filled copper plane polygons"
    assert "G36*" in in2_gbr, "In2.Cu Gerber is missing filled copper plane polygons"
    assert any(n.endswith(".drl") for n in names)


def test_day9_validation_from_ir_preservation_and_cli_freerouting_fallback(tmp_path: Path) -> None:
    assert is_power_net_name("GND")
    assert is_power_net_name("3V3")
    assert is_power_net_name("VBUS_5V")
    assert not is_power_net_name("I2C_SDA")
    assert not is_power_net_name("GPIO2")

    # Inner layer pour rejected on 2L board; unsupported layer count rejected
    b2 = CircuitBuilder(project_name="bad_2l", layers=2)
    with pytest.raises(ValueError, match="4-layer"):
        b2.add_copper_pour("GND", "In1.Cu")
    with pytest.raises(ValueError, match="2 or 4"):
        CircuitBuilder(project_name="bad_3l", layers=3)

    # from_ir preserves Day 9 board settings across incremental edits
    ir4 = _build_sensor_board(layers=4).build()
    rebuilt = CircuitBuilder.from_ir(ir4).build()
    assert rebuilt.board.layers == 4
    assert len(rebuilt.board.copper_pours) == 2
    assert len(rebuilt.board.mounting_holes) == 4
    assert len(rebuilt.board.silkscreen_labels) == 2

    # Freerouting fallback + CLI width flags (verify -o does not overwrite source)
    proj = generate_kicad_project(ir4, tmp_path / "cli_board")
    orig_text = proj.pcb_path.read_text(encoding="utf-8")
    out_fr = tmp_path / "cli_fr_routed.kicad_pcb"
    rc_fr = cli_main(
        ["route", str(proj.pcb_path), "-o", str(out_fr), "--freerouting", "--signal-width", "0.25", "--power-width", "0.40"]
    )
    assert rc_fr == 0
    assert out_fr.exists()
    assert proj.pcb_path.read_text(encoding="utf-8") == orig_text

    res = route_with_freerouting(
        proj.pcb_path, out_pcb_path=tmp_path / "fr_out.kicad_pcb", fallback_to_astar=True, track_width_mm=0.25, power_track_width_mm=0.40
    )
    assert res.engine in {"circuiter_astar", "freerouting"}
    assert res.nets_routed == res.nets_total
    assert (tmp_path / "fr_out.kicad_pcb").exists()

    out_pcb = tmp_path / "cli_routed.kicad_pcb"
    rc = cli_main(["route", str(proj.pcb_path), "-o", str(out_pcb), "--signal-width", "0.25", "--power-width", "0.40"])
    assert rc == 0
    assert out_pcb.exists()
