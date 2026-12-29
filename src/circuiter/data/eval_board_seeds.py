"""Vendor Evaluation Board (EVM) & Datasheet-Grounded Reference Seeds.

Each seed models an official manufacturer evaluation board or application-note
reference schematic (MPS EV1584, TI TPS62203EVM, TI INA219EVM, TI DRV8833EVM,
Espressif ESP32-C3/S3 DevKit, Raspberry Pi RP2040 Minimal HW, ST STM32 AN2586,
Bosch BME280 Shuttle, Sensirion SEK-SHT3x, TDK EV_MPU-6050, Silabs CP2102N-MINIEK,
Maxim MAX485E, etc.) with:
- Tight switching hot-loop placement (`C_IN`, `L1`, `D1`, `C_BST`, `C_OUT` packed next to U1)
- Quiet feedback divider isolation away from inductor magnetic fields
- Solid `B.Cu` GND copper pour shielding
- Plain-English `b.explain(...)` citing the official datasheet / EVM application note

Every seed is verified through real KiCad 8 ERC, KiCad 8 DRC, and Circuiter
datasheet sanity checks (`0 ERC / 0 DRC / 0 datasheet errors`) before entering
the QLoRA SFT training corpus and Few-Shot Verified Board RAG.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from circuiter.data.synthetic import SyntheticSeedSpec


def get_eval_board_seeds() -> list["SyntheticSeedSpec"]:
    """Return 22 datasheet-grounded vendor evaluation board (EVM) seeds."""
    from circuiter.data.synthetic import SyntheticSeedSpec

    return [
        # =====================================================================
        # 1. POWER / BUCK / BOOST / DUAL-RAIL VENDOR EVMs (8 boards)
        # =====================================================================
        SyntheticSeedSpec(
            seed_id="evm_mps_ev1584_12v_5v_buck",
            mode="design",
            prompt=(
                "Design a compact high-efficiency 12V to 5V 0.8A MP1584EN buck converter evaluation board "
                "(MPS EV1584-J-00A reference) with tight switching hot-loop, COMP RC compensation, "
                "solid bottom GND shield plane, 500mA input fuse, feedback divider, and 5V output header."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_mp1584_12v_5v", "MPS EV1584-J-00A 12V to 5V 0.8A buck converter EVM", width_mm=44.0, height_mm=30.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("F1", "polyfuse_0805_500ma", value="500mA", placement_hint="near:J1")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="5V/GND Out")\n'
                'b.connect("VIN_RAW", ("J1", "VIN"), ("F1", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("VIN_12V", ("F1", "2"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V_OUT", ("L1", "2"), ("C_OUT", "1"), ("R_FB1", "1"), ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_OUT", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Hot-Loop, COMP & Sizing", "Tight 0.8A MP1584EN stage + COMP RC + B.Cu GND plane", "Packs C_IN, L1, D1, C_BST, and C_OUT tightly next to U1, adds R_COMP/C_COMP loop compensation, keeps R_FB1/R_FB2 away from L1 magnetic flux, and sizes load to 0.8A to stay within the 500mA input fuse and 1A SS14 catch diode.", datasheet_ref="MPS EV1584-J-00A / MP1584EN Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "mp1584en", "emi", "12v"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_mps_ev1584_24v_5v_industrial",
            mode="design",
            prompt=(
                "Design a 24V to 5V industrial MP1584EN step-down buck converter evaluation board with "
                "reverse-polarity Schottky protection, tight inductor hot-loop, solid B.Cu GND plane, "
                "and four M3 mounting holes."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_mp1584_24v_5v", "24V to 5V industrial MP1584EN buck EVM", width_mm=48.0, height_mm=34.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="24V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("D_REV", "ss14_schottky", value="SS14", placement_hint="near:J1")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D_FW", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="5V/GND Out")\n'
                'b.connect("VIN_24V", ("J1", "VIN"), ("D_REV", "A"), is_power=True, voltage_v=24.0)\n'
                'b.connect("VIN_PROT", ("D_REV", "K"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=24.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D_FW", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V_OUT", ("L1", "2"), ("C_OUT", "1"), ("R_FB1", "1"), ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D_FW", "A"), ("C_OUT", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                'b.explain("24V Industrial Buck", "MP1584EN + reverse-polarity SS14 + GND shield", "Safely steps 24V down to 5V at high efficiency with a tight switching loop and solid B.Cu ground return plane.", datasheet_ref="MPS EV1584-J-00A")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "mp1584en", "24v", "industrial"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_mps_ev1584_12v_3v3_buck",
            mode="design",
            prompt=(
                "Design a compact 12V to 3.3V MP1584EN buck converter evaluation board with 3.3V feedback "
                "resistor divider, green power LED, tight hot-loop layout, and bottom GND copper pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_mp1584_12v_3v3", "12V to 3.3V MP1584EN buck converter EVM", width_mm=44.0, height_mm=30.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="31.6k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="10k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("3V3", ("L1", "2"), ("C_OUT", "1"), ("R_FB1", "1"), ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_OUT", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("3.3V Feedback Divider", "R_FB1=31.6k, R_FB2=10k sets 3.33V", "Uses VOUT = 0.8V * (1 + 31.6k/10k) = 3.33V per MP1584EN datasheet, with feedback traces kept away from L1.", datasheet_ref="MPS MP1584EN Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "mp1584en", "3v3"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_ti_tps62203_usbc_3v3",
            mode="design",
            prompt=(
                "Design a compact TI TPS62203EVM (SLVU078) USB-C 5V to 3.3V synchronous buck converter "
                "evaluation board with 4.7uH inductor, tight power loop, solid B.Cu GND plane, and test header."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_tps62203_usbc", "TI TPS62203EVM USB-C 5V to 3.3V synchronous buck", width_mm=38.0, height_mm=28.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:L1")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Test")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"))\n'
                'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("TI TPS62203EVM Layout", "Compact synchronous 1MHz buck + solid GND pour", "Follows TI SLVU078: C_IN, L1, and C_OUT hug U1 to keep the 1MHz switching loop tiny while B.Cu GND shields return currents.", datasheet_ref="TI SLVU078 / TPS62203 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "tps62203", "usbc"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_ti_tps62203_4layer_low_emi",
            mode="design",
            prompt=(
                "Design a 4-layer ultra-low-EMI TI TPS62203 USB-C 5V to 3.3V buck converter evaluation board "
                "with USBLC6 ESD protection, 500mA PTC fuse, inner GND plane, and M3 mounting holes."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_tps62203_4l_emi", "4-layer low-EMI TI TPS62203 buck EVM", width_mm=44.0, height_mm=32.0)\n'
                "b.set_4layer_stackup()\n"
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6", placement_hint="near:J1")\n'
                'b.add_verified_part("F1", "polyfuse_0805_500ma", value="500mA", placement_hint="near:J1")\n'
                'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:L1")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out")\n'
                'b.connect("VBUS_5V", ("U_ESD", "VBUS"), ("F1", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("5V_FUSED", ("F1", "2"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"))\n'
                'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U_ESD", "GND"), ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                'b.explain("4-Layer EMI Shielding", "Dedicated inner GND plane + tight buck hot-loop", "4-layer stackup provides an uninterrupted ground reference right beneath the switching stage for minimal radiated EMI.", datasheet_ref="TI SLVU078 / AN-2162")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "4layer", "emi", "tps62203"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_dual_rail_12v_buck_ldo",
            mode="design",
            prompt=(
                "Design a 12V dual-rail power evaluation board using an MP1584EN buck for 5V followed by "
                "a low-noise AP2112K-3.3 LDO for a clean 3.3V analog rail, with solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_dual_buck_ldo", "12V MP1584EN 5V buck + AP2112K low-noise 3.3V LDO EVM", width_mm=52.0, height_mm=34.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_5V", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("U2", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_3V3", "capacitor_0603", value="10uF", placement_hint="near:U2")\n'
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="5V/3V3/GND")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), ("U2", "VIN"), ("U2", "EN"), ("J_OUT", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("3V3", ("U2", "VOUT"), ("C_3V3", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("U2", "GND"), ("C_3V3", "2"), ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Hybrid Buck + LDO", "MP1584EN efficiency + AP2112K low-ripple 3.3V", "Buck stage avoids burning 7V*I as heat, while the post-stage AP2112K filters switching ripple for quiet 3.3V sensors.", datasheet_ref="MPS EV1584-J-00A; Diodes AP2112K Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "ldo", "dual_rail"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_ti_ina219_buck_monitor",
            mode="design",
            prompt=(
                "Design a TI INA219EVM (SBOU087) high-side current and power monitor board combined with "
                "a 12V to 5V MP1584EN buck converter, keeping the I2C telemetry sensor away from the switching inductor."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_ina219_buck", "TI INA219EVM + MP1584EN 12V->5V monitored buck EVM", width_mm=56.0, height_mm=38.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_5V", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("U_LDO", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_3V3", "capacitor_0603", value="10uF", placement_hint="near:U_LDO")\n'
                'b.add_verified_part("R_SHUNT", "resistor_0603", value="0.1R", placement_hint="near:U_INA")\n'
                'b.add_verified_part("U_INA", "ina219_current", value="INA219AIDR", placement_hint="away_from_regulator")\n'
                'b.add_verified_part("C_INA", "capacitor_0603", value="100nF", placement_hint="near:U_INA")\n'
                'b.add_verified_part("J_I2C", "qwiic_jst_sh_4p", value="Qwiic I2C")\n'
                'b.add_verified_part("R_SDA", "resistor_0603", value="4.7k", placement_hint="near:U_INA")\n'
                'b.add_verified_part("R_SCL", "resistor_0603", value="4.7k", placement_hint="near:U_INA")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V_PRE", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), ("U_LDO", "VIN"), ("U_LDO", "EN"), ("R_SHUNT", "1"), ("U_INA", "IN_P"), is_power=True, voltage_v=5.0)\n'
                'b.connect("5V_LOAD", ("R_SHUNT", "2"), ("U_INA", "IN_N"), is_power=True, voltage_v=5.0)\n'
                'b.connect("3V3", ("U_LDO", "VOUT"), ("C_3V3", "1"), ("U_INA", "VS"), ("C_INA", "1"), ("J_I2C", "3V3"), ("R_SDA", "1"), ("R_SCL", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("I2C_SDA", ("U_INA", "SDA"), ("J_I2C", "SDA"), ("R_SDA", "2"))\n'
                'b.connect("I2C_SCL", ("U_INA", "SCL"), ("J_I2C", "SCL"), ("R_SCL", "2"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("U_LDO", "GND"), ("C_3V3", "2"), ("U_INA", "GND"), ("U_INA", "A0"), ("U_INA", "A1"), ("C_INA", "2"), ("J_I2C", "GND"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("EMI-Isolated Telemetry", "INA219 placed away from L1 magnetic field", "Measures 5V buck output current across a 0.1-ohm shunt while keeping I2C lines outside the L1 inductor keepout zone.", datasheet_ref="TI SBOU087 / INA219 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "power", "buck", "ina219", "telemetry", "emi"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_ti_drv8833_motor_buck",
            mode="design",
            prompt=(
                "Design a TI DRV8833EVM (SLVSA86) dual H-bridge DC motor driver evaluation board powered "
                "by a 12V to 5V MP1584EN buck stage with motor output header and solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_drv8833_buck", "TI DRV8833EVM dual H-bridge motor driver + buck EVM", width_mm=56.0, height_mm=38.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_5V", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("U_DRV", "drv8833_motor", value="DRV8833PWP")\n'
                'b.add_verified_part("C_VM", "capacitor_0603", value="10uF", placement_hint="near:U_DRV")\n'
                'b.add_verified_part("J_MOT", "pin_header_1x4", value="Motor A/Ctrl")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V_VM", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), ("U_DRV", "VM"), ("U_DRV", "NSLEEP"), ("C_VM", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("MOT_A1", ("U_DRV", "AOUT1"), ("J_MOT", "1"))\n'
                'b.connect("MOT_A2", ("U_DRV", "AOUT2"), ("J_MOT", "2"))\n'
                'b.connect("CTRL_IN1", ("U_DRV", "AIN1"), ("J_MOT", "3"))\n'
                'b.connect("CTRL_IN2", ("U_DRV", "AIN2"), ("J_MOT", "4"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("U_DRV", "GND"), ("C_VM", "2"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("TI DRV8833EVM Power Stage", "Local VM bulk cap + solid B.Cu GND plane", "Follows TI SLVSA86 by placing C_VM right next to DRV8833 VM/GND pins to absorb motor switching spikes.", datasheet_ref="TI SLVSA86 / DRV8833 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "motor", "drv8833", "buck"],
        ),
        # =====================================================================
        # 2. MCU & HARDWARE DESIGN REFERENCE EVMs (6 boards)
        # =====================================================================
        SyntheticSeedSpec(
            seed_id="evm_espressif_esp32c3_devkitm",
            mode="design",
            prompt=(
                "Design an Espressif ESP32-C3-DevKitM-1 reference evaluation board with USB-C, USBLC6 ESD "
                "protection, AP2112K 3.3V LDO, tactile reset button, WS2812B RGB LED, and solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_esp32c3_devkitm", "Espressif ESP32-C3-DevKitM-1 reference EVM", width_mm=54.0, height_mm=38.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6", placement_hint="near:J1")\n'
                'b.add_verified_part("U_LDO", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U_LDO")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U_LDO")\n'
                'b.connect("VBUS_5V", ("U_ESD", "VBUS"), ("U_LDO", "VIN"), ("U_LDO", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("3V3", ("U_LDO", "VOUT"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U_ESD", "GND"), ("U_LDO", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                "add_esp32_c3_core(b)\n"
                "add_i2c_pullups(b)\n"
                "add_reset_button(b)\n"
                'b.add_verified_part("R_RGB", "resistor_0603", value="330", placement_hint="near:U2")\n'
                'b.add_verified_part("D_RGB", "ws2812b_rgb_led", value="WS2812B")\n'
                'b.connect("VBUS_5V", ("D_RGB", "VDD"), is_power=True, voltage_v=5.0)\n'
                'b.connect("GPIO2_RGB", ("U2", "GPIO2"), ("R_RGB", "1"))\n'
                'b.connect("RGB_DIN", ("R_RGB", "2"), ("D_RGB", "DIN"))\n'
                'b.connect("GND", ("D_RGB", "VSS"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Espressif Reference Layout", "Top-edge antenna keepout + EN RC reset + ESD", "Follows ESP32-C3 Hardware Design Guidelines: antenna at top edge, 10k EN pull-up + reset button, and bottom GND pour.", datasheet_ref="Espressif ESP32-C3-DevKitM-1 / HW Design Guidelines")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "esp32", "devkit", "esd", "ws2812b"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_espressif_esp32c3_buck_iot",
            mode="design",
            prompt=(
                "Design a high-efficiency ESP32-C3 IoT sensor evaluation board using a TI TPS62203 3.3V "
                "synchronous buck converter, thermally-isolated BME280 sensor, Qwiic header, and bottom GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_esp32c3_buck_iot", "ESP32-C3 + TPS62203 buck + BME280 IoT EVM", width_mm=56.0, height_mm=38.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:L1")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"))\n'
                'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                "add_esp32_c3_core(b)\n"
                "add_bme280_sensor(b)\n"
                "add_qwiic_i2c_port(b)\n"
                "add_i2c_pullups(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Low-Power Buck IoT EVM", "TPS62203 synchronous buck + isolated BME280", "Replaces linear LDO with a >92% efficient buck while keeping BME280 and I2C lines outside the L1 magnetic keepout zone.", datasheet_ref="TI SLVU078; Bosch BME280 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "esp32", "buck", "tps62203", "bme280"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_espressif_esp32s3_usb_otg",
            mode="design",
            prompt=(
                "Design a 4-layer Espressif ESP32-S3-DevKitC-1 native USB-OTG evaluation board with "
                "USB-C 16-pin data connector, USBLC6 ESD protection on D+/D-, AP2112K 3.3V LDO, and GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_esp32s3_otg_4l", "4-layer Espressif ESP32-S3 native USB-OTG EVM", width_mm=58.0, height_mm=42.0)\n'
                "b.set_4layer_stackup()\n"
                'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C Data", placement_hint="bottom_edge")\n'
                'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6", placement_hint="near:J1")\n'
                'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("U2", "esp32_s3_wroom_1", value="ESP32-S3-WROOM-1", placement_hint="top_edge_antenna")\n'
                'b.add_verified_part("R_EN", "resistor_0603", value="10k", placement_hint="near:U2")\n'
                'b.add_verified_part("C_EN", "capacitor_0603", value="1uF", placement_hint="near:U2")\n'
                'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF", placement_hint="near:U2")\n'
                'b.connect("VBUS_5V", ("J1", "VBUS"), ("U_ESD", "VBUS"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                'b.connect("USB_DP", ("J1", "DP"), ("U_ESD", "IO1_DP"), ("U2", "GPIO20_USB_DP"))\n'
                'b.connect("USB_DN", ("J1", "DN"), ("U_ESD", "IO2_DN"), ("U2", "GPIO19_USB_DN"))\n'
                'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), ("U2", "3V3"), ("R_EN", "1"), ("C_MCU", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"), ("C_EN", "1"))\n'
                'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), ("U_ESD", "GND"), ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("U2", "GND"), ("C_EN", "2"), ("C_MCU", "2"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("ESP32-S3 Native USB", "4-layer stackup + USBLC6 ESD on D+/D-", "Connects USB-C D+/D- directly through USBLC6-2SC6 to ESP32-S3 GPIO20/19 with a solid reference plane.", datasheet_ref="Espressif ESP32-S3-DevKitC-1")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "esp32s3", "4layer", "usb", "esd"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_rpi_rp2040_minimal_hw",
            mode="design",
            prompt=(
                "Design a 4-layer Raspberry Pi RP2040 Minimal Hardware Design reference evaluation board "
                "with USB-C 27-ohm termination resistors, 12MHz crystal, W25Q128 QSPI flash, and AP2112K 3.3V LDO."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_rp2040_minimal_4l", "Raspberry Pi RP2040 Minimal Hardware Design EVM", width_mm=58.0, height_mm=42.0)\n'
                "b.set_4layer_stackup()\n"
                'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C Data", placement_hint="bottom_edge")\n'
                'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("U2", "rp2040", value="RP2040")\n'
                'b.add_verified_part("Y1", "crystal_12mhz_4p", value="12MHz", placement_hint="near:U2")\n'
                'b.add_verified_part("C_X1", "capacitor_0603", value="18pF", placement_hint="near:Y1")\n'
                'b.add_verified_part("C_X2", "capacitor_0603", value="18pF", placement_hint="near:Y1")\n'
                'b.add_verified_part("U_FL", "w25q128_flash", value="W25Q128JVSIQ", placement_hint="near:U2")\n'
                'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF", placement_hint="near:U2")\n'
                'b.add_verified_part("C_VREG_IN", "capacitor_0603", value="1uF", placement_hint="near:U2")\n'
                'b.add_verified_part("C_1V1", "capacitor_0603", value="1uF", placement_hint="near:U2")\n'
                'b.connect("VBUS_5V", ("J1", "VBUS"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), ("U2", "IOVDD"), ("U2", "VREG_IN"), ("U2", "USB_VDD"), ("U2", "ADC_AVDD"), ("U_FL", "VCC"), ("C_MCU", "1"), ("C_VREG_IN", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("1V1_CORE", ("U2", "VREG_VOUT"), ("U2", "DVDD_1"), ("U2", "DVDD_2"), ("C_1V1", "1"), is_power=True, voltage_v=1.1)\n'
                'b.connect("XTAL_IN", ("U2", "XIN"), ("Y1", "X1"), ("C_X1", "1"))\n'
                'b.connect("XTAL_OUT", ("U2", "XOUT"), ("Y1", "X2"), ("C_X2", "1"))\n'
                'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("Y1", "GND1"), ("Y1", "GND2"), ("C_X1", "2"), ("C_X2", "2"), ("U_FL", "GND"), ("C_MCU", "2"), ("C_VREG_IN", "2"), ("C_1V1", "2"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("RP2040 Reference Design", "12MHz crystal + W25Q128 QSPI flash + 4-layer GND", "Follows Raspberry Pi Hardware Design with RP2040: tight 12MHz crystal load caps and QSPI flash next to RP2040.", datasheet_ref="Raspberry Pi Hardware Design with RP2040")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "rp2040", "4layer", "crystal", "flash"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_st_stm32f103_bluepill_ref",
            mode="design",
            prompt=(
                "Design an ST STM32F103C8T6 (AN2586) reference evaluation board with USB-C, 3.3V LDO, "
                "SWD debug header, tactile reset button, status LED, and bottom GND copper pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_stm32f103_an2586", "ST STM32F103C8T6 AN2586 reference EVM", width_mm=54.0, height_mm=38.0)\n'
                "add_usbc_power_input(b)\n"
                "add_ldo_3v3_stage(b)\n"
                'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                'b.add_verified_part("C_MCU", "capacitor_0603", value="100nF", placement_hint="near:U2")\n'
                'b.add_verified_part("R_NRST", "resistor_0603", value="10k", placement_hint="near:U2")\n'
                'b.add_verified_part("SW_RST", "tactile_switch_4p", value="RESET", placement_hint="near:U2")\n'
                'b.add_verified_part("J_SWD", "pin_header_1x4", value="SWD Debug")\n'
                'b.connect("3V3", ("U2", "VDD"), ("C_MCU", "1"), ("R_NRST", "1"), ("J_SWD", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("NRST", ("U2", "NRST"), ("R_NRST", "2"), ("SW_RST", "A1"))\n'
                'b.connect("SWDIO", ("U2", "SWDIO"), ("J_SWD", "2"))\n'
                'b.connect("UART_TX", ("U2", "PA9_TX"), ("J_SWD", "3"))\n'
                'b.connect("GND", ("U2", "VSS"), ("C_MCU", "2"), ("SW_RST", "B1"), ("J_SWD", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("STM32 AN2586 Layout", "Local 100nF VDD decoupling + NRST pull-up + SWD", "Follows ST AN2586 hardware guidelines with tight decoupling, NRST reset circuit, and 4-pin SWD header.", datasheet_ref="ST AN2586 / STM32F103C8T6 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "stm32", "swd", "mcu"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_st_stm32_can_automotive",
            mode="design",
            prompt=(
                "Design a 12V automotive STM32F103 + TJA1050 CAN bus evaluation board with MP1584EN 12V->5V "
                "buck stage, 3.3V LDO, 120-ohm CAN termination resistor, and solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_stm32_can_12v", "12V automotive STM32F103 + TJA1050 CAN bus EVM", width_mm=62.0, height_mm=44.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V Auto In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_5V", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("U_LDO", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_3V3", "capacitor_0603", value="10uF", placement_hint="near:U_LDO")\n'
                'b.add_verified_part("U2", "stm32f103c8t6", value="STM32F103C8T6")\n'
                'b.add_verified_part("U_CAN", "tja1050_can", value="TJA1050T")\n'
                'b.add_verified_part("R_TERM", "resistor_0603", value="120", placement_hint="near:U_CAN")\n'
                'b.add_verified_part("J_CAN", "pin_header_1x4", value="CANH/CANL")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), ("U_LDO", "VIN"), ("U_LDO", "EN"), ("U_CAN", "VCC"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("3V3", ("U_LDO", "VOUT"), ("C_3V3", "1"), ("U2", "VDD"), is_power=True, voltage_v=3.3)\n'
                'b.connect("CAN_TX", ("U2", "PA12_CAN_TX"), ("U_CAN", "TXD"))\n'
                'b.connect("CAN_RX", ("U2", "PA11_CAN_RX"), ("U_CAN", "RXD"))\n'
                'b.connect("CANH", ("U_CAN", "CANH"), ("R_TERM", "1"), ("J_CAN", "1"))\n'
                'b.connect("CANL", ("U_CAN", "CANL"), ("R_TERM", "2"), ("J_CAN", "2"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("U_LDO", "GND"), ("C_3V3", "2"), ("U2", "VSS"), ("U_CAN", "GND"), ("U_CAN", "S"), ("J_CAN", "3"), ("J_CAN", "4"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("12V Automotive CAN EVM", "MP1584EN 5V CAN rail + 120-ohm bus termination", "Powers TJA1050 at 5V directly from the high-efficiency buck and terminates CANH/CANL with 120 ohms per ISO 11898.", datasheet_ref="NXP TJA1050 Datasheet; ST AN2586")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "stm32", "can", "buck", "automotive"],
        ),
        # =====================================================================
        # 3. SENSOR, ANALOG & INTERFACE REFERENCE EVMs (6 boards)
        # =====================================================================
        SyntheticSeedSpec(
            seed_id="evm_ti_lm358_analog_afe",
            mode="design",
            prompt=(
                "Design a TI LM358 low-noise dual op-amp analog front-end evaluation board powered by "
                "USB-C + quiet AP2112K 3.3V LDO, with unity-gain buffer, RC input filter, and solid GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_lm358_afe", "TI LM358 low-noise analog front-end EVM", width_mm=44.0, height_mm=30.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("U_OA", "lm358_opamp", value="LM358DR", placement_hint="away_from_regulator")\n'
                'b.add_verified_part("C_OA", "capacitor_0603", value="100nF", placement_hint="near:U_OA")\n'
                'b.add_verified_part("R_FILT", "resistor_0603", value="1k", placement_hint="near:U_OA")\n'
                'b.add_verified_part("C_FILT", "capacitor_0603", value="100nF", placement_hint="near:U_OA")\n'
                'b.add_verified_part("J_SIG", "pin_header_1x4", value="AIN/AOUT/GND")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), ("U_OA", "VCC"), ("C_OA", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("AIN_RAW", ("J_SIG", "1"), ("R_FILT", "1"))\n'
                'b.connect("AIN_FILT", ("R_FILT", "2"), ("C_FILT", "1"), ("U_OA", "IN1_P"))\n'
                'b.connect("AOUT1", ("U_OA", "OUT1"), ("U_OA", "IN1_N"), ("J_SIG", "2"))\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("U_OA", "GND"), ("C_OA", "2"), ("C_FILT", "2"), ("J_SIG", "3"), ("J_SIG", "4"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Quiet Analog Front-End", "AP2112K LDO + RC low-pass + LM358 buffer", "Uses a quiet linear LDO (no switching noise) and a 1k/100nF RC input filter ahead of the LM358 unity-gain buffer.", datasheet_ref="TI LM358 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "analog", "opamp", "lm358"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_bosch_bme280_shuttle",
            mode="design",
            prompt=(
                "Design an ultra-compact Bosch BME280 Shuttle Board Qwiic evaluation breakout with "
                "100nF decoupling, 4.7k I2C pull-ups, CSB tied high for I2C mode, and bottom GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_bme280_shuttle", "Bosch BME280 Shuttle Qwiic reference EVM", width_mm=30.0, height_mm=24.0)\n'
                'b.add_verified_part("J1", "qwiic_jst_sh_4p", value="Qwiic I2C", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "bme280", value="BME280")\n'
                'b.add_verified_part("C1", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("R_SDA", "resistor_0603", value="4.7k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_SCL", "resistor_0603", value="4.7k", placement_hint="near:U1")\n'
                'b.connect("3V3", ("J1", "3V3"), ("U1", "VDD"), ("U1", "VDDIO"), ("U1", "CSB"), ("C1", "1"), ("R_SDA", "1"), ("R_SCL", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("I2C_SDA", ("J1", "SDA"), ("U1", "SDI"), ("R_SDA", "2"))\n'
                'b.connect("I2C_SCL", ("J1", "SCL"), ("U1", "SCK"), ("R_SCL", "2"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND_1"), ("U1", "GND_2"), ("U1", "SDO"), ("C1", "2"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Bosch Shuttle Reference", "I2C address 0x76 (SDO=GND, CSB=3V3)", "Follows Bosch BME280 datasheet: ties CSB to 3V3 for I2C mode and SDO to GND for deterministic 0x76 address.", datasheet_ref="Bosch BME280 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "sensor", "bme280", "qwiic"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_sensirion_sht30_eval",
            mode="design",
            prompt=(
                "Design a Sensirion SEK-SHT3x precision humidity and temperature evaluation board with "
                "USB-C, AP2112K 3.3V LDO, thermally isolated SHT30 sensor, Qwiic header, and GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_sht30_sek", "Sensirion SEK-SHT3x reference EVM", width_mm=44.0, height_mm=30.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("U_SHT", "sht30_temp_hum", value="SHT30-DIS-B", placement_hint="away_from_regulator")\n'
                'b.add_verified_part("C_SHT", "capacitor_0603", value="100nF", placement_hint="near:U_SHT")\n'
                'b.add_verified_part("J_QWIIC", "qwiic_jst_sh_4p", value="Qwiic I2C")\n'
                'b.add_verified_part("R_SDA", "resistor_0603", value="4.7k", placement_hint="near:U_SHT")\n'
                'b.add_verified_part("R_SCL", "resistor_0603", value="4.7k", placement_hint="near:U_SHT")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), ("U_SHT", "VDD"), ("U_SHT", "NRESET"), ("C_SHT", "1"), ("J_QWIIC", "3V3"), ("R_SDA", "1"), ("R_SCL", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("I2C_SDA", ("U_SHT", "SDA"), ("J_QWIIC", "SDA"), ("R_SDA", "2"))\n'
                'b.connect("I2C_SCL", ("U_SHT", "SCL"), ("J_QWIIC", "SCL"), ("R_SCL", "2"))\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("U_SHT", "VSS"), ("U_SHT", "ADDR"), ("C_SHT", "2"), ("J_QWIIC", "GND"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Thermal Isolation", "SHT30 placed opposite AP2112K LDO", "Follows Sensirion SEK-SHT3x guidelines by isolating the humidity sensor from regulator heat.", datasheet_ref="Sensirion SHT3x Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "sensor", "sht30", "qwiic"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_tdk_mpu6050_imu_eval",
            mode="design",
            prompt=(
                "Design a TDK InvenSense EV_MPU-6050 6-axis IMU evaluation board with USB-C, AP2112K 3.3V "
                "LDO, I2C pull-ups, Qwiic connector, and solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_mpu6050_imu", "TDK InvenSense EV_MPU-6050 reference EVM", width_mm=44.0, height_mm=30.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "ap2112k_3v3", value="AP2112K-3.3")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("U_IMU", "mpu6050_imu", value="MPU-6050", placement_hint="away_from_regulator")\n'
                'b.add_verified_part("C_IMU", "capacitor_0603", value="100nF", placement_hint="near:U_IMU")\n'
                'b.add_verified_part("J_QWIIC", "qwiic_jst_sh_4p", value="Qwiic I2C")\n'
                'b.add_verified_part("R_SDA", "resistor_0603", value="4.7k", placement_hint="near:U_IMU")\n'
                'b.add_verified_part("R_SCL", "resistor_0603", value="4.7k", placement_hint="near:U_IMU")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("3V3", ("U1", "VOUT"), ("C_OUT", "1"), ("U_IMU", "VDD"), ("U_IMU", "VLOGIC"), ("C_IMU", "1"), ("J_QWIIC", "3V3"), ("R_SDA", "1"), ("R_SCL", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("I2C_SDA", ("U_IMU", "SDA"), ("J_QWIIC", "SDA"), ("R_SDA", "2"))\n'
                'b.connect("I2C_SCL", ("U_IMU", "SCL"), ("J_QWIIC", "SCL"), ("R_SCL", "2"))\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), ("U_IMU", "GND"), ("U_IMU", "AD0"), ("C_IMU", "2"), ("J_QWIIC", "GND"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("EV_MPU-6050 Reference", "Clean 3.3V VDD/VLOGIC + AD0=GND (0x68)", "Follows TDK MPU-6050 datasheet with local 100nF bypass cap and deterministic 0x68 I2C address.", datasheet_ref="TDK InvenSense MPU-6050 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "sensor", "mpu6050", "imu"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_maxim_max485_rs485_eval",
            mode="design",
            prompt=(
                "Design a Maxim MAX485E industrial RS-485 transceiver evaluation board powered by a 12V to 5V "
                "MP1584EN buck converter, with 120-ohm differential termination and solid B.Cu GND plane."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_max485_12v", "Maxim MAX485E 12V industrial RS-485 EVM", width_mm=54.0, height_mm=36.0)\n'
                'b.add_verified_part("J1", "barrel_jack_dc", value="12V DC In", placement_hint="bottom_edge")\n'
                'b.add_verified_part("U1", "mp1584en_buck", value="MP1584EN")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="22uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("D1", "ss14_schottky", value="SS14", placement_hint="near:U1")\n'
                'b.add_verified_part("C_BST", "capacitor_0603", value="100nF", placement_hint="near:U1")\n'
                'b.add_verified_part("C_5V", "capacitor_0603", value="22uF", placement_hint="near:L1")\n'
                'b.add_verified_part("R_FB1", "resistor_0603", value="40.2k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_FB2", "resistor_0603", value="7.68k", placement_hint="near:R_FB1")\n'
                'b.add_verified_part("R_FREQ", "resistor_0603", value="100k", placement_hint="near:U1")\n'
                'b.add_verified_part("R_COMP", "resistor_0603", value="10k", placement_hint="near:U1")\n'
                'b.add_verified_part("C_COMP", "capacitor_0603", value="100pF", placement_hint="near:R_COMP")\n'
                'b.add_verified_part("U_485", "max485_rs485", value="MAX485ESA", placement_hint="away_from_regulator")\n'
                'b.add_verified_part("R_TERM", "resistor_0603", value="120", placement_hint="near:U_485")\n'
                'b.add_verified_part("J_BUS", "pin_header_1x4", value="RS485 A/B/UART")\n'
                'b.connect("VIN_12V", ("J1", "VIN"), ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=12.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"), ("D1", "K"), ("C_BST", "1"))\n'
                'b.connect("BST", ("U1", "BST"), ("C_BST", "2"))\n'
                'b.connect("5V", ("L1", "2"), ("C_5V", "1"), ("R_FB1", "1"), ("U_485", "VCC"), is_power=True, voltage_v=5.0)\n'
                'b.connect("FB", ("U1", "FB"), ("R_FB1", "2"), ("R_FB2", "1"))\n'
                'b.connect("COMP", ("U1", "COMP"), ("R_COMP", "1"))\n'
                'b.connect("COMP_RC", ("R_COMP", "2"), ("C_COMP", "1"))\n'
                'b.connect("FREQ_SET", ("U1", "FREQ"), ("R_FREQ", "1"))\n'
                'b.connect("RS485_A", ("U_485", "A"), ("R_TERM", "1"), ("J_BUS", "1"))\n'
                'b.connect("RS485_B", ("U_485", "B"), ("R_TERM", "2"), ("J_BUS", "2"))\n'
                'b.connect("UART_RX", ("U_485", "RO"), ("J_BUS", "3"))\n'
                'b.connect("UART_TX", ("U_485", "DI"), ("J_BUS", "4"))\n'
                'b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("C_IN", "2"), ("D1", "A"), ("C_5V", "2"), ("R_FB2", "2"), ("R_FREQ", "2"), ("C_COMP", "2"), ("U_485", "GND"), ("U_485", "RE_N"), ("U_485", "DE"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("Industrial RS-485 EVM", "12V->5V MP1584EN + 120-ohm termination", "Keeps MAX485 differential bus pins away from the switching inductor and terminates A/B with 120 ohms.", datasheet_ref="Maxim MAX485 Datasheet")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "rs485", "max485", "buck", "industrial"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_silabs_cp2102n_miniek",
            mode="design",
            prompt=(
                "Design a Silicon Labs CP2102N-MINIEK USB-C to 3.3V UART bridge evaluation board with "
                "USBLC6 ESD protection on D+/D-, 4-pin UART header, green power LED, and bottom GND pour."
            ),
            builder_code=(
                'b = CircuitBuilder("evm_cp2102n_miniek", "Silicon Labs CP2102N-MINIEK USB-UART EVM", width_mm=44.0, height_mm=28.0)\n'
                'b.add_verified_part("J1", "usb_c_16p_usb2", value="USB-C Data", placement_hint="bottom_edge")\n'
                'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k", placement_hint="near:J1")\n'
                'b.add_verified_part("U_ESD", "esd_usblc6_2sc6", value="USBLC6-2SC6", placement_hint="near:J1")\n'
                'b.add_verified_part("U_USB", "cp2102n_usb_uart", value="CP2102N-A02-GQFN28")\n'
                'b.add_verified_part("C_VBUS", "capacitor_0603", value="1uF", placement_hint="near:U_USB")\n'
                'b.add_verified_part("C_VDD", "capacitor_0603", value="100nF", placement_hint="near:U_USB")\n'
                'b.add_verified_part("J_UART", "pin_header_1x4", value="UART 3V3/TX/RX/GND")\n'
                'b.connect("VBUS_5V", ("J1", "VBUS"), ("U_ESD", "VBUS"), ("U_USB", "VBUS"), ("U_USB", "VREGIN"), ("C_VBUS", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"))\n'
                'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"))\n'
                'b.connect("USB_DP", ("J1", "DP"), ("U_ESD", "IO1_DP"), ("U_USB", "D_P"))\n'
                'b.connect("USB_DN", ("J1", "DN"), ("U_ESD", "IO2_DN"), ("U_USB", "D_N"))\n'
                'b.connect("3V3", ("U_USB", "VDD"), ("C_VDD", "1"), ("J_UART", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("UART_TX", ("U_USB", "TXD"), ("J_UART", "2"))\n'
                'b.connect("UART_RX", ("U_USB", "RXD"), ("J_UART", "3"))\n'
                'b.connect("GND", ("J1", "GND"), ("R_CC1", "2"), ("R_CC2", "2"), ("U_ESD", "GND"), ("U_USB", "GND"), ("C_VBUS", "2"), ("C_VDD", "2"), ("J_UART", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                'b.explain("CP2102N-MINIEK Reference", "USBLC6 ESD + internal 3.3V regulator", "Follows Silicon Labs CP2102N-MINIEK with ESD diodes right at the USB-C connector and local VREGIN/VDD decoupling.", datasheet_ref="Silicon Labs CP2102N-MINIEK")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "datasheet", "usb", "uart", "cp2102n", "esd"],
        ),
        # =====================================================================
        # 4. EVM EMI-OPTIMIZATION & TELEMETRY ITERATIVE EDIT PAIRS (2 boards)
        # =====================================================================
        SyntheticSeedSpec(
            seed_id="evm_edit_optimize_buck_emi",
            mode="edit",
            prompt=(
                "Upgrade this buck converter board to vendor EVM EMI standards: add a solid bottom GND "
                "copper pour shield, four M3 corner mounting holes, and a top silkscreen revision label."
            ),
            base_code=(
                'b = CircuitBuilder("basic_buck", "Basic USB-C TPS62203 buck", width_mm=44.0, height_mm=32.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:L1")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"))\n'
                'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                "ir = b.build()\n"
            ),
            builder_code=(
                "b = CircuitBuilder.from_ir(existing_ir)\n"
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                "b.add_mounting_holes(hole_diameter_mm=3.2, inset_mm=3.5)\n"
                'b.add_silkscreen_label("BUCK EVM REV1", x_mm=22.0, y_mm=3.0)\n'
                'b.explain("EVM EMI Upgrade", "Added solid B.Cu GND plane + M3 mounts", "Solid bottom ground copper pour provides a low-impedance return path and shields switching magnetic fields.", datasheet_ref="TI SLVU078")\n'
                "ir = b.build()\n"
            ),
            tags=["evm", "edit", "buck", "emi", "copper_pour"],
        ),
        SyntheticSeedSpec(
            seed_id="evm_edit_add_status_and_header_to_buck",
            mode="edit",
            prompt=(
                "Add a 4-pin 3.3V/GND output test header and a green power status LED with 1k resistor "
                "to this TPS62203 buck evaluation board."
            ),
            base_code=(
                'b = CircuitBuilder("buck_base", "TPS62203 buck EVM base", width_mm=44.0, height_mm=32.0)\n'
                "add_usbc_power_input(b)\n"
                'b.add_verified_part("U1", "tps62203_3v3", value="TPS62203DBVR")\n'
                'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", placement_hint="near:U1")\n'
                'b.add_verified_part("L1", "inductor_4x4", value="4.7uH 2A", placement_hint="near:U1")\n'
                'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", placement_hint="near:L1")\n'
                'b.connect("VBUS_5V", ("U1", "VIN"), ("U1", "EN"), ("C_IN", "1"), is_power=True, voltage_v=5.0)\n'
                'b.connect("SW", ("U1", "SW"), ("L1", "1"))\n'
                'b.connect("3V3", ("L1", "2"), ("U1", "FB"), ("C_OUT", "1"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)\n'
                'b.add_copper_pour("GND", layer="B.Cu")\n'
                "ir = b.build()\n"
            ),
            builder_code=(
                "b = CircuitBuilder.from_ir(existing_ir)\n"
                'b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Test")\n'
                'b.connect("3V3", ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)\n'
                'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)\n'
                "add_status_led(b)\n"
                "ir = b.build()\n"
            ),
            tags=["evm", "edit", "buck", "header", "led"],
        ),
    ]
