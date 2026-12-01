"""Turns SQL text into tokens."""

from __future__ import annotations

import re
from dataclasses import dataclass

KEYWORDS = {
    "SELECT", "DISTINCT", "FROM", "WHERE", "GROUP", "BY", "HAVING", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET",
    "AS", "AND", "OR", "NOT", "IS", "NULL", "IN", "BETWEEN", "LIKE", "JOIN", "INNER", "LEFT", "ON",
    "CASE", "WHEN", "THEN", "ELSE", "END", "TRUE", "FALSE", "EXPLAIN",
}

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+|--[^\n]*)
  | (?P<number>\d+\.\d*|\.\d+|\d+)
  | (?P<string>'(?:[^']|'')*')
  | (?P<qident>"(?:[^"]|"")+")
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op><=|>=|<>|!=|\|\||[=<>+\-*/%(),.;])
    """,
    re.VERBOSE,
)


class SQLSyntaxError(Exception):
    pass


@dataclass(frozen=True)
class Token:
    kind: str  # keyword, ident, number, string, op, eof
    value: object
    pos: int


def tokenize(sql: str) -> list[Token]:
    tokens, pos = [], 0
    while pos < len(sql):
        m = _TOKEN.match(sql, pos)
        if not m:
            raise SQLSyntaxError(f"unexpected character {sql[pos]!r} at position {pos}")
        kind, text = m.lastgroup, m.group()
        if kind == "number":
            tokens.append(Token("number", float(text) if "." in text else int(text), pos))
        elif kind == "string":
            tokens.append(Token("string", text[1:-1].replace("''", "'"), pos))
        elif kind == "qident":
            tokens.append(Token("ident", text[1:-1].replace('""', '"'), pos))
        elif kind == "ident":
            upper = text.upper()
            tokens.append(Token("keyword", upper, pos) if upper in KEYWORDS else Token("ident", text, pos))
        elif kind == "op":
            tokens.append(Token("op", text, pos))
        pos = m.end()
    tokens.append(Token("eof", None, pos))
    return tokens
