"""Query planner and executor.

Execution uses pull-based iterator operators (the "Volcano" model): each operator asks its
child for rows one at a time, so filters and limits never materialise more than they need.

Planner rules:
- WHERE conjuncts that only touch one table are pushed down into that table's scan
  (not for the right side of a LEFT JOIN, where that would change the result).
- Joins whose ON clause contains column = column equalities become hash joins;
  anything else falls back to a nested-loop join.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from . import ast as A
from .catalog import Catalog
from .expr import Schema, SQLError, compile_expr, sort_key
from .parser import parse


# ---------------- operators ----------------
class Op:
    schema: Schema
    children: list = []

    def rows(self) -> Iterator[tuple]:
        raise NotImplementedError

    def describe(self) -> str:
        return type(self).__name__

    def explain(self, depth: int = 0) -> list[str]:
        lines = ["  " * depth + ("-> " if depth else "") + self.describe()]
        for c in self.children:
            lines += c.explain(depth + 1)
        return lines


class Scan(Op):
    def __init__(self, table, ref: str) -> None:
        self.table, self.ref = table, ref
        self.schema = Schema([(ref, c) for c in table.columns])
        self.children = []

    def rows(self):
        return iter(self.table.rows)

    def describe(self) -> str:
        alias = f" AS {self.ref}" if self.ref != self.table.name else ""
        return f"Scan {self.table.name}{alias} ({len(self.table.rows)} rows)"


class Filter(Op):
    def __init__(self, child: Op, cond) -> None:
        self.child, self.cond_node = child, cond
        self.schema, self.children = child.schema, [child]
        self.cond = compile_expr(cond, child.schema)

    def rows(self):
        cond = self.cond
        return (r for r in self.child.rows() if cond(r) is True)

    def describe(self) -> str:
        return f"Filter {self.cond_node}"


class HashJoin(Op):
    def __init__(self, left: Op, right: Op, keys: list[tuple], residual, kind: str) -> None:
        self.left, self.right, self.kind = left, right, kind
        self.schema, self.children = left.schema + right.schema, [left, right]
        self.keys = keys
        self.lkeys = [compile_expr(lk, left.schema) for lk, _ in keys]
        self.rkeys = [compile_expr(rk, right.schema) for _, rk in keys]
        self.residual_node = residual
        self.residual = compile_expr(residual, self.schema) if residual is not None else None

    def rows(self):
        table: dict[tuple, list[tuple]] = {}
        for r in self.right.rows():  # build side
            key = tuple(k(r) for k in self.rkeys)
            if None not in key:
                table.setdefault(key, []).append(r)
        pad = (None,) * len(self.right.schema)
        for l in self.left.rows():  # probe side  # noqa: E741
            key = tuple(k(l) for k in self.lkeys)
            matched = False
            for r in table.get(key, ()) if None not in key else ():
                row = l + r
                if self.residual is None or self.residual(row) is True:
                    matched = True
                    yield row
            if not matched and self.kind == "LEFT":
                yield l + pad

    def describe(self) -> str:
        on = " AND ".join(f"{a} = {b}" for a, b in self.keys)
        extra = f" AND {self.residual_node}" if self.residual_node is not None else ""
        return f"HashJoin {self.kind} on {on}{extra}"


class NestedLoopJoin(Op):
    def __init__(self, left: Op, right: Op, cond, kind: str) -> None:
        self.left, self.right, self.kind, self.cond_node = left, right, kind, cond
        self.schema, self.children = left.schema + right.schema, [left, right]
        self.cond = compile_expr(cond, self.schema)

    def rows(self):
        right = list(self.right.rows())
        pad = (None,) * len(self.right.schema)
        for l in self.left.rows():  # noqa: E741
            matched = False
            for r in right:
                if self.cond(l + r) is True:
                    matched = True
                    yield l + r
            if not matched and self.kind == "LEFT":
                yield l + pad

    def describe(self) -> str:
        return f"NestedLoopJoin {self.kind} on {self.cond_node}"


class Aggregate(Op):
    """Hash aggregation. Output row = group key values followed by one value per aggregate."""

    def __init__(self, child: Op, group_by: list, aggs: list[A.Func]) -> None:
        self.child, self.group_by, self.aggs = child, group_by, aggs
        self.children = [child]
        self.schema = Schema([(None, str(e)) for e in group_by] + [(None, str(a)) for a in aggs])
        self.keyfns = [compile_expr(e, child.schema) for e in group_by]
        self.argfns = [None if (not a.args or isinstance(a.args[0], A.Star)) else compile_expr(a.args[0], child.schema) for a in aggs]

    def rows(self):
        groups: dict[tuple, list] = {}
        for r in self.child.rows():
            key = tuple(k(r) for k in self.keyfns)
            states = groups.get(key)
            if states is None:
                states = groups[key] = [_new_state(a) for a in self.aggs]
            for st, a, fn in zip(states, self.aggs, self.argfns):
                _update(st, a, None if fn is None else fn(r), fn is None)
        if not groups and not self.group_by:  # aggregates over an empty input still return one row
            groups[()] = [_new_state(a) for a in self.aggs]
        for key, states in groups.items():
            yield key + tuple(_finish(st, a) for st, a in zip(states, self.aggs))

    def describe(self) -> str:
        keys = ", ".join(map(str, self.group_by)) or "(all rows)"
        return f"Aggregate by {keys}: {', '.join(map(str, self.aggs))}"


def _new_state(a: A.Func) -> dict:
    return {"count": 0, "sum": None, "min": None, "max": None, "seen": set() if a.distinct else None}


def _update(st: dict, a: A.Func, v, is_star: bool) -> None:
    if is_star:
        st["count"] += 1
        return
    if v is None:
        return
    if st["seen"] is not None:
        if v in st["seen"]:
            return
        st["seen"].add(v)
    st["count"] += 1
    if a.name in ("SUM", "AVG"):
        st["sum"] = v if st["sum"] is None else st["sum"] + v
    elif a.name == "MIN":
        st["min"] = v if st["min"] is None or sort_key(v) < sort_key(st["min"]) else st["min"]
    elif a.name == "MAX":
        st["max"] = v if st["max"] is None or sort_key(v) > sort_key(st["max"]) else st["max"]


def _finish(st: dict, a: A.Func):
    if a.name == "COUNT":
        return st["count"]
    if a.name == "SUM":
        return st["sum"]
    if a.name == "AVG":
        return None if st["count"] == 0 else st["sum"] / st["count"]
    return st[a.name.lower()]


class Project(Op):
    """Computes output columns, plus hidden sort keys used by ORDER BY."""

    def __init__(self, child: Op, exprs: list, names: list[str], sort_exprs: list, slots: dict | None) -> None:
        self.child, self.names, self.exprs = child, names, exprs
        self.children = [child]
        self.schema = Schema([(None, n) for n in names])
        self.fns = [compile_expr(e, child.schema, slots) for e in exprs]
        self.sortfns = [compile_expr(e, child.schema, slots) for e in sort_exprs]

    def rows(self):
        fns, sortfns = self.fns, self.sortfns
        for r in self.child.rows():
            yield tuple(f(r) for f in fns), tuple(f(r) for f in sortfns)

    def describe(self) -> str:
        return f"Project {', '.join(self.names)}"


# ---------------- planner ----------------
@dataclass
class Result:
    columns: list[str]
    rows: list[tuple]
    plan: list[str]


def _conjuncts(node) -> list:
    if isinstance(node, A.Binary) and node.op == "AND":
        return _conjuncts(node.left) + _conjuncts(node.right)
    return [] if node is None else [node]


def _and(nodes: list):
    out = None
    for n in nodes:
        out = n if out is None else A.Binary("AND", out, n)
    return out


def _collect_aggs(node, out: list) -> None:
    if isinstance(node, A.Func) and node.name in A.AGGREGATES:
        if node not in out:
            out.append(node)
        return
    for c in A.children(node):
        _collect_aggs(c, out)


class Engine:
    def __init__(self, directory: str = ".") -> None:
        self.catalog = Catalog(directory)

    def execute(self, sql: str) -> Result:
        q = parse(sql)
        plan, columns, row_iter = self.plan(q)
        lines = plan
        if q.explain:
            return Result(["plan"], [(line,) for line in lines], lines)
        return Result(columns, list(row_iter), lines)

    def plan(self, q: A.Select):
        refs = [q.from_] + [j.table for j in q.joins]
        names = [r.ref.lower() for r in refs]
        if len(set(names)) != len(names):
            raise SQLError("each table in FROM/JOIN needs a distinct name or alias")
        scans = {r.ref.lower(): Scan(self.catalog.get(r.name), r.ref) for r in refs}
        full_schema = Schema([f for s in scans.values() for f in s.schema.fields])
        left_join_refs = {j.table.ref.lower() for j in q.joins if j.kind == "LEFT"}

        # Predicate pushdown
        remaining = []
        pushed: dict[str, list] = {}
        for c in _conjuncts(q.where):
            tables = {t.lower() for t in full_schema.tables_of(c)}
            if len(tables) == 1 and not (tables & left_join_refs):
                pushed.setdefault(tables.pop(), []).append(c)
            else:
                remaining.append(c)
        nodes = {ref: (Filter(s, _and(pushed[ref])) if ref in pushed else s) for ref, s in scans.items()}

        # Joins, left to right
        node = nodes[q.from_.ref.lower()]
        for j in q.joins:
            right = nodes[j.table.ref.lower()]
            keys, residual = [], []
            for c in _conjuncts(j.on):
                if isinstance(c, A.Binary) and c.op == "=" and isinstance(c.left, A.Column) and isinstance(c.right, A.Column):
                    lt, rt = full_schema.tables_of(c.left), full_schema.tables_of(c.right)
                    right_ref = {j.table.ref.lower()}
                    left_refs = {f[0].lower() for f in node.schema.fields}
                    if {t.lower() for t in lt} <= left_refs and {t.lower() for t in rt} == right_ref:
                        keys.append((c.left, c.right))
                        continue
                    if {t.lower() for t in rt} <= left_refs and {t.lower() for t in lt} == right_ref:
                        keys.append((c.right, c.left))
                        continue
                residual.append(c)
            node = HashJoin(node, right, keys, _and(residual), j.kind) if keys else NestedLoopJoin(node, right, j.on, j.kind)
        if remaining:
            node = Filter(node, _and(remaining))

        # Expand the select list
        exprs, out_names = [], []
        for item in q.items:
            if isinstance(item.expr, A.Star):
                for t, n in node.schema.fields:
                    if item.expr.table is None or t.lower() == item.expr.table.lower():
                        exprs.append(A.Column(n, t))
                        out_names.append(n)
            else:
                exprs.append(item.expr)
                out_names.append(item.alias or (item.expr.name if isinstance(item.expr, A.Column) else str(item.expr)))

        # ORDER BY may use output aliases or column positions
        alias_map = {n.lower(): e for n, e in zip(out_names, exprs)}
        sort_exprs = []
        for e, _desc in q.order_by:
            if isinstance(e, A.Column) and e.table is None and e.name.lower() in alias_map:
                e = alias_map[e.name.lower()]
            elif isinstance(e, A.Literal) and isinstance(e.value, int):
                if not 1 <= e.value <= len(exprs):
                    raise SQLError(f"ORDER BY position {e.value} is out of range")
                e = exprs[e.value - 1]
            sort_exprs.append(e)

        # Aggregation
        aggs: list[A.Func] = []
        for e in exprs + sort_exprs + ([q.having] if q.having is not None else []):
            _collect_aggs(e, aggs)
        slots = None
        if aggs or q.group_by:
            node = Aggregate(node, q.group_by, aggs)
            slots = {e: i for i, e in enumerate(q.group_by)}
            slots.update({a: len(q.group_by) + i for i, a in enumerate(aggs)})
            if q.having is not None:
                having = compile_expr(q.having, node.schema, slots)
                node = _HavingFilter(node, having, q.having)
        elif q.having is not None:
            raise SQLError("HAVING needs GROUP BY or an aggregate")

        proj = Project(node, exprs, out_names, sort_exprs, slots)
        plan = []
        if q.limit is not None:
            plan.append(f"Limit {q.limit}" + (f" offset {q.offset}" if q.offset else ""))
        if q.order_by:
            plan.append("Sort by " + ", ".join(f"{e}{' DESC' if d else ''}" for e, d in q.order_by))
        if q.distinct:
            plan.append("Distinct")
        lines = [("  " * i + ("-> " if i else "") + p) for i, p in enumerate(plan)]
        lines += proj.explain(len(plan))

        def run():
            rows = proj.rows()
            if q.distinct:
                rows = _distinct(rows)
            if q.order_by:
                rows = list(rows)
                for i in reversed(range(len(q.order_by))):  # stable multi-key sort
                    rows.sort(key=lambda r, i=i: sort_key(r[1][i]), reverse=q.order_by[i][1])
            start, stop = q.offset, (q.offset + q.limit if q.limit is not None else None)
            for n, (visible, _) in enumerate(rows):
                if stop is not None and n >= stop:
                    break
                if n >= start:
                    yield visible

        return lines, out_names, run()


class _HavingFilter(Op):
    def __init__(self, child: Op, fn, node) -> None:
        self.child, self.fn, self.node = child, fn, node
        self.schema, self.children = child.schema, [child]

    def rows(self):
        return (r for r in self.child.rows() if self.fn(r) is True)

    def describe(self) -> str:
        return f"Having {self.node}"


def _distinct(rows):
    seen = set()
    for visible, keys in rows:
        if visible not in seen:
            seen.add(visible)
            yield visible, keys
