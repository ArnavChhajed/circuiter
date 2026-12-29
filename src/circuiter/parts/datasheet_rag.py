"""Deterministic Datasheet RAG knowledge base and retriever.

Why this exists:
Frontier LLMs make far fewer hardware mistakes when relevant datasheet tables
(absolute maximum ratings, dropout voltage, mandatory external resistors/caps,
and I2C addresses) are retrieved and placed right into their prompt context.
This module provides a zero-dependency, deterministic BM25-style retriever over
curated datasheet cards for every verified Circuiter part.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Optional

from pydantic import BaseModel, Field

from circuiter.parts.verified_library import VERIFIED_PARTS


class DatasheetCard(BaseModel):
    """Structured engineering summary extracted from a manufacturer datasheet."""

    part_key: str
    part_name: str
    category: str
    lcsc_part: str
    operating_voltage: str
    abs_max_voltage: str
    key_specs: list[str] = Field(default_factory=list)
    required_externals: list[str] = Field(default_factory=list)
    design_gotchas: list[str] = Field(default_factory=list)
    citation: str


class DatasheetSearchResult(BaseModel):
    """Ranked datasheet card returned by `search_datasheets`."""

    score: float
    card: DatasheetCard


_CURATED_CARDS: dict[str, dict[str, object]] = {
    "esp32_c3_mini_1": {
        "operating_voltage": "3.0V – 3.6V (nominal 3.3V)",
        "abs_max_voltage": "3.6V max on 3V3 and all GPIOs (NOT 5V tolerant)",
        "key_specs": [
            "32-bit RISC-V 160MHz, 2.4GHz Wi-Fi + BLE 5.0, 4MB flash",
            "Peak Wi-Fi TX current up to 350mA (budget >=500mA on 3.3V rail)",
            "Default I2C pins commonly mapped to GPIO8 (SDA) and GPIO9 (SCL)",
        ],
        "required_externals": [
            "10k pull-up resistor from EN (pin 8) to 3V3 + 100nF-1uF cap to GND for clean power-on reset",
            "100nF + 10uF decoupling capacitors close to 3V3 pin",
        ],
        "design_gotchas": [
            "Keep PCB antenna overhanging or at board edge with no copper/ground plane underneath.",
            "Never connect 5V VBUS directly to 3V3 or any GPIO.",
        ],
    },
    "esp32_s3_wroom_1": {
        "operating_voltage": "3.0V – 3.6V (nominal 3.3V)",
        "abs_max_voltage": "3.6V max on 3V3 and all GPIOs",
        "key_specs": [
            "Dual-core Xtensa LX7 240MHz, Wi-Fi + BLE 5.0, native USB OTG on GPIO19 (D-) / GPIO20 (D+)",
            "Peak current ~500mA during Wi-Fi bursts",
        ],
        "required_externals": [
            "10k pull-up on EN (pin 3) + 1uF delay capacitor to GND",
            "10uF + 100nF decoupling near 3V3 (pin 2)",
        ],
        "design_gotchas": [
            "Place antenna at top board edge with full copper keepout.",
            "Native USB-JTAG on GPIO19/20 avoids needing an external CH340C.",
        ],
    },
    "rp2040": {
        "operating_voltage": "1.8V – 3.3V IOVDD (nominal 3.3V); internal 1.1V core LDO",
        "abs_max_voltage": "3.63V max on IOVDD and GPIOs",
        "key_specs": [
            "Dual ARM Cortex-M0+ up to 133MHz, 264KB SRAM, 2x PIO blocks, USB 1.1",
            "Requires external QSPI NOR flash (e.g. W25Q128JVSIQ) and 12MHz crystal",
        ],
        "required_externals": [
            "12MHz crystal (C9002) with two load capacitors on XIN/XOUT",
            "External SPI flash (W25Q128) and 27R series resistors on USB D+/D-",
            "100nF decoupling capacitor per IOVDD pin",
        ],
        "design_gotchas": [
            "RUN pin (26) has an internal pull-up; add a tactile button to GND for hardware reset.",
        ],
    },
    "stm32f103c8t6": {
        "operating_voltage": "2.0V – 3.6V (nominal 3.3V)",
        "abs_max_voltage": "4.0V max on VDD",
        "key_specs": [
            "72MHz ARM Cortex-M3, 64KB Flash, 20KB SRAM, I2C (PB6/PB7), UART (PA9/PA10), SWD (PA13/PA14)",
        ],
        "required_externals": [
            "10k pulldown on BOOT0 (pin 44) for normal flash boot",
            "100nF decoupling cap per VDD/VSS pair + 100nF cap on NRST",
        ],
        "design_gotchas": [
            "Expose SWDIO/SWCLK/GND/3V3 on a 1x4 header for ST-Link flashing.",
        ],
    },
    "ams1117_3v3": {
        "operating_voltage": "VIN 4.5V – 12V (nominal 5V USB); VOUT 3.3V up to 800mA",
        "abs_max_voltage": "15V max on VIN",
        "key_specs": [
            "Fixed 3.3V LDO, dropout voltage 1.1V typ (1.3V max at 800mA)",
            "Thermal resistance ~60C/W on SOT-223 with copper pour; keep dissipation (VIN-3.3)*I <= 1W",
        ],
        "required_externals": [
            "10uF ceramic or tantalum capacitor on VOUT to GND for loop stability",
            "10uF ceramic capacitor on VIN to GND close to pin 3",
        ],
        "design_gotchas": [
            "Cannot regulate 3.7V LiPo down to 3.3V cleanly because dropout is 1.1V — use AP2112K-3.3 instead for LiPo.",
            "SOT-223 tab (pin 4) is internally connected to VOUT (pin 2), NOT GND.",
        ],
    },
    "ap2112k_3v3": {
        "operating_voltage": "VIN 3.55V – 6.0V; VOUT 3.3V up to 600mA",
        "abs_max_voltage": "6.5V max on VIN",
        "key_specs": [
            "Ultra-low dropout 250mV typ at 600mA — works directly from 3.7V LiPo or 5V USB",
            "Low 55uA quiescent current; active-high EN pin",
        ],
        "required_externals": [
            "1uF-10uF ceramic capacitors on VIN and VOUT",
            "Tie EN (pin 3) to VIN (or MCU control) — do not leave floating",
        ],
        "design_gotchas": [
            "Max input is 6.0V — do not use on 9V or 12V barrel jacks (use MP1584EN buck instead).",
        ],
    },
    "mp1584en_buck": {
        "operating_voltage": "VIN 4.5V – 24V (Circuiter 24V safety cap); VOUT adjustable 0.8V – 20V up to 3A",
        "abs_max_voltage": "28V absolute max on VIN (Circuiter caps boards at 24V DC)",
        "key_specs": [
            "High-efficiency step-down buck converter up to 1.5MHz switching (MPS EV1584-J-00A reference)",
            "Ideal for 12V or 24V DC barrel jack inputs where an LDO would overheat",
            "Feedback reference VFB = 0.8V: VOUT = 0.8V * (1 + R_FB1 / R_FB2)",
        ],
        "required_externals": [
            "Shielded power inductor (e.g. 4.7uH 2A) tightly next to SW pin + feedback divider to FB (0.8V ref)",
            "100nF bootstrap cap between BST and SW + SS14/SS34 Schottky catch diode + 22uF input/output ceramic caps",
            "Solid B.Cu GND copper pour underneath the power stage to shield magnetic fields and minimize return impedance",
        ],
        "design_gotchas": [
            "Pack C_IN, L1, D1, C_BST, and C_OUT tightly next to U1 to minimize the high-di/dt switching hot-loop area.",
            "Place feedback resistors R_FB1/R_FB2 on the quiet side of U1 away from inductor L1 magnetic flux.",
            "Route with 45-degree chamfered traces and never route FB, I2C, or analog signals under L1 or SW.",
        ],
    },
    "tps62203_3v3": {
        "operating_voltage": "VIN 2.5V – 6.0V (fixed 3.3V VOUT up to 300mA, >92% efficiency)",
        "abs_max_voltage": "7.0V absolute max on VIN (do not use on 9V/12V inputs)",
        "key_specs": [
            "1MHz synchronous step-down buck converter in SOT-23-5 (TI SLVU078 TPS62203EVM reference)",
            "No external catch diode or feedback divider required (internal 3.3V FB connects directly to VOUT)",
        ],
        "required_externals": [
            "4.7uH shielded inductor tightly adjacent to SW (pin 5) + 4.7uF-10uF ceramic C_IN and C_OUT",
            "Tie EN (pin 3) to VIN for auto-enable; add solid B.Cu GND copper pour for low-EMI return current",
        ],
        "design_gotchas": [
            "Keep the VIN -> C_IN -> GND and SW -> L1 -> C_OUT loops as tight as possible.",
            "Keep sensitive sensor/I2C traces outside the L1 inductor magnetic keepout zone.",
        ],
    },
    "inductor_4x4": {
        "operating_voltage": "Up to 2A DC saturation current (4.7uH shielded SMD power inductor)",
        "abs_max_voltage": "N/A (passive magnetic component)",
        "key_specs": [
            "4x4mm SMD power inductor for 500kHz-2MHz buck/boost converters",
        ],
        "required_externals": [
            "Place tightly adjacent to switching regulator SW pin and output capacitor C_OUT",
        ],
        "design_gotchas": [
            "Magnetic flux radiates around and beneath the inductor: keep sensitive FB, analog, I2C, SPI, and clock traces out of the inductor keepout zone on both F.Cu and B.Cu.",
        ],
    },
    "usb_c_power_6p": {
        "operating_voltage": "5.0V VBUS (up to 3.0A with 5.1k CC pulldowns)",
        "abs_max_voltage": "20V max mechanical/electrical rating (5V power-only sink mode)",
        "key_specs": [
            "Reversible USB-C receptacle; A4/B9 = VBUS, A1/B12 = GND, A5 = CC1, B5 = CC2",
        ],
        "required_externals": [
            "TWO separate 5.1k (1%) pulldown resistors: one on CC1 to GND and one on CC2 to GND",
        ],
        "design_gotchas": [
            "Never short CC1 and CC2 together to share one resistor — active E-marked USB-C cables will fail to supply 5V.",
            "Place on the board edge so the USB-C plug seats cleanly.",
        ],
    },
    "bme280": {
        "operating_voltage": "1.71V – 3.6V (nominal 3.3V on VDD and VDDIO)",
        "abs_max_voltage": "4.25V max (NOT 5V tolerant)",
        "key_specs": [
            "Temperature (-40 to +85C, ±1.0C), Humidity (0-100% RH), Pressure (300-1100 hPa)",
            "I2C address 0x76 when SDO=GND, 0x77 when SDO=VDDIO",
        ],
        "required_externals": [
            "Tie CSB (pin 2) to 3V3 to select I2C mode",
            "100nF decoupling capacitor close to VDD/VDDIO",
            "4.7k I2C pull-up resistors on SDI (SDA) and SCK (SCL)",
        ],
        "design_gotchas": [
            "Place far away from LDO regulators and Wi-Fi modules so board self-heating does not skew temperature readings.",
        ],
    },
    "sht30_temp_hum": {
        "operating_voltage": "2.15V – 5.5V (nominal 3.3V)",
        "abs_max_voltage": "6.0V max",
        "key_specs": [
            "High-accuracy ±0.2C temperature and ±2% RH humidity sensor over I2C",
            "Address 0x44 (ADDR=GND) or 0x45 (ADDR=VDD)",
        ],
        "required_externals": [
            "100nF decoupling cap + 4.7k I2C pull-ups on SDA/SCL",
        ],
        "design_gotchas": [
            "Keep away from heat sources (regulators, high-current LEDs).",
        ],
    },
    "tmp102_temp": {
        "operating_voltage": "1.4V – 3.6V (nominal 3.3V)",
        "abs_max_voltage": "4.0V max",
        "key_specs": [
            "12-bit 0.0625C resolution I2C temperature sensor with hardware ALERT comparator output",
            "Programmable T_HIGH / T_LOW thresholds (e.g. trigger red LED above 30C)",
        ],
        "required_externals": [
            "100nF decoupling cap + 4.7k pull-ups on SDA/SCL and 10k pull-up on open-drain ALERT",
        ],
        "design_gotchas": [
            "ALERT is open-drain active-low by default.",
        ],
    },
    "ao3400a_nmos": {
        "operating_voltage": "VDS up to 30V, ID up to 5.7A, logic-level VGS(th) ~1.0V (fully on at 3.3V)",
        "abs_max_voltage": "VDS 30V max, VGS ±12V max",
        "key_specs": [
            "Low RDS(on) ~28mOhm at VGS=4.5V (~35mOhm at 3.3V) in SOT-23 JLCPCB Basic package",
            "Pin 1 = Gate, Pin 2 = Source, Pin 3 = Drain",
        ],
        "required_externals": [
            "100R series gate resistor to limit GPIO surge + 100k gate pulldown to GND so load stays OFF during MCU reset",
        ],
        "design_gotchas": [
            "Add a flyback diode (SS14) across inductive loads like relays, solenoids, or DC motors.",
        ],
    },
    "ch340c_usb_uart": {
        "operating_voltage": "3.3V or 5V (built-in oscillator — no external 12MHz crystal needed)",
        "abs_max_voltage": "5.5V max on VCC",
        "key_specs": [
            "USB 2.0 full-speed to UART serial bridge up to 2Mbps with DTR/RTS auto-reset support",
        ],
        "required_externals": [
            "When powered at 3.3V, tie V3 (pin 4) directly to VCC (3V3); at 5V, decouple V3 with 100nF to GND",
        ],
        "design_gotchas": [
            "Cross TXD -> MCU RX and RXD -> MCU TX.",
        ],
    },
    "drv8833_motor": {
        "operating_voltage": "VM 2.7V – 10.8V, up to 1.5A RMS per H-bridge",
        "abs_max_voltage": "11.8V max on VM",
        "key_specs": [
            "Dual H-bridge motor driver for 2x DC motors or 1x bipolar stepper with thermal/overcurrent protection",
        ],
        "required_externals": [
            "10uF+ bulk electrolytic/ceramic cap close to VM and 10k pull-up on NSLEEP (or MCU GPIO)",
        ],
        "design_gotchas": [
            "Do not power high-current motors through a small 3.3V LDO — feed VM directly from 5V VBUS or battery.",
        ],
    },
}

_SYNONYMS: dict[str, list[str]] = {
    "temp": ["temperature", "thermal", "bme280", "sht30", "tmp102", "ds18b20"],
    "temperature": ["temp", "thermal", "bme280", "sht30", "tmp102", "ds18b20"],
    "humidity": ["bme280", "sht30", "weather", "sensor"],
    "weather": ["bme280", "sht30", "temperature", "humidity", "pressure"],
    "wifi": ["wi-fi", "esp32", "esp32_c3_mini_1", "esp32_s3_wroom_1"],
    "bluetooth": ["ble", "esp32", "esp32_c3_mini_1"],
    "ble": ["bluetooth", "esp32", "esp32_c3_mini_1"],
    "usbc": ["usb", "usb-c", "vbus", "cc1", "cc2"],
    "usb": ["usb-c", "vbus", "ch340c", "cp2102n", "esd"],
    "led": ["light", "indicator", "red", "green", "blue", "ws2812b"],
    "light": ["led", "bh1750", "lux", "indicator"],
    "motor": ["drv8833", "h-bridge", "stepper", "driver"],
    "display": ["oled", "ssd1306", "screen", "i2c"],
    "screen": ["oled", "ssd1306", "display"],
    "buck": ["step-down", "mp1584en", "tps62203", "regulator"],
    "ldo": ["regulator", "ams1117", "ap2112k", "dropout"],
    "lipo": ["battery", "ap2112k", "low-dropout"],
    "mosfet": ["switch", "ao3400a", "driver", "relay", "buzzer"],
    "alarm": ["buzzer", "red", "led", "alert", "tmp102"],
    "qwiic": ["stemma", "i2c", "jst", "expansion"],
    "imu": ["accelerometer", "gyroscope", "mpu6050", "motion"],
    "current": ["ina219", "power", "monitor"],
}


def _tokenize(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9_]+", text.lower())
    expanded: list[str] = []
    for tok in raw:
        expanded.append(tok)
        if tok in _SYNONYMS:
            expanded.extend(_SYNONYMS[tok])
    return expanded


def build_datasheet_cards() -> dict[str, DatasheetCard]:
    """Build the complete dictionary of DatasheetCard entries for all verified parts."""
    cards: dict[str, DatasheetCard] = {}
    for key, tmpl in VERIFIED_PARTS.items():
        curated = _CURATED_CARDS.get(key, {})
        pin_summary = ", ".join(f"{p.number}:{p.name}" for p in tmpl.pins)
        default_specs = [
            f"Package: {tmpl.footprint}; LCSC: {tmpl.default_lcsc} ({'JLCPCB Basic' if tmpl.default_basic else 'Extended'})",
            f"Verified pins: {pin_summary}",
            tmpl.role_simple,
        ]
        cards[key] = DatasheetCard(
            part_key=key,
            part_name=tmpl.name,
            category=tmpl.category,
            lcsc_part=tmpl.default_lcsc,
            operating_voltage=str(curated.get("operating_voltage", "Low-voltage DC (<= 24V; check datasheet)")),
            abs_max_voltage=str(curated.get("abs_max_voltage", "See manufacturer datasheet; never exceed 24V DC")),
            key_specs=list(curated.get("key_specs", default_specs)),  # type: ignore[arg-type]
            required_externals=list(curated.get("required_externals", [])),  # type: ignore[arg-type]
            design_gotchas=list(curated.get("design_gotchas", [])),  # type: ignore[arg-type]
            citation=tmpl.datasheet_ref,
        )
    return cards


DATASHEET_CARDS: dict[str, DatasheetCard] = build_datasheet_cards()


def _card_text(card: DatasheetCard) -> str:
    primary = " ".join(
        [
            card.part_key,
            card.part_name,
            card.category,
            card.lcsc_part,
            card.operating_voltage,
            " ".join(card.key_specs),
        ]
    )
    secondary = " ".join(
        [
            card.abs_max_voltage,
            " ".join(card.required_externals),
            " ".join(card.design_gotchas),
            card.citation,
        ]
    )
    # Weight primary identity and specs higher than secondary gotcha mentions
    return f"{primary} {primary} {secondary}"


def search_datasheets(
    query: str,
    *,
    top_k: int = 5,
    category: Optional[str] = None,
) -> list[DatasheetSearchResult]:
    """Retrieve the top-k most relevant datasheet cards using deterministic BM25-style scoring."""
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []

    candidates = [
        c for c in DATASHEET_CARDS.values()
        if not category or c.category.lower() == category.strip().lower()
    ]
    if not candidates:
        return []

    doc_tokens: list[tuple[DatasheetCard, Counter[str], int]] = []
    df: Counter[str] = Counter()
    for card in candidates:
        toks = re.findall(r"[a-z0-9_]+", _card_text(card).lower())
        counts = Counter(toks)
        doc_tokens.append((card, counts, len(toks)))
        for t in counts:
            df[t] += 1

    n_docs = len(doc_tokens)
    avgdl = sum(dl for _, _, dl in doc_tokens) / max(1, n_docs)
    k1 = 1.5
    b = 0.75

    results: list[DatasheetSearchResult] = []
    q_counts = Counter(q_tokens)
    for card, counts, dl in doc_tokens:
        score = 0.0
        for term, q_wt in q_counts.items():
            tf = counts.get(term, 0)
            if tf == 0:
                continue
            idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))
            score += min(q_wt, 2) * idf * ((tf * (k1 + 1.0)) / denom)
        # Small boost for exact part_key or part_name substring match
        q_lower = query.lower()
        if card.part_key in q_lower or card.part_name.lower() in q_lower:
            score += 4.0
        if score > 0.0:
            results.append(DatasheetSearchResult(score=round(score, 4), card=card))

    results.sort(key=lambda r: (-r.score, r.card.part_key))
    return results[: max(1, top_k)]


def build_rag_context(prompt: str, *, top_k: int = 5) -> str:
    """Format top retrieved datasheet cards into a compact Markdown block for LLM prompts."""
    hits = search_datasheets(prompt, top_k=top_k)
    if not hits:
        return ""
    lines = ["Relevant Datasheet Notes (cite these in `b.explain(...)` and obey all voltage/external rules):"]
    for h in hits:
        c = h.card
        lines.append(
            f"- **{c.part_name}** (`{c.part_key}`, LCSC `{c.lcsc_part}`, {c.citation}): "
            f"Op={c.operating_voltage}; AbsMax={c.abs_max_voltage}."
        )
        if c.required_externals:
            lines.append(f"  Required externals: {'; '.join(c.required_externals)}")
        if c.design_gotchas:
            lines.append(f"  Gotchas: {'; '.join(c.design_gotchas)}")
    return "\n".join(lines)
