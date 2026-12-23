from datetime import timedelta

import pytest
from langgraph.types import Command

from coldchain_agent.data import AS_OF
from coldchain_agent.knowledge_graph import KnowledgeGraph
from coldchain_agent.metadata.review import (
    build_review,
    check_freshness,
    check_schema,
    trusted_tables,
    with_seeded_gaps,
)

CONFIG = {"configurable": {"thread_id": "t"}}


def test_shipped_catalog_is_clean(con, model, catalog):
    result = build_review(con, model, AS_OF).invoke({"catalog": catalog, "findings": []}, CONFIG)
    assert result["findings"] == []
    assert result["trusted_tables"] == list(catalog.tables)


def test_seeded_gaps_are_found_and_the_fix_waits_for_a_person(con, model, catalog):
    review = build_review(con, model, AS_OF)
    broken = with_seeded_gaps(catalog)
    paused = review.invoke({"catalog": broken, "findings": []}, CONFIG)
    assert {(f.table, f.check) for f in paused["findings"]} == {
        ("carriers", "sensitivity"),
        ("trailers", "ownership"),
        ("shipments", "description"),
    }
    assert paused["trusted_tables"] == ["shipments", "readings"]
    assert paused["__interrupt__"][0].value["dimensions_affected"] == ["carrier", "region"]

    result = review.invoke(Command(resume="approve"), CONFIG)
    assert result["catalog"].tables["carriers"].columns["contact_email"].tags == ["pii"]
    assert broken.tables["carriers"].columns["contact_email"].tags == []
    # Approval fixes the catalog. Trust comes back only after a new review.
    assert "carriers" not in result["trusted_tables"]
    assert "carriers" in trusted_tables(con, model, result["catalog"], AS_OF)


def test_rejected_fix_changes_nothing(con, model, catalog):
    review = build_review(con, model, AS_OF)
    review.invoke({"catalog": with_seeded_gaps(catalog), "findings": []}, CONFIG)
    result = review.invoke(Command(resume="reject"), CONFIG)
    assert result["applied"] == []


def test_schema_drift_and_stale_data_block(con, catalog):
    drifted = catalog.model_copy(deep=True)
    drifted.tables["trailers"].columns["ghost"] = drifted.tables["trailers"].columns.pop(
        "sensor_id"
    )
    assert {f.column for f in check_schema(drifted, con)} == {"ghost", "sensor_id"}
    late = check_freshness(catalog, con, AS_OF + timedelta(days=10))
    assert {f.table for f in late} == {"shipments", "readings"}


@pytest.fixture(scope="module")
def kg(con, model, catalog):
    return KnowledgeGraph.build(con, model, catalog)


def test_sensor_impact_matches_sql(kg, con):
    expected = con.execute(
        """SELECT DISTINCT shipment_id FROM shipments JOIN trailers USING (trailer_id)
           WHERE sensor_id = 'S05' ORDER BY 1"""
    ).fetchall()
    assert kg.sensor_impact("S05")["shipments"] == [s for (s,) in expected]


def test_lineage_runs_both_ways(kg):
    assert kg.metrics_using("shipments", "is_spoiled") == ["spoilage_rate"]
    lineage = kg.lineage("excursion_rate")
    assert lineage["columns"] == ["readings.is_excursion"]
    assert lineage["owners"] == ["iot-platform"]
    with pytest.raises(KeyError):
        kg.lineage("revenue")
