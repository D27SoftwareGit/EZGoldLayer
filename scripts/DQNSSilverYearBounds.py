"""Print NetSuite transaction trandate min/max calendar years as: Y1 Y2

Usage: python DQNSSilverYearBounds.py
Stdout is two integers (min_year max_year). Errors go to stderr and exit nonzero.
"""
import pyodbc
import sys
from datetime import date, datetime

# Start - Insert Connection Information here
conn = pyodbc.connect("DSN=NetSuite;UID=***@***.com;PWD=***")
cursor = conn.cursor()
# end - Insert Connection Information here

HEADER_WINDOW = 5000


def year_of(v):
    if isinstance(v, datetime):
        return v.year
    if isinstance(v, date):
        return v.year
    text = str(v) if v is not None else ""
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    return None


def as_int(v):
    if v is None:
        return None
    return int(float(v))


def read_header_window(cur, start, stop):
    try:
        return cur.execute(
            "SELECT id, type, trandate FROM transaction WHERE id BETWEEN ? AND ?",
            start,
            stop,
        ).fetchall()
    except Exception:
        mid = (start + stop) // 2
        if mid < start or mid >= stop:
            raise
        return read_header_window(cur, start, mid) + read_header_window(cur, mid + 1, stop)


def ns_year_bounds(cur):
    try:
        lo, hi = cur.execute("SELECT MIN(trandate), MAX(trandate) FROM transaction").fetchone()
        y1, y2 = year_of(lo), year_of(hi)
        if y1 is not None and y2 is not None:
            return y1, y2
    except Exception as exc:
        print("trandate range failed", exc, file=sys.stderr, flush=True)
    id_lo, id_hi = cur.execute("SELECT MIN(id), MAX(id) FROM transaction").fetchone()
    id_lo, id_hi = as_int(id_lo), as_int(id_hi)
    if id_lo is None or id_hi is None:
        raise SystemExit("NetSuite transaction has no ids")
    y1 = y2 = None
    start = id_lo
    while start <= id_hi:
        stop = min(start + HEADER_WINDOW - 1, id_hi)
        for _tid, _typ, trandate in read_header_window(cur, start, stop):
            y = year_of(trandate)
            if y is None:
                continue
            y1 = y if y1 is None else min(y1, y)
            y2 = y if y2 is None else max(y2, y)
        start = stop + 1
    if y1 is None or y2 is None:
        raise SystemExit("NetSuite transaction has no trandate year")
    return y1, y2


y1, y2 = ns_year_bounds(cursor)
print(y1, y2, flush=True)
