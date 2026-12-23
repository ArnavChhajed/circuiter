"""Datasheet-backed electrical & functional sanity checker for Circuiter.

Catches real hardware design bugs that still pass KiCad ERC/DRC:
1. ABS_MAX_VOLTAGE     — 5V wired to a 3.3V-max IC (ESP32-C3, BME280, etc.).
2. LDO_DROPOUT_HEAT    — Linear regulator dropout violation or excessive heat dissipation.
3. USB_C_CC_PULLDOWNS  — Missing 5.1k CC1/CC2 pull-downs on USB-C power inputs.
4. I2C_PULLUPS         — Missing pull-up resistors on open-drain I2C SDA/SCL lines.
5. ESP32_EN_PULLUP     — Floating ESP32 EN/CHIP_PU pin with no pull-up resistor.
6. LED_CURRENT_LIMIT   — LED connected directly across power & ground without a resistor.
7. IC_DECOUPLING_CAP   — IC power rail missing a decoupling capacitor to GND.
"""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import CircuitIR, ComponentSpec, NetSpec, PowerRailSpec


class CheckFinding(BaseModel):
    """A single datasheet/electrical sanity finding with a plain-English explanation."""

    rule_id: str
    severity: Literal["error", "warning", "info"]
    title: str
    message_simple: str
    fix_hint: str
    components: list[str] = Field(default_factory=list)
    nets: list[str] = Field(default_factory=list)
    datasheet_ref: Optional[str] = None


class DatasheetCheckReport(BaseModel):
    """Aggregated datasheet/electrical check report for a CircuitIR."""

    passed: bool
    error_count: int
    warning_count: int
    findings: list[CheckFinding] = Field(default_factory=list)

    def to_markdown(self) -> str:
        lines: list[str] = []
        status = "PASSED" if self.passed else f"FAILED ({self.error_count} error(s))"
        lines.append(f"- **Datasheet & Electrical Sanity Checks:** {status}, {self.warning_count} warning(s)")
        for f in self.findings:
            tag = f.severity.upper()
            ref_str = f" _({f.datasheet_ref})_" if f.datasheet_ref else ""
            lines.append(f"  - **[{tag}] {f.rule_id} — {f.title}:** {f.message_simple}{ref_str}")
            lines.append(f"    - _Fix:_ {f.fix_hint}")
        return "\n".join(lines)


def _parse_resistance_ohms(value: str) -> Optional[float]:
    """Parse common resistor strings ('5.1k', '4.7k', '10k', '330', '1M', '4k7') into ohms."""
    s = value.strip().upper().replace("OHM", "").replace("Ω", "").strip()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([RKM]?)(?:\s|$)", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        mult = {"": 1.0, "R": 1.0, "K": 1e3, "M": 1e6}[unit]
        return num * mult
    # European shorthand like 4K7 or 5K1
    m2 = re.match(r"^(\d+)([RKM])(\d+)$", s)
    if m2:
        num = float(f"{m2.group(1)}.{m2.group(3)}")
        mult = {"R": 1.0, "K": 1e3, "M": 1e6}[m2.group(2)]
        return num * mult
    return None


def _is_resistor(comp: ComponentSpec) -> bool:
    name_fp = f"{comp.name} {comp.footprint}".upper()
    return comp.ref.upper().startswith("R") or "RESISTOR" in name_fp or "R_0" in name_fp


def _is_capacitor(comp: ComponentSpec) -> bool:
    name_fp = f"{comp.name} {comp.footprint}".upper()
    return comp.ref.upper().startswith("C") or "CAPACITOR" in name_fp or "DECOUPLING" in name_fp or "C_0" in name_fp


def _is_led(comp: ComponentSpec) -> bool:
    text = f"{comp.name} {comp.value} {comp.footprint}".upper()
    return "LED" in text


def _is_gnd_net(net_name: str) -> bool:
    u = net_name.upper()
    return u in {"GND", "AGND", "DGND", "VSS", "0V"} or u.startswith("GND")


