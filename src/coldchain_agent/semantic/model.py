"""Semantic layer: business metrics in, one governed SELECT out.

The language model never writes SQL. It picks a metric, dimensions and filters by name,
and this module compiles that choice. Unknown names fail before any query runs.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from importlib.resources import files
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class SemanticError(ValueError):
    """The request does not fit the semantic model."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Entity(Strict):
    primary_key: str
    joins: dict[str, str] = Field(default_factory=dict)


class Dimension(Strict):
    entity: str
    expr: str
    description: str
    synonyms: list[str] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    sensitive: bool = False


class Metric(Strict):
    entity: str
    expr: str
    time_column: str
    description: str
    synonyms: list[str] = Field(default_factory=list)
    format: Literal["number", "percent"] = "number"


class MetricQuery(Strict):
    """What a planner is allowed to ask for."""

    metric: str
    dimensions: list[str] = Field(default_factory=list, max_length=3)
    filters: dict[str, str] = Field(default_factory=dict)
    last_days: int | None = Field(default=None, ge=1, le=366)
    limit: int = Field(default=20, ge=1, le=100)


class CompiledQuery(Strict):
    sql: str
    params: list[str]
    tables: list[str]


class SemanticModel(Strict):
    version: int
    name: str
    entities: dict[str, Entity]
    dimensions: dict[str, Dimension]
    metrics: dict[str, Metric]

    def join_path(self, start: str, target: str) -> list[tuple[str, str, str]]:
        """Return many-to-one joins from start to target as (left, right, key).

        Joins are only declared from the "many" side, so a path that exists cannot
        duplicate fact rows and inflate a metric.
        """
        queue: list[tuple[str, list[tuple[str, str, str]]]] = [(start, [])]
        while queue:
            node, path = queue.pop(0)
            if node == target:
                return path
            for right, key in self.entities[node].joins.items():
                queue.append((right, [*path, (node, right, key)]))
        raise SemanticError(f"'{target}' cannot be reached from '{start}' without double counting")

    def compile(self, query: MetricQuery, as_of: datetime) -> CompiledQuery:
        """Compile to a parameterised SELECT."""
        metric = self.metrics.get(query.metric)
        if metric is None:
            raise SemanticError(f"unknown metric '{query.metric}'")

        used = [*query.dimensions, *query.filters]
        joins: dict[str, str] = {}
        for name in used:
            if name not in self.dimensions:
                raise SemanticError(f"unknown dimension '{name}'")
            for left, right, key in self.join_path(metric.entity, self.dimensions[name].entity):
                joins[right] = f"JOIN {right} ON {left}.{key} = {right}.{key}"

        columns = [
            f"{self.dimensions[d].entity}.{self.dimensions[d].expr} AS {d}"
            for d in query.dimensions
        ]
        # Aggregate over a CTE of the fact table so bare metric columns stay unambiguous.
        inner = [f"{metric.entity}.*", *columns]
        where: list[str] = []
        params: list[str] = []
        for name, value in query.filters.items():
            dimension = self.dimensions[name]
            where.append(f"{dimension.entity}.{dimension.expr} = ?")
            params.append(value)
        if query.last_days:
            where.append(f"{metric.entity}.{metric.time_column} >= CAST(? AS TIMESTAMP)")
            params.append((as_of - timedelta(days=query.last_days)).isoformat())

        sql = f"WITH facts AS (SELECT {', '.join(inner)} FROM {metric.entity}"  # noqa: S608
        if joins:
            sql += " " + " ".join(joins.values())
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f") SELECT {', '.join([*query.dimensions, f'{metric.expr} AS {query.metric}'])}"
        sql += " FROM facts"
        if query.dimensions:
            sql += f" GROUP BY {', '.join(query.dimensions)}"
            sql += f" ORDER BY {query.metric} DESC, {', '.join(query.dimensions)}"
        sql += f" LIMIT {query.limit}"
        return CompiledQuery(sql=sql, params=params, tables=[metric.entity, *joins])


def load_model() -> SemanticModel:
    text = files("coldchain_agent.semantic").joinpath("model.yaml").read_text(encoding="utf-8")
    return SemanticModel.model_validate(yaml.safe_load(text))
