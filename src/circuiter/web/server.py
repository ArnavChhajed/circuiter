"""FastAPI backend for the Circuiter web studio.

Exposes REST endpoints for:
- Prompt-to-board design (`POST /api/design`)
- Iterative editing with PR-style hardware diffs (`POST /api/boards/{board_id}/edit`)
- 2-layer copper autorouting (`POST /api/boards/{board_id}/route`)
- Datasheet & electrical sanity checks (`POST /api/boards/{board_id}/check`)
- JLCPCB manufacturing package export (`POST /api/boards/{board_id}/export-fab`)
- Whitelisted artifact downloads (`GET /api/boards/{board_id}/download/{artifact}`)
- Live JLCPCB/LCSC part search (`GET /api/parts/search`) & verified library (`GET /api/parts/verified`)
- Static SPA serving from `src/circuiter/web/static/`
"""

from __future__ import annotations

import contextvars
import csv
import datetime as _dt
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from circuiter.agent.explainer import explain_circuit_markdown
from circuiter.agent.loop import CircuitAgent
from circuiter.agent.memory import (
    export_self_improve_sft,
    extract_hardware_preferences,
    extract_prompt_tags,
    format_memory_context,
    get_self_improve_stats,
    get_user_rag_trace_paths,
    record_verified_self_improvement,
)
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.data.traces import TraceLogger
from circuiter.db.store import LOCAL_USER_ID, DatabaseStore
from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import (
    _require_kicad_cli,
    export_glb,
    find_kicad_cli,
    render_pcb_3d_png,
    run_drc,
    run_erc,
)
from circuiter.kicad.generator import generate_kicad_project
from circuiter.kicad.parser import parse_kicad_project
from circuiter.kicad.sexpr import find_child as find_first, find_children as find_all, parse_sexpr
from circuiter.parts.jlcsearch import JLCSearchClient
from circuiter.parts.verified_library import list_verified_parts
from circuiter.pcb.fab_export import (
    _sync_placements_from_pcb,
    detect_pcb_bounds,
    detect_pcb_origin,
    export_jlcpcb_bom,
    export_jlcpcb_cpl,
    export_jlcpcb_fab_package,
)
from circuiter.pcb.placement import BOARD_ORIGIN_X_MM, BOARD_ORIGIN_Y_MM
from circuiter.pcb.render3d import render_pcb_isometric_svg
from circuiter.pcb.router import route_pcb as autoroute_pcb
from circuiter.web.auth import (
    GOOGLE_OAUTH_STATE_COOKIE,
    SESSION_COOKIE_NAME,
    build_google_auth_url,
    exchange_google_code,
    extract_auth_token,
    get_google_oauth_config,
    resolve_request_user,
)
from circuiter.web.billing import (
    FREE_TRIAL_ADVISOR_PROMPTS,
    FREE_TRIAL_BUILDS,
    MAX_TOPUP_CENTS,
    MIN_TOPUP_CENTS,
    calculate_token_cost_cents,
    create_stripe_checkout_session,
    estimate_text_tokens,
    evaluate_quota,
    generate_zelle_reference_code,
    public_pricing_info,
    verify_stripe_webhook_signature,
    zelle_config,
)
from circuiter.web.email import email_delivery_config, send_feedback_email
from circuiter.web.jobs import JobManager, JobQueueFullError, ProgressFn

_BOARD_ID_RE = re.compile(r"^[a-f0-9]{12}$")
_STATIC_DIR = Path(__file__).parent / "static"
_CURRENT_USER_ID: contextvars.ContextVar[str] = contextvars.ContextVar("circuiter_user_id", default=LOCAL_USER_ID)


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=256)
    display_name: Optional[str] = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(default="default", min_length=1, max_length=64)


class DesignRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=2000)
    provider: str = Field(default="demo")
    model: Optional[str] = None
    auto_route: bool = Field(default=True)
    opt_in_traces: bool = Field(default=False)
    thread_id: Optional[str] = Field(default=None)


class EditRequest(BaseModel):
    instruction: str = Field(..., min_length=3, max_length=2000)
    provider: str = Field(default="demo")
    model: Optional[str] = None
    auto_route: bool = Field(default=True)
    opt_in_traces: bool = Field(default=False)
    staged: bool = Field(default=False)
    thread_id: Optional[str] = Field(default=None)


class ComponentMove(BaseModel):
    ref: str = Field(..., min_length=1, max_length=32)
    x_mm: float = Field(..., ge=0.0, le=500.0)
    y_mm: float = Field(..., ge=0.0, le=500.0)
    rotation_deg: Optional[float] = None


class RepositionRequest(BaseModel):
    moves: list[ComponentMove] = Field(..., min_length=1, max_length=100)
    auto_route: bool = Field(default=True)


class AdviseRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    board_id: Optional[str] = Field(default=None)
    provider: str = Field(default="demo")
    history: list[dict[str, str]] = Field(default_factory=list)
    thread_id: Optional[str] = Field(default=None)


class FeedbackRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=254)
    category: str = Field(default="feedback", max_length=32)
    message: str = Field(..., min_length=3, max_length=5000)
    page_url: str = Field(default="", max_length=500)
    website: str = Field(default="", max_length=200)  # Anti-spam honeypot (must stay blank)


class FeedbackStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(new|read|replied|archived)$")


class PreferencesUpdateRequest(BaseModel):
    self_improve_opt_in: bool


class ChatThreadCreateRequest(BaseModel):
    title: str = Field(default="New PCB Chat", max_length=120)
    mode: str = Field(default="advisor")
    board_id: Optional[str] = Field(default=None)


class ChatThreadUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    mode: Optional[str] = Field(default=None)
    board_id: Optional[str] = Field(default=None)


class MemoryUpsertRequest(BaseModel):
    category: str = Field(default="preference", min_length=1, max_length=32)
    key: str = Field(..., min_length=1, max_length=64)
    value: str = Field(..., min_length=1, max_length=240)


class StripeCheckoutRequest(BaseModel):
    amount_cents: int = Field(..., ge=MIN_TOPUP_CENTS, le=MAX_TOPUP_CENTS)
    pack_name: Optional[str] = Field(default=None, max_length=80)


class ZelleCreateRequest(BaseModel):
    amount_cents: int = Field(..., ge=MIN_TOPUP_CENTS, le=MAX_TOPUP_CENTS)


class ZelleSubmitRequest(BaseModel):
    sender_name: str = Field(..., min_length=2, max_length=120)
    confirmation_note: str = Field(default="", max_length=240)


class AdminRejectPaymentRequest(BaseModel):
    reason: str = Field(default="", max_length=240)


def _validate_board_id(board_id: str) -> str:
    if not _BOARD_ID_RE.fullmatch(board_id):
        raise HTTPException(status_code=400, detail="Invalid board_id format.")
    return board_id


def _serialize_verif(rep: Any) -> Optional[dict[str, Any]]:
    if rep is None:
        return None
    if hasattr(rep, "model_dump"):
        return rep.model_dump()
    return {
        "kind": getattr(rep, "kind", ""),
        "passed": bool(getattr(rep, "passed", False)),
        "error_count": int(getattr(rep, "error_count", 0)),
        "warning_count": int(getattr(rep, "warning_count", 0)),
        "violations": list(getattr(rep, "violations", [])),
    }


def _strip_routed_copper_from_pcb(pcb_text: str, moved_refs: set[str]) -> str:
    """Remove top-level `(segment ...)` and `(via ...)` blocks on moved nets or intersecting moved pads."""
    tree = parse_sexpr(pcb_text)
    affected_net_ids: set[int] = set()
    # (cx, cy, radius_mm, is_thru_hole, copper_layers)
    moved_pads: list[tuple[float, float, float, bool, set[str]]] = []
    if isinstance(tree, list):
        for fp in find_all(tree, "footprint"):
            ref = ""
            for prop in find_all(fp, "property"):
                if len(prop) >= 3 and str(prop[1]) == "Reference":
                    ref = str(prop[2])
                    break
            if not ref:
                for fpt in find_all(fp, "fp_text"):
                    if len(fpt) >= 3 and str(fpt[1]) == "reference":
                        ref = str(fpt[2])
                        break
            if ref not in moved_refs:
                continue
            fp_at = find_first(fp, "at")
            fx = float(fp_at[1]) if (fp_at and len(fp_at) >= 3) else 0.0
            fy = float(fp_at[2]) if (fp_at and len(fp_at) >= 3) else 0.0
            frot = float(fp_at[3]) if (fp_at and len(fp_at) >= 4) else 0.0
            rad = math.radians(-frot)
            cos_r, sin_r = math.cos(rad), math.sin(rad)
            for pad in find_all(fp, "pad"):
                net_node = find_first(pad, "net")
                if net_node and len(net_node) >= 2:
                    try:
                        nid = int(net_node[1])
                        if nid > 0:
                            affected_net_ids.add(nid)
                    except ValueError:
                        pass
                pat = find_first(pad, "at")
                psz = find_first(pad, "size")
                players = find_first(pad, "layers")
                if pat and psz and len(pat) >= 3 and len(psz) >= 3:
                    lx, ly = float(pat[1]), float(pat[2])
                    px = fx + lx * cos_r - ly * sin_r
                    py = fy + lx * sin_r + ly * cos_r
                    radius = max(float(psz[1]), float(psz[2])) / 2.0 + 0.6
                    layer_tokens = [str(tok) for tok in players[1:]] if players else ["F.Cu"]
                    is_thru = "*.Cu" in layer_tokens or (len(pad) >= 3 and str(pad[2]) == "thru_hole")
                    cu_layers = {t for t in layer_tokens if t.endswith(".Cu") and t != "*.Cu"}
                    if not cu_layers and not is_thru:
                        cu_layers = {"F.Cu"}
                    moved_pads.append((px, py, radius, is_thru, cu_layers))

        def _point_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
            dx, dy = x2 - x1, y2 - y1
            len_sq = dx * dx + dy * dy
            if len_sq <= 1e-12:
                return math.hypot(px - x1, py - y1)
            t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
            return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

        if moved_pads:
            for seg in find_all(tree, "segment"):
                st = find_first(seg, "start")
                en = find_first(seg, "end")
                nt = find_first(seg, "net")
                ly = find_first(seg, "layer")
                wd = find_first(seg, "width")
                if st and en and nt and len(st) >= 3 and len(en) >= 3 and len(nt) >= 2:
                    seg_layer = str(ly[1]) if (ly and len(ly) >= 2) else "F.Cu"
                    seg_half_w = (float(wd[1]) / 2.0) if (wd and len(wd) >= 2) else 0.125
                    x1, y1, x2, y2 = float(st[1]), float(st[2]), float(en[1]), float(en[2])
                    for px, py, radius, is_thru, cu_layers in moved_pads:
                        if not is_thru and seg_layer not in cu_layers:
                            continue
                        if _point_to_seg_dist(px, py, x1, y1, x2, y2) <= (radius + seg_half_w):
                            try:
                                nid = int(nt[1])
                                if nid > 0:
                                    affected_net_ids.add(nid)
                            except ValueError:
                                pass
                            break
            for via in find_all(tree, "via"):
                at = find_first(via, "at")
                nt = find_first(via, "net")
                sz = find_first(via, "size")
                if at and nt and len(at) >= 3 and len(nt) >= 2:
                    vx, vy = float(at[1]), float(at[2])
                    via_r = (float(sz[1]) / 2.0) if (sz and len(sz) >= 2) else 0.3
                    for px, py, radius, _is_thru, _cu_layers in moved_pads:
                        if math.hypot(px - vx, py - vy) <= (radius + via_r):
                            try:
                                nid = int(nt[1])
                                if nid > 0:
                                    affected_net_ids.add(nid)
                            except ValueError:
                                pass
                            break

    if not affected_net_ids:
        return pcb_text

    def _block_net_id(block: str) -> Optional[int]:
        parsed = parse_sexpr(block)
        if not isinstance(parsed, list):
            return None
        net_node = find_first(parsed, "net")
        if net_node and len(net_node) >= 2:
            try:
                return int(net_node[1])
            except ValueError:
                return None
        return None

    n = len(pcb_text)
    res: list[str] = []
    cursor = 0
    i = 0
    in_str = False
    esc = False
    depth = 0
    cand_start: Optional[int] = None
    while i < n:
        ch = pcb_text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            depth += 1
            if cand_start is None and depth == 2:
                head = pcb_text[i : i + 10]
                if head.startswith(("(segment ", "(segment\n", "(segment\t", "(via ", "(via\n", "(via\t")):
                    cand_start = i
        elif ch == ")":
            if cand_start is not None and depth == 2:
                block = pcb_text[cand_start : i + 1]
                if _block_net_id(block) in affected_net_ids:
                    res.append(pcb_text[cursor:cand_start])
                    cursor = i + 1
                cand_start = None
            depth -= 1
        i += 1
    res.append(pcb_text[cursor:])
    return "".join(res)


