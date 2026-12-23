# Circuiter

AI-native PCB design engine that turns plain-English descriptions (and edits to existing KiCad projects) into real, verified KiCad 8 schematics and PCBs—with live JLCPCB part sourcing, deterministic ERC/DRC checks, reviewable hardware diffs, and simple explanations of every engineering decision.

> **Core design principle:** The LLM never writes raw KiCad files or guesses copper coordinates. It writes against a tiny, strict Python API, and deterministic software generates and verifies the real KiCad files.

---

## What is built so far (Days 1–5)

| Area | File | What it does |
|---|---|---|
| **Compact Circuit IR** | `src/circuiter/ir/schema.py` | Strict Pydantic v2 JSON schema for boards, components, verified pins, exact `PadSpec` geometry, JLCPCB sourcing metadata, nets, power rails, and plain-English design decisions. |
| **Hardware Diff** | `src/circuiter/ir/diff.py` | Compares two `CircuitIR` versions like a Pull Request: parts added/removed/changed, nets changed, estimated BOM cost delta, and electrical risk flags. |
| **Python Builder API** | `src/circuiter/builder/api.py` | Small SchGen-style API (`add_component`, `add_verified_part`, `from_ir`, `remove_component`, `connect`, `add_power_rail`, `add_decoupling`, `explain`, `build`) with pinout-verification and low-voltage (`<= 24V DC`) safety guardrails. |
| **Live JLCPCB Sourcing** | `src/circuiter/parts/jlcsearch.py` | Free, keyless client for `jlcsearch.tscircuit.com` that searches in-stock JLCPCB/LCSC parts and automatically ranks **JLCPCB Basic** parts first to minimize assembly fees. |
| **EasyEDA Footprint Engine** | `src/circuiter/parts/easyeda.py` | Fetches and caches EasyEDA component JSON, converting real manufacturer SMD/THT/NPTH pads & slots into millimeter `PadSpec` layouts for KiCad 8 PCBs. |
| **Verified Pinout Library** | `src/circuiter/parts/verified_library.py` | Datasheet-cited pinout templates (`ams1117_3v3`, `esp32_c3_mini_1`, `bme280`, `usb_c_power_6p`, `0603` passives/LED, tactile switch) merged with live JLCPCB stock & EasyEDA pads. |
| **LLM Provider Adapters** | `src/circuiter/agent/providers.py` | Provider-agnostic `httpx` adapters for **OpenAI**, **Anthropic**, **Google Gemini**, plus a keyless **DemoProvider** for instant offline runs and testing. |
| **AST Builder Sandbox** | `src/circuiter/agent/sandbox.py` | Blocks imports, dunder access, and dangerous builtins before running LLM-generated `CircuitBuilder` Python code. |
| **ERC/DRC Auto-Fix Agent** | `src/circuiter/agent/loop.py` | Runs `prompt -> Python Builder API -> KiCad 8 -> kicad-cli ERC/DRC -> auto-fix retry loop` and logs every attempt trace for future fine-tuning. |
| **Plain-English Explainer** | `src/circuiter/agent/explainer.py` | Generates `EXPLANATION.md`: board snapshot, power flow, BOM table with JLCPCB Basic/price/role, engineering trade-offs, and PR-style Hardware Diff on edits. |
| **Rule-Based Placement** | `src/circuiter/pcb/placement.py` | Places edge connectors, RF/antenna keepouts, regulators, heat-sensitive sensors, and decoupling caps with collision-free courtyard spacing. |
| **2-Layer PCB Autorouter** | `src/circuiter/pcb/router.py` | Prim's MST + 2-layer `F.Cu`/`B.Cu` grid A* router (with Freerouting CLI support) emitting real KiCad 8 copper segments and vias. |
| **JLCPCB Fab Exporter** | `src/circuiter/pcb/fab_export.py` | Exports Gerbers, Excellon `.drl` drill files, ready-to-upload `gerbers.zip`, grouped `bom_jlcpcb.csv`, and `cpl_jlcpcb.csv` pick-and-place files. |
| **Datasheet Sanity Checker** | `src/circuiter/checks/datasheet.py` | Deterministic electrical checks (abs-max voltage, LDO dropout/heat, USB-C 5.1k CC, I2C pull-ups, ESP32 EN pull-up, LED resistor, IC decoupling) with datasheet citations. |
| **Opt-In Trace Logger** | `src/circuiter/data/traces.py` | Privacy-first (`opt_in=False` default) JSONL logger + chat-SFT exporter for ERC/DRC/spec-verified runs to train future custom PCB models. |
| **20-Task Benchmark** | `src/circuiter/data/benchmark.py` | Automated 20-task hardware benchmark (8 designs, 6 edits, 3 datasheet-error catches, 3 safety blocks) with Markdown scorecard. |
| **KiCad S-Expr Engine** | `src/circuiter/kicad/sexpr.py` | Deterministic tokenizer and parser for KiCad S-expression files. |
| **KiCad 8 Generator** | `src/circuiter/kicad/generator.py` | Turns `CircuitIR` into self-contained KiCad 8 `.kicad_pro`, `.kicad_sch`, `.kicad_pcb` (using exact EasyEDA `PadSpec` pads when present), and `.circuiter.json` files. |
| **KiCad 8 Parser** | `src/circuiter/kicad/parser.py` | Reads `.kicad_sch` + `.kicad_pcb` (preserving exact pad geometries) back into compact `CircuitIR` JSON. |
| **KiCad CLI Wrapper** | `src/circuiter/kicad/cli.py` | Runs real `kicad-cli` 8+ for ERC, DRC, netlist export, and Gerber export. |
| **CLI** | `src/circuiter/cli.py` | `circuiter design`, `edit`, `parse`, `verify`, `generate`, `diff`, `search-parts`, `inspect-part`, `list-verified`. |

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for a plain-English walkthrough of how all modules connect and why each decision was made.

