"""Knowledge graph that joins business facts with metadata lineage.

Two questions SQL answers badly become short walks here:
  * a sensor is faulty: which shipments, products and carriers are affected?
  * a column changes: which metrics break, and who owns the source?
"""

from __future__ import annotations

from typing import Any

import duckdb
import networkx as nx
import sqlglot
from sqlglot import exp

from .metadata.review import Catalog
from .semantic.model import SemanticModel


class KnowledgeGraph:
    def __init__(self) -> None:
        self.graph: Any = nx.DiGraph()

    def _add(self, kind: str, key: str, **attributes: Any) -> str:
        node = f"{kind}:{key}"
        self.graph.add_node(node, kind=kind, **attributes)
        return node

    @classmethod
    def build(
        cls, con: duckdb.DuckDBPyConnection, model: SemanticModel, catalog: Catalog
    ) -> KnowledgeGraph:
        kg = cls()
        add, link = kg._add, kg.graph.add_edge

        for carrier_id, name in con.execute(
            "SELECT carrier_id, carrier_name FROM carriers"
        ).fetchall():
            add("carrier", carrier_id, name=name)
        for trailer_id, carrier_id, sensor_id, trailer_model in con.execute(
            "SELECT trailer_id, carrier_id, sensor_id, trailer_model FROM trailers"
        ).fetchall():
            trailer = add("trailer", trailer_id, model=trailer_model)
            link(add("sensor", sensor_id), trailer, relation="fitted_to")
            link(trailer, f"carrier:{carrier_id}", relation="operated_by")
        for shipment_id, trailer_id, product, notes in con.execute(
            "SELECT shipment_id, trailer_id, product_type, notes FROM shipments"
        ).fetchall():
            shipment = add("shipment", shipment_id, notes=notes)
            link(f"trailer:{trailer_id}", shipment, relation="carried")
            link(shipment, add("product", product), relation="contains")

        for table_name, table in catalog.tables.items():
            source = add("source", table.source_system)
            table_node = add("table", table_name, owner=table.owner)
            link(source, table_node, relation="loads")
            for column in table.columns:
                link(table_node, add("column", f"{table_name}.{column}"), relation="has_column")
        for metric_name, metric in model.metrics.items():
            metric_node = add("metric", metric_name)
            for reference in sqlglot.parse_one(metric.expr).find_all(exp.Column):
                link(f"column:{metric.entity}.{reference.name}", metric_node, relation="feeds")
        return kg

    def _reachable(self, start: str, kind: str) -> list[str]:
        if start not in self.graph:
            raise KeyError(start)
        return sorted(
            n.split(":", 1)[1]
            for n in nx.descendants(self.graph, start)
            if self.graph.nodes[n]["kind"] == kind
        )

    def sensor_impact(self, sensor_id: str) -> dict[str, Any]:
        start = f"sensor:{sensor_id}"
        shipments = self._reachable(start, "shipment")
        return {
            "sensor": sensor_id,
            "shipments": shipments,
            "products": self._reachable(start, "product"),
            "carriers": [
                self.graph.nodes[f"carrier:{c}"]["name"] for c in self._reachable(start, "carrier")
            ],
            "notes": {
                s: self.graph.nodes[f"shipment:{s}"]["notes"]
                for s in shipments
                if self.graph.nodes[f"shipment:{s}"]["notes"]
            },
        }

    def metrics_using(self, table: str, column: str) -> list[str]:
        return self._reachable(f"column:{table}.{column}", "metric")

    def lineage(self, metric: str) -> dict[str, list[str]]:
        node = f"metric:{metric}"
        if node not in self.graph:
            raise KeyError(node)
        found: dict[str, set[str]] = {"columns": set(), "tables": set(), "sources": set()}
        for ancestor in nx.ancestors(self.graph, node):
            kind, key = ancestor.split(":", 1)
            found[f"{kind}s"].add(key)
        owners = {self.graph.nodes[f"table:{t}"]["owner"] for t in found["tables"]}
        return {**{k: sorted(v) for k, v in found.items()}, "owners": sorted(owners)}
