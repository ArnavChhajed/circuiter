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
) -> tuple[BoardSpec, dict[str, tuple[float, float, float]], list[NetSpec]]:
    """Extract board dimensions, component placements, and fallback nets from .kicad_pcb."""
    tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        return BoardSpec(), {}, []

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

        for pad in find_children(fp, "pad"):
            if len(pad) < 2:
                continue
            pad_num = str(pad[1])
            net_node = find_child(pad, "net")
            if net_node and len(net_node) >= 3:
                net_name = str(net_node[2])
                if net_name:
                    net_endpoints.setdefault(net_name, []).append(
                        NetEndpoint(ref=ref, pin=pad_num)
                    )

    fallback_nets = [
        NetSpec(
            name=name,
            endpoints=eps,
            is_power=name.upper() in {"GND", "3V3", "+3V3", "5V", "+5V", "VBUS", "VCC", "VDD"},
        )
        for name, eps in sorted(net_endpoints.items())
    ]
    return board, placements, fallback_nets


def _collect_schematic_trees(root_sch: Path) -> list[tuple[Path, list[Any]]]:
    """Recursively load a root KiCad schematic and any referenced hierarchical child sheets."""
    visited: set[Path] = set()
    trees: list[tuple[Path, list[Any]]] = []

    def _visit(sch_file: Path) -> None:
        resolved = sch_file.resolve()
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
) -> CircuitIR:
    """Parse a KiCad 8 schematic (including hierarchical child sheets) and optional PCB into CircuitIR."""
    sch_file = Path(sch_path)
    if not sch_file.exists():
        raise FileNotFoundError(f"Schematic file not found: {sch_file}")

    pcb_file = Path(pcb_path) if pcb_path else sch_file.with_suffix(".kicad_pcb")
    sheet_trees = _collect_schematic_trees(sch_file)
    sch_tree = sheet_trees[0][1]

    lib_pins: dict[str, list[PinSpec]] = {}
    for _, tree in sheet_trees:
        lib_pins.update(_parse_lib_symbol_pins(tree))

    board = BoardSpec()
    placements: dict[str, tuple[float, float, float]] = {}
    pcb_nets: list[NetSpec] = []
    if pcb_file.exists():
        board, placements, pcb_nets = _parse_pcb_metadata(pcb_file)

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
                    sourcing=PartSourcing(lcsc_part=lcsc, datasheet_url=datasheet),
                    role_simple=props.get("Role", ""),
                    x_mm=x_mm,
                    y_mm=y_mm,
                    rotation_deg=rot,
                )
            )

    # Extract nets: prefer kicad-cli netlist export for true schematic connectivity
    nets: list[NetSpec] = []
    if use_kicad_cli and shutil.which("kicad-cli"):
        with tempfile.TemporaryDirectory() as tmpdir:
            net_file = Path(tmpdir) / "netlist.net"
            export_netlist(sch_file, net_file)
            nets = _parse_kicad_netlist_file(net_file)
    if not nets and pcb_nets:
        nets = pcb_nets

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
