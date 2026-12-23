"""LangGraph workflow that decides if table metadata is good enough for an agent.

Four checks run in parallel. Code scores each table, the workflow proposes fixes, and a
person approves them. Tables with a blocking finding are withheld from the data agent.
"""

from __future__ import annotations

import operator
from datetime import datetime
from importlib.resources import files
from typing import Annotated, Any, Literal, TypedDict

import duckdb
import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from ..security.pii import classify_column
from ..semantic.model import SemanticModel


class Column(BaseModel):
    description: str = ""
    tags: list[str] = Field(default_factory=list)


class Table(BaseModel):
    owner: str = ""
    source_system: str
    description: str = ""
    freshness_column: str | None = None
    max_staleness_hours: int
    columns: dict[str, Column]


class Catalog(BaseModel):
    tables: dict[str, Table]


class Finding(BaseModel):
    table: str
    column: str | None = None
    check: str
    severity: Literal["blocking", "warning"]
    message: str
    proposed_tag: str | None = None


class ReviewState(TypedDict, total=False):
    catalog: Catalog
    findings: Annotated[list[Finding], operator.add]
    scores: dict[str, int]
    trusted_tables: list[str]
    applied: list[str]


def load_catalog() -> Catalog:
    text = files("coldchain_agent.metadata").joinpath("catalog.yaml").read_text(encoding="utf-8")
    return Catalog.model_validate(yaml.safe_load(text))


def with_seeded_gaps(catalog: Catalog) -> Catalog:
    """Return a copy with typical real-world gaps, for the demo and the tests."""
    copy = catalog.model_copy(deep=True)
    copy.tables["carriers"].columns["contact_email"].tags = []
    copy.tables["shipments"].columns["product_type"].description = ""
    copy.tables["trailers"].owner = ""
    return copy


def check_completeness(catalog: Catalog) -> list[Finding]:
    found = []
    for name, table in catalog.tables.items():
        if not table.owner:
            found.append(
                Finding(
                    table=name, check="ownership", severity="blocking", message="table has no owner"
                )
            )
        for column, meta in table.columns.items():
            if not meta.description:
                found.append(
                    Finding(
                        table=name,
                        column=column,
                        check="description",
                        severity="warning",
                        message="column has no description",
                    )
                )
    return found


def check_schema(catalog: Catalog, con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Compare the catalog with the columns that really exist."""
    found = []
    for name, table in catalog.tables.items():
        actual = {
            r[0]
            for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [name]
            ).fetchall()
        }
        for column in sorted(actual ^ set(table.columns)):
            where = "warehouse but not in the catalog" if column in actual else "catalog only"
            found.append(
                Finding(
                    table=name,
                    column=column,
                    check="schema_drift",
                    severity="blocking",
                    message=f"column is in the {where}",
                )
            )
    return found


def check_sensitivity(catalog: Catalog, con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Sample the data itself. A missing tag means masking policies never apply."""
    found = []
    for name, table in catalog.tables.items():
        result = con.execute(f'SELECT * FROM "{name}" LIMIT 200')  # noqa: S608 - catalog name
        columns = [c[0] for c in result.description or []]
        for column, values in zip(columns, zip(*result.fetchall(), strict=True), strict=False):
            kind = classify_column(values)
            meta = table.columns.get(column)
            if kind and meta and not {"pii", "untrusted_text"} & set(meta.tags):
                found.append(
                    Finding(
                        table=name,
                        column=column,
                        check="sensitivity",
                        severity="blocking",
                        message=f"looks like {kind} but has no pii tag",
                        proposed_tag="pii",
                    )
                )
    return found


def check_freshness(
    catalog: Catalog, con: duckdb.DuckDBPyConnection, as_of: datetime
) -> list[Finding]:
    found = []
    for name, table in catalog.tables.items():
        if not table.freshness_column:
            continue
        sql = f'SELECT MAX("{table.freshness_column}") FROM "{name}"'  # noqa: S608 - catalog name
        row = con.execute(sql).fetchone()
        latest = row[0] if row else None
        hours = (as_of - latest).total_seconds() / 3600 if latest else float("inf")
        if hours > table.max_staleness_hours:
            found.append(
                Finding(
                    table=name,
                    check="freshness",
                    severity="blocking",
                    message=f"latest row is {hours:.0f} hours old",
                )
            )
    return found


def build_review(con: duckdb.DuckDBPyConnection, model: SemanticModel, as_of: datetime) -> Any:
    """Compile the review graph. It pauses for approval only when it has a fix to propose."""

    def score(state: ReviewState) -> ReviewState:
        scores = {name: 100 for name in state["catalog"].tables}
        blocked = set()
        for finding in state["findings"]:
            scores[finding.table] -= 40 if finding.severity == "blocking" else 5
            if finding.severity == "blocking":
                blocked.add(finding.table)
        return {
            "scores": {name: max(value, 0) for name, value in scores.items()},
            "trusted_tables": [name for name in scores if name not in blocked],
        }

    def approve(state: ReviewState) -> ReviewState:
        fixes = [f for f in state["findings"] if f.proposed_tag]
        if not fixes:
            return {"applied": []}
        proposals = [f"{f.table}.{f.column} += {f.proposed_tag}" for f in fixes]
        affected = [n for n, d in model.dimensions.items() if d.entity in {f.table for f in fixes}]
        answer = interrupt({"proposals": proposals, "dimensions_affected": affected})
        if answer != "approve":
            return {"applied": []}
        catalog = state["catalog"].model_copy(deep=True)
        for fix in fixes:
            catalog.tables[fix.table].columns[str(fix.column)].tags.append(str(fix.proposed_tag))
        # Trust is not granted here. The corrected catalog has to pass a fresh review.
        return {"catalog": catalog, "applied": proposals}

    checks = {
        "completeness": lambda s: {"findings": check_completeness(s["catalog"])},
        "schema": lambda s: {"findings": check_schema(s["catalog"], con.cursor())},
        "sensitivity": lambda s: {"findings": check_sensitivity(s["catalog"], con.cursor())},
        "freshness": lambda s: {"findings": check_freshness(s["catalog"], con.cursor(), as_of)},
    }
    graph: Any = StateGraph(ReviewState)
    graph.add_node("score", score)
    graph.add_node("approve", approve)
    for name, check in checks.items():
        graph.add_node(name, check)
        graph.add_edge(START, name)
    graph.add_edge(list(checks), "score")
    graph.add_edge("score", "approve")
    graph.add_edge("approve", END)
    # Checkpoints may only revive the types this graph stores.
    serde = JsonPlusSerializer(allowed_msgpack_modules=[Catalog, Finding])
    return graph.compile(checkpointer=InMemorySaver(serde=serde))


def trusted_tables(
    con: duckdb.DuckDBPyConnection, model: SemanticModel, catalog: Catalog, as_of: datetime
) -> set[str]:
    review = build_review(con, model, as_of)
    config = {"configurable": {"thread_id": "trust"}}
    return set(review.invoke({"catalog": catalog, "findings": []}, config)["trusted_tables"])
