"""Tests for tighter hot-loop placement, 45-degree octilinear routing, inductor EMI keepouts,
and vendor evaluation board (EVM) + datasheet-grounded SFT corpus."""

from __future__ import annotations

import math
import json
from pathlib import Path

from circuiter.agent.board_rag import retrieve_verified_boards
from circuiter.agent.sandbox import execute_builder_code
from circuiter.checks.datasheet import run_datasheet_checks
from circuiter.data.eval_board_seeds import get_eval_board_seeds
from circuiter.data.synthetic import generate_synthetic_dataset, get_all_synthetic_seeds
from circuiter.kicad.cli import find_kicad_cli, run_drc
from circuiter.kicad.generator import generate_kicad_project
from circuiter.pcb.placement import auto_place_board
from circuiter.pcb.router import (
    is_sensitive_net_name,
    is_switching_net_name,
    route_pcb,
)


def _get_evm_seed(seed_id: str):
    for s in get_eval_board_seeds():
        if s.seed_id == seed_id:
            return s
    raise AssertionError(f"Missing EVM seed {seed_id}")


def test_buck_evm_tight_hot_loop_placement_and_45deg_emi_routing(tmp_path: Path) -> None:
    """Verify MP1584EN buck EVM gets tight hot-loop placement, feedback isolation, 45° routing,
    inductor EMI keepout zones, and 0 KiCad 8 DRC errors."""
    seed = _get_evm_seed("evm_mps_ev1584_12v_5v_buck")
    ir = auto_place_board(execute_builder_code(seed.builder_code), force=True)

    by_ref = {c.ref: c for c in ir.components}
    u1, l1, c_in, r_fb1 = by_ref["U1"], by_ref["L1"], by_ref["C_IN"], by_ref["R_FB1"]
    assert u1.x_mm is not None and l1.x_mm is not None and r_fb1.x_mm is not None and c_in.x_mm is not None

    # Hot-loop inductor L1 and input cap C_IN stay tightly clustered next to U1
    dist_u1_l1 = math.hypot(u1.x_mm - l1.x_mm, (u1.y_mm or 0.0) - (l1.y_mm or 0.0))
    dist_u1_cin = math.hypot(u1.x_mm - c_in.x_mm, (u1.y_mm or 0.0) - (c_in.y_mm or 0.0))
    assert dist_u1_l1 < 13.0, f"Expected tight U1-L1 hot loop (<13mm), got {dist_u1_l1:.2f}mm"
    assert dist_u1_cin < 14.0, f"Expected tight U1-C_IN decoupling (<14mm), got {dist_u1_cin:.2f}mm"

    # Feedback divider R_FB1 sits on the quiet side of U1 away from L1 magnetic flux
    dist_rfb_l1 = math.hypot(r_fb1.x_mm - l1.x_mm, (r_fb1.y_mm or 0.0) - (l1.y_mm or 0.0))
    assert dist_rfb_l1 > dist_u1_l1 * 0.85, (
        f"Expected feedback divider R_FB1 kept away from inductor L1 (got {dist_rfb_l1:.2f}mm)"
    )

    # Route with upgraded 45° octilinear + EMI-keepout router
    proj = generate_kicad_project(ir, tmp_path / "mp1584_evm")
    res = route_pcb(proj.pcb_path)
    assert res.routing_style == "octilinear_45deg"
    assert res.emi_keepout_cells > 0
    assert res.diagonal_segments > 0 or res.chamfers_applied > 0
    assert res.nets_routed == res.nets_total, f"Unrouted nets: {res.unrouted_nets}"

    if find_kicad_cli() is not None:
        drc = run_drc(proj.pcb_path)
        assert drc.error_count == 0, f"Unexpected KiCad DRC errors: {drc.violations}"


def test_switching_and_sensitive_net_classification() -> None:
    assert is_switching_net_name("SW")
    assert is_switching_net_name("SW_NODE")
    assert is_switching_net_name("BST")
    assert not is_switching_net_name("I2C_SDA")

    assert is_sensitive_net_name("FB")
    assert is_sensitive_net_name("I2C_SDA")
    assert is_sensitive_net_name("USB_DP")
    assert is_sensitive_net_name("AIN_FILT")
    assert not is_sensitive_net_name("GND")


def test_eval_board_seeds_datasheet_clean_and_rag_indexed(tmp_path: Path) -> None:
    evm_seeds = get_eval_board_seeds()
    assert len(evm_seeds) >= 20

    # All EVM seeds execute cleanly and pass datasheet checks with 0 errors
    for seed in evm_seeds:
        if seed.mode == "edit":
            assert seed.base_code
            before = execute_builder_code(seed.base_code)
            ir = execute_builder_code(seed.builder_code, existing_ir=before)
        else:
            ir = execute_builder_code(seed.builder_code)
        ds = run_datasheet_checks(ir)
        assert ds.error_count == 0, f"{seed.seed_id} had datasheet errors: {ds.findings}"

    # Full corpus now has 90+ seeds
    all_seeds = get_all_synthetic_seeds(include_expanded=True)
    assert len(all_seeds) >= 90

    # Datasheet context is injected into SFT user prompts
    subset = evm_seeds[:2]
    rep = generate_synthetic_dataset(
        tmp_path / "traces.jsonl",
        out_sft_jsonl=tmp_path / "sft.jsonl",
        seeds=subset,
        include_datasheet_context=True,
        require_kicad=False,
    )
    assert rep.verified_kept == 2
    first_sft = json.loads((tmp_path / "sft.jsonl").read_text(encoding="utf-8").splitlines()[0])
    user_content = first_sft["messages"][1]["content"]
    assert "Relevant Datasheet Notes" in user_content

    # Few-Shot Board RAG retrieves vendor EVM buck boards for buck prompts
    hits = retrieve_verified_boards(
        "Design a 12V to 5V MP1584EN buck converter evaluation board with low EMI",
        mode="design",
        top_k=3,
    )
    assert hits and any(h.example.example_id.startswith("evm_") for h in hits)
