# Circuiter Architecture (Day 1)

This document explains how Circuiter works in plain English, where every piece of code lives, and why key engineering decisions were made.

---

## The Big Picture

```
User prompt (or existing KiCad project)
        │
        ▼
  Python Builder API  (src/circuiter/builder/api.py)
  - 6 simple functions an LLM can call reliably
  - Enforces verified pinouts & <=24V safety guardrails
        │
        ▼
  Compact CircuitIR   (src/circuiter/ir/schema.py)
  - Clean JSON: components, pins, nets, rails, BOM sourcing, plain-English explanations
  - Hardware Diff engine (src/circuiter/ir/diff.py) compares any two versions
        │
        ├──────────────────────────────┐
        ▼                              ▼
  KiCad 8 Generator              KiCad 8 Parser
  (src/circuiter/kicad/          (src/circuiter/kicad/
   generator.py)                  parser.py)
  - Writes .kicad_pro,           - Reads .kicad_sch & .kicad_pcb
    .kicad_sch, .kicad_pcb         back into CircuitIR JSON
        │
        ▼
  Real `kicad-cli` 8+ (src/circuiter/kicad/cli.py)
  - Runs Electrical Rules Check (ERC)
  - Runs Design Rules Check (DRC)
  - Exports Netlists & Gerbers
```

---

## Key Decisions & Why We Made Them

### 1. Why a Python Builder API instead of letting the LLM write KiCad files?
Raw KiCad `.kicad_sch` and `.kicad_pcb` files are thousands of lines of nested S-expressions with exact millimeter coordinates and UUIDs. Research (including the SchGen paper from Microsoft Research & UCSD) shows that frontier LLMs produce valid schematics roughly 6x more often when calling a small Python API (`add_component`, `connect`, `add_power_rail`, `add_decoupling`) instead of emitting raw KiCad text.

### 2. Why embed symbols inside `.kicad_sch`?
By writing every component's symbol definition inside the schematic's `(lib_symbols ...)` block, the generated `.kicad_sch` is 100% self-contained. `kicad-cli` can run ERC and export netlists on any machine without needing external KiCad symbol library paths configured.

### 3. Why enforce pin verification and `<= 24V` safety in the IR & Builder?
- **Refuse to guess pinouts:** One hallucinated pin number on a microcontroller or regulator destroys a fabricated board. `PinSpec.verified` defaults to strict checking—`CircuitBuilder.connect()` raises `UnverifiedPinError` if code tries to wire an unverified pin.
- **Electrical safety:** Week 1 is scoped to low-voltage DC (`<= 24V`), non-mains, non-safety-critical boards. Both `CircuitBuilder` and `CircuitIR` reject rails above `24V` or blocked tags (`mains`, `high_voltage`, `medical`, `automotive_safety`, `bare_liion_bms`).

### 4. Why store plain-English explanations inside `CircuitIR`?
Every `ComponentSpec` has `role_simple`, every `NetSpec` has `description_simple`, and `CircuitIR.decisions` stores structured `DesignDecision` objects (`topic`, `choice`, `why_simple`, `tradeoffs`, `datasheet_ref`). That way, explanations travel with the design into the web UI, diffs, and future fine-tuning traces—not just lost in a chat window.

### 5. Why build Hardware Diff on Day 1?
Editing existing boards ("swap this LDO for a buck converter") is where engineers spend most of their time. Having `diff_circuits(before, after)` directly on `CircuitIR` gives us PR-style reviews (component changes, net changes, BOM cost delta, and risk flags like footprint changes or rail voltage changes) from day one.

### 6. How Day 2's Free JLCPCB Sourcing & EasyEDA Footprint Engine Works
- **Live search (`src/circuiter/parts/jlcsearch.py`):** Queries `jlcsearch.tscircuit.com` (free, keyless JSON API) and ranks candidates by `in_stock` -> `stock >= min_stock` -> **JLCPCB Basic** (avoids the $3/part extended feeder fee) -> `Preferred` -> lowest unit price -> highest stock.
- **Exact manufacturer footprints (`src/circuiter/parts/easyeda.py`):** Fetches cached EasyEDA component JSON from `/api/easyeda_components/{lcsc}`, converts EasyEDA `PAD~` records from 10-mil units (`* 0.254 mm`) into exact SMD/THT `PadSpec` objects, and caches the JSON locally under `~/.cache/circuiter/easyeda/`.
- **Datasheet-verified library (`src/circuiter/parts/verified_library.py`):** Stores verified pinouts with datasheet citations (`ams1117_3v3`, `esp32_c3_mini_1`, `bme280`, `usb_c_power_6p`, `0603` passives/LED, tactile switch) and merges them with live JLCPCB pricing/stock + EasyEDA pads via `CircuitBuilder.add_verified_part(...)`.

