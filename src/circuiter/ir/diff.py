"""Hardware Diff engine for CircuitIR.

Compares two CircuitIR versions (before -> after) and produces a reviewable
PR-style summary: parts added/removed/changed, nets changed, BOM cost delta,
and electrical risk flags.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from circuiter.ir.schema import CircuitIR, ComponentSpec, NetSpec


class ComponentChange(BaseModel):
    ref: str
    change_type: str  # "added" | "removed" | "modified"
    before_summary: Optional[str] = None
    after_summary: Optional[str] = None
    changed_fields: list[str] = Field(default_factory=list)


class NetChange(BaseModel):
    net_name: str
    change_type: str  # "added" | "removed" | "modified"
    added_endpoints: list[str] = Field(default_factory=list)
    removed_endpoints: list[str] = Field(default_factory=list)


class CircuitDiff(BaseModel):
    before_project: str
    after_project: str
    component_changes: list[ComponentChange] = Field(default_factory=list)
    net_changes: list[NetChange] = Field(default_factory=list)
    bom_cost_before_usd: float = 0.0
    bom_cost_after_usd: float = 0.0
    bom_cost_delta_usd: float = 0.0
    risk_flags: list[str] = Field(default_factory=list)

    def to_markdown(self) -> str:
        """Render a clean human-readable hardware diff summary."""
        lines = [
            f"## Hardware Diff: `{self.before_project}` -> `{self.after_project}`",
            f"- **Estimated BOM cost:** ${self.bom_cost_before_usd:.2f} -> ${self.bom_cost_after_usd:.2f} "
            f"({self.bom_cost_delta_usd:+.2f} USD)",
        ]
        if self.component_changes:
            lines.append("\n### Components")
            for ch in self.component_changes:
                if ch.change_type == "added":
                    lines.append(f"- **+ {ch.ref}**: {ch.after_summary}")
                elif ch.change_type == "removed":
                    lines.append(f"- **- {ch.ref}**: {ch.before_summary}")
                else:
                    fields = ", ".join(ch.changed_fields)
                    lines.append(
                        f"- **~ {ch.ref}** ({fields}): {ch.before_summary} -> {ch.after_summary}"
                    )
        if self.net_changes:
            lines.append("\n### Nets")
            for nc in self.net_changes:
                if nc.change_type == "added":
                    lines.append(f"- **+ {nc.net_name}**: {', '.join(nc.added_endpoints)}")
                elif nc.change_type == "removed":
                    lines.append(f"- **- {nc.net_name}**: {', '.join(nc.removed_endpoints)}")
                else:
                    parts = []
                    if nc.added_endpoints:
                        parts.append(f"added [{', '.join(nc.added_endpoints)}]")
                    if nc.removed_endpoints:
                        parts.append(f"removed [{', '.join(nc.removed_endpoints)}]")
                    lines.append(f"- **~ {nc.net_name}**: {'; '.join(parts)}")
        if self.risk_flags:
            lines.append("\n### Risk Flags")
            for flag in self.risk_flags:
                lines.append(f"- {flag}")
        return "\n".join(lines)


def _comp_summary(c: ComponentSpec) -> str:
    lcsc = f" [{c.sourcing.lcsc_part}]" if c.sourcing.lcsc_part else ""
    return f"{c.name} ({c.value}, {c.footprint}){lcsc}"


def _endpoint_set(net: NetSpec) -> set[str]:
    return {f"{ep.ref}.{ep.pin}" for ep in net.endpoints}


def diff_circuits(before: CircuitIR, after: CircuitIR) -> CircuitDiff:
    """Compute a structured hardware diff between two CircuitIR objects."""
    before_comps = {c.ref: c for c in before.components}
    after_comps = {c.ref: c for c in after.components}

    comp_changes: list[ComponentChange] = []
    risk_flags: list[str] = []

    for ref in sorted(set(before_comps) | set(after_comps)):
        if ref not in before_comps:
            comp_changes.append(
                ComponentChange(
                    ref=ref,
                    change_type="added",
                    after_summary=_comp_summary(after_comps[ref]),
                )
            )
        elif ref not in after_comps:
            comp_changes.append(
                ComponentChange(
                    ref=ref,
                    change_type="removed",
                    before_summary=_comp_summary(before_comps[ref]),
                )
            )
            if before_comps[ref].category in {"regulator", "mcu"}:
                risk_flags.append(f"Removed core {before_comps[ref].category} component {ref}.")
        else:
            b, a = before_comps[ref], after_comps[ref]
            changed_fields: list[str] = []
            for field in ("name", "value", "footprint", "category"):
                if getattr(b, field) != getattr(a, field):
                    changed_fields.append(field)
            if b.sourcing.lcsc_part != a.sourcing.lcsc_part:
                changed_fields.append("lcsc_part")
            if changed_fields:
                comp_changes.append(
                    ComponentChange(
                        ref=ref,
                        change_type="modified",
                        before_summary=_comp_summary(b),
                        after_summary=_comp_summary(a),
                        changed_fields=changed_fields,
                    )
                )
                if "footprint" in changed_fields:
                    risk_flags.append(
                        f"Footprint changed on {ref} ({b.footprint} -> {a.footprint}); re-layout required."
                    )

    before_nets = {n.name: n for n in before.nets}
    after_nets = {n.name: n for n in after.nets}
    net_changes: list[NetChange] = []

    for net_name in sorted(set(before_nets) | set(after_nets)):
        if net_name not in before_nets:
            net_changes.append(
                NetChange(
                    net_name=net_name,
                    change_type="added",
                    added_endpoints=sorted(_endpoint_set(after_nets[net_name])),
                )
            )
        elif net_name not in after_nets:
            net_changes.append(
                NetChange(
                    net_name=net_name,
                    change_type="removed",
                    removed_endpoints=sorted(_endpoint_set(before_nets[net_name])),
                )
            )
            if before_nets[net_name].is_power:
                risk_flags.append(f"Power net '{net_name}' was removed.")
        else:
            b_eps = _endpoint_set(before_nets[net_name])
            a_eps = _endpoint_set(after_nets[net_name])
            if b_eps != a_eps:
                net_changes.append(
                    NetChange(
                        net_name=net_name,
                        change_type="modified",
                        added_endpoints=sorted(a_eps - b_eps),
                        removed_endpoints=sorted(b_eps - a_eps),
                    )
                )
            if before_nets[net_name].voltage_v != after_nets[net_name].voltage_v:
                risk_flags.append(
                    f"Net '{net_name}' voltage changed: {before_nets[net_name].voltage_v}V -> "
                    f"{after_nets[net_name].voltage_v}V. Verify all connected IC ratings."
                )

    cost_before = before.estimated_bom_cost_usd()
    cost_after = after.estimated_bom_cost_usd()
    return CircuitDiff(
        before_project=before.project_name,
        after_project=after.project_name,
        component_changes=comp_changes,
        net_changes=net_changes,
        bom_cost_before_usd=cost_before,
        bom_cost_after_usd=cost_after,
        bom_cost_delta_usd=round(cost_after - cost_before, 4),
        risk_flags=risk_flags,
    )
