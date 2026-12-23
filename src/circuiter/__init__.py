"""Circuiter: AI-native PCB design engine with deterministic KiCad generation."""

from circuiter.builder.api import CircuitBuilder, SafetyViolationError, UnverifiedPinError
from circuiter.ir.diff import CircuitDiff, diff_circuits
from circuiter.ir.schema import (
    BoardSpec,
    CircuitIR,
    ComponentSpec,
    DesignDecision,
    NetEndpoint,
    NetSpec,
    PartSourcing,
    PinElectricalType,
    PinSpec,
    PowerRailSpec,
)

__all__ = [
    "BoardSpec",
    "CircuitBuilder",
    "CircuitDiff",
    "CircuitIR",
    "ComponentSpec",
    "DesignDecision",
    "NetEndpoint",
    "NetSpec",
    "PartSourcing",
    "PinElectricalType",
    "PinSpec",
    "PowerRailSpec",
    "SafetyViolationError",
    "UnverifiedPinError",
    "diff_circuits",
]
