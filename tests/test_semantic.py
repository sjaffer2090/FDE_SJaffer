from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from coldchain_agent.data import AS_OF
from coldchain_agent.security import sql_guard
from coldchain_agent.semantic.export import metric_view_spec, to_databricks, to_snowflake
from coldchain_agent.semantic.model import MetricQuery, SemanticError

DEPLOY = Path(__file__).parent.parent / "deploy"


def run(con, model, **query):
    compiled = model.compile(MetricQuery(**query), AS_OF)
    sql_guard.check(compiled.sql, compiled.tables)
    return con.cursor().execute(compiled.sql, compiled.params).fetchall()


def test_metric_matches_hand_written_sql(con, model):
    expected = con.execute(
        """SELECT t.trailer_model, AVG(s.is_spoiled::INT) FROM shipments s
           JOIN trailers t USING (trailer_id) GROUP BY 1 ORDER BY 2 DESC"""
    ).fetchall()
    actual = run(con, model, metric="spoilage_rate", dimensions=["trailer_model"])
    assert [(n, pytest.approx(v)) for n, v in expected] == actual


def test_joins_do_not_inflate_counts(con, model):
    total = con.execute("SELECT COUNT(*) FROM shipments").fetchone()[0]
    by_carrier = run(con, model, metric="shipment_count", dimensions=["carrier", "region"])
    assert sum(row[-1] for row in by_carrier) == total


def test_a_join_that_would_double_count_is_refused(model):
    with pytest.raises(SemanticError, match="double counting"):
        model.join_path("shipments", "readings")


def test_every_metric_works_with_every_dimension(con, model):
    for metric in model.metrics:
        for dimension in model.dimensions:
            assert run(con, model, metric=metric, dimensions=[dimension], last_days=30)


@pytest.mark.parametrize(
    "query", [{"metric": "revenue"}, {"metric": "shipment_count", "dimensions": ["x"]}]
)
def test_unknown_names_are_refused(model, query):
    with pytest.raises(SemanticError):
        model.compile(MetricQuery(**query), AS_OF)


def test_filter_values_are_parameters_not_sql(con, model):
    hostile = "west' OR '1'='1"
    compiled = model.compile(
        MetricQuery(metric="shipment_count", filters={"region": hostile}), AS_OF
    )
    assert hostile not in compiled.sql
    assert con.cursor().execute(compiled.sql, compiled.params).fetchone() == (0,)


def test_query_limits_are_enforced():
    with pytest.raises(ValidationError):
        MetricQuery(metric="shipment_count", limit=10_000)


def test_exports_are_up_to_date(model):
    """Fails if someone edits the model and forgets `coldchain export`."""
    for folder, text in (("snowflake", to_snowflake(model)), ("databricks", to_databricks(model))):
        assert (DEPLOY / folder / "semantic_layer.sql").read_text(encoding="utf-8") == text


def test_exports_cover_every_metric_and_leave_out_personal_data(model):
    for text in (to_snowflake(model), to_databricks(model)):
        assert all(name in text for name in model.metrics)
        assert "driver" not in text


def test_metric_view_uses_nested_join_paths(model):
    spec = yaml.safe_load(yaml.safe_dump(metric_view_spec(model, "readings", "c.s")))
    fields = {f["name"]: f["expr"] for f in spec["fields"]}
    assert fields["region"] == "shipments.trailers.carriers.region"
    assert fields["product"] == "shipments.product_type"
    assert spec["joins"][0]["joins"][0]["joins"][0]["name"] == "carriers"
