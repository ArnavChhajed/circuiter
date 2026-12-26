"""Provider-agnostic LLM adapters (OpenAI, Anthropic, Gemini) + keyless DemoProvider.

Uses `httpx` directly so Circuiter has zero heavy provider SDK lock-in and works
with OpenAI, Anthropic, Google Gemini, or any OpenAI-compatible endpoint (Groq,
OpenRouter, local vLLM/Ollama). When no API key is configured, `DemoProvider`
emits valid, datasheet-verified `CircuitBuilder` Python code offline so the full
agent -> KiCad -> ERC/DRC -> explanation loop can be tested immediately.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional, Protocol

import httpx
from pydantic import BaseModel, Field


class LLMMessage(BaseModel):
    """A single chat turn sent to an LLM provider."""

    role: str = Field(..., description="'system', 'user', or 'assistant'")
    content: str


class LLMResponse(BaseModel):
    """Structured response returned by any LLM provider."""

    content: str
    provider: str
    model: str
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


class LLMProvider(Protocol):
    """Minimal provider interface implemented by all adapters."""

    provider_name: str
    model: str

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse: ...


class OpenAIProvider:
    """Adapter for OpenAI (and any OpenAI-compatible /v1/chat/completions endpoint)."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = "gpt-4o",
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 60.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAIProvider.")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_s)

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
        resp = self._client.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "temperature": temperature,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return LLMResponse(
            content=content,
            provider=self.provider_name,
            model=self.model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )


