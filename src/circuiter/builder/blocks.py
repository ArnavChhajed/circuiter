"""Reusable, datasheet-verified sub-circuit building blocks.

Why this exists:
Instead of re-wiring common sub-circuits (USB-C CC resistors, 3.3V LDO stages,
I2C pull-ups, status LEDs, ESP32-C3 cores, BME280 sensors, Qwiic ports, MOSFET
drivers) pin by pin every time, both humans and the AI agent can drop in
deterministic, ERC/DRC/datasheet-clean blocks in a single function call.
"""

from __future__ import annotations

from typing import Optional

from circuiter.builder.api import CircuitBuilder


def add_usbc_power_input(
    b: CircuitBuilder,
    *,
    ref: str = "J1",
    vbus_net: str = "VBUS_5V",
    gnd_net: str = "GND",
    r_cc1: str = "R_CC1",
    r_cc2: str = "R_CC2",
) -> None:
    """Add a 5V USB-C power receptacle with mandatory dual 5.1k CC pulldown resistors."""
    b.add_verified_part(ref, "usb_c_power_6p")
    b.add_verified_part(
        r_cc1,
        "resistor_0603",
        value="5.1k",
        lcsc_override="C23186",
        role_simple="USB-C CC1 5.1k pulldown telling chargers to supply 5V.",
        placement_hint=f"near:{ref}",
    )
    b.add_verified_part(
        r_cc2,
        "resistor_0603",
        value="5.1k",
        lcsc_override="C23186",
        role_simple="USB-C CC2 5.1k pulldown so the USB-C cable works both ways.",
        placement_hint=f"near:{ref}",
    )
    b.connect(vbus_net, (ref, "VBUS"), (ref, "VBUS_2"), is_power=True, voltage_v=5.0, description_simple="5V USB-C input rail.")
    b.connect(
        gnd_net,
        (ref, "GND"),
        (ref, "GND_2"),
        (ref, "SHIELD_1"),
        (ref, "SHIELD_2"),
        (r_cc1, "2"),
        (r_cc2, "2"),
        is_power=True,
        voltage_v=0.0,
        description_simple="Board ground reference.",
    )
    b.connect("USB_CC1", (ref, "CC1"), (r_cc1, "1"), description_simple="USB-C CC1 configuration channel.")
    b.connect("USB_CC2", (ref, "CC2"), (r_cc2, "1"), description_simple="USB-C CC2 configuration channel.")
    b.explain(
        topic="USB-C 5V Power Input",
        choice=f"{ref} USB-C receptacle with independent 5.1k resistors ({r_cc1}, {r_cc2}) on CC1 and CC2",
        why_simple="USB-C chargers stay off until they see 5.1k pulldowns on both CC pins so the plug works in either orientation.",
        tradeoffs="Power-only 5V input (up to 3A); no USB-PD negotiation IC needed.",
        datasheet_ref="USB Type-C Spec 2.1, Section 4.11.1",
    )


