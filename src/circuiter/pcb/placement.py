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
    """Estimate half-width and half-height (mm) around the component's pads."""
    if comp.pads:
        hx = max(abs(p.x_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in comp.pads) + 0.8
        hy = max(abs(p.y_mm) + max(p.width_mm, p.height_mm) / 2.0 for p in comp.pads) + 0.8
        return max(hx, 2.0), max(hy, 2.0)

    n = len(comp.pins)
    fp = comp.footprint.upper()
    if n == 2:
        return 2.0, 1.4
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
    clearance_mm: float = 1.5,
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
    clearance_mm: float = 1.5,
) -> tuple[float, float]:
    """Spiral outward from (target_x, target_y) until a collision-free slot inside the board is found."""
    tx, ty = _clamp_to_board(target_x, target_y, hx, hy, board_w, board_h)
    if not any(_boxes_overlap(tx, ty, hx, hy, px, py, phx, phy, clearance_mm) for px, py, phx, phy in placed):
        return tx, ty

    step = 2.0
    for ring in range(1, 35):
        radius = ring * step
        for angle_deg in range(0, 360, 30):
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
    for clr, grid_step in ((clearance_mm, 1.5), (0.5, 1.0), (0.1, 1.0)):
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


def auto_place_board(
    ir: CircuitIR,
    *,
    force: bool = False,
    clearance_mm: float = 1.2,
) -> CircuitIR:
    """Return a copy of `ir` with rule-based, collision-free (x_mm, y_mm) placements.

    Components that already have explicit `x_mm`/`y_mm` are preserved unless `force=True`.
    """
    out = ir.model_copy(deep=True)
    bw = out.board.width_mm
    bh = out.board.height_mm
    cx_mid = BOARD_ORIGIN_X_MM + bw / 2.0
    cy_mid = BOARD_ORIGIN_Y_MM + bh / 2.0

    placed_boxes: list[tuple[float, float, float, float]] = []
    placed_coords: dict[str, tuple[float, float]] = {}

    # Reserve corner/mechanical mounting hole keepouts before placing components
    for mh in out.board.mounting_holes:
        mh_r = mh.pad_mm / 2.0 + 0.5
        placed_boxes.append((BOARD_ORIGIN_X_MM + mh.x_mm, BOARD_ORIGIN_Y_MM + mh.y_mm, mh_r, mh_r))

    # Preserve pre-placed components when force=False
    remaining: list[ComponentSpec] = []
    for comp in out.components:
        if not force and comp.x_mm is not None and comp.y_mm is not None:
            hx, hy = _component_half_extents(comp)
            placed_boxes.append((comp.x_mm, comp.y_mm, hx, hy))
            placed_coords[comp.ref] = (comp.x_mm, comp.y_mm)
        else:
            remaining.append(comp)

    def _priority(comp: ComponentSpec) -> int:
        hint = (comp.placement_hint or "").lower()
        cat = comp.category.lower()
        if "bottom_edge" in hint or cat == "connector":
            return 0
        if "top_edge" in hint or "antenna" in hint or cat == "mcu":
            return 1
        if cat == "regulator":
            return 2
        if "away_from_regulator" in hint or cat == "sensor":
            return 3
        if hint.startswith("near:"):
            return 4
        return 5

    remaining.sort(key=lambda c: (_priority(c), c.ref))

    regulator_pos: Optional[tuple[float, float]] = None

    for comp in remaining:
        hx, hy = _component_half_extents(comp)
        hint = (comp.placement_hint or "").lower()
        cat = comp.category.lower()

        if "bottom_edge" in hint or cat == "connector":
            tx, ty = cx_mid, BOARD_ORIGIN_Y_MM + bh - hy - 2.5
        elif "top_edge" in hint or "antenna" in hint or cat == "mcu":
            tx, ty = cx_mid, BOARD_ORIGIN_Y_MM + hy + 3.0
        elif cat == "regulator":
            # Place near bottom-left close to power input connector
            tx, ty = BOARD_ORIGIN_X_MM + bw * 0.25, BOARD_ORIGIN_Y_MM + bh * 0.65
        elif "away_from_regulator" in hint or cat == "sensor":
            # Place on the opposite side of the board from the regulator
            if regulator_pos is not None and regulator_pos[0] < cx_mid:
                tx = BOARD_ORIGIN_X_MM + bw * 0.78
            else:
                tx = BOARD_ORIGIN_X_MM + bw * 0.22
            ty = BOARD_ORIGIN_Y_MM + bh * 0.45
        elif hint.startswith("near:"):
            target_ref = (comp.placement_hint or "").split(":", 1)[1].strip()
            if target_ref in placed_coords:
                rx, ry = placed_coords[target_ref]
                tx, ty = rx + hx + 3.0, ry
            else:
                tx, ty = cx_mid, cy_mid
        else:
            tx, ty = cx_mid, cy_mid

        px, py = _find_free_slot(tx, ty, hx, hy, placed_boxes, bw, bh, clearance_mm=clearance_mm)
        comp.x_mm = px
        comp.y_mm = py
        placed_boxes.append((px, py, hx, hy))
        placed_coords[comp.ref] = (px, py)
        if cat == "regulator":
            regulator_pos = (px, py)

    return out
