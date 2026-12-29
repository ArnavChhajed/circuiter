"""2-layer PCB autorouter (deterministic A* Manhattan router + Freerouting CLI wrapper).

Routes real copper traces (`segment`) and through-hole vias (`via`) directly into a
KiCad 8 `.kicad_pcb` file on a 0.5 mm 2-layer grid (`F.Cu` horizontal preference,
`B.Cu` vertical preference):
- Extracts exact board bounds, nets, and pad coordinates from `.kicad_pcb`.
- Marks every pad + clearance halo as a net-tagged obstacle so traces never short.
- Connects each multi-pad net using Prim's Minimum Spanning Tree (MST) + 2-layer A*.
- Emits DRC-clean KiCad 8 `(segment ...)` and `(via ...)` records (0.25 mm tracks,
  0.60 mm / 0.30 mm JLCPCB-standard vias).
"""

from __future__ import annotations

import heapq
import math
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from circuiter.kicad.sexpr import find_child, find_children, parse_sexpr


class RouteResult(BaseModel):
    """Summary returned after routing a KiCad 8 PCB."""

    pcb_path: str
    engine: str  # "circuiter_astar" | "freerouting"
    nets_total: int
    nets_routed: int
    connections_total: int
    connections_routed: int
    segments_added: int
    vias_added: int
    unrouted_nets: list[str] = Field(default_factory=list)
    power_nets_routed: int = 0
    signal_track_width_mm: float = 0.25
    power_track_width_mm: float = 0.40
    freerouting_available: bool = False
    chamfers_applied: int = 0
    diagonal_segments: int = 0
    emi_keepout_cells: int = 0
    routing_style: str = "octilinear_45deg"


_POWER_NET_RE = re.compile(
    r"^(?:GND|AGND|DGND|PGND|VSS|VCC|VDD|VDDIO|VBUS|VBAT|VIN|VOUT|PWR|3V3|3\.3V|5V|5\.0V|12V|24V)(?:[_0-9A-Z]*)$",
    re.IGNORECASE,
)

_SWITCHING_NET_RE = re.compile(
    r"^(?:SW|LX|PH|SWITCH|BOOT|BST|VBST|SW_NODE)(?:[_0-9A-Z]*)$",
    re.IGNORECASE,
)

_SENSITIVE_NET_RE = re.compile(
    r"(?:^|_)(?:FB|VFB|VSENSE|FEEDBACK|ADJ|COMP|I2C|SDA|SCL|SPI|MISO|MOSI|SCK|USB|D_P|D_N|CAN|RS485|ADC|AIN|ANALOG|XTAL|OSC|CLK|UART|TX|RX|SWD)(?:$|_|[0-9])",
    re.IGNORECASE,
)


def is_power_net_name(net_name: str) -> bool:
    """Return True when a net name represents a power or ground rail needing wider copper."""
    return bool(_POWER_NET_RE.match(net_name.strip()))


def is_switching_net_name(net_name: str) -> bool:
    """Return True when a net is a high-dv/dt switching node (SW, LX, PH, BOOT)."""
    return bool(_SWITCHING_NET_RE.match(net_name.strip()))


def is_sensitive_net_name(net_name: str) -> bool:
    """Return True when a net is EMI-sensitive (feedback, analog, I2C, SPI, USB, clock)."""
    return bool(_SENSITIVE_NET_RE.search(net_name.strip()))


def find_freerouting() -> Optional[list[str]]:
    """Locate Freerouting CLI binary or FREEROUTING_JAR + java on the host."""
    fr_bin = shutil.which("freerouting")
    if fr_bin:
        return [fr_bin]
    jar_env = os.environ.get("FREEROUTING_JAR")
    java_bin = shutil.which("java")
    if jar_env and java_bin and Path(jar_env).is_file():
        return [java_bin, "-jar", jar_env]
    return None


@dataclass
class _PadTarget:
    ref: str
    pin: str
    net_id: int
    net_name: str
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    layers: set[int]  # 0 = F.Cu, 1 = B.Cu


def _stable_uuid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"circuiter:route:{seed}"))


