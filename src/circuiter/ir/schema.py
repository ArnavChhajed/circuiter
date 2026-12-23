"""Compact JSON Circuit Intermediate Representation (CircuitIR).

Why this exists:
Raw KiCad (.kicad_sch / .kicad_pcb) files contain thousands of lines of low-level
S-expressions, coordinates, UUIDs, and graphics. LLMs are bad at writing those
directly. CircuitIR is a clean, strict JSON schema representing the electrical
intent, verified component metadata, JLCPCB sourcing info, and plain-English
design explanations. Deterministic Python code turns CircuitIR into valid KiCad
8 files and parses existing KiCad projects back into CircuitIR.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_SAFE_VOLTAGE_V = 24.0
BLOCKED_SAFETY_TAGS = frozenset(
    {"mains", "ac_mains", "high_voltage", "medical", "automotive_safety", "bare_liion_bms"}
)


class PinElectricalType(str, Enum):
    """KiCad-compatible pin electrical types for ERC checking."""

    INPUT = "input"
    OUTPUT = "output"
    BIDIRECTIONAL = "bidirectional"
    PASSIVE = "passive"
    POWER_IN = "power_in"
    POWER_OUT = "power_out"
    OPEN_COLLECTOR = "open_collector"
    NO_CONNECT = "no_connect"


class PinSpec(BaseModel):
    """A single pin on a component, with verification metadata."""

    number: str = Field(..., min_length=1, description="Physical pin/pad number (e.g. '1', 'A1').")
    name: str = Field(..., min_length=1, description="Electrical pin name (e.g. 'VDD', 'GPIO4').")
    electrical_type: PinElectricalType = Field(
        default=PinElectricalType.PASSIVE,
        description="KiCad electrical type used by ERC.",
    )
    verified: bool = Field(
        default=True,
        description="Whether this pinout was verified against a datasheet or trusted library.",
    )
    datasheet_ref: Optional[str] = Field(
        default=None,
        description="Datasheet citation for this pinout (e.g. 'ESP32-C3-WROOM-02 Datasheet v1.4, Table 2').",
    )


class PartSourcing(BaseModel):
    """JLCPCB/LCSC component sourcing metadata (populated by Day 2 part engine)."""

    lcsc_part: Optional[str] = Field(default=None, description="LCSC part number, e.g. 'C2934560'.")
    mpn: Optional[str] = Field(default=None, description="Manufacturer part number.")
    manufacturer: Optional[str] = Field(default=None)
    jlcpcb_basic: Optional[bool] = Field(
        default=None,
        description="True if JLCPCB Basic part (no $3 extended feeder fee).",
    )
    stock: Optional[int] = Field(default=None, ge=0)
    unit_price_usd: Optional[float] = Field(default=None, ge=0.0)
    datasheet_url: Optional[str] = Field(default=None)


class PadSpec(BaseModel):
    """Exact physical PCB pad geometry in mm (e.g. fetched from EasyEDA/LCSC)."""

    pin_number: str = Field(default="", description="Pad number (empty for non-plated mounting holes).")
    x_mm: float
    y_mm: float
    width_mm: float = Field(..., gt=0.0)
    height_mm: float = Field(..., gt=0.0)
    rotation_deg: float = Field(default=0.0)
    pad_type: str = Field(default="smd", description="'smd', 'thru_hole', or 'np_thru_hole'")
    shape: str = Field(default="roundrect", description="'rect', 'roundrect', 'oval', or 'circle'")
    drill_mm: Optional[float] = Field(default=None, gt=0.0)
    drill_oval_mm: Optional[float] = Field(
        default=None,
        gt=0.0,
        description="Secondary drill dimension in mm for slotted/oval drills.",
    )
    layer: str = Field(default="F.Cu", description="'F.Cu', 'B.Cu', or '*.Cu'")


class ComponentSpec(BaseModel):
    """A component instance in the circuit."""

    ref: str = Field(..., min_length=1, description="Reference designator, e.g. 'U1', 'R1', 'C1'.")
    name: str = Field(..., min_length=1, description="Human/part name, e.g. 'ESP32-C3-WROOM-02'.")
    value: str = Field(..., min_length=1, description="Display value, e.g. '100nF', '10k', '3.3V LDO'.")
    category: str = Field(
        default="misc",
        description="Functional category: mcu, regulator, sensor, connector, passive, led, button, ic.",
    )
    footprint: str = Field(
        ...,
        min_length=1,
        description="Footprint identifier, e.g. 'C_0603', 'R_0603', 'SOT-223-3', 'QFN-16'.",
    )
    pins: list[PinSpec] = Field(..., min_length=1)
    pads: list[PadSpec] = Field(
        default_factory=list,
        description="Optional exact PCB pad geometry (populated from EasyEDA/LCSC on Day 2+).",
    )
    sourcing: PartSourcing = Field(default_factory=PartSourcing)
    role_simple: str = Field(
        default="",
        description="Plain-English explanation of what this part does on the board.",
    )
    placement_hint: Optional[str] = Field(
        default=None,
        description="Optional placement hint, e.g. 'top_edge_antenna_keepout', 'near:U1', 'bottom_edge'.",
    )
    x_mm: Optional[float] = Field(default=None, description="Optional PCB X coordinate in mm.")
    y_mm: Optional[float] = Field(default=None, description="Optional PCB Y coordinate in mm.")
    rotation_deg: float = Field(default=0.0, description="PCB rotation in degrees.")

    @model_validator(mode="after")
    def _validate_unique_pin_numbers(self) -> ComponentSpec:
        seen_numbers: set[str] = set()
        for pin in self.pins:
            if pin.number in seen_numbers:
                raise ValueError(f"Duplicate pin number '{pin.number}' on component '{self.ref}'.")
            seen_numbers.add(pin.number)
        return self

    def get_pin(self, pin_key: str) -> Optional[PinSpec]:
        """Look up a pin by exact pin number first, then fall back to pin name."""
        for pin in self.pins:
            if pin.number == pin_key:
                return pin
        for pin in self.pins:
            if pin.name == pin_key:
                return pin
        return None


class NetEndpoint(BaseModel):
    """A single pin connection on a net."""

    ref: str = Field(..., min_length=1)
    pin: str = Field(..., min_length=1, description="Pin number (canonical) or pin name.")


class NetSpec(BaseModel):
    """An electrical net connecting two or more component pins."""

    name: str = Field(..., min_length=1)
    endpoints: list[NetEndpoint] = Field(default_factory=list)
    is_power: bool = Field(default=False)
    voltage_v: Optional[float] = Field(default=None)
    description_simple: str = Field(
        default="",
        description="Plain-English description of what signal or power this net carries.",
    )


class PowerRailSpec(BaseModel):
    """Structured power rail metadata for safety and engineering checks."""

    net_name: str = Field(..., min_length=1)
    voltage_v: float = Field(..., ge=0.0)
    max_current_ma: float = Field(..., gt=0.0)
    source_ref: str = Field(..., min_length=1, description="Component driving this rail, e.g. 'U1' or 'J1'.")
    description_simple: str = Field(default="")

    @field_validator("voltage_v")
    @classmethod
    def _check_safe_voltage(cls, value: float) -> float:
        if value > MAX_SAFE_VOLTAGE_V:
            raise ValueError(
                f"Rail voltage {value}V exceeds Week-1 low-voltage DC safety limit ({MAX_SAFE_VOLTAGE_V}V)."
            )
        return value


class CopperPourSpec(BaseModel):
    """A copper pour zone (e.g. GND or 3V3 plane) on a specific copper layer."""

    net_name: str = Field(..., min_length=1)
    layer: str = Field(default="B.Cu", description="Copper layer: F.Cu, B.Cu, In1.Cu, or In2.Cu.")
    clearance_mm: float = Field(default=0.30, ge=0.15, le=2.0)
    thermal_gap_mm: float = Field(default=0.30, ge=0.15, le=2.0)
    thermal_bridge_mm: float = Field(default=0.40, ge=0.20, le=2.0)
    edge_inset_mm: float = Field(default=0.50, ge=0.25, le=5.0)
    priority: int = Field(default=0, ge=0, le=10)

    @field_validator("layer")
    @classmethod
    def _validate_layer(cls, value: str) -> str:
        allowed = {"F.Cu", "B.Cu", "In1.Cu", "In2.Cu"}
        if value not in allowed:
            raise ValueError(f"Unsupported copper pour layer {value!r}; expected one of {sorted(allowed)}.")
        return value


class MountingHoleSpec(BaseModel):
    """Mechanical mounting hole placed on the PCB (relative to board origin in mm)."""

    x_mm: float = Field(..., ge=0.0)
    y_mm: float = Field(..., ge=0.0)
    drill_mm: float = Field(default=3.2, ge=1.0, le=8.0, description="Hole drill diameter (3.2mm for M3).")
    pad_mm: float = Field(default=5.6, ge=1.5, le=12.0, description="Keepout/annular diameter in mm.")
    plated: bool = Field(default=False, description="False = NPTH (isolated); True = plated through-hole.")


class SilkscreenLabelSpec(BaseModel):
    """Board-level silkscreen text label (relative to board origin in mm)."""

    text: str = Field(..., min_length=1, max_length=120)
    x_mm: float = Field(..., ge=0.0)
    y_mm: float = Field(..., ge=0.0)
    layer: str = Field(default="F.SilkS", description="F.SilkS or B.SilkS.")
    size_mm: float = Field(default=1.2, ge=0.6, le=5.0)

    @field_validator("layer")
    @classmethod
    def _validate_silk_layer(cls, value: str) -> str:
        if value not in {"F.SilkS", "B.SilkS"}:
            raise ValueError(f"Silkscreen layer must be 'F.SilkS' or 'B.SilkS', got {value!r}.")
        return value


class BoardSpec(BaseModel):
    """Physical PCB dimensions and fab constraints."""

    width_mm: float = Field(default=50.0, gt=5.0, le=300.0)
    height_mm: float = Field(default=40.0, gt=5.0, le=300.0)
    layers: int = Field(default=2, ge=2, le=4)
    thickness_mm: float = Field(default=1.6, gt=0.4, le=3.2)
    min_trace_mm: float = Field(default=0.15, ge=0.09)
    min_clearance_mm: float = Field(default=0.15, ge=0.09)
    signal_trace_width_mm: float = Field(default=0.25, ge=0.12, le=2.0)
    power_trace_width_mm: float = Field(default=0.40, ge=0.20, le=3.0)
    fab_profile: str = Field(default="JLCPCB_2L_STD")
    copper_pours: list[CopperPourSpec] = Field(default_factory=list)
    mounting_holes: list[MountingHoleSpec] = Field(default_factory=list)
    silkscreen_labels: list[SilkscreenLabelSpec] = Field(default_factory=list)

    @field_validator("layers")
    @classmethod
    def _validate_layers(cls, value: int) -> int:
        if value not in {2, 4}:
            raise ValueError(f"Supported PCB layer counts are 2 or 4, got {value}.")
        return value


class DesignDecision(BaseModel):
    """A plain-English explanation of an engineering choice made for the user."""

    topic: str = Field(..., min_length=1, description="Short topic, e.g. '3.3V Regulator'.")
    choice: str = Field(..., min_length=1, description="What was chosen, e.g. 'AMS1117-3.3 LDO'.")
    why_simple: str = Field(
        ...,
        min_length=1,
        description="Simple, jargon-free explanation of why this choice was made.",
    )
    tradeoffs: str = Field(
        default="",
        description="Honest note on trade-offs or limitations.",
    )
    datasheet_ref: Optional[str] = Field(
        default=None,
        description="Optional datasheet citation backing up this decision.",
    )


class CircuitIR(BaseModel):
    """Top-level compact JSON representation of a PCB project."""

    schema_version: str = Field(default="1.0")
    project_name: str = Field(..., min_length=1)
    summary_simple: str = Field(
        default="",
        description="Plain-English summary of what this board does.",
    )
    safety_tags: list[str] = Field(default_factory=list)
    board: BoardSpec = Field(default_factory=BoardSpec)
    power_rails: list[PowerRailSpec] = Field(default_factory=list)
    components: list[ComponentSpec] = Field(default_factory=list)
    nets: list[NetSpec] = Field(default_factory=list)
    decisions: list[DesignDecision] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_circuit_integrity(self) -> CircuitIR:
        # 1. Safety tag guardrail
        bad_tags = sorted(set(self.safety_tags) & BLOCKED_SAFETY_TAGS)
        if bad_tags:
            raise ValueError(
                f"Blocked safety-critical or high-voltage category: {', '.join(bad_tags)}. "
                "Week-1 scope is limited to low-voltage DC (<=24V), non-mains, non-safety-critical boards."
            )

        # 2. Unique component refs
        comp_map: dict[str, ComponentSpec] = {}
        for comp in self.components:
            if comp.ref in comp_map:
                raise ValueError(f"Duplicate component reference '{comp.ref}'.")
            comp_map[comp.ref] = comp

        # 3. Validate net endpoints exist, canonicalize pin names -> numbers,
        #    and reject conflicting multi-net claims on the same pin.
        seen_nets: set[str] = set()
        pin_owners: dict[tuple[str, str], str] = {}
        for net in self.nets:
            if net.name in seen_nets:
                raise ValueError(f"Duplicate net name '{net.name}'.")
            seen_nets.add(net.name)
            if net.voltage_v is not None and net.voltage_v > MAX_SAFE_VOLTAGE_V:
                raise ValueError(
                    f"Net '{net.name}' voltage {net.voltage_v}V exceeds {MAX_SAFE_VOLTAGE_V}V safety limit."
                )
            for ep in net.endpoints:
                if ep.ref not in comp_map:
                    raise ValueError(
                        f"Net '{net.name}' references unknown component '{ep.ref}'."
                    )
                resolved_pin = comp_map[ep.ref].get_pin(ep.pin)
                if resolved_pin is None:
                    raise ValueError(
                        f"Net '{net.name}' references unknown pin '{ep.pin}' on component '{ep.ref}'."
                    )
                ep.pin = resolved_pin.number
                pin_key = (ep.ref, resolved_pin.number)
                prev_net = pin_owners.get(pin_key)
                if prev_net is not None and prev_net != net.name:
                    raise ValueError(
                        f"Pin {ep.ref}.{resolved_pin.number} ({resolved_pin.name}) is already connected "
                        f"to net '{prev_net}' and cannot also connect to net '{net.name}'."
                    )
                pin_owners[pin_key] = net.name

        # 4. Validate power rail source_ref exists
        for rail in self.power_rails:
            if rail.source_ref not in comp_map:
                raise ValueError(
                    f"Power rail '{rail.net_name}' references unknown source component '{rail.source_ref}'."
                )

        return self

    def estimated_bom_cost_usd(self) -> float:
        """Sum known unit prices across all components."""
        return round(
            sum(c.sourcing.unit_price_usd or 0.0 for c in self.components),
            4,
        )

    def component_by_ref(self, ref: str) -> Optional[ComponentSpec]:
        for comp in self.components:
            if comp.ref == ref:
                return comp
        return None
