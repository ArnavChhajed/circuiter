"""Circuiter: AI-native PCB design engine with deterministic KiCad generation."""

from circuiter.agent import CircuitAgent, create_provider, explain_circuit_markdown
from circuiter.builder.api import CircuitBuilder, SafetyViolationError, UnverifiedPinError
from circuiter.checks import CheckFinding, DatasheetCheckReport, run_datasheet_checks
from circuiter.data import (
    BENCHMARK_TASKS,
    BenchmarkReport,
    TraceLogger,
    VerifiedTraceRecord,
    export_sft_jsonl,
    run_benchmark,
)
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
    "BENCHMARK_TASKS",
    "BenchmarkReport",
    "BoardSpec",
    "CheckFinding",
    "CircuitAgent",
    "CircuitBuilder",
    "CircuitDiff",
    "CircuitIR",
    "ComponentSpec",
    "DatasheetCheckReport",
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
    "TraceLogger",
    "UnverifiedPinError",
    "VerifiedTraceRecord",
    "auto_place_board",
    "diff_circuits",
    "export_jlcpcb_bom",
    "export_jlcpcb_cpl",
    "export_jlcpcb_fab_package",
    "export_sft_jsonl",
    "list_verified_parts",
    "resolve_verified_part",
    "route_pcb",
    "route_with_freerouting",
    "run_benchmark",
    "run_datasheet_checks",
]
