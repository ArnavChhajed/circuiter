"""Interactive Hardware Advisor chatbot for Circuiter Studio.

Asks targeted clarifying questions about major PCB design decisions
(power supply, MCU/connectivity, peripherals, mechanical mounting, JLCPCB cost)
with opinionated engineering recommendations, and synthesizes a ready-to-build
prompt once the user confirms or picks their preferences.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from circuiter.agent.providers import LLMMessage, create_provider
from circuiter.ir.schema import CircuitIR


class AdvisorOption(BaseModel):
    label: str
    value: str
    recommended: bool = False
    reason: str = ""


class AdvisorQuestion(BaseModel):
    id: str
    topic: str
    question: str
    why_it_matters: str = ""
    options: list[AdvisorOption] = Field(default_factory=list)


class AdvisorMessage(BaseModel):
    role: str
    text: str


class AdvisorResponse(BaseModel):
    reply: str
    mode: str = "design"  # "design" or "edit"
    questions: list[AdvisorQuestion] = Field(default_factory=list)
    suggested_prompt: str = ""
    ready_to_build: bool = False
    provider: str = "demo"


_ADVISOR_SYSTEM_PROMPT = """You are Circuiter's Senior Hardware Design Advisor inside Circuiter Studio.
Your job is to help users design safe, low-voltage (<=24V DC) JLCPCB-manufacturable PCBs.
When a user describes a circuit idea (or asks about their current board):
1. Give a concise, friendly, plain-English engineering reply (2-4 sentences).
2. Identify the 2-3 most important engineering decisions that aren't fully specified yet (e.g. power source & voltage rail, MCU/wireless choice, sensor/display/I/O, mounting holes/form factor, JLCPCB Basic part cost optimization).
3. For each decision, provide 2-3 concrete options and mark ONE option with recommended=true and a short plain-English reason.
4. Provide a clean `suggested_prompt` combining everything the user already asked for with your recommended defaults so they can click "Build This Board" immediately if they want.
5. Never suggest mains AC (>24V DC), high-voltage, medical, or bare Li-ion BMS circuits.

