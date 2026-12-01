"""csvql: query CSV files with SQL."""

from .engine import Engine, Result

__all__ = ["Engine", "Result", "query"]


def query(sql: str, directory: str = ".") -> Result:
    return Engine(directory).execute(sql)
