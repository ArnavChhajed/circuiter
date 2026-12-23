"""Circuiter: AI-native PCB design engine with deterministic KiCad generation."""

from circuiter.agent import CircuitAgent, create_provider, explain_circuit_markdown
from circuiter.builder.api import CircuitBuilder, SafetyViolationError, UnverifiedPinError
from circuiter.ir.diff import CircuitDiff, diff_circuits
from circuiter.ir.schema import (
    BoardSpec,
    CircuitIR,
    ComponentSpec,
    DesignDecision,
    NetEndpoint,
    NetSpec,
    PadSpec,
    PartSourcing,
    PinElectricalType,
    PinSpec,
    PowerRailSpec,
)
from circuiter.parts import (
    EasyEDAFootprint,
    JLCPartCandidate,
    JLCSearchClient,
    list_verified_parts,
    resolve_verified_part,
)
from circuiter.pcb import (
    FabPackage,
    RouteResult,
    auto_place_board,
    export_jlcpcb_bom,
    export_jlcpcb_cpl,
    export_jlcpcb_fab_package,
    route_pcb,
    route_with_freerouting,
)

__all__ = [
    "BoardSpec",
    "CircuitAgent",
    "CircuitBuilder",
    "CircuitDiff",
    "CircuitIR",
    "ComponentSpec",
    "DesignDecision",
    "EasyEDAFootprint",
    "FabPackage",
    "JLCPartCandidate",
    "JLCSearchClient",
    "NetEndpoint",
    "NetSpec",
    "PadSpec",
    "PartSourcing",
    "PinElectricalType",
    "PinSpec",
    "PowerRailSpec",
    "RouteResult",
    "SafetyViolationError",
    "UnverifiedPinError",
    "auto_place_board",
    "diff_circuits",
    "export_jlcpcb_bom",
    "export_jlcpcb_cpl",
    "export_jlcpcb_fab_package",
    "list_verified_parts",
    "resolve_verified_part",
    "route_pcb",
    "route_with_freerouting",
]
