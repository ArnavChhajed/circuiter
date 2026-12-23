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

### 7. How Day 3's LLM Agent Loop, Sandbox & Plain-English Explainer Work
- **Provider-agnostic adapters (`src/circuiter/agent/providers.py`):** Thin `httpx` adapters for OpenAI, Anthropic, and Google Gemini (no heavy SDK lock-in), plus a keyless `DemoProvider` so the entire design/edit/verify pipeline works offline without credentials.
- **AST sandbox (`src/circuiter/agent/sandbox.py`):** Parses LLM-generated Python before execution and rejects imports, dunder attributes, and unsafe builtins, exposing only `CircuitBuilder` and verified part helpers.
- **ERC/DRC auto-fix loop (`src/circuiter/agent/loop.py`):** Runs up to `max_attempts` rounds of `LLM -> sandbox -> KiCad 8 -> kicad-cli ERC/DRC`, feeding exact execution or KiCad error messages back to the LLM until ERC passes with 0 errors and DRC has 0 layout errors, while saving `builder_code.py`, `EXPLANATION.md`, and structured `AgentAttempt` traces for Day 5's fine-tuning dataset.
- **Plain-English explainer (`src/circuiter/agent/explainer.py`):** Renders `EXPLANATION.md` with board snapshot, power flow, BOM table (including JLCPCB Basic status and plain-English role), engineering trade-offs, and a PR-style `CircuitDiff` whenever editing an existing board.

### 8. How Day 4's Placement, 2-Layer Autorouter & JLCPCB Fab Export Work
- **Rule-based placement (`src/circuiter/pcb/placement.py`):** Places edge connectors on the bottom edge, RF/Wi-Fi MCUs near the top edge, voltage regulators near power input, heat-sensitive sensors away from regulators, and decoupling capacitors right beside their target ICs, resolving courtyard collisions deterministically.
- **2-layer autorouter (`src/circuiter/pcb/router.py`):** Extracts exact board bounds, nets, and pad coordinates from `.kicad_pcb`, decomposes each net with Prim's MST, and routes `0.25 mm` traces on a `0.5 mm` 2-layer grid (`F.Cu` horizontal preference, `B.Cu` vertical preference) with `0.6 mm / 0.3 mm` vias—plus an optional Freerouting CLI wrapper (`route_with_freerouting`).
- **JLCPCB fab export (`src/circuiter/pcb/fab_export.py`):** Runs `kicad-cli` Gerber + Excellon drill exports, zips them into `*_gerbers.zip`, and writes JLCPCB-formatted grouped `bom_jlcpcb.csv` and `cpl_jlcpcb.csv` pick-and-place files.

### 9. How Day 5's Datasheet Checker, Opt-In Trace Logger & 20-Task Benchmark Work
- **Datasheet & electrical sanity checker (`src/circuiter/checks/datasheet.py`):** Catches real functional bugs that still pass KiCad ERC/DRC (5V wired to 3.3V-max ICs, AMS1117 dropout/thermal dissipation, missing USB-C 5.1k CC pull-downs, missing I2C pull-ups, floating ESP32 `EN`, LEDs without series resistors, and missing IC decoupling caps), wired directly into `CircuitAgent`'s auto-fix loop and `EXPLANATION.md`.
- **Opt-in verified trace logger (`src/circuiter/data/traces.py`):** Enforces `opt_in=False` by default so user designs are never logged without consent. When opted in, logs only ERC/DRC/datasheet-clean traces to JSONL and exports chat-SFT `{"messages": [...]}` JSONL ready for LoRA fine-tuning.
- **20-task hardware benchmark (`src/circuiter/data/benchmark.py`):** Evaluates 8 from-scratch designs, 6 board edits with diffs, 3 datasheet-error catches, and 3 safety-guardrail rejections in one `circuiter benchmark` run.

