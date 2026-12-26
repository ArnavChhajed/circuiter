"""Per-user hardware preference memory and verified self-improvement loop.

Extracts structured hardware preferences from user prompts and verified boards,
formats them into prompt context for `CircuitAgent` and `HardwareAdvisor`, and
persists KiCad-verified (0 ERC / 0 DRC / 0 datasheet errors) opt-in traces in
standard `VerifiedTraceRecord` format so Circuiter improves immediately via
Few-Shot Board RAG (`extra_trace_paths`) and accumulates clean SFT data for
periodic LoRA retraining.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from pathlib import Path
from typing import Any, Optional

from circuiter.data.traces import VerifiedTraceRecord, export_sft_jsonl

_MCU_PATTERNS: list[tuple[str, str]] = [
    (r"\besp32[\s-]?s3\b", "ESP32-S3"),
    (r"\besp32[\s-]?c3\b", "ESP32-C3"),
    (r"\brp2040\b|\bpico\b", "RP2040"),
    (r"\bstm32f103\b|\bstm32\b", "STM32F103"),
    (r"\batmega328p?\b|\barduino\b", "ATmega328P"),
    (r"\battiny85\b", "ATtiny85"),
]

_SENSOR_PATTERNS: list[tuple[str, str]] = [
    (r"\bbme280\b|\btemperature.*humidity|\bweather\b", "BME280"),
    (r"\bsht30\b|\bsht31\b", "SHT30"),
    (r"\bmpu6050\b|\bimu\b|\baccel|\bgyro", "MPU6050"),
    (r"\bina219\b|\bcurrent\s*sens|\bbattery\s*monitor", "INA219"),
    (r"\bbh1750\b|\blight\s*sens|\blux\b", "BH1750"),
    (r"\boled\b|\bssd1306\b|\bdisplay\b", "OLED/SSD1306"),
    (r"\bqwiic\b|\bstemma\b", "Qwiic/STEMMA QT"),
]

_INTERFACE_PATTERNS: list[tuple[str, str]] = [
    (r"\bcan[\s-]?bus\b|\bcan[\s-]?fd\b|\bcan\s+transceiver\b|\bsnja1050|\btja1050|\bmcp2551|\bmcp2515", "CAN bus"),
    (r"\brs[\s-]?485\b|\bmodbus\b", "RS-485"),
    (r"\bws2812|\bneopixel\b|\baddressable\s*led", "WS2812B/NeoPixel"),
    (r"\bmosfet\b|\bmotor\b|\bsolenoid\b|\bpwm\s*driv", "MOSFET/Motor Driver"),
    (r"\bbuzzer\b|\bpiezo\b|\baudio\b", "Buzzer/Audio"),
    (r"\bsd\s*card\b|\bmicrosd\b|\bdata\s*log", "MicroSD/Logging"),
    (r"\blora\b|\brf\b|\bwireless\b|\bwi-?fi\b|\bble\b", "Wireless/IoT"),
]

_POWER_PATTERNS: list[tuple[str, str]] = [
    (r"\busb[\s-]?c\b", "USB-C 5V"),
    (r"\b12v\b|\b24v\b|\bbuck\b", "12V/24V Buck"),
    (r"\blipo\b|\bbattery\b|\b18650\b", "Battery/LiPo"),
]


def extract_prompt_tags(prompt: str, ir: Optional[dict[str, Any]] = None) -> list[str]:
    """Classify a prompt/board into high-signal hardware topic tags for analytics."""
    text = prompt.lower()
    if ir:
        text += " " + str(ir.get("project_name", "")).lower()
        for c in ir.get("components", [])[:40]:
            text += " " + str(c.get("part_name", "")).lower() + " " + str(c.get("value", "")).lower()
    tags: list[str] = []
    for group in (_MCU_PATTERNS, _SENSOR_PATTERNS, _INTERFACE_PATTERNS, _POWER_PATTERNS):
        for pat, label in group:
            if re.search(pat, text) and label not in tags:
                tags.append(label)
    if re.search(r"\b4[\s-]?layer\b", text) and "4-Layer" not in tags:
        tags.append("4-Layer")
    if re.search(r"\bled\b|\bblink", text) and "LED" not in tags:
        tags.append("LED")
    if not tags:
        tags.append("General PCB")
    return tags[:8]


def extract_hardware_preferences(
    prompt: str,
    ir: Optional[dict[str, Any]] = None,
) -> list[tuple[str, str, str, float]]:
    """Return `(category, key, value, confidence)` preferences inferred from a prompt/board."""
    text = prompt.lower()
    prefs: list[tuple[str, str, str, float]] = []

    for pat, label in _MCU_PATTERNS:
        if re.search(pat, text):
            prefs.append(("mcu", "preferred_mcu", label, 0.85))
            break

    for pat, label in _POWER_PATTERNS:
        if re.search(pat, text):
            prefs.append(("power", "preferred_power", label, 0.80))
            break

    sensors = [label for pat, label in _SENSOR_PATTERNS if re.search(pat, text)]
    if sensors:
        prefs.append(("sensors", "preferred_sensors", ", ".join(sensors[:4]), 0.78))

    interfaces = [label for pat, label in _INTERFACE_PATTERNS if re.search(pat, text)]
    if interfaces:
        prefs.append(("interfaces", "preferred_interfaces", ", ".join(interfaces[:4]), 0.75))

    if re.search(r"\b4[\s-]?layer\b", text):
        prefs.append(("stackup", "preferred_layers", "4-layer PCB stackup", 0.85))
    elif re.search(r"\b2[\s-]?layer\b", text):
        prefs.append(("stackup", "preferred_layers", "2-layer PCB stackup", 0.80))

    if re.search(r"\b(no|without|skip|remove)\s+(m\d\s+)?mounting\s*holes?\b", text):
        prefs.append(("mechanical", "mounting_holes", "No mounting holes by default", 0.85))
    elif re.search(r"\bmounting\s*holes?\b|\bm3\b", text):
        prefs.append(("mechanical", "mounting_holes", "Include M3 corner mounting holes", 0.82))

    if re.search(r"\bjlcpcb\s*basic\b|\bbasic\s*parts\b|\blow[\s-]?cost\b|\bcheap\b", text):
        prefs.append(("sourcing", "parts_preference", "Prefer JLCPCB Basic parts to minimize feeder fees", 0.88))

    if ir and not any(k == "preferred_mcu" for _, k, _, _ in prefs):
        for comp in ir.get("components", []):
            pname = str(comp.get("part_name", "")).lower()
            for pat, label in _MCU_PATTERNS:
                if re.search(pat, pname):
                    prefs.append(("mcu", "preferred_mcu", label, 0.72))
                    break
            if any(k == "preferred_mcu" for _, k, _, _ in prefs):
                break

    return prefs


def format_memory_context(memories: list[dict[str, Any]], *, max_items: int = 12) -> str:
    """Format per-user hardware memories into a concise prompt block."""
    if not memories:
        return ""
    lines = [
        "=== USER HARDWARE MEMORY (PER-USER PREFERENCES) ===",
        "Apply these saved preferences as defaults unless the user's current request explicitly overrides them:",
    ]
    for m in memories[:max_items]:
        cat = str(m.get("category") or "preference")
        key = str(m.get("key") or "").replace("_", " ")
        val = str(m.get("value") or "")
        if val:
            lines.append(f"- [{cat}] {key}: {val}")
    return "\n".join(lines) if len(lines) > 2 else ""


def apply_memory_defaults_to_prompt(prompt: str, user_memory_context: str) -> str:
    """Append saved hardware preferences to a design prompt when not explicitly specified."""
    if not user_memory_context or not prompt.strip():
        return prompt
    low = prompt.lower()
    active_mcu_re = (
        r"\b(mcu|microcontroller|sensor|iot|wi-?fi|ble|bluetooth|display|oled|motor|controller|smart|"
        r"alarm|buzzer|blink|timer|logger|servo|neopixel|ws2812|i2c|spi|uart|weather|monitor|tracker|"
        r"node|sample|sampling|dev\s*board|development\s*board)\b"
    )
    prefix_before_for = re.split(r"\bfor\s+(?:a|an|my|the)\b", low, maxsplit=1)[0]
    is_passive_board = bool(
        re.search(
            r"\b(power\s+board|power\s+supply|power\s+breakout|buck\s+converter|ldo\s+breakout|voltage\s+regulator|breakout)\b",
            prefix_before_for,
        )
        and not re.search(
            r"\b(mcu|microcontroller|alarm|buzzer|controller|logger|monitor|timer|blink|sample|sampling|servo|neopixel|ws2812)\b",
            prefix_before_for,
        )
    )
    needs_mcu = (not is_passive_board) and bool(
        any(re.search(p, low) for p, _ in _SENSOR_PATTERNS) or re.search(active_mcu_re, low)
    )
    mentions_holes = bool(
        re.search(
            r"\b(mounting|corner|screw|m[234])\s*holes?\b|\b(no|without|skip|remove|omit)\s+([a-z0-9-]+\s+)?holes?\b|\bm[234]\b",
            low,
        )
    )
    additions: list[str] = []
    for raw_line in user_memory_context.splitlines():
        line = raw_line.strip()
        if not line.startswith("- ["):
            continue
        m = re.match(r"-\s+\[([^\]]+)\]\s+([^:]+):\s*(.+)$", line)
        if not m:
            continue
        cat, key, val = m.group(1).strip().lower(), m.group(2).strip().lower(), m.group(3).strip()
        if not val:
            continue
        if (cat == "mcu" or "mcu" in key) and needs_mcu and not any(re.search(p, low) for p, _ in _MCU_PATTERNS):
            additions.append(f"using {val}")
        elif (cat == "power" or "power" in key) and not any(re.search(p, low) for p, _ in _POWER_PATTERNS):
            additions.append(f"powered by {val}")
        elif (cat == "mechanical" or "mounting" in key or "hole" in key) and not mentions_holes:
            additions.append(val)
        elif (cat == "stackup" or "layer" in key) and not re.search(r"\b[24][\s-]?layer\b", low):
            additions.append(val)
        elif (cat == "sourcing" or "parts" in key) and not re.search(r"\bjlcpcb\b|\bbasic\s*parts\b|\bextended\s*parts\b", low):
            additions.append(val)
    if not additions:
        return prompt
    return f"{prompt.rstrip('. ')}, {', '.join(additions)}"


def _self_improve_trace_path(workspace_dir: Path, user_id: Optional[str] = None) -> Path:
    if user_id:
        safe_uid = re.sub(r"[^a-zA-Z0-9._-]", "_", user_id)[:64]
        return workspace_dir / "self_improve" / "users" / f"{safe_uid}.jsonl"
    return workspace_dir / "self_improve" / "verified_traces.jsonl"


def get_user_rag_trace_paths(workspace_dir: Path, user_id: str) -> list[Path]:
    """Return only this user's own verified trace JSONL file for private Few-Shot Board RAG."""
    user_path = _self_improve_trace_path(workspace_dir, user_id)
    return [user_path] if user_path.is_file() else []


