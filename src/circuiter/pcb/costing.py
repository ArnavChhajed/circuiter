"""Day 13: JLCPCB total fabrication & PCBA cost estimator.

Computes transparent, itemized cost estimates for ordering a Circuiter board at
JLCPCB, including:
- Bare PCB fabrication (2-layer vs 4-layer, area scaling, quantity tiers)
- SMT PCBA setup fee + per-solder-joint assembly cost
- Extended-part feeder loading fees ($3.00 per unique Extended LCSC part; $0 for Basic)
- Component BOM cost (using verified unit prices or optional live JLCPCB lookup)
- Actionable cost-reduction tips in plain English
"""

from __future__ import annotations

import math
from typing import Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import CircuitIR

EXTENDED_FEEDER_FEE_USD = 3.00
SMT_SETUP_FEE_USD = 8.00
SMT_PER_JOINT_USD = 0.0017


class CostLineItem(BaseModel):
    """Single BOM group in the JLCPCB cost breakdown."""

    lcsc_part: Optional[str] = None
    value: str
    footprint: str
    refs: list[str] = Field(default_factory=list)
    qty_per_board: int
    total_qty: int
    jlcpcb_basic: Optional[bool] = None
    unit_price_usd: float
    parts_subtotal_usd: float
    feeder_fee_usd: float


class FabCostEstimate(BaseModel):
    """Complete JLCPCB PCB + PCBA cost estimate for a board at a target quantity."""

    project_name: str
    quantity: int
    layers: int
    board_width_mm: float
    board_height_mm: float
    pcb_fab_usd: float
    smt_setup_usd: float
    smt_joints_usd: float
    extended_feeder_fees_usd: float
    parts_total_usd: float
    estimated_total_usd: float
    estimated_per_board_usd: float
    basic_part_types: int
    extended_part_types: int
    unassigned_part_types: int
    line_items: list[CostLineItem] = Field(default_factory=list)
    optimization_tips: list[str] = Field(default_factory=list)


def _estimate_bare_pcb_usd(width_mm: float, height_mm: float, layers: int, quantity: int) -> float:
    """Approximate JLCPCB standard FR-4 bare PCB pricing (USD)."""
    area_m2 = (max(width_mm, 10.0) * max(height_mm, 10.0)) / 1_000_000.0
    small_board = width_mm <= 100.0 and height_mm <= 100.0

    if layers <= 2:
        if small_board and quantity <= 5:
            return 2.00
        if small_board and quantity <= 10:
            return 5.00
        return round(max(5.00, 4.00 + area_m2 * quantity * 38.0), 2)

    # 4-layer stackup
    if small_board and quantity <= 5:
        return 7.00
    if small_board and quantity <= 10:
        return 14.00
    return round(max(14.00, 10.00 + area_m2 * quantity * 85.0), 2)


def _default_unit_price(category: str) -> float:
    """Conservative fallback unit price when a part has no explicit catalog price."""
    cat = (category or "").lower()
    if cat in {"resistor", "capacitor"}:
        return 0.005
    if cat in {"led", "diode"}:
        return 0.015
    if cat in {"switch", "connector", "header"}:
        return 0.18
    if cat in {"regulator", "power"}:
        return 0.25
    if cat in {"sensor"}:
        return 1.80
    if cat in {"mcu"}:
        return 2.40
    return 0.35


