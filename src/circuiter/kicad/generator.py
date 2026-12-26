"""Deterministic KiCad 8 project generator (.kicad_pro, .kicad_sch, .kicad_pcb).

Turns a validated CircuitIR into real KiCad 8 files that:
- Embed all component symbols inside the schematic's (lib_symbols ...) block
  so `kicad-cli` can run ERC and export netlists without external libraries.
- Place component symbols on the 2.54mm schematic grid with exact pin-aligned
  net labels and no-connect markers.
- Generate a 2-layer KiCad 8 PCB with board outline (Edge.Cuts), net table,
  and non-overlapping SMD footprints so `kicad-cli pcb drc` validates cleanly.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from circuiter.ir.schema import CircuitIR, ComponentSpec, PadSpec, PinElectricalType
from circuiter.kicad.sexpr import quote_str

GRID_MM = 2.54


@dataclass(frozen=True)
class GeneratedProject:
    out_dir: Path
    pro_path: Path
    sch_path: Path
    pcb_path: Path
    ir_path: Path


def _stable_uuid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"circuiter:{seed}"))


def _snap_grid(val_mm: float) -> float:
    return round(round(val_mm / GRID_MM) * GRID_MM, 2)


def _kicad_pin_type(etype: PinElectricalType) -> str:
    # Use KiCad 8 electrical type names directly.
    return etype.value


def _symbol_pin_layout(comp: ComponentSpec) -> tuple[float, float, dict[str, tuple[float, float, int]]]:
    """Compute rectangular symbol body half-width, half-height, and local pin positions.

    Returns (half_w, half_h, {pin_number: (local_x, local_y, angle_deg)}).
    Left-side pins have angle=0 (pointing right into the body).
    Right-side pins have angle=180 (pointing left into the body).
    """
    n_pins = len(comp.pins)
    n_left = math.ceil(n_pins / 2)
    n_right = n_pins - n_left
    rows = max(n_left, n_right, 1)

    half_w = 5.08 if n_pins <= 4 else 10.16
    half_h = _snap_grid(max(2.54, (rows + 1) * GRID_MM / 2.0))
    pin_len = 2.54

    positions: dict[str, tuple[float, float, int]] = {}
    left_pins = comp.pins[:n_left]
    right_pins = comp.pins[n_left:]

    top_y = _snap_grid((rows - 1) * GRID_MM / 2.0)
    for idx, pin in enumerate(left_pins):
        py = round(top_y - idx * GRID_MM, 2)
        px = round(-(half_w + pin_len), 2)
        positions[pin.number] = (px, py, 0)

    for idx, pin in enumerate(right_pins):
        py = round(top_y - idx * GRID_MM, 2)
        px = round(half_w + pin_len, 2)
        positions[pin.number] = (px, py, 180)

    return half_w, half_h, positions


def _render_lib_symbol(comp: ComponentSpec) -> str:
    """Render an embedded KiCad 8 (symbol ...) definition for a component."""
    sym_name = f"{comp.ref}_{comp.name}".replace(" ", "_")
    lib_id = f"circuiter:{sym_name}"
    half_w, half_h, pin_pos = _symbol_pin_layout(comp)
    ref_prefix = "".join(ch for ch in comp.ref if ch.isalpha()) or "U"

    lines = [
        f'    (symbol {quote_str(lib_id)}',
        '      (pin_names (offset 1.016))',
        '      (exclude_from_sim no)',
        '      (in_bom yes)',
        '      (on_board yes)',
        f'      (property "Reference" {quote_str(ref_prefix)} (at 0 {half_h + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'      (property "Value" {quote_str(comp.value)} (at 0 {-(half_h + 2.54):.2f} 0) (effects (font (size 1.27 1.27))))',
        f'      (property "Footprint" {quote_str(comp.footprint)} (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'      (property "Datasheet" {quote_str(comp.sourcing.datasheet_url or "~")} (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'      (symbol {quote_str(sym_name + "_0_1")}',
        f'        (rectangle (start {-half_w:.2f} {half_h:.2f}) (end {half_w:.2f} {-half_h:.2f})',
        '          (stroke (width 0.254) (type default))',
        '          (fill (type background))',
        '        )',
        '      )',
        f'      (symbol {quote_str(sym_name + "_1_1")}',
    ]
    for pin in comp.pins:
        px, py, angle = pin_pos[pin.number]
        ptype = _kicad_pin_type(pin.electrical_type)
        lines.append(
            f'        (pin {ptype} line (at {px:.2f} {py:.2f} {angle}) (length 2.54)'
            f' (name {quote_str(pin.name)} (effects (font (size 1.016 1.016))))'
            f' (number {quote_str(pin.number)} (effects (font (size 1.016 1.016)))))'
        )
    lines.append("      )")
    lines.append("    )")
    return "\n".join(lines)


def _render_pwr_flag_lib_symbol() -> str:
    """Render an embedded KiCad 8 power:PWR_FLAG symbol (non-BOM, non-PCB) for external power rails."""
    return "\n".join(
        [
            '    (symbol "power:PWR_FLAG"',
            '      (power)',
            '      (pin_numbers hide)',
            '      (pin_names (offset 0) hide)',
            '      (exclude_from_sim no)',
            '      (in_bom no)',
            '      (on_board no)',
            '      (property "Reference" "#FLG" (at 0 1.905 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '      (property "Value" "PWR_FLAG" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
            '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '      (symbol "PWR_FLAG_0_0"',
            '        (pin power_out line (at 0 0 90) (length 0)',
            '          (name "pwr" (effects (font (size 1.27 1.27))))',
            '          (number "1" (effects (font (size 1.27 1.27))))',
            '        )',
            '      )',
            '    )',
        ]
    )


def _find_undriven_power_nets(ir: CircuitIR) -> list[str]:
    """Return externally fed power nets that have power_in pins but no power_out pin.

    Only emits PWR_FLAG when the net is connected to an external connector/header/power-input
    component (directly, or through 2-pin series protection/filtering elements like a polyfuse
    or Schottky diode) so disconnected internal rails whose regulator connection is missing
    still fail KiCad ERC.
    """
    pin_etypes: dict[tuple[str, str], PinElectricalType] = {}
    external_feed_refs: set[str] = set()
    series_pass_refs: set[str] = set()
    for comp in ir.components:
        if comp.category in ("connector", "power_input") or comp.ref.upper().startswith(("J", "USB", "CN", "P")):
            external_feed_refs.add(comp.ref)
        elif comp.category in ("protection", "diode", "inductor") or (
            len(comp.pins) == 2 and comp.ref.upper().startswith(("F", "D", "L"))
        ):
            series_pass_refs.add(comp.ref)
        for pin in comp.pins:
            pin_etypes[(comp.ref, pin.number)] = pin.electrical_type

    # BFS from external connectors & power_out pins across 2-pin series elements (fuses, diodes, inductors)
    all_net_refs: dict[str, set[str]] = {n.name: {ep.ref for ep in n.endpoints} for n in ir.nets}
    fed_nets: set[str] = set()
    for n in ir.nets:
        if all_net_refs[n.name] & external_feed_refs:
            fed_nets.add(n.name)
        elif any(pin_etypes.get((ep.ref, ep.pin)) == PinElectricalType.POWER_OUT for ep in n.endpoints):
            fed_nets.add(n.name)
    changed = True
    while changed:
        changed = False
        for n in ir.nets:
            if n.name in fed_nets or n.name == "GND":
                continue
            shared_series = all_net_refs[n.name] & series_pass_refs
            if not shared_series:
                continue
            for fed_name in list(fed_nets):
                if fed_name != "GND" and (all_net_refs[fed_name] & shared_series):
                    fed_nets.add(n.name)
                    changed = True
                    break

    undriven: list[str] = []
    for net in ir.nets:
        if not net.is_power:
            continue
        has_power_in = False
        has_power_out = False
        for ep in net.endpoints:
            etype = pin_etypes.get((ep.ref, ep.pin))
            if etype == PinElectricalType.POWER_IN:
                has_power_in = True
            elif etype == PinElectricalType.POWER_OUT:
                has_power_out = True
        if has_power_in and not has_power_out and net.name in fed_nets:
            undriven.append(net.name)
    return undriven


def _generate_schematic(ir: CircuitIR) -> str:
    """Generate a valid KiCad 8 .kicad_sch file from CircuitIR."""
    sheet_uuid = _stable_uuid(f"{ir.project_name}:sheet")
    undriven_power_nets = _find_undriven_power_nets(ir)

    # Build lookup: (ref, pin_number) -> net_name
    pin_to_net: dict[tuple[str, str], str] = {}
    for net in ir.nets:
        for ep in net.endpoints:
            pin_to_net[(ep.ref, ep.pin)] = net.name

    lines = [
        '(kicad_sch',
        '  (version 20231120)',
        '  (generator "circuiter")',
        '  (generator_version "0.1")',
        f'  (uuid "{sheet_uuid}")',
        '  (paper "A3")',
        '  (title_block',
        f'    (title {quote_str(ir.project_name)})',
        f'    (comment 1 {quote_str(ir.summary_simple[:120])})',
        '  )',
        '  (lib_symbols',
    ]

    if undriven_power_nets:
        lines.append(_render_pwr_flag_lib_symbol())
    for comp in ir.components:
        lines.append(_render_lib_symbol(comp))
    lines.append("  )")

    # Place symbols cleanly on a grid across the A3 sheet (420mm x 297mm)
    cols = 4
    col_spacing = 88.9  # 35 * 2.54mm
    row_spacing = 63.5  # 25 * 2.54mm
    origin_x = 50.8
    origin_y = 45.72

    wire_and_label_lines: list[str] = []

    for idx, comp in enumerate(ir.components):
        col = idx % cols
        row = idx // cols
        sx = _snap_grid(origin_x + col * col_spacing)
        sy = _snap_grid(origin_y + row * row_spacing)
        lib_id = f"circuiter:{comp.ref}_{comp.name}".replace(" ", "_")
        half_w, half_h, pin_pos = _symbol_pin_layout(comp)
        sym_uuid = _stable_uuid(f"{ir.project_name}:sym:{comp.ref}")

        lines.extend(
            [
                f'  (symbol (lib_id {quote_str(lib_id)}) (at {sx:.2f} {sy:.2f} 0) (unit 1)',
                '    (exclude_from_sim no)',
                '    (in_bom yes)',
                '    (on_board yes)',
                '    (dnp no)',
                f'    (uuid "{sym_uuid}")',
                f'    (property "Reference" {quote_str(comp.ref)} (at {sx:.2f} {sy - half_h - 2.54:.2f} 0) (effects (font (size 1.27 1.27))))',
                f'    (property "Value" {quote_str(comp.value)} (at {sx:.2f} {sy + half_h + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))',
                f'    (property "Footprint" {quote_str(comp.footprint)} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "Datasheet" {quote_str(comp.sourcing.datasheet_url or "~")} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "LCSC" {quote_str(comp.sourcing.lcsc_part or "")} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "Category" {quote_str(comp.category)} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "PartName" {quote_str(comp.name)} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "Role" {quote_str(comp.role_simple)} (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            ]
        )
        for pin in comp.pins:
            pin_uuid = _stable_uuid(f"{ir.project_name}:pin:{comp.ref}:{pin.number}")
            lines.append(f'    (pin {quote_str(pin.number)} (uuid "{pin_uuid}"))')
        lines.extend(
            [
                '    (instances',
                f'      (project {quote_str(ir.project_name)}',
                f'        (path "/{sheet_uuid}" (reference {quote_str(comp.ref)}) (unit 1))',
                '      )',
                '    )',
                '  )',
            ]
        )

        # Connect each pin to its net via a short horizontal wire stub + label,
        # or place a no_connect marker if unused.
        for pin in comp.pins:
            px, py, angle = pin_pos[pin.number]
            # KiCad transforms symbol local (px, py) -> sheet (sx + px, sy - py)
            sheet_px = round(sx + px, 2)
            sheet_py = round(sy - py, 2)
            net_name = pin_to_net.get((comp.ref, pin.number))

            if net_name:
                stub_dx = -5.08 if angle == 0 else 5.08
                stub_x = round(sheet_px + stub_dx, 2)
                wire_uuid = _stable_uuid(f"{ir.project_name}:wire:{comp.ref}:{pin.number}")
                label_uuid = _stable_uuid(f"{ir.project_name}:label:{comp.ref}:{pin.number}")
                label_angle = 180 if angle == 0 else 0
                wire_and_label_lines.extend(
                    [
                        f'  (wire (pts (xy {sheet_px:.2f} {sheet_py:.2f}) (xy {stub_x:.2f} {sheet_py:.2f}))',
                        '    (stroke (width 0) (type default))',
                        f'    (uuid "{wire_uuid}")',
                        '  )',
                        f'  (label {quote_str(net_name)} (at {stub_x:.2f} {sheet_py:.2f} {label_angle})',
                        '    (fields_autoplaced yes)',
                        '    (effects (font (size 1.016 1.016)) (justify left bottom))',
                        f'    (uuid "{label_uuid}")',
                        '  )',
                    ]
                )
            else:
                nc_uuid = _stable_uuid(f"{ir.project_name}:nc:{comp.ref}:{pin.number}")
                wire_and_label_lines.append(
                    f'  (no_connect (at {sheet_px:.2f} {sheet_py:.2f}) (uuid "{nc_uuid}"))'
                )

    # Emit PWR_FLAG symbols for externally-fed power rails (USB-C VBUS, barrel jack, Qwiic, etc.)
    for flg_idx, net_name in enumerate(undriven_power_nets):
        fx = _snap_grid(25.4 + flg_idx * 25.4)
        fy = _snap_grid(25.4)
        flg_ref = f"#FLG{flg_idx + 1:02d}"
        flg_uuid = _stable_uuid(f"{ir.project_name}:pwrflag:{net_name}")
        pin_uuid = _stable_uuid(f"{ir.project_name}:pwrflag_pin:{net_name}")
        wire_uuid = _stable_uuid(f"{ir.project_name}:pwrflag_wire:{net_name}")
        label_uuid = _stable_uuid(f"{ir.project_name}:pwrflag_lbl:{net_name}")
        lines.extend(
            [
                f'  (symbol (lib_id "power:PWR_FLAG") (at {fx:.2f} {fy:.2f} 0) (unit 1)',
                '    (exclude_from_sim no)',
                '    (in_bom no)',
                '    (on_board no)',
                '    (dnp no)',
                f'    (uuid "{flg_uuid}")',
                f'    (property "Reference" {quote_str(flg_ref)} (at {fx:.2f} {fy - 2.54:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "Value" "PWR_FLAG" (at {fx:.2f} {fy - 3.81:.2f} 0) (effects (font (size 1.27 1.27))))',
                f'    (property "Footprint" "" (at {fx:.2f} {fy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (property "Datasheet" "" (at {fx:.2f} {fy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'    (pin "1" (uuid "{pin_uuid}"))',
                '    (instances',
                f'      (project {quote_str(ir.project_name)}',
                f'        (path "/{sheet_uuid}" (reference {quote_str(flg_ref)}) (unit 1))',
                '      )',
                '    )',
                '  )',
            ]
        )
        wire_and_label_lines.extend(
            [
                f'  (wire (pts (xy {fx:.2f} {fy:.2f}) (xy {fx + 5.08:.2f} {fy:.2f}))',
                '    (stroke (width 0) (type default))',
                f'    (uuid "{wire_uuid}")',
                '  )',
                f'  (label {quote_str(net_name)} (at {fx + 5.08:.2f} {fy:.2f} 0)',
                '    (fields_autoplaced yes)',
                '    (effects (font (size 1.016 1.016)) (justify left bottom))',
                f'    (uuid "{label_uuid}")',
                '  )',
            ]
        )

    lines.extend(wire_and_label_lines)
    lines.extend(
        [
            '  (sheet_instances',
            '    (path "/" (page "1"))',
            '  )',
            ')',
            '',
        ]
    )
    return "\n".join(lines)


def _pad_layout_for_component(comp: ComponentSpec) -> list[tuple[str, float, float, float, float]]:
    """Generate clean, DRC-safe SMD pad coordinates (pin_num, x, y, w, h) in mm.

    Note: Day 2 replaces fallback land patterns with exact EasyEDA/LCSC footprints.
    """
    fp_upper = comp.footprint.upper()
    n = len(comp.pins)
    if n == 2:
        # Standard 0603/0805 two-pad passive layout
        return [
            (comp.pins[0].number, -0.8, 0.0, 0.8, 0.9),
            (comp.pins[1].number, 0.8, 0.0, 0.8, 0.9),
        ]
    if n in {3, 4} and "SOT-223" in fp_upper:
        # Standard SOT-223-3 land pattern: 3 leads along bottom (2.30mm pitch)
        # plus the top thermal tab (pin 4 when declared explicitly, else pin 2).
        tab_pin = comp.pins[3].number if n == 4 else comp.pins[1].number
        return [
            (comp.pins[0].number, -2.30, 3.15, 0.95, 2.00),
            (comp.pins[1].number, 0.00, 3.15, 0.95, 2.00),
            (comp.pins[2].number, 2.30, 3.15, 0.95, 2.00),
            (tab_pin, 0.00, -3.15, 3.80, 2.00),
        ]
    if n == 3:
        # Standard SOT-23 3-pad layout (pins 1 & 2 on bottom, pin 3 centered on top)
        return [
            (comp.pins[0].number, -0.95, 1.1, 0.6, 0.8),
            (comp.pins[1].number, 0.95, 1.1, 0.6, 0.8),
            (comp.pins[2].number, 0.0, -1.1, 0.6, 0.8),
        ]
    # Dual-row SMD IC / connector layout with generous 1.27mm pitch
    n_left = math.ceil(n / 2)
    n_right = n - n_left
    pitch = 1.27
    row_x = 3.0 if n <= 12 else 4.5
    pads: list[tuple[str, float, float, float, float]] = []

    top_left = -((n_left - 1) * pitch) / 2.0
    for idx, pin in enumerate(comp.pins[:n_left]):
        pads.append((pin.number, -row_x, round(top_left + idx * pitch, 3), 1.4, 0.65))

    top_right = -((n_right - 1) * pitch) / 2.0
    for idx, pin in enumerate(comp.pins[n_left:]):
        pads.append((pin.number, row_x, round(top_right + idx * pitch, 3), 1.4, 0.65))

    return pads


def _default_pad_specs_for_component(comp: ComponentSpec) -> list[PadSpec]:
    """Build default PadSpec objects when EasyEDA footprint pads are not present."""
    fp_upper = comp.footprint.upper()
    n = len(comp.pins)
    if "PINHEADER_1X" in fp_upper and n >= 1:
        pitch_match = re.search(r"P(\d+(?:\.\d+)?)MM", fp_upper)
        pitch = float(pitch_match.group(1)) if pitch_match else 2.54
        pad_diam = round(max(0.5, min(1.7, pitch - 0.35)), 3)
        drill_diam = round(max(0.3, min(1.0, pad_diam * 0.6)), 3)
        start_x = -((n - 1) * pitch) / 2.0
        return [
            PadSpec(
                pin_number=pin.number,
                x_mm=round(start_x + idx * pitch, 3),
                y_mm=0.0,
                width_mm=pad_diam,
                height_mm=pad_diam,
                pad_type="thru_hole",
                shape="rect" if idx == 0 else "circle",
                drill_mm=drill_diam,
            )
            for idx, pin in enumerate(comp.pins)
        ]

    return [
        PadSpec(pin_number=pin_num, x_mm=px, y_mm=py, width_mm=pw, height_mm=ph)
        for pin_num, px, py, pw, ph in _pad_layout_for_component(comp)
    ]


def _generate_pcb(ir: CircuitIR) -> str:
    """Generate a valid KiCad 8 .kicad_pcb file from CircuitIR."""
    board_w = ir.board.width_mm
    board_h = ir.board.height_mm
    origin_x = 100.0
    origin_y = 100.0

    # Net table: 0 is always ""
    net_ids: dict[str, int] = {"": 0}
    for idx, net in enumerate(ir.nets, start=1):
        net_ids[net.name] = idx

    pin_to_net: dict[tuple[str, str], str] = {}
    for net in ir.nets:
        for ep in net.endpoints:
            pin_to_net[(ep.ref, ep.pin)] = net.name

    layer_lines = ['    (0 "F.Cu" signal)']
    if ir.board.layers == 4:
        layer_lines.extend(
            [
                '    (1 "In1.Cu" power)',
                '    (2 "In2.Cu" power)',
            ]
        )
    layer_lines.extend(
        [
            '    (31 "B.Cu" signal)',
            '    (36 "B.SilkS" user "B.Silkscreen")',
            '    (37 "F.SilkS" user "F.Silkscreen")',
            '    (38 "B.Mask" user)',
            '    (39 "F.Mask" user)',
            '    (44 "Edge.Cuts" user)',
            '    (46 "B.CrtYd" user "B.Courtyard")',
            '    (47 "F.CrtYd" user "F.Courtyard")',
            '    (48 "B.Fab" user)',
            '    (49 "F.Fab" user)',
        ]
    )

    lines = [
        '(kicad_pcb',
        '  (version 20240108)',
        '  (generator "circuiter")',
        '  (generator_version "0.1")',
        '  (general',
        f'    (thickness {ir.board.thickness_mm:.2f})',
        '    (legacy_teardrops no)',
        '  )',
        '  (paper "A4")',
        '  (layers',
        *layer_lines,
        '  )',
        '  (setup',
        '    (pad_to_mask_clearance 0)',
        '    (allow_soldermask_bridges_in_footprints no)',
        '    (pcbplotparams',
        '      (layerselection 0x00010fc_ffffffff)',
        '      (plot_on_all_layers_selection 0x0000000_00000000)',
        '      (outputformat 1)',
        '      (outputdirectory "gerbers/")',
        '    )',
        '  )',
    ]

    for net_name, net_id in net_ids.items():
        lines.append(f'  (net {net_id} {quote_str(net_name)})')

    # Board outline on Edge.Cuts
    outline_uuid = _stable_uuid(f"{ir.project_name}:outline")
    lines.extend(
        [
            f'  (gr_rect (start {origin_x:.2f} {origin_y:.2f}) (end {origin_x + board_w:.2f} {origin_y + board_h:.2f})',
            '    (stroke (width 0.15) (type default))',
            '    (fill none)',
            '    (layer "Edge.Cuts")',
            f'    (uuid "{outline_uuid}")',
            '  )',
        ]
    )

    # Auto-place components using rule-based placement if any component lacks explicit coordinates
    if any(c.x_mm is None or c.y_mm is None for c in ir.components):
        from circuiter.pcb.placement import auto_place_board

        ir = auto_place_board(ir)

    for idx, comp in enumerate(ir.components):
        cx = comp.x_mm if comp.x_mm is not None else round(origin_x + board_w / 2.0, 2)
        cy = comp.y_mm if comp.y_mm is not None else round(origin_y + board_h / 2.0, 2)
        fp_uuid = _stable_uuid(f"{ir.project_name}:fp:{comp.ref}")
        if comp.pads:
            pad_specs = comp.pads
        else:
            pad_specs = _default_pad_specs_for_component(comp)

        max_x = max(abs(p.x_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in pad_specs) + 0.5
        max_y = max(abs(p.y_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in pad_specs) + 0.5

        lines.extend(
            [
                f'  (footprint {quote_str("circuiter:" + comp.footprint)}',
                '    (layer "F.Cu")',
                f'    (uuid "{fp_uuid}")',
                f'    (at {cx:.2f} {cy:.2f} {comp.rotation_deg:.1f})',
                f'    (property "Reference" {quote_str(comp.ref)} (at 0 {-max_y - 1.2:.2f} 0) (layer "F.SilkS") (uuid "{_stable_uuid(comp.ref + ":ref")}") (effects (font (size 0.8 0.8) (thickness 0.15))))',
                f'    (property "Value" {quote_str(comp.value)} (at 0 {max_y + 1.2:.2f} 0) (layer "F.Fab") (uuid "{_stable_uuid(comp.ref + ":val")}") (effects (font (size 0.8 0.8) (thickness 0.15))))',
                f'    (fp_rect (start {-max_x:.2f} {-max_y:.2f}) (end {max_x:.2f} {max_y:.2f}) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{_stable_uuid(comp.ref + ":crtyd")}"))',
            ]
        )
        for pad_idx, p in enumerate(pad_specs):
            pad_uuid = _stable_uuid(f"{ir.project_name}:pad:{comp.ref}:{p.pin_number}:{pad_idx}")
            at_expr = (
                f"(at {p.x_mm:.3f} {p.y_mm:.3f} {p.rotation_deg:.1f})"
                if p.rotation_deg
                else f"(at {p.x_mm:.3f} {p.y_mm:.3f})"
            )
            if p.pad_type == "np_thru_hole":
                drill_val = p.drill_mm or min(p.width_mm, p.height_mm)
                lines.append(
                    f'    (pad "" np_thru_hole circle {at_expr} '
                    f'(size {drill_val:.3f} {drill_val:.3f}) (drill {drill_val:.3f}) '
                    f'(layers "*.Cu" "*.Mask") (uuid "{pad_uuid}"))'
                )
                continue

            net_name = pin_to_net.get((comp.ref, p.pin_number), "")
            net_id = net_ids.get(net_name, 0)
            if p.pad_type == "thru_hole":
                drill_val = p.drill_mm or min(p.width_mm, p.height_mm) * 0.6
                layers_expr = '(layers "*.Cu" "*.Mask")'
                if p.drill_oval_mm and p.drill_oval_mm > drill_val:
                    if p.width_mm >= p.height_mm:
                        drill_expr = f" (drill oval {p.drill_oval_mm:.3f} {drill_val:.3f})"
                    else:
                        drill_expr = f" (drill oval {drill_val:.3f} {p.drill_oval_mm:.3f})"
                else:
                    drill_expr = f" (drill {drill_val:.3f})"
            elif p.layer == "B.Cu":
                layers_expr = '(layers "B.Cu" "B.Paste" "B.Mask")'
                drill_expr = ""
            else:
                layers_expr = '(layers "F.Cu" "F.Paste" "F.Mask")'
                drill_expr = ""
            rratio_expr = " (roundrect_rratio 0.25)" if p.shape == "roundrect" else ""
            lines.append(
                f'    (pad {quote_str(p.pin_number)} {p.pad_type} {p.shape} {at_expr} '
                f'(size {p.width_mm:.3f} {p.height_mm:.3f}){drill_expr} {layers_expr}{rratio_expr} '
                f'(net {net_id} {quote_str(net_name)}) (uuid "{pad_uuid}"))'
            )
        lines.append("  )")

    # Corner / mechanical mounting holes
    for mh_idx, mh in enumerate(ir.board.mounting_holes, start=1):
        mh_x = origin_x + mh.x_mm
        mh_y = origin_y + mh.y_mm
        mh_ref = f"H{mh_idx}"
        mh_uuid = _stable_uuid(f"{ir.project_name}:mh:{mh_idx}:{mh.x_mm}:{mh.y_mm}")
        pad_uuid = _stable_uuid(f"{ir.project_name}:mh:pad:{mh_idx}")
        pad_type = "thru_hole" if mh.plated else "np_thru_hole"
        pad_size = mh.pad_mm if mh.plated else mh.drill_mm
        crtyd_r = round(mh.pad_mm / 2.0 + 0.25, 2)
        lines.extend(
            [
                f'  (footprint {quote_str(f"MountingHole:MountingHole_{mh.drill_mm:.1f}mm")}',
                '    (layer "F.Cu")',
                f'    (uuid "{mh_uuid}")',
                f'    (at {mh_x:.2f} {mh_y:.2f} 0.0)',
                f'    (property "Reference" {quote_str(mh_ref)} (at 0 {-crtyd_r - 1.0:.2f} 0) (layer "F.SilkS") (hide yes) (uuid "{_stable_uuid(mh_ref + ":ref")}") (effects (font (size 0.8 0.8) (thickness 0.15))))',
                f'    (property "Value" "MountingHole" (at 0 {crtyd_r + 1.0:.2f} 0) (layer "F.Fab") (hide yes) (uuid "{_stable_uuid(mh_ref + ":val")}") (effects (font (size 0.8 0.8) (thickness 0.15))))',
                f'    (fp_circle (center 0 0) (end {crtyd_r:.2f} 0) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{_stable_uuid(mh_ref + ":crtyd")}"))',
                f'    (pad "" {pad_type} circle (at 0 0) (size {pad_size:.3f} {pad_size:.3f}) (drill {mh.drill_mm:.3f}) (layers "*.Cu" "*.Mask") (uuid "{pad_uuid}"))',
                "  )",
            ]
        )

    # Board-level silkscreen text labels
    for lbl_idx, lbl in enumerate(ir.board.silkscreen_labels, start=1):
        lx = origin_x + lbl.x_mm
        ly = origin_y + lbl.y_mm
        lbl_uuid = _stable_uuid(f"{ir.project_name}:silk:{lbl_idx}:{lbl.text}")
        thickness = round(max(0.15, lbl.size_mm * 0.15), 2)
        justify = " (justify mirror)" if lbl.layer == "B.SilkS" else ""
        lines.append(
            f'  (gr_text {quote_str(lbl.text)} (at {lx:.2f} {ly:.2f} 0) (layer {quote_str(lbl.layer)}) '
            f'(uuid "{lbl_uuid}") (effects (font (size {lbl.size_mm:.2f} {lbl.size_mm:.2f}) '
            f'(thickness {thickness:.2f})){justify}))'
        )

    # Copper pour zones (e.g. GND / 3V3 planes)
    for pour_idx, pour in enumerate(ir.board.copper_pours, start=1):
        if pour.net_name not in net_ids:
            continue
        if pour.layer in {"In1.Cu", "In2.Cu"} and ir.board.layers < 4:
            continue
        z_net_id = net_ids[pour.net_name]
        z_uuid = _stable_uuid(f"{ir.project_name}:zone:{pour_idx}:{pour.layer}:{pour.net_name}")
        inset = pour.edge_inset_mm
        x0 = origin_x + inset
        y0 = origin_y + inset
        x1 = origin_x + board_w - inset
        y1 = origin_y + board_h - inset
        if x1 <= x0 or y1 <= y0:
            continue
        lines.extend(
            [
                "  (zone",
                f"    (net {z_net_id})",
                f"    (net_name {quote_str(pour.net_name)})",
                f"    (layer {quote_str(pour.layer)})",
                f'    (uuid "{z_uuid}")',
                '    (hatch edge 0.5)',
                f"    (priority {pour.priority})",
                f"    (connect_pads (clearance {pour.clearance_mm:.2f}))",
                "    (min_thickness 0.25)",
                "    (filled_areas_thickness no)",
                f"    (fill yes (thermal_gap {pour.thermal_gap_mm:.2f}) (thermal_bridge_width {pour.thermal_bridge_mm:.2f}))",
                "    (polygon",
                "      (pts",
                f"        (xy {x0:.2f} {y0:.2f}) (xy {x1:.2f} {y0:.2f}) (xy {x1:.2f} {y1:.2f}) (xy {x0:.2f} {y1:.2f})",
                "      )",
                "    )",
                "  )",
            ]
        )

    lines.append(")")
    lines.append("")
    return "\n".join(lines)


def _generate_project_file(ir: CircuitIR) -> str:
    """Generate a minimal KiCad 8 .kicad_pro JSON file."""
    pro = {
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": ir.board.min_clearance_mm,
                    "min_track_width": ir.board.min_trace_mm,
                }
            }
        },
        "meta": {
            "filename": f"{ir.project_name}.kicad_pro",
            "version": 1,
        },
        "schematic": {
            "meta": {"version": 1},
        },
    }
    return json.dumps(pro, indent=2) + "\n"


def _safe_project_stem(project_name: str) -> str:
    """Validate project_name as a single safe filename stem (no path separators or traversal)."""
    if (
        not project_name
        or project_name in {".", ".."}
        or "/" in project_name
        or "\\" in project_name
        or Path(project_name).name != project_name
    ):
        raise ValueError(
            f"Invalid project_name {project_name!r}: must be a plain filename without path separators."
        )
    return project_name


def generate_kicad_project(ir: CircuitIR, out_dir: str | Path) -> GeneratedProject:
    """Write .kicad_pro, .kicad_sch, .kicad_pcb, and .circuiter.json to `out_dir`."""
    stem = _safe_project_stem(ir.project_name)
    target = Path(out_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)

    pro_path = (target / f"{stem}.kicad_pro").resolve()
    sch_path = (target / f"{stem}.kicad_sch").resolve()
    pcb_path = (target / f"{stem}.kicad_pcb").resolve()
    ir_path = (target / f"{stem}.circuiter.json").resolve()

    for path in (pro_path, sch_path, pcb_path, ir_path):
        if path.parent != target:
            raise ValueError(f"Generated file path {path} escapes output directory {target}.")

    placed_ir = ir
    if any(c.x_mm is None or c.y_mm is None for c in ir.components):
        from circuiter.pcb.placement import auto_place_board

        placed_ir = auto_place_board(ir)

    pro_path.write_text(_generate_project_file(placed_ir), encoding="utf-8")
    sch_path.write_text(_generate_schematic(placed_ir), encoding="utf-8")
    pcb_path.write_text(_generate_pcb(placed_ir), encoding="utf-8")
    ir_path.write_text(placed_ir.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return GeneratedProject(
        out_dir=target,
        pro_path=pro_path,
        sch_path=sch_path,
        pcb_path=pcb_path,
        ir_path=ir_path,
    )