def _infer_rail_voltage(
    net_name: str,
    rails: dict[str, PowerRailSpec],
    nets: Optional[dict[str, NetSpec]] = None,
) -> Optional[float]:
    if net_name in rails:
        return rails[net_name].voltage_v
    if nets and net_name in nets and nets[net_name].voltage_v is not None:
        return nets[net_name].voltage_v
    u = net_name.upper()
    if _is_gnd_net(u):
        return 0.0
    # Match compact decimal notation like 3V3, 1V8, 2V5
    m_compact = re.search(r"(?<![A-Z0-9.])(\d+)V(\d+)(?![A-Z0-9])", u)
    if m_compact:
        return float(f"{m_compact.group(1)}.{m_compact.group(2)}")
    # Match explicit voltage tokens like +2.5V, 3.3V, 5V, 12V, VCC_5V
    m_dec = re.search(r"(?<![0-9.])(\d+(?:\.\d+)?)V(?![A-Z0-9])", u)
    if m_dec:
        return float(m_dec.group(1))
    tokens = set(re.split(r"[^A-Z0-9]+", u))
    if any(t == "VBUS" or (t.startswith("VBUS") and t[4:].isdigit()) for t in tokens):
        return 5.0
    return None


def run_datasheet_checks(ir: CircuitIR) -> DatasheetCheckReport:
    """Run all deterministic datasheet & electrical sanity checks on a `CircuitIR`."""
    findings: list[CheckFinding] = []
    comps_by_ref = {c.ref: c for c in ir.components}
    rails_by_net = {r.net_name: r for r in ir.power_rails}

    # Build lookup: (ref, pin_number) -> net_name, and net_name -> NetSpec
    pin_to_net: dict[tuple[str, str], str] = {}
    nets_by_name: dict[str, NetSpec] = {}
    for net in ir.nets:
        nets_by_name[net.name] = net
        for ep in net.endpoints:
            pin_to_net[(ep.ref, ep.pin)] = net.name

    def _comp_pin_net(comp: ComponentSpec, pin_name_pred) -> Optional[tuple[str, str]]:
        """Return (pin_number, net_name) for the first matching pin on `comp`."""
        for p in comp.pins:
            if pin_name_pred(p.name.upper()):
                net_name = pin_to_net.get((comp.ref, p.number))
                if net_name:
                    return p.number, net_name
        return None

    def _resistors_on_net(net_name: str) -> list[tuple[ComponentSpec, str]]:
        """Return list of (resistor_component, other_end_net_name) touching `net_name`."""
        net = nets_by_name.get(net_name)
        if not net:
            return []
        result: list[tuple[ComponentSpec, str]] = []
        for ep in net.endpoints:
            comp = comps_by_ref.get(ep.ref)
            if not comp or not _is_resistor(comp) or len(comp.pins) != 2:
                continue
            other_pin = next((p.number for p in comp.pins if p.number != ep.pin), None)
            if other_pin:
                other_net = pin_to_net.get((comp.ref, other_pin))
                if other_net:
                    result.append((comp, other_net))
        return result

    # 1. ABS_MAX_VOLTAGE — 3.3V-max chips (ESP32-C3, BME280, etc.) wired to > 3.6V
    max_v_parts = [
        ("ESP32", 3.6, "Espressif ESP32-C3-MINI-1 Datasheet v1.5, Table 9 (Absolute Max VDD = 3.6V)"),
        ("BME280", 3.6, "Bosch BME280 Datasheet, Section 1.1 (Absolute Max VDD/VDDIO = 3.6V)"),
    ]
    for comp in ir.components:
        ident = f"{comp.name} {comp.value} {comp.footprint}".upper()
        for keyword, abs_max_v, ref_doc in max_v_parts:
            if keyword not in ident:
                continue
            for p in comp.pins:
                pname = p.name.upper()
                if any(tok in pname for tok in ("VDD", "3V3", "VCC", "VIN")) and "GND" not in pname:
                    net_name = pin_to_net.get((comp.ref, p.number))
                    if not net_name:
                        continue
                    v = _infer_rail_voltage(net_name, rails_by_net, nets_by_name)
                    if v is not None and v > abs_max_v:
                        findings.append(
                            CheckFinding(
                                rule_id="ABS_MAX_VOLTAGE",
                                severity="error",
                                title=f"{comp.ref} ({comp.value}) exceeds {abs_max_v}V maximum rating",
                                message_simple=(
                                    f"Pin {p.name} of {comp.ref} is connected to `{net_name}` ({v:.2f}V), "
                                    f"which exceeds its {abs_max_v:.1f}V absolute maximum and will destroy the chip."
                                ),
                                fix_hint=f"Connect {comp.ref}.{p.name} to a regulated 3.3V rail instead of `{net_name}`.",
                                components=[comp.ref],
                                nets=[net_name],
                                datasheet_ref=ref_doc,
                            )
                        )

    # 2. LDO_DROPOUT_AND_HEAT — AMS1117-3.3 dropout (1.1V) and linear thermal dissipation
    for comp in ir.components:
        ident = f"{comp.name} {comp.value}".upper()
        if "AMS1117" not in ident:
            continue
        vin_hit = _comp_pin_net(comp, lambda n: "VIN" in n or n == "IN")
        vout_hit = _comp_pin_net(comp, lambda n: "VOUT" in n or n == "OUT")
        if not vin_hit or not vout_hit:
            continue
        vin_net = vin_hit[1]
        vout_net = vout_hit[1]
        vin_v = _infer_rail_voltage(vin_net, rails_by_net, nets_by_name)
        vout_v = _infer_rail_voltage(vout_net, rails_by_net, nets_by_name)
        if vin_v is not None and vout_v is not None:
            dropout_v = 1.1
            if vin_v < vout_v + dropout_v - 1e-6:
                findings.append(
                    CheckFinding(
                        rule_id="LDO_DROPOUT",
                        severity="error",
                        title=f"{comp.ref} (AMS1117) input voltage below dropout",
                        message_simple=(
                            f"{comp.ref} gets {vin_v:.2f}V on `{vin_net}` to make {vout_v:.2f}V on `{vout_net}`, "
                            f"which is less than the 1.1V dropout needed (minimum {vout_v + dropout_v:.2f}V)."
                        ),
                        fix_hint="Supply at least 4.5V on VIN (e.g., 5V USB) or switch to a low-dropout LDO.",
                        components=[comp.ref],
                        nets=[vin_net, vout_net],
                        datasheet_ref="AMS1117 Datasheet, Electrical Characteristics (V_dropout = 1.1V typ / 1.3V max)",
                    )
                )
            else:
                out_rail = rails_by_net.get(vout_net)
                current_a = (out_rail.max_current_ma / 1000.0) if out_rail else 0.3
                heat_w = (vin_v - vout_v) * current_a
                if heat_w > 0.75:
                    findings.append(
                        CheckFinding(
                            rule_id="LDO_THERMAL",
                            severity="warning",
                            title=f"{comp.ref} dissipates {heat_w:.2f}W as heat",
                            message_simple=(
                                f"Stepping {vin_v:.2f}V down to {vout_v:.2f}V at {int(current_a * 1000)}mA "
                                f"turns {heat_w:.2f}W into heat inside {comp.ref}'s SOT-223 package."
                            ),
                            fix_hint="Use a switching buck converter above ~400mA or add generous copper pour around the tab.",
                            components=[comp.ref],
                            nets=[vin_net, vout_net],
                            datasheet_ref="AMS1117 Datasheet, Thermal Resistance (SOT-223 ~90 C/W on small pad)",
                        )
                    )

    # 3. USB_C_CC_PULLDOWNS — CC1 & CC2 need 5.1k resistors to GND for USB-C 5V negotiation
    for comp in ir.components:
        ident = f"{comp.name} {comp.value} {comp.footprint}".upper()
        if "USB" not in ident or "C" not in ident:
            continue
        cc_pins = [p for p in comp.pins if p.name.upper() in {"CC1", "CC2"}]
        if not cc_pins:
            continue
        missing_cc: list[str] = []
        cc_nets_by_pin: dict[str, str] = {}
        for p in cc_pins:
            net_name = pin_to_net.get((comp.ref, p.number))
            if not net_name:
                missing_cc.append(p.name)
                continue
            cc_nets_by_pin[p.name] = net_name
            has_5k1 = False
            for r_comp, other_net in _resistors_on_net(net_name):
                ohms = _parse_resistance_ohms(r_comp.value)
                if _is_gnd_net(other_net) and ohms is not None and 4500.0 <= ohms <= 5800.0:
                    has_5k1 = True
                    break
            if not has_5k1:
                missing_cc.append(p.name)
        if len(cc_nets_by_pin) >= 2 and len(set(cc_nets_by_pin.values())) < len(cc_nets_by_pin):
            shared_nets = sorted(set(cc_nets_by_pin.values()))
            findings.append(
                CheckFinding(
                    rule_id="USB_C_CC_PULLDOWNS",
                    severity="error",
                    title=f"{comp.ref} CC1 and CC2 pins are shorted together",
                    message_simple=(
                        f"USB-C pins {', '.join(sorted(cc_nets_by_pin))} on {comp.ref} share the same net "
                        f"({', '.join(shared_nets)}). Active/e-marked USB-C cables will fail to power the board "
                        f"unless CC1 and CC2 each have their own independent 5.1k resistor to GND."
                    ),
                    fix_hint="Put CC1 and CC2 on separate nets, each with its own dedicated 5.1k resistor to GND.",
                    components=[comp.ref],
                    nets=shared_nets,
                    datasheet_ref="USB Type-C Specification 2.1, Section 4.11 (Independent Rd = 5.1k on CC1 & CC2)",
                )
            )
        if missing_cc:
            findings.append(
                CheckFinding(
                    rule_id="USB_C_CC_PULLDOWNS",
                    severity="error",
                    title=f"{comp.ref} missing 5.1k CC pull-down resistor(s)",
                    message_simple=(
                        f"USB-C pin(s) {', '.join(missing_cc)} on {comp.ref} lack a 5.1k resistor to GND. "
                        f"Modern USB-C chargers will output 0V instead of 5V without both 5.1k CC pull-downs."
                    ),
                    fix_hint="Connect a separate 5.1k resistor from CC1 to GND and from CC2 to GND.",
                    components=[comp.ref],
                    datasheet_ref="USB Type-C Specification 2.1, Section 4.11 (Rd = 5.1k +/- 10%)",
                )
            )

    # 4. I2C_PULLUPS — SDA / SCL nets require pull-up resistors to a positive rail
    i2c_nets: set[str] = set()
    for net in ir.nets:
        tokens = set(re.split(r"[^A-Z0-9]+", net.name.upper()))
        if (
            "SDA" in tokens
            or "SCL" in tokens
            or ("I2C" in tokens and bool(tokens & {"CLK", "DATA", "SDA", "SCL"}))
        ):
            i2c_nets.add(net.name)
    for net_name in sorted(i2c_nets):
        has_pullup = False
        for r_comp, other_net in _resistors_on_net(net_name):
            if other_net in i2c_nets:
                continue
            other_spec = nets_by_name.get(other_net)
            is_supply = (
                other_net in rails_by_net
                or (other_spec is not None and other_spec.is_power)
                or _infer_rail_voltage(other_net, rails_by_net) is not None
            )
            if not is_supply:
                continue
            v = _infer_rail_voltage(other_net, rails_by_net, nets_by_name)
            ohms = _parse_resistance_ohms(r_comp.value)
            if v is not None and v > 0.0 and (ohms is None or 1000.0 <= ohms <= 15000.0):
                has_pullup = True
                break
        if not has_pullup:
            findings.append(
                CheckFinding(
                    rule_id="I2C_PULLUPS",
                    severity="error",
                    title=f"I2C line `{net_name}` missing pull-up resistor",
                    message_simple=(
                        f"I2C bus wire `{net_name}` has no pull-up resistor to a positive supply rail. "
                        f"Because I2C is open-drain, chips can pull the line low but cannot pull it high."
                    ),
                    fix_hint=f"Add a 4.7k pull-up resistor from `{net_name}` to `3V3`.",
                    nets=[net_name],
                    datasheet_ref="NXP UM10204 I2C-bus Specification, Section 7.1 (Pull-up resistor sizing)",
                )
            )

    # 5. ESP32_EN_PULLUP — ESP32 EN pin must be pulled up to 3V3
    for comp in ir.components:
        if "ESP32" not in f"{comp.name} {comp.value}".upper():
            continue
        en_hit = _comp_pin_net(comp, lambda n: n in {"EN", "CHIP_PU"})
        if not en_hit:
            findings.append(
                CheckFinding(
                    rule_id="ESP32_EN_PULLUP",
                    severity="error",
                    title=f"{comp.ref} EN pin is unconnected",
                    message_simple=(
                        f"{comp.ref}'s EN (enable) pin is not wired to anything, so the microcontroller will not boot."
                    ),
                    fix_hint=f"Add a 10k pull-up resistor from {comp.ref}.EN to `3V3`.",
                    components=[comp.ref],
                    datasheet_ref="Espressif ESP32-C3-MINI-1 Datasheet v1.5, Section 2.4 (CHIP_PU)",
                )
            )
            continue
        en_net = en_hit[1]
        has_pullup = any(
            (_infer_rail_voltage(other_net, rails_by_net, nets_by_name) or 0.0) > 0.0
            for _, other_net in _resistors_on_net(en_net)
        )
        if not has_pullup and (_infer_rail_voltage(en_net, rails_by_net, nets_by_name) or 0.0) <= 0.0:
            findings.append(
                CheckFinding(
                    rule_id="ESP32_EN_PULLUP",
                    severity="error",
                    title=f"{comp.ref} EN pin missing pull-up resistor",
                    message_simple=(
                        f"{comp.ref}'s EN pin on net `{en_net}` has no pull-up resistor to 3.3V, "
                        f"so the chip will stay stuck in reset."
                    ),
                    fix_hint=f"Add a 10k pull-up resistor from `{en_net}` to `3V3`.",
                    components=[comp.ref],
                    nets=[en_net],
                    datasheet_ref="Espressif ESP32-C3-MINI-1 Datasheet v1.5, Section 2.4 (CHIP_PU)",
                )
            )

    # 6. LED_CURRENT_LIMIT — LED directly across power & ground without a series resistor
    for comp in ir.components:
        if not _is_led(comp) or len(comp.pins) != 2:
            continue
        n0 = pin_to_net.get((comp.ref, comp.pins[0].number))
        n1 = pin_to_net.get((comp.ref, comp.pins[1].number))
        if n0 and n1:
            v0 = _infer_rail_voltage(n0, rails_by_net, nets_by_name)
            v1 = _infer_rail_voltage(n1, rails_by_net, nets_by_name)
            if v0 is not None and v1 is not None and abs(v0 - v1) >= 2.0:
                findings.append(
                    CheckFinding(
                        rule_id="LED_CURRENT_LIMIT",
                        severity="error",
                        title=f"LED {comp.ref} has no current-limiting resistor",
                        message_simple=(
                            f"LED {comp.ref} is connected directly between `{n0}` ({v0:.1f}V) and `{n1}` ({v1:.1f}V) "
                            f"without a series resistor, which will burn out the LED immediately."
                        ),
                        fix_hint=f"Put a 330 ohm – 1k resistor in series with {comp.ref}.",
                        components=[comp.ref],
                        nets=[n0, n1],
                        datasheet_ref="Standard LED Forward Current Rating (If max ~20mA)",
                    )
                )

    # 7. IC_DECOUPLING_CAP — Every IC power rail should have at least one capacitor to GND
    rails_with_caps: set[str] = set()
    for comp in ir.components:
        if not _is_capacitor(comp) or len(comp.pins) != 2:
            continue
        n0 = pin_to_net.get((comp.ref, comp.pins[0].number))
        n1 = pin_to_net.get((comp.ref, comp.pins[1].number))
        if n0 and n1:
            if _is_gnd_net(n0):
                rails_with_caps.add(n1)
            elif _is_gnd_net(n1):
                rails_with_caps.add(n0)

    for comp in ir.components:
        if not comp.ref.upper().startswith("U"):
            continue
        for p in comp.pins:
            pname = p.name.upper()
            if any(tok in pname for tok in ("VDD", "3V3", "VOUT", "VCC")) and "GND" not in pname:
                net_name = pin_to_net.get((comp.ref, p.number))
                if net_name and net_name not in rails_with_caps:
                    findings.append(
                        CheckFinding(
                            rule_id="IC_DECOUPLING_CAP",
                            severity="warning",
                            title=f"{comp.ref} power rail `{net_name}` missing decoupling capacitor",
                            message_simple=(
                                f"IC {comp.ref} is powered by `{net_name}` without a decoupling capacitor to GND, "
                                f"which can cause random resets or noisy sensor readings."
                            ),
                            fix_hint=f"Add a 100nF (0.1uF) ceramic capacitor from `{net_name}` to `GND` right next to {comp.ref}.",
                            components=[comp.ref],
                            nets=[net_name],
                            datasheet_ref="Standard IC Power Supply Decoupling Practice",
                        )
                    )
                    break

    error_count = sum(1 for f in findings if f.severity == "error")
    warning_count = sum(1 for f in findings if f.severity == "warning")
    return DatasheetCheckReport(
        passed=(error_count == 0),
        error_count=error_count,
        warning_count=warning_count,
        findings=findings,
    )
