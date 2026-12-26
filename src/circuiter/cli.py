"""Command-line interface for Circuiter."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from circuiter.ir.diff import diff_circuits
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import run_drc, run_erc
from circuiter.kicad.generator import generate_kicad_project
from circuiter.kicad.parser import parse_kicad_project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="circuiter",
        description="Circuiter: AI-native PCB design engine (Circuit IR <-> KiCad 8).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_parse = sub.add_parser("parse", help="Parse a KiCad .kicad_sch/.kicad_pcb into compact JSON IR.")
    p_parse.add_argument("schematic", type=Path, help="Path to .kicad_sch file")
    p_parse.add_argument("--pcb", type=Path, default=None, help="Optional path to .kicad_pcb file")
    p_parse.add_argument("-o", "--output", type=Path, default=None, help="Output JSON file")

    p_verify = sub.add_parser("verify", help="Run real kicad-cli ERC and DRC on a KiCad project.")
    p_verify.add_argument("schematic", type=Path, help="Path to .kicad_sch file")
    p_verify.add_argument("--pcb", type=Path, default=None, help="Optional path to .kicad_pcb file")

    p_gen = sub.add_parser("generate", help="Generate KiCad 8 files from a CircuitIR JSON file.")
    p_gen.add_argument("ir_json", type=Path, help="Path to CircuitIR JSON file")
    p_gen.add_argument("-o", "--out-dir", type=Path, required=True, help="Output directory")

    p_diff = sub.add_parser("diff", help="Compute a hardware diff between two CircuitIR JSON files.")
    p_diff.add_argument("before", type=Path, help="Before CircuitIR JSON")
    p_diff.add_argument("after", type=Path, help="After CircuitIR JSON")

    p_search = sub.add_parser("search-parts", help="Search live in-stock JLCPCB/LCSC parts via jlcsearch.")
    p_search.add_argument("query", help="Search query (e.g. 'AMS1117-3.3', 'ESP32-C3', 'BME280')")
    p_search.add_argument("--package", default=None, help="Optional package filter (e.g. '0603', 'SOT-223')")
    p_search.add_argument("--limit", type=int, default=5, help="Max results to show")
    p_search.add_argument("--no-prefer-basic", action="store_true", help="Do not prioritize JLCPCB Basic parts")

    p_inspect = sub.add_parser("inspect-part", help="Fetch live JLCPCB metadata and EasyEDA pad layout for an LCSC code.")
    p_inspect.add_argument("lcsc", help="LCSC part number (e.g. 'C6186')")

    sub.add_parser("list-verified", help="List built-in datasheet-verified component templates.")

    p_design = sub.add_parser("design", help="Design a verified KiCad 8 PCB from a plain-English prompt.")
    p_design.add_argument("prompt", help="Plain-English board description")
    p_design.add_argument("-o", "--out-dir", type=Path, required=True, help="Output directory")
    p_design.add_argument("--provider", default="auto", help="LLM provider: auto, openai, anthropic, gemini, demo")
    p_design.add_argument("--model", default=None, help="Optional model override")
    p_design.add_argument("--max-attempts", type=int, default=3, help="Max auto-fix iterations")

    p_edit = sub.add_parser("edit", help="Edit an existing CircuitIR JSON or KiCad schematic from a prompt.")
    p_edit.add_argument("source", type=Path, help="Path to existing .circuiter.json or .kicad_sch file")
    p_edit.add_argument("instruction", help="Plain-English edit instruction")
    p_edit.add_argument("-o", "--out-dir", type=Path, required=True, help="Output directory")
    p_edit.add_argument("--provider", default="auto", help="LLM provider: auto, openai, anthropic, gemini, demo")
    p_edit.add_argument("--model", default=None, help="Optional model override")
    p_edit.add_argument("--max-attempts", type=int, default=3, help="Max auto-fix iterations")

    p_route = sub.add_parser("route", help="Autoroute copper traces and vias on a KiCad 8 .kicad_pcb file.")
    p_route.add_argument("pcb", type=Path, help="Path to .kicad_pcb file")
    p_route.add_argument("-o", "--output", type=Path, default=None, help="Optional output .kicad_pcb path (default: in-place)")
    p_route.add_argument("--signal-width", type=float, default=0.25, help="Signal trace width in mm (default: 0.25)")
    p_route.add_argument("--power-width", type=float, default=0.40, help="Power/GND trace width in mm (default: 0.40)")
    p_route.add_argument("--freerouting", action="store_true", help="Use Freerouting CLI/JAR if installed (falls back to A*)")
    p_route.add_argument("--dsn", type=Path, default=None, help="Optional Specctra .dsn file for Freerouting (auto-detects sibling .dsn)")

    p_fab = sub.add_parser("export-fab", help="Export JLCPCB Gerbers, Excellon drill files, ZIP, BOM CSV, and CPL CSV.")
    p_fab.add_argument("ir_json", type=Path, help="Path to .circuiter.json file")
    p_fab.add_argument("--pcb", type=Path, required=True, help="Path to .kicad_pcb file")
    p_fab.add_argument("-o", "--out-dir", type=Path, required=True, help="Output fabrication package directory")

    p_cost = sub.add_parser("estimate-cost", help="Estimate JLCPCB PCB + PCBA total cost (Basic/Extended feeder fees + BOM).")
    p_cost.add_argument("ir_json", type=Path, help="Path to .circuiter.json file")
    p_cost.add_argument("--qty", type=int, default=5, help="Target board quantity (default: 5)")
    p_cost.add_argument("--bare-only", action="store_true", help="Exclude SMT assembly and feeder fees")
    p_cost.add_argument("--live", action="store_true", help="Fetch live unit prices from JLCPCB when missing")

    p_prefab = sub.add_parser("prefab-check", help="Run pre-fabrication JLCPCB sign-off checklist.")
    p_prefab.add_argument("ir_json", type=Path, help="Path to .circuiter.json file")
    p_prefab.add_argument("--sch", type=Path, default=None, help="Optional .kicad_sch path for ERC")
    p_prefab.add_argument("--pcb", type=Path, default=None, help="Optional .kicad_pcb path for DRC")
    p_prefab.add_argument("--fab-dir", type=Path, default=None, help="Optional fab directory with Gerbers/BOM/CPL")

    p_check = sub.add_parser("check", help="Run datasheet & electrical sanity checks on a .circuiter.json board.")
    p_check.add_argument("ir_json", type=Path, help="Path to .circuiter.json file")

    p_bench = sub.add_parser("benchmark", help="Run the 20-task or 50-task Circuiter hardware benchmark suite.")
    p_bench.add_argument("--provider", default="demo", help="LLM provider: demo, auto, openai, anthropic, gemini, local_lora")
    p_bench.add_argument("--model", default=None, help="Optional model override")
    p_bench.add_argument("--suite", choices=["20", "50"], default="20", help="Benchmark suite size: 20 (default) or 50")
    p_bench.add_argument("--limit", type=int, default=None, help="Optional limit on number of tasks to run")
    p_bench.add_argument("--log-traces", type=Path, default=None, help="Optional opt-in JSONL path to log verified training traces")

    p_syn = sub.add_parser("generate-synthetic", help="Generate verified synthetic design & edit pairs (0 ERC / 0 DRC / 0 datasheet errors).")
    p_syn.add_argument("-o", "--out-traces", type=Path, required=True, help="Output verified trace JSONL path")
    p_syn.add_argument("--out-sft", type=Path, default=None, help="Optional output chat-SFT JSONL path")
    p_syn.add_argument("--core-only", action="store_true", help="Only run the 8 fast core seeds instead of the full 68-board corpus")

    p_mine = sub.add_parser("mine-kicad", help="Mine permissive open-source KiCad repos (MIT/Apache/BSD/CERN-OHL) into verified SFT JSONL.")
    p_mine.add_argument("repos", nargs="+", type=Path, help="Local directories of open-source KiCad repositories")
    p_mine.add_argument("-o", "--out-sft", type=Path, required=True, help="Output chat-SFT JSONL path")

    p_lora = sub.add_parser("prepare-lora", help="Validate, deduplicate, and split SFT JSONL datasets with a reproducible LoRA config.")
    p_lora.add_argument("inputs", nargs="+", type=Path, help="One or more chat-SFT JSONL files")
    p_lora.add_argument("-o", "--out-dir", type=Path, required=True, help="Output directory for train.jsonl, val.jsonl, and lora_config.json")
    p_lora.add_argument("--preset", default="qwen2.5-coder-14b", help="Model preset (qwen2.5-coder-14b, deepseek-coder-v2-lite-16b, qwen2.5-coder-7b, qwen2.5-coder-7b-t4, qwen2.5-coder-3b-t4, llama-3.1-8b)")
    p_lora.add_argument("--val-ratio", type=float, default=0.1, help="Validation split ratio (default: 0.1)")

    p_serve = sub.add_parser("serve", help="Launch the Circuiter web studio (FastAPI + interactive PCB UI).")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    p_serve.add_argument("--workspace", type=Path, default=None, help="Optional directory for saved web boards")
    p_serve.add_argument("--db-url", default=None, help="SQLite path or PostgreSQL DATABASE_URL (default: <workspace>/circuiter.db)")
    p_serve.add_argument("--require-auth", action="store_true", help="Require account login or API key for Studio and /mcp")

    p_mcp = sub.add_parser("mcp", help="Run the Circuiter JSON-RPC 2.0 MCP server over stdio.")
    p_mcp.add_argument("--workspace", type=Path, default=None, help="Optional directory for saved MCP boards")

    p_ds = sub.add_parser("search-datasheets", help="Search Circuiter's curated Datasheet RAG index for verified part specs.")
    p_ds.add_argument("query", help="Natural-language query (e.g. '3.3V low dropout LiPo regulator', 'I2C temperature sensor')")
    p_ds.add_argument("--top-k", type=int, default=5, help="Max results to return (default: 5)")
    p_ds.add_argument("--category", default=None, help="Optional category filter (mcu, regulator, sensor, interface, driver, etc.)")

    args = parser.parse_args(argv)

    if args.command == "parse":
        ir = parse_kicad_project(args.schematic, args.pcb)
        payload = ir.model_dump_json(indent=2)
        if args.output:
            args.output.write_text(payload + "\n", encoding="utf-8")
            print(f"Wrote CircuitIR to {args.output}")
        else:
            print(payload)
        return 0

    if args.command == "verify":
        if args.pcb is not None and not args.pcb.exists():
            print(f"Error: requested PCB file not found: {args.pcb}")
            return 1
        erc = run_erc(args.schematic)
        result: dict[str, object] = {
            "erc": {
                "passed": erc.passed,
                "errors": erc.error_count,
                "warnings": erc.warning_count,
            }
        }
        drc_passed = True
        pcb_path = args.pcb or args.schematic.with_suffix(".kicad_pcb")
        if pcb_path.exists():
            drc = run_drc(pcb_path)
            drc_passed = drc.passed
            result["drc"] = {
                "passed": drc.passed,
                "errors": drc.error_count,
                "warnings": drc.warning_count,
            }
        print(json.dumps(result, indent=2))
        return 0 if (erc.passed and drc_passed) else 1

    if args.command == "generate":
        ir = CircuitIR.model_validate_json(args.ir_json.read_text(encoding="utf-8"))
        proj = generate_kicad_project(ir, args.out_dir)
        print(f"Generated KiCad project in {proj.out_dir}")
        print(f"  Schematic: {proj.sch_path}")
        print(f"  PCB:       {proj.pcb_path}")
        return 0

    if args.command == "diff":
        before = CircuitIR.model_validate_json(args.before.read_text(encoding="utf-8"))
        after = CircuitIR.model_validate_json(args.after.read_text(encoding="utf-8"))
        print(diff_circuits(before, after).to_markdown())
        return 0

    if args.command == "search-parts":
        from circuiter.parts import JLCSearchClient

        with JLCSearchClient() as client:
            results = client.search_parts(
                args.query,
                package=args.package,
                limit=args.limit,
                prefer_basic=not args.no_prefer_basic,
            )
        print(json.dumps([r.model_dump(exclude={"raw"}) for r in results], indent=2))
        return 0

    if args.command == "inspect-part":
        from circuiter.parts import JLCSearchClient, fetch_and_parse_footprint

        with JLCSearchClient() as client:
            part = client.get_part_by_lcsc(args.lcsc)
            fp = fetch_and_parse_footprint(args.lcsc, client=client)
        payload = {
            "part": part.model_dump(exclude={"raw"}) if part else None,
            "footprint": fp.model_dump(),
        }
        print(json.dumps(payload, indent=2))
        return 0

    if args.command == "list-verified":
        from circuiter.parts import list_verified_parts

        rows = [
            {
                "key": t.key,
                "name": t.name,
                "category": t.category,
                "footprint": t.footprint,
                "default_lcsc": t.default_lcsc,
                "pins": len(t.pins),
                "datasheet_ref": t.datasheet_ref,
            }
            for t in list_verified_parts()
        ]
        print(json.dumps(rows, indent=2))
        return 0

    if args.command == "design":
        from circuiter.agent import CircuitAgent

        agent = CircuitAgent(provider_name=args.provider, model=args.model)
        result = agent.design(args.prompt, args.out_dir, max_attempts=args.max_attempts)
        print(result.explanation_md)
        return 0 if result.succeeded else 1

    if args.command == "edit":
        from circuiter.agent import CircuitAgent

        source_path = args.source.resolve()
        if args.out_dir.resolve() == source_path.parent:
            print(
                "Error: --out-dir must be a different directory than the source project "
                "so existing KiCad files and PCB routing are never overwritten in place."
            )
            return 1
        if source_path.suffix == ".kicad_sch":
            existing_ir = parse_kicad_project(source_path)
        else:
            existing_ir = CircuitIR.model_validate_json(source_path.read_text(encoding="utf-8"))
        agent = CircuitAgent(provider_name=args.provider, model=args.model)
        result = agent.edit(existing_ir, args.instruction, args.out_dir, max_attempts=args.max_attempts)
        print(result.explanation_md)
        return 0 if result.succeeded else 1

    if args.command == "route":
        from circuiter.pcb import route_pcb, route_with_freerouting

        if args.freerouting:
            route_res = route_with_freerouting(
                args.pcb,
                out_pcb_path=args.output,
                dsn_path=args.dsn,
                track_width_mm=args.signal_width,
                power_track_width_mm=args.power_width,
            )
        else:
            route_res = route_pcb(
                args.pcb,
                out_pcb_path=args.output,
                track_width_mm=args.signal_width,
                power_track_width_mm=args.power_width,
            )
        print(route_res.model_dump_json(indent=2))
        return 0 if not route_res.unrouted_nets else 1

    if args.command == "export-fab":
        from circuiter.pcb import export_jlcpcb_fab_package

        ir = CircuitIR.model_validate_json(args.ir_json.read_text(encoding="utf-8"))
        pkg = export_jlcpcb_fab_package(ir, args.pcb, args.out_dir)
        print(pkg.model_dump_json(indent=2))
        return 0

    if args.command == "estimate-cost":
        from circuiter.pcb import estimate_jlcpcb_cost

        ir = CircuitIR.model_validate_json(args.ir_json.read_text(encoding="utf-8"))
        est = estimate_jlcpcb_cost(ir, quantity=args.qty, include_assembly=(not args.bare_only), live_lookup=args.live)
        print(est.model_dump_json(indent=2))
        return 0

    if args.command == "prefab-check":
        from circuiter.pcb import run_prefab_checklist

        ir = CircuitIR.model_validate_json(args.ir_json.read_text(encoding="utf-8"))
        rep = run_prefab_checklist(ir, sch_path=args.sch, pcb_path=args.pcb, fab_dir=args.fab_dir)
        print(rep.model_dump_json(indent=2))
        return 0 if rep.ready_to_order else 1

    if args.command == "check":
        from circuiter.checks import run_datasheet_checks

        ir = CircuitIR.model_validate_json(args.ir_json.read_text(encoding="utf-8"))
        report = run_datasheet_checks(ir)
        print(report.to_markdown())
        return 0 if report.passed else 1

    if args.command == "benchmark":
        from circuiter.data import TraceLogger, run_benchmark

        logger = TraceLogger(args.log_traces, opt_in=True) if args.log_traces else None
        bench = run_benchmark(
            provider_name=args.provider,
            model=args.model,
            trace_logger=logger,
            limit=args.limit,
            suite=args.suite,
        )
        print(bench.to_markdown())
        return 0 if bench.passed == bench.total else 1

    if args.command == "generate-synthetic":
        from circuiter.data import generate_synthetic_dataset

        rep = generate_synthetic_dataset(
            args.out_traces,
            out_sft_jsonl=args.out_sft,
            include_expanded=not args.core_only,
        )
        print(rep.model_dump_json(indent=2))
        return 0 if rep.verified_kept > 0 else 1

    if args.command == "mine-kicad":
        from circuiter.data import mine_kicad_repositories

        rep = mine_kicad_repositories(args.repos, out_sft_jsonl=args.out_sft)
        print(rep.model_dump_json(indent=2))
        return 0

    if args.command == "prepare-lora":
        from circuiter.data import prepare_sft_dataset

        rep = prepare_sft_dataset(args.inputs, args.out_dir, preset=args.preset, val_ratio=args.val_ratio)
        print(rep.model_dump_json(indent=2))
        return 0

    if args.command == "serve":
        import uvicorn

        from circuiter.web import create_app

        app = create_app(
            workspace_dir=args.workspace,
            db_url=args.db_url,
            require_auth=True if args.require_auth else None,
        )
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    if args.command == "mcp":
        from circuiter.mcp import run_stdio_server

        return run_stdio_server(workspace_dir=args.workspace)

    if args.command == "search-datasheets":
        from circuiter.parts.datasheet_rag import search_datasheets

        hits = search_datasheets(args.query, top_k=args.top_k, category=args.category)
        if not hits:
            print("No matching datasheet cards found.")
            return 0
        for h in hits:
            c = h.card
            print(f"[{h.score:.2f}] {c.part_name} ({c.part_key}, LCSC {c.lcsc_part}) — {c.citation}")
            print(f"  Operating: {c.operating_voltage} | Abs Max: {c.abs_max_voltage}")
            if c.required_externals:
                print(f"  Required externals: {'; '.join(c.required_externals)}")
            if c.design_gotchas:
                print(f"  Gotchas: {'; '.join(c.design_gotchas)}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
