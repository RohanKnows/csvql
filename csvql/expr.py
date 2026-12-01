"""Compiles AST expressions into Python closures over a row tuple.

NULL follows SQL's three-valued logic: comparisons with NULL give NULL (unknown),
and WHERE keeps a row only when its condition is exactly TRUE.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from . import ast as A


class SQLError(Exception):
    pass


class Schema:
    """Ordered list of (table_ref, column_name) for the tuples flowing through an operator."""

    def __init__(self, fields: list[tuple[str | None, str]]) -> None:
        self.fields = fields

    def __add__(self, other: Schema) -> Schema:
        return Schema(self.fields + other.fields)

    def __len__(self) -> int:
        return len(self.fields)

    def resolve(self, col: A.Column) -> int:
        name = col.name.lower()
        hits = [
            i for i, (t, n) in enumerate(self.fields)
            if n.lower() == name and (col.table is None or (t or "").lower() == col.table.lower())
        ]
        if not hits:
            raise SQLError(f"no such column: {col}")
        if len(hits) > 1:
            raise SQLError(f"ambiguous column name: {col} (qualify it with a table name)")
        return hits[0]

    def tables_of(self, node) -> set[str]:
        return {(self.fields[self.resolve(c)][0] or "") for c in A.columns_in(node)}


def _num_op(fn):
    def op(a, b):
        if a is None or b is None:
            return None
        return fn(a, b)
    return op


def _div(a, b):
    if a is None or b is None or b == 0:
        return None
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool):
        q = abs(a) // abs(b)  # integer division truncates toward zero, like SQLite
        return q if (a >= 0) == (b >= 0) else -q
    return a / b


def _mod(a, b):
    if a is None or b is None or b == 0:
        return None
    if isinstance(a, int) and isinstance(b, int):
        r = abs(a) % abs(b)
        return r if a >= 0 else -r
    return float(a) - float(b) * int(float(a) / float(b))


def _cmp(fn):
    def op(a, b):
        if a is None or b is None:
            return None
        return fn(a, b)
    return op


def like_to_regex(pattern: str) -> re.Pattern:
    out = "".join(".*" if ch == "%" else "." if ch == "_" else re.escape(ch) for ch in pattern)
    return re.compile(f"^{out}$", re.IGNORECASE | re.DOTALL)


def _round(x, n=0):
    if x is None:
        return None
    q = Decimal(1).scaleb(-int(n or 0))
    return float(Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP))


SCALARS = {
    "LOWER": lambda s: None if s is None else str(s).lower(),
    "UPPER": lambda s: None if s is None else str(s).upper(),
    "LENGTH": lambda s: None if s is None else len(str(s)),
    "ABS": lambda x: None if x is None else abs(x),
    "ROUND": _round,
    "COALESCE": lambda *xs: next((x for x in xs if x is not None), None),
    "NULLIF": lambda a, b: None if a == b else a,
    "SUBSTR": lambda s, start, n=None: None if s is None else str(s)[start - 1 : (start - 1 + n) if n is not None else None],
}

BINARY = {
    "+": _num_op(lambda a, b: a + b),
    "-": _num_op(lambda a, b: a - b),
    "*": _num_op(lambda a, b: a * b),
    "/": _div,
    "%": _mod,
    "=": _cmp(lambda a, b: a == b),
    "!=": _cmp(lambda a, b: a != b),
    "<": _cmp(lambda a, b: a < b),
    "<=": _cmp(lambda a, b: a <= b),
    ">": _cmp(lambda a, b: a > b),
    ">=": _cmp(lambda a, b: a >= b),
    "||": lambda a, b: None if a is None or b is None else f"{_text(a)}{_text(b)}",
}


def _text(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return f"{v:.1f}"
    return str(v)


def compile_expr(node, schema: Schema, slots: dict | None = None):
    """Return f(row) -> value. `slots` maps already-computed expressions (aggregates,
    group keys) to positions in the row, used after aggregation."""
    if slots and node in slots:
        i = slots[node]
        return lambda r: r[i]
    if isinstance(node, A.Literal):
        v = node.value
        return lambda r: v
    if isinstance(node, A.Column):
        if slots is not None:
            raise SQLError(f"column {node} must appear in GROUP BY or be used in an aggregate")
        i = schema.resolve(node)
        return lambda r: r[i]
    if isinstance(node, A.Unary):
        f = compile_expr(node.operand, schema, slots)
        if node.op == "-":
            return lambda r: None if (v := f(r)) is None else -v
        return lambda r: None if (v := f(r)) is None else not v
    if isinstance(node, A.Binary):
        lf, rf = compile_expr(node.left, schema, slots), compile_expr(node.right, schema, slots)
        if node.op == "AND":
            def f_and(r):
                a = lf(r)
                if a is False:
                    return False
                b = rf(r)
                if b is False:
                    return False
                return None if a is None or b is None else True
            return f_and
        if node.op == "OR":
            def f_or(r):
                a = lf(r)
                if a is True:
                    return True
                b = rf(r)
                if b is True:
                    return True
                return None if a is None or b is None else False
            return f_or
        if node.op == "LIKE":
            if isinstance(node.right, A.Literal):
                rx = like_to_regex(str(node.right.value))
                return lambda r: None if (v := lf(r)) is None else bool(rx.match(str(v)))
            return lambda r: None if (v := lf(r)) is None or (p := rf(r)) is None else bool(like_to_regex(str(p)).match(str(v)))
        fn = BINARY[node.op]
        return lambda r: fn(lf(r), rf(r))
    if isinstance(node, A.IsNull):
        f = compile_expr(node.expr, schema, slots)
        return (lambda r: f(r) is not None) if node.negated else (lambda r: f(r) is None)
    if isinstance(node, A.InList):
        f = compile_expr(node.expr, schema, slots)
        items = [compile_expr(x, schema, slots) for x in node.items]

        def f_in(r):
            v = f(r)
            if v is None:
                return None
            vals = [g(r) for g in items]
            found = v in [x for x in vals if x is not None]
            if found:
                return not node.negated
            return None if None in vals else node.negated
        return f_in
    if isinstance(node, A.Between):
        f, lo, hi = (compile_expr(x, schema, slots) for x in (node.expr, node.low, node.high))
        ge, le = BINARY[">="], BINARY["<="]

        def f_between(r):
            v = f(r)
            a, b = ge(v, lo(r)), le(v, hi(r))
            res = None if a is None or b is None else (a and b)
            if a is False or b is False:
                res = False
            return res if res is None or not node.negated else not res
        return f_between
    if isinstance(node, A.Case):
        whens = [(compile_expr(c, schema, slots), compile_expr(v, schema, slots)) for c, v in node.whens]
        default = compile_expr(node.default, schema, slots) if node.default is not None else (lambda r: None)

        def f_case(r):
            for cond, val in whens:
                if cond(r) is True:
                    return val(r)
            return default(r)
        return f_case
    if isinstance(node, A.Func):
        if node.name in A.AGGREGATES:
            raise SQLError(f"aggregate {node} is not allowed here")
        if node.name not in SCALARS:
            raise SQLError(f"unknown function: {node.name}")
        fn, args = SCALARS[node.name], [compile_expr(a, schema, slots) for a in node.args]
        return lambda r: fn(*(a(r) for a in args))
    if isinstance(node, A.Star):
        raise SQLError("* is only allowed in the select list or COUNT(*)")
    raise SQLError(f"cannot evaluate {node!r}")


def sort_key(v):
    """SQLite ordering: NULLs first, then numbers, then text."""
    if v is None:
        return (0, 0)
    if isinstance(v, int | float):
        return (1, v)
    return (2, str(v))