def record_verified_self_improvement(
    workspace_dir: Path,
    *,
    user_id: str,
    prompt: str,
    code: str,
    ir: dict[str, Any],
    mode: str = "design",
    provider: str = "demo",
    model: str = "",
    before_ir: Optional[dict[str, Any]] = None,
    explanation_md: str = "",
    attempts_used: int = 1,
    erc_errors: int = 0,
    drc_errors: int = 0,
    erc_checked: bool = True,
    drc_checked: bool = True,
    datasheet_errors: int = 0,
    datasheet_warnings: int = 0,
    opt_in: bool = False,
) -> dict[str, Any]:
    """Record a KiCad-verified board as a `VerifiedTraceRecord` for live Board RAG & LoRA SFT.

    Only records when `opt_in=True` AND KiCad ERC & DRC actually ran and passed with 0 errors.
    """
    if not opt_in:
        return {"recorded": False, "reason": "opt_out"}
    if not erc_checked or not drc_checked:
        return {"recorded": False, "reason": "checks_skipped"}
    if erc_errors > 0 or drc_errors > 0 or datasheet_errors > 0:
        return {"recorded": False, "reason": "unverified"}
    if not prompt.strip() or not code.strip():
        return {"recorded": False, "reason": "empty"}

    tags = extract_prompt_tags(prompt, ir)
    rec = VerifiedTraceRecord(
        timestamp_utc=_dt.datetime.now(tz=_dt.timezone.utc).isoformat(),
        mode=mode if mode in {"design", "edit"} else "design",
        prompt=prompt.strip(),
        provider=provider,
        model=model,
        builder_code=code.strip(),
        before_ir_json=json.dumps(before_ir) if before_ir is not None else None,
        after_ir_json=json.dumps(ir),
        explanation_md=explanation_md,
        attempts_used=max(1, int(attempts_used)),
        erc_errors=0,
        drc_errors=0,
        datasheet_errors=0,
        datasheet_warnings=max(0, int(datasheet_warnings)),
        verified=True,
        tags=tags,
    )
    line = rec.model_dump_json() + "\n"

    global_path = _self_improve_trace_path(workspace_dir)
    user_path = _self_improve_trace_path(workspace_dir, user_id)
    for path in (global_path, user_path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)

    return {"recorded": True, "trace_file": str(global_path), "tags": tags}