---

## Quickstart

### Prerequisites
- Python 3.10+
- KiCad 8+ (`kicad-cli` on `PATH` for ERC, DRC, netlist, and Gerber exports)

### Install & run tests
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

### Build the sample ESP32-C3 sensor board
```bash
python examples/esp32_c3_sensor_board.py
```

### Use the CLI
```bash
# Parse an existing KiCad schematic into compact CircuitIR JSON
circuiter parse out/esp32_c3_sensor_board/esp32_c3_sensor_board.kicad_sch -o board.json

# Run real KiCad 8 ERC and DRC checks
circuiter verify out/esp32_c3_sensor_board/esp32_c3_sensor_board.kicad_sch

# Generate KiCad 8 files from a CircuitIR JSON file
circuiter generate board.json -o out/rebuilt_board

# Compare two CircuitIR JSON versions as a hardware diff
circuiter diff board_v1.json board_v2.json

# Search live in-stock JLCPCB/LCSC parts (Basic parts ranked first)
circuiter search-parts "AMS1117-3.3" --package SOT-223

# Inspect live stock/pricing and exact EasyEDA PCB pads for an LCSC part
circuiter inspect-part C6186

# List built-in datasheet-verified part templates
circuiter list-verified

# Design a verified KiCad 8 board from plain English (uses ANTHROPIC/OPENAI/GEMINI key if set, or keyless demo mode)
circuiter design "ESP32-C3 Wi-Fi board with BME280 temperature sensor" -o out/my_board

# Edit an existing board and get a PR-style Hardware Diff + updated EXPLANATION.md
circuiter edit out/my_board/*.circuiter.json "Add a green 3.3V status LED" -o out/my_board_v2

# Autoroute 2-layer copper traces & vias on a generated KiCad 8 PCB
circuiter route out/my_board/*.kicad_pcb -o out/my_board/routed.kicad_pcb

# Export a ready-to-order JLCPCB package (gerbers.zip, bom_jlcpcb.csv, cpl_jlcpcb.csv)
circuiter export-fab out/my_board/*.circuiter.json --pcb out/my_board/routed.kicad_pcb -o out/my_board_fab

# Run datasheet & electrical sanity checks on a board
circuiter check out/my_board/*.circuiter.json

# Run the 20-task hardware benchmark (and optionally log verified traces for SFT)
circuiter benchmark --provider demo --log-traces out/verified_traces.jsonl

# Launch the Circuiter Studio web app (http://127.0.0.1:8000, includes HTTP POST /mcp)
circuiter serve --port 8000

# Run the Circuiter JSON-RPC 2.0 MCP server over stdio (for Claude Desktop / Cursor / Windsurf)
circuiter mcp
```

---

## 7-Day Roadmap

