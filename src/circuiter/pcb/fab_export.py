"""JLCPCB one-click manufacturing export: Gerbers, Excellon drills, ZIP, BOM CSV, and CPL CSV.

Generates the exact files JLCPCB's order page expects:
1. `gerbers/` + `gerbers.zip`: KiCad 8 Gerbers (F.Cu, B.Cu, F.Mask, B.Mask, F.SilkS,
   B.SilkS, F.Paste, B.Paste, Edge.Cuts) + Excellon `.drl` drill files.
2. `bom_jlcpcb.csv`: Grouped Bill of Materials (`Comment,Designator,Footprint,LCSC Part #`).
3. `cpl_jlcpcb.csv`: Pick-and-Place Centroid file (`Designator,Val,Package,Mid X,Mid Y,Rotation,Layer`).
"""

from __future__ import annotations

import csv
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import CircuitIR
from circuiter.kicad.cli import detect_pcb_layer_count, export_gerbers
from circuiter.kicad.generator import _safe_project_stem
from circuiter.kicad.sexpr import find_child, find_children, parse_sexpr
from circuiter.pcb.placement import BOARD_ORIGIN_X_MM, BOARD_ORIGIN_Y_MM


class FabPackage(BaseModel):
    """Paths and counts for a generated JLCPCB fabrication package."""

    out_dir: str
    gerber_dir: str
    gerber_zip: str
    bom_csv: str
    cpl_csv: str
    gerber_files: list[str] = Field(default_factory=list)
    drill_files: list[str] = Field(default_factory=list)
    bom_line_count: int
    cpl_part_count: int
    layers: int = 2


def export_jlcpcb_bom(ir: CircuitIR, out_csv: str | Path) -> Path:
    """Write a JLCPCB-formatted grouped BOM CSV (`Comment,Designator,Footprint,LCSC Part #`)."""
    out_path = Path(out_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    grouped: dict[tuple[str, str, str], list[str]] = {}
    for comp in ir.components:
        key = (comp.value, comp.footprint, comp.sourcing.lcsc_part or "")
        grouped.setdefault(key, []).append(comp.ref)

    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for (val, fp, lcsc), refs in sorted(grouped.items(), key=lambda kv: kv[1][0]):
            writer.writerow([val, ",".join(sorted(refs)), fp, lcsc])

    return out_path


def export_jlcpcb_cpl(
    ir: CircuitIR,
    out_csv: str | Path,
    *,
    origin_x_mm: float = BOARD_ORIGIN_X_MM,
    origin_y_mm: float = BOARD_ORIGIN_Y_MM,
) -> Path:
    """Write a JLCPCB-formatted Pick-and-Place CPL CSV with mm coordinates relative to board origin."""
    out_path = Path(out_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Designator", "Val", "Package", "Mid X", "Mid Y", "Rotation", "Layer"])
        for comp in sorted(ir.components, key=lambda c: c.ref):
            mid_x = round((comp.x_mm if comp.x_mm is not None else origin_x_mm) - origin_x_mm, 3)
            mid_y = round((comp.y_mm if comp.y_mm is not None else origin_y_mm) - origin_y_mm, 3)
            layer = "bottom" if (comp.pads and all(p.layer == "B.Cu" for p in comp.pads)) else "top"
            writer.writerow(
                [
                    comp.ref,
                    comp.value,
                    comp.footprint,
                    f"{mid_x:.3f}mm",
                    f"{mid_y:.3f}mm",
                    f"{comp.rotation_deg:.1f}",
                    layer,
                ]
            )

    return out_path


def _export_excellon_drill(pcb_path: Path, out_dir: Path) -> list[Path]:
    """Run `kicad-cli pcb export drill` to produce Excellon drill files (.drl)."""
    from circuiter.kicad.cli import _require_kicad_cli

    binary = _require_kicad_cli()
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            binary,
            "pcb",
            "export",
            "drill",
            "--format",
            "excellon",
            "--drill-origin",
            "absolute",
            "--excellon-units",
            "mm",
            "-o",
            str(out_dir) + "/",
            str(pcb_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"kicad-cli drill export failed: {proc.stderr or proc.stdout}")
    return sorted(out_dir.glob("*.drl"))


def _sync_placements_from_pcb(ir: CircuitIR, pcb_path: Path) -> CircuitIR:
    """Populate missing (or PCB-authoritative) component coordinates from `.kicad_pcb`."""
    tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        return ir

    pcb_coords: dict[str, tuple[float, float, float]] = {}
    for fp in find_children(tree, "footprint"):
        ref = ""
        for prop in find_children(fp, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                break
        fp_at = find_child(fp, "at")
        if ref and fp_at and len(fp_at) >= 3:
            fx, fy = float(fp_at[1]), float(fp_at[2])
            frot = float(fp_at[3]) if len(fp_at) >= 4 else 0.0
            pcb_coords[ref] = (fx, fy, frot)

    if not pcb_coords:
        return ir

    synced = ir.model_copy(deep=True)
    for comp in synced.components:
        if comp.ref in pcb_coords:
            fx, fy, frot = pcb_coords[comp.ref]
            comp.x_mm = fx
            comp.y_mm = fy
            comp.rotation_deg = frot
    return synced


def export_jlcpcb_fab_package(
    ir: CircuitIR,
    pcb_path: str | Path,
    out_dir: str | Path,
    *,
    zip_name: Optional[str] = None,
) -> FabPackage:
    """Export Gerbers, Excellon drill files, gerbers.zip, JLCPCB BOM CSV, and CPL CSV."""
    pcb = Path(pcb_path)
    if not pcb.exists():
        raise FileNotFoundError(f"PCB file not found: {pcb}")

    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    gerber_dir = root / "gerbers"

    layer_count = max(ir.board.layers, detect_pcb_layer_count(pcb))
    export_gerbers(pcb, gerber_dir, layers=layer_count)
    gerber_files = sorted(
        p for p in gerber_dir.iterdir() if p.is_file() and p.suffix.lower() != ".drl"
    )
    drill_files = _export_excellon_drill(pcb, gerber_dir)

    if zip_name is not None:
        if "/" in zip_name or "\\" in zip_name or ".." in zip_name or not zip_name.strip():
            raise ValueError(f"Invalid zip_name {zip_name!r}: must be a plain filename inside out_dir.")
        archive_filename = zip_name.strip()
    else:
        archive_filename = f"{_safe_project_stem(ir.project_name)}_gerbers.zip"

    archive_path = (root / archive_filename).resolve()
    if archive_path.parent != root:
        raise ValueError(f"Archive path {archive_path} escapes output directory {root}.")

    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(set(gerber_files) | set(drill_files)):
            zf.write(f, arcname=f.name)

    synced_ir = _sync_placements_from_pcb(ir, pcb)
    bom_path = export_jlcpcb_bom(synced_ir, root / "bom_jlcpcb.csv")
    cpl_path = export_jlcpcb_cpl(synced_ir, root / "cpl_jlcpcb.csv")

    with bom_path.open("r", encoding="utf-8") as fh:
        bom_lines = max(sum(1 for _ in fh) - 1, 0)

    return FabPackage(
        out_dir=str(root),
        gerber_dir=str(gerber_dir),
        gerber_zip=str(archive_path),
        bom_csv=str(bom_path),
        cpl_csv=str(cpl_path),
        gerber_files=[f.name for f in gerber_files],
        drill_files=[f.name for f in drill_files],
        bom_line_count=bom_lines,
        cpl_part_count=len(ir.components),
        layers=layer_count,
    )