def get_self_improve_stats(workspace_dir: Path) -> dict[str, Any]:
    """Return counts and export status for collected opt-in verified self-improvement traces."""
    global_path = _self_improve_trace_path(workspace_dir)
    sft_path = workspace_dir / "self_improve" / "self_improve_sft.jsonl"
    users_dir = workspace_dir / "self_improve" / "users"
    total = 0
    recent: list[dict[str, Any]] = []
    if global_path.exists():
        for raw in global_path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                rec = json.loads(raw)
                total += 1
                recent.append(
                    {
                        "trace_id": rec.get("trace_id", ""),
                        "mode": rec.get("mode", "design"),
                        "prompt": str(rec.get("prompt", ""))[:140],
                        "tags": rec.get("tags", []),
                        "timestamp_utc": rec.get("timestamp_utc", ""),
                    }
                )
            except Exception:
                continue
    contributing_users = len(list(users_dir.glob("*.jsonl"))) if users_dir.is_dir() else 0
    return {
        "verified_traces": total,
        "contributing_users": contributing_users,
        "trace_file": str(global_path),
        "sft_export_file": str(sft_path),
        "sft_ready": sft_path.exists(),
        "recent_verified": recent[-10:][::-1],
    }


def export_self_improve_sft(workspace_dir: Path) -> dict[str, Any]:
    """Export all opt-in verified self-improvement traces into compact SFT JSONL for LoRA training."""
    global_path = _self_improve_trace_path(workspace_dir)
    sft_path = workspace_dir / "self_improve" / "self_improve_sft.jsonl"
    if not global_path.exists():
        return {"exported": 0, "sft_file": str(sft_path)}
    count = export_sft_jsonl(global_path, sft_path, compact_system_prompt=True)
    return {"exported": count, "sft_file": str(sft_path)}
