"""Read a bounded excerpt only when the source row and price agree."""
import math
import re
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


def excel_excerpt(path: Path, record):
    loc = record["source_location"] or ""
    match = re.fullmatch(r"(?:(.+)!)?R(\d+)", loc, re.I)
    if record["origin"] == "sap":
        match = re.search(r"()行(\d+)$", loc)
    if not match or path.suffix.lower() not in (".xlsx", ".xlsm"):
        return {}
    name, number = match[1], int(match[2])
    if not 1 <= number <= 1048576 or record["unit_price"] is None:
        return {}
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        if name:
            # 部分历史定位写成 "Sheet Hoist!R27"，实际表名为 "Hoist"。
            if name not in book.sheetnames:
                name = name.removeprefix("Sheet ")
            if name not in book.sheetnames:
                return {}
            sheet = book[name]
        elif len(book.worksheets) == 1:
            sheet = book.worksheets[0]
        else:
            return {}
        rows = sheet.iter_rows(min_row=number, max_row=number, max_col=128, values_only=True)
        row = next(rows, ())
        hits = [i for i, value in enumerate(row)
                if type(value) in (float, int)
                and math.isclose(value, record["unit_price"], abs_tol=0.005)]
        if len(hits) != 1:
            return {}
        idx = hits[0]
        return {"sheet": sheet.title, "row": number, "cell": f"{get_column_letter(idx+1)}{number}",
                "cells": [{"column": get_column_letter(i+1), "value": str(row[i])[:120]}
                          for i in range(max(0, idx-2), min(len(row), idx+2))
                          if row[i] is not None]}
    finally:
        book.close()
