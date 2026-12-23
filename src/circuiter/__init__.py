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

__all__ = [
    "BoardSpec",
    "CircuitAgent",
    "CircuitBuilder",
    "CircuitDiff",
    "CircuitIR",
    "ComponentSpec",
    "DesignDecision",
    "EasyEDAFootprint",
    "JLCPartCandidate",
    "JLCSearchClient",
    "NetEndpoint",
    "NetSpec",
    "PadSpec",
    "PartSourcing",
    "PinElectricalType",
    "PinSpec",
    "PowerRailSpec",
    "SafetyViolationError",
    "UnverifiedPinError",
    "diff_circuits",
    "list_verified_parts",
    "resolve_verified_part",
]
