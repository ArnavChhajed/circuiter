"""Expanded 60+ verified synthetic board designs & edit pairs for PCB LLM training and Few-Shot RAG.

Covers diverse MCUs (ESP32-C3, ESP32-S3, STM32F103, RP2040, ATmega328P, ATtiny85),
power stages (AMS1117-3.3/5.0, AP2112K, TPS62203, MP1584EN, DC barrel, ESD/polyfuse),
sensors (BME280, SHT30, TMP102, MPU6050, INA219, BH1750, DS18B20), displays (OLED),
actuators/drivers (AO3400A MOSFET, DRV8833 motor, WS2812B RGB, piezo buzzer),
industrial interfaces (CP2102N, CH340C, MAX485 RS-485, TJA1050 CAN, LM358 op-amp),
2- & 4-layer stackups, copper pours, M3 mounting holes, and multi-step edit pairs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from circuiter.data.synthetic import SyntheticSeedSpec


def build_expanded_synthetic_seeds() -> list["SyntheticSeedSpec"]:
    """Return 60+ diverse design and edit seeds using verified JLCPCB/LCSC parts."""
    from circuiter.data.synthetic import SyntheticSeedSpec

    seeds: list[SyntheticSeedSpec] = []

    # ------------------------------------------------------------------
    # 1. Power Supply & Breakout Boards (8)
    # ------------------------------------------------------------------
    seeds.extend(
        [
            SyntheticSeedSpec(
                seed_id="exp_pwr_usbc_ap2112k",
                mode="design",
                prompt="Design a compact low-quiescent USB-C 5V to 3.3V AP2112K LDO regulator breakout with green power LED and 4-pin output header.",
                builder_code=(
                    'b = CircuitBuilder("usbc_ap2112k_breakout", "Low-Iq USB-C 5V to 3.3V AP2112K breakout", width_mm=42.0, height_mm=30.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                    'b.add_verified_part("C_IN", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF")\n'
                    'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out")\n'
                    'b.connect("3V3", ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "ap2112k", "ldo", "usbc"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_pwr_usbc_tps62203_buck",
                mode="design",
                prompt="Design a high-efficiency USB-C 5V to 3.3V TPS62203 synchronous buck converter board with inductor, output header, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("usbc_tps62203_buck", "High-efficiency USB-C 5V to 3.3V TPS62203 buck", width_mm=44.0, height_mm=32.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                    'b.add_verified_part("L1", "inductor_4x4", value="10uH")\n'
                    'b.add_verified_part("C_IN", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF")\n'
                    'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("SW_NODE", ("U1", "SW"), ("L1", "1"))\n'
                    'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out")\n'
                    'b.connect("3V3", ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "buck", "tps62203"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_pwr_12v_barrel_dual_rail",
                mode="design",
                prompt="Design a 12V DC barrel jack to dual-rail 5V and 3.3V regulated power supply board with SS14 reverse-polarity diode, polyfuse, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("dc12v_dual_rail", "12V DC barrel to 5V and 3.3V dual-rail power board", width_mm=62.0, height_mm=42.0)\n'
                    'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In")\n'
                    'b.add_verified_part("F1", "polyfuse_0805_500ma", value="500mA")\n'
                    'b.add_verified_part("D_PROT", "ss14_schottky", value="SS14")\n'
                    'b.add_verified_part("U_5V", "ams1117_5v0", value="AMS1117-5.0")\n'
                    'b.add_verified_part("C_12V", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("C_5V", "capacitor_0603", value="10uF")\n'
                    'b.connect("VIN_RAW", ("J1", "VIN"), ("F1", "1"))\n'
                    'b.connect("VIN_FUSED", ("F1", "2"), ("D_PROT", "A"))\n'
                    'b.connect("12V_PROT", ("D_PROT", "K"), ("U_5V", "VIN"), ("C_12V", "1"), is_power=True, voltage_v=12.0)\n'
                    'b.connect("VBUS_5V", ("U_5V", "VOUT"), ("U_5V", "VOUT_TAB"), ("C_5V", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("J1", "GND"), ("U_5V", "GND"), ("C_12V", "2"), ("C_5V", "2"), is_power=True, voltage_v=0.0)\n'
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("J_OUT", "pin_header_1x4", value="5V/3V3/GND")\n'
                    'b.connect("VBUS_5V", ("J_OUT", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("3V3", ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                    "add_status_led(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "12v", "dual_rail", "protection"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_pwr_usbc_esd_protected",
                mode="design",
                prompt="Design an ESD-protected USB-C 5V to 3.3V power breakout with USBLC6 ESD diode, 500mA polyfuse, blue LED, and bottom GND copper pour.",
                builder_code=(
                    'b = CircuitBuilder("usbc_esd_power", "ESD-protected USB-C 5V to 3.3V power breakout", width_mm=46.0, height_mm=32.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6")\n'
                    'b.add_verified_part("F1", "polyfuse_0805_500ma", value="500mA")\n'
                    'b.connect("VBUS_5V", ("U_ESD", "VBUS"), ("F1", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("5V_FUSED", ("F1", "2"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U_ESD", "GND"), is_power=True, voltage_v=0.0)\n'
                    'add_ldo_3v3_stage(b, vin_net="5V_FUSED")\n'
                    'b.add_verified_part("R_BLU", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_BLU", "led_0603_blue", value="Blue LED")\n'
                    'b.connect("3V3", ("R_BLU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("BLU_A", ("R_BLU", "2"), ("D_BLU", "A"))\n'
                    'b.connect("GND", ("D_BLU", "K"), is_power=True, voltage_v=0.0)\n'
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "esd", "polyfuse", "copper_pour"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_pwr_4layer_bench_supply",
                mode="design",
                prompt="Design a 4-layer USB-C 5V/3.3V bench breakout board with 4-pin power header, green power LED, corner M3 mounting holes, and silkscreen.",
                builder_code=(
                    'b = CircuitBuilder("usbc_4layer_bench", "4-layer USB-C 5V and 3.3V bench power breakout", width_mm=48.0, height_mm=34.0)\n'
                    "b.set_4layer_stackup()\n"
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_status_led(b)\n"
                    'b.add_verified_part("J_OUT", "pin_header_1x4", value="5V/3V3 Out")\n'
                    'b.connect("VBUS_5V", ("J_OUT", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("3V3", ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    'b.add_silkscreen_label("BENCH PWR 4L", x_mm=24.0, y_mm=3.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "4layer", "mounting_holes"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_pwr_12v_mp1584_buck",
                mode="design",
                prompt="Design a 12V DC barrel input MP1584EN buck regulator board stepping down to 5V with 10uH inductor, feedback divider, and 3.3V LDO stage.",
                builder_code=(
                    'b = CircuitBuilder("mp1584_12v_to_5v_3v3", "12V DC MP1584EN buck to 5V and 3.3V", width_mm=54.0, height_mm=38.0)\n'
                    'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In")\n'
                    'b.add_verified_part("U_BUCK", "mp1584en_buck", value="MP1584EN")\n'
                    'b.add_verified_part("L1", "inductor_4x4", value="10uH")\n'
                    'b.add_verified_part("D_FW", "ss14_schottky", value="SS14")\n'
                    'b.add_verified_part("C_IN", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("C_BST", "capacitor_0603", value="100nF")\n'
                    'b.add_verified_part("C_5V", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k")\n'
                    'b.add_verified_part("R_FB2", "resistor_0603", value="7.5k")\n'
                    'b.add_verified_part("R_FREQ", "resistor_0603", value="100k")\n'
                    'b.connect("12V", ("J1", "VIN"), ("U_BUCK", "VIN"), ("U_BUCK", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                    'b.connect("SW_BUCK", ("U_BUCK", "SW"), ("L1", "1"), ("D_FW", "K"), ("C_BST", "1"))\n'
                    'b.connect("BST_NODE", ("U_BUCK", "BST"), ("C_BST", "2"))\n'
                    'b.connect("VBUS_5V", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("FB_NODE", ("U_BUCK", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                    'b.connect("FREQ_SET", ("U_BUCK", "FREQ"), ("R_FREQ", "1"))\n'
                    'b.connect("GND", ("J1", "GND"), ("U_BUCK", "GND"), ("D_FW", "A"), ("C_IN", "2"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), is_power=True, voltage_v=0.0)\n'
                    "add_ldo_3v3_stage(b)\n"
                    "add_status_led(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "power", "12v", "mp1584en", "buck"],
            ),
            # ------------------------------------------------------------------
            # 2. ESP32-C3 Wi-Fi/BLE Diverse Boards (16)
            # ------------------------------------------------------------------
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_sht30_qwiic",
                mode="design",
                prompt="Design a USB-C ESP32-C3 precision humidity and temperature monitor with SHT30 I2C sensor, Qwiic expansion port, and green status LED.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_sht30_qwiic", "ESP32-C3 SHT30 precision humidity node with Qwiic", width_mm=54.0, height_mm=38.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_SHT", "sht30_temp_hum", value="SHT30-DIS-B")\n'
                    'b.add_verified_part("C_SHT", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_SHT", "VDD"), ("U_SHT", "NRESET"), ("C_SHT", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_SHT", "VSS"), ("U_SHT", "ADDR"), ("C_SHT", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_SHT", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_SHT", "SCL"))\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "sht30", "qwiic", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_tmp102_reset",
                mode="design",
                prompt="Design a compact USB-C ESP32-C3 digital thermometer board with TMP102 I2C temperature sensor, tactile reset button, and red alert LED on GPIO2.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_tmp102_alert", "ESP32-C3 TMP102 thermometer with reset and alert LED", width_mm=52.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_TMP", "tmp102_temp", value="TMP102AIDRLR")\n'
                    'b.add_verified_part("C_TMP", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_TMP", "VPLUS"), ("C_TMP", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_TMP", "GND"), ("U_TMP", "ADD0"), ("C_TMP", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_TMP", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_TMP", "SCL"))\n'
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    'b.add_verified_part("R_ALERT", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_ALERT", "led_0603_red", value="Red LED")\n'
                    'b.connect("ALERT_DRV", ("U2", "GPIO2"), ("R_ALERT", "1"))\n'
                    'b.connect("ALERT_A", ("R_ALERT", "2"), ("D_ALERT", "A"))\n'
                    'b.connect("GND", ("D_ALERT", "K"), is_power=True, voltage_v=0.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "tmp102", "alert_led", "reset"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_mpu6050_imu",
                mode="design",
                prompt="Design a USB-C ESP32-C3 6-axis motion tracker with MPU6050 accelerometer/gyroscope over I2C, status LED, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_mpu6050_imu", "ESP32-C3 6-axis MPU6050 IMU tracker", width_mm=56.0, height_mm=38.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050")\n'
                    'b.add_verified_part("C_IMU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), ("C_IMU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_IMU", "GND"), ("U_IMU", "AD0"), ("C_IMU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_IMU", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_IMU", "SCL"))\n'
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "mpu6050", "imu", "mounting_holes"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_ina219_oled",
                mode="design",
                prompt="Design a USB-C ESP32-C3 power and current meter with INA219 I2C current monitor, SSD1306 OLED display header, and shunt sense header.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_ina219_oled", "ESP32-C3 INA219 power monitor with OLED", width_mm=58.0, height_mm=40.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_INA", "ina219_current", value="INA219AIDR")\n'
                    'b.add_verified_part("R_SHUNT", "resistor_0603", value="0.1")\n'
                    'b.add_verified_part("J_SENSE", "pin_header_1x4", value="Load Sense")\n'
                    'b.connect("3V3", ("U_INA", "VS"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_INA", "GND"), ("U_INA", "A0"), ("U_INA", "A1"), ("J_SENSE", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("SENSE_P", ("U_INA", "IN_P"), ("R_SHUNT", "1"), ("J_SENSE", "1"))\n'
                    'b.connect("SENSE_N", ("U_INA", "IN_N"), ("R_SHUNT", "2"), ("J_SENSE", "2"))\n'
                    'b.connect("VBUS_5V", ("J_SENSE", "3"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("I2C_SDA", ("U_INA", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_INA", "SCL"))\n'
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "ina219", "oled", "power_monitor"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_bh1750_light",
                mode="design",
                prompt="Design a USB-C ESP32-C3 ambient light sensor node with BH1750 I2C lux sensor, Qwiic connector, and green status LED.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_bh1750_lux", "ESP32-C3 BH1750 ambient light sensor node", width_mm=54.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_LUX", "bh1750_light", value="BH1750FVI")\n'
                    'b.add_verified_part("C_LUX", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_LUX", "VCC"), ("U_LUX", "DVI"), ("C_LUX", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_LUX", "GND"), ("U_LUX", "ADDR"), ("C_LUX", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_LUX", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_LUX", "SCL"))\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "bh1750", "light_sensor", "qwiic"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_ds18b20_1wire",
                mode="design",
                prompt="Design a USB-C ESP32-C3 1-Wire temperature logger with DS18B20 sensor, 4.7k pull-up resistor on GPIO2, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_ds18b20_1wire", "ESP32-C3 DS18B20 1-Wire temperature board", width_mm=52.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_DS", "ds18b20_temp", value="DS18B20")\n'
                    'b.add_verified_part("R_1W", "resistor_0603", value="4.7k")\n'
                    'b.connect("3V3", ("U_DS", "VDD"), ("R_1W", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("ONEWIRE_DQ", ("U2", "GPIO2"), ("U_DS", "DQ"), ("R_1W", "2"))\n'
                    'b.connect("GND", ("U_DS", "GND"), is_power=True, voltage_v=0.0)\n'
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "ds18b20", "onewire"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_buzzer_mosfet",
                mode="design",
                prompt="Design a USB-C ESP32-C3 audible alarm board with a 5V piezo buzzer driven by an AO3400A low-side N-MOSFET on GPIO2 and reset button.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_buzzer_alarm", "ESP32-C3 MOSFET-driven piezo buzzer alarm", width_mm=54.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    'add_nmos_low_side_driver(b, ctrl_net="BUZZ_CTRL", load_neg_net="BUZZ_NEG")\n'
                    'b.connect("BUZZ_CTRL", ("U2", "GPIO2"))\n'
                    'b.add_verified_part("BZ1", "buzzer_passive_5v", value="5V Buzzer")\n'
                    'b.connect("VBUS_5V", ("BZ1", "POS"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("BUZZ_NEG", ("BZ1", "NEG"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "buzzer", "mosfet"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_ws2812b_rgb",
                mode="design",
                prompt="Design a USB-C ESP32-C3 smart RGB status indicator board with a 5V WS2812B NeoPixel LED driven via GPIO2 and a 330-ohm series data resistor.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_ws2812b_rgb", "ESP32-C3 WS2812B NeoPixel smart indicator", width_mm=52.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_i2c_pullups(b)\n"
                    'b.add_verified_part("R_DIN", "resistor_0603", value="330")\n'
                    'b.add_verified_part("D_RGB", "ws2812b_rgb_led", value="WS2812B")\n'
                    'b.add_verified_part("C_RGB", "capacitor_0603", value="100nF")\n'
                    'b.connect("VBUS_5V", ("D_RGB", "VDD"), ("C_RGB", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("D_RGB", "VSS"), ("C_RGB", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RGB_GPIO", ("U2", "GPIO2"), ("R_DIN", "1"))\n'
                    'b.connect("RGB_DIN", ("R_DIN", "2"), ("D_RGB", "DIN"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "ws2812b", "rgb"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_drv8833_motor",
                mode="design",
                prompt="Design a USB-C ESP32-C3 mini robotics motor controller with a DRV8833 H-bridge motor driver powered by 5V, motor output header, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_drv8833_motor", "ESP32-C3 DRV8833 DC motor driver board", width_mm=58.0, height_mm=40.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_MOT", "drv8833_motor", value="DRV8833PWPR")\n'
                    'b.add_verified_part("C_VM", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("J_MOT", "pin_header_1x4", value="Motor A Out")\n'
                    'b.connect("VBUS_5V", ("U_MOT", "VM"), ("C_VM", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("3V3", ("U_MOT", "NSLEEP"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_MOT", "GND"), ("C_VM", "2"), ("J_MOT", "3"), ("J_MOT", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("MOT_IN1", ("U2", "GPIO2"), ("U_MOT", "AIN1"))\n'
                    'b.connect("I2C_SDA", ("U_MOT", "AIN2"))\n'
                    'b.connect("MOT_OUT1", ("U_MOT", "AOUT1"), ("J_MOT", "1"))\n'
                    'b.connect("MOT_OUT2", ("U_MOT", "AOUT2"), ("J_MOT", "2"))\n'
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "drv8833", "motor_driver"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_eeprom_datalogger",
                mode="design",
                prompt="Design a USB-C ESP32-C3 environmental data logger with BME280 sensor, AT24C256 I2C EEPROM memory, and Qwiic port.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_eeprom_logger", "ESP32-C3 BME280 and AT24C256 EEPROM logger", width_mm=58.0, height_mm=40.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_bme280_sensor(b)\n"
                    'b.add_verified_part("U_EEP", "at24c256_eeprom", value="AT24C256")\n'
                    'b.add_verified_part("C_EEP", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_EEP", "VCC"), ("C_EEP", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_EEP", "GND"), ("U_EEP", "A0"), ("U_EEP", "A1"), ("U_EEP", "WP"), ("C_EEP", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_EEP", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_EEP", "SCL"))\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "eeprom", "bme280", "datalogger"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32c3_industrial_hub_4l",
                mode="design",
                prompt="Design a 4-layer ESP32-C3 industrial sensor hub with BME280, OLED display header, Qwiic port, reset button, M3 mounting holes, and GND copper pour.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_hub_4layer", "4-layer ESP32-C3 sensor hub with OLED and Qwiic", width_mm=65.0, height_mm=45.0)\n'
                    "b.set_4layer_stackup()\n"
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_bme280_sensor(b)\n"
                    "add_oled_display_header(b)\n"
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    "add_status_led(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    'b.add_silkscreen_label("SENSOR HUB 4L", x_mm=32.5, y_mm=3.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "4layer", "oled", "qwiic", "bme280"],
            ),
            # ------------------------------------------------------------------
            # 3. Multi-MCU Architectures: ESP32-S3, STM32F103, RP2040, ATmega328P, ATtiny85 (12)
            # ------------------------------------------------------------------
            SyntheticSeedSpec(
                seed_id="exp_esp32s3_bme280_oled",
                mode="design",
                prompt="Design a USB-C ESP32-S3-WROOM-1 smart display board with native USB data lines, BME280 sensor, OLED header, and reset button.",
                builder_code=(
                    'b = CircuitBuilder("esp32s3_bme280_oled", "ESP32-S3 native USB sensor and OLED board", width_mm=64.0, height_mm=44.0)\n'
                    'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C USB2")\n'
                    'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k")\n'
                    'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k")\n'
                    'b.connect("VBUS_5V", ("J1", "VBUS"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                    'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "esp32_s3_wroom_1", value="ESP32-S3-WROOM-1")\n'
                    'b.add_verified_part("R_EN", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U2", "3V3"), ("R_EN", "1"), ("C_MCU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "GND"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"))\n'
                    'b.connect("USB_DP", ("J1", "DP"), ("U2", "GPIO20_USB_DP"))\n'
                    'b.connect("USB_DN", ("J1", "DN"), ("U2", "GPIO19_USB_DN"))\n'
                    'b.connect("I2C_SDA", ("U2", "GPIO8_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "GPIO9_SCL"))\n'
                    "add_bme280_sensor(b)\n"
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32s3", "usb2", "bme280", "oled"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_esp32s3_imu_qwiic_4l",
                mode="design",
                prompt="Design a 4-layer ESP32-S3 flight/motion telemetry board with MPU6050 IMU, Qwiic expansion port, WS2812B RGB LED, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("esp32s3_imu_4layer", "4-layer ESP32-S3 MPU6050 telemetry board", width_mm=65.0, height_mm=45.0)\n'
                    "b.set_4layer_stackup()\n"
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "esp32_s3_wroom_1", value="ESP32-S3-WROOM-1")\n'
                    'b.add_verified_part("R_EN", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U2", "3V3"), ("R_EN", "1"), ("C_MCU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "GND"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"))\n'
                    'b.connect("I2C_SDA", ("U2", "GPIO8_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "GPIO9_SCL"))\n'
                    'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050")\n'
                    'b.connect("3V3", ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_IMU", "GND"), ("U_IMU", "AD0"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_IMU", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_IMU", "SCL"))\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32s3", "mpu6050", "4layer", "qwiic"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_stm32f103_dev_swd",
                mode="design",
                prompt="Design a USB-C STM32F103C8T6 Cortex-M3 development board with 3.3V LDO, 4-pin SWD debug header, reset button, and green status LED.",
                builder_code=(
                    'b = CircuitBuilder("stm32f103_swd_dev", "STM32F103C8T6 USB-C dev board with SWD header", width_mm=56.0, height_mm=38.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.add_verified_part("J_SWD", "pin_header_1x4", value="SWD Debug")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), ("C_MCU", "1"), ("J_SWD", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), ("C_MCU", "2"), ("J_SWD", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.connect("SWDIO", ("U2", "SWDIO"), ("J_SWD", "2"))\n'
                    'b.connect("SWCLK", ("U2", "SWCLK"), ("J_SWD", "3"))\n'
                    'add_reset_button(b, target_net="STM_NRST")\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "swd", "devboard"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_stm32f103_bme280_qwiic",
                mode="design",
                prompt="Design a USB-C STM32F103C8T6 sensor controller with BME280 I2C sensor, Qwiic expansion port, SWD debug header, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("stm32f103_bme280_qwiic", "STM32F103C8T6 BME280 and Qwiic sensor board", width_mm=60.0, height_mm=42.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), ("C_MCU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.connect("I2C_SDA", ("U2", "PB7_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "PB6_SCL"))\n'
                    "add_bme280_sensor(b)\n"
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "bme280", "qwiic", "mounting_holes"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_stm32f103_can_bus",
                mode="design",
                prompt="Design a USB-C STM32F103C8T6 CAN bus node with a 5V TJA1050 CAN transceiver, 120-ohm termination resistor, 4-pin CAN header, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("stm32_can_node", "STM32F103C8T6 TJA1050 CAN bus transceiver node", width_mm=60.0, height_mm=42.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("U_CAN", "tja1050_can", value="TJA1050T")\n'
                    'b.add_verified_part("R_TERM", "resistor_0603", value="120")\n'
                    'b.add_verified_part("J_CAN", "pin_header_1x4", value="CAN Bus")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("VBUS_5V", ("U_CAN", "VCC"), ("J_CAN", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), ("U_CAN", "GND"), ("U_CAN", "S"), ("J_CAN", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.connect("CAN_TX", ("U2", "PA12_CAN_TX"), ("U_CAN", "TXD"))\n'
                    'b.connect("CAN_RX", ("U2", "PA11_CAN_RX"), ("U_CAN", "RXD"))\n'
                    'b.connect("CANH", ("U_CAN", "CANH"), ("R_TERM", "1"), ("J_CAN", "2"))\n'
                    'b.connect("CANL", ("U_CAN", "CANL"), ("R_TERM", "2"), ("J_CAN", "3"))\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "can_bus", "tja1050"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_rp2040_qspi_crystal",
                mode="design",
                prompt="Design a USB-C RP2040 microcontroller board with 3.3V LDO, 12MHz crystal, W25Q128 QSPI flash memory, reset button, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("rp2040_qspi_core", "RP2040 USB-C board with 12MHz crystal and W25Q128 flash", width_mm=64.0, height_mm=44.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "rp2040", value="RP2040")\n'
                    'b.add_verified_part("Y1", "crystal_12mhz_4p", value="12MHz")\n'
                    'b.add_verified_part("U_FLASH", "w25q128_flash", value="W25Q128JV")\n'
                    'b.add_verified_part("R_RUN", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_CORE", "capacitor_0603", value="1uF")\n'
                    'b.connect("3V3", ("U2", "IOVDD"), ("U2", "ADC_AVDD"), ("U2", "VREG_IN"), ("U2", "USB_VDD"), ("U_FLASH", "VCC"), ("R_RUN", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("1V1_CORE", ("U2", "VREG_VOUT"), ("U2", "DVDD_1"), ("U2", "DVDD_2"), ("C_CORE", "1"), is_power=True, voltage_v=1.1)\n'
                    'b.connect("GND", ("U2", "GND"), ("Y1", "GND1"), ("Y1", "GND2"), ("U_FLASH", "GND"), ("C_CORE", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RP_RUN", ("U2", "RUN"), ("R_RUN", "2"))\n'
                    'b.connect("XIN", ("U2", "XIN"), ("Y1", "X1"))\n'
                    'b.connect("XOUT", ("U2", "XOUT"), ("Y1", "X2"))\n'
                    'b.connect("QSPI_CS", ("U2", "QSPI_SS_N"), ("U_FLASH", "CS"))\n'
                    'b.connect("QSPI_CLK", ("U2", "QSPI_SCLK"), ("U_FLASH", "CLK"))\n'
                    'b.connect("QSPI_MOSI", ("U2", "QSPI_SD0"), ("U_FLASH", "DI_MOSI"))\n'
                    'b.connect("QSPI_MISO", ("U2", "QSPI_SD1"), ("U_FLASH", "DO_MISO"))\n'
                    'add_reset_button(b, target_net="RP_RUN")\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "rp2040", "crystal", "qspi_flash"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_atmega328p_ch340_arduino",
                mode="design",
                prompt="Design an Arduino-compatible 5V USB-C ATmega328P board with CH340C USB-to-UART bridge, reset button, and green status LED.",
                builder_code=(
                    'b = CircuitBuilder("atmega328p_ch340_5v", "5V USB-C ATmega328P board with CH340C bridge", width_mm=60.0, height_mm=40.0)\n'
                    'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C USB2")\n'
                    'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k")\n'
                    'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k")\n'
                    'b.add_verified_part("U_USB", "ch340c_usb_uart", value="CH340C")\n'
                    'b.add_verified_part("U_MCU", "atmega328p_au", value="ATmega328P-AU")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_V3", "capacitor_0603", value="100nF")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.connect("VBUS_5V", ("J1", "VBUS"), ("U_USB", "VCC"), ("U_MCU", "VCC"), ("R_RST", "1"), ("C_MCU", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), ("U_USB", "GND"), ("U_MCU", "GND"), ("C_V3", "2"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                    'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                    'b.connect("USB_DP", ("J1", "DP"), ("U_USB", "UD_P"))\n'
                    'b.connect("USB_DN", ("J1", "DN"), ("U_USB", "UD_N"))\n'
                    'b.connect("CH340_V3", ("U_USB", "V3"), ("C_V3", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("UART_TX", ("U_MCU", "PD1_TX"), ("U_USB", "RXD"))\n'
                    'b.connect("UART_RX", ("U_MCU", "PD0_RX"), ("U_USB", "TXD"))\n'
                    'b.connect("MCU_RST", ("U_MCU", "RESET"), ("R_RST", "2"))\n'
                    'add_reset_button(b, target_net="MCU_RST")\n'
                    'add_status_led(b, drive_net="VBUS_5V")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "atmega328p", "ch340c", "arduino", "uart"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_attiny85_tmp102_mini",
                mode="design",
                prompt="Design an ultra-compact USB-C ATtiny85 board with 3.3V LDO, TMP102 I2C temperature sensor, and red indicator LED.",
                builder_code=(
                    'b = CircuitBuilder("attiny85_tmp102_mini", "Ultra-compact ATtiny85 TMP102 sensor board", width_mm=46.0, height_mm=32.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "attiny85_su", value="ATtiny85-20SU")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("U_TMP", "tmp102_temp", value="TMP102")\n'
                    'b.add_verified_part("R_LED", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_RED", "led_0603_red", value="Red LED")\n'
                    'b.connect("3V3", ("U2", "VCC"), ("R_RST", "1"), ("U_TMP", "VPLUS"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "GND"), ("U_TMP", "GND"), ("U_TMP", "ADD0"), ("D_RED", "K"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("ATTINY_RST", ("U2", "PB5_RESET"), ("R_RST", "2"))\n'
                    'b.connect("I2C_SDA", ("U2", "PB0_SDA"), ("U_TMP", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "PB2_SCL"), ("U_TMP", "SCL"))\n'
                    'b.connect("LED_DRV", ("U2", "PB1"), ("R_LED", "1"))\n'
                    'b.connect("LED_A", ("R_LED", "2"), ("D_RED", "A"))\n'
                    "add_i2c_pullups(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "attiny85", "tmp102", "compact"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_cp2102n_usb_uart_dongle",
                mode="design",
                prompt="Design a USB-C to 3.3V UART programmer dongle using CP2102N, USBLC6 ESD protection, 4-pin UART header, and green power LED.",
                builder_code=(
                    'b = CircuitBuilder("cp2102n_usbc_uart", "USB-C CP2102N 3.3V UART programmer dongle", width_mm=48.0, height_mm=32.0)\n'
                    'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C USB2")\n'
                    'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k")\n'
                    'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k")\n'
                    'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6")\n'
                    'b.add_verified_part("U_UART", "cp2102n_usb_uart", value="CP2102N")\n'
                    'b.add_verified_part("C_VDD", "capacitor_0603", value="1uF")\n'
                    'b.add_verified_part("J_UART", "pin_header_1x4", value="3V3/TX/RX/GND")\n'
                    'b.connect("VBUS_5V", ("J1", "VBUS"), ("U_ESD", "VBUS"), ("U_UART", "VBUS"), ("U_UART", "VREGIN"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("3V3", ("U_UART", "VDD"), ("C_VDD", "1"), ("J_UART", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), ("U_ESD", "GND"), ("U_UART", "GND"), ("C_VDD", "2"), ("J_UART", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                    'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                    'b.connect("USB_DP", ("J1", "DP"), ("U_ESD", "IO1_DP"), ("U_UART", "D_P"))\n'
                    'b.connect("USB_DN", ("J1", "DN"), ("U_ESD", "IO2_DN"), ("U_UART", "D_N"))\n'
                    'b.connect("UART_TX", ("U_UART", "TXD"), ("J_UART", "2"))\n'
                    'b.connect("UART_RX", ("U_UART", "RXD"), ("J_UART", "3"))\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "cp2102n", "uart", "esd", "programmer"],
            ),
            # ------------------------------------------------------------------
            # 4. Standalone Sensor, Analog & Industrial Breakouts (8)
            # ------------------------------------------------------------------
            SyntheticSeedSpec(
                seed_id="exp_brk_lm358_opamp_buffer",
                mode="design",
                prompt="Design a 5V USB-C LM358 dual op-amp unity-gain analog sensor buffer breakout with a 4-pin analog I/O header and decoupling capacitor.",
                builder_code=(
                    'b = CircuitBuilder("lm358_analog_buffer", "5V USB-C LM358 dual op-amp buffer breakout", width_mm=46.0, height_mm=32.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U_AMP", "lm358_opamp", value="LM358DR")\n'
                    'b.add_verified_part("C_AMP", "capacitor_0603", value="100nF")\n'
                    'b.add_verified_part("J_IO", "pin_header_1x4", value="IN1/OUT1/IN2/OUT2")\n'
                    'b.connect("VBUS_5V", ("U_AMP", "VCC"), ("C_AMP", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U_AMP", "GND"), ("C_AMP", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("AIN1", ("U_AMP", "IN1_P"), ("J_IO", "1"))\n'
                    'b.connect("AOUT1", ("U_AMP", "OUT1"), ("U_AMP", "IN1_N"), ("J_IO", "2"))\n'
                    'b.connect("AIN2", ("U_AMP", "IN2_P"), ("J_IO", "3"))\n'
                    'b.connect("AOUT2", ("U_AMP", "OUT2"), ("U_AMP", "IN2_N"), ("J_IO", "4"))\n'
                    'add_status_led(b, drive_net="VBUS_5V")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "analog", "lm358", "opamp", "breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_max485_rs485",
                mode="design",
                prompt="Design a 5V USB-C MAX485 RS-485 industrial transceiver breakout with 120-ohm bus terminator, logic header, and RS-485 bus header.",
                builder_code=(
                    'b = CircuitBuilder("max485_rs485_breakout", "5V USB-C MAX485 RS-485 industrial breakout", width_mm=48.0, height_mm=34.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U_485", "max485_rs485", value="MAX485ESA")\n'
                    'b.add_verified_part("R_TERM", "resistor_0603", value="120")\n'
                    'b.add_verified_part("J_LOGIC", "pin_header_1x4", value="RO/DE/DI/GND")\n'
                    'b.add_verified_part("J_BUS", "pin_header_1x4", value="5V/A/B/GND")\n'
                    'b.connect("VBUS_5V", ("U_485", "VCC"), ("J_BUS", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U_485", "GND"), ("J_LOGIC", "4"), ("J_BUS", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RS_RO", ("U_485", "RO"), ("J_LOGIC", "1"))\n'
                    'b.connect("RS_DIR", ("U_485", "DE"), ("U_485", "RE_N"), ("J_LOGIC", "2"))\n'
                    'b.connect("RS_DI", ("U_485", "DI"), ("J_LOGIC", "3"))\n'
                    'b.connect("RS485_A", ("U_485", "A"), ("R_TERM", "1"), ("J_BUS", "2"))\n'
                    'b.connect("RS485_B", ("U_485", "B"), ("R_TERM", "2"), ("J_BUS", "3"))\n'
                    'add_status_led(b, drive_net="VBUS_5V")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "rs485", "max485", "industrial", "breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_sht30_bh1750_qwiic",
                mode="design",
                prompt="Design a standalone Qwiic dual environmental sensor breakout combining SHT30 temperature/humidity and BH1750 ambient light sensors with I2C pull-ups and M3 holes.",
                builder_code=(
                    'b = CircuitBuilder("qwiic_sht30_bh1750", "Qwiic SHT30 + BH1750 dual sensor breakout", width_mm=44.0, height_mm=32.0)\n'
                    "add_qwiic_i2c_port(b)\n"
                    'b.add_verified_part("U_SHT", "sht30_temp_hum", value="SHT30")\n'
                    'b.add_verified_part("U_LUX", "bh1750_light", value="BH1750")\n'
                    'b.add_verified_part("C1", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_SHT", "VDD"), ("U_SHT", "NRESET"), ("U_LUX", "VCC"), ("U_LUX", "DVI"), ("C1", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_SHT", "VSS"), ("U_SHT", "ADDR"), ("U_LUX", "GND"), ("U_LUX", "ADDR"), ("C1", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_SHT", "SDA"), ("U_LUX", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_SHT", "SCL"), ("U_LUX", "SCL"))\n'
                    "add_i2c_pullups(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.0)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "qwiic", "sht30", "bh1750", "sensor_breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_mpu6050_qwiic",
                mode="design",
                prompt="Design a compact Qwiic MPU6050 6-axis IMU breakout board with I2C pull-up resistors, decoupling capacitor, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("qwiic_mpu6050_breakout", "Qwiic MPU6050 6-axis IMU breakout", width_mm=40.0, height_mm=30.0)\n'
                    "add_qwiic_i2c_port(b)\n"
                    'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050")\n'
                    'b.add_verified_part("C_IMU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), ("C_IMU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_IMU", "GND"), ("U_IMU", "AD0"), ("C_IMU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_IMU", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_IMU", "SCL"))\n'
                    "add_i2c_pullups(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.0)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "qwiic", "mpu6050", "imu", "sensor_breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_ina219_qwiic",
                mode="design",
                prompt="Design a Qwiic INA219 high-side DC current and voltage monitor breakout with 0.1-ohm shunt resistor and 4-pin sense header.",
                builder_code=(
                    'b = CircuitBuilder("qwiic_ina219_breakout", "Qwiic INA219 current monitor breakout", width_mm=42.0, height_mm=30.0)\n'
                    "add_qwiic_i2c_port(b)\n"
                    'b.add_verified_part("U_INA", "ina219_current", value="INA219")\n'
                    'b.add_verified_part("R_SHUNT", "resistor_0603", value="0.1")\n'
                    'b.add_verified_part("J_SENSE", "pin_header_1x4", value="IN+/IN-/3V3/GND")\n'
                    'b.connect("3V3", ("U_INA", "VS"), ("J_SENSE", "3"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_INA", "GND"), ("U_INA", "A0"), ("U_INA", "A1"), ("J_SENSE", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("SENSE_P", ("U_INA", "IN_P"), ("R_SHUNT", "1"), ("J_SENSE", "1"))\n'
                    'b.connect("SENSE_N", ("U_INA", "IN_N"), ("R_SHUNT", "2"), ("J_SENSE", "2"))\n'
                    'b.connect("I2C_SDA", ("U_INA", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_INA", "SCL"))\n'
                    "add_i2c_pullups(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "qwiic", "ina219", "current_sensor", "sensor_breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_bme280_qwiic",
                mode="design",
                prompt="Design a tiny Qwiic BME280 barometer, temperature, and humidity breakout board with 4.7k I2C pull-ups and green power LED.",
                builder_code=(
                    'b = CircuitBuilder("qwiic_bme280_breakout", "Qwiic BME280 environmental breakout", width_mm=38.0, height_mm=28.0)\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_bme280_sensor(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "qwiic", "bme280", "sensor_breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_sd_card_spi",
                mode="design",
                prompt="Design a USB-C 3.3V microSD card SPI breakout board with 4-pin SPI header, decoupling capacitor, and green power LED.",
                builder_code=(
                    'b = CircuitBuilder("usbc_sd_card_spi", "3.3V microSD card SPI breakout", width_mm=48.0, height_mm=34.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("J_SD", "sd_card_slot", value="microSD")\n'
                    'b.add_verified_part("C_SD", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("J_SPI", "pin_header_1x4", value="CS/MOSI/SCK/MISO")\n'
                    'b.connect("3V3", ("J_SD", "VDD"), ("C_SD", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_SD", "GND"), ("C_SD", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("SPI_CS", ("J_SD", "CS"), ("J_SPI", "1"))\n'
                    'b.connect("SPI_MOSI", ("J_SD", "MOSI"), ("J_SPI", "2"))\n'
                    'b.connect("SPI_SCK", ("J_SD", "SCK"), ("J_SPI", "3"))\n'
                    'b.connect("SPI_MISO", ("J_SD", "MISO"), ("J_SPI", "4"))\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "sd_card", "spi", "breakout"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_brk_tja1050_can",
                mode="design",
                prompt="Design a standalone 5V USB-C TJA1050 CAN bus transceiver breakout with 120-ohm termination resistor and 4-pin logic/bus headers.",
                builder_code=(
                    'b = CircuitBuilder("tja1050_can_breakout", "5V USB-C TJA1050 CAN bus breakout", width_mm=48.0, height_mm=34.0)\n'
                    "add_usbc_power_input(b)\n"
                    'b.add_verified_part("U_CAN", "tja1050_can", value="TJA1050T")\n'
                    'b.add_verified_part("R_TERM", "resistor_0603", value="120")\n'
                    'b.add_verified_part("J_CAN", "pin_header_1x4", value="TX/RX/CANH/CANL")\n'
                    'b.connect("VBUS_5V", ("U_CAN", "VCC"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U_CAN", "GND"), ("U_CAN", "S"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("CAN_TX", ("U_CAN", "TXD"), ("J_CAN", "1"))\n'
                    'b.connect("CAN_RX", ("U_CAN", "RXD"), ("J_CAN", "2"))\n'
                    'b.connect("CANH", ("U_CAN", "CANH"), ("R_TERM", "1"), ("J_CAN", "3"))\n'
                    'b.connect("CANL", ("U_CAN", "CANL"), ("R_TERM", "2"), ("J_CAN", "4"))\n'
                    'add_status_led(b, drive_net="VBUS_5V")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "can_bus", "tja1050", "breakout"],
            ),
        ]
    )

    # ------------------------------------------------------------------
    # 5. Verified Hardware Edit Pairs (16 rich multi-domain edits!)
    # ------------------------------------------------------------------
    base_esp32_bme = (
        'b = CircuitBuilder("edit_esp32_bme", "ESP32-C3 BME280 sensor board", width_mm=56.0, height_mm=40.0)\n'
        "add_usbc_power_input(b)\n"
        "add_ldo_3v3_stage(b)\n"
        "add_esp32_c3_core(b)\n"
        "add_bme280_sensor(b)\n"
        "add_i2c_pullups(b)\n"
        "ir = b.build()\n"
    )
    base_usbc_ldo = (
        'b = CircuitBuilder("edit_usbc_ldo", "USB-C 5V to 3.3V power breakout", width_mm=46.0, height_mm=32.0)\n'
        "add_usbc_power_input(b)\n"
        "add_ldo_3v3_stage(b)\n"
        "ir = b.build()\n"
    )
    base_esp32_core = (
        'b = CircuitBuilder("edit_esp32_core", "ESP32-C3 USB-C controller", width_mm=56.0, height_mm=38.0)\n'
        "add_usbc_power_input(b)\n"
        "add_ldo_3v3_stage(b)\n"
        "add_esp32_c3_core(b)\n"
        "add_i2c_pullups(b)\n"
        "ir = b.build()\n"
    )

    seeds.extend(
        [
            SyntheticSeedSpec(
                seed_id="exp_edit_add_oled_hdr",
                mode="edit",
                prompt="Add a 4-pin SSD1306 I2C OLED display header connected to 3V3, GND, I2C_SDA, and I2C_SCL.",
                base_code=base_esp32_bme,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    "add_oled_display_header(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "oled"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_red_alert_led",
                mode="edit",
                prompt="Add a red 0603 alert LED driven by ESP32-C3 GPIO2 through a 1k current-limiting resistor.",
                base_code=base_esp32_bme,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("R_ALERT", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_ALERT", "led_0603_red", value="Red Alert LED")\n'
                    'b.connect("ALERT_DRV", ("U2", "GPIO2"), ("R_ALERT", "1"))\n'
                    'b.connect("ALERT_A", ("R_ALERT", "2"), ("D_ALERT", "A"))\n'
                    'b.connect("GND", ("D_ALERT", "K"), is_power=True, voltage_v=0.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "alert_led"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_upgrade_4layer_pour",
                mode="edit",
                prompt="Upgrade this board to a 4-layer stackup with a bottom GND copper pour and silkscreen revision label.",
                base_code=base_esp32_bme,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    "b.set_4layer_stackup()\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    'b.add_silkscreen_label("REV 2.0 4L", x_mm=28.0, y_mm=3.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "4layer", "copper_pour"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_reset_and_led",
                mode="edit",
                prompt="Add both a tactile reset button on ESP_EN and a green 3.3V power status LED.",
                base_code=base_esp32_bme,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    "add_reset_button(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "multi_part", "reset", "led"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_mounting_and_header",
                mode="edit",
                prompt="Add a 4-pin 3.3V/GND output header and four M3 corner mounting holes.",
                base_code=base_usbc_ldo,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out")\n'
                    'b.connect("3V3", ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "header", "mounting_holes"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_eeprom",
                mode="edit",
                prompt="Add an AT24C256 I2C EEPROM chip on the existing I2C_SDA and I2C_SCL bus with 100nF decoupling.",
                base_code=base_esp32_bme,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("U_EEP", "at24c256_eeprom", value="AT24C256")\n'
                    'b.add_verified_part("C_EEP", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_EEP", "VCC"), ("C_EEP", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_EEP", "GND"), ("U_EEP", "A0"), ("U_EEP", "A1"), ("U_EEP", "WP"), ("C_EEP", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_EEP", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_EEP", "SCL"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "eeprom", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_bh1750_lux",
                mode="edit",
                prompt="Add a BH1750 ambient light sensor on the existing I2C bus.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("U_LUX", "bh1750_light", value="BH1750")\n'
                    'b.connect("3V3", ("U_LUX", "VCC"), ("U_LUX", "DVI"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_LUX", "GND"), ("U_LUX", "ADDR"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_LUX", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_LUX", "SCL"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "bh1750", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_tmp102",
                mode="edit",
                prompt="Add a TMP102 I2C temperature sensor to the board.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("U_TMP", "tmp102_temp", value="TMP102")\n'
                    'b.connect("3V3", ("U_TMP", "VPLUS"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_TMP", "GND"), ("U_TMP", "ADD0"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_TMP", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_TMP", "SCL"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "tmp102", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_mosfet_driver",
                mode="edit",
                prompt="Add a low-side AO3400A N-MOSFET output driver controlled by GPIO2.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'add_nmos_low_side_driver(b, ctrl_net="GPIO2_DRV", load_neg_net="LOAD_NEG")\n'
                    'b.connect("GPIO2_DRV", ("U2", "GPIO2"))\n'
                    'b.add_verified_part("R_LOAD", "resistor_0603", value="330")\n'
                    'b.add_verified_part("D_LOAD", "led_0603_red")\n'
                    'b.connect("3V3", ("R_LOAD", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("LOAD_A", ("R_LOAD", "2"), ("D_LOAD", "A"))\n'
                    'b.connect("LOAD_NEG", ("D_LOAD", "K"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "mosfet", "driver"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_ws2812b",
                mode="edit",
                prompt="Add a 5V WS2812B RGB NeoPixel LED driven by GPIO2 through a 330-ohm resistor.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("R_DIN", "resistor_0603", value="330")\n'
                    'b.add_verified_part("D_RGB", "ws2812b_rgb_led", value="WS2812B")\n'
                    'b.connect("VBUS_5V", ("D_RGB", "VDD"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("D_RGB", "VSS"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RGB_DRV", ("U2", "GPIO2"), ("R_DIN", "1"))\n'
                    'b.connect("RGB_DIN", ("R_DIN", "2"), ("D_RGB", "DIN"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "ws2812b", "rgb"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_blue_led",
                mode="edit",
                prompt="Add a blue 3.3V indicator LED with a 1k current-limiting resistor.",
                base_code=base_usbc_ldo,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("R_BLU", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_BLU", "led_0603_blue", value="Blue LED")\n'
                    'b.connect("3V3", ("R_BLU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("BLU_A", ("R_BLU", "2"), ("D_BLU", "A"))\n'
                    'b.connect("GND", ("D_BLU", "K"), is_power=True, voltage_v=0.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "led", "blue"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_dual_pours",
                mode="edit",
                prompt="Add a bottom GND copper pour and a top 3V3 copper pour to reduce rail impedance.",
                base_code=base_usbc_ldo,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    'b.add_copper_pour("3V3", layer="F.Cu")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "copper_pour"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_sht30",
                mode="edit",
                prompt="Add an SHT30 precision humidity and temperature sensor on the I2C bus.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("U_SHT", "sht30_temp_hum", value="SHT30")\n'
                    'b.connect("3V3", ("U_SHT", "VDD"), ("U_SHT", "NRESET"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_SHT", "VSS"), ("U_SHT", "ADDR"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_SHT", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_SHT", "SCL"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "sht30", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_mpu6050",
                mode="edit",
                prompt="Add an MPU6050 6-axis IMU sensor on the I2C bus.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050")\n'
                    'b.connect("3V3", ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_IMU", "GND"), ("U_IMU", "AD0"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_IMU", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_IMU", "SCL"))\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "mpu6050", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_bme280",
                mode="edit",
                prompt="Add a Bosch BME280 environmental sensor on the I2C bus.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    "add_bme280_sensor(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "bme280", "i2c"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_edit_add_qwiic_port",
                mode="edit",
                prompt="Add a 4-pin Qwiic/STEMMA QT I2C expansion connector.",
                base_code=base_esp32_core,
                builder_code=(
                    "b = CircuitBuilder.from_ir(existing_ir)\n"
                    "add_qwiic_i2c_port(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "edit", "qwiic"],
            ),
            # ------------------------------------------------------------------
            # 6. Multi-Subsystem Complete Products (10)
            # ------------------------------------------------------------------
            SyntheticSeedSpec(
                seed_id="exp_prod_weather_station_oled",
                mode="design",
                prompt="Design a USB-C ESP32-C3 weather station with BME280 pressure/temp sensor, BH1750 light sensor, SSD1306 OLED display, reset button, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_weather_station", "ESP32-C3 BME280 + BH1750 + OLED weather station", width_mm=64.0, height_mm=44.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_bme280_sensor(b)\n"
                    'b.add_verified_part("U_LUX", "bh1750_light", value="BH1750")\n'
                    'b.connect("3V3", ("U_LUX", "VCC"), ("U_LUX", "DVI"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_LUX", "GND"), ("U_LUX", "ADDR"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_LUX", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_LUX", "SCL"))\n'
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "weather_station", "bme280", "bh1750", "oled"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_esp32c3_rs485_modbus",
                mode="design",
                prompt="Design a USB-C STM32F103 RS-485 Modbus industrial gateway with MAX485 transceiver, 120-ohm bus terminator, 4-pin bus header, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("stm32_rs485_modbus", "STM32F103 MAX485 RS-485 Modbus gateway", width_mm=60.0, height_mm=42.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.add_verified_part("U_485", "max485_rs485", value="MAX485ESA")\n'
                    'b.add_verified_part("R_TERM", "resistor_0603", value="120")\n'
                    'b.add_verified_part("J_BUS", "pin_header_1x4", value="5V/A/B/GND")\n'
                    'b.connect("VBUS_5V", ("U_485", "VCC"), ("J_BUS", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U_485", "GND"), ("J_BUS", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RS_TX", ("U2", "PA9_TX"), ("U_485", "DI"))\n'
                    'b.connect("RS_RX", ("U2", "PA10_RX"), ("U_485", "RO"))\n'
                    'b.connect("RS_DIR", ("U2", "PB7_SDA"), ("U_485", "DE"), ("U_485", "RE_N"))\n'
                    'b.connect("RS485_A", ("U_485", "A"), ("R_TERM", "1"), ("J_BUS", "2"))\n'
                    'b.connect("RS485_B", ("U_485", "B"), ("R_TERM", "2"), ("J_BUS", "3"))\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "rs485", "modbus", "industrial"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_esp32c3_sht30_oled",
                mode="design",
                prompt="Design a USB-C ESP32-C3 greenhouse monitor with SHT30 humidity/temp sensor, SSD1306 OLED screen, status LED, and GND copper pour.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_greenhouse_oled", "ESP32-C3 SHT30 and OLED greenhouse monitor", width_mm=60.0, height_mm=40.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    'b.add_verified_part("U_SHT", "sht30_temp_hum", value="SHT30")\n'
                    'b.connect("3V3", ("U_SHT", "VDD"), ("U_SHT", "NRESET"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_SHT", "VSS"), ("U_SHT", "ADDR"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_SHT", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_SHT", "SCL"))\n'
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "sht30", "oled", "greenhouse"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_12v_esp32_mosfet_ctrl",
                mode="design",
                prompt="Design a 12V DC barrel-powered ESP32-C3 industrial actuator board with 5V/3.3V regulation, reverse-polarity SS14 diode, AO3400A MOSFET driver, and M3 mounting holes.",
                builder_code=(
                    'b = CircuitBuilder("dc12v_esp32_mosfet", "12V DC ESP32-C3 industrial MOSFET controller", width_mm=64.0, height_mm=44.0)\n'
                    'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In")\n'
                    'b.add_verified_part("D_PROT", "ss14_schottky", value="SS14")\n'
                    'b.add_verified_part("U_5V", "ams1117_5v0", value="AMS1117-5.0")\n'
                    'b.add_verified_part("C_12V", "capacitor_0603", value="10uF")\n'
                    'b.add_verified_part("C_5V", "capacitor_0603", value="10uF")\n'
                    'b.connect("VIN_RAW", ("J1", "VIN"), ("D_PROT", "A"))\n'
                    'b.connect("12V_PROT", ("D_PROT", "K"), ("U_5V", "VIN"), ("C_12V", "1"), is_power=True, voltage_v=12.0)\n'
                    'b.connect("VBUS_5V", ("U_5V", "VOUT"), ("U_5V", "VOUT_TAB"), ("C_5V", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("J1", "GND"), ("U_5V", "GND"), ("C_12V", "2"), ("C_5V", "2"), is_power=True, voltage_v=0.0)\n'
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_i2c_pullups(b)\n"
                    'add_nmos_low_side_driver(b, ctrl_net="OUT_CTRL", load_neg_net="LOAD_NEG")\n'
                    'b.connect("OUT_CTRL", ("U2", "GPIO2"))\n'
                    'b.add_verified_part("J_LOAD", "pin_header_1x4", value="12V/LOAD/GND")\n'
                    'b.connect("12V_PROT", ("J_LOAD", "1"), is_power=True, voltage_v=12.0)\n'
                    'b.connect("LOAD_NEG", ("J_LOAD", "2"))\n'
                    'b.connect("GND", ("J_LOAD", "3"), ("J_LOAD", "4"), is_power=True, voltage_v=0.0)\n'
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "12v", "esp32c3", "mosfet", "industrial"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_esp32s3_ina219_qwiic",
                mode="design",
                prompt="Design a USB-C ESP32-S3 smart battery/load monitor with INA219 current sensor, 0.1-ohm shunt, Qwiic expansion port, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("esp32s3_ina219_qwiic", "ESP32-S3 INA219 current monitor with Qwiic", width_mm=62.0, height_mm=42.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "esp32_s3_wroom_1", value="ESP32-S3-WROOM-1")\n'
                    'b.add_verified_part("R_EN", "resistor_0603", value="10k")\n'
                    'b.connect("3V3", ("U2", "3V3"), ("R_EN", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "GND"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"))\n'
                    'b.connect("I2C_SDA", ("U2", "GPIO8_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "GPIO9_SCL"))\n'
                    'b.add_verified_part("U_INA", "ina219_current", value="INA219")\n'
                    'b.add_verified_part("R_SHUNT", "resistor_0603", value="0.1")\n'
                    'b.add_verified_part("J_LOAD", "pin_header_1x4", value="BAT/LOAD")\n'
                    'b.connect("3V3", ("U_INA", "VS"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_INA", "GND"), ("U_INA", "A0"), ("U_INA", "A1"), ("J_LOAD", "3"), ("J_LOAD", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("SENSE_P", ("U_INA", "IN_P"), ("R_SHUNT", "1"), ("J_LOAD", "1"))\n'
                    'b.connect("SENSE_N", ("U_INA", "IN_N"), ("R_SHUNT", "2"), ("J_LOAD", "2"))\n'
                    'b.connect("I2C_SDA", ("U_INA", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_INA", "SCL"))\n'
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32s3", "ina219", "qwiic"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_stm32_imu_oled",
                mode="design",
                prompt="Design a USB-C STM32F103C8T6 digital level and motion display with MPU6050 6-axis IMU, SSD1306 OLED header, and reset button.",
                builder_code=(
                    'b = CircuitBuilder("stm32_imu_oled", "STM32F103 MPU6050 digital level with OLED", width_mm=60.0, height_mm=42.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.connect("I2C_SDA", ("U2", "PB7_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "PB6_SCL"))\n'
                    'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050")\n'
                    'b.connect("3V3", ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_IMU", "GND"), ("U_IMU", "AD0"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("I2C_SDA", ("U_IMU", "SDA"))\n'
                    'b.connect("I2C_SCL", ("U_IMU", "SCL"))\n'
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    'add_reset_button(b, target_net="STM_NRST")\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "mpu6050", "oled"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_rp2040_bme280_qwiic",
                mode="design",
                prompt="Design a USB-C RP2040 environmental sensor board with 12MHz crystal, W25Q128 flash, BME280 sensor, Qwiic connector, and I2C pull-ups.",
                builder_code=(
                    'b = CircuitBuilder("rp2040_bme280_qwiic", "RP2040 BME280 and Qwiic environmental board", width_mm=68.0, height_mm=46.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "rp2040", value="RP2040")\n'
                    'b.add_verified_part("Y1", "crystal_12mhz_4p", value="12MHz")\n'
                    'b.add_verified_part("U_FLASH", "w25q128_flash", value="W25Q128JV")\n'
                    'b.add_verified_part("R_RUN", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_CORE", "capacitor_0603", value="1uF")\n'
                    'b.connect("3V3", ("U2", "IOVDD"), ("U2", "ADC_AVDD"), ("U2", "VREG_IN"), ("U2", "USB_VDD"), ("U_FLASH", "VCC"), ("R_RUN", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("1V1_CORE", ("U2", "VREG_VOUT"), ("U2", "DVDD_1"), ("U2", "DVDD_2"), ("C_CORE", "1"), is_power=True, voltage_v=1.1)\n'
                    'b.connect("GND", ("U2", "GND"), ("Y1", "GND1"), ("Y1", "GND2"), ("U_FLASH", "GND"), ("C_CORE", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("RP_RUN", ("U2", "RUN"), ("R_RUN", "2"))\n'
                    'b.connect("XIN", ("U2", "XIN"), ("Y1", "X1"))\n'
                    'b.connect("XOUT", ("U2", "XOUT"), ("Y1", "X2"))\n'
                    'b.connect("QSPI_CS", ("U2", "QSPI_SS_N"), ("U_FLASH", "CS"))\n'
                    'b.connect("QSPI_CLK", ("U2", "QSPI_SCLK"), ("U_FLASH", "CLK"))\n'
                    'b.connect("QSPI_MOSI", ("U2", "QSPI_SD0"), ("U_FLASH", "DI_MOSI"))\n'
                    'b.connect("QSPI_MISO", ("U2", "QSPI_SD1"), ("U_FLASH", "DO_MISO"))\n'
                    'b.connect("I2C_SDA", ("U2", "GPIO4_SDA"))\n'
                    'b.connect("I2C_SCL", ("U2", "GPIO5_SCL"))\n'
                    "add_bme280_sensor(b)\n"
                    "add_qwiic_i2c_port(b)\n"
                    "add_i2c_pullups(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "rp2040", "bme280", "qwiic", "qspi_flash"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_atmega328p_oled_sensor",
                mode="design",
                prompt="Design a 3.3V USB-C ATmega328P standalone sensor display board with BME280, SSD1306 OLED header, reset button, and status LED.",
                builder_code=(
                    'b = CircuitBuilder("atmega328p_bme_oled", "3.3V ATmega328P BME280 and OLED board", width_mm=60.0, height_mm=40.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U_MCU", "atmega328p_au", value="ATmega328P-AU")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF")\n'
                    'b.connect("3V3", ("U_MCU", "VCC"), ("R_RST", "1"), ("C_MCU", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("GND", ("U_MCU", "GND"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("MCU_RST", ("U_MCU", "RESET"), ("R_RST", "2"))\n'
                    'b.connect("I2C_SDA", ("U_MCU", "PC4_SDA"))\n'
                    'b.connect("I2C_SCL", ("U_MCU", "PC5_SCL"))\n'
                    "add_bme280_sensor(b)\n"
                    "add_oled_display_header(b)\n"
                    "add_i2c_pullups(b)\n"
                    'add_reset_button(b, target_net="MCU_RST")\n'
                    "add_status_led(b)\n"
                    "ir = b.build()\n"
                ),
                tags=["expanded", "atmega328p", "bme280", "oled"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_esp32c3_dual_led_button",
                mode="design",
                prompt="Design a USB-C ESP32-C3 interactive indicator board with green power LED, red GPIO2 status LED, tactile reset button, and silkscreen label.",
                builder_code=(
                    'b = CircuitBuilder("esp32c3_dual_led_btn", "ESP32-C3 dual LED and button board", width_mm=52.0, height_mm=36.0)\n'
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    "add_esp32_c3_core(b)\n"
                    "add_i2c_pullups(b)\n"
                    "add_reset_button(b)\n"
                    "add_status_led(b)\n"
                    'b.add_verified_part("R_RED", "resistor_0603", value="1k")\n'
                    'b.add_verified_part("D_RED", "led_0603_red", value="Red LED")\n'
                    'b.connect("RED_DRV", ("U2", "GPIO2"), ("R_RED", "1"))\n'
                    'b.connect("RED_A", ("R_RED", "2"), ("D_RED", "A"))\n'
                    'b.connect("GND", ("D_RED", "K"), is_power=True, voltage_v=0.0)\n'
                    'b.add_silkscreen_label("STATUS NODE", x_mm=26.0, y_mm=3.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "esp32c3", "led", "reset", "silkscreen"],
            ),
            SyntheticSeedSpec(
                seed_id="exp_prod_stm32_can_4layer",
                mode="design",
                prompt="Design a 4-layer STM32F103C8T6 industrial CAN bus controller with TJA1050 transceiver, 120-ohm terminator, SWD debug header, M3 mounting holes, and GND pour.",
                builder_code=(
                    'b = CircuitBuilder("stm32_can_4layer", "4-layer STM32F103 CAN bus controller", width_mm=64.0, height_mm=44.0)\n'
                    "b.set_4layer_stackup()\n"
                    "add_usbc_power_input(b)\n"
                    "add_ldo_3v3_stage(b)\n"
                    'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                    'b.add_verified_part("R_RST", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("R_BOOT", "resistor_0603", value="10k")\n'
                    'b.add_verified_part("U_CAN", "tja1050_can", value="TJA1050T")\n'
                    'b.add_verified_part("R_TERM", "resistor_0603", value="120")\n'
                    'b.add_verified_part("J_SWD", "pin_header_1x4", value="SWD")\n'
                    'b.add_verified_part("J_CAN", "pin_header_1x4", value="CAN Bus")\n'
                    'b.connect("3V3", ("U2", "VDD"), ("R_RST", "1"), ("J_SWD", "1"), is_power=True, voltage_v=3.3)\n'
                    'b.connect("VBUS_5V", ("U_CAN", "VCC"), ("J_CAN", "1"), is_power=True, voltage_v=5.0)\n'
                    'b.connect("GND", ("U2", "VSS"), ("R_BOOT", "2"), ("U_CAN", "GND"), ("U_CAN", "S"), ("J_SWD", "4"), ("J_CAN", "4"), is_power=True, voltage_v=0.0)\n'
                    'b.connect("STM_NRST", ("U2", "NRST"), ("R_RST", "2"))\n'
                    'b.connect("STM_BOOT0", ("U2", "BOOT0"), ("R_BOOT", "1"))\n'
                    'b.connect("SWDIO", ("U2", "SWDIO"), ("J_SWD", "2"))\n'
                    'b.connect("SWCLK", ("U2", "SWCLK"), ("J_SWD", "3"))\n'
                    'b.connect("CAN_TX", ("U2", "PA12_CAN_TX"), ("U_CAN", "TXD"))\n'
                    'b.connect("CAN_RX", ("U2", "PA11_CAN_RX"), ("U_CAN", "RXD"))\n'
                    'b.connect("CANH", ("U_CAN", "CANH"), ("R_TERM", "1"), ("J_CAN", "2"))\n'
                    'b.connect("CANL", ("U_CAN", "CANL"), ("R_TERM", "2"), ("J_CAN", "3"))\n'
                    "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                    'b.add_copper_pour("GND", layer="B.Cu")\n'
                    'b.add_silkscreen_label("CAN CTRL 4L", x_mm=32.0, y_mm=3.0)\n'
                    "ir = b.build()\n"
                ),
                tags=["expanded", "stm32", "can_bus", "4layer", "mounting_holes"],
            ),
        ]
    )

    return seeds
