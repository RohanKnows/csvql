"""Loads CSV files as tables, inferring a type for each column."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass


@dataclass
class Table:
    name: str
    columns: list[str]
    types: list[str]  # "int", "float" or "text"
    rows: list[tuple]


def _convert(values: list[str]) -> tuple[str, list]:
    present = [v for v in values if v != ""]
    for typ, fn in (("int", int), ("float", float)):
        try:
            for v in present:
                fn(v)
        except ValueError:
            continue
        return typ, [fn(v) if v != "" else None for v in values]
    return "text", [v if v != "" else None for v in values]


def load_csv(path: str, name: str | None = None) -> Table:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        raw = list(reader)
    cols_raw = [[r[i] if i < len(r) else "" for r in raw] for i in range(len(header))]
    types, cols = zip(*(_convert(c) for c in cols_raw)) if header else ((), ())
    rows = list(zip(*cols)) if raw else []
    return Table(name or os.path.splitext(os.path.basename(path))[0], [h.strip() for h in header], list(types), rows)


class Catalog:
    """Tables are CSV files in a directory: `FROM sales` reads `sales.csv`."""

    def __init__(self, directory: str = ".") -> None:
        self.directory = directory
        self._cache: dict[str, Table] = {}

    def register(self, table: Table) -> None:
        self._cache[table.name.lower()] = table

    def get(self, name: str) -> Table:
        key = name.lower()
        if key not in self._cache:
            path = os.path.join(self.directory, f"{name}.csv")
            if not os.path.exists(path):
                matches = [f for f in os.listdir(self.directory) if f.lower() == f"{key}.csv"]
                if not matches:
                    raise LookupError(f"no such table: {name} (looked for {path})")
                path = os.path.join(self.directory, matches[0])
            self._cache[key] = load_csv(path)
        return self._cache[key]
