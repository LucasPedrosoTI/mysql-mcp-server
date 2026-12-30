"""SQL safety filter and LIMIT injection."""

from __future__ import annotations

import sqlparse
from sqlparse.sql import Statement
from sqlparse.tokens import DML, Keyword

READ_ONLY_DMLS = {"SELECT"}
READ_ONLY_KEYWORDS = {"SHOW", "DESCRIBE", "DESC", "EXPLAIN", "USE", "WITH"}
DEFAULT_ROW_LIMIT = 200
MAX_ROW_LIMIT = 5000


class UnsafeStatementError(ValueError):
    """Raised when a statement is rejected by the read-only filter."""


def _split_statements(sql: str) -> list[Statement]:
    return [s for s in sqlparse.parse(sql) if str(s).strip()]


def _first_keyword(stmt: Statement) -> str | None:
    for token in stmt.flatten():
        if token.is_whitespace:
            continue
        ttype = token.ttype
        if ttype is None:
            continue
        # sqlparse subclasses keywords (e.g. Token.Keyword.CTE for WITH).
        # ``in`` on a _TokenType walks the ancestor chain.
        if ttype in DML or ttype in Keyword:
            return token.normalized.upper()
        if "Comment" in str(ttype) or "Punctuation" in str(ttype):
            continue
    return None


def is_read_only(sql: str) -> bool:
    """True iff every statement in ``sql`` is a permitted read-only statement."""
    statements = _split_statements(sql)
    if not statements:
        return False
    for stmt in statements:
        keyword = _first_keyword(stmt)
        if keyword is None:
            return False
        if keyword in READ_ONLY_DMLS:
            continue
        if keyword in READ_ONLY_KEYWORDS:
            continue
        return False
    return True


def assert_read_only(sql: str) -> None:
    if not is_read_only(sql):
        raise UnsafeStatementError(
            "Only SELECT, SHOW, DESCRIBE, EXPLAIN, USE and WITH-SELECT statements are "
            "allowed via the read-only `query` tool. Use `execute_write` for mutations."
        )


def clamp_row_limit(value: int | None) -> int:
    if value is None:
        return DEFAULT_ROW_LIMIT
    if value < 1:
        return 1
    return min(value, MAX_ROW_LIMIT)


def apply_limit(sql: str, limit: int) -> str:
    """Append ``LIMIT n`` to a single SELECT-like statement when one is missing.

    Conservative: if multiple statements or a non-SELECT, returns the SQL unchanged
    and lets the caller cap rows server-side after fetching.
    """
    statements = _split_statements(sql)
    if len(statements) != 1:
        return sql
    stmt = statements[0]
    keyword = _first_keyword(stmt)
    if keyword not in {"SELECT", "WITH"}:
        return sql
    text = str(stmt).rstrip().rstrip(";")
    if " LIMIT " in text.upper():
        return text
    return f"{text} LIMIT {limit}"