def add_ldo_3v3_stage(
    b: CircuitBuilder,
    *,
    ref: str = "U1",
    vin_net: str = "VBUS_5V",
    vout_net: str = "3V3",
    gnd_net: str = "GND",
    part_key: str = "ams1117_3v3",
    c_in: str = "C_LDO_IN",
    c_out: str = "C_LDO_OUT",
    max_current_ma: float = 500.0,
) -> None:
    """Add a 3.3V LDO regulator stage with input/output decoupling capacitors."""
    b.add_verified_part(ref, part_key)
    b.add_verified_part(
        c_in,
        "capacitor_0603",
        value="10uF",
        lcsc_override="C19702",
        role_simple=f"10uF input filter capacitor stabilizing {vin_net} into {ref}.",
        placement_hint=f"near:{ref}",
    )
    b.add_verified_part(
        c_out,
        "capacitor_0603",
        value="10uF",
        lcsc_override="C19702",
        role_simple=f"10uF output stability capacitor smoothing the {vout_net} rail.",
        placement_hint=f"near:{ref}",
    )
    b.connect(vin_net, (ref, "VIN"), (c_in, "1"), is_power=True, voltage_v=5.0)
    if part_key == "ams1117_3v3":
        b.connect(vout_net, (ref, "VOUT"), (ref, "VOUT_TAB"), (c_out, "1"), is_power=True, voltage_v=3.3)
    elif part_key == "ap2112k_3v3":
        b.connect(vin_net, (ref, "EN"), is_power=True, voltage_v=5.0)
        b.connect(vout_net, (ref, "VOUT"), (c_out, "1"), is_power=True, voltage_v=3.3)
    else:
        b.connect(vout_net, (ref, "VOUT"), (c_out, "1"), is_power=True, voltage_v=3.3)
    b.connect(gnd_net, (ref, "GND"), (c_in, "2"), (c_out, "2"), is_power=True, voltage_v=0.0)
    b.add_power_rail(vout_net, voltage_v=3.3, max_current_ma=max_current_ma, source_ref=ref)
    b.explain(
        topic="3.3V Power Regulation",
        choice=f"{ref} ({part_key}) with 10uF input/output ceramic capacitors",
        why_simple="Steps 5V USB power cleanly down to 3.3V so 3.3V microcontrollers and sensors are never damaged.",
        tradeoffs="Linear regulation is simple, quiet, and uses JLCPCB Basic parts; excess voltage dissipates as mild heat.",
        datasheet_ref="AMS1117 / AP2112K Datasheet, Typical Application Circuit",
    )


def add_i2c_pullups(
    b: CircuitBuilder,
    *,
    sda_net: str = "I2C_SDA",
    scl_net: str = "I2C_SCL",
    vcc_net: str = "3V3",
    value: str = "4.7k",
    r_sda: str = "R_I2C_SDA",
    r_scl: str = "R_I2C_SCL",
) -> None:
    """Add standard 4.7k I2C pull-up resistors on SDA and SCL."""
    lcsc_4k7 = "C23162" if value.strip().lower() in {"4.7k", "4k7"} else None
    b.add_verified_part(
        r_sda,
        "resistor_0603",
        value=value,
        lcsc_override=lcsc_4k7,
        role_simple=f"{value} I2C pull-up resistor on {sda_net}.",
    )
    b.add_verified_part(
        r_scl,
        "resistor_0603",
        value=value,
        lcsc_override=lcsc_4k7,
        role_simple=f"{value} I2C pull-up resistor on {scl_net}.",
    )
    b.connect(vcc_net, (r_sda, "1"), (r_scl, "1"), is_power=True, voltage_v=3.3)
    b.connect(sda_net, (r_sda, "2"), description_simple="I2C serial data line.")
    b.connect(scl_net, (r_scl, "2"), description_simple="I2C serial clock line.")
    b.explain(
        topic="I2C Bus Pull-Up Resistors",
        choice=f"{value} pull-ups ({r_sda}, {r_scl}) to {vcc_net}",
        why_simple="I2C devices only pull the wires low; pull-up resistors bring SDA and SCL cleanly back up to 3.3V.",
        tradeoffs="4.7k works reliably for standard 100kHz and 400kHz I2C buses with low power draw.",
        datasheet_ref="NXP UM10204 I2C-Bus Specification, Section 7.1",
    )


def add_status_led(
    b: CircuitBuilder,
    *,
    led_ref: str = "D_STATUS",
    r_ref: str = "R_LED",
    color: str = "green",
    drive_net: str = "3V3",
    gnd_net: str = "GND",
    resistor_value: str = "1k",
    role_simple: Optional[str] = None,
) -> None:
    """Add an indicator LED with a mandatory series current-limiting resistor."""
    color_key_map = {
        "green": "led_0603_green",
        "red": "led_0603_red",
        "blue": "led_0603_blue",
    }
    part_key = color_key_map.get(color.strip().lower(), "led_0603_green")
    mid_net = f"{led_ref}_ANODE"
    b.add_verified_part(
        led_ref,
        part_key,
        role_simple=role_simple or f"{color.title()} indicator LED driven by {drive_net}.",
    )
    b.add_verified_part(
        r_ref,
        "resistor_0603",
        value=resistor_value,
        lcsc_override="C21190" if resistor_value == "1k" else None,
        role_simple=f"{resistor_value} current-limiting resistor protecting {led_ref}.",
        placement_hint=f"near:{led_ref}",
    )
    b.connect(drive_net, (r_ref, "1"))
    b.connect(mid_net, (r_ref, "2"), (led_ref, "A"), description_simple=f"Current-limited anode for {led_ref}.")
    b.connect(gnd_net, (led_ref, "K"), is_power=True, voltage_v=0.0)


