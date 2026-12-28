"""Circuiter MCP Server (JSON-RPC 2.0 over stdio and FastAPI HTTP).

Exposes PCBEditor-compatible hardware design tools backed by Circuiter's
deterministic Circuit IR, KiCad 8 CLI verification, 2-layer autorouter,
datasheet sanity checker, live JLCPCB sourcing, and plain-English explainer:

- `design_board`
- `edit_board`
- `route_board`
- `review_board`
- `run_drc`
- `search_parts`
- `import_kicad`
- `export_board`
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Optional

from circuiter.agent.explainer import explain_circuit_markdown
from circuiter.agent.loop import CircuitAgent
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import run_drc as kicad_run_drc, run_erc as kicad_run_erc
from circuiter.kicad.generator import generate_kicad_project
from circuiter.kicad.parser import parse_kicad_project
from circuiter.parts.jlcsearch import JLCSearchClient
from circuiter.pcb.fab_export import (
    _sync_placements_from_pcb,
    export_jlcpcb_bom,
    export_jlcpcb_cpl,
    export_jlcpcb_fab_package,
)
from circuiter.pcb.router import route_pcb

_BOARD_ID_RE = re.compile(r"^[a-f0-9]{12}$")

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "design_board",
        "description": "Design a verified low-voltage KiCad 8 PCB from a plain-English prompt, run ERC/DRC + datasheet checks, optionally autoroute 2-layer copper, and export JLCPCB fab files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Plain-English circuit description (<= 24V DC)."},
                "provider": {"type": "string", "default": "demo", "description": "LLM provider: demo, auto, anthropic, openai, gemini."},
                "auto_route": {"type": "boolean", "default": True, "description": "Run 2-layer copper autorouter after placement."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "edit_board",
        "description": "Edit an existing Circuiter board with a plain-English instruction and return a PR-style hardware diff (parts/nets/BOM cost delta/risks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "description": "12-char hex board ID returned by design_board or import_kicad."},
                "instruction": {"type": "string", "description": "Plain-English edit instruction (e.g., 'Add a green 3.3V status LED')."},
                "provider": {"type": "string", "default": "demo"},
                "auto_route": {"type": "boolean", "default": True},
            },
            "required": ["board_id", "instruction"],
        },
    },
    {
        "name": "route_board",
        "description": "Run Circuiter's deterministic 2-layer copper trace + via autorouter on an existing board and re-verify KiCad DRC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "description": "12-char hex board ID."},
            },
            "required": ["board_id"],
        },
    },
    {
        "name": "review_board",
        "description": "Run datasheet & electrical sanity checks plus KiCad ERC/DRC on a board and return plain-English findings with datasheet citations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "description": "12-char hex board ID."},
            },
            "required": ["board_id"],
        },
    },
    {
        "name": "run_drc",
        "description": "Run real kicad-cli PCB DRC on a board and return layout error/warning counts and violations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "description": "12-char hex board ID."},
            },
            "required": ["board_id"],
        },
    },
    {
        "name": "search_parts",
        "description": "Search live free JLCPCB/LCSC component stock and pricing (preferring JLCPCB Basic parts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Part search query (e.g., 'AMS1117-3.3', '10k 0603')."},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 25},
                "basic_only": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "import_kicad",
        "description": "Import an existing KiCad 8 schematic (.kicad_sch) and optional PCB (.kicad_pcb) into Circuiter Studio for review, diffing, or AI editing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "schematic_path": {"type": "string", "description": "Absolute path to a .kicad_sch file."},
                "pcb_path": {"type": "string", "description": "Optional absolute path to a .kicad_pcb file."},
            },
            "required": ["schematic_path"],
        },
    },
    {
        "name": "export_board",
        "description": "Export a ready-to-order JLCPCB manufacturing package (Gerbers + Excellon drills ZIP, JLCPCB BOM CSV, CPL pick-and-place CSV).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "description": "12-char hex board ID."},
            },
            "required": ["board_id"],
        },
    },
    {
        "name": "search_datasheets",
        "description": "Search Circuiter's verified Datasheet RAG index for operating voltages, absolute maximum ratings, required external parts, and design gotchas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language datasheet query (e.g. '3.3V LiPo LDO', 'I2C temperature sensor')."},
                "top_k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                "category": {"type": "string", "description": "Optional category filter (mcu, regulator, sensor, interface, driver, etc.)."},
            },
            "required": ["query"],
        },
    },
]


class CircuiterMCPServer:
    """Stateful MCP JSON-RPC 2.0 handler backed by a local Circuiter board workspace."""

    def __init__(self, workspace_dir: Optional[Path] = None, *, allow_local_import: bool = True) -> None:
        self.workspace_dir = (
            workspace_dir or (Path.home() / ".cache" / "circuiter" / "web_boards")
        ).resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.allow_local_import = allow_local_import

    def _board_dir(self, board_id: str) -> Path:
        if not _BOARD_ID_RE.fullmatch(board_id):
            raise ValueError(f"Invalid board_id: '{board_id}'")
        d = (self.workspace_dir / board_id).resolve()
        if d.parent != self.workspace_dir:
            raise ValueError("Invalid board directory.")
        return d

    def _load_state(self, board_id: str) -> dict[str, Any]:
        sp = self._board_dir(board_id) / "state.json"
        if not sp.exists():
            raise FileNotFoundError(f"Board '{board_id}' not found.")
        return json.loads(sp.read_text(encoding="utf-8"))

    def _save_state(self, board_id: str, state: dict[str, Any]) -> None:
        sp = self._board_dir(board_id) / "state.json"
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _refresh_fab(ir: CircuitIR, pcb_path: Path, bdir: Path, *, allow_gerbers: bool) -> dict[str, Any]:
        fab_dir = bdir / "fab"
        shutil.rmtree(fab_dir, ignore_errors=True)
        if allow_gerbers:
            pkg = export_jlcpcb_fab_package(ir, pcb_path, fab_dir)
            return {
                "gerbers_zip": str(pkg.gerber_zip),
                "bom_csv": str(pkg.bom_csv),
                "cpl_csv": str(pkg.cpl_csv),
                "bom_rows": pkg.bom_line_count,
                "cpl_rows": pkg.cpl_part_count,
                "gerber_count": len(pkg.gerber_files),
            }
        fab_dir.mkdir(parents=True, exist_ok=True)
        bom_csv = export_jlcpcb_bom(ir, fab_dir / "bom_jlcpcb.csv")
        synced_ir = _sync_placements_from_pcb(ir, pcb_path) if pcb_path.exists() else ir
        cpl_csv = export_jlcpcb_cpl(synced_ir, fab_dir / "cpl_jlcpcb.csv")
        return {
            "gerbers_zip": None,
            "bom_csv": str(bom_csv),
            "cpl_csv": str(cpl_csv),
            "bom_rows": None,
            "cpl_rows": None,
            "gerber_count": 0,
        }

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a named MCP tool and return a structured JSON-serializable result."""
        if name == "design_board":
            return self._tool_design_board(arguments)
        if name == "edit_board":
            return self._tool_edit_board(arguments)
        if name == "route_board":
            return self._tool_route_board(arguments)
        if name == "review_board":
            return self._tool_review_board(arguments)
        if name == "run_drc":
            return self._tool_run_drc(arguments)
        if name == "search_parts":
            return self._tool_search_parts(arguments)
        if name == "import_kicad":
            return self._tool_import_kicad(arguments)
        if name == "export_board":
            return self._tool_export_board(arguments)
        if name == "search_datasheets":
            return self._tool_search_datasheets(arguments)
        raise ValueError(f"Unknown MCP tool: '{name}'")

    def _tool_search_datasheets(self, args: dict[str, Any]) -> dict[str, Any]:
        from circuiter.parts.datasheet_rag import search_datasheets

        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("query is required.")
        top_k = max(1, min(int(args.get("top_k", 5)), 20))
        category = args.get("category")
        hits = search_datasheets(query, top_k=top_k, category=str(category) if category else None)
        return {
            "query": query,
            "count": len(hits),
            "results": [h.model_dump() for h in hits],
        }

    def _tool_design_board(self, args: dict[str, Any]) -> dict[str, Any]:
        prompt = str(args.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("prompt is required.")
        provider = str(args.get("provider", "demo"))
        auto_route = bool(args.get("auto_route", True))

        board_id = uuid.uuid4().hex[:12]
        bdir = self._board_dir(board_id)
        bdir.mkdir(parents=True, exist_ok=True)

        agent = CircuitAgent(provider_name=provider)
        res = agent.design(prompt, bdir, max_attempts=3)
        if not res.succeeded or res.ir is None or res.pcb_path is None:
            err = res.attempts[-1].error if res.attempts else "Design failed."
            raise RuntimeError(f"design_board failed: {err}")

        pcb_path = Path(res.pcb_path)
        route_stats = None
        drc_errors = res.drc.error_count if res.drc else 0
        routed_cleanly = False
        if auto_route:
            rr = route_pcb(pcb_path)
            route_stats = rr.model_dump()
            drc_after = kicad_run_drc(pcb_path)
            drc_errors = len(
                [v for v in drc_after.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"]
            )
            routed_cleanly = len(rr.unrouted_nets) == 0 and drc_errors == 0

        fab_info = self._refresh_fab(res.ir, pcb_path, bdir, allow_gerbers=routed_cleanly)
        now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
        state = {
            "board_id": board_id,
            "created_at": now,
            "updated_at": now,
            "version": 1,
            "provider": res.provider,
            "ir": res.ir.model_dump(),
            "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
            "route_stats": route_stats,
            "explanation_md": res.explanation_md,
            "builder_code": res.attempts[-1].code if res.attempts else "",
            "history": [],
        }
        self._save_state(board_id, state)

        return {
            "board_id": board_id,
            "project_name": res.ir.project_name,
            "component_count": len(res.ir.components),
            "net_count": len(res.ir.nets),
            "erc_errors": res.erc.error_count if res.erc else 0,
            "drc_layout_errors": drc_errors,
            "datasheet_passed": res.datasheet_report.passed if res.datasheet_report else True,
            "route_stats": route_stats,
            "gerbers_zip": fab_info["gerbers_zip"],
            "bom_csv": fab_info["bom_csv"],
            "cpl_csv": fab_info["cpl_csv"],
            "explanation_md": res.explanation_md,
            "usage": {
                "input_tokens": int(res.input_tokens),
                "output_tokens": int(res.output_tokens),
                "attempts": len(res.attempts) or 1,
                "component_count": len(res.ir.components),
                "layers": res.ir.board.layers,
                "provider": res.provider,
                "model": res.model,
            },
        }

    def _tool_edit_board(self, args: dict[str, Any]) -> dict[str, Any]:
        board_id = str(args.get("board_id", ""))
        instruction = str(args.get("instruction", "")).strip()
        if not instruction:
            raise ValueError("instruction is required.")
        provider = str(args.get("provider", "demo"))
        auto_route = bool(args.get("auto_route", True))

        prev = self._load_state(board_id)
        before_ir = CircuitIR.model_validate(prev["ir"])
        bdir = self._board_dir(board_id)
        next_ver = int(prev.get("version", 1)) + 1
        rev_dir = bdir / f"rev_{next_ver}"
        rev_dir.mkdir(parents=True, exist_ok=True)

        agent = CircuitAgent(provider_name=provider)
        res = agent.edit(before_ir, instruction, rev_dir, max_attempts=3)
        if not res.succeeded or res.ir is None or res.pcb_path is None:
            err = res.attempts[-1].error if res.attempts else "Edit failed."
            raise RuntimeError(f"edit_board failed: {err}")

        rev_pcb = Path(res.pcb_path)
        route_stats = None
        routed_cleanly = False
        if auto_route:
            rr = route_pcb(rev_pcb)
            route_stats = rr.model_dump()
            drc_after = kicad_run_drc(rev_pcb)
            layout_errs = len(
                [v for v in drc_after.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"]
            )
            routed_cleanly = len(rr.unrouted_nets) == 0 and layout_errs == 0

        for fname in (
            f"{res.ir.project_name}.kicad_pro",
            f"{res.ir.project_name}.kicad_sch",
            f"{res.ir.project_name}.kicad_pcb",
            f"{res.ir.project_name}.circuiter.json",
            "EXPLANATION.md",
            "builder_code.py",
        ):
            src = rev_dir / fname
            if src.exists():
                (bdir / fname).write_bytes(src.read_bytes())

        self._refresh_fab(res.ir, bdir / f"{res.ir.project_name}.kicad_pcb", bdir, allow_gerbers=routed_cleanly)
        now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
        state = {
            **prev,
            "updated_at": now,
            "version": next_ver,
            "ir": res.ir.model_dump(),
            "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
            "route_stats": route_stats,
            "diff": res.diff.model_dump() if res.diff else None,
            "explanation_md": res.explanation_md,
            "builder_code": res.attempts[-1].code if res.attempts else "",
        }
        self._save_state(board_id, state)

        return {
            "board_id": board_id,
            "version": next_ver,
            "diff": res.diff.model_dump() if res.diff else None,
            "diff_markdown": res.diff.to_markdown() if res.diff else "",
            "datasheet_passed": res.datasheet_report.passed if res.datasheet_report else True,
            "route_stats": route_stats,
            "usage": {
                "input_tokens": int(res.input_tokens),
                "output_tokens": int(res.output_tokens),
                "attempts": len(res.attempts) or 1,
                "component_count": len(res.ir.components),
                "layers": res.ir.board.layers,
                "provider": res.provider,
                "model": res.model,
            },
        }

    def _tool_route_board(self, args: dict[str, Any]) -> dict[str, Any]:
        board_id = str(args.get("board_id", ""))
        state = self._load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = self._board_dir(board_id)
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        rr = route_pcb(pcb_path)
        drc = kicad_run_drc(pcb_path)
        layout_errs = len(
            [v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"]
        )
        self._refresh_fab(ir, pcb_path, bdir, allow_gerbers=(len(rr.unrouted_nets) == 0 and layout_errs == 0))
        state["route_stats"] = rr.model_dump()
        self._save_state(board_id, state)
        return {
            "board_id": board_id,
            "route_stats": rr.model_dump(),
            "drc_layout_errors": layout_errs,
        }

    def _tool_review_board(self, args: dict[str, Any]) -> dict[str, Any]:
        board_id = str(args.get("board_id", ""))
        state = self._load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = self._board_dir(board_id)
        sch_path = bdir / f"{ir.project_name}.kicad_sch"
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"

        ds = run_datasheet_checks(ir)
        erc = kicad_run_erc(sch_path) if sch_path.exists() else None
        drc = kicad_run_drc(pcb_path) if pcb_path.exists() else None
        layout_errs = (
            len([v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"])
            if drc
            else 0
        )
        return {
            "board_id": board_id,
            "erc_errors": erc.error_count if erc else None,
            "drc_layout_errors": layout_errs,
            "datasheet_report": ds.model_dump(),
            "datasheet_markdown": ds.to_markdown(),
        }

    def _tool_run_drc(self, args: dict[str, Any]) -> dict[str, Any]:
        board_id = str(args.get("board_id", ""))
        state = self._load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        pcb_path = self._board_dir(board_id) / f"{ir.project_name}.kicad_pcb"
        drc = kicad_run_drc(pcb_path)
        layout_errs = [
            v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"
        ]
        unconnected_errs = [
            v for v in drc.violations if v.get("severity") == "error" and v.get("type") == "unconnected_items"
        ]
        return {
            "board_id": board_id,
            "passed": drc.error_count == 0,
            "layout_error_count": len(layout_errs),
            "unconnected_error_count": len(unconnected_errs),
            "total_error_count": drc.error_count,
            "warning_count": drc.warning_count,
            "layout_violations": layout_errs[:20],
        }

    def _tool_search_parts(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("query is required.")
        limit = int(args.get("limit", 8))
        basic_only = bool(args.get("basic_only", False))
        with JLCSearchClient() as client:
            parts = client.search_parts(query, limit=limit, prefer_basic=True)
        if basic_only:
            parts = [p for p in parts if p.jlcpcb_basic]
        return {"query": query, "parts": [p.model_dump(exclude={"raw"}) for p in parts]}

    def _tool_import_kicad(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_local_import:
            raise PermissionError(
                "import_kicad from server filesystem paths is disabled in hosted multi-tenant mode. "
                "Upload a KiCad .zip project via POST /api/boards/upload-zip instead."
            )
        sch_path = Path(str(args.get("schematic_path", ""))).resolve()
        if not sch_path.exists() or sch_path.suffix != ".kicad_sch":
            raise FileNotFoundError(f"KiCad schematic not found: {sch_path}")
        pcb_arg = args.get("pcb_path")
        pcb_path = Path(str(pcb_arg)).resolve() if pcb_arg else None
        ir = parse_kicad_project(sch_path, pcb_path)

        board_id = uuid.uuid4().hex[:12]
        bdir = self._board_dir(board_id)
        bdir.mkdir(parents=True, exist_ok=True)
        generate_kicad_project(ir, bdir)
        # Preserve original user schematic (+ sibling hierarchical sheets), project DRC rules, and routed PCB layout
        for sibling_sch in sch_path.parent.glob("*.kicad_sch"):
            if sibling_sch != sch_path:
                (bdir / sibling_sch.name).write_bytes(sibling_sch.read_bytes())
        (bdir / f"{ir.project_name}.kicad_sch").write_bytes(sch_path.read_bytes())
        src_pro = (pcb_path or sch_path).with_suffix(".kicad_pro")
        if src_pro.exists():
            (bdir / f"{ir.project_name}.kicad_pro").write_bytes(src_pro.read_bytes())
        src_dru = (pcb_path or sch_path).with_suffix(".kicad_dru")
        if src_dru.exists():
            (bdir / f"{ir.project_name}.kicad_dru").write_bytes(src_dru.read_bytes())
        if pcb_path is not None and pcb_path.exists():
            (bdir / f"{ir.project_name}.kicad_pcb").write_bytes(pcb_path.read_bytes())
        ds = run_datasheet_checks(ir)
        exp = explain_circuit_markdown(ir, datasheet_report=ds)

        now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
        state = {
            "board_id": board_id,
            "created_at": now,
            "updated_at": now,
            "version": 1,
            "provider": "import",
            "ir": ir.model_dump(),
            "datasheet_report": ds.model_dump(),
            "explanation_md": exp,
            "builder_code": "",
            "history": [],
        }
        self._save_state(board_id, state)
        return {
            "board_id": board_id,
            "project_name": ir.project_name,
            "component_count": len(ir.components),
            "net_count": len(ir.nets),
            "datasheet_passed": ds.passed,
        }

    def _tool_export_board(self, args: dict[str, Any]) -> dict[str, Any]:
        board_id = str(args.get("board_id", ""))
        state = self._load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = self._board_dir(board_id)
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        fab_info = self._refresh_fab(ir, pcb_path, bdir, allow_gerbers=True)
        return {
            "board_id": board_id,
            **fab_info,
        }

    def handle_jsonrpc(self, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process a single MCP JSON-RPC 2.0 request and return the response (or None for notifications)."""
        req_id = payload.get("id")
        method = payload.get("method", "")
        params = payload.get("params") or {}

        # Notifications have no `id` and expect no response
        if req_id is None and str(method).startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "circuiter-mcp", "version": "0.1.0"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                tools = (
                    TOOL_DEFINITIONS
                    if self.allow_local_import
                    else [t for t in TOOL_DEFINITIONS if t["name"] != "import_kicad"]
                )
                result = {"tools": tools}
            elif method == "tools/call":
                tool_name = str(params.get("name", ""))
                tool_args = params.get("arguments") or {}
                tool_output = self.call_tool(tool_name, tool_args)
                result = {
                    "content": [
                        {"type": "text", "text": json.dumps(tool_output, indent=2)}
                    ],
                    "structuredContent": tool_output,
                    "isError": False,
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }


def run_stdio_server(workspace_dir: Optional[Path] = None) -> int:
    """Run the Circuiter MCP server over line-delimited JSON-RPC 2.0 stdin/stdout."""
    server = CircuiterMCPServer(workspace_dir=workspace_dir)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
            continue
        resp = server.handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0
