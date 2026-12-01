import pytest

from csvql import Engine
from csvql.catalog import Table
from csvql.expr import SQLError
from csvql.lexer import SQLSyntaxError, tokenize
from csvql.parser import parse


@pytest.fixture
def eng(tmp_path):
    e = Engine(str(tmp_path))
    e.catalog.register(Table("t", ["a", "b", "c"], ["int", "int", "text"], [(1, 10, "x"), (2, None, "y"), (3, 30, None)]))
    e.catalog.register(Table("u", ["a", "d"], ["int", "text"], [(1, "one"), (3, "three"), (3, "tres")]))
    return e


def test_tokenizer_handles_strings_quotes_and_comments():
    toks = tokenize("SELECT \"my col\", 'it''s' -- comment\nFROM t")
    assert [(t.kind, t.value) for t in toks[:3]] == [("keyword", "SELECT"), ("ident", "my col"), ("op", ",")]
    assert toks[3].value == "it's" and toks[4].value == "FROM"


def test_operator_precedence():
    q = parse("SELECT 1 + 2 * 3 = 7 AND NOT 1 > 2 OR 0 = 1 FROM t")
    assert str(q.items[0].expr) == "((((1 + (2 * 3)) = 7) AND (NOT (1 > 2))) OR (0 = 1))"


@pytest.mark.parametrize("bad", ["SELECT FROM t", "SELECT a FROM", "SELECT a FROM t WHERE", "SELECT a b c FROM t", "SELECT (a FROM t"])
def test_syntax_errors(bad):
    with pytest.raises(SQLSyntaxError):
        parse(bad)


def test_null_three_valued_logic(eng):
    assert eng.execute("SELECT a FROM t WHERE b > 5").rows == [(1,), (3,)]
    assert eng.execute("SELECT a FROM t WHERE NOT b > 5").rows == []  # NOT NULL is still NULL
    assert eng.execute("SELECT a FROM t WHERE b > 5 OR c = 'y'").rows == [(1,), (2,), (3,)]


def test_ambiguous_and_unknown_columns(eng):
    with pytest.raises(SQLError, match="ambiguous"):
        eng.execute("SELECT a FROM t JOIN u ON t.a = u.a")
    with pytest.raises(SQLError, match="no such column"):
        eng.execute("SELECT zzz FROM t")


def test_non_grouped_column_is_rejected(eng):
    with pytest.raises(SQLError, match="GROUP BY"):
        eng.execute("SELECT a, COUNT(*) FROM t")


def test_hash_join_is_used_for_equi_joins(eng):
    plan = "\n".join(eng.execute("EXPLAIN SELECT t.a, d FROM t JOIN u ON t.a = u.a WHERE t.b > 5").plan)
    assert "HashJoin" in plan and "Filter (t.b > 5)" in plan  # filter pushed below the join


def test_non_equi_join_falls_back_to_nested_loop(eng):
    res = eng.execute("SELECT t.a, u.a FROM t JOIN u ON t.a < u.a ORDER BY t.a, u.a")
    assert "NestedLoopJoin" in "\n".join(res.plan)
    assert res.rows == [(1, 3), (1, 3), (2, 3), (2, 3)]


def test_left_join_filter_on_right_is_not_pushed_down(eng):
    res = eng.execute("SELECT t.a FROM t LEFT JOIN u ON t.a = u.a WHERE u.d IS NULL")
    assert res.rows == [(2,)]


def test_order_by_alias_position_and_expression(eng):
    assert eng.execute("SELECT a AS x FROM t ORDER BY x DESC").rows == [(3,), (2,), (1,)]
    assert eng.execute("SELECT c, a FROM t ORDER BY 2 DESC").rows == [(None, 3), ("y", 2), ("x", 1)]
    assert eng.execute("SELECT a FROM t ORDER BY b").rows == [(2,), (1,), (3,)]  # NULLs first


def test_aggregate_over_empty_input_returns_one_row(eng):
    assert eng.execute("SELECT COUNT(*), SUM(a) FROM t WHERE a > 100").rows == [(0, None)]


def test_missing_table_error(eng):
    with pytest.raises(LookupError):
        eng.execute("SELECT * FROM nothing_here")
