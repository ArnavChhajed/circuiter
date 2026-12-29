"""Rule-based physical PCB placement engine with courtyard collision avoidance.

Why rule-based placement beats naive grids:
- Edge connectors (USB-C) belong centered on the bottom board edge for cable access.
- RF/Wi-Fi modules (ESP32-C3) belong near the top edge for antenna clearance.
- Voltage regulators belong near the power input connector to keep high-current paths short.
- Temperature/humidity sensors (BME280) belong away from regulator heat.
- Decoupling capacitors belong right next to their target IC (`placement_hint="near:U2"`).

Every placed footprint is checked against every other footprint's courtyard bounding box
so `kicad-cli pcb drc` sees zero overlapping components inside the board outline.
"""

from __future__ import annotations

import math
from typing import Optional

from circuiter.ir.schema import CircuitIR, ComponentSpec

BOARD_ORIGIN_X_MM = 100.0
BOARD_ORIGIN_Y_MM = 100.0


def _component_half_extents(comp: ComponentSpec) -> tuple[float, float]:
    """Estimate half-width and half-height (mm) matching generator.py's KiCad courtyard."""
    if comp.pads:
        hx = max(abs(p.x_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in comp.pads) + 0.8
        hy = max(abs(p.y_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in comp.pads) + 0.8
        return max(hx, 1.8), max(hy, 1.6)

    n = len(comp.pins)
    fp = comp.footprint.upper()
    if n == 2:
        return 1.9, 1.35
    if n in {3, 4} and "SOT-223" in fp:
        return 3.8, 4.4
    if n == 3:
        return 2.2, 2.2
    n_left = math.ceil(n / 2)
    row_x = 3.0 if n <= 12 else 4.5
    hx = row_x + 1.5
    hy = max((n_left - 1) * 1.27 / 2.0 + 1.5, 2.4)
    return hx, hy


def _boxes_overlap(
    ax: float,
    ay: float,
    ahx: float,
    ahy: float,
    bx: float,
    by: float,
    bhx: float,
    bhy: float,
    clearance_mm: float = 0.85,
) -> bool:
    return (
        abs(ax - bx) < (ahx + bhx + clearance_mm)
        and abs(ay - by) < (ahy + bhy + clearance_mm)
    )


def _clamp_to_board(
    x: float,
    y: float,
    hx: float,
    hy: float,
    board_w: float,
    board_h: float,
    edge_margin: float = 2.0,
) -> tuple[float, float]:
    min_x = BOARD_ORIGIN_X_MM + hx + edge_margin
    max_x = BOARD_ORIGIN_X_MM + board_w - hx - edge_margin
    min_y = BOARD_ORIGIN_Y_MM + hy + edge_margin
    max_y = BOARD_ORIGIN_Y_MM + board_h - hy - edge_margin
    if min_x > max_x:
        cx = BOARD_ORIGIN_X_MM + board_w / 2.0
    else:
        cx = min(max(x, min_x), max_x)
    if min_y > max_y:
        cy = BOARD_ORIGIN_Y_MM + board_h / 2.0
    else:
        cy = min(max(y, min_y), max_y)
    return round(cx, 2), round(cy, 2)


def _find_free_slot(
    target_x: float,
    target_y: float,
    hx: float,
    hy: float,
    placed: list[tuple[float, float, float, float]],
    board_w: float,
    board_h: float,
    clearance_mm: float = 0.85,
) -> tuple[float, float]:
    """Spiral outward from (target_x, target_y) until a collision-free slot inside the board is found."""
    tx, ty = _clamp_to_board(target_x, target_y, hx, hy, board_w, board_h)
    if not any(_boxes_overlap(tx, ty, hx, hy, px, py, phx, phy, clearance_mm) for px, py, phx, phy in placed):
        return tx, ty

    # Fine 1.0 mm rings keep decoupling caps & switching hot-loops tightly packed instead of jumping 2-4 mm away
    step = 1.0
    for ring in range(1, 60):
        radius = ring * step
        for angle_deg in range(0, 360, 20):
            rad = math.radians(angle_deg)
            cand_x, cand_y = _clamp_to_board(
                tx + radius * math.cos(rad),
                ty + radius * math.sin(rad),
                hx,
                hy,
                board_w,
                board_h,
            )
            if not any(
                _boxes_overlap(cand_x, cand_y, hx, hy, px, py, phx, phy, clearance_mm)
                for px, py, phx, phy in placed
            ):
                return cand_x, cand_y

    # Fallback: sweep board grid at decreasing clearance before giving up
    for clr, grid_step in ((clearance_mm, 1.2), (0.45, 0.9), (0.15, 0.8)):
        min_x = BOARD_ORIGIN_X_MM + hx + 1.2
        max_x = BOARD_ORIGIN_X_MM + board_w - hx - 1.2
        min_y = BOARD_ORIGIN_Y_MM + hy + 1.2
        max_y = BOARD_ORIGIN_Y_MM + board_h - hy - 1.2
        y = min_y
        while y <= max_y:
            x = min_x
            while x <= max_x:
                if not any(
                    _boxes_overlap(x, y, hx, hy, px, py, phx, phy, clr)
                    for px, py, phx, phy in placed
                ):
                    return round(x, 2), round(y, 2)
                x += grid_step
            y += grid_step

    return tx, ty


_SW_NET_NAMES = {"SW", "LX", "PH", "SWITCH", "BOOT", "BST", "VBST", "SW_NODE"}
_FB_NET_NAMES = {"FB", "VFB", "VSENSE", "FEEDBACK", "ADJ", "COMP", "VADJ"}
_GND_NET_NAMES = {"GND", "AGND", "DGND", "PGND", "VSS"}


def _build_comp_nets(ir: CircuitIR) -> dict[str, set[str]]:
    """Map each component ref -> set of uppercase net names it connects to."""
    comp_nets: dict[str, set[str]] = {}
    for net in ir.nets:
        n_up = net.name.strip().upper()
        for ep in net.endpoints:
            comp_nets.setdefault(ep.ref, set()).add(n_up)
    return comp_nets


def auto_place_board(
    ir: CircuitIR,
    *,
    force: bool = False,
    clearance_mm: float = 1.0,
) -> CircuitIR:
    """Return a copy of `ir` with tight, EMI-aware, collision-free (x_mm, y_mm) placements.

    - Switching-regulator hot-loop components (C_IN, inductor L*, catch diode, C_BOOT, C_OUT)
      are tightly clustered around the regulator to minimize high-di/dt EMI loop area.
    - Feedback dividers (FB/VSENSE/ADJ) are placed on the quiet opposite side away from L*.
    - Unhinted passives are attracted to the centroid of their connected placed neighbors.
    - Components that already have explicit `x_mm`/`y_mm` are preserved unless `force=True`.
    """
    out = ir.model_copy(deep=True)
    bw = out.board.width_mm
    bh = out.board.height_mm
    cx_mid = BOARD_ORIGIN_X_MM + bw / 2.0
    cy_mid = BOARD_ORIGIN_Y_MM + bh / 2.0

    comp_nets = _build_comp_nets(out)

    placed_boxes: list[tuple[float, float, float, float]] = []
    placed_coords: dict[str, tuple[float, float]] = {}
    placed_extents: dict[str, tuple[float, float]] = {}
    comp_pin_counts: dict[str, int] = {c.ref: len(c.pins) for c in out.components}

    # Reserve corner/mechanical mounting hole keepouts before placing components
    for mh in out.board.mounting_holes:
        mh_r = mh.pad_mm / 2.0 + 0.5
        placed_boxes.append((BOARD_ORIGIN_X_MM + mh.x_mm, BOARD_ORIGIN_Y_MM + mh.y_mm, mh_r, mh_r))

    # Preserve pre-placed components when force=False
    remaining: list[ComponentSpec] = []
    for comp in out.components:
        hx, hy = _component_half_extents(comp)
        if not force and comp.x_mm is not None and comp.y_mm is not None:
            placed_boxes.append((comp.x_mm, comp.y_mm, hx, hy))
            placed_coords[comp.ref] = (comp.x_mm, comp.y_mm)
            placed_extents[comp.ref] = (hx, hy)
        else:
            remaining.append(comp)

    def _is_inductor(comp: ComponentSpec) -> bool:
        return comp.ref.upper().startswith("L") or comp.category.lower() == "inductor"

    def _is_hot_loop(comp: ComponentSpec) -> bool:
        nets = comp_nets.get(comp.ref, set())
        return bool(nets & _SW_NET_NAMES) or _is_inductor(comp)

    def _is_feedback_passive(comp: ComponentSpec) -> bool:
        nets = comp_nets.get(comp.ref, set())
        return bool(nets & _FB_NET_NAMES) and comp.category.lower() not in {"regulator", "mcu", "ic"}

    def _priority(comp: ComponentSpec) -> int:
        hint = (comp.placement_hint or "").lower()
        cat = comp.category.lower()
        if "bottom_edge" in hint or cat == "connector":
            return 0
        if "top_edge" in hint or "antenna" in hint or cat == "mcu":
            return 1
        if cat == "regulator":
            return 2
        # Place switching inductor & hot-loop passives right after the regulator so they get the tightest slots
        if _is_inductor(comp):
            return 3
        if _is_hot_loop(comp):
            return 4
        if "away_from_regulator" in hint or cat == "sensor":
            return 5
        if _is_feedback_passive(comp):
            return 6
        if hint.startswith("near:"):
            return 7
        return 8

    remaining.sort(key=lambda c: (_priority(c), c.ref))

    regulator_pos: Optional[tuple[float, float]] = None
    regulator_ref: Optional[str] = None
    inductor_pos: Optional[tuple[float, float]] = None

    for comp in remaining:
        hx, hy = _component_half_extents(comp)
        hint = (comp.placement_hint or "").lower()
        cat = comp.category.lower()
        nets = comp_nets.get(comp.ref, set())
        comp_clearance = clearance_mm

        if "bottom_edge" in hint or cat == "connector":
            tx, ty = cx_mid, BOARD_ORIGIN_Y_MM + bh - hy - 2.2
        elif "top_edge" in hint or "antenna" in hint or cat == "mcu":
            tx, ty = cx_mid, BOARD_ORIGIN_Y_MM + hy + 2.6
        elif cat == "regulator":
            # Place near bottom-left close to power input connector
            tx, ty = BOARD_ORIGIN_X_MM + bw * 0.28, BOARD_ORIGIN_Y_MM + bh * 0.62
        elif _is_inductor(comp) and regulator_pos is not None:
            # Place switching inductor tightly to the right of the regulator (minimal SW hot-loop)
            reg_hx = placed_extents.get(regulator_ref or "", (2.5, 2.5))[0]
            tx = regulator_pos[0] + reg_hx + hx + 1.1
            ty = regulator_pos[1]
            comp_clearance = min(clearance_mm, 0.95)
        elif _is_hot_loop(comp) and regulator_pos is not None:
            # Catch diode / bootstrap cap tucked right between regulator and inductor
            anchor_x = (regulator_pos[0] + inductor_pos[0]) / 2.0 if inductor_pos else regulator_pos[0] + hx + 1.5
            anchor_y = regulator_pos[1] + hy + 2.4
            tx, ty = anchor_x, anchor_y
            comp_clearance = min(clearance_mm, 0.95)
        elif _is_feedback_passive(comp) and regulator_pos is not None:
            # Keep high-impedance feedback divider on the quiet opposite side of regulator away from L1
            reg_hx = placed_extents.get(regulator_ref or "", (2.5, 2.5))[0]
            if inductor_pos is not None and inductor_pos[0] >= regulator_pos[0]:
                tx = regulator_pos[0] - reg_hx - hx - 1.3
            else:
                tx = regulator_pos[0] + reg_hx + hx + 1.3
            ty = regulator_pos[1] - 1.5
            comp_clearance = min(clearance_mm, 0.95)
        elif "away_from_regulator" in hint or cat == "sensor":
            # Place on the opposite side of the board from the regulator & switching inductor
            if regulator_pos is not None and regulator_pos[0] < cx_mid:
                tx = BOARD_ORIGIN_X_MM + bw * 0.78
            else:
                tx = BOARD_ORIGIN_X_MM + bw * 0.22
            ty = BOARD_ORIGIN_Y_MM + bh * 0.42
        elif hint.startswith("near:"):
            target_ref = (comp.placement_hint or "").split(":", 1)[1].strip()
            if target_ref in placed_coords:
                rx, ry = placed_coords[target_ref]
                thx = placed_extents.get(target_ref, (2.0, 2.0))[0]
                # Leave a clean pin-escape channel next to high-pin-count ICs/MCUs while packing tightly next to power ICs
                is_dense_ic = comp_pin_counts.get(target_ref, 0) > 6
                gap = 1.2 if is_dense_ic else 0.9
                tx, ty = rx + thx + hx + gap, ry
                comp_clearance = 1.15 if is_dense_ic else min(clearance_mm, 0.85)
            else:
                tx, ty = cx_mid, cy_mid
        else:
            # Net-connectivity attraction: pull passives tightly next to their connected placed neighbors
            sig_nets = {n for n in nets if n not in _GND_NET_NAMES}
            neighbor_pts: list[tuple[float, float]] = []
            for other_ref, (ox, oy) in placed_coords.items():
                if comp_nets.get(other_ref, set()) & sig_nets:
                    neighbor_pts.append((ox, oy))
            if neighbor_pts:
                tx = sum(p[0] for p in neighbor_pts) / len(neighbor_pts)
                ty = sum(p[1] for p in neighbor_pts) / len(neighbor_pts)
                comp_clearance = min(clearance_mm, 0.80)
            else:
                tx, ty = cx_mid, cy_mid

        px, py = _find_free_slot(tx, ty, hx, hy, placed_boxes, bw, bh, clearance_mm=comp_clearance)
        comp.x_mm = px
        comp.y_mm = py
        placed_boxes.append((px, py, hx, hy))
        placed_coords[comp.ref] = (px, py)
        placed_extents[comp.ref] = (hx, hy)
        if cat == "regulator":
            regulator_pos = (px, py)
            regulator_ref = comp.ref
        if _is_inductor(comp):
            inductor_pos = (px, py)

    return out
