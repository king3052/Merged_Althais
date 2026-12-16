"""tables.py: read a spreadsheet a clinic exported, however its system wrote it.

Used by trial matching (trials.read_table) and autofill (autofill.read_table). Real exports differ from clean CSVs:
  * encodings: UTF-8 (with or without a byte-order mark) or Windows-1252 / Latin-1 from older Windows systems ("José")
  * separators: comma, semicolon (European settings), tab (.txt/.tsv "export to text") or pipe
  * report layouts: a title, a print date or a blank line above the column names ("Patient list", "Printed 12/15/2026")
  * Excel dates come back as dates (written out as YYYY-MM-DD); old .xls files can't be read and say how to fix that
Returns (headers, rows), rows without blank lines. Raises ValueError with a sentence a person can act on.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
from typing import List, Tuple

MAX_SCAN = 30          # the column names are within the first rows; reports rarely put more than a few lines above them


def _text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _cell(v) -> object:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, dt.date):
        return v.isoformat()
    return v


def _delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:MAX_SCAN])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in ",;\t|"}
        return max(counts, key=counts.get) if any(counts.values()) else ","


def raw_rows(name: str, data: bytes) -> List[list]:
    n = (name or "").lower()
    if n.endswith(".xls") and not n.endswith((".xlsx", ".xlsm")):
        raise ValueError("That's an older Excel file (.xls). Open it in Excel and save it as .xlsx or CSV, then upload that.")
    if not data:
        raise ValueError("That file is empty.")
    if n.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise ValueError("Couldn't open that as an Excel file. Save it as .xlsx or CSV and try again.")
        ws = next((w for w in wb.worksheets if w.max_row and w.max_row > 1), wb.worksheets[0])
        return [[_cell(v) for v in r] for r in ws.iter_rows(values_only=True)]
    text = _text(data)
    return list(csv.reader(io.StringIO(text), delimiter=_delimiter(text)))


def header_index(rows: List[list]) -> int:
    """The column-name row: the first row as wide as the table (report titles and print dates above it are one cell)."""
    width = lambda r: sum(1 for v in r if str(v).strip())
    top = rows[:MAX_SCAN]
    widest = max((width(r) for r in top), default=0)
    if widest < 1:
        return -1
    need = max(2, int(widest * 0.6 + 0.5)) if widest >= 2 else 1
    return next(i for i, r in enumerate(top) if width(r) >= need)


def read(name: str, data: bytes, min_columns: int = 1) -> Tuple[List[str], List[list]]:
    rows = raw_rows(name, data)
    rows = [r for r in rows if any(str(v).strip() for v in r)]
    if not rows:
        raise ValueError("That file has no rows.")
    i = header_index(rows)
    headers = [str(h).strip() for h in rows[i]]
    while headers and not headers[-1]:
        headers.pop()
    if sum(1 for h in headers if h) < min_columns:
        raise ValueError("Couldn't find the column names (a row with at least two of them, like Patient ID and Date of birth).")
    body = [list(r[:len(headers)]) + [""] * max(0, len(headers) - len(r)) for r in rows[i + 1:]]
    return headers, body