class AnthropicProvider:
    """Adapter for Anthropic Messages API (/v1/messages)."""

    provider_name = "anthropic"

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = "claude-sonnet-4-20250514",
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 60.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for AnthropicProvider.")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_s)

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
        system_parts = [m.content for m in messages if m.role == "system"]
        chat_msgs = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": temperature,
            "messages": chat_msgs,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)

        resp = self._client.post(
            f"{self.base_url}/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        blocks = data.get("content") or []
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage") or {}
        return LLMResponse(
            content=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
        )


class GeminiProvider:
    """Adapter for Google Gemini generateContent REST API."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = "gemini-2.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_s: float = 60.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiProvider.")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_s)

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in messages
            if m.role != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

        resp = self._client.post(
            f"{self.base_url}/models/{self.model}:generateContent",
            headers={
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            },
            json=payload,
        )
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"Gemini API request failed with HTTP {exc.response.status_code}"
            ) from None
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        text = "\n".join(p.get("text", "") for p in parts if "text" in p)
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            content=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=usage.get("candidatesTokenCount"),
        )


class DemoProvider:
    """Keyless local provider for offline demos, benchmarks, and deterministic testing.

    Recognizes common low-voltage DC board prompts (USB-C 3.3V power, ESP32-C3,
    BME280 I2C sensor, status LED, reset/boot button) and common edit instructions,
    emitting clean, datasheet-verified `CircuitBuilder` Python code.
    """

    provider_name = "demo"
    model = "circuiter-demo-v1"

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
        # Find the original user task prompt (first non-system message)
        user_msgs = [m.content for m in messages if m.role == "user"]
        prompt = user_msgs[0] if user_msgs else "3.3V USB-C power board"
        low = prompt.lower()

        if "existing circuitir" in low or "edit instruction:" in low:
            code = self._emit_edit_code(prompt)
        else:
            code = self._emit_design_code(prompt)

        return LLMResponse(
            content=f"```python\n{code}\n```",
            provider=self.provider_name,
            model=self.model,
        )

    def _extract_design_request(self, prompt: str) -> str:
        m = re.search(
            r"for this request:\s*\n(.*?)(?:\n\nUse built-in|\Z)",
            prompt,
            flags=re.DOTALL | re.IGNORECASE,
        )
        return m.group(1).strip() if m else prompt.strip()

    def _extract_edit_instruction(self, prompt: str) -> str:
        m = re.search(
            r"Edit instruction:\s*\n(.*?)(?:\n\nStart with|\Z)",
            prompt,
            flags=re.DOTALL | re.IGNORECASE,
        )
        return m.group(1).strip() if m else prompt.strip()

    def _emit_design_code(self, prompt: str) -> str:
        request = self._extract_design_request(prompt)
        low = request.lower()

        # Check if request targets a specialized architecture covered by the verified board corpus
        specialized_keywords = (
            "stm32",
            "rp2040",
            "atmega328",
            "arduino",
            "attiny85",
            "esp32-s3",
            "esp32s3",
            "can bus",
            "tja1050",
            "rs485",
            "rs-485",
            "max485",
            "modbus",
            "mpu6050",
            "imu",
            "ina219",
            "current sensor",
            "sht30",
            "bh1750",
            "lux",
            "ds18b20",
            "1-wire",
            "tmp102",
            "drv8833",
            "motor",
            "ws2812",
            "neopixel",
            "buzzer",
            "mp1584",
            "tps62203",
            "ap2112",
            "lm358",
            "op-amp",
            "opamp",
            "cp2102",
            "ch340",
            "sd card",
            "microsd",
            "eeprom",
            "at24c256",
            "barrel jack",
            "12v",
        )
        if any(k in low for k in specialized_keywords):
            from circuiter.agent.board_rag import retrieve_verified_boards

            matches = retrieve_verified_boards(request, mode="design", top_k=1)
            if matches and matches[0].score >= 2.0:
                code = matches[0].example.builder_code.strip()
                # Derive a request-specific project_name so distinct specialized designs don't collide in shared output dirs
                req_slug = re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:28] or "circuiter_board"
                code = re.sub(
                    r'(CircuitBuilder\(\s*(?:project_name\s*=\s*)?)"[^"]+"',
                    rf'\1"{req_slug}"',
                    code,
                    count=1,
                )
                # Respect explicit negative mounting-hole instructions
                neg_m = list(
                    re.finditer(
                        r"\b(?:without|no)\s+(?:(?:m3|corner|mounting)\s+)+holes?"
                        r"(?:\s*(?:or|and|/)\s*(?:(?:m3|corner|mounting)\s+)+holes?)*\b",
                        low,
                    )
                )
                pos_m = [
                    m
                    for m in re.finditer(
                        r"\b(?:mounting\s+holes?|m3\s+(?:mounting\s+)?holes?|corner\s+(?:m3\s+)?holes?)\b",
                        low,
                    )
                    if not any(nm.start() <= m.start() < nm.end() for nm in neg_m)
                ]
                if neg_m and (not pos_m or neg_m[-1].end() > pos_m[-1].end()):
                    code = "\n".join(
                        ln for ln in code.splitlines() if "add_mounting_holes" not in ln
                    )
                return code

        want_esp32 = any(k in low for k in ("esp32", "wifi", "wi-fi", "ble", "mcu", "microcontroller"))
        want_bme280 = any(k in low for k in ("bme280", "temperature", "humidity", "pressure", "sensor"))
        want_red_alert = any(k in low for k in ("red led", "red light", "alarm", "alert", "above 30"))
        if want_bme280 and want_red_alert:
            want_esp32 = True
        want_led = (
            want_red_alert
            or any(k in low for k in ("led", "indicator", "status", "blink", "light"))
            or not (want_esp32 or want_bme280)
        )
        want_button = any(k in low for k in ("button", "switch", "reset", "boot"))
        want_oled = any(k in low for k in ("oled", "display", "screen", "ssd1306"))
        want_qwiic = any(k in low for k in ("qwiic", "stemma"))
        if want_oled:
            want_esp32 = True

        slug = re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:28] or "circuiter_board"
        peripheral_count = sum(bool(x) for x in (want_esp32, want_bme280, want_oled, want_qwiic, want_button))
        board_w, board_h = (65.0, 45.0) if peripheral_count >= 3 else (50.0, 35.0)
        lines: list[str] = [
            f'b = CircuitBuilder(project_name="{slug}", summary_simple={request!r}, width_mm={board_w}, height_mm={board_h})',
            "",
            "# 1. USB-C 5V power input + CC1/CC2 5.1k pull-down resistors",
            'b.add_verified_part("J1", "usb_c_power_6p")',
            'b.add_verified_part("R_CC1", "resistor_0603", value="5.1k", role_simple="Tells USB-C chargers to supply 5V on CC1.")',
            'b.add_verified_part("R_CC2", "resistor_0603", value="5.1k", role_simple="Tells USB-C chargers to supply 5V on CC2.")',
            'b.connect("USB_CC1", ("J1", "CC1"), ("R_CC1", "1"), description_simple="USB-C CC1 pull-down line")',
            'b.connect("USB_CC2", ("J1", "CC2"), ("R_CC2", "1"), description_simple="USB-C CC2 pull-down line")',
            "",
            "# 2. AMS1117-3.3 linear regulator (5V -> 3.3V) with input/output bulk capacitors",
            'b.add_verified_part("U1", "ams1117_3v3")',
            'b.add_verified_part("C_IN", "capacitor_0603", value="10uF", role_simple="Smooths incoming 5V USB power.")',
            'b.add_verified_part("C_OUT", "capacitor_0603", value="10uF", role_simple="Stabilizes the 3.3V regulator output.")',
            'b.add_power_rail("5V", 5.0, 500.0, "J1", endpoints=[("J1", "VBUS"), ("J1", "VBUS_2"), ("U1", "VIN"), ("C_IN", "1")])',
            'b.add_power_rail("3V3", 3.3, 500.0, "U1", endpoints=[("U1", "VOUT"), ("U1", "VOUT_TAB"), ("C_OUT", "1")])',
            'b.connect("GND", ("J1", "GND"), ("J1", "GND_2"), ("J1", "SHIELD_1"), ("J1", "SHIELD_2"), ("R_CC1", "2"), ("R_CC2", "2"), ("U1", "GND"), ("C_IN", "2"), ("C_OUT", "2"), is_power=True, voltage_v=0.0)',
            'b.explain("Power Stage", "USB-C + AMS1117-3.3 LDO", "Uses a JLCPCB Basic AMS1117-3.3 regulator ($0.06) to step 5V USB power down to a clean 3.3V rail, with two 5.1k CC resistors so modern USB-C chargers actually turn on 5V.", tradeoffs="Linear regulators waste (5V-3.3V)*I as heat; switch to a buck converter above ~400mA.", datasheet_ref="AMS1117 Datasheet; USB Type-C Spec 2.1")',
        ]

        if want_esp32:
            lines.extend(
                [
                    "",
                    "# 3. ESP32-C3-MINI-1 Wi-Fi/BLE microcontroller + EN pull-up + decoupling",
                    'b.add_verified_part("U2", "esp32_c3_mini_1")',
                    'b.add_verified_part("R_EN", "resistor_0603", value="10k", role_simple="Holds ESP32-C3 EN high so the chip boots normally.")',
                    'b.add_decoupling("U2", "3V3", "GND", ref="C_MCU", value="100nF", lcsc_part="C14663")',
                    'b.connect("3V3", ("U2", "3V3"), ("R_EN", "1"), is_power=True, voltage_v=3.3)',
                    'b.connect("GND", ("U2", "GND"), is_power=True, voltage_v=0.0)',
                    'b.connect("ESP_EN", ("U2", "EN"), ("R_EN", "2"), description_simple="ESP32-C3 chip enable line")',
                    'b.explain("Microcontroller", "ESP32-C3-MINI-1", "Pre-certified Wi-Fi + BLE RISC-V module with built-in PCB antenna, avoiding complex RF tuning.", tradeoffs="Requires an antenna keepout zone on the board edge.", datasheet_ref="ESP32-C3-MINI-1 Datasheet v1.5")',
                ]
            )

        if want_bme280:
            lines.extend(
                [
                    "",
                    "# 4. Bosch BME280 I2C environmental sensor + 4.7k I2C pull-ups",
                    'b.add_verified_part("U3", "bme280")',
                    'b.add_verified_part("R_SDA", "resistor_0603", value="4.7k", role_simple="Pulls I2C SDA line high to 3.3V.")',
                    'b.add_verified_part("R_SCL", "resistor_0603", value="4.7k", role_simple="Pulls I2C SCL line high to 3.3V.")',
                    'b.add_decoupling("U3", "3V3", "GND", ref="C_SENS", value="100nF", lcsc_part="C14663")',
                    'b.connect("3V3", ("U3", "VDD"), ("U3", "VDDIO"), ("U3", "CSB"), ("R_SDA", "1"), ("R_SCL", "1"), is_power=True, voltage_v=3.3)',
                    'b.connect("GND", ("U3", "GND_1"), ("U3", "GND_2"), ("U3", "SDO"), is_power=True, voltage_v=0.0)',
                ]
            )
            if want_esp32:
                lines.extend(
                    [
                        'b.connect("I2C_SDA", ("U2", "GPIO8_SDA"), ("U3", "SDI"), ("R_SDA", "2"), description_simple="I2C data bus")',
                        'b.connect("I2C_SCL", ("U2", "GPIO9_SCL"), ("U3", "SCK"), ("R_SCL", "2"), description_simple="I2C clock bus")',
                    ]
                )
            else:
                lines.extend(
                    [
                        'b.connect("I2C_SDA", ("U3", "SDI"), ("R_SDA", "2"), description_simple="I2C data bus")',
                        'b.connect("I2C_SCL", ("U3", "SCK"), ("R_SCL", "2"), description_simple="I2C clock bus")',
                    ]
                )
            lines.append(
                'b.explain("Sensor", "Bosch BME280 over I2C", "CSB is tied to 3V3 to select I2C mode and SDO to GND to fix address 0x76, with 4.7k pull-up resistors on SDA and SCL.", datasheet_ref="Bosch BME280 Datasheet, Table 28")'
            )

        if want_led:
            if want_red_alert:
                led_drive = '("U2", "GPIO2"), ' if want_esp32 else ""
                drive_net = "ALERT_LED_DRV" if want_esp32 else "3V3"
                lines.extend(
                    [
                        "",
                        "# Red threshold/alert LED with 1k current-limiting resistor",
                        'b.add_verified_part("D_ALERT", "led_0603_red", role_simple="Lights up red when the MCU triggers the temperature/alert threshold.")',
                        'b.add_verified_part("R_ALERT", "resistor_0603", value="1k", role_simple="Limits current through the red alert LED.")',
                        f'b.connect("{drive_net}", {led_drive}("R_ALERT", "1"), is_power={not want_esp32}, voltage_v={3.3 if not want_esp32 else None})',
                        'b.connect("ALERT_LED_ANODE", ("R_ALERT", "2"), ("D_ALERT", "A"), description_simple="Current-limited anode for red alert LED")',
                        'b.connect("GND", ("D_ALERT", "K"), is_power=True, voltage_v=0.0)',
                        'b.explain("Alert LED", "Red 0603 LED + 1k resistor on GPIO2", "Driven by the microcontroller GPIO2 whenever the sensor crosses the configured temperature threshold, with a 1k resistor limiting current to ~1.3mA.")',
                    ]
                )
            else:
                lines.extend(
                    [
                        "",
                        "# Power/status LED with 1k current-limiting resistor (~1.3mA on 3.3V)",
                        'b.add_verified_part("D_PWR", "led_0603_green", role_simple="Lights up green whenever 3.3V power is present.")',
                        'b.add_verified_part("R_LED", "resistor_0603", value="1k", role_simple="Limits current through the green status LED so it does not burn out.")',
                        'b.connect("3V3", ("R_LED", "1"), is_power=True, voltage_v=3.3)',
                        'b.connect("LED_ANODE", ("R_LED", "2"), ("D_PWR", "A"), description_simple="Current-limited drive to status LED")',
                        'b.connect("GND", ("D_PWR", "K"), is_power=True, voltage_v=0.0)',
                        'b.explain("Status LED", "Green 0603 LED + 1k resistor", "Uses a 1k resistor on 3.3V to keep LED current gentle (~1.3mA) and clearly visible without wasting power.")',
                    ]
                )

        if (want_oled or want_qwiic) and not want_bme280:
            lines.extend(["", "# 4.7k I2C bus pull-up resistors for OLED/Qwiic", "add_i2c_pullups(b)"])
            if want_esp32:
                lines.extend(
                    [
                        'b.connect("I2C_SDA", ("U2", "GPIO8_SDA"), description_simple="I2C data bus")',
                        'b.connect("I2C_SCL", ("U2", "GPIO9_SCL"), description_simple="I2C clock bus")',
                    ]
                )
        if want_oled:
            lines.extend(["", "# 4-pin SSD1306 I2C OLED display header", "add_oled_display_header(b)"])
        if want_qwiic:
            lines.extend(["", "# SparkFun Qwiic / STEMMA QT 4-pin I2C expansion port", "add_qwiic_i2c_port(b)"])

        if want_button:
            lines.extend(
                [
                    "",
                    "# Tactile reset/user push-button",
                    'b.add_verified_part("SW1", "tactile_switch_4p", role_simple="Momentary push-button to reset or trigger boot mode.")',
                    'b.connect("GND", ("SW1", "B1"), ("SW1", "B2"), is_power=True, voltage_v=0.0)',
                ]
            )
            if want_esp32:
                lines.append('b.connect("ESP_EN", ("SW1", "A1"), ("SW1", "A2"))')
            else:
                lines.extend(
                    [
                        'b.add_verified_part("R_BTN", "resistor_0603", value="10k", role_simple="Pulls button signal high to 3.3V when not pressed.")',
                        'b.connect("3V3", ("R_BTN", "1"), is_power=True, voltage_v=3.3)',
                        'b.connect("BTN_SIG", ("R_BTN", "2"), ("SW1", "A1"), ("SW1", "A2"), description_simple="Active-low button signal")',
                    ]
                )

        neg_mounting_matches = list(
            re.finditer(
                r"\b(?:without|no|skip|remove|omit)\s+(?:(?:any|the|four|4)\s+)?(?:(?:m[234]|corner|mounting|screw)\s+)+holes?"
                r"(?:\s*(?:or|and|/)\s*(?:(?:any|the|four|4)\s+)?(?:(?:m[234]|corner|mounting|screw)\s+)+holes?)*\b",
                low,
            )
        )
        pos_mounting_matches = [
            m
            for m in re.finditer(
                r"\b(?:mounting\s+holes?|screw\s+holes?|m[234]\s+(?:mounting\s+|corner\s+|screw\s+)?holes?|corner\s+(?:m[234]\s+)?holes?)\b",
                low,
            )
            if not any(nm.start() <= m.start() < nm.end() for nm in neg_mounting_matches)
        ]
        last_neg = neg_mounting_matches[-1].end() if neg_mounting_matches else -1
        last_pos = pos_mounting_matches[-1].end() if pos_mounting_matches else -1
        want_mounting = last_pos > last_neg
        hole_diam_mm = 3.2
        if want_mounting:
            last_pos_text = pos_mounting_matches[-1].group(0)
            if "m2" in last_pos_text:
                hole_diam_mm = 2.2
            elif "m4" in last_pos_text:
                hole_diam_mm = 4.3
        want_power_header = (not want_esp32) and any(k in low for k in ("breakout", "output header", "power header"))
        if want_power_header:
            lines.extend(
                [
                    "",
                    "# 2.54mm 4-pin regulated 3.3V / GND breakout output header",
                    'j_out = b.add_verified_part("J_OUT", "pin_header_1x4", value="3V3/GND Out", role_simple="Provides regulated 3.3V and GND pins for breadboards or external loads.")',
                    'j_out.x_mm = 142.0',
                    'j_out.y_mm = 117.5',
                    'b.connect("3V3", ("J_OUT", "1"), ("J_OUT", "2"), is_power=True, voltage_v=3.3)',
                    'b.connect("GND", ("J_OUT", "3"), ("J_OUT", "4"), is_power=True, voltage_v=0.0)',
                ]
            )
        if want_mounting:
            lines.extend(
                [
                    "",
                    f"# Corner mounting holes ({hole_diam_mm}mm drill)",
                    f"b.add_mounting_holes(hole_diameter_mm={hole_diam_mm})",
                ]
            )

        lines.append("")
        lines.append("ir = b.build()")
        return "\n".join(lines)

    def _emit_edit_code(self, prompt: str) -> str:
        instruction = self._extract_edit_instruction(prompt)
        low = instruction.lower()
        # Strip negative/preservation clauses like "keep the status LED unchanged" without swallowing "and add ..."
        add_low = re.sub(
            r"\b(?:keep|leave|preserve|don't\s+change|do\s+not\s+change|don't\s+touch|without)\b(?:(?!\b(?:and|but)\b)[^.,;])*",
            "",
            low,
        )
        lines = [
            "# Start from the existing CircuitIR (`existing_ir`) and apply the requested edit",
            "b = CircuitBuilder.from_ir(existing_ir)",
            "_used_refs = {c.ref for c in existing_ir.components}",
        ]
        matched_any = False
        if any(k in add_low for k in ("button", "switch", "reset")):
            matched_any = True
            lines.extend(
                [
                    '_sw_ref = "SW_RST"',
                    'for _i in range(2, 50):',
                    '    if _sw_ref not in _used_refs:',
                    '        break',
                    '    _sw_ref = f"SW_RST{_i}"',
                    "_used_refs.add(_sw_ref)",
                    'b.add_verified_part(_sw_ref, "tactile_switch_4p", role_simple="Added momentary reset push-button.")',
                    'b.connect("GND", (_sw_ref, "B1"), (_sw_ref, "B2"), is_power=True, voltage_v=0.0)',
                    'if any(n.name == "ESP_EN" for n in existing_ir.nets):',
                    '    b.connect("ESP_EN", (_sw_ref, "A1"), (_sw_ref, "A2"))',
                    '    b.explain("Edit: Reset Button", "Added tactile push-button wired to ESP_EN and GND", "Pressing the button pulls the ESP32-C3 EN pin to ground to cleanly reset the microcontroller.")',
                    "else:",
                    '    _r_rst = "R_RST_PU"',
                    '    for _i in range(2, 50):',
                    '        if _r_rst not in _used_refs:',
                    '            break',
                    '        _r_rst = f"R_RST_PU{_i}"',
                    "    _used_refs.add(_r_rst)",
                    '    b.add_verified_part(_r_rst, "resistor_0603", value="10k", role_simple="Pulls reset line high until button is pressed.")',
                    '    b.connect("3V3", (_r_rst, "1"), is_power=True, voltage_v=3.3)',
                    '    b.connect(f"{_sw_ref}_SIG", (_r_rst, "2"), (_sw_ref, "A1"), (_sw_ref, "A2"))',
                    '    b.explain("Edit: Reset Button", "Added tactile push-button with 10k pull-up", "Provides an active-low hardware reset trigger pulled cleanly to 3.3V when idle.")',
                ]
            )
        if any(k in add_low for k in ("led", "indicator", "status")):
            matched_any = True
            lines.extend(
                [
                    '_d_ref = "D_STATUS"',
                    'for _i in range(2, 50):',
                    '    if _d_ref not in _used_refs:',
                    '        break',
                    '    _d_ref = f"D_STATUS{_i}"',
                    '_r_ref = "R_STATUS"',
                    'for _i in range(2, 50):',
                    '    if _r_ref not in _used_refs:',
                    '        break',
                    '    _r_ref = f"R_STATUS{_i}"',
                    "_used_refs.update({_d_ref, _r_ref})",
                    'b.add_verified_part(_d_ref, "led_0603_green", role_simple="Added green 3.3V status indicator LED.")',
                    'b.add_verified_part(_r_ref, "resistor_0603", value="1k", role_simple="Limits current through the added status LED.")',
                    'b.connect("3V3", (_r_ref, "1"), is_power=True, voltage_v=3.3)',
                    'b.connect(f"{_d_ref}_A", (_r_ref, "2"), (_d_ref, "A"), description_simple="Current-limited drive to added status LED")',
                    'b.connect("GND", (_d_ref, "K"), is_power=True, voltage_v=0.0)',
                    'b.explain("Edit: Status LED", "Added green 0603 LED + 1k resistor on 3V3", "Gives instant visual confirmation that the 3.3V rail is powered.")',
                ]
            )
        if not matched_any:
            # Generic edit: add a 100nF decoupling capacitor on 3V3
            lines.extend(
                [
                    'b.add_verified_part("C_EXTRA", "capacitor_0603", value="100nF", role_simple="Added extra 100nF decoupling capacitor on 3.3V rail.")',
                    'b.connect("3V3", ("C_EXTRA", "1"), is_power=True, voltage_v=3.3)',
                    'b.connect("GND", ("C_EXTRA", "2"), is_power=True, voltage_v=0.0)',
                    'b.explain("Edit: Extra Decoupling", "Added 100nF 0603 capacitor on 3V3", "Improves high-frequency power rail stability.")',
                ]
            )
        lines.append("ir = b.build()")
        return "\n".join(lines)


class LocalLoRAProvider:
    """Local Hugging Face + PEFT QLoRA provider for running fine-tuned Circuiter PCB adapters.

    Loads the base CausalLM (in 4-bit NF4 on CUDA GPUs when bitsandbytes is available)
    and attaches the trained LoRA adapter directory lazily on first generation.
    """

    provider_name = "local_lora"

    def __init__(
        self,
        *,
        base_model: Optional[str] = None,
        adapter_path: Optional[str] = None,
        max_new_tokens: int = 1024,
        load_in_4bit: bool = True,
    ) -> None:
        self.adapter_path = adapter_path or os.environ.get("CIRCUITER_LORA_ADAPTER")
        env_base = os.environ.get("CIRCUITER_BASE_MODEL") or None
        inferred_base: Optional[str] = None
        if not base_model and not env_base and self.adapter_path:
            adapter_cfg_path = Path(self.adapter_path) / "adapter_config.json"
            if adapter_cfg_path.is_file():
                try:
                    cfg_data = json.loads(adapter_cfg_path.read_text(encoding="utf-8"))
                    cand = cfg_data.get("base_model_name_or_path")
                    if isinstance(cand, str) and cand.strip():
                        inferred_base = cand.strip()
                except (OSError, ValueError):
                    pass
        self.base_model = (
            base_model
            or env_base
            or inferred_base
            or "Qwen/Qwen2.5-Coder-3B-Instruct"
        )
        self.model = (
            f"{self.base_model}+{Path(self.adapter_path).name}"
            if self.adapter_path
            else self.base_model
        )
        self.max_new_tokens = max_new_tokens
        self.load_in_4bit = load_in_4bit
        self._tokenizer: Any = None
        self._model_obj: Any = None

    def _ensure_loaded(self) -> None:
        if self._model_obj is not None and self._tokenizer is not None:
            return
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        except ImportError as exc:
            raise RuntimeError(
                "LocalLoRAProvider requires torch, transformers, peft, and bitsandbytes. "
                "Install them in your environment to run local fine-tuned models."
            ) from exc

        if self.adapter_path and not Path(self.adapter_path).exists():
            raise FileNotFoundError(
                f"Configured LoRA adapter path does not exist: {self.adapter_path}"
            )

        has_cuda = torch.cuda.is_available()
        tok_src = self.adapter_path if (self.adapter_path and Path(self.adapter_path).is_dir()) else self.base_model
        self._tokenizer = AutoTokenizer.from_pretrained(tok_src, trust_remote_code=False)
        if self._tokenizer.pad_token is None:
            self._tokenizer.pad_token = self._tokenizer.eos_token

        load_kwargs: dict[str, Any] = {"trust_remote_code": False}
        if has_cuda and self.load_in_4bit:
            use_bf16 = torch.cuda.get_device_capability(0)[0] >= 8
            compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=compute_dtype,
                bnb_4bit_use_double_quant=True,
            )
            load_kwargs["dtype"] = compute_dtype
            load_kwargs["device_map"] = "auto"
        elif has_cuda:
            load_kwargs["dtype"] = torch.float16
            load_kwargs["device_map"] = "auto"

        base = AutoModelForCausalLM.from_pretrained(self.base_model, **load_kwargs)
        if self.adapter_path:
            from peft import PeftModel

            base = PeftModel.from_pretrained(base, self.adapter_path)
        base.eval()
        self._model_obj = base

    def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
        import torch

        self._ensure_loaded()
        chat_msgs = [{"role": m.role, "content": m.content} for m in messages]
        prompt_text = self._tokenizer.apply_chat_template(
            chat_msgs, tokenize=False, add_generation_prompt=True
        )
        inputs = self._tokenizer(prompt_text, return_tensors="pt")
        device = next(self._model_obj.parameters()).device
        inputs = {k: v.to(device) for k, v in inputs.items()}
        input_len = int(inputs["input_ids"].shape[1])

        gen_kwargs: dict[str, Any] = {
            "max_new_tokens": self.max_new_tokens,
            "pad_token_id": self._tokenizer.pad_token_id,
            "eos_token_id": self._tokenizer.eos_token_id,
        }
        if temperature > 0.0:
            gen_kwargs["do_sample"] = True
            gen_kwargs["temperature"] = max(temperature, 0.05)
            gen_kwargs["top_p"] = 0.9
        else:
            gen_kwargs["do_sample"] = False

        with torch.no_grad():
            output_ids = self._model_obj.generate(**inputs, **gen_kwargs)

        new_tokens = output_ids[0][input_len:]
        text = self._tokenizer.decode(new_tokens, skip_special_tokens=True)
        return LLMResponse(
            content=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=input_len,
            output_tokens=int(len(new_tokens)),
        )


def create_provider(
    provider: str = "auto",
    *,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    adapter_path: Optional[str] = None,
) -> LLMProvider:
    """Instantiate an LLM provider by name, or auto-detect from environment variables."""
    norm = provider.strip().lower()
    if norm == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            norm = "anthropic"
        elif os.environ.get("OPENAI_API_KEY"):
            norm = "openai"
        elif os.environ.get("GEMINI_API_KEY"):
            norm = "gemini"
        elif os.environ.get("CIRCUITER_LORA_ADAPTER"):
            norm = "local_lora"
        else:
            norm = "demo"

    if norm == "demo":
        return DemoProvider()
    if norm in ("local_lora", "lora", "local"):
        return LocalLoRAProvider(base_model=model, adapter_path=adapter_path)
    if norm == "openai":
        kwargs: dict[str, Any] = {}
        if model:
            kwargs["model"] = model
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url
        return OpenAIProvider(**kwargs)
    if norm == "anthropic":
        kwargs = {}
        if model:
            kwargs["model"] = model
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url
        return AnthropicProvider(**kwargs)
    if norm == "gemini":
        kwargs = {}
        if model:
            kwargs["model"] = model
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url
        return GeminiProvider(**kwargs)

    raise ValueError(
        f"Unsupported provider '{provider}'. Choose: auto, openai, anthropic, gemini, local_lora, demo."
    )
