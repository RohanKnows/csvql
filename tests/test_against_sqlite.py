"""Differential testing: run the same queries through csvql and SQLite and compare results."""

import math
import sqlite3
from pathlib import Path

import pytest

from csvql import Engine
from csvql.catalog import load_csv

DATA = Path(__file__).resolve().parent.parent / "examples"
TYPES = {"int": "INTEGER", "float": "REAL", "text": "TEXT"}


@pytest.fixture(scope="module")
def engines():
    eng = Engine(str(DATA))
    con = sqlite3.connect(":memory:")
    for name in ("customers", "orders", "products"):
        t = load_csv(str(DATA / f"{name}.csv"))
        cols = ", ".join(f'"{c}" {TYPES[ty]}' for c, ty in zip(t.columns, t.types))
        con.execute(f"CREATE TABLE {name} ({cols})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(t.columns))})", t.rows)
    return eng, con


QUERIES = [
    # (sql, order_matters)
    ("SELECT * FROM products", False),
    ("SELECT name, price FROM products WHERE price > 5000 ORDER BY price DESC", True),
    ("SELECT id, name FROM customers WHERE region = 'West' AND signup_year >= 2023 ORDER BY id", True),
    ("SELECT DISTINCT region FROM customers ORDER BY region", True),
    ("SELECT COUNT(*) FROM orders", True),
    ("SELECT COUNT(discount), COUNT(*), AVG(discount), MIN(discount), MAX(discount) FROM orders", True),
    ("SELECT status, COUNT(*) AS n FROM orders GROUP BY status ORDER BY n DESC, status", True),
    ("SELECT category, SUM(price), AVG(price) FROM products GROUP BY category ORDER BY category", True),
    ("SELECT COUNT(DISTINCT customer_id) FROM orders", True),
    ("SELECT region, COUNT(*) FROM customers GROUP BY region HAVING COUNT(*) > 45 ORDER BY region", True),
    ("SELECT o.id, c.name FROM orders o JOIN customers c ON o.customer_id = c.id WHERE o.id < 50 ORDER BY o.id", True),
    ("SELECT o.id, c.name FROM orders o LEFT JOIN customers c ON o.customer_id = c.id WHERE c.id IS NULL ORDER BY o.id", True),
    ("SELECT COUNT(*) FROM orders o LEFT JOIN customers c ON o.customer_id = c.id", True),
    ("SELECT c.region, p.category, SUM(o.quantity * p.price) AS revenue FROM orders o JOIN customers c ON o.customer_id = c.id "
     "JOIN products p ON p.id = o.product_id WHERE o.status = 'paid' GROUP BY c.region, p.category ORDER BY revenue DESC", True),
    ("SELECT id FROM orders WHERE discount IS NULL AND quantity BETWEEN 2 AND 3 ORDER BY id LIMIT 10", True),
    ("SELECT id FROM orders WHERE product_id IN (1, 3, 5) AND status NOT IN ('refunded') ORDER BY id LIMIT 15 OFFSET 5", True),
    ("SELECT name FROM customers WHERE name LIKE 'a%' ORDER BY id", True),
    ("SELECT name FROM customers WHERE name NOT LIKE '%a%' ORDER BY id", True),
    ("SELECT id, quantity * 2 + 1, -quantity, quantity / 2, quantity % 2 FROM orders WHERE id <= 20 ORDER BY id", True),
    ("SELECT id, CASE WHEN quantity >= 4 THEN 'bulk' WHEN quantity >= 2 THEN 'few' ELSE 'single' END FROM orders ORDER BY id LIMIT 30", True),
    ("SELECT UPPER(city), LOWER(region), LENGTH(name) FROM customers ORDER BY id LIMIT 10", True),
    ("SELECT id, COALESCE(discount, 0) FROM orders ORDER BY id LIMIT 20", True),
    ("SELECT category, ROUND(AVG(price), 2) FROM products GROUP BY category ORDER BY 2 DESC", True),
    ("SELECT region, city, COUNT(*) FROM customers GROUP BY region, city ORDER BY region, city", True),
    ("SELECT p.name, COUNT(o.id) FROM products p LEFT JOIN orders o ON o.product_id = p.id AND o.status = 'pending' GROUP BY p.name ORDER BY p.name", True),
    ("SELECT c1.id, c2.id FROM customers c1 JOIN customers c2 ON c1.city = c2.city AND c1.id < c2.id WHERE c1.id <= 5 ORDER BY c1.id, c2.id", True),
    ("SELECT id FROM customers WHERE signup_year > 2022 OR region = 'East' ORDER BY id", True),
    ("SELECT id FROM orders WHERE NOT (status = 'paid' OR quantity > 3) ORDER BY id", True),
    ("SELECT SUM(quantity) FROM orders WHERE status = 'nothing'", True),
    ("SELECT status, SUM(CASE WHEN discount IS NULL THEN 1 ELSE 0 END) FROM orders GROUP BY status ORDER BY status", True),
    ("SELECT name || ' (' || city || ')' FROM customers ORDER BY id LIMIT 5", True),
    ("SELECT id FROM orders o WHERE o.quantity > (2) ORDER BY o.id DESC LIMIT 7", True),
]


def _norm(v):
    return round(v, 9) if isinstance(v, float) else v


@pytest.mark.parametrize("sql, ordered", QUERIES)
def test_matches_sqlite(engines, sql, ordered):
    eng, con = engines
    ours = [tuple(_norm(v) for v in r) for r in eng.execute(sql).rows]
    theirs = [tuple(_norm(v) for v in r) for r in con.execute(sql).fetchall()]
    if not ordered:
        ours, theirs = sorted(ours, key=repr), sorted(theirs, key=repr)
    assert len(ours) == len(theirs), sql
    for a, b in zip(ours, theirs):
        assert len(a) == len(b)
        for x, y in zip(a, b):
            if isinstance(x, float) or isinstance(y, float):
                assert x is not None and y is not None and math.isclose(x, y, rel_tol=1e-9), (sql, a, b)
            else:
                assert x == y, (sql, a, b)
