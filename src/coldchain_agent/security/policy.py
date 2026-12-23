"""Decide what a role may ask. Enforced in code, before any query runs."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..semantic.model import MetricQuery, SemanticModel


@dataclass(frozen=True)
class Role:
    name: str
    may_see_sensitive: bool = False
    # Row scope: filters added to every query, whatever the user asked.
    row_filters: dict[str, str] = field(default_factory=dict)
    # Which documents the role may search.
    audiences: frozenset[str] = frozenset({"all"})


ROLES = {
    "analyst": Role("analyst"),
    "west_manager": Role("west_manager", row_filters={"region": "west"}),
    "ops_lead": Role("ops_lead", may_see_sensitive=True, audiences=frozenset({"all", "ops"})),
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    needs_approval: bool = False
    reason: str = ""
    query: MetricQuery | None = None


def authorise(role: Role, query: MetricQuery, model: SemanticModel) -> Decision:
    used = [*query.dimensions, *query.filters]
    sensitive = [n for n in used if n in model.dimensions and model.dimensions[n].sensitive]
    if sensitive and not role.may_see_sensitive:
        return Decision(False, reason=f"role '{role.name}' may not use {', '.join(sensitive)}")
    for name, required in role.row_filters.items():
        asked = query.filters.get(name)
        if asked is not None and asked != required:
            return Decision(False, reason=f"role '{role.name}' is limited to {name} = {required}")
    scoped = query.model_copy(update={"filters": {**query.filters, **role.row_filters}})
    return Decision(True, needs_approval=bool(sensitive), query=scoped)