### 10. How Day 6's Circuiter Studio Web App Works
- **FastAPI backend (`src/circuiter/web/server.py`):** Exposes `/api/design`, `/api/boards/{id}/edit`, `/api/boards/{id}/route`, `/api/boards/{id}/check`, `/api/boards/{id}/export-fab`, `/api/boards/{id}/download/{artifact}`, `/api/parts/search`, and `/api/parts/verified` while serializing exact `.kicad_pcb` footprints, rotated pads, `F.Cu`/`B.Cu` segments, and vias for the browser.
- **Interactive browser studio (`src/circuiter/web/static/`):** Single-command `circuiter serve` UI with zero Node build step—featuring chat-to-board & iterative edit mode, zoom/pan 2-layer PCB canvas with click-to-highlight nets and block schematic view, plain-English "Why" panel, live JLCPCB BOM + stock search, PR-style Hardware Diff view, generated Python `CircuitBuilder` code, and one-click Gerbers/BOM/CPL/KiCad downloads.

### 11. How Day 7's MCP Server & End-to-End Validation Work
- **JSON-RPC 2.0 MCP server (`src/circuiter/mcp/server.py`):** Exposes PCBEditor-compatible hardware tools (`design_board`, `edit_board`, `route_board`, `review_board`, `run_drc`, `search_parts`, `import_kicad`, `export_board`, `search_datasheets`) over both `circuiter mcp` (`stdio`) and FastAPI `POST /mcp`, sharing the same board workspace as Circuiter Studio so MCP-designed boards appear immediately in the browser UI.
- **5-board E2E validation (`tests/test_mcp_and_e2e.py`):** Verifies 5 distinct reference boards from plain-English prompt to JLCPCB Gerbers ZIP, BOM CSV, and CPL CSV with `0` KiCad ERC errors, `0` DRC layout errors, and passing datasheet checks.

### 12. How Day 8's Expanded Library, Sub-Circuit Blocks & Datasheet RAG Work
- **40+ verified JLCPCB/LCSC templates (`src/circuiter/parts/verified_library.py`):** Covers MCUs (ESP32-C3, ESP32-S3, RP2040, STM32F103, ATmega328P, ATtiny85), regulators (AMS1117-3.3/5.0, AP2112K-3.3, TPS62203, MP1584EN buck), USB/UART/CAN/RS-485 bridges, environmental/IMU/current/light/temperature sensors, displays, MOSFET/motor drivers, ESD protection, and passives—every pin datasheet-verified.
- **Reusable verified sub-circuit blocks (`src/circuiter/builder/blocks.py`):** One-call deterministic blocks (`add_usbc_power_input`, `add_ldo_3v3_stage`, `add_i2c_pullups`, `add_status_led`, `add_reset_button`, `add_esp32_c3_core`, `add_bme280_sensor`, `add_qwiic_i2c_port`, `add_oled_display_header`, `add_nmos_low_side_driver`) pre-imported in the agent sandbox so every block passes ERC, DRC, and datasheet checks out of the box.
- **Datasheet RAG retriever (`src/circuiter/parts/datasheet_rag.py`):** Zero-dependency BM25 retriever with hardware synonym expansion over curated datasheet cards (operating voltages, abs max ratings, required externals, and design gotchas). Automatically injected into `CircuitAgent` prompts and exposed via `circuiter search-datasheets`, `GET /api/datasheets/search`, and MCP `search_datasheets`.

### 13. How Day 9's Production Routing, Copper Pours & 4-Layer PCBs Work
- **Copper pours, mounting holes & silkscreen (`src/circuiter/ir/schema.py`, `src/circuiter/builder/api.py`, `src/circuiter/kicad/generator.py`):** `CircuitBuilder` exposes `add_copper_pour(...)`, `add_mounting_holes(...)`, `add_silkscreen_label(...)`, and `set_4layer_stackup(...)`. `generator.py` emits KiCad 8 `(zone ...)` pours, `MountingHole` footprints (with auto-placement keepout reservation in `placement.py`), board-level `(gr_text ...)` silkscreen, and 4-layer `(1 "In1.Cu" power)` / `(2 "In2.Cu" power)` stackups.
- **Net-class trace widths & Freerouting (`src/circuiter/pcb/router.py`):** Power and ground rails (`GND`, `3V3`, `5V`, `VBUS*`, etc.) route at wider copper (`0.40 mm` default) with track-to-track clearance halo tracking (`trace_occ`), while signal nets route at `0.25 mm`, verified with `0` DRC layout errors against KiCad 8.0.9. Supports `freerouting` binary or `FREEROUTING_JAR` with automatic fallback to A*.
- **4-layer JLCPCB Gerber export (`src/circuiter/kicad/cli.py`, `src/circuiter/pcb/fab_export.py`):** Auto-detects 4-layer boards and exports `In1.Cu`/`In2.Cu` inner copper layers + paste layers alongside outer copper, masks, silkscreen, Edge.Cuts, and Excellon drills into `<project>_gerbers.zip`.

