"""Bounded local parsing and deterministic invoice-line consolidation."""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from aeai_os.payments.domain import (
    ADJUSTMENTS,
    FIELDS,
    MAX_ROWS,
    MAX_UNITS,
    Posting,
    ReviewError,
    canonical_header,
    clean,
    parse_row,
)


def _spreadsheet(data: bytes) -> Iterator[list[Any]]:
    import openpyxl

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if (
            len(archive.infolist()) > 200
            or sum(f.file_size for f in archive.infolist()) > 32 * 1024 * 1024
        ):
            raise ReviewError("Workbook is too large. Export a single sheet as CSV.")
    workbook = openpyxl.load_workbook(
        io.BytesIO(data), read_only=True, data_only=False, keep_links=False
    )
    try:
        if len(workbook.worksheets) != 1:
            raise ReviewError("Upload one worksheet at a time.")
        sheet = workbook.worksheets[0]
        if (sheet.max_column or 0) > 100 or (sheet.max_row or 0) > MAX_ROWS + 1:
            raise ReviewError("Worksheet exceeds the row or column limit.")
        sheet.reset_dimensions()
        for cells in sheet.iter_rows():
            values = []
            for cell in cells:
                if cell.data_type in ("f", "e"):
                    raise ReviewError("Replace formulas or errors with values before importing.")
                value = cell.value
                if isinstance(value, datetime):
                    value = value.date()
                if isinstance(value, date):
                    value = value.isoformat()
                if isinstance(value, float):
                    value = str(value)
                values.append(value)
            yield values
    finally:
        workbook.close()


def _records(rows: Iterable[list[Any]]) -> Iterator[dict[str, Any]]:
    iterator = iter(rows)
    header = next(iterator, [])
    if not 1 <= len(header) <= 100:
        raise ReviewError("Provide a header with up to 100 columns.")
    columns = [canonical_header(name) for name in header]
    known = [k for k in columns if k in FIELDS]
    if len(known) != len(set(known)):
        raise ReviewError("Duplicate or ambiguous payment column names.")
    for i, row in enumerate(iterator, 2):
        if i > MAX_ROWS + 1:
            raise ReviewError(f"Split the file into batches of at most {MAX_ROWS} rows.")
        if not any(v is not None and v != "" for v in row):
            continue
        if len(row) > len(columns):
            raise ReviewError(f"Row {i} contains more fields than the header.")
        yield {name: v for name, v in zip(columns, row, strict=False) if name in FIELDS} | {
            "_line": i
        }


def read_export(data: bytes, extension: str, source: str) -> list[Posting]:
    if extension not in {".csv", ".tsv", ".xlsx"}:
        raise ReviewError("Use UTF-8 CSV, TSV or a single-sheet XLSX file.")
    try:
        if extension == ".xlsx":
            rows = _spreadsheet(data)
        else:
            text = io.StringIO(data.decode("utf-8-sig"), newline="")
            rows = csv.reader(text, delimiter="\t" if extension == ".tsv" else ",", strict=True)
        return prepare(_records(rows), source, file_rows=True)
    except ReviewError:
        raise
    except (
        UnicodeError,
        csv.Error,
        ValueError,
        KeyError,
        OSError,
        TypeError,
        zipfile.BadZipFile,
    ) as exc:
        raise ReviewError("Could not read the export. Check its encoding and format.") from exc
    except Exception as exc:
        if extension != ".xlsx":
            raise
        raise ReviewError("Invalid spreadsheet. Export values to a UTF-8 CSV.") from exc


def prepare(
    rows: Iterable[dict[str, Any]], source: str = "", *, file_rows: bool = False
) -> list[Posting]:
    source = clean(source)
    grouped: dict[str, Posting] = {}
    for i, raw in enumerate(rows, 1):
        if i > MAX_ROWS:
            raise ReviewError(f"Split the file into batches of at most {MAX_ROWS} rows.")
        row_number = raw["_line"] if file_rows else i
        try:
            p = parse_row(raw, source, row_number)
            prior = grouped.get(p.id)
            if prior:
                if not p.lines or not prior.lines or p.status in ADJUSTMENTS:
                    raise ReviewError(
                        "Repeated posting_id. Give each invoice line a unique line_id."
                    )
                if p.lines.keys() & prior.lines.keys():
                    raise ReviewError("Duplicate invoice line.")
                if replace(p, lines={}, rows=[], amount=0) != replace(
                    prior, lines={}, rows=[], amount=0
                ):
                    raise ReviewError("Lines for a posting disagree on invoice details.")
                if prior.amount + p.amount > MAX_UNITS:
                    raise ReviewError("Posting exceeds the supported range.")
                prior.rows.extend(p.rows)
                prior.lines.update(p.lines)
                p = replace(prior, amount=prior.amount + p.amount)
            grouped[p.id] = p
        except ReviewError as exc:
            raise ReviewError(f"Row {row_number}. {exc}") from exc
    if not grouped:
        raise ReviewError("No payment rows to import.")
    return list(grouped.values())