- [x] **Day 1:** Private repo, Circuit IR, Python Builder API, Hardware Diff, KiCad 8 generator/parser, `kicad-cli` ERC/DRC integration
- [x] **Day 2:** Free JLCPCB/LCSC sourcing engine (`jlcsearch.tscircuit.com`), EasyEDA real pad footprint converter + disk cache, and datasheet-verified pinout library
- [x] **Day 3:** Provider-agnostic LLM agent loop (OpenAI/Anthropic/Gemini + keyless demo mode), AST sandbox, `kicad-cli` ERC/DRC auto-fix loop, plain-English `EXPLANATION.md`, and edit-with-diff CLI
- [x] **Day 4:** Rule-based PCB placement, 2-layer A* / Freerouting copper autorouter, and JLCPCB Gerber/drill/ZIP/BOM/CPL manufacturing export
- [x] **Day 5:** Datasheet spec checker, opt-in verified trace logger + SFT exporter, and 20-task benchmark suite
- [x] **Day 6:** Web app (`circuiter serve` — FastAPI backend + interactive browser 2-layer PCB/schematic studio, plain-English "Why" panel, live JLCPCB BOM & part search, PR-style Hardware Diff, and one-click KiCad/Gerber downloads)
- [x] **Day 7:** JSON-RPC 2.0 MCP server (`circuiter mcp` stdio + FastAPI `POST /mcp` exposing `design_board`, `edit_board`, `route_board`, `review_board`, `run_drc`, `search_parts`, `import_kicad`, `export_board`) + 5-board end-to-end validation suite
- [x] **Day 8:** Expanded 40+ verified JLCPCB/LCSC part library, 10 reusable verified sub-circuit blocks (`src/circuiter/builder/blocks.py`), and deterministic Datasheet RAG retriever (`circuiter search-datasheets`, `/api/datasheets/search`, MCP `search_datasheets`, and automatic LLM prompt context injection)
- [x] **Day 9:** Production PCB stackups & routing (`GND`/`3V3` copper pour zones, net-class trace widths `0.40 mm` power vs `0.25 mm` signal, corner M3 mounting holes + keepouts, board silkscreen labels, 4-layer `In1.Cu`/`In2.Cu` stackup + Gerber export, and Freerouting CLI/JAR integration)
- [x] **Day 10:** Full interactive Circuiter Studio & 3D preview (KiCad `.zip` project upload with path-traversal guards, drag-to-reposition footprints + automatic re-route, staged Hardware Diff Accept/Reject preview, non-destructive board version history & restore, isometric 3D Top/Bottom preview, and real KiCad 8 `.glb` 3D model export)
- [x] **Day 11:** User accounts & API keys (`--require-auth`, `POST /api/auth/*`, hosted `/mcp` Bearer/`X-API-Key` auth), SQLite/PostgreSQL persistence (`--db-url` / `DATABASE_URL`), per-user workspace isolation, and async background job queue with live SSE progress streaming (`POST /api/jobs/*`, `GET /api/jobs/{id}/events`)
- [x] **Day 12:** Verified training-data pipeline & LoRA fine-tuning harness (synthetic design/edit pair generator, permissive open-source KiCad repo miner for MIT/Apache/BSD/CERN-OHL filtered by `0 ERC / 0 DRC / 0 datasheet errors`, reproducible QLoRA/LoRA config & `scripts/train_lora.py` for 14B–20B models, and expanded 50-task hardware eval benchmark via `circuiter benchmark --suite 50`)
- [x] **Day 13:** JLCPCB fab/PCBA cost estimator (`circuiter estimate-cost`, `GET /api/boards/{id}/cost`), pre-fab manufacturing sign-off checklist (`circuiter prefab-check`, `GET /api/boards/{id}/prefab-check`), production `Dockerfile` (Python + KiCad 8 + headless JRE for Freerouting) + `docker-compose.yml`, GitHub Actions CI (`.github/workflows/ci.yml`), and security hardening (HTTP security headers + hardened AST sandbox)
- [x] **Day 14:** Product landing page (`GET /`) + interactive demo prompt launch into Studio (`GET /studio?prompt=...`), cloud deployment configs (`fly.toml`, `render.yaml`, `railway.json`, `docs/DEPLOYMENT.md`), 10-board end-to-end Beta QA suite against real KiCad 8 (`0 ERC / 0 DRC / ready_to_order=True`), and full codebase audit & bugfix sweep
