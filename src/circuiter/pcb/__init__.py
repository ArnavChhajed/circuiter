"""Day 4: Rule-based PCB placement, 2-layer A* / Freerouting autorouter, and JLCPCB fab export."""

from circuiter.pcb.fab_export import FabPackage, export_jlcpcb_bom, export_jlcpcb_cpl, export_jlcpcb_fab_package
from circuiter.pcb.placement import BOARD_ORIGIN_X_MM, BOARD_ORIGIN_Y_MM, auto_place_board
from circuiter.pcb.router import (
    RouteResult,
    find_freerouting,
    is_power_net_name,
    route_pcb,
    route_with_freerouting,
)

__all__ = [
    "BOARD_ORIGIN_X_MM",
    "BOARD_ORIGIN_Y_MM",
    "FabPackage",
    "RouteResult",
    "auto_place_board",
    "export_jlcpcb_bom",
    "export_jlcpcb_cpl",
    "export_jlcpcb_fab_package",
    "find_freerouting",
    "is_power_net_name",
    "route_pcb",
    "route_with_freerouting",
]
