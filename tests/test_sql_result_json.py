"""SQL results containing non-JSON DuckDB types must serialize everywhere downstream.

DuckDB returns Python ``date``/``datetime``/``Decimal``/``UUID``/... objects, which
``json.dumps`` rejects. ``execute_sql`` normalizes rows at the source so every
consumer (truncation, TOON, recipes, CSV, chained SQL) gets plain JSON values.
"""

from __future__ import annotations

import json
import math

import pytest

from api_agent.executor import execute_sql, truncate_for_context
from api_agent.utils.csv import to_csv
from api_agent.utils.jsonable import to_jsonable

DATA = {"t": [{"a": 1}]}

TYPED_SQL = """
SELECT
    DATE '2026-01-01'                         AS d,
    TIMESTAMP '2026-01-01 10:00:00'           AS ts,
    TIMESTAMPTZ '2026-01-01 10:00:00+00'      AS tz,
    TIME '10:30:00'                           AS tm,
    1.50::DECIMAL(5,2)                        AS dec,
    123456789012345678.12::DECIMAL(20,2)      AS big_dec,
    INTERVAL 1 DAY                            AS iv,
    '6f1c1f6e-3c2b-4a59-9a3a-0e1b5a4f2c11'::UUID AS u,
    'hi'::BLOB                                AS b,
    '\\xFF'::BLOB                             AS bad_b,
    [DATE '2026-01-02']                       AS l,
    {'k': DATE '2026-01-03'}                  AS s,
    'NaN'::DOUBLE                             AS nan
FROM t
"""


@pytest.fixture
def row() -> dict:
    res = execute_sql(DATA, TYPED_SQL)
    assert res["success"], res
    return res["result"][0]


def test_execute_sql_rows_are_json_serializable(row: dict) -> None:
    json.dumps(row, allow_nan=False)


def test_temporal_values_become_iso_strings(row: dict) -> None:
    assert row["d"] == "2026-01-01"
    assert row["ts"] == "2026-01-01T10:00:00"
    assert row["tz"] == "2026-01-01T10:00:00+00:00"
    assert row["tm"] == "10:30:00"


def test_decimals_keep_value(row: dict) -> None:
    assert row["dec"] == 1.5
    # Not exactly representable as float -> kept as exact string
    assert row["big_dec"] == "123456789012345678.12"


def test_other_types(row: dict) -> None:
    assert row["iv"] == "1 day, 0:00:00"
    assert row["u"] == "6f1c1f6e-3c2b-4a59-9a3a-0e1b5a4f2c11"
    assert row["b"] == "hi"
    assert row["bad_b"] == "base64:/w=="
    assert row["nan"] is None


def test_nested_values_are_converted(row: dict) -> None:
    assert row["l"] == ["2026-01-02"]
    assert row["s"] == {"k": "2026-01-03"}


def test_plain_values_untouched() -> None:
    res = execute_sql(DATA, "SELECT 1 AS i, 2.5 AS f, 'x' AS s, NULL AS n, true AS b FROM t")
    assert res["result"] == [{"i": 1, "f": 2.5, "s": "x", "n": None, "b": True}]


def test_truncation_handles_temporal_rows() -> None:
    res = execute_sql(DATA, "SELECT DATE '2026-01-01' + i::INT AS d FROM range(500) r(i)")
    out = truncate_for_context(res["result"], "dates", max_chars=200)
    assert out["truncated"] is True
    assert out["data"][0] == {"d": "2026-01-01"}


def test_results_can_be_chained_into_another_query() -> None:
    first = execute_sql(DATA, "SELECT DATE '2026-01-01' AS d, 1.5::DECIMAL(5,2) AS x FROM t")
    second = execute_sql({"prev": first["result"]}, "SELECT d, x * 2 AS y FROM prev")
    assert second["success"], second
    assert second["result"] == [{"d": "2026-01-01", "y": 3.0}]


def test_csv_of_temporal_rows() -> None:
    res = execute_sql(DATA, "SELECT DATE '2026-01-01' AS d FROM t")
    assert to_csv(res["result"]).splitlines() == ["d", "2026-01-01"]


def test_to_jsonable_infinite_floats() -> None:
    assert to_jsonable([math.inf, -math.inf, 1.0]) == [None, None, 1.0]


def test_to_jsonable_tuple_and_set_become_lists() -> None:
    assert to_jsonable((1, 2)) == [1, 2]
    assert to_jsonable({3}) == [3]
