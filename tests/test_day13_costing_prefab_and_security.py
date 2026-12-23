"""Day 13 tests: JLCPCB cost estimator, pre-fab sign-off checklist, Docker/CI files, and security hardening."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from circuiter.agent.sandbox import SandboxError, execute_builder_code
from circuiter.builder import CircuitBuilder
from circuiter.builder.blocks import add_ldo_3v3_stage, add_status_led, add_usbc_power_input
from circuiter.kicad.generator import generate_kicad_project
from circuiter.pcb import estimate_jlcpcb_cost, export_jlcpcb_fab_package, route_pcb, run_prefab_checklist
from circuiter.web import create_app


def _make_sample_ir(layers: int = 2):
    b = CircuitBuilder("day13_cost_board", "USB-C 3.3V test board", width_mm=42.0, height_mm=30.0)
    if layers == 4:
        b.set_4layer_stackup()
    add_usbc_power_input(b)
    add_ldo_3v3_stage(b)
    add_status_led(b)
    return b.build()


def test_jlcpcb_cost_estimator_2layer_vs_4layer_and_feeder_fees() -> None:
    ir2 = _make_sample_ir(layers=2)
    ir4 = _make_sample_ir(layers=4)

    est2 = estimate_jlcpcb_cost(ir2, quantity=5, include_assembly=True)
    est4 = estimate_jlcpcb_cost(ir4, quantity=5, include_assembly=True)
    est_bare = estimate_jlcpcb_cost(ir2, quantity=5, include_assembly=False)

    assert est2.pcb_fab_usd == 2.00
    assert est4.pcb_fab_usd == 7.00
    assert est4.estimated_total_usd > est2.estimated_total_usd
    assert est_bare.smt_setup_usd == 0.0
    assert est_bare.extended_feeder_fees_usd == 0.0
    assert est2.smt_setup_usd == 8.00
    assert est2.estimated_per_board_usd == round(est2.estimated_total_usd / 5, 2)
    assert len(est2.line_items) > 0
    assert len(est2.optimization_tips) > 0


def test_prefab_checklist_passes_routed_board_with_fab_package(tmp_path: Path) -> None:
    ir = _make_sample_ir(layers=2)
    proj = generate_kicad_project(ir, tmp_path / "board")
    route_pcb(proj.pcb_path)
    fab_dir = tmp_path / "fab"
    export_jlcpcb_fab_package(ir, proj.pcb_path, fab_dir)

    rep = run_prefab_checklist(ir, sch_path=proj.sch_path, pcb_path=proj.pcb_path, fab_dir=fab_dir)
    assert rep.ready_to_order is True
    assert rep.fail_count == 0
    by_id = {c.check_id: c for c in rep.checks}
    assert by_id["DATASHEET"].status in {"pass", "warn"}
    assert by_id["KICAD_ERC"].status == "pass"
    assert by_id["KICAD_DRC"].status == "pass"
    assert by_id["FAB_ARTIFACTS"].status == "pass"
    assert by_id["SAFETY_VOLTAGE"].status == "pass"


def test_studio_cost_prefab_endpoints_and_security_headers(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path / "ws")
    client = TestClient(app)

    # Health check & HTTP security headers
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.headers.get("X-Content-Type-Options") == "nosniff"
    assert health.headers.get("X-Frame-Options") == "DENY"
    assert health.headers.get("Referrer-Policy") == "no-referrer"
    assert "camera=()" in health.headers.get("Permissions-Policy", "")

    # Design a board and query /cost and /prefab-check
    design = client.post(
        "/api/design",
        json={"prompt": "Design a USB-C 5V to 3.3V power breakout with status LED", "provider": "demo", "auto_route": True},
    )
    assert design.status_code == 200
    board_id = design.json()["board_id"]

    cost_resp = client.get(f"/api/boards/{board_id}/cost?qty=10")
    assert cost_resp.status_code == 200
    cost_data = cost_resp.json()
    assert cost_data["quantity"] == 10
    assert cost_data["estimated_total_usd"] > 0

    prefab_resp = client.get(f"/api/boards/{board_id}/prefab-check")
    assert prefab_resp.status_code == 200
    prefab_data = prefab_resp.json()
    assert prefab_data["ready_to_order"] is True
    assert prefab_data["fail_count"] == 0


def test_prefab_detects_undersized_line_outline_and_blocks_missing_checks(tmp_path: Path) -> None:
    ir = _make_sample_ir(layers=2)
    # Without sch/pcb/fab_dir, ready_to_order must be False
    rep_bare = run_prefab_checklist(ir)
    assert rep_bare.ready_to_order is False

    # Line-outlined 5x5 mm PCB overrides ir.board dimensions (42x30 mm) and fails BOARD_DIMS
    tiny_pcb = tmp_path / "tiny.kicad_pcb"
    tiny_pcb.write_text(
        '(kicad_pcb (version 20240108) (generator "test")\n'
        '  (gr_line (start 100 100) (end 105 100) (layer "Edge.Cuts"))\n'
        '  (gr_line (start 105 100) (end 105 105) (layer "Edge.Cuts"))\n'
        '  (gr_line (start 105 105) (end 100 105) (layer "Edge.Cuts"))\n'
        '  (gr_line (start 100 105) (end 100 100) (layer "Edge.Cuts"))\n'
        ')\n',
        encoding="utf-8",
    )
    rep_tiny = run_prefab_checklist(ir, pcb_path=tiny_pcb)
    by_id = {c.check_id: c for c in rep_tiny.checks}
    assert by_id["BOARD_DIMS"].status == "fail"
    assert rep_tiny.ready_to_order is False


def test_sandbox_hardening_blocks_format_classdef_and_huge_range() -> None:
    with pytest.raises(SandboxError, match="format"):
        execute_builder_code('x = "{0.__class__}".format(CircuitBuilder)\n')

    with pytest.raises(SandboxError, match="ClassDef"):
        execute_builder_code("class Evil:\n    pass\n")

    with pytest.raises(SandboxError, match="range"):
        execute_builder_code("for i in range(1000000):\n    pass\n")


def test_docker_and_github_ci_files_present() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    dockerfile = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    compose = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
    ci_yml = (repo_root / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "kicad" in dockerfile and "USER circuiter" in dockerfile and "HEALTHCHECK" in dockerfile
    assert "psycopg[binary]" in dockerfile
    assert "circuiter:" in compose and "127.0.0.1:" in compose
    assert "kicad-cli --version" in ci_yml and "pytest -q" in ci_yml
