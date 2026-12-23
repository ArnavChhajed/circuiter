"""Wrapper around real `kicad-cli` for ERC, DRC, netlist, and Gerber exports."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class VerificationReport:
    tool: str  # "erc" | "drc"
    passed: bool
    error_count: int
    warning_count: int
    violations: list[dict[str, Any]] = field(default_factory=list)
    raw_report_path: Path | None = None


_COMMON_KICAD_PATHS = (
    # macOS default KiCad app bundle locations
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
    "/Applications/KiCad/kicad-cli",
    # Windows default KiCad install locations
    r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\bin\kicad-cli.exe",
)


def find_kicad_cli() -> str | None:
    """Locate `kicad-cli` on PATH or in standard macOS/Windows install locations."""
    binary = shutil.which("kicad-cli")
    if binary:
        return binary
    for candidate in _COMMON_KICAD_PATHS:
        if Path(candidate).is_file():
            return candidate
    return None


def _require_kicad_cli() -> str:
    binary = find_kicad_cli()
    if not binary:
        raise RuntimeError(
            "kicad-cli not found on PATH. Install KiCad 8+ so ERC/DRC verification can run."
        )
    return binary


def run_erc(sch_path: str | Path, report_path: str | Path | None = None) -> VerificationReport:
    """Run `kicad-cli sch erc --format json` and parse the resulting report."""
    binary = _require_kicad_cli()
    sch = Path(sch_path)
    out = Path(report_path) if report_path else sch.with_suffix(".erc.json")

    cmd = [
        binary,
        "sch",
        "erc",
        "--format",
        "json",
        "--severity-all",
        "-o",
        str(out),
        str(sch),
    ]
    out.unlink(missing_ok=True)
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"kicad-cli sch erc failed (exit {proc.returncode}): {detail}")

    data = json.loads(out.read_text(encoding="utf-8"))
    violations: list[dict[str, Any]] = []
    for sheet in data.get("sheets", []):
        violations.extend(sheet.get("violations", []))

    errors = [v for v in violations if v.get("severity") == "error"]
    warnings = [v for v in violations if v.get("severity") == "warning"]
    return VerificationReport(
        tool="erc",
        passed=len(errors) == 0,
        error_count=len(errors),
        warning_count=len(warnings),
        violations=violations,
        raw_report_path=out,
    )


def run_drc(pcb_path: str | Path, report_path: str | Path | None = None) -> VerificationReport:
    """Run `kicad-cli pcb drc --format json` and parse the resulting report."""
    binary = _require_kicad_cli()
    pcb = Path(pcb_path)
    out = Path(report_path) if report_path else pcb.with_suffix(".drc.json")

    cmd = [
        binary,
        "pcb",
        "drc",
        "--format",
        "json",
        "--severity-all",
        "-o",
        str(out),
        str(pcb),
    ]
    out.unlink(missing_ok=True)
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"kicad-cli pcb drc failed (exit {proc.returncode}): {detail}")

    data = json.loads(out.read_text(encoding="utf-8"))
    violations = list(data.get("violations", [])) + list(data.get("unconnected_items", []))
    errors = [v for v in violations if v.get("severity") == "error"]
    warnings = [v for v in violations if v.get("severity") == "warning"]
    return VerificationReport(
        tool="drc",
        passed=len(errors) == 0,
        error_count=len(errors),
        warning_count=len(warnings),
        violations=violations,
        raw_report_path=out,
    )


def export_netlist(sch_path: str | Path, out_path: str | Path) -> Path:
    """Export a KiCad S-expression netlist via `kicad-cli sch export netlist`."""
    binary = _require_kicad_cli()
    out = Path(out_path)
    cmd = [
        binary,
        "sch",
        "export",
        "netlist",
        "--format",
        "kicadsexpr",
        "-o",
        str(out),
        str(sch_path),
    ]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(f"kicad-cli netlist export failed: {proc.stderr or proc.stdout}")
    return out


def detect_pcb_layer_count(pcb_path: str | Path) -> int:
    """Return 4 if the KiCad PCB declares inner copper layers (In1.Cu/In2.Cu), else 2."""
    text = Path(pcb_path).read_text(encoding="utf-8", errors="ignore")
    if '"In1.Cu"' in text and '"In2.Cu"' in text:
        return 4
    return 2


def fill_pcb_zones(pcb_path: str | Path) -> bool:
    """Fill KiCad copper pour zones using KiCad's pcbnew ZONE_FILLER before Gerber export.

    Returns True if zones were filled and saved, False if the board has no zones or pcbnew
    is unavailable on this host.
    """
    src = Path(pcb_path)
    text = src.read_text(encoding="utf-8", errors="ignore")
    if "(zone" not in text:
        return False

    try:
        import pcbnew  # type: ignore[import-not-found]

        board = pcbnew.LoadBoard(str(src))
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        pcbnew.SaveBoard(str(src), board)
        return True
    except Exception:
        pass

    candidate_pythons = [
        "/usr/bin/python3",
        "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
    ]
    script = (
        "import sys, pcbnew; "
        "b = pcbnew.LoadBoard(sys.argv[1]); "
        "pcbnew.ZONE_FILLER(b).Fill(b.Zones()); "
        "pcbnew.SaveBoard(sys.argv[1], b)"
    )
    for py_bin in candidate_pythons:
        if not Path(py_bin).is_file():
            continue
        proc = subprocess.run(
            [py_bin, "-c", script, str(src)],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            return True
    return False


def export_gerbers(
    pcb_path: str | Path,
    out_dir: str | Path,
    *,
    layers: int | None = None,
) -> Path:
    """Export JLCPCB-ready 2-layer or 4-layer Gerber files via `kicad-cli pcb export gerbers`."""
    binary = _require_kicad_cli()
    src = Path(pcb_path)
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    layer_count = layers if layers in {2, 4} else detect_pcb_layer_count(src)
    gerber_layers = (
        "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
        if layer_count == 4
        else "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
    )
    # Fill copper pour zones on a temporary copy so export_gerbers never mutates the caller's source PCB
    with tempfile.TemporaryDirectory(prefix="circuiter_gerber_") as tmp:
        plot_pcb = Path(tmp) / src.name
        shutil.copy2(src, plot_pcb)
        fill_pcb_zones(plot_pcb)
        cmd = [
            binary,
            "pcb",
            "export",
            "gerbers",
            "--layers",
            gerber_layers,
            "-o",
            str(target) + "/",
            str(plot_pcb),
        ]
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"kicad-cli gerber export failed: {proc.stderr or proc.stdout}")
    return target


def export_glb(pcb_path: str | Path, out_glb: str | Path) -> Path:
    """Export a 3D binary GLTF (.glb) model of the PCB via `kicad-cli pcb export glb`."""
    binary = _require_kicad_cli()
    out = Path(out_glb)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [binary, "pcb", "export", "glb", "-o", str(out), str(pcb_path)]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(f"kicad-cli glb export failed: {proc.stderr or proc.stdout}")
    return out


def render_pcb_3d_png(
    pcb_path: str | Path,
    out_png: str | Path,
    *,
    side: str = "top",
    width: int = 900,
    height: int = 600,
) -> Optional[Path]:
    """Render a photorealistic 3D PNG via `kicad-cli pcb render` (KiCad 9+).

    Returns None gracefully on KiCad 8.0.x builds that do not ship `pcb render`.
    """
    binary = find_kicad_cli()
    if not binary:
        return None
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    side_arg = "bottom" if side.lower() == "bottom" else "top"
    cmd = [
        binary,
        "pcb",
        "render",
        "--side",
        side_arg,
        "--width",
        str(width),
        "--height",
        str(height),
        "--background",
        "opaque",
        "-o",
        str(out),
        str(pcb_path),
    ]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode == 0 and out.exists():
        return out
    return None
