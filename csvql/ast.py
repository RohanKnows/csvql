"""Syntax tree nodes."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Column:
    name: str
    table: str | None = None

    def __str__(self) -> str:
        return f"{self.table}.{self.name}" if self.table else self.name


@dataclass(frozen=True)
class Literal:
    value: object

    def __str__(self) -> str:
        return repr(self.value) if isinstance(self.value, str) else str(self.value)


@dataclass(frozen=True)
class Star:
    table: str | None = None

    def __str__(self) -> str:
        return f"{self.table}.*" if self.table else "*"


@dataclass(frozen=True)
class Unary:
    op: str
    operand: object

    def __str__(self) -> str:
        return f"({self.op} {self.operand})"


@dataclass(frozen=True)
class Binary:
    op: str
    left: object
    right: object

    def __str__(self) -> str:
        return f"({self.left} {self.op} {self.right})"


@dataclass(frozen=True)
class Func:
    name: str
    args: tuple
    distinct: bool = False

    def __str__(self) -> str:
        inner = ", ".join(map(str, self.args))
        return f"{self.name}({'DISTINCT ' if self.distinct else ''}{inner})"


@dataclass(frozen=True)
class InList:
    expr: object
    items: tuple
    negated: bool = False

    def __str__(self) -> str:
        return f"({self.expr} {'NOT ' if self.negated else ''}IN ({', '.join(map(str, self.items))}))"


@dataclass(frozen=True)
class Between:
    expr: object
    low: object
    high: object
    negated: bool = False

    def __str__(self) -> str:
        return f"({self.expr} {'NOT ' if self.negated else ''}BETWEEN {self.low} AND {self.high})"


@dataclass(frozen=True)
class IsNull:
    expr: object
    negated: bool = False

    def __str__(self) -> str:
        return f"({self.expr} IS {'NOT ' if self.negated else ''}NULL)"


@dataclass(frozen=True)
class Case:
    whens: tuple  # ((cond, result), ...)
    default: object = None

    def __str__(self) -> str:
        parts = " ".join(f"WHEN {c} THEN {r}" for c, r in self.whens)
        return f"CASE {parts}{' ELSE ' + str(self.default) if self.default is not None else ''} END"


@dataclass
class SelectItem:
    expr: object
    alias: str | None = None


@dataclass
class TableRef:
    name: str
    alias: str | None = None

    @property
    def ref(self) -> str:
        return self.alias or self.name


@dataclass
class Join:
    table: TableRef
    on: object
    kind: str = "INNER"  # INNER or LEFT


@dataclass
class Select:
    items: list[SelectItem]
    from_: TableRef
    joins: list[Join] = field(default_factory=list)
    where: object = None
    group_by: list = field(default_factory=list)
    having: object = None
    order_by: list = field(default_factory=list)  # [(expr, descending)]
    limit: int | None = None
    offset: int = 0
    distinct: bool = False
    explain: bool = False


AGGREGATES = {"COUNT", "SUM", "AVG", "MIN", "MAX"}


def contains_aggregate(node) -> bool:
    if isinstance(node, Func):
        return node.name in AGGREGATES or any(contains_aggregate(a) for a in node.args)
    for child in children(node):
        if contains_aggregate(child):
            return True
    return False


def children(node) -> list:
    if isinstance(node, Unary):
        return [node.operand]
    if isinstance(node, Binary):
        return [node.left, node.right]
    if isinstance(node, Func):
        return list(node.args)
    if isinstance(node, InList):
        return [node.expr, *node.items]
    if isinstance(node, Between):
        return [node.expr, node.low, node.high]
    if isinstance(node, IsNull):
        return [node.expr]
    if isinstance(node, Case):
        out = [x for pair in node.whens for x in pair]
        return out + ([node.default] if node.default is not None else [])
    return []


def columns_in(node) -> set[Column]:
    if isinstance(node, Column):
        return {node}
    out: set[Column] = set()
    for child in children(node):
        out |= columns_in(child)
    return out