### 14. How Day 10's Interactive Studio, Version History & 3D Preview Work
- **KiCad `.zip` Upload (`POST /api/boards/upload-zip`):** Validates archive members against path traversal and size caps, parses `.kicad_sch`/`.kicad_pcb` into `CircuitIR` while preserving original PCB layout, runs ERC/DRC + datasheet checks, and loads the board directly into Studio.
- **Drag-to-Reposition & Re-Route (`POST /api/boards/{id}/reposition`):** Syncs existing component placements, applies dragged coordinates clamped inside board bounds, regenerates KiCad files, and re-runs copper autorouting + DRC.
- **Staged Hardware Diffs & Version History (`/edit?staged`, `/diff/accept`, `/diff/reject`, `/history`, `/history/{v}/restore`):** Lets users preview edits with a PR-style Hardware Diff before committing, snapshots every revision under `versions/v<N>/`, and supports one-click non-destructive restore.
- **3D PCB Preview & GLB Export (`src/circuiter/pcb/render3d.py`, `/render3d`, `/model.glb`):** Uses `kicad-cli pcb render` on KiCad 9+ with a zero-GPU isometric 3D SVG renderer fallback (Top/Bottom views with extruded FR-4, copper pours, ENIG pads, and 3D component packages), plus real KiCad 8 `.glb` 3D model download via `kicad-cli pcb export glb`.

### 15. How Day 11's Auth, Database & Async SSE Job Queue Work
- **SQLite / PostgreSQL Persistence (`src/circuiter/db/store.py`):** Thread-safe `DatabaseStore` defaulting to SQLite WAL (`<workspace>/circuiter.db`) with optional PostgreSQL via `DATABASE_URL` (`--db-url`), storing `users` (salted stdlib `scrypt` password hashes), `sessions` (SHA-256 token hashes), `api_keys` (`circ_...` keys shown once and hashed at rest), `boards`, `jobs`, and append-only `job_events`.
- **Accounts, API Keys & Per-User Workspaces (`src/circuiter/web/auth.py`, `src/circuiter/web/server.py`):** Supports local zero-auth mode by default and hosted multi-tenant mode via `--require-auth` / `CIRCUITER_REQUIRE_AUTH=1`. Isolates disk workspaces and DB rows per user across Studio REST endpoints and hosted `POST /mcp` (`Authorization: Bearer circ_...` or `X-API-Key`).
- **Async Background Jobs & Live SSE Streaming (`src/circuiter/web/jobs.py`):** `POST /api/jobs/design` and `POST /api/jobs/boards/{id}/edit` return `202 Accepted` immediately and execute LLM generation, KiCad ERC/DRC, autorouting, and fab exports on a worker pool while streaming live progress events over `GET /api/jobs/{id}/events` (`text/event-stream`) into the Studio progress bar.

