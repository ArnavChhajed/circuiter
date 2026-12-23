"""Small, strict Python Builder API for LLMs and engineers.

Inspired by the SchGen paper (Microsoft Research & UCSD, 2026):
Instead of asking an LLM to write raw KiCad S-expressions or guess coordinates,
the LLM calls ~6 high-level Python functions:
  1. add_component(...)
  2. connect(net_name, *endpoints)
  3. add_power_rail(...)
  4. add_decoupling(...)
  5. explain(...)
  6. build()

Every call enforces:
- Pinout verification (refuses to wire unverified pins by default)
- Week-1 low-voltage DC safety limits (<= 24V, no mains / safety-critical boards)
- Clean, plain-English explanations attached directly to the design
"""

from __future__ import annotations

from typing import Iterable, Optional

from circuiter.ir.schema import (
    BLOCKED_SAFETY_TAGS,
    MAX_SAFE_VOLTAGE_V,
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


class UnverifiedPinError(ValueError):
    """Raised when code tries to wire a pin whose pinout is not verified."""


class SafetyViolationError(ValueError):
    """Raised when a design violates Week-1 electrical safety guardrails."""


class CircuitBuilder:
    """High-level deterministic circuit builder producing a validated CircuitIR."""

    def __init__(
        self,
        project_name: str,
        summary_simple: str = "",
        width_mm: float = 50.0,
        height_mm: float = 40.0,
        layers: int = 2,
        fab_profile: str = "JLCPCB_2L_STD",
        safety_tags: Optional[list[str]] = None,
        allow_unverified_pins: bool = False,
    ) -> None:
        tags = list(safety_tags or [])
        blocked = sorted(set(tags) & BLOCKED_SAFETY_TAGS)
        if blocked:
            raise SafetyViolationError(
                f"Cannot create board with blocked safety tag(s): {', '.join(blocked)}. "
                "Week-1 scope excludes mains AC, >24V DC, bare Li-ion BMS, medical, and automotive safety."
            )

        self.project_name = project_name
        self.summary_simple = summary_simple
        self.safety_tags = tags
        self.allow_unverified_pins = allow_unverified_pins
        self.board = BoardSpec(
            width_mm=width_mm,
            height_mm=height_mm,
            layers=layers,
            fab_profile=fab_profile,
        )
        self._components: dict[str, ComponentSpec] = {}
        self._nets: dict[str, NetSpec] = {}
        self._power_rails: list[PowerRailSpec] = []
        self._decisions: list[DesignDecision] = []
        self._warnings: list[str] = []
        self._auto_cap_index = 1

    @classmethod
    def from_ir(cls, ir: CircuitIR, *, allow_unverified_pins: bool = False) -> "CircuitBuilder":
        """Reconstruct a mutable CircuitBuilder from an existing CircuitIR for incremental edits."""
        copy = ir.model_copy(deep=True)
        b = cls(
            project_name=copy.project_name,
            summary_simple=copy.summary_simple,
            width_mm=copy.board.width_mm,
            height_mm=copy.board.height_mm,
            layers=copy.board.layers,
            fab_profile=copy.board.fab_profile,
            safety_tags=copy.safety_tags,
            allow_unverified_pins=allow_unverified_pins,
        )
        for comp in copy.components:
            b._components[comp.ref] = comp
        for net in copy.nets:
            b._nets[net.name] = net
        b._power_rails = list(copy.power_rails)
        b._decisions = list(copy.decisions)
        b._warnings = list(copy.warnings)
        return b

    def remove_component(self, ref: str) -> None:
        """Remove a component and detach all of its endpoints from nets."""
        if ref not in self._components:
            raise KeyError(f"Component '{ref}' does not exist.")
        del self._components[ref]
        empty_nets: list[str] = []
        for net_name, net in self._nets.items():
            net.endpoints = [ep for ep in net.endpoints if ep.ref != ref]
            if not net.endpoints:
                empty_nets.append(net_name)
        for net_name in empty_nets:
            del self._nets[net_name]

    def add_component(
        self,
        ref: str,
        name: str,
        value: str,
        footprint: str,
        pins: list[PinSpec | tuple[str, str] | tuple[str, str, str]],
        *,
        category: str = "misc",
        role_simple: str = "",
        sourcing: Optional[PartSourcing] = None,
        placement_hint: Optional[str] = None,
        x_mm: Optional[float] = None,
        y_mm: Optional[float] = None,
        rotation_deg: float = 0.0,
    ) -> ComponentSpec:
        """Add a component with explicit pin definitions.

        Each item in `pins` can be a `PinSpec` or a shorthand tuple:
          - (number, name) -> verified passive pin
          - (number, name, electrical_type) -> verified pin with explicit KiCad type
        """
        if ref in self._components:
            raise ValueError(f"Component '{ref}' already exists.")

        normalized_pins: list[PinSpec] = []
        for item in pins:
            if isinstance(item, PinSpec):
                normalized_pins.append(item)
            elif len(item) == 2:
                normalized_pins.append(
                    PinSpec(number=str(item[0]), name=str(item[1]), electrical_type=PinElectricalType.PASSIVE)
                )
            elif len(item) == 3:
                normalized_pins.append(
                    PinSpec(
                        number=str(item[0]),
                        name=str(item[1]),
                        electrical_type=PinElectricalType(item[2]),
                    )
                )
            else:
                raise ValueError(f"Invalid pin specification for '{ref}': {item!r}")

        comp = ComponentSpec(
            ref=ref,
            name=name,
            value=value,
            category=category,
            footprint=footprint,
            pins=normalized_pins,
            sourcing=sourcing or PartSourcing(),
            role_simple=role_simple,
            placement_hint=placement_hint,
            x_mm=x_mm,
            y_mm=y_mm,
            rotation_deg=rotation_deg,
        )
        self._components[ref] = comp
        return comp

    def add_verified_part(
        self,
        ref: str,
        part_key: str,
        *,
        value: Optional[str] = None,
        lcsc_override: Optional[str] = None,
        role_simple: Optional[str] = None,
        placement_hint: Optional[str] = None,
        live_sourcing: bool = False,
        fetch_footprint: bool = False,
    ) -> ComponentSpec:
        """Add a datasheet-verified component from the verified library (optionally with live JLCPCB/EasyEDA data)."""
        from circuiter.parts.verified_library import resolve_verified_part

        if ref in self._components:
            raise ValueError(f"Component '{ref}' already exists.")
        comp = resolve_verified_part(
            ref=ref,
            part_key=part_key,
            value=value,
            lcsc_override=lcsc_override,
            role_simple=role_simple,
            placement_hint=placement_hint,
            live_sourcing=live_sourcing,
            fetch_footprint=fetch_footprint,
        )
        self._components[ref] = comp
        return comp

    def connect(
        self,
        net_name: str,
        *endpoints: tuple[str, str],
        is_power: bool = False,
        voltage_v: Optional[float] = None,
        description_simple: str = "",
    ) -> NetSpec:
        """Connect one or more (ref, pin_number_or_name) endpoints to a named net."""
        if voltage_v is not None and voltage_v > MAX_SAFE_VOLTAGE_V:
            raise SafetyViolationError(
                f"Net '{net_name}' voltage {voltage_v}V exceeds {MAX_SAFE_VOLTAGE_V}V safety limit."
            )

        net = self._nets.get(net_name)
        if net is None:
            net = NetSpec(
                name=net_name,
                endpoints=[],
                is_power=is_power,
                voltage_v=voltage_v,
                description_simple=description_simple,
            )
            self._nets[net_name] = net
        else:
            if is_power:
                net.is_power = True
            if voltage_v is not None:
                net.voltage_v = voltage_v
            if description_simple and not net.description_simple:
                net.description_simple = description_simple

        existing = {(ep.ref, ep.pin) for ep in net.endpoints}
        for ref, pin_key in endpoints:
            if ref not in self._components:
                raise ValueError(f"Cannot connect unknown component '{ref}' to net '{net_name}'.")
            pin = self._components[ref].get_pin(str(pin_key))
            if pin is None:
                valid = [f"{p.number}({p.name})" for p in self._components[ref].pins]
                raise ValueError(
                    f"Component '{ref}' has no pin '{pin_key}'. Valid pins: {', '.join(valid)}"
                )
            if not pin.verified:
                if not self.allow_unverified_pins:
                    raise UnverifiedPinError(
                        f"Refusing to guess unverified pin {ref}.{pin.number} ({pin.name}). "
                        "Verify against the datasheet first."
                    )
                self._warnings.append(
                    f"Unverified pin wired: {ref}.{pin.number} ({pin.name}) on net '{net_name}'."
                )

            canonical = (ref, pin.number)
            for other_name, other_net in self._nets.items():
                if other_name != net_name and any(
                    (ep.ref, ep.pin) == canonical for ep in other_net.endpoints
                ):
                    raise ValueError(
                        f"Pin {ref}.{pin.number} ({pin.name}) is already connected to net '{other_name}' "
                        f"and cannot also connect to net '{net_name}'."
                    )
            if canonical not in existing:
                net.endpoints.append(NetEndpoint(ref=ref, pin=pin.number))
                existing.add(canonical)

        return net

    def add_power_rail(
        self,
        net_name: str,
        voltage_v: float,
        max_current_ma: float,
        source_ref: str,
        *,
        description_simple: str = "",
        endpoints: Iterable[tuple[str, str]] = (),
    ) -> PowerRailSpec:
        """Declare a power rail, enforce voltage safety, and optionally wire endpoints."""
        if voltage_v > MAX_SAFE_VOLTAGE_V:
            raise SafetyViolationError(
                f"Power rail '{net_name}' ({voltage_v}V) exceeds {MAX_SAFE_VOLTAGE_V}V safety limit."
            )
        if source_ref not in self._components:
            raise ValueError(f"Power rail source component '{source_ref}' does not exist.")

        rail = PowerRailSpec(
            net_name=net_name,
            voltage_v=voltage_v,
            max_current_ma=max_current_ma,
            source_ref=source_ref,
            description_simple=description_simple,
        )
        self._power_rails.append(rail)
        self.connect(
            net_name,
            *tuple(endpoints),
            is_power=True,
            voltage_v=voltage_v,
            description_simple=description_simple,
        )
        return rail

    def add_decoupling(
        self,
        ic_ref: str,
        power_net: str,
        gnd_net: str = "GND",
        *,
        value: str = "100nF",
        footprint: str = "C_0603",
        ref: Optional[str] = None,
        lcsc_part: Optional[str] = "C14663",
        unit_price_usd: float = 0.004,
    ) -> ComponentSpec:
        """Add a decoupling capacitor next to an IC and wire it between power and ground."""
        if ic_ref not in self._components:
            raise ValueError(f"Cannot add decoupling cap for unknown IC '{ic_ref}'.")

        cap_ref = ref
        if cap_ref is None:
            while f"C{self._auto_cap_index}" in self._components:
                self._auto_cap_index += 1
            cap_ref = f"C{self._auto_cap_index}"
            self._auto_cap_index += 1

        cap = self.add_component(
            ref=cap_ref,
            name="Decoupling_Cap",
            value=value,
            footprint=footprint,
            category="passive",
            pins=[
                PinSpec(number="1", name="1", electrical_type=PinElectricalType.PASSIVE),
                PinSpec(number="2", name="2", electrical_type=PinElectricalType.PASSIVE),
            ],
            sourcing=PartSourcing(
                lcsc_part=lcsc_part,
                jlcpcb_basic=True,
                unit_price_usd=unit_price_usd,
            ),
            role_simple=f"Smooths sudden current spikes right next to {ic_ref}'s {power_net} power pin.",
            placement_hint=f"near:{ic_ref}",
        )
        self.connect(power_net, (cap_ref, "1"), is_power=True)
        self.connect(gnd_net, (cap_ref, "2"), is_power=True)
        return cap

    def explain(
        self,
        topic: str,
        choice: str,
        why_simple: str,
        *,
        tradeoffs: str = "",
        datasheet_ref: Optional[str] = None,
    ) -> DesignDecision:
        """Record a plain-English engineering decision for the user."""
        decision = DesignDecision(
            topic=topic,
            choice=choice,
            why_simple=why_simple,
            tradeoffs=tradeoffs,
            datasheet_ref=datasheet_ref,
        )
        self._decisions.append(decision)
        return decision

    def build(self) -> CircuitIR:
        """Validate the complete circuit and emit a compact CircuitIR."""
        for net in self._nets.values():
            if len(net.endpoints) < 2:
                self._warnings.append(
                    f"Net '{net.name}' only has {len(net.endpoints)} connected pin(s)."
                )

        return CircuitIR(
            project_name=self.project_name,
            summary_simple=self.summary_simple,
            safety_tags=self.safety_tags,
            board=self.board,
            power_rails=self._power_rails,
            components=list(self._components.values()),
            nets=list(self._nets.values()),
            decisions=self._decisions,
            warnings=self._warnings,
        )