def _patch_footprint_positions_in_pcb(
    pcb_text: str,
    moves: dict[str, tuple[float, float, Optional[float]]],
) -> str:
    """Update top-level `(at X Y [ROT])` inside moved `(footprint ...)` blocks without rewriting the project."""

    def _rewrite_fp(block: str) -> str:
        tree = parse_sexpr(block)
        if not isinstance(tree, list) or not tree or tree[0] != "footprint":
            return block
        ref = ""
        for prop in find_all(tree, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                break
        if not ref:
            for fpt in find_all(tree, "fp_text"):
                if len(fpt) >= 3 and str(fpt[1]) == "reference":
                    ref = str(fpt[2])
                    break
        if ref not in moves:
            return block
        nx, ny, nrot = moves[ref]
        # Locate the footprint's direct child `(at ...)` at depth 1 inside `block`
        d = 0
        s_flag = False
        e_flag = False
        at_start = None
        at_end = None
        for idx, ch in enumerate(block):
            if s_flag:
                if e_flag:
                    e_flag = False
                elif ch == "\\":
                    e_flag = True
                elif ch == '"':
                    s_flag = False
                continue
            if ch == '"':
                s_flag = True
            elif ch == "(":
                d += 1
                if d == 2 and block[idx : idx + 4] in ("(at ", "(at\t", "(at\n"):
                    at_start = idx
            elif ch == ")":
                if d == 2 and at_start is not None:
                    at_end = idx + 1
                    break
                d -= 1
        if at_start is None or at_end is None:
            return block
        old_at = parse_sexpr(block[at_start:at_end])
        rot = nrot
        if rot is None and isinstance(old_at, list) and len(old_at) >= 4:
            try:
                rot = float(old_at[3])
            except ValueError:
                rot = 0.0
        new_at = f"(at {nx:.3f} {ny:.3f} {rot:.1f})" if rot is not None else f"(at {nx:.3f} {ny:.3f})"
        return block[:at_start] + new_at + block[at_end:]

    n = len(pcb_text)
    res: list[str] = []
    cursor = 0
    i = 0
    in_str = False
    esc = False
    depth = 0
    fp_start: Optional[int] = None
    while i < n:
        ch = pcb_text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            depth += 1
            if fp_start is None and depth == 2 and pcb_text[i : i + 11] in ("(footprint ", "(footprint\n", "(footprint\t"):
                fp_start = i
        elif ch == ")":
            if fp_start is not None and depth == 2:
                res.append(pcb_text[cursor:fp_start])
                res.append(_rewrite_fp(pcb_text[fp_start : i + 1]))
                cursor = i + 1
                fp_start = None
            depth -= 1
        i += 1
    res.append(pcb_text[cursor:])
    return "".join(res)


def extract_pcb_geometry(pcb_path: Path, ir: CircuitIR) -> dict[str, Any]:
    """Parse real KiCad `.kicad_pcb` footprints, pads, segments, and vias for browser rendering."""
    width_mm = ir.board.width_mm
    height_mm = ir.board.height_mm
    origin_x = 0.0
    origin_y = 0.0
    components_out: list[dict[str, Any]] = []
    segments_out: list[dict[str, Any]] = []
    vias_out: list[dict[str, Any]] = []

    ir_by_ref = {c.ref: c for c in ir.components}

    if pcb_path.exists():
        tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
        # Net id -> name
        net_names: dict[int, str] = {}
        for node in find_all(tree, "net"):
            if len(node) >= 3:
                try:
                    net_names[int(node[1])] = str(node[2])
                except ValueError:
                    pass

        # Board outline bounds across rect, line, polygon, and curved arc Edge.Cuts
        bounds = detect_pcb_bounds(pcb_path)
        if bounds is not None:
            origin_x, origin_y, max_x, max_y = bounds
            width_mm = max(max_x - origin_x, 1.0)
            height_mm = max(max_y - origin_y, 1.0)

        # Footprints + absolute rotated pad coordinates
        for fp in find_all(tree, "footprint"):
            at = find_first(fp, "at")
            if not at or len(at) < 3:
                continue
            fx, fy = float(at[1]) - origin_x, float(at[2]) - origin_y
            frot = float(at[3]) if len(at) >= 4 else 0.0
            rad = math.radians(-frot)
            cos_r, sin_r = math.cos(rad), math.sin(rad)

            ref = ""
            for prop in find_all(fp, "property"):
                if len(prop) >= 3 and prop[1] == "Reference":
                    ref = str(prop[2])
                    break
            if not ref:
                for ft in find_all(fp, "fp_text"):
                    if len(ft) >= 3 and ft[1] == "reference":
                        ref = str(ft[2])
                        break

            comp_ir = ir_by_ref.get(ref)
            pin_name_by_num = {
                str(p.number): str(p.name)
                for p in (comp_ir.pins if comp_ir else [])
            }
            pads_out: list[dict[str, Any]] = []
            for pad in find_all(fp, "pad"):
                if len(pad) < 4:
                    continue
                pnum = str(pad[1])
                ptype = str(pad[2])
                pshape = str(pad[3])
                pat = find_first(pad, "at")
                psize = find_first(pad, "size")
                if not pat or not psize or len(pat) < 3 or len(psize) < 3:
                    continue
                lx, ly = float(pat[1]), float(pat[2])
                ax = fx + lx * cos_r - ly * sin_r
                ay = fy + lx * sin_r + ly * cos_r
                pw, ph = float(psize[1]), float(psize[2])
                if abs(frot % 180.0 - 90.0) < 1e-3:
                    pw, ph = ph, pw
                pnet_node = find_first(pad, "net")
                pnet = str(pnet_node[2]) if (pnet_node and len(pnet_node) >= 3) else ""
                pdrill = find_first(pad, "drill")
                drill_mm = float(pdrill[1]) if (pdrill and len(pdrill) >= 2 and pdrill[1] != "oval") else None
                players = find_first(pad, "layers")
                layer_str = " ".join(str(x) for x in players[1:]) if players else "F.Cu"
                pads_out.append(
                    {
                        "number": pnum,
                        "pin_name": pin_name_by_num.get(pnum, ""),
                        "type": ptype,
                        "shape": pshape,
                        "x_mm": round(ax, 3),
                        "y_mm": round(ay, 3),
                        "width_mm": round(pw, 3),
                        "height_mm": round(ph, 3),
                        "net": pnet,
                        "drill_mm": drill_mm,
                        "layers": layer_str,
                    }
                )

            components_out.append(
                {
                    "ref": ref,
                    "name": comp_ir.name if comp_ir else ref,
                    "value": comp_ir.value if comp_ir else "",
                    "category": comp_ir.category if comp_ir else "",
                    "footprint": comp_ir.footprint if comp_ir else "",
                    "x_mm": round(fx, 3),
                    "y_mm": round(fy, 3),
                    "rotation_deg": frot,
                    "role_simple": comp_ir.role_simple if comp_ir else "",
                    "lcsc_part": comp_ir.sourcing.lcsc_part if (comp_ir and comp_ir.sourcing) else None,
                    "jlcpcb_basic": comp_ir.sourcing.jlcpcb_basic if (comp_ir and comp_ir.sourcing) else False,
                    "unit_price_usd": comp_ir.sourcing.unit_price_usd if (comp_ir and comp_ir.sourcing) else None,
                    "pads": pads_out,
                }
            )

        # Routed copper segments
        for seg in find_all(tree, "segment"):
            st = find_first(seg, "start")
            en = find_first(seg, "end")
            wd = find_first(seg, "width")
            ly = find_first(seg, "layer")
            nt = find_first(seg, "net")
            if st and en and len(st) >= 3 and len(en) >= 3:
                net_id = int(nt[1]) if (nt and len(nt) >= 2) else 0
                segments_out.append(
                    {
                        "x1": round(float(st[1]) - origin_x, 3),
                        "y1": round(float(st[2]) - origin_y, 3),
                        "x2": round(float(en[1]) - origin_x, 3),
                        "y2": round(float(en[2]) - origin_y, 3),
                        "width_mm": float(wd[1]) if (wd and len(wd) >= 2) else 0.25,
                        "layer": str(ly[1]) if (ly and len(ly) >= 2) else "F.Cu",
                        "net": net_names.get(net_id, ""),
                    }
                )

        # Vias
        for via in find_all(tree, "via"):
            at = find_first(via, "at")
            sz = find_first(via, "size")
            dr = find_first(via, "drill")
            nt = find_first(via, "net")
            if at and len(at) >= 3:
                net_id = int(nt[1]) if (nt and len(nt) >= 2) else 0
                vias_out.append(
                    {
                        "x": round(float(at[1]) - origin_x, 3),
                        "y": round(float(at[2]) - origin_y, 3),
                        "size_mm": float(sz[1]) if (sz and len(sz) >= 2) else 0.6,
                        "drill_mm": float(dr[1]) if (dr and len(dr) >= 2) else 0.3,
                        "net": net_names.get(net_id, ""),
                    }
                )

    return {
        "board_width_mm": round(width_mm, 3),
        "board_height_mm": round(height_mm, 3),
        "layers": ir.board.layers,
        "fab_profile": ir.board.fab_profile,
        "copper_pours": [p.model_dump() for p in ir.board.copper_pours],
        "mounting_holes": [h.model_dump() for h in ir.board.mounting_holes],
        "silkscreen_labels": [s.model_dump() for s in ir.board.silkscreen_labels],
        "components": components_out,
        "segments": segments_out,
        "vias": vias_out,
        "nets": [
            {
                "name": n.name,
                "is_power": n.is_power,
                "voltage_v": n.voltage_v,
                "endpoints": [{"ref": ep.ref, "pin": ep.pin} for ep in n.endpoints],
            }
            for n in ir.nets
        ],
    }


def _find_board_artifacts(board_dir: Path, project_name: str) -> dict[str, Path]:
    """Locate whitelisted downloadable files inside `board_dir`."""
    artifacts: dict[str, Path] = {}
    candidates = {
        "kicad_sch": board_dir / f"{project_name}.kicad_sch",
        "kicad_pcb": board_dir / f"{project_name}.kicad_pcb",
        "ir_json": board_dir / f"{project_name}.circuiter.json",
        "explanation_md": board_dir / "EXPLANATION.md",
        "builder_py": board_dir / "builder_code.py",
        "gerbers_zip": board_dir / "fab" / f"{project_name}_gerbers.zip",
        "bom_csv": board_dir / "fab" / "bom_jlcpcb.csv",
        "cpl_csv": board_dir / "fab" / "cpl_jlcpcb.csv",
    }
    for key, path in candidates.items():
        if path.exists() and path.is_file():
            artifacts[key] = path
    return artifacts


def create_app(
    *,
    workspace_dir: Optional[Path] = None,
    cors_origins: Optional[list[str]] = None,
    db_url: Optional[str] = None,
    require_auth: Optional[bool] = None,
) -> FastAPI:
    """Create and configure the Circuiter FastAPI application."""
    ws_root = (workspace_dir or (Path.home() / ".cache" / "circuiter" / "web_boards")).resolve()
    ws_root.mkdir(parents=True, exist_ok=True)
    trace_file = ws_root / "opt_in_verified_traces.jsonl"
    resolved_db_url = db_url or os.environ.get("DATABASE_URL") or str(ws_root / "circuiter.db")
    auth_required = (
        bool(require_auth)
        if require_auth is not None
        else os.environ.get("CIRCUITER_REQUIRE_AUTH", "").strip().lower() in {"1", "true", "yes"}
    )
    db = DatabaseStore(resolved_db_url)
    jobs = JobManager(db)
    _locks_guard = threading.Lock()
    _board_locks: dict[str, threading.Lock] = {}

    def _active_user_id(user_id: Optional[str] = None) -> str:
        return user_id if user_id is not None else _CURRENT_USER_ID.get()

    def _user_ws_root(user_id: Optional[str] = None) -> Path:
        uid = _active_user_id(user_id)
        if uid == LOCAL_USER_ID:
            return ws_root
        safe_uid = re.sub(r"[^A-Za-z0-9_-]", "", uid)
        if not safe_uid:
            raise HTTPException(status_code=400, detail="Invalid user workspace id.")
        u_root = (ws_root / "users" / safe_uid).resolve()
        if (ws_root / "users").resolve() not in u_root.parents:
            raise HTTPException(status_code=400, detail="Invalid user workspace path.")
        u_root.mkdir(parents=True, exist_ok=True)
        return u_root

    def _board_lock(board_id: str, user_id: Optional[str] = None) -> threading.Lock:
        _validate_board_id(board_id)
        uid = _active_user_id(user_id)
        if not _state_path(board_id, uid).exists():
            raise HTTPException(status_code=404, detail=f"Board '{board_id}' not found.")
        lock_key = f"{uid}:{board_id}"
        with _locks_guard:
            lock = _board_locks.get(lock_key)
            if lock is None:
                lock = threading.Lock()
                _board_locks[lock_key] = lock
            return lock

    def _kicad_available() -> bool:
        return find_kicad_cli() is not None

    def _refresh_fab(ir: CircuitIR, pcb_path: Path, bdir: Path, *, allow_export: bool) -> Any:
        fab_dir = bdir / "fab"
        shutil.rmtree(fab_dir, ignore_errors=True)
        if not allow_export or not _kicad_available():
            fab_dir.mkdir(parents=True, exist_ok=True)
            export_jlcpcb_bom(ir, fab_dir / "bom_jlcpcb.csv")
            synced_ir = _sync_placements_from_pcb(ir, pcb_path) if pcb_path.exists() else ir
            export_jlcpcb_cpl(synced_ir, fab_dir / "cpl_jlcpcb.csv", pcb_path=pcb_path if pcb_path.exists() else None)
            return None
        return export_jlcpcb_fab_package(ir, pcb_path, fab_dir)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            jobs.shutdown()
            db.close()

    app = FastAPI(
        title="Circuiter Studio API",
        version="0.1.0",
        description="AI-native PCB design engine with deterministic KiCad generation, verified JLCPCB parts, and plain-English explanations.",
        lifespan=_lifespan,
    )
    app.state.db = db
    app.state.jobs = jobs
    app.state.require_auth = auth_required

    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Authorization", "X-API-Key"],
            allow_credentials=True,
        )

    _PUBLIC_PREFIXES = (
        "/api/health",
        "/api/readyz",
        "/api/feedback",
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/auth/google",
        "/api/billing/pricing",
        "/api/billing/stripe/webhook",
    )

    # Cache KiCad CLI version once at startup instead of spawning a subprocess on every health probe
    _cached_kicad_version: Optional[str] = None
    try:
        _kexe = _require_kicad_cli()
        _kproc = subprocess.run([_kexe, "--version"], capture_output=True, text=True, timeout=5)
        _cached_kicad_version = _kproc.stdout.strip() or None
    except Exception:
        _cached_kicad_version = None

    class _RequestSizeLimitMiddleware:
        """Pure ASGI payload-size guard covering both Content-Length and chunked/undeclared bodies."""

        def __init__(self, asgi_app: Any) -> None:
            self.app = asgi_app

        async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope.get("type") != "http":
                await self.app(scope, receive, send)
                return
            path = str(scope.get("path") or "")
            if not (path.startswith("/api/") or path == "/mcp"):
                await self.app(scope, receive, send)
                return

            # Allow 1 MiB multipart framing overhead above the 25 MiB ZIP archive limit.
            max_bytes = 26 * 1024 * 1024 if path == "/api/boards/upload-zip" else 2 * 1024 * 1024
            limit_mb = 25 if path == "/api/boards/upload-zip" else 2

            has_content_length = False
            for k, v in scope.get("headers") or ():
                if k.lower() == b"content-length":
                    has_content_length = True
                    try:
                        size = int(v.decode("ascii"))
                    except (ValueError, UnicodeDecodeError):
                        resp = JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})
                        await resp(scope, receive, send)
                        return
                    if size > max_bytes:
                        resp = JSONResponse(
                            status_code=413,
                            content={"detail": f"Request payload too large (limit {limit_mb} MB)."},
                        )
                        await resp(scope, receive, send)
                        return
                    break

            method = str(scope.get("method") or "GET").upper()
            if method in ("POST", "PUT", "PATCH") and not has_content_length:
                # Stream-cap chunked/undeclared bodies before FastAPI buffers them.
                chunks: list[bytes] = []
                received = 0
                while True:
                    message = await receive()
                    mtype = message.get("type")
                    if mtype == "http.disconnect":
                        return
                    if mtype == "http.request":
                        body = message.get("body") or b""
                        received += len(body)
                        if received > max_bytes:
                            resp = JSONResponse(
                                status_code=413,
                                content={"detail": f"Request payload too large (limit {limit_mb} MB)."},
                            )
                            await resp(scope, receive, send)
                            return
                        if body:
                            chunks.append(body)
                        if not message.get("more_body", False):
                            break
                full_body = b"".join(chunks)
                sent_body = False

                async def _replay_receive() -> dict[str, Any]:
                    nonlocal sent_body
                    if not sent_body:
                        sent_body = True
                        return {"type": "http.request", "body": full_body, "more_body": False}
                    return await receive()

                await self.app(scope, _replay_receive, send)
                return

            await self.app(scope, receive, send)

    app.add_middleware(_RequestSizeLimitMiddleware)

    @app.middleware("http")
    async def _security_headers_middleware(request: Request, call_next: Any) -> Response:
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return resp

    @app.middleware("http")
    async def _auth_workspace_middleware(request: Request, call_next: Any) -> Response:
        path = request.url.path
        if path.startswith("/api/") or path == "/mcp":
            is_public = any(path == p or path.startswith(p + "/") for p in _PUBLIC_PREFIXES)
            try:
                user = resolve_request_user(request, db, require_auth=(auth_required and not is_public))
            except HTTPException as exc:
                if is_public:
                    # Stale/revoked cookies must never block sign-in, sign-up, sign-out, or /me
                    user = {
                        "id": LOCAL_USER_ID,
                        "email": "local@circuiter.local",
                        "display_name": "Local Workspace",
                        "created_at": "",
                        "authenticated": False,
                    }
                else:
                    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
            request.state.user = user
            tok = _CURRENT_USER_ID.set(str(user["id"]))
            try:
                return await call_next(request)
            finally:
                _CURRENT_USER_ID.reset(tok)
        return await call_next(request)

    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    def _board_dir(board_id: str, user_id: Optional[str] = None) -> Path:
        _validate_board_id(board_id)
        u_root = _user_ws_root(user_id)
        d = (u_root / board_id).resolve()
        if d.parent != u_root:
            raise HTTPException(status_code=400, detail="Invalid board path.")
        return d

    def _state_path(board_id: str, user_id: Optional[str] = None) -> Path:
        return _board_dir(board_id, user_id) / "state.json"

    def _rehydrate_kicad_files(bdir: Path, state: dict[str, Any]) -> None:
        """Regenerate KiCad project files, routed copper, and fab exports from persisted IR."""
        ir_data = state.get("ir")
        if not isinstance(ir_data, dict):
            return
        ir = CircuitIR.model_validate(ir_data)
        generate_kicad_project(ir, bdir)
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        rs = state.get("route_stats")
        was_routed = isinstance(rs, dict) and (
            int(rs.get("segments_added") or 0) > 0
            or int(rs.get("nets_routed") or 0) > 0
            or int(rs.get("vias_added") or 0) > 0
        )
        routed_cleanly = False
        if was_routed and pcb_path.exists():
            try:
                rr = autoroute_pcb(pcb_path)
                routed_cleanly = len(rr.unrouted_nets) == 0
            except Exception:
                # Never present an unrouted rehydrated PCB as passing the original routed DRC.
                state["route_stats"] = None
                state["drc"] = None
        is_imported_pcb = state.get("provider") == "kicad_upload" and bool(state.get("has_uploaded_pcb", True))
        fallback_marker = bdir / ".rehydrated_fallback"
        if is_imported_pcb:
            fallback_marker.write_text("1", encoding="utf-8")
        else:
            fallback_marker.unlink(missing_ok=True)
        # Never export rectangular-fallback Gerbers for recovered boards that originally had an uploaded .kicad_pcb.
        _refresh_fab(ir, pcb_path, bdir, allow_export=(routed_cleanly and not is_imported_pcb))

    def _load_state(board_id: str, user_id: Optional[str] = None) -> dict[str, Any]:
        uid = _active_user_id(user_id)
        owner = db.get_board_owner(board_id)
        if owner is not None and owner != uid:
            raise HTTPException(status_code=404, detail=f"Board '{board_id}' not found.")
        sp = _state_path(board_id, uid)
        local_state: Optional[dict[str, Any]] = None
        if sp.exists():
            try:
                local_state = json.loads(sp.read_text(encoding="utf-8"))
            except Exception:
                local_state = None
        db_state = db.get_board(board_id, user_id=uid)
        if db_state is not None:
            bdir = _board_dir(board_id, uid)
            ir_data = db_state.get("ir")
            proj_name = ir_data.get("project_name") if isinstance(ir_data, dict) else None
            pcb_exists = bool(proj_name and (bdir / f"{proj_name}.kicad_pcb").exists())
            local_fresh = (
                local_state is not None
                and local_state.get("version") == db_state.get("version")
                and local_state.get("updated_at") == db_state.get("updated_at")
                and pcb_exists
            )
            if local_fresh:
                return local_state  # type: ignore[return-value]
            # DB is authoritative when local files are missing or stale (e.g. replica edit or restart).
            # Only rebuild KiCad files when the PCB is missing or the live revision/IR changed;
            # if only route_stats changed on an imported PCB that exists locally, re-route in place
            # without publishing Gerbers or carrying over another replica's DRC report.
            ir_or_ver_stale = (
                not pcb_exists
                or local_state is None
                or local_state.get("version") != db_state.get("version")
                or local_state.get("ir") != db_state.get("ir")
            )
            route_stale = local_state is not None and local_state.get("route_stats") != db_state.get("route_stats")
            is_imported_pcb = db_state.get("provider") == "kicad_upload" and bool(
                db_state.get("has_uploaded_pcb", True)
            )
            try:
                bdir.mkdir(parents=True, exist_ok=True)
                if ir_or_ver_stale or (route_stale and not is_imported_pcb):
                    _rehydrate_kicad_files(bdir, db_state)
                elif route_stale and pcb_exists and isinstance(ir_data, dict) and proj_name:
                    ir_obj = CircuitIR.model_validate(ir_data)
                    pcb_path = bdir / f"{proj_name}.kicad_pcb"
                    autoroute_pcb(pcb_path)
                    db_state["drc"] = _serialize_verif(run_drc(pcb_path)) if _kicad_available() else None
                    _refresh_fab(ir_obj, pcb_path, bdir, allow_export=False)
                sp.write_text(json.dumps(db_state, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass
            return db_state
        if local_state is not None:
            return local_state
        raise HTTPException(status_code=404, detail=f"Board '{board_id}' not found.")

    def _save_state(board_id: str, state: dict[str, Any], user_id: Optional[str] = None) -> None:
        uid = _active_user_id(user_id)
        sp = _state_path(board_id, uid)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        db.upsert_board(board_id, uid, state)

    def _save_snapshot(board_id: str, state: dict[str, Any], label: str) -> None:
        bdir = _board_dir(board_id)
        ver = int(state.get("version", 1))
        ir_data = state["ir"]
        proj_name = ir_data.get("project_name", "board")
        vdir = bdir / "versions" / f"v{ver}"
        vdir.mkdir(parents=True, exist_ok=True)
        for fname in (
            f"{proj_name}.kicad_pro",
            f"{proj_name}.kicad_sch",
            f"{proj_name}.kicad_pcb",
            f"{proj_name}.circuiter.json",
            "EXPLANATION.md",
            "builder_code.py",
        ):
            src = bdir / fname
            if src.exists():
                (vdir / fname).write_bytes(src.read_bytes())
        snap_state = {k: v for k, v in state.items() if k not in {"versions", "pending_edit"}}
        (vdir / "state.json").write_text(json.dumps(snap_state, indent=2) + "\n", encoding="utf-8")
        versions = [v for v in list(state.get("versions", [])) if v.get("version") != ver]
        versions.append(
            {
                "version": ver,
                "label": label,
                "timestamp": state.get("updated_at") or _dt.datetime.now(tz=_dt.timezone.utc).isoformat(),
                "component_count": len(ir_data.get("components", [])),
                "net_count": len(ir_data.get("nets", [])),
                "erc_errors": (state.get("erc") or {}).get("error_count"),
                "drc_errors": (state.get("drc") or {}).get("error_count"),
            }
        )
        versions.sort(key=lambda x: int(x.get("version", 0)))
        state["versions"] = versions

    def _build_board_payload(board_id: str, state: dict[str, Any]) -> dict[str, Any]:
        bdir = _board_dir(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        artifacts = _find_board_artifacts(bdir, ir.project_name)
        is_fallback_pcb = (bdir / ".rehydrated_fallback").exists() and state.get("provider") == "kicad_upload"
        return {
            "board_id": board_id,
            "created_at": state.get("created_at"),
            "updated_at": state.get("updated_at"),
            "version": state.get("version", 1),
            "provider": state.get("provider", "demo"),
            "ir": state["ir"],
            "pcb_geometry": extract_pcb_geometry(pcb_path, ir),
            "erc": state.get("erc"),
            "drc": None if is_fallback_pcb else state.get("drc"),
            "datasheet_report": state.get("datasheet_report"),
            "route_stats": state.get("route_stats"),
            "diff": state.get("diff"),
            "pending_edit": state.get("pending_edit"),
            "versions": state.get("versions", []),
            "explanation_md": state.get("explanation_md", ""),
            "builder_code": state.get("builder_code", ""),
            "history": state.get("history", []),
            "downloads": {
                k: f"/api/boards/{board_id}/download/{k}" for k in sorted(artifacts)
            },
        }

    @app.get("/", response_class=HTMLResponse)
    def landing() -> HTMLResponse:
        page = _STATIC_DIR / "landing.html"
        if page.exists():
            return HTMLResponse(page.read_text(encoding="utf-8"))
        idx = _STATIC_DIR / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>Circuiter Studio API</h1><p>Frontend static files missing.</p>")
        return HTMLResponse(idx.read_text(encoding="utf-8"))

    @app.get("/studio", response_class=HTMLResponse)
    def studio_index() -> HTMLResponse:
        idx = _STATIC_DIR / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>Circuiter Studio API</h1><p>Frontend static files missing.</p>")
        return HTMLResponse(idx.read_text(encoding="utf-8"))

    @app.get("/pricing", response_class=HTMLResponse)
    def pricing_page() -> HTMLResponse:
        page = _STATIC_DIR / "pricing.html"
        if not page.exists():
            return HTMLResponse("<h1>Circuiter Pricing</h1><p>Pricing page missing.</p>")
        return HTMLResponse(page.read_text(encoding="utf-8"))

    @app.get("/contact", response_class=HTMLResponse)
    @app.get("/feedback", response_class=HTMLResponse)
    def contact_page() -> HTMLResponse:
        page = _STATIC_DIR / "contact.html"
        if not page.exists():
            return HTMLResponse("<h1>Contact Circuiter</h1><p>Contact page missing.</p>")
        return HTMLResponse(page.read_text(encoding="utf-8"))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        db_ok = db.ping()
        return {
            "status": "ok" if db_ok else "degraded",
            "db_ok": db_ok,
            "db_backend": db.backend,
            "kicad_version": _cached_kicad_version,
            "jobs": jobs.stats(),
        }

    @app.get("/api/readyz")
    def readyz() -> Response:
        db_ok = db.ping()
        payload = {
            "ready": db_ok,
            "db_backend": db.backend,
            "kicad_version": _cached_kicad_version,
            "jobs": jobs.stats(),
        }
        return JSONResponse(status_code=200 if db_ok else 503, content=payload)

    @app.get("/api/boards")
    def list_boards() -> dict[str, Any]:
        uid = _active_user_id()
        by_id: dict[str, dict[str, Any]] = {}
        for row in db.list_boards(uid):
            by_id[str(row["board_id"])] = row
        u_root = _user_ws_root(uid)
        for child in sorted(u_root.iterdir(), reverse=True):
            sp = child / "state.json"
            if child.is_dir() and _BOARD_ID_RE.fullmatch(child.name) and sp.exists():
                try:
                    st = json.loads(sp.read_text(encoding="utf-8"))
                    disk_updated = str(st.get("updated_at") or "")
                    existing = by_id.get(child.name)
                    if existing is None or disk_updated > str(existing.get("updated_at") or ""):
                        ir_data = st.get("ir", {})
                        by_id[child.name] = {
                            "board_id": child.name,
                            "project_name": ir_data.get("project_name", ""),
                            "summary_simple": ir_data.get("summary_simple", ""),
                            "component_count": len(ir_data.get("components", [])),
                            "version": st.get("version", 1),
                            "updated_at": disk_updated,
                        }
                        if existing is not None:
                            db.upsert_board(child.name, uid, st)
                except Exception:
                    continue
        items = sorted(by_id.values(), key=lambda x: x.get("updated_at") or "", reverse=True)
        return {"boards": items[:25]}

    # ---- Day 11: Accounts, Sessions, and API Keys ----

    _rl_lock = threading.Lock()
    _rl_hits: dict[str, list[float]] = {}

    def _client_ip(request: Request) -> str:
        # Only trust proxy forwarding headers when explicitly opted in behind a sanitizing reverse proxy.
        trust_proxy = os.environ.get("CIRCUITER_TRUST_PROXY", "0").strip().lower() in ("1", "true", "yes")
        if trust_proxy:
            xff = (request.headers.get("x-forwarded-for") or "").strip()
            if xff:
                first = xff.split(",")[0].strip()
                if first:
                    return first
            xri = (request.headers.get("x-real-ip") or "").strip()
            if xri:
                return xri
        return (request.client.host if request.client else "unknown") or "unknown"

    def _enforce_rate_limit(
        bucket: str,
        key: str,
        *,
        limit: int,
        window_s: float,
        detail: str = "Too many requests. Please try again shortly.",
    ) -> None:
        full_key = f"{bucket}:{key}"
        with _rl_lock:
            now = time.monotonic()
            cutoff = now - window_s
            if len(_rl_hits) > 2048:
                stale = [k for k, ts in _rl_hits.items() if not ts or max(ts) < cutoff]
                for k in stale:
                    del _rl_hits[k]
            hits = [t for t in _rl_hits.get(full_key, []) if t >= cutoff]
            if len(hits) >= limit:
                _rl_hits[full_key] = hits
                raise HTTPException(status_code=429, detail=detail, headers={"Retry-After": str(max(1, int(window_s)))})
            hits.append(now)
            _rl_hits[full_key] = hits

    def _enforce_auth_rate_limit(request: Request, *, limit: int = 30, window_s: float = 60.0) -> None:
        _enforce_rate_limit(
            "auth",
            _client_ip(request),
            limit=limit,
            window_s=window_s,
            detail="Too many authentication attempts. Try again shortly.",
        )

    def _is_https_request(request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        fwd = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        return fwd == "https"

    def _require_authenticated_user(request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None)
        if not user or not user.get("authenticated"):
            raise HTTPException(status_code=401, detail="Sign in to manage account settings or API keys.")
        return user

    def _billing_summary_for_user(uid: str) -> dict[str, Any]:
        if uid == LOCAL_USER_ID:
            return {
                "authenticated": False,
                "credit_balance_cents": 0,
                "credit_balance_usd": 0.0,
                "trial_builds_used": 0,
                "trial_builds_limit": FREE_TRIAL_BUILDS,
                "trial_builds_remaining": FREE_TRIAL_BUILDS,
                "trial_advisor_used": 0,
                "trial_advisor_limit": FREE_TRIAL_ADVISOR_PROMPTS,
                "trial_advisor_remaining": FREE_TRIAL_ADVISOR_PROMPTS,
                "total_tokens_used": 0,
                "total_spent_cents": 0,
                "total_spent_usd": 0.0,
            }
        st = db.get_user_billing_state(uid)
        builds_used = int(st["trial_builds_used"])
        adv_used = int(st["trial_advisor_used"])
        bal = int(st["credit_balance_cents"])
        spent = int(st["total_spent_cents"])
        return {
            "authenticated": True,
            "credit_balance_cents": bal,
            "credit_balance_usd": round(bal / 100.0, 2),
            "trial_builds_used": builds_used,
            "trial_builds_limit": FREE_TRIAL_BUILDS,
            "trial_builds_remaining": max(0, FREE_TRIAL_BUILDS - builds_used),
            "trial_advisor_used": adv_used,
            "trial_advisor_limit": FREE_TRIAL_ADVISOR_PROMPTS,
            "trial_advisor_remaining": max(0, FREE_TRIAL_ADVISOR_PROMPTS - adv_used),
            "total_tokens_used": int(st["total_tokens_used"]),
            "total_spent_cents": spent,
            "total_spent_usd": round(spent / 100.0, 2),
        }

    _billing_lock = threading.RLock()
    _inflight_trial_builds: dict[str, int] = {}
    _inflight_trial_advisor: dict[str, int] = {}
    _inflight_paid_cents: dict[str, int] = {}

    def _reserve_billing_quota(uid: str, kind: str) -> dict[str, Any]:
        if uid == LOCAL_USER_ID:
            return {"allowed": True, "use_free_trial": True, "reserved": False, "kind": kind, "min_cents": 0}
        with _billing_lock:
            st = db.get_user_billing_state(uid)
            if not st.get("exists"):
                return {"allowed": True, "use_free_trial": True, "reserved": False, "kind": kind, "min_cents": 0}
            eff = {
                **st,
                "trial_builds_used": int(st["trial_builds_used"]) + _inflight_trial_builds.get(uid, 0),
                "trial_advisor_used": int(st["trial_advisor_used"]) + _inflight_trial_advisor.get(uid, 0),
                "credit_balance_cents": max(0, int(st["credit_balance_cents"]) - _inflight_paid_cents.get(uid, 0)),
            }
            q = evaluate_quota(eff, kind=kind)  # type: ignore[arg-type]
            if not q["allowed"]:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "message": q["reason"],
                        "pricing_url": "/pricing",
                        "kind": kind,
                        "trial_builds_remaining": q["trial_builds_remaining"],
                        "trial_advisor_remaining": q["trial_advisor_remaining"],
                        "credit_balance_cents": q["credit_balance_cents"],
                    },
                )
            use_trial = bool(q.get("use_free_trial"))
            min_cents = int(q.get("required_min_cents") or 0)
            if use_trial:
                if kind == "advisor":
                    _inflight_trial_advisor[uid] = _inflight_trial_advisor.get(uid, 0) + 1
                else:
                    _inflight_trial_builds[uid] = _inflight_trial_builds.get(uid, 0) + 1
            else:
                _inflight_paid_cents[uid] = _inflight_paid_cents.get(uid, 0) + min_cents
            return {**q, "reserved": True, "kind": kind, "min_cents": min_cents}

    def _release_billing_quota(uid: str, reservation: Optional[dict[str, Any]]) -> None:
        if not reservation or not reservation.get("reserved") or uid == LOCAL_USER_ID:
            return
        with _billing_lock:
            if not reservation.get("reserved"):
                return
            reservation["reserved"] = False
            kind = str(reservation.get("kind") or "design")
            if reservation.get("use_free_trial"):
                if kind == "advisor":
                    cur = _inflight_trial_advisor.get(uid, 0) - 1
                    if cur <= 0:
                        _inflight_trial_advisor.pop(uid, None)
                    else:
                        _inflight_trial_advisor[uid] = cur
                else:
                    cur = _inflight_trial_builds.get(uid, 0) - 1
                    if cur <= 0:
                        _inflight_trial_builds.pop(uid, None)
                    else:
                        _inflight_trial_builds[uid] = cur
            else:
                min_cents = int(reservation.get("min_cents") or 0)
                cur = _inflight_paid_cents.get(uid, 0) - min_cents
                if cur <= 0:
                    _inflight_paid_cents.pop(uid, None)
                else:
                    _inflight_paid_cents[uid] = cur

    def _record_billing_usage(
        uid: str,
        *,
        kind: str,
        board_id: Optional[str],
        prompt_preview: str,
        input_tokens: int,
        output_tokens: int,
        provider: str,
        model: str,
        attempts: int = 1,
        component_count: int = 0,
        layers: int = 2,
        reservation: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        rated = calculate_token_cost_cents(
            input_tokens,
            output_tokens,
            kind=kind,
            attempts=attempts,
            component_count=component_count,
            layers=layers,
        )
        if uid == LOCAL_USER_ID:
            return {
                **rated,
                "used_free_trial": True,
                "charged_cents": 0,
                "charged_usd": 0.0,
                "summary": _billing_summary_for_user(uid),
            }
        with _billing_lock:
            if reservation is not None and reservation.get("reserved") and reservation.get("use_free_trial"):
                use_trial = True
            else:
                st = db.get_user_billing_state(uid)
                eff = {
                    **st,
                    "trial_builds_used": int(st["trial_builds_used"]) + _inflight_trial_builds.get(uid, 0),
                    "trial_advisor_used": int(st["trial_advisor_used"]) + _inflight_trial_advisor.get(uid, 0),
                }
                q = evaluate_quota(eff, kind=kind)  # type: ignore[arg-type]
                use_trial = bool(q.get("use_free_trial"))
            rec = db.record_usage_charge(
                uid,
                kind=kind,
                board_id=board_id,
                prompt_preview=prompt_preview,
                input_tokens=rated["input_tokens"],
                output_tokens=rated["output_tokens"],
                total_tokens=rated["total_tokens"],
                complexity_tier=rated["complexity_tier"],
                cost_cents=rated["cost_cents"],
                used_free_trial=use_trial,
                provider=provider,
                model=model,
            )
            _release_billing_quota(uid, reservation)
        return {
            **rated,
            "used_free_trial": use_trial,
            "charged_cents": rec["cost_cents"],
            "charged_usd": round(rec["cost_cents"] / 100.0, 2),
            "summary": _billing_summary_for_user(uid),
        }

    @app.post("/api/auth/register")
    def auth_register(req: RegisterRequest, request: Request, response: Response) -> dict[str, Any]:
        _enforce_auth_rate_limit(request)
        try:
            user = db.create_user(req.email, req.password, display_name=req.display_name)
        except ValueError as exc:
            msg = str(exc)
            code = 409 if "already exists" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg) from exc
        token, expires_at = db.create_session(user["id"])
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )
        return {"user": {**user, "authenticated": True}, "token": token, "expires_at": expires_at}

    @app.post("/api/auth/login")
    def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        _enforce_auth_rate_limit(request)
        user = db.authenticate_user(req.email, req.password)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        token, expires_at = db.create_session(user["id"])
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )
        return {"user": {**user, "authenticated": True}, "token": token, "expires_at": expires_at}

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        token, _ = extract_auth_token(request)
        if token:
            db.revoke_session(token)
        response.delete_cookie(key=SESSION_COOKIE_NAME)
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None) or {
            "id": LOCAL_USER_ID,
            "email": "local@circuiter.local",
            "display_name": "Local Workspace",
            "auth_provider": "local",
            "is_admin": not auth_required,
            "self_improve_opt_in": True,
            "authenticated": False,
        }
        gcfg = get_google_oauth_config(request)
        uid = str(user.get("id") or LOCAL_USER_ID)
        return {
            "user": user,
            "require_auth": auth_required,
            "google_oauth_enabled": bool(gcfg["enabled"]),
            "db_backend": db.backend,
            "billing": _billing_summary_for_user(uid),
        }

    @app.patch("/api/auth/preferences")
    def auth_update_preferences(req: PreferencesUpdateRequest, request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None)
        if user and user.get("authenticated"):
            db.set_self_improve_opt_in(user["id"], req.self_improve_opt_in)
            updated = db.get_user(user["id"])
            return {"user": {**(updated or user), "authenticated": True}}
        return {"user": {**(user or {"id": LOCAL_USER_ID}), "self_improve_opt_in": req.self_improve_opt_in}}

    @app.get("/api/auth/google/start")
    def auth_google_start(request: Request) -> Response:
        _enforce_auth_rate_limit(request)
        gcfg = get_google_oauth_config(request)
        if not gcfg["enabled"]:
            raise HTTPException(
                status_code=503,
                detail="Google Sign-In is not configured on this server (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET).",
            )
        state = secrets.token_urlsafe(24)
        url = build_google_auth_url(
            client_id=gcfg["client_id"],
            redirect_uri=gcfg["redirect_uri"],
            state=state,
        )
        resp = RedirectResponse(url=url, status_code=302)
        resp.set_cookie(
            key=GOOGLE_OAUTH_STATE_COOKIE,
            value=state,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=600,
        )
        return resp

    @app.get("/api/auth/google/callback")
    def auth_google_callback(
        request: Request,
        code: Optional[str] = Query(default=None),
        state: Optional[str] = Query(default=None),
        error: Optional[str] = Query(default=None),
    ) -> Response:
        _enforce_auth_rate_limit(request)
        if error:
            return RedirectResponse(url="/studio?auth_error=google_denied", status_code=302)
        expected_state = request.cookies.get(GOOGLE_OAUTH_STATE_COOKIE) or ""
        if not code or not state or not expected_state or not secrets.compare_digest(state, expected_state):
            raise HTTPException(status_code=400, detail="Invalid or expired Google OAuth state.")
        gcfg = get_google_oauth_config(request)
        if not gcfg["enabled"]:
            raise HTTPException(status_code=503, detail="Google Sign-In is not configured.")
        profile = exchange_google_code(
            code=code,
            client_id=gcfg["client_id"],
            client_secret=gcfg["client_secret"],
            redirect_uri=gcfg["redirect_uri"],
        )
        user = db.upsert_google_user(
            google_sub=profile["google_sub"],
            email=profile["email"],
            display_name=profile["display_name"],
            avatar_url=profile["avatar_url"],
        )
        token, _expires_at = db.create_session(user["id"])
        resp = RedirectResponse(url="/studio", status_code=302)
        resp.delete_cookie(key=GOOGLE_OAUTH_STATE_COOKIE)
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )
        return resp

    def _require_admin_user(request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None)
        if not user or not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Owner/admin access required to view analytics.")
        return user

    def _user_memory_context(uid: str) -> str:
        return format_memory_context(db.list_user_memories(uid))

    def _user_self_improve_opt_in(uid: str) -> bool:
        if uid == LOCAL_USER_ID:
            return False
        u = db.get_user(uid)
        return bool(u.get("self_improve_opt_in", False)) if u else False

    def _learn_from_prompt(
        uid: str,
        prompt: str,
        *,
        kind: str,
        provider: str,
        model: str = "",
        thread_id: Optional[str] = None,
        board_id: Optional[str] = None,
        ir: Optional[dict[str, Any]] = None,
        before_ir: Optional[dict[str, Any]] = None,
        code: str = "",
        explanation_md: str = "",
        attempts_used: int = 1,
        succeeded: bool = True,
        erc_errors: int = 0,
        drc_errors: int = 0,
        erc_checked: bool = False,
        drc_checked: bool = False,
        datasheet_errors: int = 0,
        datasheet_warnings: int = 0,
    ) -> dict[str, Any]:
        """Auto-extract user hardware preferences, log analytics telemetry, and record verified self-improvement."""
        learned_memories: list[dict[str, Any]] = []
        for cat, key, val, conf in extract_hardware_preferences(prompt, ir):
            try:
                learned_memories.append(
                    db.upsert_user_memory(uid, category=cat, key=key, value=val, source="auto", confidence=conf)
                )
            except Exception:
                pass

        tags = extract_prompt_tags(prompt, ir)
        db.log_prompt_event(
            user_id=uid,
            thread_id=thread_id,
            board_id=board_id,
            kind=kind,
            prompt=prompt,
            provider=provider,
            model=model,
            succeeded=succeeded,
            erc_errors=erc_errors,
            drc_errors=drc_errors,
            component_count=len((ir or {}).get("components", [])),
            tags=tags,
        )

        self_improved = {"recorded": False, "reason": "not_a_build"}
        if kind in {"design", "edit"} and succeeded and ir is not None and code:
            self_improved = record_verified_self_improvement(
                ws_root,
                user_id=uid,
                prompt=prompt,
                code=code,
                ir=ir,
                mode=kind,
                provider=provider,
                model=model,
                before_ir=before_ir,
                explanation_md=explanation_md,
                attempts_used=attempts_used,
                erc_errors=erc_errors,
                drc_errors=drc_errors,
                erc_checked=erc_checked,
                drc_checked=drc_checked,
                datasheet_errors=datasheet_errors,
                datasheet_warnings=datasheet_warnings,
                opt_in=_user_self_improve_opt_in(uid),
            )
        return {"learned_memories": learned_memories, "self_improved": self_improved, "tags": tags}

    # ---- Saved Chats, User Hardware Memory & Owner Analytics ----

    @app.get("/api/chats")
    def list_chats() -> dict[str, Any]:
        uid = _active_user_id()
        return {"chats": db.list_chat_threads(uid)}

    @app.post("/api/chats")
    def create_chat(req: ChatThreadCreateRequest) -> dict[str, Any]:
        uid = _active_user_id()
        return db.create_chat_thread(uid, title=req.title, mode=req.mode, board_id=req.board_id)

    @app.get("/api/chats/{thread_id}")
    def get_chat(thread_id: str) -> dict[str, Any]:
        uid = _active_user_id()
        thread = db.get_chat_thread(uid, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Chat thread not found.")
        return thread

    @app.patch("/api/chats/{thread_id}")
    def update_chat(thread_id: str, req: ChatThreadUpdateRequest) -> dict[str, Any]:
        uid = _active_user_id()
        thread = db.update_chat_thread(uid, thread_id, title=req.title, board_id=req.board_id, mode=req.mode)
        if thread is None:
            raise HTTPException(status_code=404, detail="Chat thread not found.")
        return thread

    @app.delete("/api/chats/{thread_id}")
    def delete_chat(thread_id: str) -> dict[str, Any]:
        uid = _active_user_id()
        if not db.delete_chat_thread(uid, thread_id):
            raise HTTPException(status_code=404, detail="Chat thread not found.")
        return {"ok": True, "thread_id": thread_id}

    @app.get("/api/memory")
    def list_memory() -> dict[str, Any]:
        uid = _active_user_id()
        return {
            "memories": db.list_user_memories(uid),
            "self_improve_opt_in": _user_self_improve_opt_in(uid),
        }

    @app.post("/api/memory")
    def upsert_memory(req: MemoryUpsertRequest) -> dict[str, Any]:
        uid = _active_user_id()
        try:
            mem = db.upsert_user_memory(
                uid,
                category=req.category,
                key=req.key,
                value=req.value,
                source="manual",
                confidence=1.0,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"memory": mem}

    @app.delete("/api/memory/{memory_id}")
    def delete_memory(memory_id: str) -> dict[str, Any]:
        uid = _active_user_id()
        if not db.delete_user_memory(uid, memory_id):
            raise HTTPException(status_code=404, detail="Memory item not found.")
        return {"ok": True, "id": memory_id}

    @app.delete("/api/memory")
    def clear_memory() -> dict[str, Any]:
        uid = _active_user_id()
        removed = db.clear_user_memories(uid)
        return {"ok": True, "removed": removed}

    @app.get("/api/admin/analytics")
    def admin_analytics(request: Request, limit: int = Query(default=40, ge=1, le=200)) -> dict[str, Any]:
        _require_admin_user(request)
        data = db.get_admin_analytics(recent_limit=limit)
        data["self_improve"] = get_self_improve_stats(ws_root)
        return data

    @app.post("/api/admin/self-improve/export-sft")
    def admin_export_self_improve_sft(request: Request) -> dict[str, Any]:
        _require_admin_user(request)
        return export_self_improve_sft(ws_root)

    # ---- Feedback / Contact Us & Admin Data Export ----

    @app.get("/api/feedback/config")
    def feedback_public_config() -> dict[str, Any]:
        cfg = email_delivery_config()
        return {"email_delivery_enabled": bool(cfg["configured"])}

    @app.post("/api/feedback", status_code=201)
    def submit_feedback(request: Request, req: FeedbackRequest) -> dict[str, Any]:
        # Silent drop for bot submissions filling the hidden honeypot field
        if req.website.strip():
            return {"ok": True, "id": "fb_received", "email_sent": False}

        _enforce_rate_limit(
            "feedback",
            _client_ip(request),
            limit=5,
            window_s=600.0,
            detail="You have sent several messages recently. Please wait a few minutes before sending another.",
        )

        user = getattr(request.state, "user", None)
        uid = str(user["id"]) if isinstance(user, dict) and user.get("authenticated") else None
        sender_name = req.name.strip() or (str(user.get("display_name") or "") if isinstance(user, dict) and user.get("authenticated") else "")
        sender_email = req.email.strip() or (str(user.get("email") or "") if isinstance(user, dict) and user.get("authenticated") else "")

        rec = db.create_feedback_message(
            message=req.message,
            name=sender_name,
            email=sender_email,
            category=req.category,
            user_id=uid,
            page_url=req.page_url,
        )
        sent, err = send_feedback_email(
            feedback_id=str(rec["id"]),
            name=sender_name,
            sender_email=sender_email,
            category=str(rec["category"]),
            message=str(rec["message"]),
            user_id=uid,
            page_url=str(rec["page_url"]),
        )
        db.update_feedback_delivery(str(rec["id"]), email_sent=sent, email_error=err)
        return {
            "ok": True,
            "id": rec["id"],
            "email_sent": sent,
            "message": "Thank you for reaching out! Your message has been received.",
        }

    @app.get("/api/admin/feedback")
    def admin_list_feedback(
        request: Request,
        status: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        _require_admin_user(request)
        return {
            "messages": db.list_feedback_messages(status=status, limit=limit),
            "email_config": email_delivery_config(),
        }

    @app.patch("/api/admin/feedback/{feedback_id}")
    def admin_update_feedback(request: Request, feedback_id: str, req: FeedbackStatusRequest) -> dict[str, Any]:
        _require_admin_user(request)
        updated = db.update_feedback_status(feedback_id, req.status)
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback message not found.")
        return {"message": updated}

    @app.get("/api/admin/export/{table}")
    def admin_export_table(
        request: Request,
        table: str,
        fmt: str = Query(default="csv", pattern="^(csv|json)$"),
        limit: int = Query(default=5000, ge=1, le=10000),
    ) -> Response:
        _require_admin_user(request)
        if table not in ("users", "feedback", "boards", "prompts", "payments"):
            raise HTTPException(status_code=400, detail="Unsupported table. Choose users, feedback, boards, prompts, or payments.")
        rows = db.export_table_rows(table, limit=limit)
        if fmt == "json":
            return JSONResponse(
                content={"table": table, "count": len(rows), "rows": rows},
                headers={"Content-Disposition": f'attachment; filename="circuiter-{table}.json"'},
            )
        buf = io.StringIO()
        if rows:
            fieldnames = list(rows[0].keys())
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                safe_row = {}
                for k, v in r.items():
                    s = "" if v is None else str(v)
                    # Neutralize spreadsheet formula injection
                    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
                        s = "'" + s
                    safe_row[k] = s
                writer.writerow(safe_row)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="circuiter-{table}.csv"'},
        )

    # ---- Billing, Token Usage Metering, Stripe Checkout & Zelle Top-Ups ----

    @app.get("/api/billing/pricing")
    def billing_pricing() -> dict[str, Any]:
        return public_pricing_info()

    @app.get("/api/billing/status")
    def billing_status(request: Request, limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        uid = _active_user_id()
        summary = _billing_summary_for_user(uid)
        usage = db.list_usage_ledger(uid, limit=limit) if uid != LOCAL_USER_ID else []
        payments = db.list_user_payments(uid, limit=20) if uid != LOCAL_USER_ID else []
        return {
            "billing": summary,
            "pricing": public_pricing_info(),
            "usage": usage,
            "payments": payments,
        }

    @app.post("/api/billing/stripe/checkout")
    def billing_stripe_checkout(req: StripeCheckoutRequest, request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        base = str(request.base_url).rstrip("/")
        pack_name = req.pack_name or f"Circuiter Credits (${req.amount_cents / 100:.2f})"
        try:
            session = create_stripe_checkout_session(
                user_id=str(user["id"]),
                user_email=str(user["email"]),
                amount_cents=req.amount_cents,
                success_url=f"{base}/pricing?checkout=success",
                cancel_url=f"{base}/pricing?checkout=cancelled",
                pack_name=pack_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        ref_code = f"STRP-{secrets.token_hex(3).upper()}"
        db.create_payment_request(
            str(user["id"]),
            method="stripe",
            amount_cents=req.amount_cents,
            reference_code=ref_code,
            external_ref=session["session_id"],
            status="pending",
        )
        return session

    @app.post("/api/billing/stripe/webhook")
    async def billing_stripe_webhook(request: Request) -> dict[str, Any]:
        webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
        if not webhook_secret:
            raise HTTPException(status_code=503, detail="Stripe webhook secret not configured.")
        payload = await request.body()
        sig = request.headers.get("stripe-signature", "")
        if not verify_stripe_webhook_signature(payload, sig, webhook_secret):
            raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature.")
        try:
            event = json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Malformed webhook JSON.") from exc
        etype = str(event.get("type") or "")
        if etype in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
            obj = (event.get("data") or {}).get("object") or {}
            session_id = str(obj.get("id") or "")
            payment_status = str(obj.get("payment_status") or "")
            meta = obj.get("metadata") or {}
            uid = str(meta.get("user_id") or obj.get("client_reference_id") or "")
            amount_cents = int(obj.get("amount_total") or meta.get("amount_cents") or 0)
            is_settled = etype == "checkout.session.async_payment_succeeded" or payment_status == "paid"
            if is_settled and uid and session_id and amount_cents > 0:
                rec, credited = db.credit_stripe_payment(
                    uid,
                    amount_cents=amount_cents,
                    external_ref=session_id,
                )
                return {"ok": True, "credited": credited, "payment_id": rec["id"]}
        return {"ok": True, "credited": False}

    @app.post("/api/billing/zelle/create")
    def billing_zelle_create(req: ZelleCreateRequest, request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        ref_code = generate_zelle_reference_code()
        rec = db.create_payment_request(
            str(user["id"]),
            method="zelle",
            amount_cents=req.amount_cents,
            reference_code=ref_code,
            status="pending",
        )
        return {
            "payment": rec,
            "zelle": zelle_config(),
        }

    @app.post("/api/billing/zelle/{payment_id}/submit")
    def billing_zelle_submit(payment_id: str, req: ZelleSubmitRequest, request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        rec = db.submit_zelle_payment(
            str(user["id"]),
            payment_id,
            sender_name=req.sender_name,
            confirmation_note=req.confirmation_note,
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="Zelle payment request not found.")
        return {"payment": rec}

    @app.get("/api/admin/billing/payments")
    def admin_list_payments(
        request: Request,
        status: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> dict[str, Any]:
        _require_admin_user(request)
        return {"payments": db.list_all_payments(status=status, limit=limit)}

    @app.post("/api/admin/billing/payments/{payment_id}/approve")
    def admin_approve_payment(payment_id: str, request: Request) -> dict[str, Any]:
        admin = _require_admin_user(request)
        try:
            rec = db.approve_payment_request(payment_id, reviewed_by=str(admin.get("email") or admin.get("id")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Payment request not found.")
        return {"payment": rec, "user_billing": _billing_summary_for_user(str(rec["user_id"]))}

    @app.post("/api/admin/billing/payments/{payment_id}/reject")
    def admin_reject_payment(payment_id: str, req: AdminRejectPaymentRequest, request: Request) -> dict[str, Any]:
        admin = _require_admin_user(request)
        try:
            rec = db.reject_payment_request(
                payment_id,
                reviewed_by=str(admin.get("email") or admin.get("id")),
                reason=req.reason,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Payment request not found.")
        return {"payment": rec}

    @app.get("/api/auth/api-keys")
    def auth_list_api_keys(request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        return {"api_keys": db.list_api_keys(user["id"])}

    @app.post("/api/auth/api-keys")
    def auth_create_api_key(req: ApiKeyCreateRequest, request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        return db.create_api_key(user["id"], name=req.name)

    @app.delete("/api/auth/api-keys/{key_id}")
    def auth_revoke_api_key(key_id: str, request: Request) -> dict[str, Any]:
        user = _require_authenticated_user(request)
        if not db.revoke_api_key(user["id"], key_id):
            raise HTTPException(status_code=404, detail="API key not found or already revoked.")
        return {"ok": True, "key_id": key_id}

    @app.get("/api/boards/{board_id}")
    def get_board(board_id: str) -> dict[str, Any]:
        state = _load_state(board_id)
        return _build_board_payload(board_id, state)

    @app.post("/api/design")
    def design_board(req: DesignRequest) -> dict[str, Any]:
        uid = _active_user_id()
        reservation = _reserve_billing_quota(uid, "design")
        try:
            return _run_design_board(uid, req, reservation=reservation)
        finally:
            _release_billing_quota(uid, reservation)

    def _run_design_board(
        uid: str,
        req: DesignRequest,
        *,
        reservation: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        board_id = uuid.uuid4().hex[:12]
        bdir = _board_dir(board_id)
        bdir.mkdir(parents=True, exist_ok=True)
        has_kicad = _kicad_available()
        logger = TraceLogger(trace_file, opt_in=req.opt_in_traces)
        agent = CircuitAgent(
            provider_name=req.provider,
            model=req.model,
            run_kicad_checks=has_kicad,
            trace_logger=logger,
        )
        res = agent.design(
            req.prompt,
            bdir,
            max_attempts=3,
            user_memory_context=_user_memory_context(uid),
            extra_rag_traces=get_user_rag_trace_paths(ws_root, uid),
        )
        if not res.succeeded or res.ir is None or res.pcb_path is None:
            _learn_from_prompt(
                uid,
                req.prompt,
                kind="design",
                provider=req.provider,
                model=req.model or "",
                thread_id=req.thread_id,
                succeeded=False,
            )
            err = res.attempts[-1].error if res.attempts else "Design generation failed."
            raise HTTPException(status_code=422, detail=f"Design failed: {err}")

        pcb_path = Path(res.pcb_path)
        route_stats = None
        drc_dict = _serialize_verif(res.drc)
        routed_cleanly = False
        if req.auto_route:
            rr = autoroute_pcb(pcb_path)
            route_stats = rr.model_dump()
            if has_kicad:
                drc_after = run_drc(pcb_path)
                drc_dict = _serialize_verif(drc_after)
            routed_cleanly = len(rr.unrouted_nets) == 0

        # Export JLCPCB manufacturing package only when board is routed cleanly
        _refresh_fab(res.ir, pcb_path, bdir, allow_export=routed_cleanly)

        now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
        state = {
            "board_id": board_id,
            "created_at": now,
            "updated_at": now,
            "version": 1,
            "provider": res.provider,
            "ir": res.ir.model_dump(),
            "erc": _serialize_verif(res.erc),
            "drc": drc_dict,
            "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
            "route_stats": route_stats,
            "diff": None,
            "explanation_md": res.explanation_md,
            "builder_code": res.attempts[-1].code if res.attempts else "",
            "history": [
                {
                    "role": "user",
                    "mode": "design",
                    "text": req.prompt,
                    "timestamp": now,
                },
                {
                    "role": "assistant",
                    "mode": "design",
                    "text": (
                        f"Designed `{res.ir.project_name}` ({len(res.ir.components)} parts, "
                        f"{len(res.ir.nets)} nets)"
                        + (" with 0 ERC errors" if res.erc is not None else " (KiCad ERC skipped — install KiCad 8+ to verify)")
                        + (f" and {route_stats['segments_added']} routed copper traces." if route_stats else ".")
                    ),
                    "timestamp": now,
                },
            ],
        }
        _save_snapshot(board_id, state, f"Designed: {req.prompt[:60]}")
        _save_state(board_id, state)

        erc_errs = int((state.get("erc") or {}).get("error_count") or 0)
        drc_errs = int((state.get("drc") or {}).get("error_count") or 0)
        ds_errs = int((state.get("datasheet_report") or {}).get("error_count") or 0)
        ds_warns = int((state.get("datasheet_report") or {}).get("warning_count") or 0)
        learn = _learn_from_prompt(
            uid,
            req.prompt,
            kind="design",
            provider=res.provider,
            model=req.model or "",
            thread_id=req.thread_id,
            board_id=board_id,
            ir=state["ir"],
            code=state["builder_code"],
            explanation_md=res.explanation_md,
            attempts_used=len(res.attempts) or 1,
            succeeded=True,
            erc_errors=erc_errs,
            drc_errors=drc_errs,
            erc_checked=state.get("erc") is not None,
            drc_checked=state.get("drc") is not None,
            datasheet_errors=ds_errs,
            datasheet_warnings=ds_warns,
        )
        if req.thread_id:
            db.add_chat_message(uid, req.thread_id, "user", req.prompt, board_id=board_id, meta={"mode": "design"})
            db.add_chat_message(
                uid,
                req.thread_id,
                "assistant",
                state["history"][-1]["text"],
                board_id=board_id,
                meta={"mode": "design", "board_id": board_id},
            )
        payload = _build_board_payload(board_id, state)
        payload["learned_memories"] = learn["learned_memories"]
        payload["billing"] = _record_billing_usage(
            uid,
            kind="design",
            board_id=board_id,
            prompt_preview=req.prompt,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            provider=res.provider,
            model=res.model,
            attempts=len(res.attempts) or 1,
            component_count=len(res.ir.components),
            layers=res.ir.board.layers,
            reservation=reservation,
        )
        payload["self_improved"] = learn["self_improved"]
        return payload

    def _select_root_schematic(extract_dir: Path, sch_files: list[Path], pcb_files: list[Path]) -> Path:
        """Pick the root `.kicad_sch`, avoiding hierarchical child sheets that sort earlier alphabetically."""
        referenced_children: set[Path] = set()
        for sf in sch_files:
            try:
                tree = parse_sexpr(sf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(tree, list):
                continue
            for sheet_node in find_all(tree, "sheet"):
                for prop in find_all(sheet_node, "property"):
                    if len(prop) >= 3 and str(prop[1]) in ("Sheetfile", "Sheet file"):
                        referenced_children.add((sf.parent / str(prop[2])).resolve())

        candidates = [sf for sf in sch_files if sf.resolve() not in referenced_children] or sch_files
        project_stems = {(p.parent.resolve(), p.stem) for p in extract_dir.rglob("*.kicad_pro")} | {
            (p.parent.resolve(), p.stem) for p in pcb_files
        }

        def _rank(sf: Path) -> tuple[int, int, str]:
            matches_proj = 0 if (sf.parent.resolve(), sf.stem) in project_stems else 1
            depth = len(sf.relative_to(extract_dir).parts)
            return (matches_proj, depth, str(sf))

        return min(candidates, key=_rank)

    @app.post("/api/boards/upload-zip")
    async def upload_kicad_zip(file: UploadFile = File(...)) -> dict[str, Any]:
        """Upload a zipped KiCad 8 project (.kicad_sch + optional .kicad_pcb) into Circuiter Studio."""
        max_bytes = 25 * 1024 * 1024
        buf = bytearray()
        while True:
            chunk = await file.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise HTTPException(status_code=413, detail="ZIP archive exceeds the 25 MB limit.")
        if not buf:
            raise HTTPException(status_code=400, detail="ZIP archive is empty.")
        raw = bytes(buf)

        board_id = uuid.uuid4().hex[:12]
        bdir = _board_dir(board_id)
        extract_dir = bdir / "uploaded"
        extract_dir.mkdir(parents=True, exist_ok=True)

        total_uncompressed = 0
        try:
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        member_path = Path(info.filename)
                        if member_path.is_absolute() or ".." in member_path.parts:
                            raise HTTPException(status_code=400, detail=f"Unsafe path in ZIP archive: {info.filename}")
                        total_uncompressed += info.file_size
                        if total_uncompressed > max_bytes:
                            raise HTTPException(status_code=400, detail="Uncompressed ZIP contents exceed 25 MB limit.")
                        dest = (extract_dir / member_path).resolve()
                        if extract_dir.resolve() not in dest.parents and dest != extract_dir.resolve():
                            raise HTTPException(status_code=400, detail=f"Unsafe path in ZIP archive: {info.filename}")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(zf.read(info))
            except zipfile.BadZipFile as exc:
                raise HTTPException(status_code=400, detail="Uploaded file is not a valid ZIP archive.") from exc

            sch_files = sorted(extract_dir.rglob("*.kicad_sch"))
            pcb_files = sorted(extract_dir.rglob("*.kicad_pcb"))
            if not sch_files:
                raise HTTPException(status_code=400, detail="ZIP archive must contain at least one .kicad_sch file.")

            sch_src = _select_root_schematic(extract_dir, sch_files, pcb_files)
            sibling_pcbs = [p for p in pcb_files if p.parent.resolve() == sch_src.parent.resolve()]
            pcb_src = next((p for p in sibling_pcbs if p.stem == sch_src.stem), sibling_pcbs[0] if sibling_pcbs else (pcb_files[0] if pcb_files else None))
            try:
                ir = parse_kicad_project(sch_src, pcb_src, root_dir=extract_dir)
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"Failed to parse KiCad project: {exc}") from exc

            # Sanitize schematic title/project_name so it cannot traverse outside the board directory
            safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", ir.project_name).strip("._") or "uploaded_board"
            ir.project_name = safe_name[:80]

            # Preserve the uploaded project tree while skipping Studio-internal paths
            reserved_top = {"versions", "fab", "uploaded", "state.json", "_gen_fallback"}
            src_root = sch_src.parent
            for item in src_root.rglob("*"):
                rel = item.relative_to(src_root)
                if not rel.parts or rel.parts[0] in reserved_top or rel.parts[0].startswith("rev_"):
                    continue
                target = (bdir / rel).resolve()
                if bdir.resolve() not in target.parents:
                    continue
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                elif item.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)

            # Avoid clobbering a sibling child schematic if the sanitized title collides with its basename
            child_sch_names = {
                p.name for p in src_root.glob("*.kicad_sch") if p.resolve() != sch_src.resolve()
            }
            if f"{ir.project_name}.kicad_sch" in child_sch_names:
                ir.project_name = f"{ir.project_name}_root"[:80]

            target_sch = (bdir / f"{ir.project_name}.kicad_sch").resolve()
            target_pcb = (bdir / f"{ir.project_name}.kicad_pcb").resolve()
            target_pro = (bdir / f"{ir.project_name}.kicad_pro").resolve()
            target_dru = (bdir / f"{ir.project_name}.kicad_dru").resolve()
            if bdir.resolve() not in (target_sch.parent, target_pcb.parent, target_pro.parent, target_dru.parent):
                raise HTTPException(status_code=400, detail="Invalid sanitized project name.")

            # Always copy the selected root schematic, PCB, project settings, and custom DRC rules (.kicad_dru)
            shutil.copy2(sch_src, target_sch)
            src_pro = src_root / f"{sch_src.stem}.kicad_pro"
            if src_pro.exists():
                shutil.copy2(src_pro, target_pro)
            if pcb_src is not None and pcb_src.exists():
                shutil.copy2(pcb_src, target_pcb)
                src_dru = pcb_src.parent / f"{pcb_src.stem}.kicad_dru"
                if src_dru.exists():
                    shutil.copy2(src_dru, target_dru)
            elif (src_root / f"{sch_src.stem}.kicad_dru").exists():
                shutil.copy2(src_root / f"{sch_src.stem}.kicad_dru", target_dru)

            # Only generate missing fallback PCB/project files without clobbering uploaded sheets/settings
            if not target_pcb.exists() or not target_pro.exists():
                gen_tmp = bdir / "_gen_fallback"
                gen_proj = generate_kicad_project(ir, gen_tmp)
                if not target_pcb.exists():
                    shutil.copy2(gen_proj.pcb_path, target_pcb)
                if not target_pro.exists():
                    shutil.copy2(gen_proj.pro_path, target_pro)
                shutil.rmtree(gen_tmp, ignore_errors=True)
            (bdir / f"{ir.project_name}.circuiter.json").write_text(ir.model_dump_json(indent=2), encoding="utf-8")

            # Run ERC on sch_src inside extract_dir when sibling-folder sheets exist so relative `../` paths resolve
            has_kicad = _kicad_available()
            erc_sch = sch_src if sch_src.parent.resolve() != extract_dir.resolve() else target_sch
            erc_rep = run_erc(erc_sch) if has_kicad else None
            drc_rep = run_drc(target_pcb) if has_kicad and target_pcb.exists() else None
            ds_rep = run_datasheet_checks(ir)
            _refresh_fab(ir, target_pcb, bdir, allow_export=bool(pcb_src is not None and has_kicad))

            explanation = explain_circuit_markdown(ir, erc=erc_rep, drc=drc_rep, datasheet_report=ds_rep)
            (bdir / "EXPLANATION.md").write_text(explanation, encoding="utf-8")
        except Exception:
            shutil.rmtree(bdir, ignore_errors=True)
            raise

        now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
        fname_label = (file.filename or "project.zip")[:60]
        state: dict[str, Any] = {
            "board_id": board_id,
            "created_at": now,
            "updated_at": now,
            "version": 1,
            "provider": "kicad_upload",
            "has_uploaded_pcb": bool(pcb_src is not None and pcb_src.exists()),
            "ir": ir.model_dump(),
            "erc": _serialize_verif(erc_rep),
            "drc": _serialize_verif(drc_rep),
            "datasheet_report": ds_rep.model_dump(),
            "route_stats": None,
            "diff": None,
            "pending_edit": None,
            "explanation_md": explanation,
            "builder_code": "",
            "history": [
                {
                    "role": "user",
                    "mode": "upload",
                    "text": f"Uploaded KiCad project `{fname_label}`",
                    "timestamp": now,
                },
                {
                    "role": "assistant",
                    "mode": "upload",
                    "text": (
                        f"Imported `{ir.project_name}` ({len(ir.components)} parts, {len(ir.nets)} nets)"
                        + (" with original PCB layout preserved." if pcb_src else ".")
                    ),
                    "timestamp": now,
                },
            ],
        }
        _save_snapshot(board_id, state, f"Uploaded: {fname_label}")
        _save_state(board_id, state)
        return _build_board_payload(board_id, state)

    @app.post("/api/boards/{board_id}/edit")
    def edit_board(board_id: str, req: EditRequest) -> dict[str, Any]:
        uid = _active_user_id()
        reservation = _reserve_billing_quota(uid, "edit")
        try:
            return _run_edit_board(uid, board_id, req, reservation=reservation)
        finally:
            _release_billing_quota(uid, reservation)

    def _run_edit_board(
        uid: str,
        board_id: str,
        req: EditRequest,
        *,
        reservation: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        with _board_lock(board_id):
            prev_state = _load_state(board_id)
            before_ir = CircuitIR.model_validate(prev_state["ir"])
            bdir = _board_dir(board_id)

            # Write new revision into a unique sub-directory so failed follow-up edits never overwrite an active preview
            next_ver = int(prev_state.get("version", 1)) + 1
            rev_dir = bdir / f"rev_{next_ver}_{uuid.uuid4().hex[:6]}"
            rev_dir.mkdir(parents=True, exist_ok=True)

            has_kicad = _kicad_available()
            logger = TraceLogger(trace_file, opt_in=req.opt_in_traces)
            agent = CircuitAgent(
                provider_name=req.provider,
                model=req.model,
                run_kicad_checks=has_kicad,
                trace_logger=logger,
            )
            try:
                res = agent.edit(
                    before_ir,
                    req.instruction,
                    rev_dir,
                    max_attempts=3,
                    user_memory_context=_user_memory_context(uid),
                    extra_rag_traces=get_user_rag_trace_paths(ws_root, uid),
                )
            except Exception:
                shutil.rmtree(rev_dir, ignore_errors=True)
                raise
            if not res.succeeded or res.ir is None or res.pcb_path is None:
                _learn_from_prompt(
                    uid,
                    req.instruction,
                    kind="edit",
                    provider=req.provider,
                    model=req.model or "",
                    thread_id=req.thread_id,
                    board_id=board_id,
                    succeeded=False,
                )
                err = res.attempts[-1].error if res.attempts else "Edit failed."
                shutil.rmtree(rev_dir, ignore_errors=True)
                raise HTTPException(status_code=422, detail=f"Edit failed: {err}")

            rev_pcb_path = Path(res.pcb_path)
            route_stats = None
            drc_dict = _serialize_verif(res.drc)
            routed_cleanly = False
            if req.auto_route:
                rr = autoroute_pcb(rev_pcb_path)
                route_stats = rr.model_dump()
                if has_kicad:
                    drc_after = run_drc(rev_pcb_path)
                    drc_dict = _serialize_verif(drc_after)
                routed_cleanly = len(rr.unrouted_nets) == 0

            now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            if req.staged:
                pending = {
                    "rev_dir": str(rev_dir),
                    "next_version": next_ver,
                    "instruction": req.instruction,
                    "provider": res.provider,
                    "model": req.model or "",
                    "thread_id": req.thread_id,
                    "before_ir": before_ir.model_dump(),
                    "attempts_used": len(res.attempts) or 1,
                    "ir": res.ir.model_dump(),
                    "pcb_geometry": extract_pcb_geometry(rev_pcb_path, res.ir),
                    "erc": _serialize_verif(res.erc),
                    "drc": drc_dict,
                    "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
                    "route_stats": route_stats,
                    "routed_cleanly": routed_cleanly,
                    "diff": res.diff.model_dump() if res.diff else None,
                    "explanation_md": res.explanation_md,
                    "builder_code": res.attempts[-1].code if res.attempts else "",
                    "timestamp": now,
                }
                staged_state = {**prev_state, "pending_edit": pending, "updated_at": now}
                _save_state(board_id, staged_state)
                staged_payload = _build_board_payload(board_id, staged_state)
                staged_payload["billing"] = _record_billing_usage(
                    uid,
                    kind="edit",
                    board_id=board_id,
                    prompt_preview=req.instruction,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    provider=res.provider,
                    model=res.model,
                    attempts=len(res.attempts) or 1,
                    component_count=len(res.ir.components),
                    layers=res.ir.board.layers,
                    reservation=reservation,
                )
                return staged_payload

            # Copy promoted files to board root & refresh fab export cleanly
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

            _refresh_fab(res.ir, bdir / f"{res.ir.project_name}.kicad_pcb", bdir, allow_export=routed_cleanly)

            added_refs = [c.ref for c in (res.diff.component_changes if res.diff else []) if c.change_type == "added"]
            history = list(prev_state.get("history", [])) + [
                {"role": "user", "mode": "edit", "text": req.instruction, "timestamp": now},
                {
                    "role": "assistant",
                    "mode": "edit",
                    "text": (
                        f"Updated to v{next_ver}: "
                        + (f"added {', '.join(added_refs)}" if added_refs else "applied circuit changes")
                        + (f" ({route_stats['segments_added']} traces routed)." if route_stats else ".")
                    ),
                    "timestamp": now,
                },
            ]

            state = {
                **prev_state,
                "updated_at": now,
                "version": next_ver,
                "provider": res.provider,
                "ir": res.ir.model_dump(),
                "erc": _serialize_verif(res.erc),
                "drc": drc_dict,
                "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
                "route_stats": route_stats,
                "diff": res.diff.model_dump() if res.diff else None,
                "pending_edit": None,
                "explanation_md": res.explanation_md,
                "builder_code": res.attempts[-1].code if res.attempts else "",
                "history": history,
            }
            _save_snapshot(board_id, state, f"Edited: {req.instruction[:60]}")
            _save_state(board_id, state)
            erc_errs = int((state.get("erc") or {}).get("error_count") or 0)
            drc_errs = int((state.get("drc") or {}).get("error_count") or 0)
            ds_errs = int((state.get("datasheet_report") or {}).get("error_count") or 0)
            ds_warns = int((state.get("datasheet_report") or {}).get("warning_count") or 0)
            learn = _learn_from_prompt(
                uid,
                req.instruction,
                kind="edit",
                provider=res.provider,
                model=req.model or "",
                thread_id=req.thread_id,
                board_id=board_id,
                ir=state["ir"],
                before_ir=before_ir.model_dump(),
                code=state["builder_code"],
                explanation_md=res.explanation_md,
                attempts_used=len(res.attempts) or 1,
                succeeded=True,
                erc_errors=erc_errs,
                drc_errors=drc_errs,
                erc_checked=state.get("erc") is not None,
                drc_checked=state.get("drc") is not None,
                datasheet_errors=ds_errs,
                datasheet_warnings=ds_warns,
            )
            if req.thread_id:
                db.add_chat_message(uid, req.thread_id, "user", req.instruction, board_id=board_id, meta={"mode": "edit"})
                db.add_chat_message(
                    uid,
                    req.thread_id,
                    "assistant",
                    history[-1]["text"],
                    board_id=board_id,
                    meta={"mode": "edit", "board_id": board_id},
                )
            payload = _build_board_payload(board_id, state)
            payload["learned_memories"] = learn["learned_memories"]
            payload["self_improved"] = learn["self_improved"]
            payload["billing"] = _record_billing_usage(
                uid,
                kind="edit",
                board_id=board_id,
                prompt_preview=req.instruction,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
                provider=res.provider,
                model=res.model,
                attempts=len(res.attempts) or 1,
                component_count=len(res.ir.components),
                layers=res.ir.board.layers,
                reservation=reservation,
            )
            return payload

    @app.post("/api/boards/{board_id}/diff/accept")
    def accept_pending_diff(board_id: str) -> dict[str, Any]:
        with _board_lock(board_id):
            prev_state = _load_state(board_id)
            pending = prev_state.get("pending_edit")
            if not pending:
                raise HTTPException(status_code=400, detail="No pending staged edit to accept.")
            bdir = _board_dir(board_id)
            rev_dir = Path(pending["rev_dir"])
            new_ir = CircuitIR.model_validate(pending["ir"])
            staged_pcb = rev_dir / f"{new_ir.project_name}.kicad_pcb"
            if staged_pcb.exists():
                for fname in (
                    f"{new_ir.project_name}.kicad_pro",
                    f"{new_ir.project_name}.kicad_sch",
                    f"{new_ir.project_name}.kicad_pcb",
                    f"{new_ir.project_name}.circuiter.json",
                    "EXPLANATION.md",
                    "builder_code.py",
                ):
                    src = rev_dir / fname
                    if src.exists():
                        (bdir / fname).write_bytes(src.read_bytes())
            else:
                # Rehydrate staged files from persisted pending IR when rev_dir is absent (restart / replica).
                bdir.mkdir(parents=True, exist_ok=True)
                _rehydrate_kicad_files(bdir, pending)
                if pending.get("explanation_md"):
                    (bdir / "EXPLANATION.md").write_text(str(pending["explanation_md"]), encoding="utf-8")
                if pending.get("builder_code"):
                    (bdir / "builder_code.py").write_text(str(pending["builder_code"]), encoding="utf-8")

            pcb_path = bdir / f"{new_ir.project_name}.kicad_pcb"
            _refresh_fab(new_ir, pcb_path, bdir, allow_export=bool(pending.get("routed_cleanly")))

            now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            next_ver = int(prev_state.get("version", 1)) + 1
            instr = str(pending.get("instruction", "staged edit"))
            history = list(prev_state.get("history", [])) + [
                {"role": "user", "mode": "edit", "text": instr, "timestamp": now},
                {
                    "role": "assistant",
                    "mode": "edit",
                    "text": f"Accepted staged hardware diff as v{next_ver}.",
                    "timestamp": now,
                },
            ]
            state = {
                **prev_state,
                "updated_at": now,
                "version": next_ver,
                "provider": pending.get("provider", prev_state.get("provider", "demo")),
                "ir": pending["ir"],
                "erc": pending.get("erc"),
                "drc": pending.get("drc"),
                "datasheet_report": pending.get("datasheet_report"),
                "route_stats": pending.get("route_stats"),
                "diff": pending.get("diff"),
                "pending_edit": None,
                "explanation_md": pending.get("explanation_md", ""),
                "builder_code": pending.get("builder_code", ""),
                "history": history,
            }
            _save_snapshot(board_id, state, f"Accepted diff: {instr[:50]}")
            _save_state(board_id, state)
            uid = _active_user_id()
            erc_errs = int((state.get("erc") or {}).get("error_count") or 0)
            drc_errs = int((state.get("drc") or {}).get("error_count") or 0)
            ds_errs = int((state.get("datasheet_report") or {}).get("error_count") or 0)
            ds_warns = int((state.get("datasheet_report") or {}).get("warning_count") or 0)
            pending_thread_id = pending.get("thread_id")
            learn = _learn_from_prompt(
                uid,
                instr,
                kind="edit",
                provider=str(pending.get("provider") or prev_state.get("provider") or "demo"),
                model=str(pending.get("model") or ""),
                thread_id=pending_thread_id,
                board_id=board_id,
                ir=state["ir"],
                before_ir=pending.get("before_ir") or prev_state.get("ir"),
                code=state["builder_code"],
                explanation_md=state["explanation_md"],
                attempts_used=int(pending.get("attempts_used") or 1),
                succeeded=True,
                erc_errors=erc_errs,
                drc_errors=drc_errs,
                erc_checked=state.get("erc") is not None,
                drc_checked=state.get("drc") is not None,
                datasheet_errors=ds_errs,
                datasheet_warnings=ds_warns,
            )
            if pending_thread_id:
                db.add_chat_message(uid, pending_thread_id, "user", instr, board_id=board_id, meta={"mode": "edit"})
                db.add_chat_message(
                    uid,
                    pending_thread_id,
                    "assistant",
                    history[-1]["text"],
                    board_id=board_id,
                    meta={"mode": "edit", "board_id": board_id},
                )
            payload = _build_board_payload(board_id, state)
            payload["learned_memories"] = learn["learned_memories"]
            payload["self_improved"] = learn["self_improved"]
            return payload

    @app.post("/api/boards/{board_id}/diff/reject")
    def reject_pending_diff(board_id: str) -> dict[str, Any]:
        with _board_lock(board_id):
            state = _load_state(board_id)
            pending = state.get("pending_edit")
            if pending and pending.get("rev_dir"):
                shutil.rmtree(pending["rev_dir"], ignore_errors=True)
            state["pending_edit"] = None
            state["updated_at"] = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            _save_state(board_id, state)
            return _build_board_payload(board_id, state)

    @app.post("/api/boards/{board_id}/reposition")
    def reposition_components(board_id: str, req: RepositionRequest) -> dict[str, Any]:
        """Reposition one or more footprints on the PCB (board-relative mm) and re-route."""
        with _board_lock(board_id):
            prev_state = _load_state(board_id)
            bdir = _board_dir(board_id)
            ir = CircuitIR.model_validate(prev_state["ir"])
            pcb_path = bdir / f"{ir.project_name}.kicad_pcb"

            # Sync current placements from the existing PCB first so unmoved parts stay put
            synced = _sync_placements_from_pcb(ir, pcb_path) if pcb_path.exists() else ir.model_copy(deep=True)
            bounds = detect_pcb_bounds(pcb_path) if pcb_path.exists() else None
            if bounds is not None:
                ox, oy = bounds[0], bounds[1]
                board_w = max(bounds[2] - bounds[0], 4.0)
                board_h = max(bounds[3] - bounds[1], 4.0)
            else:
                ox, oy = BOARD_ORIGIN_X_MM, BOARD_ORIGIN_Y_MM
                board_w = synced.board.width_mm
                board_h = synced.board.height_mm
            by_ref = {c.ref: c for c in synced.components}
            moved_refs: list[str] = []
            pcb_moves: dict[str, tuple[float, float, Optional[float]]] = {}
            for mv in req.moves:
                comp = by_ref.get(mv.ref)
                if comp is None:
                    raise HTTPException(status_code=404, detail=f"Component '{mv.ref}' not found on board.")
                clamped_x = max(2.0, min(board_w - 2.0, float(mv.x_mm)))
                clamped_y = max(2.0, min(board_h - 2.0, float(mv.y_mm)))
                comp.x_mm = round(ox + clamped_x, 3)
                comp.y_mm = round(oy + clamped_y, 3)
                rot_val = float(mv.rotation_deg) % 360.0 if mv.rotation_deg is not None else None
                if rot_val is not None:
                    comp.rotation_deg = rot_val
                pcb_moves[comp.ref] = (comp.x_mm, comp.y_mm, rot_val)
                moved_refs.append(comp.ref)

            if pcb_path.exists():
                patched = _patch_footprint_positions_in_pcb(pcb_path.read_text(encoding="utf-8"), pcb_moves)
                if req.auto_route:
                    patched = _strip_routed_copper_from_pcb(patched, set(moved_refs))
                pcb_path.write_text(patched, encoding="utf-8")
                (bdir / f"{synced.project_name}.circuiter.json").write_text(
                    synced.model_dump_json(indent=2), encoding="utf-8"
                )
                target_pcb = pcb_path
            else:
                proj = generate_kicad_project(synced, bdir)
                target_pcb = proj.pcb_path

            has_kicad = _kicad_available()
            route_stats = None
            drc_dict = None
            routed_cleanly = False
            if req.auto_route:
                rr = autoroute_pcb(target_pcb)
                route_stats = rr.model_dump()
                routed_cleanly = len(rr.unrouted_nets) == 0
            if has_kicad:
                drc_dict = _serialize_verif(run_drc(target_pcb))
                (bdir / ".rehydrated_fallback").unlink(missing_ok=True)

            _refresh_fab(synced, target_pcb, bdir, allow_export=routed_cleanly)

            now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            next_ver = int(prev_state.get("version", 1)) + 1
            label = f"Repositioned {', '.join(moved_refs[:4])}"
            history = list(prev_state.get("history", [])) + [
                {
                    "role": "assistant",
                    "mode": "reposition",
                    "text": (
                        f"v{next_ver}: {label}"
                        + (f" and re-routed {route_stats['segments_added']} traces." if route_stats else ".")
                    ),
                    "timestamp": now,
                }
            ]
            state = {
                **prev_state,
                "updated_at": now,
                "version": next_ver,
                "ir": synced.model_dump(),
                "drc": drc_dict,
                "route_stats": route_stats,
                "pending_edit": None,
                "history": history,
            }
            _save_snapshot(board_id, state, label)
            _save_state(board_id, state)
            return _build_board_payload(board_id, state)

    @app.get("/api/boards/{board_id}/history")
    def get_board_history(board_id: str) -> dict[str, Any]:
        state = _load_state(board_id)
        return {
            "board_id": board_id,
            "current_version": int(state.get("version", 1)),
            "versions": state.get("versions", []),
        }

    @app.post("/api/boards/{board_id}/history/{version}/restore")
    def restore_board_version(board_id: str, version: int) -> dict[str, Any]:
        with _board_lock(board_id):
            prev_state = _load_state(board_id)
            known_versions = {int(v["version"]) for v in prev_state.get("versions", []) if "version" in v}
            if version not in known_versions:
                raise HTTPException(status_code=404, detail=f"Version v{version} snapshot not found.")
            bdir = _board_dir(board_id)
            vdir = bdir / "versions" / f"v{version}"
            snap_state_path = vdir / "state.json"
            if not snap_state_path.exists():
                raise HTTPException(status_code=404, detail=f"Version v{version} snapshot not found.")

            snap = json.loads(snap_state_path.read_text(encoding="utf-8"))
            restored_ir = CircuitIR.model_validate(snap["ir"])
            for fname in (
                f"{restored_ir.project_name}.kicad_pro",
                f"{restored_ir.project_name}.kicad_sch",
                f"{restored_ir.project_name}.kicad_pcb",
                f"{restored_ir.project_name}.circuiter.json",
                "EXPLANATION.md",
                "builder_code.py",
            ):
                src = vdir / fname
                if src.exists():
                    (bdir / fname).write_bytes(src.read_bytes())

            pcb_path = bdir / f"{restored_ir.project_name}.kicad_pcb"
            rs = snap.get("route_stats") or {}
            allow_fab = bool(rs and len(rs.get("unrouted_nets", [])) == 0)
            _refresh_fab(restored_ir, pcb_path, bdir, allow_export=allow_fab)

            now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            next_ver = int(prev_state.get("version", 1)) + 1
            history = list(prev_state.get("history", [])) + [
                {
                    "role": "assistant",
                    "mode": "restore",
                    "text": f"Restored v{version} snapshot as v{next_ver}.",
                    "timestamp": now,
                }
            ]
            state = {
                **snap,
                "board_id": board_id,
                "created_at": prev_state.get("created_at", now),
                "updated_at": now,
                "version": next_ver,
                "pending_edit": None,
                "versions": prev_state.get("versions", []),
                "history": history,
            }
            _save_snapshot(board_id, state, f"Restored from v{version}")
            _save_state(board_id, state)
            return _build_board_payload(board_id, state)

    @app.get("/api/boards/{board_id}/render3d")
    def render_board_3d(
        board_id: str,
        side: str = Query(default="top", pattern="^(top|bottom)$"),
    ) -> Response:
        """Return a 3D PCB preview image (KiCad 9 PNG when available, else isometric 3D SVG)."""
        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = _board_dir(board_id)
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        ver = int(state.get("version", 1))
        cache_png = bdir / f"render3d_v{ver}_{side}.png"
        if cache_png.exists():
            return FileResponse(path=str(cache_png), media_type="image/png")
        if pcb_path.exists():
            rendered = render_pcb_3d_png(pcb_path, cache_png, side=side)
            if rendered is not None and rendered.exists():
                return FileResponse(path=str(rendered), media_type="image/png")
        geom = extract_pcb_geometry(pcb_path, ir)
        svg = render_pcb_isometric_svg(geom, side=side)
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/boards/{board_id}/model.glb")
    def download_board_glb(board_id: str) -> FileResponse:
        """Export and download a binary 3D GLTF (.glb) model via `kicad-cli pcb export glb`."""
        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = _board_dir(board_id)
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        if not pcb_path.exists():
            raise HTTPException(status_code=404, detail="PCB file not found.")
        if not _kicad_available():
            raise HTTPException(status_code=400, detail="KiCad 8+ (kicad-cli) is required for 3D GLB export.")
        ver = int(state.get("version", 1))
        glb_path = bdir / f"{ir.project_name}_v{ver}.glb"
        if not glb_path.exists():
            export_glb(pcb_path, glb_path)
        return FileResponse(path=str(glb_path), filename=f"{ir.project_name}.glb", media_type="model/gltf-binary")

    @app.post("/api/boards/{board_id}/route")
    def route_board(board_id: str) -> dict[str, Any]:
        with _board_lock(board_id):
            state = _load_state(board_id)
            ir = CircuitIR.model_validate(state["ir"])
            bdir = _board_dir(board_id)
            pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
            if not pcb_path.exists():
                raise HTTPException(status_code=404, detail="PCB file not found for board.")
            rr = autoroute_pcb(pcb_path)
            drc_after = run_drc(pcb_path) if _kicad_available() else None
            (bdir / ".rehydrated_fallback").unlink(missing_ok=True)
            _refresh_fab(ir, pcb_path, bdir, allow_export=(len(rr.unrouted_nets) == 0))
            state["route_stats"] = rr.model_dump()
            state["drc"] = _serialize_verif(drc_after)
            state["updated_at"] = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
            _save_state(board_id, state)
            return _build_board_payload(board_id, state)

    @app.post("/api/boards/{board_id}/check")
    def check_board(board_id: str) -> dict[str, Any]:
        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        report = run_datasheet_checks(ir)
        state["datasheet_report"] = report.model_dump()
        _save_state(board_id, state)
        return report.model_dump()

    @app.get("/api/boards/{board_id}/cost")
    def board_cost_estimate(
        board_id: str,
        qty: int = Query(default=5, ge=5, le=10000),
        include_assembly: bool = Query(default=True),
        live_lookup: bool = Query(default=False),
    ) -> dict[str, Any]:
        from circuiter.pcb import estimate_jlcpcb_cost

        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        est = estimate_jlcpcb_cost(
            ir,
            quantity=qty,
            include_assembly=include_assembly,
            live_lookup=live_lookup,
        )
        return est.model_dump()

    @app.get("/api/boards/{board_id}/prefab-check")
    def board_prefab_check(board_id: str) -> dict[str, Any]:
        from circuiter.pcb import run_prefab_checklist

        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = _board_dir(board_id)
        sch_path = bdir / f"{ir.project_name}.kicad_sch"
        pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
        fab_dir = bdir / "fab"
        rep = run_prefab_checklist(
            ir,
            sch_path=sch_path if sch_path.exists() else None,
            pcb_path=pcb_path if pcb_path.exists() else None,
            fab_dir=fab_dir if fab_dir.exists() else None,
        )
        return rep.model_dump()

    @app.post("/api/chat/advise")
    def chat_advise(req: AdviseRequest) -> dict[str, Any]:
        from circuiter.agent.advisor import AdvisorMessage, advise_circuit

        uid = _active_user_id()
        reservation = _reserve_billing_quota(uid, "advisor")
        try:
            current_ir: Optional[CircuitIR] = None
            if req.board_id:
                try:
                    st = _load_state(req.board_id)
                    current_ir = CircuitIR.model_validate(st["ir"])
                except HTTPException:
                    current_ir = None
            hist = [
                AdvisorMessage(role=str(m.get("role", "user")), text=str(m.get("text", "")))
                for m in req.history[-12:]
                if isinstance(m, dict) and m.get("text")
            ]
            res = advise_circuit(
                req.message,
                history=hist,
                current_ir=current_ir,
                provider_name=req.provider,
                user_memory_context=_user_memory_context(uid),
            )
            learn = _learn_from_prompt(
                uid,
                req.message,
                kind="advisor",
                provider=res.provider,
                thread_id=req.thread_id,
                board_id=req.board_id,
                ir=current_ir.model_dump() if current_ir is not None else None,
                succeeded=True,
            )
            out = res.model_dump()
            out["learned_memories"] = learn["learned_memories"]
            adv_in_tok = estimate_text_tokens(req.message) + sum(estimate_text_tokens(m.text) for m in hist) + 350
            adv_out_tok = estimate_text_tokens(str(out.get("reply") or "")) + estimate_text_tokens(
                json.dumps(out.get("questions") or [])
            )
            out["billing"] = _record_billing_usage(
                uid,
                kind="advisor",
                board_id=req.board_id,
                prompt_preview=req.message,
                input_tokens=adv_in_tok,
                output_tokens=adv_out_tok,
                provider=res.provider,
                model=getattr(res, "model", "") or "",
                component_count=len(current_ir.components) if current_ir is not None else 0,
                layers=current_ir.board.layers if current_ir is not None else 2,
                reservation=reservation,
            )
            if req.thread_id:
                db.add_chat_message(uid, req.thread_id, "user", req.message, board_id=req.board_id, meta={"mode": "advisor"})
                db.add_chat_message(
                    uid,
                    req.thread_id,
                    "assistant",
                    out.get("reply", ""),
                    board_id=req.board_id,
                    meta={
                        "mode": "advisor",
                        "advisor_mode": out.get("mode", "design"),
                        "board_id": req.board_id,
                        "questions": out.get("questions", []),
                        "suggested_prompt": out.get("suggested_prompt", ""),
                        "ready_to_build": out.get("ready_to_build", True),
                    },
                )
                out["thread_id"] = req.thread_id
            return out
        finally:
            _release_billing_quota(uid, reservation)

    @app.post("/api/boards/{board_id}/export-fab")
    def export_fab(board_id: str) -> dict[str, Any]:
        with _board_lock(board_id):
            state = _load_state(board_id)
            ir = CircuitIR.model_validate(state["ir"])
            bdir = _board_dir(board_id)
            pcb_path = bdir / f"{ir.project_name}.kicad_pcb"
            if not _kicad_available():
                raise HTTPException(
                    status_code=400,
                    detail="KiCad 8+ (kicad-cli) is required for Gerber export. Install KiCad 8+ (macOS: brew install --cask kicad).",
                )
            pkg = _refresh_fab(ir, pcb_path, bdir, allow_export=True)
            return {
                "bom_rows": pkg.bom_line_count,
                "cpl_rows": pkg.cpl_part_count,
                "gerber_count": len(pkg.gerber_files),
                "downloads": {
                    "gerbers_zip": f"/api/boards/{board_id}/download/gerbers_zip",
                    "bom_csv": f"/api/boards/{board_id}/download/bom_csv",
                    "cpl_csv": f"/api/boards/{board_id}/download/cpl_csv",
                },
            }

    @app.get("/api/boards/{board_id}/download/{artifact}")
    def download_artifact(board_id: str, artifact: str) -> FileResponse:
        state = _load_state(board_id)
        ir = CircuitIR.model_validate(state["ir"])
        bdir = _board_dir(board_id)
        artifacts = _find_board_artifacts(bdir, ir.project_name)
        if artifact not in artifacts:
            raise HTTPException(status_code=404, detail=f"Artifact '{artifact}' not available.")
        path = artifacts[artifact]
        return FileResponse(path=str(path), filename=path.name)

    @app.get("/api/parts/search")
    def search_parts(
        q: str = Query(..., min_length=1, max_length=120),
        basic_only: bool = Query(default=False),
        limit: int = Query(default=10, ge=1, le=25),
    ) -> dict[str, Any]:
        try:
            with JLCSearchClient() as client:
                parts = client.search_parts(q, limit=limit, prefer_basic=True)
            if basic_only:
                parts = [p for p in parts if p.jlcpcb_basic]
            return {"query": q, "parts": [p.model_dump(exclude={"raw"}) for p in parts]}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"JLCPCB search unavailable: {exc}") from exc

    @app.get("/api/parts/verified")
    def verified_parts() -> dict[str, Any]:
        parts = list_verified_parts()
        return {
            "parts": [
                {
                    "key": tmpl.key,
                    "name": tmpl.name,
                    "category": tmpl.category,
                    "value": tmpl.default_value,
                    "footprint": tmpl.footprint,
                    "lcsc_part": tmpl.default_lcsc,
                    "pin_count": len(tmpl.pins),
                    "datasheet_ref": tmpl.datasheet_ref,
                }
                for tmpl in parts
            ]
        }

    @app.get("/api/datasheets/search")
    def search_datasheets_api(
        q: str = Query(..., min_length=1, max_length=200),
        top_k: int = Query(default=5, ge=1, le=20),
        category: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        from circuiter.parts.datasheet_rag import search_datasheets

        hits = search_datasheets(q, top_k=top_k, category=category)
        return {
            "query": q,
            "results": [h.model_dump() for h in hits],
        }

    # ---- Day 11: Async Background Jobs & Live SSE Progress Streaming ----

    @app.post("/api/jobs/design", status_code=202)
    def submit_design_job(req: DesignRequest) -> dict[str, Any]:
        uid = _active_user_id()
        reservation = _reserve_billing_quota(uid, "design")

        def _worker(progress: ProgressFn) -> dict[str, Any]:
            tok = _CURRENT_USER_ID.set(uid)
            try:
                progress(15, "generating_ir", "Generating circuit IR and KiCad schematic/PCB...")
                board_id = uuid.uuid4().hex[:12]
                bdir = _board_dir(board_id, uid)
                bdir.mkdir(parents=True, exist_ok=True)

                has_kicad = _kicad_available()
                logger = TraceLogger(trace_file, opt_in=req.opt_in_traces)
                agent = CircuitAgent(
                    provider_name=req.provider,
                    model=req.model,
                    run_kicad_checks=has_kicad,
                    trace_logger=logger,
                )
                res = agent.design(
                    req.prompt,
                    bdir,
                    max_attempts=3,
                    user_memory_context=_user_memory_context(uid),
                    extra_rag_traces=get_user_rag_trace_paths(ws_root, uid),
                )
                if not res.succeeded or res.ir is None or res.pcb_path is None:
                    _learn_from_prompt(
                        uid,
                        req.prompt,
                        kind="design",
                        provider=req.provider,
                        model=req.model or "",
                        thread_id=req.thread_id,
                        succeeded=False,
                    )
                    err = res.attempts[-1].error if res.attempts else "Design generation failed."
                    raise RuntimeError(f"Design failed: {err}")

                pcb_path = Path(res.pcb_path)
                route_stats = None
                drc_dict = _serialize_verif(res.drc)
                routed_cleanly = False
                if req.auto_route:
                    progress(65, "routing", "Autorouting copper traces and vias...")
                    rr = autoroute_pcb(pcb_path)
                    route_stats = rr.model_dump()
                    if has_kicad:
                        progress(80, "drc", "Running KiCad DRC verification...")
                        drc_after = run_drc(pcb_path)
                        drc_dict = _serialize_verif(drc_after)
                    routed_cleanly = len(rr.unrouted_nets) == 0

                progress(90, "fab_export", "Exporting JLCPCB BOM, CPL, and Gerbers...")
                _refresh_fab(res.ir, pcb_path, bdir, allow_export=routed_cleanly)

                now = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()
                expl_path = bdir / "EXPLANATION.md"
                code_path = bdir / "builder_code.py"
                state: dict[str, Any] = {
                    "board_id": board_id,
                    "created_at": now,
                    "updated_at": now,
                    "version": 1,
                    "provider": req.provider,
                    "ir": res.ir.model_dump(),
                    "erc": _serialize_verif(res.erc),
                    "drc": drc_dict,
                    "datasheet_report": res.datasheet_report.model_dump() if res.datasheet_report else None,
                    "route_stats": route_stats,
                    "diff": None,
                    "pending_edit": None,
                    "versions": [],
                    "explanation_md": expl_path.read_text(encoding="utf-8") if expl_path.exists() else "",
                    "builder_code": code_path.read_text(encoding="utf-8") if code_path.exists() else "",
                    "history": [
                        {"role": "user", "mode": "design", "text": req.prompt, "timestamp": now},
                        {
                            "role": "assistant",
                            "mode": "design",
                            "text": f"Designed '{res.ir.project_name}' with {len(res.ir.components)} parts and {len(res.ir.nets)} nets.",
                            "timestamp": now,
                        },
                    ],
                }
                _save_snapshot(board_id, state, f"Initial design: {req.prompt[:60]}")
                _save_state(board_id, state, uid)
                erc_errs = int((state.get("erc") or {}).get("error_count") or 0)
                drc_errs = int((state.get("drc") or {}).get("error_count") or 0)
                ds_errs = int((state.get("datasheet_report") or {}).get("error_count") or 0)
                ds_warns = int((state.get("datasheet_report") or {}).get("warning_count") or 0)
                learn = _learn_from_prompt(
                    uid,
                    req.prompt,
                    kind="design",
                    provider=res.provider,
                    model=req.model or "",
                    thread_id=req.thread_id,
                    board_id=board_id,
                    ir=state["ir"],
                    code=state["builder_code"],
                    explanation_md=state["explanation_md"],
                    attempts_used=len(res.attempts) or 1,
                    succeeded=True,
                    erc_errors=erc_errs,
                    drc_errors=drc_errs,
                    erc_checked=state.get("erc") is not None,
                    drc_checked=state.get("drc") is not None,
                    datasheet_errors=ds_errs,
                    datasheet_warnings=ds_warns,
                )
                if req.thread_id:
                    db.add_chat_message(uid, req.thread_id, "user", req.prompt, board_id=board_id, meta={"mode": "design"})
                    db.add_chat_message(
                        uid,
                        req.thread_id,
                        "assistant",
                        state["history"][-1]["text"],
                        board_id=board_id,
                        meta={"mode": "design", "board_id": board_id},
                    )
                payload = _build_board_payload(board_id, state)
                payload["learned_memories"] = learn["learned_memories"]
                payload["self_improved"] = learn["self_improved"]
                payload["billing"] = _record_billing_usage(
                    uid,
                    kind="design",
                    board_id=board_id,
                    prompt_preview=req.prompt,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    provider=res.provider,
                    model=res.model,
                    attempts=len(res.attempts) or 1,
                    component_count=len(res.ir.components),
                    layers=res.ir.board.layers,
                    reservation=reservation,
                )
                return payload
            finally:
                _release_billing_quota(uid, reservation)
                _CURRENT_USER_ID.reset(tok)

        try:
            job = jobs.submit(user_id=uid, kind="design", fn=_worker, initial_message="Queued board design")
        except JobQueueFullError as exc:
            _release_billing_quota(uid, reservation)
            raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"}) from exc
        except Exception:
            _release_billing_quota(uid, reservation)
            raise
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "events_url": f"/api/jobs/{job['job_id']}/events",
            "status_url": f"/api/jobs/{job['job_id']}",
        }

    @app.post("/api/jobs/boards/{board_id}/edit", status_code=202)
    def submit_edit_job(board_id: str, req: EditRequest) -> dict[str, Any]:
        uid = _active_user_id()
        # Verify board exists and belongs to current user before reserving quota or queueing
        _load_state(board_id, uid)
        reservation = _reserve_billing_quota(uid, "edit")

        def _worker(progress: ProgressFn) -> dict[str, Any]:
            tok = _CURRENT_USER_ID.set(uid)
            try:
                progress(20, "editing", "Applying edit instruction and computing hardware diff...")
                payload = _run_edit_board(uid, board_id, req, reservation=reservation)
                progress(92, "finalizing", "Finalizing updated board artifacts...")
                return payload
            finally:
                _release_billing_quota(uid, reservation)
                _CURRENT_USER_ID.reset(tok)

        try:
            job = jobs.submit(
                user_id=uid,
                kind="edit",
                board_id=board_id,
                fn=_worker,
                initial_message=f"Queued edit for {board_id}",
            )
        except JobQueueFullError as exc:
            _release_billing_quota(uid, reservation)
            raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"}) from exc
        except Exception:
            _release_billing_quota(uid, reservation)
            raise
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "board_id": board_id,
            "events_url": f"/api/jobs/{job['job_id']}/events",
            "status_url": f"/api/jobs/{job['job_id']}",
        }

    @app.get("/api/jobs")
    def list_user_jobs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        uid = _active_user_id()
        return {"jobs": db.list_jobs(uid, limit=limit)}

    @app.get("/api/jobs/{job_id}")
    def get_user_job(job_id: str) -> dict[str, Any]:
        uid = _active_user_id()
        job = db.get_job(job_id, user_id=uid)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
        return job

    @app.get("/api/jobs/{job_id}/events")
    async def stream_job_events(job_id: str) -> StreamingResponse:
        uid = _active_user_id()
        job = db.get_job(job_id, user_id=uid)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
        return StreamingResponse(
            jobs.stream_sse(job_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    from circuiter.mcp.server import CircuiterMCPServer

    _mcp_servers: dict[str, CircuiterMCPServer] = {}
    _mcp_lock = threading.Lock()

    def _get_mcp_server(uid: str) -> CircuiterMCPServer:
        with _mcp_lock:
            srv = _mcp_servers.get(uid)
            if srv is None:
                srv = CircuiterMCPServer(
                    workspace_dir=_user_ws_root(uid),
                    allow_local_import=(not auth_required),
                )
                _mcp_servers[uid] = srv
            return srv

    @app.post("/mcp")
    def mcp_rpc(payload: dict[str, Any]) -> Any:
        uid = _active_user_id()
        method = str(payload.get("method") or "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        tool_name = str(params.get("name") or "") if method == "tools/call" else ""
        billable_kind = (
            "design" if tool_name == "design_board" else ("edit" if tool_name == "edit_board" else None)
        )
        reservation: Optional[dict[str, Any]] = None
        if billable_kind is not None:
            try:
                reservation = _reserve_billing_quota(uid, billable_kind)
            except HTTPException as exc:
                if exc.status_code == 402:
                    return {
                        "jsonrpc": "2.0",
                        "id": payload.get("id"),
                        "error": {
                            "code": -32002,
                            "message": (
                                exc.detail.get("message")
                                if isinstance(exc.detail, dict)
                                else str(exc.detail)
                            ),
                            "data": exc.detail,
                        },
                    }
                raise
        try:
            resp = _get_mcp_server(uid).handle_jsonrpc(payload)
            result_obj = resp.get("result") if isinstance(resp, dict) else None
            is_tool_error = isinstance(result_obj, dict) and bool(result_obj.get("isError"))
            if billable_kind is not None and isinstance(resp, dict) and "error" not in resp and not is_tool_error:
                args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                prompt_text = str(args.get("prompt") or args.get("instruction") or tool_name)
                sc = result_obj.get("structuredContent") if isinstance(result_obj, dict) else None
                usage = sc.get("usage") if isinstance(sc, dict) and isinstance(sc.get("usage"), dict) else {}
                _record_billing_usage(
                    uid,
                    kind=billable_kind,
                    board_id=str((sc or {}).get("board_id") or args.get("board_id") or "") or None,
                    prompt_preview=prompt_text,
                    input_tokens=int(usage.get("input_tokens") or (estimate_text_tokens(prompt_text) + 1200)),
                    output_tokens=int(usage.get("output_tokens") or 600),
                    provider=str(usage.get("provider") or args.get("provider") or "demo"),
                    model=str(usage.get("model") or args.get("model") or ""),
                    attempts=int(usage.get("attempts") or 1),
                    component_count=int(usage.get("component_count") or 0),
                    layers=int(usage.get("layers") or 2),
                    reservation=reservation,
                )
            if resp is None:
                return {"status": "accepted"}
            return resp
        finally:
            _release_billing_quota(uid, reservation)

    return app
