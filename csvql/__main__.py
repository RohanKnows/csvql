"""csvql shell: python -m csvql [directory] ["SQL"]"""

from __future__ import annotations

import sys
import time

from .engine import Engine
from .expr import SQLError
from .lexer import SQLSyntaxError


def fmt(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def render(columns: list[str], rows: list[tuple], max_rows: int = 50) -> str:
    shown = [[fmt(v) for v in r] for r in rows[:max_rows]]
    widths = [max([len(c)] + [len(r[i]) for r in shown]) for i, c in enumerate(columns)]
    line = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    out = [line, "| " + " | ".join(c.ljust(w) for c, w in zip(columns, widths)) + " |", line]
    out += ["| " + " | ".join(v.ljust(w) for v, w in zip(r, widths)) + " |" for r in shown]
    out.append(line)
    if len(rows) > max_rows:
        out.append(f"... {len(rows) - max_rows} more rows")
    return "\n".join(out)


def run(engine: Engine, sql: str) -> None:
    t = time.perf_counter()
    try:
        res = engine.execute(sql)
    except (SQLError, SQLSyntaxError, LookupError) as e:
        print(f"error: {e}")
        return
    if res.columns == ["plan"]:
        print("\n".join(res.plan))
    else:
        print(render(res.columns, res.rows))
        print(f"{len(res.rows)} row(s) in {(time.perf_counter() - t) * 1000:.1f} ms")


def main() -> None:
    directory = sys.argv[1] if len(sys.argv) > 1 else "."
    engine = Engine(directory)
    if len(sys.argv) > 2:
        run(engine, sys.argv[2])
        return
    print(f"csvql - tables are the .csv files in {directory}. End queries with ; and type .quit to exit.")
    buf = []
    while True:
        try:
            line = input("csvql> " if not buf else "   ...> ")
        except (EOFError, KeyboardInterrupt):
            break
        if line.strip() in (".quit", ".exit"):
            break
        buf.append(line)
        if line.rstrip().endswith(";"):
            run(engine, "\n".join(buf))
            buf = []


if __name__ == "__main__":
    main()
