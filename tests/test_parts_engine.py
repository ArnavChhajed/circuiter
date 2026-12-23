"""Tests for Day 2: JLCPCB/LCSC search ranking, EasyEDA pad parsing, disk cache, and verified library."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest

from circuiter import CircuitBuilder, JLCSearchClient, list_verified_parts, resolve_verified_part
from circuiter.kicad import generate_kicad_project, parse_kicad_project, run_drc, run_erc
from circuiter.parts import (
    fetch_and_parse_footprint,
    normalize_lcsc_code,
    parse_easyeda_footprint,
)

SAMPLE_EASYEDA_AMS1117 = {
    "title": "AMS1117-3.3",
    "dataStr": {"head": {"c_para": {"link": "https://example.com/ams1117.pdf"}}},
    "packageDetail": {
        "title": "SOT-223-3_L6.5-W3.4-P2.30-LS7.0-BR",
        "dataStr": {
            "head": {"x": 4000.0, "y": 3000.0, "c_para": {"package": "SOT-223-3"}},
            "shape": [
                "PAD~RECT~4012.0~3009.055~9.8425~4.3307~1~~1~0~~0~gge1~0~~Y~0~0~0.2~0,0",
                "PAD~RECT~4012.0~3000.0~9.8425~4.3307~1~~2~0~~0~gge2~0~~Y~0~0~0.2~0,0",
                "PAD~RECT~4012.0~2990.945~9.8425~4.3307~1~~3~0~~0~gge3~0~~Y~0~0~0.2~0,0",
                "PAD~RECT~3988.0~3000.0~9.2126~14.1732~1~~4~0~~0~gge4~0~~Y~0~0~0.2~0,0",
            ],
        },
    },
}

SAMPLE_EASYEDA_THT = {
    "title": "Header_2P",
    "packageDetail": {
        "title": "HDR-TH_2P-P2.54",
        "dataStr": {
            "head": {"x": 1000.0, "y": 1000.0, "c_para": {"package": "Header_2P"}},
            "shape": [
                "PAD~ELLIPSE~995.0~1000.0~6.693~6.693~11~~1~1.9685~~0~gge1~0~~Y~0~0~0.2~0,0",
                "PAD~ELLIPSE~1005.0~1000.0~6.693~6.693~11~~2~1.9685~~0~gge2~0~~Y~0~0~0.2~0,0",
            ],
        },
    },
}


def test_normalize_lcsc_code() -> None:
    assert normalize_lcsc_code("c6186") == "C6186"
    assert normalize_lcsc_code(25804) == "C25804"
    with pytest.raises(ValueError):
        normalize_lcsc_code("NOT_A_CODE")


def test_jlcsearch_client_ranks_basic_in_stock_parts_first() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "components": [
                        {
                            "lcsc": 11111,
                            "mfr": "EXT-CHEAP",
                            "package": "SOT-223",
                            "description": "Extended regulator",
                            "stock": 50000,
                            "price": 0.04,
                            "is_basic": False,
                            "in_stock": True,
                        },
                        {
                            "lcsc": 6186,
                            "mfr": "AMS1117-3.3",
                            "package": "SOT-223",
                            "description": "Basic regulator",
                            "stock": 200000,
                            "price": 0.06,
                            "is_basic": True,
                            "in_stock": True,
                        },
                        {
                            "lcsc": 99999,
                            "mfr": "OOS-BASIC",
                            "package": "SOT-223",
                            "description": "Out of stock",
                            "stock": 0,
                            "price": 0.01,
                            "is_basic": True,
                            "in_stock": False,
                        },
                    ]
                },
            )
        return httpx.Response(404)

    http = httpx.Client(base_url="https://jlcsearch.tscircuit.com", transport=httpx.MockTransport(_handler))
    with JLCSearchClient(http_client=http) as client:
        ranked = client.search_parts("AMS1117-3.3", package="SOT-223", prefer_basic=True)
        assert [c.lcsc_part for c in ranked] == ["C6186", "C11111"]
        assert ranked[0].is_basic is True

        # When prefer_basic=False, cheaper in-stock extended part ranks first
        by_price = client.search_parts("AMS1117-3.3", package="SOT-223", prefer_basic=False)
        assert [c.lcsc_part for c in by_price] == ["C11111", "C6186"]


def test_parse_easyeda_smd_and_tht_footprints() -> None:
    fp = parse_easyeda_footprint("C6186", SAMPLE_EASYEDA_AMS1117)
    assert fp.lcsc_part == "C6186"
    assert fp.package_name == "SOT-223-3"
    assert fp.datasheet_url == "https://example.com/ams1117.pdf"
    assert len(fp.pads) == 4
    # Verify 10-mil -> mm conversion: 9.055 * 0.254 = 2.300 mm pitch
    assert fp.pads[0].y_mm == pytest.approx(2.3, abs=0.01)
    assert fp.pads[1].y_mm == pytest.approx(0.0, abs=0.01)
    assert fp.pads[2].y_mm == pytest.approx(-2.3, abs=0.01)
    assert all(p.pad_type == "smd" and p.layer == "F.Cu" for p in fp.pads)

    tht = parse_easyeda_footprint("C12345", SAMPLE_EASYEDA_THT)
    assert len(tht.pads) == 2
    assert all(p.pad_type == "thru_hole" and p.layer == "*.Cu" for p in tht.pads)
    # 1.9685 * 2 * 0.254 = 1.000 mm drill
    assert tht.pads[0].drill_mm == pytest.approx(1.0, abs=0.01)
    # Pitch: 10 * 0.254 = 2.54 mm
    assert abs(tht.pads[1].x_mm - tht.pads[0].x_mm) == pytest.approx(2.54, abs=0.01)


def test_fetch_footprint_uses_local_disk_cache(tmp_path: Path) -> None:
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"easyeda_component_details": {"lcsc": 6186, "easyeda_json": SAMPLE_EASYEDA_AMS1117}},
        )

    http = httpx.Client(base_url="https://jlcsearch.tscircuit.com", transport=httpx.MockTransport(_handler))
    with JLCSearchClient(http_client=http) as client:
        fp1 = fetch_and_parse_footprint("C6186", client=client, cache_dir=tmp_path)
        fp2 = fetch_and_parse_footprint("C6186", client=client, cache_dir=tmp_path)

    assert calls == 1
    assert (tmp_path / "C6186.json").exists()
    assert len(fp1.pads) == len(fp2.pads) == 4


def test_verified_library_and_builder_with_real_easyeda_pads(tmp_path: Path) -> None:
    assert len(list_verified_parts()) >= 8

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "components": [
                        {
                            "lcsc": 6186,
                            "mfr": "AMS1117-3.3",
                            "package": "SOT-223-3",
                            "stock": 500000,
                            "price": 0.055,
                            "is_basic": True,
                            "in_stock": True,
                        }
                    ]
                },
            )
        if request.url.path == "/api/easyeda_components/C6186":
            return httpx.Response(
                200,
                json={"easyeda_component_details": {"lcsc": 6186, "easyeda_json": SAMPLE_EASYEDA_AMS1117}},
            )
        return httpx.Response(404)

    http = httpx.Client(base_url="https://jlcsearch.tscircuit.com", transport=httpx.MockTransport(_handler))
    with JLCSearchClient(http_client=http) as client:
        u1 = resolve_verified_part(
            "U1",
            "ams1117_3v3",
            live_sourcing=True,
            fetch_footprint=True,
            client=client,
            cache_dir=tmp_path / "cache",
        )

    assert u1.sourcing.lcsc_part == "C6186"
    assert u1.sourcing.jlcpcb_basic is True
    assert u1.sourcing.stock == 500000
    assert len(u1.pads) == 4

    # Build a small board using verified parts + exact EasyEDA pads and verify with real kicad-cli
    b = CircuitBuilder(project_name="verified_parts_board")
    b._components["U1"] = u1
    b.add_verified_part("J1", "usb_c_power_6p")
    b.add_verified_part("R1", "resistor_0603", value="10k")
    b.add_power_rail("5V", 5.0, 500.0, "J1", endpoints=[("J1", "VBUS"), ("U1", "VIN")])
    b.add_power_rail("3V3", 3.3, 500.0, "U1", endpoints=[("U1", "VOUT"), ("U1", "VOUT_TAB"), ("R1", "1")])
    b.connect("GND", ("J1", "GND"), ("U1", "GND"), ("R1", "2"), is_power=True)
    ir = b.build()

    proj = generate_kicad_project(ir, tmp_path / "board")
    pcb_text = proj.pcb_path.read_text(encoding="utf-8")
    # Exact EasyEDA SOT-223 tab pad size (9.2126 * 0.254 = 2.340, 14.1732 * 0.254 = 3.600)
    assert "(size 2.340 3.600)" in pcb_text

    if shutil.which("kicad-cli"):
        erc = run_erc(proj.sch_path)
        assert erc.passed and erc.error_count == 0
        drc = run_drc(proj.pcb_path)
        layout_errors = [
            v for v in drc.violations if v.get("severity") == "error" and v.get("type") != "unconnected_items"
        ]
        assert layout_errors == []

    # Round-trip PCB parsing must preserve exact EasyEDA PadSpec geometry
    parsed = parse_kicad_project(proj.sch_path, proj.pcb_path)
    parsed_u1 = next(c for c in parsed.components if c.ref == "U1")
    assert len(parsed_u1.pads) == 4
    assert any(p.width_mm == pytest.approx(2.34, abs=0.01) and p.height_mm == pytest.approx(3.60, abs=0.01) for p in parsed_u1.pads)


def test_easyeda_usb_c_slots_locating_holes_and_passive_value_override(tmp_path: Path) -> None:
    usb_c_payload = {
        "title": "TYPE-C 16PIN 2MD(073)",
        "packageDetail": {
            "title": "USB-C-SMD_TYPE-C-16PIN-2MD-073",
            "dataStr": {
                "head": {"x": 4000.0, "y": 3000.0, "c_para": {"package": "USB-C-SMD_TYPE-C-16PIN-2MD-073"}},
                "shape": [
                    "PAD~RECT~4001.378~3000~2.1654~4.3307~1~~A4B9~0~~0~gge20~0~~Y~0~0~0.1969~0,0",
                    "HOLE~3999.449~3004.213~1.378~gge152~0",
                    "PAD~OVAL~3993.799~3002.165~4.3307~7.4803~11~~13~1.1811~~0~gge114~5.1181~~Y~0~0~0.1969~0,0",
                ],
            },
        },
    }
    fp = parse_easyeda_footprint("C2765186", usb_c_payload)
    assert len(fp.pads) == 3
    holes = [p for p in fp.pads if p.pad_type == "np_thru_hole"]
    slots = [p for p in fp.pads if p.drill_oval_mm is not None]
    assert len(holes) == 1 and holes[0].drill_mm == pytest.approx(0.7, abs=0.01)
    assert len(slots) == 1 and slots[0].drill_mm == pytest.approx(0.6, abs=0.01)
    assert slots[0].drill_oval_mm == pytest.approx(1.3, abs=0.01)

    # Custom passive value without lcsc_override must NOT reuse default 10k LCSC C25804
    r_custom = resolve_verified_part("R2", "resistor_0603", value="4.7k")
    assert r_custom.value == "4.7k"
    assert r_custom.sourcing.lcsc_part is None

    # Default value keeps C25804
    r_default = resolve_verified_part("R3", "resistor_0603", value="10k")
    assert r_default.sourcing.lcsc_part == "C25804"

