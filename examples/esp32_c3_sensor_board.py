"""Example: Build a complete ESP32-C3 + BME280 I2C sensor board with CircuitBuilder.

Run directly:
    python examples/esp32_c3_sensor_board.py
"""

from __future__ import annotations

from pathlib import Path

from circuiter import (
    CircuitBuilder,
    CircuitIR,
    PartSourcing,
    PinElectricalType,
    PinSpec,
)
from circuiter.kicad import generate_kicad_project, run_drc, run_erc


def build_esp32_c3_sensor_board() -> CircuitIR:
    """Construct a verified 2-layer ESP32-C3 Wi-Fi/BLE environmental sensor board."""
    b = CircuitBuilder(
        project_name="esp32_c3_sensor_board",
        summary_simple=(
            "A compact 2-layer Wi-Fi/BLE environmental sensor board powered over USB-C (5V), "
            "regulated to 3.3V for an ESP32-C3 microcontroller and a BME280 temperature/humidity/pressure sensor."
        ),
        width_mm=50.0,
        height_mm=38.0,
        layers=2,
        fab_profile="JLCPCB_2L_STD",
    )

    # 1. USB-C 5V Power Input Connector (2-pin simplified power header/receptacle)
    b.add_component(
        ref="J1",
        name="USB_C_Power_In",
        value="USB-C 5V",
        footprint="USB_C_Receptacle_6P",
        category="connector",
        pins=[
            PinSpec(
                number="1",
                name="VBUS",
                electrical_type=PinElectricalType.POWER_OUT,
                datasheet_ref="USB Type-C Spec 2.1",
            ),
            PinSpec(
                number="2",
                name="GND",
                electrical_type=PinElectricalType.POWER_OUT,
                datasheet_ref="USB Type-C Spec 2.1",
            ),
            PinSpec(number="3", name="CC1", electrical_type=PinElectricalType.PASSIVE),
            PinSpec(number="4", name="CC2", electrical_type=PinElectricalType.PASSIVE),
        ],
        sourcing=PartSourcing(lcsc_part="C2765186", jlcpcb_basic=False, unit_price_usd=0.18),
        role_simple="Brings 5V power into the board from any standard USB-C cable.",
        placement_hint="bottom_edge",
    )

    # USB-C 5.1k CC pull-down resistors so USB-C power supplies actually output 5V
    for ref, cc_pin in (("R1", "CC1"), ("R2", "CC2")):
        b.add_component(
            ref=ref,
            name="CC_Pulldown",
            value="5.1k",
            footprint="R_0603",
            category="passive",
            pins=[("1", "1"), ("2", "2")],
            sourcing=PartSourcing(lcsc_part="C23186", jlcpcb_basic=True, unit_price_usd=0.002),
            role_simple=f"Tells the USB-C charger to supply 5V by pulling {cc_pin} down to ground.",
            placement_hint="near:J1",
        )
        b.connect(f"USB_{cc_pin}", ("J1", cc_pin), (ref, "1"))
        b.connect("GND", (ref, "2"), is_power=True)

    # 2. 3.3V LDO Voltage Regulator (AMS1117-3.3)
    b.add_component(
        ref="U1",
        name="AMS1117-3.3",
        value="3.3V LDO",
        footprint="SOT-223-3",
        category="regulator",
        pins=[
            PinSpec(
                number="1",
                name="GND",
                electrical_type=PinElectricalType.POWER_IN,
                datasheet_ref="AMS1117 Datasheet, Section Pinout",
            ),
            PinSpec(
                number="2",
                name="VOUT",
                electrical_type=PinElectricalType.POWER_OUT,
                datasheet_ref="AMS1117 Datasheet, Section Pinout",
            ),
            PinSpec(
                number="3",
                name="VIN",
                electrical_type=PinElectricalType.POWER_IN,
                datasheet_ref="AMS1117 Datasheet, Section Pinout",
            ),
        ],
        sourcing=PartSourcing(lcsc_part="C6186", jlcpcb_basic=True, unit_price_usd=0.06),
        role_simple="Steps the 5V USB power cleanly down to 3.3V for the ESP32-C3 and sensor.",
        placement_hint="near:J1",
    )

    # 3. ESP32-C3 Microcontroller (core signals)
    b.add_component(
        ref="U2",
        name="ESP32-C3-MINI-1",
        value="ESP32-C3",
        footprint="ESP32-C3-MINI-1",
        category="mcu",
        pins=[
            PinSpec(
                number="1",
                name="3V3",
                electrical_type=PinElectricalType.POWER_IN,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
            PinSpec(
                number="2",
                name="GND",
                electrical_type=PinElectricalType.POWER_IN,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
            PinSpec(
                number="3",
                name="EN",
                electrical_type=PinElectricalType.INPUT,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
            PinSpec(
                number="4",
                name="GPIO8_SDA",
                electrical_type=PinElectricalType.BIDIRECTIONAL,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
            PinSpec(
                number="5",
                name="GPIO9_SCL",
                electrical_type=PinElectricalType.BIDIRECTIONAL,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
            PinSpec(
                number="6",
                name="GPIO2_LED",
                electrical_type=PinElectricalType.OUTPUT,
                datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5, Table 2",
            ),
        ],
        sourcing=PartSourcing(lcsc_part="C2838502", jlcpcb_basic=False, unit_price_usd=1.95),
        role_simple="Main brain of the board: reads the sensor over I2C and sends data over Wi-Fi/BLE.",
        placement_hint="top_edge_antenna_keepout",
    )

    # 4. BME280 Temperature / Humidity / Pressure Sensor (exact LGA-8 pinout, Bosch Datasheet Table 28)
    b.add_component(
        ref="U3",
        name="BME280",
        value="BME280",
        footprint="LGA-8",
        category="sensor",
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
        sourcing=PartSourcing(lcsc_part="C92489", jlcpcb_basic=False, unit_price_usd=2.10),
        role_simple="Measures temperature, humidity, and barometric pressure over a 2-wire I2C bus (address 0x76).",
        placement_hint="away_from_regulator_heat",
    )

    # 5. Power rails
    b.add_power_rail(
        net_name="5V_VBUS",
        voltage_v=5.0,
        max_current_ma=500.0,
        source_ref="J1",
        description_simple="Raw 5V input rail from the USB-C port.",
        endpoints=[("J1", "VBUS"), ("U1", "VIN")],
    )
    b.add_power_rail(
        net_name="3V3",
        voltage_v=3.3,
        max_current_ma=500.0,
        source_ref="U1",
        description_simple="Regulated 3.3V logic rail powering the ESP32-C3 and BME280.",
        endpoints=[
            ("U1", "VOUT"),
            ("U2", "3V3"),
            ("U3", "VDD"),
            ("U3", "VDDIO"),
            ("U3", "CSB"),  # Tied high to select I2C mode on BME280
        ],
    )
    b.connect(
        "GND",
        ("J1", "GND"),
        ("U1", "GND"),
        ("U2", "GND"),
        ("U3", "GND_1"),
        ("U3", "GND_2"),
        ("U3", "SDO"),  # Tied low to select I2C address 0x76
        is_power=True,
        voltage_v=0.0,
        description_simple="Common ground reference shared by all parts.",
    )

    # 6. Decoupling & bulk capacitors
    b.add_decoupling("U1", "5V_VBUS", "GND", value="10uF", lcsc_part="C15850", unit_price_usd=0.01)
    b.add_decoupling("U1", "3V3", "GND", value="10uF", lcsc_part="C15850", unit_price_usd=0.01)
    b.add_decoupling("U2", "3V3", "GND", value="100nF")
    b.add_decoupling("U3", "3V3", "GND", value="100nF")

    # 7. EN pull-up resistor for ESP32-C3
    b.add_component(
        ref="R3",
        name="EN_Pullup",
        value="10k",
        footprint="R_0603",
        category="passive",
        pins=[("1", "1"), ("2", "2")],
        sourcing=PartSourcing(lcsc_part="C25804", jlcpcb_basic=True, unit_price_usd=0.002),
        role_simple="Keeps the ESP32-C3 enabled so it boots automatically on power-up.",
        placement_hint="near:U2",
    )
    b.connect("3V3", ("R3", "1"), is_power=True)
    b.connect("ESP_EN", ("R3", "2"), ("U2", "EN"), description_simple="ESP32-C3 chip enable line.")

    # 8. I2C bus + 4.7k pull-up resistors
    for ref, net_name, mcu_pin, sensor_pin in (
        ("R4", "I2C_SDA", "GPIO8_SDA", "SDI"),
        ("R5", "I2C_SCL", "GPIO9_SCL", "SCK"),
    ):
        b.add_component(
            ref=ref,
            name=f"{net_name}_Pullup",
            value="4.7k",
            footprint="R_0603",
            category="passive",
            pins=[("1", "1"), ("2", "2")],
            sourcing=PartSourcing(lcsc_part="C23162", jlcpcb_basic=True, unit_price_usd=0.002),
            role_simple=f"Pulls the {net_name} line up to 3.3V as required by the I2C bus.",
            placement_hint="near:U3",
        )
        b.connect("3V3", (ref, "1"), is_power=True)
        b.connect(
            net_name,
            (ref, "2"),
            ("U2", mcu_pin),
            ("U3", sensor_pin),
            description_simple=f"I2C {net_name} communication line between ESP32-C3 and BME280.",
        )

    # 9. Status LED + 1k current-limiting resistor
    b.add_component(
        ref="R6",
        name="LED_Resistor",
        value="1k",
        footprint="R_0603",
        category="passive",
        pins=[("1", "1"), ("2", "2")],
        sourcing=PartSourcing(lcsc_part="C21190", jlcpcb_basic=True, unit_price_usd=0.002),
        role_simple="Limits current through the status LED to ~1.3 mA so it glows safely without burning out.",
        placement_hint="near:D1",
    )
    b.add_component(
        ref="D1",
        name="Status_LED_Green",
        value="Green LED",
        footprint="LED_0603",
        category="led",
        pins=[("1", "A"), ("2", "K")],
        sourcing=PartSourcing(lcsc_part="C72043", jlcpcb_basic=True, unit_price_usd=0.008),
        role_simple="Blinks to show Wi-Fi status or sensor activity.",
        placement_hint="near:U2",
    )
    b.connect("LED_DRV", ("U2", "GPIO2_LED"), ("R6", "1"), description_simple="GPIO drive for status LED.")
    b.connect("LED_ANODE", ("R6", "2"), ("D1", "A"))
    b.connect("GND", ("D1", "K"), is_power=True)

    # 10. Plain-English design decisions
    b.explain(
        topic="USB-C Power Negotiation",
        choice="Two 5.1k resistors on CC1 and CC2 (R1, R2)",
        why_simple=(
            "Without 5.1k pull-down resistors on the USB-C CC pins, smart USB-C chargers refuse "
            "to turn on 5V power. Adding R1 and R2 ensures the board powers up from any USB-C cable."
        ),
        datasheet_ref="USB Type-C Spec 2.1, Section 4.5.2",
    )
    b.explain(
        topic="3.3V Voltage Regulator",
        choice="AMS1117-3.3 LDO (JLCPCB Basic part C6186)",
        why_simple=(
            "USB provides 5V, but the ESP32-C3 and BME280 need 3.3V. The AMS1117-3.3 is cheap, "
            "in stock as a JLCPCB Basic part (no extra feeder fee), and has enough headroom from 5V."
        ),
        tradeoffs=(
            "An LDO wastes the extra 1.7V as heat. Fine for USB power, but for a Li-ion battery "
            "we would swap it for a low-dropout or buck regulator."
        ),
        datasheet_ref="AMS1117 Datasheet (Dropout ~1.1V typ at 800mA)",
    )
    b.explain(
        topic="I2C Pull-Up Resistors",
        choice="4.7k resistors on SDA and SCL (R4, R5)",
        why_simple=(
            "I2C chips can only pull signal wires down to ground; they cannot push them high. "
            "4.7k resistors gently pull both wires back up to 3.3V so the ESP32-C3 and BME280 can talk."
        ),
    )

    return b.build()


if __name__ == "__main__":
    ir = build_esp32_c3_sensor_board()
    out = Path("out/esp32_c3_sensor_board")
    proj = generate_kicad_project(ir, out)
    erc = run_erc(proj.sch_path)
    drc = run_drc(proj.pcb_path)
    print(f"Generated project: {proj.out_dir}")
    print(f"Components: {len(ir.components)}, Nets: {len(ir.nets)}, Est. BOM: ${ir.estimated_bom_cost_usd():.2f}")
    print(f"ERC passed={erc.passed} (errors={erc.error_count}, warnings={erc.warning_count})")
    print(f"DRC passed={drc.passed} (errors={drc.error_count}, warnings={drc.warning_count})")