def add_reset_button(
    b: CircuitBuilder,
    *,
    sw_ref: str = "SW_RST",
    r_ref: str = "R_RST",
    c_ref: str = "C_RST",
    target_net: str = "ESP_EN",
    vcc_net: str = "3V3",
    gnd_net: str = "GND",
    add_pullup: bool = False,
) -> None:
    """Add a momentary reset push-button with a 100nF hardware debounce capacitor."""
    b.add_verified_part(
        sw_ref,
        "tactile_switch_4p",
        value="RESET",
        role_simple=f"Momentary reset button pulling {target_net} low when pressed.",
    )
    b.add_verified_part(
        c_ref,
        "capacitor_0603",
        value="100nF",
        role_simple=f"100nF debounce capacitor smoothing presses on {sw_ref}.",
        placement_hint=f"near:{sw_ref}",
    )
    b.connect(target_net, (sw_ref, "A1"), (c_ref, "1"))
    b.connect(gnd_net, (sw_ref, "B1"), (c_ref, "2"), is_power=True, voltage_v=0.0)
    if add_pullup:
        b.add_verified_part(
            r_ref,
            "resistor_0603",
            value="10k",
            role_simple=f"10k pull-up holding {target_net} high until {sw_ref} is pressed.",
            placement_hint=f"near:{sw_ref}",
        )
        b.connect(vcc_net, (r_ref, "1"), is_power=True, voltage_v=3.3)
        b.connect(target_net, (r_ref, "2"))


def add_esp32_c3_core(
    b: CircuitBuilder,
    *,
    ref: str = "U2",
    vcc_net: str = "3V3",
    gnd_net: str = "GND",
    sda_net: str = "I2C_SDA",
    scl_net: str = "I2C_SCL",
    en_net: str = "ESP_EN",
    gpio2_net: Optional[str] = None,
    r_en: str = "R_EN",
) -> None:
    """Add an ESP32-C3-MINI-1 microcontroller with EN pull-up and 100nF decoupling."""
    b.add_verified_part(ref, "esp32_c3_mini_1")
    b.add_verified_part(
        r_en,
        "resistor_0603",
        value="10k",
        role_simple=f"10k pull-up keeping {ref} EN pin high so the chip boots reliably.",
        placement_hint=f"near:{ref}",
    )
    b.connect(vcc_net, (ref, "3V3"), (r_en, "1"), is_power=True, voltage_v=3.3)
    b.connect(gnd_net, (ref, "GND"), is_power=True, voltage_v=0.0)
    b.connect(en_net, (ref, "EN"), (r_en, "2"), description_simple="ESP32-C3 chip enable / reset line.")
    b.connect(sda_net, (ref, "GPIO8_SDA"))
    b.connect(scl_net, (ref, "GPIO9_SCL"))
    if gpio2_net:
        b.connect(gpio2_net, (ref, "GPIO2"), description_simple="ESP32-C3 GPIO2 digital control output.")
    b.add_decoupling(ref, vcc_net, gnd_net)


def add_bme280_sensor(
    b: CircuitBuilder,
    *,
    ref: str = "U3",
    vcc_net: str = "3V3",
    gnd_net: str = "GND",
    sda_net: str = "I2C_SDA",
    scl_net: str = "I2C_SCL",
) -> None:
    """Add a Bosch BME280 temperature/humidity/pressure sensor wired for I2C address 0x76."""
    b.add_verified_part(ref, "bme280")
    b.connect(vcc_net, (ref, "VDD"), (ref, "VDDIO"), (ref, "CSB"), is_power=True, voltage_v=3.3)
    b.connect(gnd_net, (ref, "GND_1"), (ref, "GND_2"), (ref, "SDO"), is_power=True, voltage_v=0.0)
    b.connect(sda_net, (ref, "SDI"))
    b.connect(scl_net, (ref, "SCK"))
    b.add_decoupling(ref, vcc_net, gnd_net)
    b.explain(
        topic="BME280 Environmental Sensor",
        choice=f"{ref} BME280 configured for I2C mode (CSB=3V3) at address 0x76 (SDO=GND)",
        why_simple="Accurately reads temperature, humidity, and air pressure over just 2 I2C wires and sits away from regulator heat.",
        tradeoffs="I2C uses fewer pins than SPI and shares the bus with OLED displays or Qwiic add-ons.",
        datasheet_ref="Bosch BME280 Datasheet, Section 6.2",
    )


