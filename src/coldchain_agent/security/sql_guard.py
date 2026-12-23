"""Allow one read-only SELECT over known tables, and nothing else.

It checks our own compiled SQL, and more importantly SQL that a vendor service
(Cortex Analyst) wrote for us.
"""

from __future__ import annotations

from collections.abc import Collection

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# Functions that read files or reach the network from inside a SELECT.
BLOCKED_FUNCTION_PREFIXES = ("read_", "http", "system$", "ai_", "glob", "parquet_", "sniff_")


class UnsafeSQL(ValueError):
    """The statement is not a plain read of allowed tables."""


def check(sql: str, allowed_tables: Collection[str], dialect: str = "duckdb") -> None:
    try:
        statements = [s for s in sqlglot.parse(sql, dialect=dialect) if s is not None]
    except SqlglotError as error:
        raise UnsafeSQL("SQL could not be parsed") from error
    if len(statements) != 1:
        raise UnsafeSQL("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise UnsafeSQL("only SELECT is allowed")
    if tree.find(exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command, exp.Into):
        raise UnsafeSQL("statement modifies data")

    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeSQL("table functions are not allowed")
        qualified = ".".join(p.name for p in table.parts).lower()
        is_cte = len(table.parts) == 1 and qualified in ctes
        if not is_cte and qualified not in allowed:
            raise UnsafeSQL(f"table '{qualified}' is not allowed")
    for function in tree.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if name.lower().startswith(BLOCKED_FUNCTION_PREFIXES):
            raise UnsafeSQL(f"function '{name}' is not allowed")
