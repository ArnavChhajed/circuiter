# Circuiter

AI-native PCB design engine that turns plain-English descriptions (and edits to existing KiCad projects) into real, verified KiCad 8 schematics and PCBs—with live JLCPCB part sourcing, deterministic ERC/DRC checks, reviewable hardware diffs, and simple explanations of every engineering decision.

> **Core design principle:** The LLM never writes raw KiCad files or guesses copper coordinates. It writes against a tiny, strict Python API, and deterministic software generates and verifies the real KiCad files.

---

## What is built so far (Day 1)

| Area | File | What it does |
|---|---|---|
| **Compact Circuit IR** | `src/circuiter/ir/schema.py` | Strict Pydantic v2 JSON schema for boards, components, verified pins, JLCPCB sourcing metadata, nets, power rails, and plain-English design decisions. |
| **Hardware Diff** | `src/circuiter/ir/diff.py` | Compares two `CircuitIR` versions like a Pull Request: parts added/removed/changed, nets changed, estimated BOM cost delta, and electrical risk flags. |
| **Python Builder API** | `src/circuiter/builder/api.py` | Small SchGen-style API (`add_component`, `connect`, `add_power_rail`, `add_decoupling`, `explain`, `build`) with built-in pinout-verification and low-voltage (`<= 24V DC`) safety guardrails. |
| **KiCad S-Expr Engine** | `src/circuiter/kicad/sexpr.py` | Deterministic tokenizer and parser for KiCad S-expression files. |
| **KiCad 8 Generator** | `src/circuiter/kicad/generator.py` | Turns `CircuitIR` into self-contained KiCad 8 `.kicad_pro`, `.kicad_sch`, `.kicad_pcb`, and `.circuiter.json` files. |
| **KiCad 8 Parser** | `src/circuiter/kicad/parser.py` | Reads `.kicad_sch` + `.kicad_pcb` (using `kicad-cli` netlist export with a pure-Python fallback) back into compact `CircuitIR` JSON. |
| **KiCad CLI Wrapper** | `src/circuiter/kicad/cli.py` | Runs real `kicad-cli` 8+ for ERC, DRC, netlist export, and Gerber export. |
| **CLI** | `src/circuiter/cli.py` | `circuiter parse`, `circuiter verify`, `circuiter generate`, `circuiter diff`. |
| **Reference Board** | `examples/esp32_c3_sensor_board.py` | End-to-end 15-part ESP32-C3 + BME280 USB-C sensor board that passes `kicad-cli` ERC with 0 errors and round-trips cleanly. |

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
```

---

## 7-Day Roadmap

- [x] **Day 1:** Private repo, Circuit IR, Python Builder API, Hardware Diff, KiCad 8 generator/parser, `kicad-cli` ERC/DRC integration
- [ ] **Day 2:** Free JLCPCB/LCSC sourcing engine (`jlcsearch.tscircuit.com` + `easyeda2kicad`) and verified pinout cache
- [ ] **Day 3:** Provider-agnostic LLM agent loop (prompt -> Python API -> KiCad -> ERC/DRC auto-fix -> plain-English explanation + diff)
- [ ] **Day 4:** Rule-based placement + Freerouting CLI autorouter + Gerber/BOM/JLCPCB CPL export
- [ ] **Day 5:** Datasheet spec checker, verified trace logger (for future fine-tuning), and 20-task benchmark
- [ ] **Day 6:** Web app (FastAPI backend + Next.js/React frontend with schematic/PCB/Gerber viewer, BOM, diff view, "Why" panel)
- [ ] **Day 7:** MCP server endpoint + end-to-end validation across reference boards
