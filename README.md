# csvql

[![CI](https://github.com/RohanKnows/csvql/actions/workflows/ci.yml/badge.svg)](https://github.com/RohanKnows/csvql/actions/workflows/ci.yml)

Run SQL directly on CSV files. It's a small query engine written from scratch in Python (no dependencies) to learn how databases go from a SQL string to rows: tokenizer → parser → planner → executor.

```
$ python -m csvql examples "SELECT p.category, COUNT(*) AS orders, ROUND(AVG(o.quantity), 2) AS avg_qty
                            FROM orders o JOIN products p ON p.id = o.product_id
                            GROUP BY p.category ORDER BY orders DESC"
+-------------+--------+---------+
| category    | orders | avg_qty |
+-------------+--------+---------+
| Electronics | 693    | 3       |
| Stationery  | 448    | 2.93    |
| Furniture   | 446    | 3.06    |
| Accessories | 413    | 2.99    |
+-------------+--------+---------+
```

Every `.csv` in the folder is a table (`FROM orders` reads `orders.csv`). Column types (int, float, text) are inferred, and empty cells become `NULL`. Run `python -m csvql <folder>` with no query to get an interactive shell.

## What it supports

- `SELECT [DISTINCT] ... FROM ... [INNER | LEFT] JOIN ... ON ... WHERE ... GROUP BY ... HAVING ... ORDER BY ... LIMIT ... OFFSET`
- Aggregates: `COUNT(*)`, `COUNT(DISTINCT x)`, `SUM`, `AVG`, `MIN`, `MAX`
- Expressions:
  - arithmetic and `||` string concatenation;
  - `AND`/`OR`/`NOT`;
  - `IN`, `BETWEEN`, `LIKE`, `IS [NOT] NULL`;
  - `CASE WHEN`;
  - `LOWER`, `UPPER`, `LENGTH`, `ROUND`, `ABS`, `COALESCE`, `NULLIF`, `SUBSTR`.
- `ORDER BY` an alias, a column position (`ORDER BY 2`) or any expression.
- `EXPLAIN` shows the query plan.

## How it works

```
SQL text ──lexer.py──> tokens ──parser.py──> AST ──engine.py──> plan of operators ──> rows
```

- **Parser.** Hand-written recursive descent, with one function per precedence level (`OR` < `AND` < `NOT` < comparisons < `||` < `+ -` < `* / %` < unary). It gives error messages with positions, e.g. `expected FROM but found 'WHERE' at position 12`.
- **Expressions** are compiled once into Python closures, rather than walking the tree for every row. NULL follows SQL's three-valued logic: `NULL > 5` is unknown, `NOT unknown` is still unknown, and `WHERE` only keeps rows that are definitely true.
- **Executor.** Pull-based iterator operators (the Volcano model): `Scan`, `Filter`, `HashJoin`, `NestedLoopJoin`, `Aggregate`, `Project`. `LIMIT` stops pulling rows as soon as it has enough.
- **Planner:**
  - **Predicate pushdown.** `WHERE` conditions that only use one table run before the join, so fewer rows get joined. They are not pushed into the right side of a `LEFT JOIN`, because that would turn it into an inner join.
  - **Hash joins.** `ON a.x = b.y` equalities become a hash join (build a hash table on one side, probe it with the other). Anything else falls back to a nested-loop join.

```
$ python -m csvql examples "EXPLAIN SELECT c.region, SUM(o.quantity * p.price) AS revenue FROM orders o
    JOIN customers c ON o.customer_id = c.id JOIN products p ON p.id = o.product_id
    WHERE o.status = 'paid' AND c.signup_year >= 2023 GROUP BY c.region ORDER BY revenue DESC"
Sort by revenue DESC
  -> Project region, revenue
    -> Aggregate by c.region: SUM((o.quantity * p.price))
      -> HashJoin INNER on o.product_id = p.id
        -> HashJoin INNER on o.customer_id = c.id
          -> Filter (o.status = 'paid')
            -> Scan orders AS o (2000 rows)
          -> Filter (c.signup_year >= 2023)
            -> Scan customers AS c (200 rows)
        -> Scan products AS p (9 rows)
```

## Testing

Besides unit tests for the tokenizer, parser and planner, `tests/test_against_sqlite.py` loads the same CSVs into SQLite and runs 32 queries through both engines, comparing the results row by row. The queries cover joins, `LEFT JOIN` with missing matches, NULL handling, `GROUP BY`/`HAVING`, `CASE`, `DISTINCT` and `LIMIT`/`OFFSET`. It pins down the details that are easy to get subtly wrong, like integer division (SQLite gives `7 / 2 = 3`), where NULLs sort, and what `NOT` does to an unknown result.

```bash
pip install pytest && pytest -q
```

## Not supported (yet)

Subqueries, `UNION`, window functions, `RIGHT`/`FULL` joins and writes (`INSERT`, `UPDATE`). Tables are loaded fully into memory, so it's meant for files up to a few hundred MB.