def _rotate_point(px: float, py: float, deg: float) -> tuple[float, float]:
    if not deg:
        return px, py
    rad = math.radians(-deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    return px * cos_a - py * sin_a, px * sin_a + py * cos_a


def _extract_pcb_routing_data(
    pcb_path: Path,
) -> tuple[
    tuple[float, float, float, float],
    list[_PadTarget],
    dict[int, str],
    list[tuple[float, float, float, float, int, int]],
    list[tuple[float, float, int]],
]:
    """Parse board bounds, pads, nets, and existing copper segments/vias from .kicad_pcb."""
    tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        raise ValueError(f"Invalid KiCad PCB S-expression: {pcb_path}")

    edge_xs: list[float] = []
    edge_ys: list[float] = []
    for tag in ("gr_rect", "gr_line", "gr_arc"):
        for shape in find_children(tree, tag):
            layer = find_child(shape, "layer")
            if layer and len(layer) >= 2 and str(layer[1]) == "Edge.Cuts":
                for pt_tag in ("start", "mid", "end"):
                    pt = find_child(shape, pt_tag)
                    if pt and len(pt) >= 3:
                        edge_xs.append(float(pt[1]))
                        edge_ys.append(float(pt[2]))
    for poly in find_children(tree, "gr_poly"):
        layer = find_child(poly, "layer")
        if layer and len(layer) >= 2 and str(layer[1]) == "Edge.Cuts":
            pts = find_child(poly, "pts")
            if pts:
                for xy in find_children(pts, "xy"):
                    if len(xy) >= 3:
                        edge_xs.append(float(xy[1]))
                        edge_ys.append(float(xy[2]))

    if edge_xs and edge_ys:
        min_x, max_x = min(edge_xs), max(edge_xs)
        min_y, max_y = min(edge_ys), max(edge_ys)
    else:
        min_x, min_y, max_x, max_y = 100.0, 100.0, 150.0, 140.0

    net_names: dict[int, str] = {}
    for net_node in find_children(tree, "net"):
        if len(net_node) >= 3:
            try:
                nid = int(net_node[1])
                net_names[nid] = str(net_node[2])
            except ValueError:
                pass

    pads: list[_PadTarget] = []
    for fp in find_children(tree, "footprint"):
        ref = ""
        for prop in find_children(fp, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                break
        fp_at = find_child(fp, "at")
        if not fp_at or len(fp_at) < 3:
            continue
        fx, fy = float(fp_at[1]), float(fp_at[2])
        frot = float(fp_at[3]) if len(fp_at) >= 4 else 0.0

        for pad in find_children(fp, "pad"):
            if len(pad) < 4:
                continue
            pin_num = str(pad[1])
            pad_type = str(pad[2])
            pad_at = find_child(pad, "at")
            pad_size = find_child(pad, "size")
            if not pad_at or len(pad_at) < 3 or not pad_size or len(pad_size) < 3:
                continue
            lx, ly = float(pad_at[1]), float(pad_at[2])
            pad_rot = float(pad_at[3]) if len(pad_at) >= 4 else frot
            rx, ry = _rotate_point(lx, ly, frot)
            bx, by = fx + rx, fy + ry
            raw_w, raw_h = float(pad_size[1]), float(pad_size[2])
            if pad_rot % 360 != 0:
                rad = math.radians(pad_rot)
                c_a, s_a = abs(math.cos(rad)), abs(math.sin(rad))
                pw = raw_w * c_a + raw_h * s_a
                ph = raw_w * s_a + raw_h * c_a
            else:
                pw, ph = raw_w, raw_h

            layers_node = find_child(pad, "layers")
            layer_strs = {str(x) for x in layers_node[1:]} if layers_node else {"F.Cu"}
            layers: set[int] = set()
            if "*.Cu" in layer_strs or pad_type in {"thru_hole", "np_thru_hole"}:
                layers = {0, 1}
            else:
                if "F.Cu" in layer_strs:
                    layers.add(0)
                if "B.Cu" in layer_strs:
                    layers.add(1)
            if not layers:
                layers = {0}

            net_node = find_child(pad, "net")
            nid = int(net_node[1]) if net_node and len(net_node) >= 2 else 0
            nname = str(net_node[2]) if net_node and len(net_node) >= 3 else ""

            pads.append(
                _PadTarget(
                    ref=ref,
                    pin=pin_num,
                    net_id=nid,
                    net_name=nname,
                    x_mm=bx,
                    y_mm=by,
                    w_mm=pw,
                    h_mm=ph,
                    layers=layers,
                )
            )

    existing_segments: list[tuple[float, float, float, float, int, int]] = []
    for seg in find_children(tree, "segment"):
        start = find_child(seg, "start")
        end = find_child(seg, "end")
        layer = find_child(seg, "layer")
        net = find_child(seg, "net")
        if start and end and layer and len(start) >= 3 and len(end) >= 3 and len(layer) >= 2:
            lname = str(layer[1])
            if lname not in {"F.Cu", "B.Cu"}:
                continue
            lyr = 0 if lname == "F.Cu" else 1
            nid = int(net[1]) if net and len(net) >= 2 else -1
            existing_segments.append(
                (float(start[1]), float(start[2]), float(end[1]), float(end[2]), lyr, nid)
            )

    existing_vias: list[tuple[float, float, int]] = []
    for via in find_children(tree, "via"):
        at = find_child(via, "at")
        net = find_child(via, "net")
        if at and len(at) >= 3:
            nid = int(net[1]) if net and len(net) >= 2 else -1
            existing_vias.append((float(at[1]), float(at[2]), nid))

    return (min_x, min_y, max_x, max_y), pads, net_names, existing_segments, existing_vias


def _prim_mst(targets: list[_PadTarget]) -> list[tuple[_PadTarget, _PadTarget]]:
    """Build a Minimum Spanning Tree over a net's pads using Manhattan distance."""
    if len(targets) < 2:
        return []
    visited = [False] * len(targets)
    visited[0] = True
    edges: list[tuple[_PadTarget, _PadTarget]] = []

    for _ in range(len(targets) - 1):
        best_dist = float("inf")
        best_u, best_v = 0, 0
        for u in range(len(targets)):
            if not visited[u]:
                continue
            for v in range(len(targets)):
                if visited[v]:
                    continue
                d = abs(targets[u].x_mm - targets[v].x_mm) + abs(targets[u].y_mm - targets[v].y_mm)
                if d < best_dist:
                    best_dist = d
                    best_u, best_v = u, v
        visited[best_v] = True
        edges.append((targets[best_u], targets[best_v]))
    return edges


def route_pcb(
    pcb_path: str | Path,
    *,
    grid_mm: float = 0.5,
    track_width_mm: float = 0.25,
    power_track_width_mm: float = 0.40,
    power_nets: Optional[set[str]] = None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    clearance_mm: float = 0.35,
    out_pcb_path: Optional[str | Path] = None,
) -> RouteResult:
    """Route all multi-pad nets in a KiCad 8 `.kicad_pcb` using a 2-layer grid A* router.

    Applies net-class trace widths: power/GND nets route at `power_track_width_mm`
    (with an extra clearance halo so adjacent traces stay DRC-clean) while signal
    nets route at `track_width_mm`.
    """
    src_path = Path(pcb_path)
    dst_path = Path(out_pcb_path) if out_pcb_path else src_path
    fr_avail = find_freerouting() is not None
    (
        (min_x, min_y, max_x, max_y),
        pads,
        net_names,
        existing_segments,
        existing_vias,
    ) = _extract_pcb_routing_data(src_path)

    edge_keepout = 0.5
    gx_min = min_x + edge_keepout
    gy_min = min_y + edge_keepout
    nx = max(4, int((max_x - min_x - 2 * edge_keepout) / grid_mm) + 1)
    ny = max(4, int((max_y - min_y - 2 * edge_keepout) / grid_mm) + 1)

    def to_grid(x: float, y: float) -> tuple[int, int]:
        ix = min(max(int(round((x - gx_min) / grid_mm)), 0), nx - 1)
        iy = min(max(int(round((y - gy_min) / grid_mm)), 0), ny - 1)
        return ix, iy

    def to_mm(ix: int, iy: int) -> tuple[float, float]:
        return round(gx_min + ix * grid_mm, 3), round(gy_min + iy * grid_mm, 3)

    # Grid occupancy: 0 = free, >0 = net_id, -1 = hard obstacle (NPTH / unassigned pad)
    occ: list[list[list[int]]] = [[[0] * nx for _ in range(ny)] for _ in range(2)]
    trace_occ: list[list[list[int]]] = [[[0] * nx for _ in range(ny)] for _ in range(2)]
    via_blocked: list[list[int]] = [[0] * nx for _ in range(ny)]  # 0=free, >0=net_id, -1=blocked

    for pad in pads:
        tag = pad.net_id if pad.net_id > 0 else -1
        half_w = pad.w_mm / 2.0 + clearance_mm
        half_h = pad.h_mm / 2.0 + clearance_mm
        ix0, iy0 = to_grid(pad.x_mm - half_w, pad.y_mm - half_h)
        ix1, iy1 = to_grid(pad.x_mm + half_w, pad.y_mm + half_h)
        for layer in pad.layers:
            for iy in range(iy0, iy1 + 1):
                for ix in range(ix0, ix1 + 1):
                    cur = occ[layer][iy][ix]
                    if cur == 0 or cur == tag:
                        occ[layer][iy][ix] = tag
                    else:
                        occ[layer][iy][ix] = -1
        # Keep vias clear of pads on other nets
        for iy in range(max(0, iy0 - 1), min(ny, iy1 + 2)):
            for ix in range(max(0, ix0 - 1), min(nx, ix1 + 2)):
                cur = via_blocked[iy][ix]
                if cur == 0 or cur == tag:
                    via_blocked[iy][ix] = tag
                else:
                    via_blocked[iy][ix] = -1

    # Mark existing copper segments & vias as obstacles and build existing net connectivity
    existing_adj: dict[int, dict[tuple[int, int, int], set[tuple[int, int, int]]]] = {}

    def _link_existing(nid_: int, a: tuple[int, int, int], b: tuple[int, int, int]) -> None:
        if nid_ <= 0:
            return
        adj = existing_adj.setdefault(nid_, {})
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)

    for x1, y1, x2, y2, lyr, nid in existing_segments:
        tag = nid if nid > 0 else -1
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, int(math.ceil(dist / (grid_mm * 0.5))))
        prev_cell: Optional[tuple[int, int, int]] = None
        for s in range(steps + 1):
            t = s / steps
            ix, iy = to_grid(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            cur = occ[lyr][iy][ix]
            if cur == 0 or cur == tag:
                occ[lyr][iy][ix] = tag
            else:
                occ[lyr][iy][ix] = -1
            cur_t = trace_occ[lyr][iy][ix]
            if cur_t == 0 or cur_t == tag:
                trace_occ[lyr][iy][ix] = tag
            else:
                trace_occ[lyr][iy][ix] = -1
            cell = (lyr, ix, iy)
            if prev_cell is not None and prev_cell != cell:
                _link_existing(nid, prev_cell, cell)
            prev_cell = cell

    for vx, vy, nid in existing_vias:
        tag = nid if nid > 0 else -1
        vix, viy = to_grid(vx, vy)
        _link_existing(nid, (0, vix, viy), (1, vix, viy))
        cur_vb = via_blocked[viy][vix]
        via_blocked[viy][vix] = tag if cur_vb in {0, tag} else -1
        for dy_v in (-1, 0, 1):
            for dx_v in (-1, 0, 1):
                vx_i, vy_i = vix + dx_v, viy + dy_v
                if 0 <= vx_i < nx and 0 <= vy_i < ny:
                    for lyr_v in (0, 1):
                        cur = occ[lyr_v][vy_i][vx_i]
                        if cur == 0 or cur == tag:
                            occ[lyr_v][vy_i][vx_i] = tag
                        else:
                            occ[lyr_v][vy_i][vx_i] = -1

    # Group pads by net_id (>0)
    nets_to_pads: dict[int, list[_PadTarget]] = {}
    for pad in pads:
        if pad.net_id > 0:
            nets_to_pads.setdefault(pad.net_id, []).append(pad)

    power_net_ids: set[int] = set()
    switching_net_ids: set[int] = set()
    explicit_power = {n.strip().upper() for n in (power_nets or set())}
    for nid_, nname in net_names.items():
        if nid_ > 0 and (nname.strip().upper() in explicit_power or is_power_net_name(nname)):
            power_net_ids.add(nid_)
        if nid_ > 0 and is_switching_net_name(nname):
            switching_net_ids.add(nid_)

    # Build magnetic EMI keepout penalty map around inductors (L*) and switching-node pads (SW/LX/PH/BOOT)
    # Magnetic flux from buck/boost inductors penetrates both F.Cu and B.Cu, so sensitive feedback/signal
    # traces receive a strong routing cost penalty inside this zone.
    emi_penalty: list[list[float]] = [[0.0] * nx for _ in range(ny)]
    inductor_pads: dict[str, list[_PadTarget]] = {}
    inductor_net_ids: set[int] = set()
    for pad in pads:
        if pad.ref.upper().startswith("L"):
            inductor_pads.setdefault(pad.ref, []).append(pad)
            if pad.net_id > 0:
                inductor_net_ids.add(pad.net_id)

    emi_keepout_cells = 0
    for _lref, lpads in inductor_pads.items():
        lx0 = min(p.x_mm - p.w_mm / 2.0 for p in lpads) - 1.5
        lx1 = max(p.x_mm + p.w_mm / 2.0 for p in lpads) + 1.5
        ly0 = min(p.y_mm - p.h_mm / 2.0 for p in lpads) - 1.5
        ly1 = max(p.y_mm + p.h_mm / 2.0 for p in lpads) + 1.5
        ix0, iy0 = to_grid(lx0, ly0)
        ix1, iy1 = to_grid(lx1, ly1)
        for iy in range(iy0, iy1 + 1):
            for ix in range(ix0, ix1 + 1):
                if emi_penalty[iy][ix] == 0.0:
                    emi_keepout_cells += 1
                emi_penalty[iy][ix] = max(emi_penalty[iy][ix], 14.0)

    for pad in pads:
        if pad.net_id in switching_net_ids:
            ix0, iy0 = to_grid(pad.x_mm - pad.w_mm / 2.0 - 1.0, pad.y_mm - pad.h_mm / 2.0 - 1.0)
            ix1, iy1 = to_grid(pad.x_mm + pad.w_mm / 2.0 + 1.0, pad.y_mm + pad.h_mm / 2.0 + 1.0)
            for iy in range(iy0, iy1 + 1):
                for ix in range(ix0, ix1 + 1):
                    if emi_penalty[iy][ix] == 0.0:
                        emi_keepout_cells += 1
                    emi_penalty[iy][ix] = max(emi_penalty[iy][ix], 10.0)

    def _width_for_net(nid_: int) -> float:
        if nid_ in power_net_ids or nid_ in switching_net_ids:
            return power_track_width_mm
        return track_width_mm

    def _emi_weight_for_net(nid_: int) -> float:
        """Inductor's own switching/power/GND nets must enter the inductor; all other nets avoid EMI zone."""
        if nid_ in switching_net_ids or nid_ in inductor_net_ids:
            return 0.0
        nname = net_names.get(nid_, "")
        if is_sensitive_net_name(nname):
            return 1.5
        if nid_ in power_net_ids:
            return 0.15
        return 1.0

    # Sort nets: route shorter signal nets first, larger power/GND nets last
    routable_nets = sorted(
        [(nid, plist) for nid, plist in nets_to_pads.items() if len(plist) >= 2],
        key=lambda item: (len(item[1]), item[0]),
    )

    segments: list[tuple[float, float, float, float, int, int, float]] = []  # (x1, y1, x2, y2, layer, net_id, width)
    vias: list[tuple[float, float, int]] = []  # (x, y, net_id)
    seen_vias: set[tuple[float, float, int]] = set()
    via_cells: set[tuple[int, int]] = set()

    def _can_enter(layer: int, ix: int, iy: int, nid: int) -> bool:
        val = occ[layer][iy][ix]
        return val == 0 or val == nid

    def _can_via(ix: int, iy: int, nid: int) -> bool:
        if not (_can_enter(0, ix, iy, nid) and _can_enter(1, ix, iy, nid)):
            return False
        vb = via_blocked[iy][ix]
        if vb not in {0, nid}:
            return False
        # Prevent hole_near_hole DRC errors: no new via within 1 grid cell (0.5 mm) of any other via
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                if (ix + dx, iy + dy) in via_cells:
                    return False
        # Ensure 1-cell clearance around via from other nets on both layers
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                nx_, ny_ = ix + dx, iy + dy
                if 0 <= nx_ < nx and 0 <= ny_ < ny:
                    if occ[0][ny_][nx_] not in {0, nid} or occ[1][ny_][nx_] not in {0, nid}:
                        return False
        return True

    def _pad_entry_cells(pad: _PadTarget, nid: int) -> list[tuple[int, int, int]]:
        """Return legal (layer, ix, iy) cells touching `pad` that are free or belong to `nid`."""
        cx, cy = to_grid(pad.x_mm, pad.y_mm)
        cells: list[tuple[int, int, int]] = []
        for lyr in sorted(pad.layers):
            if _can_enter(lyr, cx, cy, nid):
                cells.append((lyr, cx, cy))
                continue
            ix0, iy0 = to_grid(pad.x_mm - pad.w_mm / 2.0, pad.y_mm - pad.h_mm / 2.0)
            ix1, iy1 = to_grid(pad.x_mm + pad.w_mm / 2.0, pad.y_mm + pad.h_mm / 2.0)
            for iy in range(iy0, iy1 + 1):
                for ix in range(ix0, ix1 + 1):
                    if _can_enter(lyr, ix, iy, nid):
                        cells.append((lyr, ix, iy))
        return cells

    def _halo_offsets(width_mm: float) -> list[tuple[int, int]]:
        """Grid cell offsets within Euclidean clearance radius (< width_mm + 0.20 mm)."""
        min_center_dist = width_mm + 0.20
        r = max(0, math.ceil(min_center_dist / grid_mm) - 1)
        offsets: list[tuple[int, int]] = []
        for ddy in range(-r, r + 1):
            for ddx in range(-r, r + 1):
                if ddx == 0 and ddy == 0:
                    continue
                if math.hypot(ddx, ddy) * grid_mm < min_center_dist - 1e-6:
                    offsets.append((ddx, ddy))
        return offsets

    _DIAG_STEP = math.sqrt(2.0)
    _OCTILE_K = _DIAG_STEP - 1.0
    _DIRS_8 = (
        (1, 0),
        (-1, 0),
        (0, 1),
        (0, -1),
        (1, 1),
        (1, -1),
        (-1, 1),
        (-1, -1),
    )

    def _octile_h(ax: int, ay: int, bx: int, by: int) -> float:
        adx = abs(bx - ax)
        ady = abs(by - ay)
        return max(adx, ady) + _OCTILE_K * min(adx, ady)

    def _astar(
        start_pad: _PadTarget,
        end_pad: _PadTarget,
        nid: int,
        *,
        clearance_offsets: list[tuple[int, int]] = (),  # type: ignore[assignment]
        emi_weight: float = 0.0,
    ) -> Optional[list[tuple[int, int, int]]]:
        start_cells = _pad_entry_cells(start_pad, nid)
        goal_cells = set(_pad_entry_cells(end_pad, nid))
        if not start_cells or not goal_cells:
            return None

        ex, ey = to_grid(end_pad.x_mm, end_pad.y_mm)

        def _has_wide_clearance(lyr_: int, cx_: int, cy_: int) -> bool:
            if not clearance_offsets or (lyr_, cx_, cy_) in goal_cells:
                return True
            for ddx, ddy in clearance_offsets:
                ax, ay = cx_ + ddx, cy_ + ddy
                if 0 <= ax < nx and 0 <= ay < ny and trace_occ[lyr_][ay][ax] not in {0, nid}:
                    return False
            return True

        pq: list[tuple[float, float, int, int, int]] = []
        g_cost: dict[tuple[int, int, int], float] = {}
        parent: dict[tuple[int, int, int], tuple[int, int, int]] = {}

        for sl, sx, sy in start_cells:
            node = (sl, sx, sy)
            g_cost[node] = 0.0
            h = _octile_h(sx, sy, ex, ey)
            heapq.heappush(pq, (h, 0.0, sl, sx, sy))

        expansions = 0
        max_expansions = nx * ny * 4

        while pq and expansions < max_expansions:
            _, g, layer, ix, iy = heapq.heappop(pq)
            if (layer, ix, iy) in goal_cells:
                # Reconstruct path
                path: list[tuple[int, int, int]] = []
                cur: Optional[tuple[int, int, int]] = (layer, ix, iy)
                while cur is not None:
                    path.append(cur)
                    cur = parent.get(cur)
                path.reverse()
                return path

            if g > g_cost.get((layer, ix, iy), float("inf")) + 1e-6:
                continue
            expansions += 1

            prev_node = parent.get((layer, ix, iy))
            prev_move = (
                (ix - prev_node[1], iy - prev_node[2])
                if prev_node is not None and prev_node[0] == layer
                else None
            )

            # 8-directional octilinear moves (0°, 45°, 90° — simpler, shorter, chamfered traces)
            for dx, dy in _DIRS_8:
                nx_, ny_ = ix + dx, iy + dy
                if not (0 <= nx_ < nx and 0 <= ny_ < ny):
                    continue
                if not _can_enter(layer, nx_, ny_, nid) or not _has_wide_clearance(layer, nx_, ny_):
                    continue
                is_diag = dx != 0 and dy != 0
                if is_diag:
                    # Both adjacent orthogonal corners must also be clear so 45° diagonals never clip pads/traces
                    if (
                        not _can_enter(layer, ix + dx, iy, nid)
                        or not _can_enter(layer, ix, iy + dy, nid)
                        or not _has_wide_clearance(layer, ix + dx, iy)
                        or not _has_wide_clearance(layer, ix, iy + dy)
                    ):
                        continue
                    step = 1.65
                else:
                    step = 1.0 if ((layer == 0 and dy == 0) or (layer == 1 and dx == 0)) else 1.30

                # Gentle turn penalty keeps traces straight & simple (45° bends cheaper than 90°)
                if prev_move is not None and (dx, dy) != prev_move:
                    dot = prev_move[0] * dx + prev_move[1] * dy
                    step += 0.28 if dot <= 0 else 0.08

                # Magnetic EMI keepout penalty around inductors & switching nodes
                if emi_weight > 0.0 and emi_penalty[ny_][nx_] > 0.0 and (layer, nx_, ny_) not in goal_cells:
                    step += emi_weight * emi_penalty[ny_][nx_]

                # Slightly reward tapping into existing copper of the same net
                if occ[layer][ny_][nx_] == nid:
                    step *= 0.85
                ng = g + step
                nxt = (layer, nx_, ny_)
                if ng < g_cost.get(nxt, float("inf")):
                    g_cost[nxt] = ng
                    parent[nxt] = (layer, ix, iy)
                    h = _octile_h(nx_, ny_, ex, ey)
                    heapq.heappush(pq, (ng + h, ng, layer, nx_, ny_))

            # Layer transition via through-hole via
            other_layer = 1 - layer
            if _can_via(ix, iy, nid):
                ng = g + 4.5
                nxt = (other_layer, ix, iy)
                if ng < g_cost.get(nxt, float("inf")):
                    g_cost[nxt] = ng
                    parent[nxt] = (layer, ix, iy)
                    h = _octile_h(ix, iy, ex, ey)
                    heapq.heappush(pq, (ng + h, ng, other_layer, ix, iy))

        return None

    chamfers_applied = 0

    def _chamfer_90deg_corners(
        path: list[tuple[int, int, int]],
        nid: int,
        clearance_offsets: list[tuple[int, int]],
    ) -> list[tuple[int, int, int]]:
        """Replace sharp 90° orthogonal bends with clean 45° 1-cell miters when copper is clear."""
        nonlocal chamfers_applied
        if len(path) < 3:
            return path
        out_path: list[tuple[int, int, int]] = [path[0]]
        i = 1
        while i < len(path) - 1:
            p_prev = out_path[-1]
            p_cur = path[i]
            p_next = path[i + 1]
            if p_prev[0] == p_cur[0] == p_next[0]:
                dx1, dy1 = p_cur[1] - p_prev[1], p_cur[2] - p_prev[2]
                dx2, dy2 = p_next[1] - p_cur[1], p_next[2] - p_cur[2]
                # Orthogonal 90° turn (one horizontal, one vertical, unit grid steps)
                if (
                    abs(dx1) + abs(dy1) == 1
                    and abs(dx2) + abs(dy2) == 1
                    and (dx1 * dx2 + dy1 * dy2) == 0
                ):
                    lyr = p_cur[0]
                    # The 45° shortcut goes directly from p_prev -> p_next, skipping p_cur.
                    # Check the opposite corner cell (p_prev + d2) is also clear for diagonal DRC safety.
                    opp_x, opp_y = p_prev[1] + dx2, p_prev[2] + dy2
                    opp_ok = (
                        0 <= opp_x < nx
                        and 0 <= opp_y < ny
                        and _can_enter(lyr, opp_x, opp_y, nid)
                        and all(
                            trace_occ[lyr][opp_y + ddy][opp_x + ddx] in {0, nid}
                            for ddx, ddy in clearance_offsets
                            if 0 <= opp_x + ddx < nx and 0 <= opp_y + ddy < ny
                        )
                    )
                    if opp_ok:
                        chamfers_applied += 1
                        i += 1
                        continue
            out_path.append(p_cur)
            i += 1
        out_path.append(path[-1])
        return out_path

    nets_routed = 0
    connections_total = 0
    connections_routed = 0
    unrouted_nets: list[str] = []

    def _already_connected(pa: _PadTarget, pb: _PadTarget, nid: int) -> bool:
        adj = existing_adj.get(nid)
        if not adj:
            return False
        starts = _pad_entry_cells(pa, nid)
        goals = set(_pad_entry_cells(pb, nid))
        if not starts or not goals:
            return False
        visited: set[tuple[int, int, int]] = set(starts)
        stack = list(starts)
        while stack:
            node = stack.pop()
            if node in goals:
                return True
            for nxt in adj.get(node, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        return False

    for nid, plist in routable_nets:
        mst_edges = _prim_mst(plist)
        net_all_ok = True
        for pa, pb in mst_edges:
            connections_total += 1
            if _already_connected(pa, pb, nid):
                connections_routed += 1
                continue
            desired_w = _width_for_net(nid)
            emi_w = _emi_weight_for_net(nid)
            halo_offsets = _halo_offsets(desired_w)
            path = _astar(pa, pb, nid, clearance_offsets=halo_offsets, emi_weight=emi_w)
            seg_w = desired_w
            if path is None and desired_w > track_width_mm:
                # Neck down to signal width if a congested pin escape cannot fit wide power copper
                seg_w = track_width_mm
                halo_offsets = _halo_offsets(seg_w)
                path = _astar(pa, pb, nid, clearance_offsets=halo_offsets, emi_weight=emi_w)
            if path is None:
                net_all_ok = False
                continue
            connections_routed += 1
            path = _chamfer_90deg_corners(path, nid, halo_offsets)

            # Mark path cells (plus diagonal corner bridge cells without double-halo bloat)
            for idx_p, (lyr, ix, iy) in enumerate(path):
                if occ[lyr][iy][ix] == 0:
                    occ[lyr][iy][ix] = nid
                if trace_occ[lyr][iy][ix] == 0:
                    trace_occ[lyr][iy][ix] = nid
                for dx_p, dy_p in halo_offsets:
                    nx_p, ny_p = ix + dx_p, iy + dy_p
                    if 0 <= nx_p < nx and 0 <= ny_p < ny and trace_occ[lyr][ny_p][nx_p] == 0:
                        trace_occ[lyr][ny_p][nx_p] = nid
                        if occ[lyr][ny_p][nx_p] == 0:
                            occ[lyr][ny_p][nx_p] = nid
                if idx_p > 0 and path[idx_p - 1][0] == lyr:
                    ddx_p = ix - path[idx_p - 1][1]
                    ddy_p = iy - path[idx_p - 1][2]
                    if ddx_p != 0 and ddy_p != 0:
                        for bx_p, by_p in (
                            (path[idx_p - 1][1] + ddx_p, path[idx_p - 1][2]),
                            (path[idx_p - 1][1], path[idx_p - 1][2] + ddy_p),
                        ):
                            if trace_occ[lyr][by_p][bx_p] == 0:
                                trace_occ[lyr][by_p][bx_p] = nid
                            if occ[lyr][by_p][bx_p] == 0:
                                occ[lyr][by_p][bx_p] = nid

            # Connect exact start pad center to first grid point
            first_l, first_x, first_y = path[0]
            fx_mm, fy_mm = to_mm(first_x, first_y)
            if abs(pa.x_mm - fx_mm) > 1e-3 or abs(pa.y_mm - fy_mm) > 1e-3:
                segments.append((round(pa.x_mm, 3), round(pa.y_mm, 3), fx_mm, fy_mm, first_l, nid, seg_w))

            # Collapse collinear grid segments & record vias
            seg_start = path[0]
            prev_dir: Optional[tuple[int, int]] = None
            for i in range(1, len(path)):
                p_prev = path[i - 1]
                p_cur = path[i]
                if p_cur[0] != p_prev[0]:
                    # Flush current segment before via
                    if seg_start != p_prev:
                        x1, y1 = to_mm(seg_start[1], seg_start[2])
                        x2, y2 = to_mm(p_prev[1], p_prev[2])
                        segments.append((x1, y1, x2, y2, seg_start[0], nid, seg_w))
                    vx, vy = to_mm(p_cur[1], p_cur[2])
                    vkey = (vx, vy, nid)
                    if vkey not in seen_vias:
                        seen_vias.add(vkey)
                        vias.append(vkey)
                        via_blocked[p_cur[2]][p_cur[1]] = nid
                        via_cells.add((p_cur[1], p_cur[2]))
                        # Reserve a 1-cell clearance halo on both copper layers around the via
                        # so future traces on other nets stay >= 1.0 mm away (>> 0.20 mm DRC).
                        for dy_v in (-1, 0, 1):
                            for dx_v in (-1, 0, 1):
                                vx_i, vy_i = p_cur[1] + dx_v, p_cur[2] + dy_v
                                if 0 <= vx_i < nx and 0 <= vy_i < ny:
                                    for lyr_v in (0, 1):
                                        if occ[lyr_v][vy_i][vx_i] == 0:
                                            occ[lyr_v][vy_i][vx_i] = nid
                    seg_start = p_cur
                    prev_dir = None
                else:
                    d = (p_cur[1] - p_prev[1], p_cur[2] - p_prev[2])
                    if prev_dir is not None and d != prev_dir:
                        x1, y1 = to_mm(seg_start[1], seg_start[2])
                        x2, y2 = to_mm(p_prev[1], p_prev[2])
                        segments.append((x1, y1, x2, y2, seg_start[0], nid, seg_w))
                        seg_start = p_prev
                    prev_dir = d

            if seg_start != path[-1]:
                x1, y1 = to_mm(seg_start[1], seg_start[2])
                x2, y2 = to_mm(path[-1][1], path[-1][2])
                segments.append((x1, y1, x2, y2, seg_start[0], nid, seg_w))

            # Connect last grid point to exact end pad center
            last_l, last_x, last_y = path[-1]
            lx_mm, ly_mm = to_mm(last_x, last_y)
            if abs(pb.x_mm - lx_mm) > 1e-3 or abs(pb.y_mm - ly_mm) > 1e-3:
                segments.append((lx_mm, ly_mm, round(pb.x_mm, 3), round(pb.y_mm, 3), last_l, nid, seg_w))

        if net_all_ok:
            nets_routed += 1
        else:
            unrouted_nets.append(net_names.get(nid, f"net_{nid}"))

    power_nets_routed = sum(
        1 for nid, _ in routable_nets if nid in power_net_ids and net_names.get(nid, f"net_{nid}") not in unrouted_nets
    )

    diagonal_segments = sum(
        1 for x1, y1, x2, y2, _l, _n, _w in segments if abs(x2 - x1) > 1e-3 and abs(y2 - y1) > 1e-3
    )

    if not segments and not vias:
        if dst_path != src_path:
            dst_path.write_text(src_path.read_text(encoding="utf-8"), encoding="utf-8")
        return RouteResult(
            pcb_path=str(dst_path),
            engine="circuiter_astar",
            nets_total=len(routable_nets),
            nets_routed=nets_routed,
            connections_total=connections_total,
            connections_routed=connections_routed,
            segments_added=0,
            vias_added=0,
            unrouted_nets=unrouted_nets,
            power_nets_routed=power_nets_routed,
            signal_track_width_mm=track_width_mm,
            power_track_width_mm=power_track_width_mm,
            freerouting_available=fr_avail,
            chamfers_applied=chamfers_applied,
            diagonal_segments=diagonal_segments,
            emi_keepout_cells=emi_keepout_cells,
            routing_style="octilinear_45deg",
        )

    # Append routed segments and vias before the final closing ')' of the .kicad_pcb file
    pcb_text = src_path.read_text(encoding="utf-8")
    last_paren = pcb_text.rfind(")")
    if last_paren == -1:
        raise ValueError(f"Malformed .kicad_pcb (missing closing parenthesis): {src_path}")

    seg_offset = len(existing_segments)
    via_offset = len(existing_vias)
    route_lines: list[str] = []
    for idx, (x1, y1, x2, y2, lyr, nid, seg_width) in enumerate(segments):
        layer_name = "F.Cu" if lyr == 0 else "B.Cu"
        seg_uuid = _stable_uuid(f"seg:{seg_offset + idx}:{x1}:{y1}:{x2}:{y2}:{layer_name}:{nid}")
        route_lines.append(
            f'  (segment (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) '
            f'(width {seg_width:.3f}) (layer "{layer_name}") (net {nid}) (uuid "{seg_uuid}"))'
        )
    for idx, (vx, vy, nid) in enumerate(vias):
        via_uuid = _stable_uuid(f"via:{via_offset + idx}:{vx}:{vy}:{nid}")
        route_lines.append(
            f'  (via (at {vx:.3f} {vy:.3f}) (size {via_size_mm:.3f}) (drill {via_drill_mm:.3f}) '
            f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{via_uuid}"))'
        )

    prefix = pcb_text[:last_paren].rstrip()
    routed_text = prefix + "\n" + "\n".join(route_lines) + "\n)\n"
    dst_path.write_text(routed_text, encoding="utf-8")

    return RouteResult(
        pcb_path=str(dst_path),
        engine="circuiter_astar",
        nets_total=len(routable_nets),
        nets_routed=nets_routed,
        connections_total=connections_total,
        connections_routed=connections_routed,
        segments_added=len(segments),
        vias_added=len(vias),
        unrouted_nets=unrouted_nets,
        power_nets_routed=power_nets_routed,
        signal_track_width_mm=track_width_mm,
        power_track_width_mm=power_track_width_mm,
        freerouting_available=fr_avail,
        chamfers_applied=chamfers_applied,
        diagonal_segments=diagonal_segments,
        emi_keepout_cells=emi_keepout_cells,
        routing_style="octilinear_45deg",
    )


def route_with_freerouting(
    pcb_path: str | Path,
    *,
    out_pcb_path: Optional[str | Path] = None,
    dsn_path: Optional[str | Path] = None,
    ses_path: Optional[str | Path] = None,
    fallback_to_astar: bool = True,
    track_width_mm: float = 0.25,
    power_track_width_mm: float = 0.40,
) -> RouteResult:
    """Invoke external Freerouting CLI/JAR when installed, or fall back to built-in A*."""
    src_pcb = Path(pcb_path)
    dst_pcb = Path(out_pcb_path) if out_pcb_path else src_pcb
    fr_cmd = find_freerouting()
    resolved_dsn = Path(dsn_path) if dsn_path else src_pcb.with_suffix(".dsn")
    if fr_cmd and resolved_dsn.exists():
        ses = Path(ses_path) if ses_path else resolved_dsn.with_suffix(".ses")
        proc = subprocess.run(
            [*fr_cmd, "-de", str(resolved_dsn), "-do", str(ses)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and ses.exists():
            return RouteResult(
                pcb_path=str(dst_pcb),
                engine="freerouting",
                nets_total=0,
                nets_routed=0,
                connections_total=0,
                connections_routed=0,
                segments_added=0,
                vias_added=0,
                signal_track_width_mm=track_width_mm,
                power_track_width_mm=power_track_width_mm,
                freerouting_available=True,
            )

    if fallback_to_astar:
        return route_pcb(
            src_pcb,
            out_pcb_path=out_pcb_path,
            track_width_mm=track_width_mm,
            power_track_width_mm=power_track_width_mm,
        )
    raise RuntimeError("Freerouting CLI/JAR is not installed (set FREEROUTING_JAR or install `freerouting`).")