def add_qwiic_i2c_port(
    b: CircuitBuilder,
    *,
    ref: str = "J_QWIIC",
    vcc_net: str = "3V3",
    gnd_net: str = "GND",
    sda_net: str = "I2C_SDA",
    scl_net: str = "I2C_SCL",
) -> None:
    """Add a 4-pin JST-SH Qwiic / STEMMA QT plug-and-play I2C expansion connector."""
    b.add_verified_part(ref, "qwiic_jst_sh_4p")
    b.connect(gnd_net, (ref, "GND"), is_power=True, voltage_v=0.0)
    b.connect(vcc_net, (ref, "3V3"), is_power=True, voltage_v=3.3)
    b.connect(sda_net, (ref, "SDA"))
    b.connect(scl_net, (ref, "SCL"))


def add_oled_display_header(
    b: CircuitBuilder,
    *,
    ref: str = "J_OLED",
    vcc_net: str = "3V3",
    gnd_net: str = "GND",
    sda_net: str = "I2C_SDA",
    scl_net: str = "I2C_SCL",
) -> None:
    """Add a 4-pin 2.54mm header for an SSD1306 I2C OLED display module."""
    b.add_verified_part(ref, "ssd1306_oled_hdr")
    b.connect(gnd_net, (ref, "GND"), is_power=True, voltage_v=0.0)
    b.connect(vcc_net, (ref, "VCC"), is_power=True, voltage_v=3.3)
    b.connect(scl_net, (ref, "SCL"))
    b.connect(sda_net, (ref, "SDA"))


def add_nmos_low_side_driver(
    b: CircuitBuilder,
    *,
    q_ref: str = "Q1",
    r_gate: str = "R_G1",
    r_pd: str = "R_PD1",
    ctrl_net: str = "CTRL_SIG",
    load_neg_net: str = "LOAD_NEG",
    gnd_net: str = "GND",
) -> None:
    """Add a logic-level AO3400A N-MOSFET low-side switch with gate resistor & pulldown."""
    gate_net = f"{q_ref}_GATE"
    b.add_verified_part(q_ref, "ao3400a_nmos")
    b.add_verified_part(
        r_gate,
        "resistor_0603",
        value="100R",
        lcsc_override="C22775",
        role_simple=f"100 ohm gate resistor damping ringing into {q_ref}.",
        placement_hint=f"near:{q_ref}",
    )
    b.add_verified_part(
        r_pd,
        "resistor_0603",
        value="100k",
        lcsc_override="C25803",
        role_simple=f"100k pulldown keeping {q_ref} safely OFF while the MCU boots.",
        placement_hint=f"near:{q_ref}",
    )
    b.connect(ctrl_net, (r_gate, "1"), (r_pd, "1"))
    b.connect(gate_net, (r_gate, "2"), (q_ref, "G"))
    b.connect(load_neg_net, (q_ref, "D"))
    b.connect(gnd_net, (q_ref, "S"), (r_pd, "2"), is_power=True, voltage_v=0.0)


ALL_BLOCKS = {
    "add_usbc_power_input": add_usbc_power_input,
    "add_ldo_3v3_stage": add_ldo_3v3_stage,
    "add_i2c_pullups": add_i2c_pullups,
    "add_status_led": add_status_led,
    "add_reset_button": add_reset_button,
    "add_esp32_c3_core": add_esp32_c3_core,
    "add_bme280_sensor": add_bme280_sensor,
    "add_qwiic_i2c_port": add_qwiic_i2c_port,
    "add_oled_display_header": add_oled_display_header,
    "add_nmos_low_side_driver": add_nmos_low_side_driver,
}
