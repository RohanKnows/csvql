"""Recursive-descent parser: tokens -> Select AST.

Operator precedence, lowest to highest:
OR, AND, NOT, comparison (= <> < > IS IN BETWEEN LIKE), || , + -, * / %, unary -, primary
"""

from __future__ import annotations

from . import ast as A
from .lexer import SQLSyntaxError, Token, tokenize


class Parser:
    def __init__(self, sql: str) -> None:
        self.tokens = tokenize(sql)
        self.i = 0

    # ---- token helpers ----
    @property
    def tok(self) -> Token:
        return self.tokens[self.i]

    def _is(self, kind: str, value=None) -> bool:
        t = self.tok
        return t.kind == kind and (value is None or t.value == value)

    def accept(self, kind: str, value=None) -> Token | None:
        if self._is(kind, value):
            t = self.tok
            self.i += 1
            return t
        return None

    def expect(self, kind: str, value=None) -> Token:
        t = self.accept(kind, value)
        if t is None:
            want = value or kind
            got = self.tok.value if self.tok.kind != "eof" else "end of query"
            raise SQLSyntaxError(f"expected {want} but found {got!r} at position {self.tok.pos}")
        return t

    def keyword(self, *words: str) -> bool:
        if self.tok.kind == "keyword" and self.tok.value == words[0]:
            save = self.i
            for w in words:
                if not self.accept("keyword", w):
                    self.i = save
                    return False
            return True
        return False

    # ---- statements ----
    def parse(self) -> A.Select:
        explain = self.keyword("EXPLAIN")
        q = self.select()
        q.explain = explain
        self.accept("op", ";")
        self.expect("eof")
        return q

    def select(self) -> A.Select:
        self.expect("keyword", "SELECT")
        distinct = self.keyword("DISTINCT")
        items = [self.select_item()]
        while self.accept("op", ","):
            items.append(self.select_item())
        self.expect("keyword", "FROM")
        q = A.Select(items=items, from_=self.table_ref(), distinct=distinct)
        while True:
            if self.keyword("LEFT"):
                if self._is("ident") and str(self.tok.value).upper() == "OUTER":
                    self.i += 1
                self.expect("keyword", "JOIN")
                kind = "LEFT"
            elif self.keyword("INNER", "JOIN") or self.keyword("JOIN"):
                kind = "INNER"
            else:
                break
            table = self.table_ref()
            self.expect("keyword", "ON")
            q.joins.append(A.Join(table, self.expr(), kind))
        if self.keyword("WHERE"):
            q.where = self.expr()
        if self.keyword("GROUP", "BY"):
            q.group_by = self.expr_list()
        if self.keyword("HAVING"):
            q.having = self.expr()
        if self.keyword("ORDER", "BY"):
            while True:
                e = self.expr()
                desc = bool(self.keyword("DESC"))
                if not desc:
                    self.keyword("ASC")
                q.order_by.append((e, desc))
                if not self.accept("op", ","):
                    break
        if self.keyword("LIMIT"):
            q.limit = self.expect("number").value
            if self.keyword("OFFSET"):
                q.offset = self.expect("number").value
        return q

    def select_item(self) -> A.SelectItem:
        if self.accept("op", "*"):
            return A.SelectItem(A.Star())
        if self._is("ident") and self.tokens[self.i + 1].value == "." and self.tokens[self.i + 2].value == "*":
            table = self.expect("ident").value
            self.i += 2
            return A.SelectItem(A.Star(table))
        e = self.expr()
        alias = None
        if self.keyword("AS"):
            alias = self.expect("ident").value
        elif self._is("ident"):
            alias = self.expect("ident").value
        return A.SelectItem(e, alias)

    def table_ref(self) -> A.TableRef:
        name = self.expect("ident").value
        alias = None
        if self.keyword("AS"):
            alias = self.expect("ident").value
        elif self._is("ident"):
            alias = self.expect("ident").value
        return A.TableRef(name, alias)

    def expr_list(self) -> list:
        out = [self.expr()]
        while self.accept("op", ","):
            out.append(self.expr())
        return out

    # ---- expressions ----
    def expr(self):
        return self.or_expr()

    def or_expr(self):
        left = self.and_expr()
        while self.keyword("OR"):
            left = A.Binary("OR", left, self.and_expr())
        return left

    def and_expr(self):
        left = self.not_expr()
        while self.keyword("AND"):
            left = A.Binary("AND", left, self.not_expr())
        return left

    def not_expr(self):
        if self.keyword("NOT"):
            return A.Unary("NOT", self.not_expr())
        return self.comparison()

    def comparison(self):
        left = self.concat()
        if self.tok.kind == "op" and self.tok.value in ("=", "!=", "<>", "<", "<=", ">", ">="):
            op = self.accept("op").value
            return A.Binary("!=" if op == "<>" else op, left, self.concat())
        if self.keyword("IS"):
            negated = self.keyword("NOT")
            self.expect("keyword", "NULL")
            return A.IsNull(left, negated)
        negated = self.keyword("NOT")
        if self.keyword("IN"):
            self.expect("op", "(")
            items = tuple(self.expr_list())
            self.expect("op", ")")
            return A.InList(left, items, negated)
        if self.keyword("BETWEEN"):
            low = self.concat()
            self.expect("keyword", "AND")
            return A.Between(left, low, self.concat(), negated)
        if self.keyword("LIKE"):
            node = A.Binary("LIKE", left, self.concat())
            return A.Unary("NOT", node) if negated else node
        if negated:
            raise SQLSyntaxError(f"expected IN, BETWEEN or LIKE after NOT at position {self.tok.pos}")
        return left

    def concat(self):
        left = self.additive()
        while self.accept("op", "||"):
            left = A.Binary("||", left, self.additive())
        return left

    def additive(self):
        left = self.multiplicative()
        while self.tok.kind == "op" and self.tok.value in ("+", "-"):
            left = A.Binary(self.accept("op").value, left, self.multiplicative())
        return left

    def multiplicative(self):
        left = self.unary()
        while self.tok.kind == "op" and self.tok.value in ("*", "/", "%"):
            left = A.Binary(self.accept("op").value, left, self.unary())
        return left

    def unary(self):
        if self.accept("op", "-"):
            return A.Unary("-", self.unary())
        return self.primary()

    def primary(self):
        t = self.tok
        if t.kind in ("number", "string"):
            self.i += 1
            return A.Literal(t.value)
        if self.keyword("NULL"):
            return A.Literal(None)
        if self.keyword("TRUE"):
            return A.Literal(True)
        if self.keyword("FALSE"):
            return A.Literal(False)
        if self.keyword("CASE"):
            whens = []
            while self.keyword("WHEN"):
                cond = self.expr()
                self.expect("keyword", "THEN")
                whens.append((cond, self.expr()))
            default = self.expr() if self.keyword("ELSE") else None
            self.expect("keyword", "END")
            return A.Case(tuple(whens), default)
        if self.accept("op", "("):
            e = self.expr()
            self.expect("op", ")")
            return e
        if t.kind == "ident":
            self.i += 1
            if self.accept("op", "("):
                name = t.value.upper()
                distinct = self.keyword("DISTINCT")
                if self.accept("op", "*"):
                    args = (A.Star(),)
                elif self._is("op", ")"):
                    args = ()
                else:
                    args = tuple(self.expr_list())
                self.expect("op", ")")
                return A.Func(name, args, distinct)
            if self.accept("op", "."):
                return A.Column(self.expect("ident").value, t.value)
            return A.Column(t.value)
        raise SQLSyntaxError(f"unexpected {t.value if t.kind != 'eof' else 'end of query'!r} at position {t.pos}")


def parse(sql: str) -> A.Select:
    return Parser(sql).parse()
