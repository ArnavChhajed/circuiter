"""EasyEDA JSON -> exact KiCad 8 PadSpec footprint converter + local disk cache.

EasyEDA stores PCB footprint coordinates in 10-mil units (1 unit = 0.254 mm)
relative to `packageDetail.dataStr.head.(x, y)`. This module converts EasyEDA
`PAD~...` records into exact millimeter `PadSpec` objects (both SMD and THT)
so our KiCad 8 PCB generator uses real manufacturer land patterns.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import PadSpec
from circuiter.parts.jlcsearch import JLCSearchClient, normalize_lcsc_code

EASYEDA_UNIT_TO_MM = 0.254  # 10 mil = 0.254 mm
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "circuiter" / "easyeda"


class EasyEDAFootprint(BaseModel):
    """Parsed physical footprint from an EasyEDA component payload."""

    lcsc_part: str
    title: str = ""
    package_name: str = ""
    pads: list[PadSpec] = Field(default_factory=list)
    datasheet_url: Optional[str] = None


def _map_shape(easyeda_shape: str) -> str:
    s = easyeda_shape.upper()
    if s == "RECT":
        return "roundrect"
    if s == "OVAL":
        return "oval"
    if s in {"ELLIPSE", "CIRCLE"}:
        return "circle"
    return "roundrect"


def _parse_pad_record(record: str, origin_x: float, origin_y: float) -> Optional[PadSpec]:
    """Parse one EasyEDA `PAD~...` shape string into a millimeter PadSpec.

    EasyEDA PAD fields (tilde-separated):
      0: "PAD"
      1: shape ("RECT", "OVAL", "ELLIPSE", "POLYGON")
      2: center_x (10-mil units)
      3: center_y (10-mil units)
      4: width (10-mil units)
      5: height (10-mil units)
      6: layer_id ("1"=F.Cu, "2"=B.Cu, "11"=multi-layer THT)
      7: net
      8: pin_number
      9: hole_radius (10-mil units; >0 means through-hole drill)
      10: polygon points
      11: rotation_deg
    """
    parts = record.split("~")
    if len(parts) < 12 or parts[0] != "PAD":
        return None

    try:
        shape_raw = parts[1]
        cx = float(parts[2])
        cy = float(parts[3])
        w_units = float(parts[4])
        h_units = float(parts[5])
        layer_id = parts[6].strip()
        pin_number = parts[8].strip() or "1"
        hole_radius = float(parts[9]) if parts[9].strip() else 0.0
        rotation = float(parts[11]) if parts[11].strip() else 0.0
        hole_length = float(parts[13]) if len(parts) > 13 and parts[13].strip() else 0.0
    except ValueError:
        return None

    w_mm = round(max(w_units * EASYEDA_UNIT_TO_MM, 0.1), 3)
    h_mm = round(max(h_units * EASYEDA_UNIT_TO_MM, 0.1), 3)
    x_mm = round((cx - origin_x) * EASYEDA_UNIT_TO_MM, 3)
    y_mm = round((cy - origin_y) * EASYEDA_UNIT_TO_MM, 3)

    is_tht = layer_id == "11" or hole_radius > 0.0
    drill_oval_mm: Optional[float] = None
    if is_tht:
        pad_type = "thru_hole"
        layer = "*.Cu"
        drill_mm = round(max(hole_radius * 2.0 * EASYEDA_UNIT_TO_MM, 0.2), 3)
        if hole_length > 0.0:
            slot_mm = round(hole_length * EASYEDA_UNIT_TO_MM, 3)
            if slot_mm > drill_mm + 0.01:
                drill_oval_mm = slot_mm
    elif layer_id == "2":
        pad_type = "smd"
        layer = "B.Cu"
        drill_mm = None
    else:
        pad_type = "smd"
        layer = "F.Cu"
        drill_mm = None

    return PadSpec(
        pin_number=pin_number,
        x_mm=x_mm,
        y_mm=y_mm,
        width_mm=w_mm,
        height_mm=h_mm,
        rotation_deg=round(rotation % 360.0, 1),
        pad_type=pad_type,
        shape=_map_shape(shape_raw),
        drill_mm=drill_mm,
        drill_oval_mm=drill_oval_mm,
        layer=layer,
    )


def _parse_hole_record(record: str, origin_x: float, origin_y: float) -> Optional[PadSpec]:
    """Parse an EasyEDA `HOLE~cx~cy~radius~...` non-plated mounting/locating hole."""
    parts = record.split("~")
    if len(parts) < 4 or parts[0] != "HOLE":
        return None
    try:
        cx = float(parts[1])
        cy = float(parts[2])
        radius = float(parts[3])
    except ValueError:
        return None
    diam_mm = round(max(radius * 2.0 * EASYEDA_UNIT_TO_MM, 0.2), 3)
    return PadSpec(
        pin_number="",
        x_mm=round((cx - origin_x) * EASYEDA_UNIT_TO_MM, 3),
        y_mm=round((cy - origin_y) * EASYEDA_UNIT_TO_MM, 3),
        width_mm=diam_mm,
        height_mm=diam_mm,
        rotation_deg=0.0,
        pad_type="np_thru_hole",
        shape="circle",
        drill_mm=diam_mm,
        layer="*.Cu",
    )


def parse_easyeda_footprint(lcsc_part: str, easyeda_json: dict[str, Any]) -> EasyEDAFootprint:
    """Extract millimeter PadSpec geometry from a raw EasyEDA component JSON dict."""
    canonical = normalize_lcsc_code(lcsc_part)
    pkg = easyeda_json.get("packageDetail") or {}
    data_str = pkg.get("dataStr") or {}
    head = data_str.get("head") or {}
    c_para = head.get("c_para") or {}

    origin_x = float(head.get("x") or 0.0)
    origin_y = float(head.get("y") or 0.0)
    shapes = data_str.get("shape") or []

    pads: list[PadSpec] = []
    for item in shapes:
        if isinstance(item, str) and item.startswith("PAD~"):
            parsed = _parse_pad_record(item, origin_x, origin_y)
            if parsed is not None:
                pads.append(parsed)
        elif isinstance(item, str) and item.startswith("HOLE~"):
            parsed_hole = _parse_hole_record(item, origin_x, origin_y)
            if parsed_hole is not None:
                pads.append(parsed_hole)

    # Datasheet URL if present in EasyEDA payload
    datasheet = (
        (easyeda_json.get("dataStr") or {}).get("head", {}).get("c_para", {}).get("link")
        or None
    )

    return EasyEDAFootprint(
        lcsc_part=canonical,
        title=str(easyeda_json.get("title") or ""),
        package_name=str(c_para.get("package") or pkg.get("title") or ""),
        pads=pads,
        datasheet_url=datasheet,
    )


def fetch_and_parse_footprint(
    lcsc_part: str | int,
    *,
    client: Optional[JLCSearchClient] = None,
    cache_dir: Optional[Path] = DEFAULT_CACHE_DIR,
) -> EasyEDAFootprint:
    """Fetch EasyEDA JSON (using local disk cache when available) and parse its pads."""
    canonical = normalize_lcsc_code(lcsc_part)
    cache_file = (cache_dir / f"{canonical}.json") if cache_dir is not None else None

    if cache_file is not None and cache_file.exists():
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        return parse_easyeda_footprint(canonical, raw)

    owns_client = client is None
    jlc = client or JLCSearchClient()
    try:
        raw = jlc.fetch_easyeda_component(canonical)
    finally:
        if owns_client:
            jlc.close()

    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(raw), encoding="utf-8")

    return parse_easyeda_footprint(canonical, raw)