def estimate_jlcpcb_cost(
    ir: CircuitIR,
    *,
    quantity: int = 5,
    include_assembly: bool = True,
    live_lookup: bool = False,
) -> FabCostEstimate:
    """Estimate total JLCPCB PCB + PCBA cost for `ir` at `quantity` boards."""
    qty = max(5, int(quantity))
    live_client = None
    if live_lookup:
        try:
            from circuiter.parts.jlcsearch import JLCSearchClient

            live_client = JLCSearchClient()
        except Exception:
            live_client = None

    # Group BOM by (lcsc_part or name, value, footprint)
    groups: dict[tuple[str, str, str], list] = {}
    total_pins_per_board = 0
    for c in ir.components:
        if c.category == "mechanical":
            continue
        key = ((c.sourcing.lcsc_part or c.name), c.value, c.footprint)
        groups.setdefault(key, []).append(c)
        total_pins_per_board += max(2, len(c.pins))

    line_items: list[CostLineItem] = []
    basic_types = 0
    extended_types = 0
    unassigned_types = 0
    feeder_total = 0.0
    parts_total = 0.0

    try:
        for (_, val, fp), comps in sorted(groups.items(), key=lambda kv: kv[1][0].ref):
            sample = comps[0]
            lcsc = sample.sourcing.lcsc_part
            is_basic = sample.sourcing.jlcpcb_basic
            unit_price = sample.sourcing.unit_price_usd

            if live_client is not None and lcsc and (unit_price is None or is_basic is None):
                try:
                    hits = live_client.search_parts(lcsc, limit=1, in_stock_only=False)
                    if hits:
                        if unit_price is None and hits[0].unit_price_usd is not None:
                            unit_price = float(hits[0].unit_price_usd)
                        if is_basic is None:
                            is_basic = bool(hits[0].is_basic)
                except Exception:
                    pass

            if unit_price is None:
                unit_price = _default_unit_price(sample.category)

            qty_per_board = len(comps)
            total_qty = qty_per_board * qty
            parts_sub = round(unit_price * total_qty, 4)

            feeder = 0.0
            if include_assembly:
                if is_basic is True:
                    basic_types += 1
                elif is_basic is False:
                    extended_types += 1
                    feeder = EXTENDED_FEEDER_FEE_USD
                else:
                    unassigned_types += 1
                    if lcsc:
                        feeder = EXTENDED_FEEDER_FEE_USD

            feeder_total += feeder
            parts_total += parts_sub
            line_items.append(
                CostLineItem(
                    lcsc_part=lcsc,
                    value=val,
                    footprint=fp,
                    refs=[c.ref for c in comps],
                    qty_per_board=qty_per_board,
                    total_qty=total_qty,
                    jlcpcb_basic=is_basic,
                    unit_price_usd=round(float(unit_price), 4),
                    parts_subtotal_usd=round(parts_sub, 2),
                    feeder_fee_usd=round(feeder, 2),
                )
            )
    finally:
        if live_client is not None:
            live_client.close()

    pcb_fab = _estimate_bare_pcb_usd(ir.board.width_mm, ir.board.height_mm, ir.board.layers, qty)
    smt_setup = SMT_SETUP_FEE_USD if include_assembly and line_items else 0.0
    smt_joints = round(total_pins_per_board * qty * SMT_PER_JOINT_USD, 2) if include_assembly and line_items else 0.0
    parts_total_rounded = round(parts_total, 2)
    feeder_total_rounded = round(feeder_total, 2)
    grand_total = round(pcb_fab + smt_setup + smt_joints + feeder_total_rounded + parts_total_rounded, 2)
    per_board = round(grand_total / qty, 2) if qty > 0 else 0.0

    tips: list[str] = []
    if extended_types > 0:
        tips.append(
            f"Swap {extended_types} Extended part type(s) to JLCPCB Basic equivalents to save up to "
            f"${extended_types * EXTENDED_FEEDER_FEE_USD:.2f} in feeder setup fees."
        )
    if unassigned_types > 0:
        tips.append(
            f"{unassigned_types} BOM line(s) are missing LCSC Basic/Extended metadata; assign verified LCSC part numbers before ordering PCBA."
        )
    if ir.board.width_mm > 100.0 or ir.board.height_mm > 100.0:
        tips.append("Keeping board dimensions within 100x100 mm qualifies for JLCPCB's lowest prototype PCB tier.")
    if qty == 5 and grand_total > 0:
        tips.append(
            f"Ordering 10 boards amortizes fixed setup + feeder fees (${math.ceil(smt_setup + feeder_total_rounded):.0f}) across twice as many units."
        )
    if not tips:
        tips.append("Great cost profile: compact board footprint and high JLCPCB Basic part coverage.")

    return FabCostEstimate(
        project_name=ir.project_name,
        quantity=qty,
        layers=ir.board.layers,
        board_width_mm=ir.board.width_mm,
        board_height_mm=ir.board.height_mm,
        pcb_fab_usd=pcb_fab,
        smt_setup_usd=smt_setup,
        smt_joints_usd=smt_joints,
        extended_feeder_fees_usd=feeder_total_rounded,
        parts_total_usd=parts_total_rounded,
        estimated_total_usd=grand_total,
        estimated_per_board_usd=per_board,
        basic_part_types=basic_types,
        extended_part_types=extended_types,
        unassigned_part_types=unassigned_types,
        line_items=line_items,
        optimization_tips=tips,
    )
