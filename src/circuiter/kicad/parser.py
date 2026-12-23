"""Deterministic KiCad 8 (.kicad_sch / .kicad_pcb) parser -> compact CircuitIR.

Supports parsing both Circuiter-generated projects and external KiCad 8 projects:
- Extracts components, values, footprints, LCSC properties, and pin definitions
  from `.kicad_sch` (and embedded `lib_symbols`).
- Reconstructs nets via `kicad-cli sch export netlist` when available, with a
  pure-Python fallback that reads `.kicad_pcb` pad net assignments or schematic
  wire+label connectivity.
- Extracts board outline dimensions and component placement from `.kicad_pcb`.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from circuiter.ir.schema import (
    BoardSpec,
    CircuitIR,
    ComponentSpec,
    NetEndpoint,
    NetSpec,
    PadSpec,
    PartSourcing,
    PinElectricalType,
    PinSpec,
)
from circuiter.kicad.cli import export_netlist
from circuiter.kicad.sexpr import find_child, find_children, parse_sexpr


def _prop_map(node: list[Any]) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in find_children(node, "property"):
        if len(prop) >= 3:
            props[str(prop[1])] = str(prop[2])
    return props


def _parse_lib_symbol_pins(sch_tree: list[Any]) -> dict[str, list[PinSpec]]:
    """Extract pin definitions from (lib_symbols ...) keyed by lib_id."""
    lib_pins: dict[str, list[PinSpec]] = {}
    lib_block = find_child(sch_tree, "lib_symbols")
    if not lib_block:
        return lib_pins

    for sym in find_children(lib_block, "symbol"):
        if len(sym) < 2:
            continue
        lib_id = str(sym[1])
        pins: list[PinSpec] = []
        seen: set[str] = set()

        def _collect(container: list[Any]) -> None:
            for pin_node in find_children(container, "pin"):
                etype_raw = str(pin_node[1]) if len(pin_node) > 1 else "passive"
                try:
                    etype = PinElectricalType(etype_raw)
                except ValueError:
                    etype = PinElectricalType.PASSIVE
                name_node = find_child(pin_node, "name")
                num_node = find_child(pin_node, "number")
                pnum = str(num_node[1]) if num_node and len(num_node) > 1 else ""
                pname = str(name_node[1]) if name_node and len(name_node) > 1 else pnum
                if pnum and pnum not in seen:
                    seen.add(pnum)
                    pins.append(PinSpec(number=pnum, name=pname, electrical_type=etype))
            for sub in find_children(container, "symbol"):
                _collect(sub)

        _collect(sym)
        lib_pins[lib_id] = pins

    return lib_pins


def _parse_kicad_netlist_file(net_path: Path) -> list[NetSpec]:
    """Parse a KiCad S-expression netlist exported by `kicad-cli sch export netlist`."""
    tree = parse_sexpr(net_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        return []
    nets_block = find_child(tree, "nets")
    if not nets_block:
        return []

    nets: list[NetSpec] = []
    for net_node in find_children(nets_block, "net"):
        name_node = find_child(net_node, "name")
        if not name_node or len(name_node) < 2:
            continue
        raw_name = str(name_node[1]).lstrip("/")
        if not raw_name or raw_name.startswith("unconnected-"):
            continue
        endpoints: list[NetEndpoint] = []
        for node_item in find_children(net_node, "node"):
            ref_node = find_child(node_item, "ref")
            pin_node = find_child(node_item, "pin")
            if ref_node and pin_node and len(ref_node) >= 2 and len(pin_node) >= 2:
                endpoints.append(NetEndpoint(ref=str(ref_node[1]), pin=str(pin_node[1])))
        if endpoints:
            is_power = raw_name.upper() in {"GND", "3V3", "+3V3", "5V", "+5V", "VBUS", "VCC", "VDD"}
            nets.append(NetSpec(name=raw_name, endpoints=endpoints, is_power=is_power))
    return nets


def _parse_pcb_metadata(
    pcb_path: Path,
) -> tuple[BoardSpec, dict[str, tuple[float, float, float]], list[NetSpec], dict[str, list[PadSpec]]]:
    """Extract board dimensions, component placements, exact pad geometries, and fallback nets from .kicad_pcb."""
    tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        return BoardSpec(), {}, [], {}

    board = BoardSpec()
    # Read board outline from Edge.Cuts gr_rect if present
    for rect in find_children(tree, "gr_rect"):
        layer = find_child(rect, "layer")
        if layer and len(layer) >= 2 and str(layer[1]) == "Edge.Cuts":
            start = find_child(rect, "start")
            end = find_child(rect, "end")
            if start and end and len(start) >= 3 and len(end) >= 3:
                w = abs(float(end[1]) - float(start[1]))
                h = abs(float(end[2]) - float(start[2]))
                if w > 5.0 and h > 5.0:
                    board.width_mm = round(w, 2)
                    board.height_mm = round(h, 2)

    placements: dict[str, tuple[float, float, float]] = {}
    pads_by_ref: dict[str, list[PadSpec]] = {}
    net_endpoints: dict[str, list[NetEndpoint]] = {}

    for fp in find_children(tree, "footprint"):
        props = _prop_map(fp)
        ref = props.get("Reference")
        if not ref:
            continue
        at = find_child(fp, "at")
        if at and len(at) >= 3:
            rot = float(at[3]) if len(at) >= 4 else 0.0
            placements[ref] = (float(at[1]), float(at[2]), rot)

        fp_pads: list[PadSpec] = []
        for pad in find_children(fp, "pad"):
            if len(pad) < 4:
                continue
            pad_num = str(pad[1])
            pad_type = str(pad[2])
            pad_shape = str(pad[3])

            pad_at = find_child(pad, "at")
            pad_size = find_child(pad, "size")
            if pad_at and len(pad_at) >= 3 and pad_size and len(pad_size) >= 3:
                px = float(pad_at[1])
                py = float(pad_at[2])
                prot = float(pad_at[3]) if len(pad_at) >= 4 else 0.0
                pw = float(pad_size[1])
                ph = float(pad_size[2])
                drill_mm: float | None = None
                drill_oval_mm: float | None = None
                drill_node = find_child(pad, "drill")
                if drill_node and len(drill_node) >= 2:
                    if str(drill_node[1]) == "oval" and len(drill_node) >= 4:
                        d1, d2 = float(drill_node[2]), float(drill_node[3])
                        drill_mm = min(d1, d2)
                        drill_oval_mm = max(d1, d2)
                    else:
                        try:
                            drill_mm = float(drill_node[1])
                        except ValueError:
                            drill_mm = None
                layers_node = find_child(pad, "layers")
                layer_names = [str(x) for x in layers_node[1:]] if layers_node else []
                if "*.Cu" in layer_names or pad_type in {"thru_hole", "np_thru_hole"}:
                    layer = "*.Cu"
                elif "B.Cu" in layer_names and "F.Cu" not in layer_names:
                    layer = "B.Cu"
                else:
                    layer = "F.Cu"
                if pw > 0.0 and ph > 0.0:
                    fp_pads.append(
                        PadSpec(
                            pin_number=pad_num,
                            x_mm=px,
                            y_mm=py,
                            width_mm=pw,
                            height_mm=ph,
                            rotation_deg=prot,
                            pad_type=pad_type,
                            shape=pad_shape,
                            drill_mm=drill_mm,
                            drill_oval_mm=drill_oval_mm,
                            layer=layer,
                        )
                    )

            net_node = find_child(pad, "net")
            if net_node and len(net_node) >= 3:
                net_name = str(net_node[2])
                if net_name and pad_num:
                    net_endpoints.setdefault(net_name, []).append(
                        NetEndpoint(ref=ref, pin=pad_num)
                    )
        if fp_pads:
            pads_by_ref[ref] = fp_pads

    fallback_nets = [
        NetSpec(
            name=name,
            endpoints=eps,
            is_power=name.upper() in {"GND", "3V3", "+3V3", "5V", "+5V", "VBUS", "VCC", "VDD"},
        )
        for name, eps in sorted(net_endpoints.items())
    ]
    return board, placements, fallback_nets, pads_by_ref


def _parse_lib_symbol_pin_coords(sch_tree: list[Any]) -> dict[str, dict[str, tuple[float, float]]]:
    """Extract local (px, py) coordinates for each pin of each embedded lib_symbol."""
    coords: dict[str, dict[str, tuple[float, float]]] = {}
    lib_block = find_child(sch_tree, "lib_symbols")
    if not lib_block:
        return coords

    for sym in find_children(lib_block, "symbol"):
        if len(sym) < 2:
            continue
        lib_id = str(sym[1])
        pin_map: dict[str, tuple[float, float]] = {}

        def _collect(container: list[Any]) -> None:
            for pin_node in find_children(container, "pin"):
                at_node = find_child(pin_node, "at")
                num_node = find_child(pin_node, "number")
                if at_node and num_node and len(at_node) >= 3 and len(num_node) >= 2:
                    pin_map[str(num_node[1])] = (float(at_node[1]), float(at_node[2]))
            for sub in find_children(container, "symbol"):
                _collect(sub)

        _collect(sym)
        coords[lib_id] = pin_map

    return coords


def _parse_schematic_nets(sheet_trees: list[tuple[Path, list[Any]]]) -> list[NetSpec]:
    """Pure-Python fallback to reconstruct nets from schematic wires and labels."""
    import math

    def _pt(x: float, y: float) -> tuple[int, int]:
        # Quantize to 0.01mm grid to avoid floating-point mismatch
        return (round(x * 100), round(y * 100))

    lib_pin_coords: dict[str, dict[str, tuple[float, float]]] = {}
    for _, tree in sheet_trees:
        lib_pin_coords.update(_parse_lib_symbol_pin_coords(tree))

    net_endpoints: dict[str, list[NetEndpoint]] = {}
    seen_ep: dict[str, set[tuple[str, str]]] = {}

    for _, tree in sheet_trees:
        # 1. Build undirected graph of wire segment endpoints on this sheet
        adj: dict[tuple[int, int], set[tuple[int, int]]] = {}
        for wire in find_children(tree, "wire"):
            pts = find_child(wire, "pts")
            if not pts:
                continue
            xy_nodes = find_children(pts, "xy")
            coords = [_pt(float(n[1]), float(n[2])) for n in xy_nodes if len(n) >= 3]
            for a, b in zip(coords, coords[1:]):
                adj.setdefault(a, set()).add(b)
                adj.setdefault(b, set()).add(a)

        # 2. Map label coordinates -> net names
        label_at: dict[tuple[int, int], str] = {}
        for tag in ("label", "global_label", "hierarchical_label"):
            for lbl in find_children(tree, tag):
                if len(lbl) < 2:
                    continue
                at_node = find_child(lbl, "at")
                if at_node and len(at_node) >= 3:
                    label_at[_pt(float(at_node[1]), float(at_node[2]))] = str(lbl[1])

        # 3. Propagate label names across connected wire points via BFS
        point_to_net: dict[tuple[int, int], str] = {}
        for start_pt, net_name in label_at.items():
            stack = [start_pt]
            while stack:
                cur = stack.pop()
                if cur in point_to_net:
                    continue
                point_to_net[cur] = net_name
                for nxt in adj.get(cur, ()):
                    if nxt not in point_to_net:
                        stack.append(nxt)

        # 4. Match every symbol pin's sheet coordinate to point_to_net
        for sym in find_children(tree, "symbol"):
            lib_id_node = find_child(sym, "lib_id")
            at_node = find_child(sym, "at")
            if not lib_id_node or not at_node or len(lib_id_node) < 2 or len(at_node) < 3:
                continue
            props = _prop_map(sym)
            ref = props.get("Reference", "")
            if not ref or ref.startswith("#"):
                continue
            lib_id = str(lib_id_node[1])
            sx, sy = float(at_node[1]), float(at_node[2])
            rot_deg = float(at_node[3]) if len(at_node) >= 4 else 0.0
            rad = math.radians(rot_deg)
            cos_r, sin_r = math.cos(rad), math.sin(rad)

            for pin_num, (px, py) in lib_pin_coords.get(lib_id, {}).items():
                rx = px * cos_r - py * sin_r
                ry = px * sin_r + py * cos_r
                sheet_pt = _pt(sx + rx, sy - ry)
                net_name = point_to_net.get(sheet_pt)
                if net_name:
                    ep_key = (ref, pin_num)
                    if ep_key not in seen_ep.setdefault(net_name, set()):
                        seen_ep[net_name].add(ep_key)
                        net_endpoints.setdefault(net_name, []).append(
                            NetEndpoint(ref=ref, pin=pin_num)
                        )

    return [
        NetSpec(
            name=name,
            endpoints=eps,
            is_power=name.upper() in {"GND", "3V3", "+3V3", "5V", "+5V", "VBUS", "VCC", "VDD"},
        )
        for name, eps in sorted(net_endpoints.items())
    ]


def _collect_schematic_trees(root_sch: Path, *, root_dir: Path | None = None) -> list[tuple[Path, list[Any]]]:
    """Recursively load a root KiCad schematic and any referenced hierarchical child sheets."""
    boundary = (root_dir if root_dir is not None else root_sch.parent).resolve()
    visited: set[Path] = set()
    trees: list[tuple[Path, list[Any]]] = []

    def _visit(sch_file: Path) -> None:
        resolved = sch_file.resolve()
        if boundary not in resolved.parents and resolved != boundary:
            raise ValueError(f"Hierarchical child sheet escapes project directory: {sch_file}")
        if resolved in visited or not resolved.exists():
            return
        visited.add(resolved)
        tree = parse_sexpr(resolved.read_text(encoding="utf-8"))
        if not isinstance(tree, list):
            raise ValueError(f"Invalid KiCad schematic S-expression: {resolved}")
        trees.append((resolved, tree))
        for sheet_node in find_children(tree, "sheet"):
            props = _prop_map(sheet_node)
            sheet_rel = props.get("Sheetfile") or props.get("Sheet file")
            if sheet_rel:
                _visit(resolved.parent / sheet_rel)

    _visit(root_sch)
    return trees


def parse_kicad_project(
    sch_path: str | Path,
    pcb_path: str | Path | None = None,
    *,
    use_kicad_cli: bool = True,
    root_dir: str | Path | None = None,
) -> CircuitIR:
    """Parse a KiCad 8 schematic (including hierarchical child sheets) and optional PCB into CircuitIR."""
    sch_file = Path(sch_path)
    if not sch_file.exists():
        raise FileNotFoundError(f"Schematic file not found: {sch_file}")

    pcb_file = Path(pcb_path) if pcb_path else sch_file.with_suffix(".kicad_pcb")
    boundary = Path(root_dir).resolve() if root_dir is not None else None
    sheet_trees = _collect_schematic_trees(sch_file, root_dir=boundary)
    sch_tree = sheet_trees[0][1]

    lib_pins: dict[str, list[PinSpec]] = {}
    for _, tree in sheet_trees:
        lib_pins.update(_parse_lib_symbol_pins(tree))

    board = BoardSpec()
    placements: dict[str, tuple[float, float, float]] = {}
    pcb_nets: list[NetSpec] = []
    pcb_pads: dict[str, list[PadSpec]] = {}
    if pcb_file.exists():
        if boundary is None or pcb_file.resolve().is_relative_to(boundary):
            board, placements, pcb_nets, pcb_pads = _parse_pcb_metadata(pcb_file)

    components: list[ComponentSpec] = []
    seen_refs: set[str] = set()
    for _, tree in sheet_trees:
        for sym in find_children(tree, "symbol"):
            lib_id_node = find_child(sym, "lib_id")
            if not lib_id_node or len(lib_id_node) < 2:
                continue
            lib_id = str(lib_id_node[1])
            props = _prop_map(sym)
            ref = props.get("Reference", "")
            if not ref or ref.startswith("#") or ref in seen_refs:
                # Skip KiCad power flags / virtual symbols (#PWR, #FLG) and duplicates
                continue
            seen_refs.add(ref)

            value = props.get("Value", ref)
            footprint = props.get("Footprint", "UNKNOWN") or "UNKNOWN"
            lcsc = props.get("LCSC") or None
            datasheet = props.get("Datasheet")
            if datasheet in {None, "", "~"}:
                datasheet = None

            pins = list(lib_pins.get(lib_id, []))
            if not pins:
                # Fallback to pin numbers declared on the symbol instance
                for pnode in find_children(sym, "pin"):
                    if len(pnode) >= 2:
                        pnum = str(pnode[1])
                        pins.append(PinSpec(number=pnum, name=pnum))
            if not pins:
                pins = [PinSpec(number="1", name="1")]

            x_mm, y_mm, rot = placements.get(ref, (None, None, 0.0))
            components.append(
                ComponentSpec(
                    ref=ref,
                    name=props.get("PartName") or lib_id.split(":")[-1],
                    value=value,
                    category=props.get("Category", "misc"),
                    footprint=footprint,
                    pins=pins,
                    pads=pcb_pads.get(ref, []),
                    sourcing=PartSourcing(lcsc_part=lcsc, datasheet_url=datasheet),
                    role_simple=props.get("Role", ""),
                    x_mm=x_mm,
                    y_mm=y_mm,
                    rotation_deg=rot,
                )
            )

    # Extract nets: prefer kicad-cli netlist export, fall back to PCB pads or schematic wires+labels
    nets: list[NetSpec] = []
    if use_kicad_cli and shutil.which("kicad-cli"):
        with tempfile.TemporaryDirectory() as tmpdir:
            net_file = Path(tmpdir) / "netlist.net"
            export_netlist(sch_file, net_file)
            nets = _parse_kicad_netlist_file(net_file)
    if not nets and pcb_nets:
        nets = pcb_nets
    if not nets:
        nets = _parse_schematic_nets(sheet_trees)

    # Filter endpoints to components we parsed
    comp_map = {c.ref: c for c in components}
    clean_nets: list[NetSpec] = []
    for net in nets:
        valid_eps = [
            ep
            for ep in net.endpoints
            if ep.ref in comp_map and comp_map[ep.ref].get_pin(ep.pin) is not None
        ]
        if valid_eps:
            clean_nets.append(
                NetSpec(
                    name=net.name,
                    endpoints=valid_eps,
                    is_power=net.is_power,
                    voltage_v=net.voltage_v,
                )
            )

    title_block = find_child(sch_tree, "title_block")
    title_node = find_child(title_block, "title") if title_block else None
    project_name = (
        str(title_node[1]) if title_node and len(title_node) >= 2 and str(title_node[1]) else sch_file.stem
    )

    return CircuitIR(
        project_name=project_name,
        board=board,
        components=components,
        nets=clean_nets,
    )