Return ONLY valid JSON matching this schema:
{
  "reply": "string",
  "ready_to_build": true,
  "suggested_prompt": "string",
  "questions": [
    {
      "id": "power",
      "topic": "Power & Voltage Rail",
      "question": "How should this board be powered?",
      "why_it_matters": "Determines regulator choice, thermal headroom, and BOM cost.",
      "options": [
        {"label": "USB-C 5V -> 3.3V LDO", "value": "USB-C 5V to 3.3V AMS1117 regulator", "recommended": true, "reason": "Uses JLCPCB Basic parts with zero extended feeder fees."}
      ]
    }
  ]
}
"""


def _deterministic_advise(
    message: str,
    history: list[AdvisorMessage],
    current_ir: Optional[CircuitIR] = None,
) -> AdvisorResponse:
    """Rich, zero-key hardware advisor that gives genuine engineering guidance."""
    combined = " ".join([*(m.text for m in history if m.role == "user"), message]).strip()
    low = combined.lower()

    # Safety check
    if any(k in low for k in ("120v", "230v", "240v", "mains", "ac wall", "high voltage", "bms")):
        return AdvisorResponse(
            reply=(
                "For safety, Circuiter is limited to low-voltage DC circuits (24V DC and below) "
                "and excludes mains AC or bare Li-ion BMS protection circuits. "
                "If you'd like, we can redesign this using a safe 5V USB-C or 12V DC wall adapter input!"
            ),
            mode="edit" if current_ir else "design",
            ready_to_build=False,
            suggested_prompt="USB-C 5V to 3.3V ESP32-C3 sensor board with status LED and M3 mounting holes",
            questions=[
                AdvisorQuestion(
                    id="safe_power",
                    topic="Safe Low-Voltage Power Input",
                    question="Which safe DC power input would you like to use instead?",
                    why_it_matters="Keeps the PCB safe to prototype on your desk without mains isolation hazards.",
                    options=[
                        AdvisorOption(
                            label="USB-C 5V -> 3.3V (Recommended)",
                            value="USB-C 5V to 3.3V regulated power",
                            recommended=True,
                            reason="Plug into any laptop or phone charger; standard 5.1k CC resistors included.",
                        ),
                        AdvisorOption(
                            label="12V DC Barrel -> 5V / 3.3V",
                            value="12V DC input stepped down to 3.3V",
                            recommended=False,
                            reason="Good for higher-current sensors or LED strips while staying under 24V.",
                        ),
                    ],
                )
            ],
            provider="demo",
        )

    # Existing board review / edit advisor
    if current_ir is not None:
        comp_refs = {c.ref.upper() for c in current_ir.components}
        comp_names = " ".join((c.name + " " + c.value).lower() for c in current_ir.components)
        has_led = any("led" in (c.name + " " + c.value).lower() or c.ref.upper().startswith("D") for c in current_ir.components)
        has_btn = any("sw" in c.ref.upper() or "button" in c.name.lower() for c in current_ir.components)
        has_oled = "oled" in comp_names or "ssd1306" in comp_names
        has_qwiic = "qwiic" in comp_names or "jst" in comp_names
        has_holes = len(current_ir.board.mounting_holes) > 0

        questions: list[AdvisorQuestion] = []
        suggestions: list[str] = []

        if not has_btn:
            suggestions.append("a tactile reset button")
            questions.append(
                AdvisorQuestion(
                    id="reset_io",
                    topic="Debugging & User Input",
                    question="Add a tactile reset / user button to this board?",
                    why_it_matters="Makes flashing firmware and recovering locked-up MCUs effortless without unplugging USB-C.",
                    options=[
                        AdvisorOption(
                            label="Add Reset Button",
                            value="Add a tactile reset push-button wired to ESP_EN",
                            recommended=True,
                            reason="Costs ~$0.02 (JLCPCB Basic) and saves huge debugging time.",
                        ),
                        AdvisorOption(
                            label="Keep Minimal (No Button)",
                            value="Keep current button layout without adding switches",
                            recommended=False,
                            reason="Saves board area if you only reset via power cycling.",
                        ),
                    ],
                )
            )
        if not has_oled or not has_qwiic:
            questions.append(
                AdvisorQuestion(
                    id="expansion",
                    topic="Display & Sensor Expansion",
                    question="Want to add a plug-and-play I2C port or OLED display?",
                    why_it_matters="A Qwiic/STEMMA QT header lets you daisy-chain extra sensors later without re-spinning the PCB.",
                    options=[
                        AdvisorOption(
                            label="Add Qwiic I2C Expansion Port",
                            value="Add a 4-pin Qwiic I2C expansion connector with 4.7k pull-ups",
                            recommended=not has_qwiic,
                            reason="Future-proofs your PCB for any 3.3V I2C sensor.",
                        ),
                        AdvisorOption(
                            label="Add 0.96\" OLED Display Header",
                            value="Add an I2C SSD1306 OLED display header",
                            recommended=has_qwiic and not has_oled,
                            reason="Shows live readings right on the board with only 4 pins.",
                        ),
                    ],
                )
            )
        if not has_led or not has_holes:
            opts = []
            if not has_led:
                opts.append(
                    AdvisorOption(
                        label="Add Green Power Status LED",
                        value="Add a green 3.3V power status LED indicator with 1k resistor",
                        recommended=True,
                        reason="Instant visual confirmation that your 3.3V rail is healthy.",
                    )
                )
            if not has_holes:
                opts.append(
                    AdvisorOption(
                        label="Add 4x M3 Mounting Holes",
                        value="Add 4 corner M3 mounting holes",
                        recommended=not opts,
                        reason="Lets you screw the board cleanly into a 3D-printed enclosure.",
                    )
                )
            questions.append(
                AdvisorQuestion(
                    id="polish",
                    topic="Hardware Polish & Enclosure",
                    question="Which usability upgrade would help most?",
                    why_it_matters="Small touches like status LEDs and M3 holes turn a prototype into a real product.",
                    options=opts,
                )
            )

        reply = (
            f"I reviewed **{current_ir.project_name}** ({len(current_ir.components)} parts, "
            f"{len(current_ir.nets)} nets, {current_ir.board.width_mm:g}x{current_ir.board.height_mm:g} mm). "
            f"Pick any upgrade below or tell me specifically what you want changed — I'll preview the exact Hardware Diff before committing."
        )
        suggested = message if len(message.split()) >= 4 else (
            "Add a tactile reset push-button wired to ESP_EN" if not has_btn else "Add a green 3.3V status LED indicator"
        )
        return AdvisorResponse(
            reply=reply,
            mode="edit",
            questions=questions[:3],
            suggested_prompt=suggested,
            ready_to_build=True,
            provider="demo",
        )

    # New board planning advisor
    has_power = any(k in low for k in ("usb", "5v", "3.3v", "lipo", "battery", "12v", "barrel"))
    has_mcu = any(k in low for k in ("esp32", "rp2040", "stm32", "atmega", "mcu", "wifi", "wi-fi", "ble", "bluetooth", "breakout", "power supply"))
    has_sensor = any(k in low for k in ("bme280", "temp", "humid", "sensor", "oled", "display", "qwiic", "i2c", "motor", "relay"))
    has_mech = any(k in low for k in ("mounting", "m3", "hole", "enclosure", "compact", "size", "4-layer", "4 layer"))

    questions = []
    if not has_power:
        questions.append(
            AdvisorQuestion(
                id="power",
                topic="1. Power Supply & Voltage Rail",
                question="How should this board be powered?",
                why_it_matters="Sets the connector, voltage regulator, and whether you pay JLCPCB Extended feeder fees.",
                options=[
                    AdvisorOption(
                        label="USB-C 5V -> 3.3V LDO",
                        value="USB-C powered 5V to 3.3V regulated",
                        recommended=True,
                        reason="Universal cable, 5.1k CC resistors, 100% JLCPCB Basic parts ($0 extra feeder fee).",
                    ),
                    AdvisorOption(
                        label="USB-C + Low-Dropout 3.3V (Battery-Friendly)",
                        value="USB-C powered with low-dropout 3.3V regulation",
                        recommended=False,
                        reason="Better headroom if you later attach a regulated 3.7V–4.2V supply.",
                    ),
                ],
            )
        )

    if not has_mcu:
        questions.append(
            AdvisorQuestion(
                id="mcu",
                topic="2. Brain / Microcontroller",
                question="Does this board need wireless connectivity or just local control?",
                why_it_matters="Choosing the right MCU avoids overpaying or running out of pins/Wi-Fi later.",
                options=[
                    AdvisorOption(
                        label="ESP32-C3 (Wi-Fi + BLE)",
                        value="ESP32-C3 Wi-Fi/BLE microcontroller",
                        recommended=True,
                        reason="Best all-around choice: native USB, Wi-Fi/BLE, compact, and widely stocked on JLCPCB.",
                    ),
                    AdvisorOption(
                        label="Pure Breakout (No MCU)",
                        value="regulated power breakout with 3.3V/GND output header",
                        recommended=False,
                        reason="Smallest, cheapest board when an external dev board will control it.",
                    ),
                ],
            )
        )

    if not has_sensor:
        questions.append(
            AdvisorQuestion(
                id="peripherals",
                topic="3. Sensors, Display & Indicators",
                question="Which peripherals or status indicators should we include?",
                why_it_matters="Adding I2C pull-ups, status LEDs, or a Qwiic port now saves a second PCB spin.",
                options=[
                    AdvisorOption(
                        label="BME280 Temp/Humidity + Alert LED",
                        value="with BME280 temperature and humidity sensor and red alert LED",
                        recommended=True,
                        reason="Great complete starter sensor node with visual threshold feedback.",
                    ),
                    AdvisorOption(
                        label="OLED Display + Qwiic I2C Port",
                        value="with OLED display header, Qwiic I2C port, and reset button",
                        recommended=False,
                        reason="Ideal for a portable readout or expandable sensor hub.",
                    ),
                    AdvisorOption(
                        label="Green Power LED + Reset Button",
                        value="with green status LED and tactile reset button",
                        recommended=False,
                        reason="Clean, minimal essentials for reliable bring-up.",
                    ),
                ],
            )
        )

    if not has_mech:
        questions.append(
            AdvisorQuestion(
                id="mechanical",
                topic="Mechanical & Enclosure",
                question="Do you want corner mounting holes for a case or standoffs?",
                why_it_matters="Corner M3 holes add $0 to JLCPCB fab cost and make mounting effortless.",
                options=[
                    AdvisorOption(
                        label="4x M3 Corner Mounting Holes",
                        value="with M3 mounting holes",
                        recommended=True,
                        reason="Standard 3.2mm drill fits M3 screws and nylon standoffs cleanly.",
                    ),
                    AdvisorOption(
                        label="No Mounting Holes (Ultra-Compact)",
                        value="compact outline without mounting holes",
                        recommended=False,
                        reason="Maximizes routing space on tight enclosures.",
                    ),
                ],
            )
        )

    # Synthesize a crisp, ready-to-build prompt incorporating defaults
    parts = [combined] if combined else ["Design a PCB"]
    if not has_power:
        parts.append("USB-C powered 5V to 3.3V regulated")
    if not has_mcu and "breakout" not in low:
        parts.append("with ESP32-C3")
    if not has_sensor and "led" not in low:
        parts.append("and green status LED")
    if not has_mech:
        parts.append("and M3 mounting holes")
    suggested_prompt = " ".join(p.strip() for p in parts if p.strip())
    suggested_prompt = re.sub(r"\s+", " ", suggested_prompt).strip()

    if questions:
        reply = (
            "Great starting idea! Before I generate the schematic and routed PCB, "
            "here are the key hardware decisions that matter most for reliability and JLCPCB cost. "
            "Click your preferences below (my top picks are badged **Recommended**), or hit **Build This Board** right away."
        )
    else:
        reply = (
            "Your specification covers power, core architecture, peripherals, and mechanical details cleanly! "
            "You're ready to click **Build This Board** to generate the verified schematic, routed 2-layer PCB, BOM, and plain-English engineering walkthrough."
        )

    return AdvisorResponse(
        reply=reply,
        mode="design",
        questions=questions[:3],
        suggested_prompt=suggested_prompt,
        ready_to_build=True,
        provider="demo",
    )


def advise_circuit(
    message: str,
    *,
    history: Optional[list[AdvisorMessage]] = None,
    current_ir: Optional[CircuitIR] = None,
    provider_name: str = "demo",
    user_memory_context: str = "",
) -> AdvisorResponse:
    """Run the interactive Hardware Advisor using an LLM when configured, else deterministic fallback."""
    hist = history or []
    if provider_name != "demo":
        try:
            prov = create_provider(provider_name)
            if prov.name != "demo":
                ctx_lines = []
                if user_memory_context:
                    ctx_lines.append(user_memory_context)
                if current_ir is not None:
                    comp_summary = ", ".join(f"{c.ref}:{c.value or c.name}" for c in current_ir.components[:20])
                    ctx_lines.append(
                        f"Current board: {current_ir.project_name} ({current_ir.board.width_mm}x{current_ir.board.height_mm}mm, "
                        f"{current_ir.board.layers}-layer). Components: {comp_summary}."
                    )
                for m in hist[-6:]:
                    ctx_lines.append(f"{m.role.upper()}: {m.text}")
                ctx_lines.append(f"USER: {message}")
                llm_resp = prov.generate(
                    [
                        LLMMessage(role="system", content=_ADVISOR_SYSTEM_PROMPT),
                        LLMMessage(role="user", content="\n".join(ctx_lines)),
                    ],
                    temperature=0.3,
                )
                match = re.search(r"\{.*\}", llm_resp.content, re.DOTALL)
                if match:
                    data: dict[str, Any] = json.loads(match.group(0))
                    parsed = AdvisorResponse.model_validate(
                        {
                            "reply": data.get("reply", ""),
                            "mode": "edit" if current_ir else "design",
                            "questions": data.get("questions", []),
                            "suggested_prompt": data.get("suggested_prompt", message),
                            "ready_to_build": bool(data.get("ready_to_build", True)),
                            "provider": prov.name,
                        }
                    )
                    if parsed.reply:
                        return parsed
        except Exception:
            pass

    resp = _deterministic_advise(message, hist, current_ir)
    if user_memory_context and resp.mode == "design" and resp.ready_to_build:
        from circuiter.agent.memory import apply_memory_defaults_to_prompt

        updated_prompt = apply_memory_defaults_to_prompt(resp.suggested_prompt, user_memory_context)
        if updated_prompt != resp.suggested_prompt:
            resp.suggested_prompt = updated_prompt
            pref_lines = [ln[2:] for ln in user_memory_context.splitlines() if ln.startswith("- ")]
            if pref_lines:
                resp.reply = f"{resp.reply}\n\n*Applied your saved hardware memory defaults: {'; '.join(pref_lines[:3])}.*"
    return resp