### 16. How Day 12's Training Data Pipeline, LoRA Harness & 50-Task Benchmark Work
- **Verified Synthetic Edit-Pair Generator (`src/circuiter/data/synthetic.py`, `circuiter generate-synthetic`):** Generates deterministic `(prompt -> CircuitBuilder)` design pairs and `(before_ir + instruction -> edit_code + HardwareDiff)` edit pairs, verifying every board with real `kicad-cli` ERC, DRC, and datasheet sanity checks (`0 ERC / 0 DRC / 0 datasheet errors`) before emitting verified trace and chat-SFT JSONL.
- **Permissive Open-Source KiCad Repo Miner (`src/circuiter/data/miner.py`, `circuiter mine-kicad`):** Enforces an explicit SPDX permissive license allowlist (`MIT`, `Apache-2.0`, `BSD-2/3-Clause`, `ISC`, `CC0-1.0`, `Unlicense`, `CERN-OHL-P/S/1.2`), rejects GPL/AGPL/unlicensed repos and symlink escapes, verifies discovered KiCad projects with real ERC/DRC + datasheet checks, and synthesizes sandbox-executable `CircuitBuilder` Python code via `ir_to_builder_code`.
- **Reproducible QLoRA/LoRA Harness (`src/circuiter/data/finetune.py`, `scripts/train_lora.py`, `circuiter prepare-lora`):** Validates, SHA-256 deduplicates, and splits chat-SFT JSONL into `train.jsonl`/`val.jsonl` with reproducible QLoRA 4-bit NF4 presets for 14B–20B open-weight models (`qwen2.5-coder-14b`, `deepseek-coder-v2-lite-16b`, `qwen2.5-coder-7b`, `llama-3.1-8b`) and CPU `--dry-run` validation.
- **Expanded 50-Task Hardware Benchmark (`src/circuiter/data/benchmark.py`, `circuiter benchmark --suite 50`):** Extends the 20-task suite to 50 tasks (`18` from-scratch designs, `14` iterative edits with Hardware Diff verification, `10` datasheet-error catches, and `8` safety-guardrail rejections).

### 17. How Day 13's Fab Costing, Pre-Fab Sign-Off, Docker, CI & Security Hardening Work
- **JLCPCB Cost Estimator (`src/circuiter/pcb/costing.py`, `circuiter estimate-cost`, `GET /api/boards/{id}/cost`):** Estimates 2-layer and 4-layer bare PCB fabrication, SMT setup (`$8.00`), per-solder-joint assembly, `$3.00` Extended-part feeder fees (`$0` for JLCPCB Basic parts), and BOM part costs with plain-English cost optimization tips.
- **Pre-Fab Sign-Off Checklist (`src/circuiter/pcb/prefab.py`, `circuiter prefab-check`, `GET /api/boards/{id}/prefab-check`):** Verifies datasheet checks, KiCad ERC, KiCad DRC + zero unconnected items, LCSC sourcing coverage, board dimension bounds, `<= 24V DC` safety scope, and Gerber/BOM/CPL presence before ordering.
- **Containerization, CI & Security Hardening (`Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml`, `src/circuiter/agent/sandbox.py`, `src/circuiter/web/server.py`):** Ships a non-root Ubuntu 24.04 container with Python + KiCad 8 + OpenJDK 21 (for Freerouting) and `/api/health` readiness check, GitHub Actions CI running the full pytest suite against KiCad 8, HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`), and AST sandbox caps (`str.format`/`ClassDef` blocking, node/size caps, bounded `range()`).

### 18. How Day 14's Landing Page, Cloud Deployment & 10-Board Beta QA Work
- **Product Landing Page & Studio Launch (`src/circuiter/web/static/landing.html`, `GET /`, `GET /studio`):** Serves a clean landing page at `/` with interactive demo board cards that deep-link into `/studio?prompt=...` (auto-filling the Studio prompt box), while keeping Studio directly accessible at `/studio`.
- **One-Click Cloud Deployment (`fly.toml`, `render.yaml`, `railway.json`, `docs/DEPLOYMENT.md`):** Pre-configured containerized deployments with HTTPS, persistent `/data` storage, `/api/health` readiness probes, `CIRCUITER_REQUIRE_AUTH=1`, and hosted `/mcp` Bearer API key auth.
- **10-Board End-to-End Beta QA (`tests/test_day14_beta_qa_and_landing.py`):** Validates 10 distinct 2-layer and 4-layer low-voltage DC boards from natural-language prompt through real KiCad 8 ERC, A* routing, real KiCad 8 DRC (`0` errors, `0` unconnected), JLCPCB cost estimation, Gerber/BOM/CPL export, and pre-fab sign-off (`ready_to_order=True`).





