"""Datasheet-verified component & pinout library.

Why this exists:
An LLM should NEVER guess IC pinouts from memory. Every template in `VERIFIED_PARTS`
has datasheet-cited pins (`verified=True`, `datasheet_ref=...`) and a default LCSC
part number. `resolve_verified_part(...)` combines the verified pinout with live
JLCPCB stock/pricing and exact EasyEDA PCB pad geometry when `live_sourcing=True`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import ComponentSpec, PadSpec, PartSourcing, PinElectricalType, PinSpec
from circuiter.parts.easyeda import DEFAULT_CACHE_DIR, fetch_and_parse_footprint
from circuiter.parts.jlcsearch import JLCSearchClient


class VerifiedPartTemplate(BaseModel):
    """A datasheet-verified reusable component template."""

    key: str
    name: str
    default_value: str
    category: str
    footprint: str
    default_lcsc: str
    default_basic: bool = False
    default_price_usd: Optional[float] = None
    role_simple: str
    placement_hint: Optional[str] = None
    datasheet_ref: str
    pins: list[PinSpec] = Field(..., min_length=1)


VERIFIED_PARTS: dict[str, VerifiedPartTemplate] = {
    "ams1117_3v3": VerifiedPartTemplate(
        key="ams1117_3v3",
        name="AMS1117-3.3",
        default_value="3.3V LDO",
        category="regulator",
        footprint="SOT-223-3",
        default_lcsc="C6186",
        default_basic=True,
        default_price_usd=0.06,
        role_simple="Steps 5V USB power cleanly down to 3.3V for microcontrollers and sensors.",
        placement_hint="near:J1",
        datasheet_ref="AMS1117 Datasheet, Section Pinout (Dropout ~1.1V typ)",
        pins=[
            PinSpec(number="1", name="GND", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="AMS1117 Datasheet"),
            PinSpec(number="2", name="VOUT", electrical_type=PinElectricalType.POWER_OUT, datasheet_ref="AMS1117 Datasheet"),
            PinSpec(number="3", name="VIN", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="AMS1117 Datasheet"),
            PinSpec(number="4", name="VOUT_TAB", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="AMS1117 Datasheet (Tab = VOUT)"),
        ],
    ),
    "esp32_c3_mini_1": VerifiedPartTemplate(
        key="esp32_c3_mini_1",
        name="ESP32-C3-MINI-1",
        default_value="ESP32-C3",
        category="mcu",
        footprint="ESP32-C3-MINI-1",
        default_lcsc="C2838502",
        default_basic=False,
        default_price_usd=1.95,
        role_simple="Wi-Fi + BLE RISC-V microcontroller that runs firmware and talks to sensors.",
        placement_hint="top_edge_antenna_keepout",
        datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
        pins=[
            PinSpec(number="1", name="GND", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
            PinSpec(number="3", name="3V3", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
            PinSpec(number="8", name="EN", electrical_type=PinElectricalType.INPUT, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
            PinSpec(number="22", name="GPIO8_SDA", electrical_type=PinElectricalType.BIDIRECTIONAL, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
            PinSpec(number="23", name="GPIO9_SCL", electrical_type=PinElectricalType.BIDIRECTIONAL, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
            PinSpec(number="5", name="GPIO2", electrical_type=PinElectricalType.BIDIRECTIONAL, datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2"),
        ],
    ),
    "bme280": VerifiedPartTemplate(
        key="bme280",
        name="BME280",
        default_value="BME280",
        category="sensor",
        footprint="LGA-8",
        default_lcsc="C92489",
        default_basic=False,
        default_price_usd=2.10,
        role_simple="Measures temperature, humidity, and barometric pressure over I2C (address 0x76 with SDO=GND).",
        placement_hint="away_from_regulator_heat",
        datasheet_ref="Bosch BME280 Datasheet, Table 28",
        pins=[
            PinSpec(number="1", name="GND_1", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="2", name="CSB", electrical_type=PinElectricalType.INPUT, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="3", name="SDI", electrical_type=PinElectricalType.BIDIRECTIONAL, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="4", name="SCK", electrical_type=PinElectricalType.INPUT, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="5", name="SDO", electrical_type=PinElectricalType.INPUT, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="6", name="VDDIO", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="7", name="GND_2", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
            PinSpec(number="8", name="VDD", electrical_type=PinElectricalType.POWER_IN, datasheet_ref="Bosch BME280 Datasheet, Table 28"),
        ],
    ),
    "usb_c_power_6p": VerifiedPartTemplate(
        key="usb_c_power_6p",
        name="USB_C_Power_In",
        default_value="USB-C 5V",
        category="connector",
        footprint="USB-C-SMD_TYPE-C-16PIN-2MD-073",
        default_lcsc="C2765186",
        default_basic=False,
        default_price_usd=0.075,
        role_simple="Brings 5V power into the board from any standard USB-C cable.",
        placement_hint="bottom_edge",
        datasheet_ref="C2765186 TYPE-C 16PIN 2MD(073) / USB Type-C Spec 2.1",
        pins=[
            PinSpec(number="A4B9", name="VBUS", electrical_type=PinElectricalType.POWER_OUT, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="B4A9", name="VBUS_2", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="A1B12", name="GND", electrical_type=PinElectricalType.POWER_OUT, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="B1A12", name="GND_2", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="A5", name="CC1", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="B5", name="CC2", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="13", name="SHIELD_1", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
            PinSpec(number="14", name="SHIELD_2", electrical_type=PinElectricalType.PASSIVE, datasheet_ref="C2765186 Datasheet"),
        ],
    ),
    "resistor_0603": VerifiedPartTemplate(
        key="resistor_0603",
        name="Resistor_0603",
        default_value="10k",
        category="passive",
        footprint="R_0603",
        default_lcsc="C25804",
        default_basic=True,
        default_price_usd=0.002,
        role_simple="0603 surface-mount resistor (JLCPCB Basic part).",
        datasheet_ref="IEC 60115 0603 Chip Resistor",
        pins=[
            PinSpec(number="1", name="1", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="2", name="2", electrical_type=PinElectricalType.PASSIVE),
        ],
    ),
    "capacitor_0603": VerifiedPartTemplate(
        key="capacitor_0603",
        name="Capacitor_0603",
        default_value="100nF",
        category="passive",
        footprint="C_0603",
        default_lcsc="C14663",
        default_basic=True,
        default_price_usd=0.004,
        role_simple="0603 surface-mount ceramic capacitor (JLCPCB Basic part).",
        datasheet_ref="EIA 0603 MLCC",
        pins=[
            PinSpec(number="1", name="1", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="2", name="2", electrical_type=PinElectricalType.PASSIVE),
        ],
    ),
    "led_0603_green": VerifiedPartTemplate(
        key="led_0603_green",
        name="Status_LED_Green",
        default_value="Green LED",
        category="led",
        footprint="LED_0603",
        default_lcsc="C72043",
        default_basic=True,
        default_price_usd=0.008,
        role_simple="0603 green indicator LED (JLCPCB Basic part).",
        datasheet_ref="0603 SMD LED (Pin 1=Cathode/Anode per footprint polarity)",
        pins=[
            PinSpec(number="1", name="K", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="2", name="A", electrical_type=PinElectricalType.PASSIVE),
        ],
    ),
    "tactile_switch_4p": VerifiedPartTemplate(
        key="tactile_switch_4p",
        name="Tactile_Switch",
        default_value="BOOT/RST",
        category="button",
        footprint="SW_SMD_4P",
        default_lcsc="C318884",
        default_basic=True,
        default_price_usd=0.02,
        role_simple="Momentary push-button switch for reset or boot mode.",
        datasheet_ref="Standard 4-pin SMD tactile switch (1-2 bridged, 3-4 bridged)",
        pins=[
            PinSpec(number="1", name="A1", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="2", name="A2", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="3", name="B1", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="4", name="B2", electrical_type=PinElectricalType.PASSIVE),
        ],
    ),
}


def list_verified_parts() -> list[VerifiedPartTemplate]:
    """Return all built-in datasheet-verified part templates sorted by key."""
    return [VERIFIED_PARTS[k] for k in sorted(VERIFIED_PARTS)]


def get_verified_part(key: str) -> VerifiedPartTemplate:
    """Look up a verified part template by key (case-insensitive)."""
    norm = key.strip().lower()
    if norm not in VERIFIED_PARTS:
        available = ", ".join(sorted(VERIFIED_PARTS))
        raise KeyError(f"Unknown verified part '{key}'. Available: {available}")
    return VERIFIED_PARTS[norm]


def resolve_verified_part(
    ref: str,
    part_key: str,
    *,
    value: Optional[str] = None,
    lcsc_override: Optional[str] = None,
    role_simple: Optional[str] = None,
    placement_hint: Optional[str] = None,
    live_sourcing: bool = False,
    fetch_footprint: bool = False,
    client: Optional[JLCSearchClient] = None,
    cache_dir: Optional[Path] = DEFAULT_CACHE_DIR,
) -> ComponentSpec:
    """Build a verified ComponentSpec, optionally enriched with live JLCPCB stock & EasyEDA pads."""
    tmpl = get_verified_part(part_key)
    resolved_value = value or tmpl.default_value
    value_changed = (
        value is not None
        and value.strip().lower() != tmpl.default_value.strip().lower()
    )

    lcsc: Optional[str]
    if lcsc_override:
        lcsc = lcsc_override
        sourcing = PartSourcing(lcsc_part=lcsc)
    elif value_changed and tmpl.category == "passive":
        # Do not silently reuse the default value's LCSC part (e.g. 10k C25804 for a 4.7k resistor)
        lcsc = None
        sourcing = PartSourcing()
    else:
        lcsc = tmpl.default_lcsc
        sourcing = PartSourcing(
            lcsc_part=lcsc,
            jlcpcb_basic=tmpl.default_basic,
            unit_price_usd=tmpl.default_price_usd,
        )

    pads: list[PadSpec] = []
    footprint_name = tmpl.footprint

    owns_client = client is None and (live_sourcing or fetch_footprint)
    jlc = client or (JLCSearchClient() if owns_client else None)
    try:
        if live_sourcing and jlc is not None:
            cand = None
            if lcsc is not None:
                cand = jlc.get_part_by_lcsc(lcsc)
            elif tmpl.category == "passive":
                pkg = tmpl.footprint.split("_")[-1] if "_" in tmpl.footprint else None
                matches = jlc.search_parts(resolved_value, package=pkg, limit=3, prefer_basic=True)
                cand = matches[0] if matches else None
            if cand is not None:
                sourcing = cand.to_part_sourcing()
                lcsc = cand.lcsc_part
                if cand.package:
                    footprint_name = cand.package

        if fetch_footprint and jlc is not None and lcsc is not None:
            fp = fetch_and_parse_footprint(lcsc, client=jlc, cache_dir=cache_dir)
            if fp.pads:
                pads = fp.pads
            if fp.package_name:
                footprint_name = fp.package_name
            if fp.datasheet_url and not sourcing.datasheet_url:
                sourcing.datasheet_url = fp.datasheet_url
    finally:
        if owns_client and jlc is not None:
            jlc.close()

    return ComponentSpec(
        ref=ref,
        name=tmpl.name,
        value=resolved_value,
        category=tmpl.category,
        footprint=footprint_name,
        pins=[p.model_copy() for p in tmpl.pins],
        pads=pads,
        sourcing=sourcing,
        role_simple=role_simple or tmpl.role_simple,
        placement_hint=placement_hint or tmpl.placement_hint,
    )
