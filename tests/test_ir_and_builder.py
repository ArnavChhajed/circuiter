"""Unit tests for CircuitIR, CircuitBuilder guardrails, and Hardware Diff."""

from __future__ import annotations

import pytest

from circuiter import (
    CircuitBuilder,
    PartSourcing,
    PinElectricalType,
    PinSpec,
    SafetyViolationError,
    UnverifiedPinError,
    diff_circuits,
)


def test_builder_refuses_unverified_pin_by_default() -> None:
    b = CircuitBuilder(project_name="unverified_test")
    b.add_component(
        ref="U1",
        name="MysteryIC",
        value="Mystery",
        footprint="SOIC-8",
        pins=[
            PinSpec(number="1", name="VCC", electrical_type=PinElectricalType.POWER_IN, verified=False),
            PinSpec(number="2", name="GND", electrical_type=PinElectricalType.POWER_IN, verified=True),
        ],
    )
    b.add_component(ref="R1", name="Res", value="10k", footprint="R_0603", pins=[("1", "1"), ("2", "2")])

    with pytest.raises(UnverifiedPinError, match="Refusing to guess unverified pin"):
        b.connect("3V3", ("U1", "VCC"), ("R1", "1"))


def test_builder_enforces_24v_safety_limit() -> None:
    b = CircuitBuilder(project_name="hv_test")
    b.add_component(ref="J1", name="PowerIn", value="48V", footprint="Header_2P", pins=[("1", "VIN"), ("2", "GND")])

    with pytest.raises(SafetyViolationError, match="exceeds 24.0V safety limit"):
        b.add_power_rail("48V_BUS", voltage_v=48.0, max_current_ma=500.0, source_ref="J1")


def test_builder_blocks_mains_safety_tag() -> None:
    with pytest.raises(SafetyViolationError, match="mains"):
        CircuitBuilder(project_name="mains_relay", safety_tags=["mains"])


def test_hardware_diff_detects_component_net_cost_and_risk() -> None:
    b1 = CircuitBuilder(project_name="board_v1")
    b1.add_component(
        ref="U1",
        name="AMS1117-3.3",
        value="3.3V LDO",
        footprint="SOT-223-3",
        category="regulator",
        pins=[("1", "GND"), ("2", "VOUT"), ("3", "VIN")],
        sourcing=PartSourcing(lcsc_part="C6186", unit_price_usd=0.06),
    )
    b1.add_component(ref="J1", name="USB", value="5V", footprint="Header_2P", pins=[("1", "VBUS"), ("2", "GND")])
    b1.add_power_rail("5V", 5.0, 500.0, "J1", endpoints=[("J1", "VBUS"), ("U1", "VIN")])
    b1.connect("GND", ("J1", "GND"), ("U1", "GND"), is_power=True)
    ir1 = b1.build()

    b2 = CircuitBuilder(project_name="board_v2")
    b2.add_component(
        ref="U1",
        name="TPS62130",
        value="3.3V Buck",
        footprint="QFN-16",
        category="regulator",
        pins=[("1", "GND"), ("2", "VOUT"), ("3", "VIN")],
        sourcing=PartSourcing(lcsc_part="C131495", unit_price_usd=1.20),
    )
    b2.add_component(ref="J1", name="USB", value="5V", footprint="Header_2P", pins=[("1", "VBUS"), ("2", "GND")])
    b2.add_component(
        ref="L1",
        name="Inductor",
        value="2.2uH",
        footprint="L_0805",
        category="passive",
        pins=[("1", "1"), ("2", "2")],
        sourcing=PartSourcing(lcsc_part="C167220", unit_price_usd=0.08),
    )
    b2.add_power_rail("5V", 5.0, 500.0, "J1", endpoints=[("J1", "VBUS"), ("U1", "VIN")])
    b2.connect("SW", ("U1", "VOUT"), ("L1", "1"))
    b2.connect("GND", ("J1", "GND"), ("U1", "GND"), ("L1", "2"), is_power=True)
    ir2 = b2.build()

    diff = diff_circuits(ir1, ir2)
    assert diff.bom_cost_delta_usd == pytest.approx(1.22, abs=1e-4)
    assert any(c.ref == "U1" and c.change_type == "modified" for c in diff.component_changes)
    assert any(c.ref == "L1" and c.change_type == "added" for c in diff.component_changes)
    assert any(n.net_name == "SW" and n.change_type == "added" for n in diff.net_changes)
    assert any("Footprint changed on U1" in flag for flag in diff.risk_flags)
    md = diff.to_markdown()
    assert "TPS62130" in md and "Risk Flags" in md


def test_ir_canonicalizes_named_pins_and_rejects_multi_net_conflict() -> None:
    from circuiter import CircuitIR, ComponentSpec, NetEndpoint, NetSpec

    comp = ComponentSpec(
        ref="U1",
        name="Sensor",
        value="BME280",
        footprint="LGA-8",
        pins=[
            PinSpec(number="8", name="VDD", electrical_type=PinElectricalType.POWER_IN),
            PinSpec(number="1", name="GND", electrical_type=PinElectricalType.POWER_IN),
        ],
    )
    res = ComponentSpec(
        ref="R1",
        name="Pullup",
        value="10k",
        footprint="R_0603",
        pins=[PinSpec(number="1", name="1"), PinSpec(number="2", name="2")],
    )
    ir = CircuitIR(
        project_name="named_pin_test",
        components=[comp, res],
        nets=[
            NetSpec(
                name="3V3",
                endpoints=[NetEndpoint(ref="U1", pin="VDD"), NetEndpoint(ref="R1", pin="1")],
            )
        ],
    )
    # Named pin "VDD" is canonicalized to physical pin number "8"
    assert ir.nets[0].endpoints[0].pin == "8"

    # Physical pin number must take precedence over an earlier pin whose name matches that number
    ambig = ComponentSpec(
        ref="U2",
        name="Ambig",
        value="Test",
        footprint="SOIC-8",
        pins=[
            PinSpec(number="1", name="2"),
            PinSpec(number="2", name="OUT"),
        ],
    )
    assert ambig.get_pin("2") is not None and ambig.get_pin("2").number == "2"

    # Two nets claiming the same pin must fail validation
    with pytest.raises(ValueError, match="already connected to net '3V3'"):
        CircuitIR(
            project_name="conflict_test",
            components=[comp, res],
            nets=[
                NetSpec(name="3V3", endpoints=[NetEndpoint(ref="U1", pin="VDD"), NetEndpoint(ref="R1", pin="1")]),
                NetSpec(name="5V", endpoints=[NetEndpoint(ref="U1", pin="8"), NetEndpoint(ref="R1", pin="2")]),
            ],
        )


def test_generate_rejects_path_traversal_project_name(tmp_path) -> None:
    from circuiter.kicad import generate_kicad_project

    b = CircuitBuilder(project_name="../../escape")
    b.add_component(ref="R1", name="Res", value="1k", footprint="R_0603", pins=[("1", "1"), ("2", "2")])
    ir = b.build()

    with pytest.raises(ValueError, match="Invalid project_name"):
        generate_kicad_project(ir, tmp_path / "out")

