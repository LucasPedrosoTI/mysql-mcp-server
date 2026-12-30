"""Tests for the read-only SQL filter and LIMIT injection."""

from __future__ import annotations

import pytest

from mysql_mcp.safety import (
    DEFAULT_ROW_LIMIT,
    MAX_ROW_LIMIT,
    UnsafeStatementError,
    apply_limit,
    assert_read_only,
    clamp_row_limit,
    is_read_only,
)


def test_is_read_only_accepts_select():
    assert is_read_only("SELECT 1")


def test_is_read_only_accepts_show():
    assert is_read_only("SHOW DATABASES")


def test_is_read_only_accepts_describe():
    assert is_read_only("DESCRIBE appdb.transactions")


def test_is_read_only_accepts_explain():
    assert is_read_only("EXPLAIN SELECT * FROM t")


def test_is_read_only_accepts_with_cte_select():
    assert is_read_only("WITH x AS (SELECT 1) SELECT * FROM x")


def test_is_read_only_accepts_use():
    assert is_read_only("USE appdb")


def test_is_read_only_rejects_insert():
    assert not is_read_only("INSERT INTO t VALUES (1)")


def test_is_read_only_rejects_update():
    assert not is_read_only("UPDATE t SET a=1")


def test_is_read_only_rejects_delete():
    assert not is_read_only("DELETE FROM t")


def test_is_read_only_rejects_drop():
    assert not is_read_only("DROP TABLE t")


def test_is_read_only_rejects_truncate():
    assert not is_read_only("TRUNCATE TABLE t")


def test_is_read_only_rejects_mixed_select_and_update():
    assert not is_read_only("SELECT 1; UPDATE t SET a=1")


def test_is_read_only_rejects_empty_string():
    assert not is_read_only("")


def test_is_read_only_ignores_leading_comment():
    assert is_read_only("-- a comment\nSELECT 1")


def test_assert_read_only_raises_for_insert():
    with pytest.raises(UnsafeStatementError):
        assert_read_only("INSERT INTO t VALUES (1)")


def test_assert_read_only_passes_for_select():
    assert_read_only("SELECT 1")  # should not raise


def test_clamp_row_limit_uses_default_for_none():
    assert clamp_row_limit(None) == DEFAULT_ROW_LIMIT


def test_clamp_row_limit_caps_above_maximum():
    assert clamp_row_limit(10**9) == MAX_ROW_LIMIT


def test_clamp_row_limit_floors_below_one():
    assert clamp_row_limit(0) == 1


def test_clamp_row_limit_passes_through_in_range():
    assert clamp_row_limit(50) == 50


def test_apply_limit_appends_when_missing():
    out = apply_limit("SELECT * FROM t", 100)
    assert out.upper().endswith("LIMIT 100")


def test_apply_limit_skips_when_present():
    sql = "SELECT * FROM t LIMIT 5"
    assert apply_limit(sql, 100) == sql


def test_apply_limit_skips_show_statements():
    sql = "SHOW DATABASES"
    assert apply_limit(sql, 100) == sql


def test_apply_limit_skips_multi_statement():
    sql = "SELECT 1; SELECT 2"
    assert apply_limit(sql, 100) == sql


def test_apply_limit_strips_trailing_semicolon():
    out = apply_limit("SELECT * FROM t;", 50)
    assert out == "SELECT * FROM t LIMIT 50"
