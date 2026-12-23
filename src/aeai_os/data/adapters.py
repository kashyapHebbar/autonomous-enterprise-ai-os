from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from aeai_os.data.duckdb_engine import (
    OUT_OF_CORE_ROW_THRESHOLD,
    SUPPORTED_TABULAR_EXTENSIONS,
    DuckDBDatasetAdapter,
)
from aeai_os.data.profiling import DataIngestionError, is_missing_value


class DatasetQueryAdapter(Protocol):
    """Read/query interface for local, DuckDB out-of-core, and warehouse adapters."""

    def columns(self) -> list[str]: ...

    def preview(self, limit: int = 5) -> list[dict[str, str]]: ...

    def rows(self) -> list[dict[str, str]]: ...

    def aggregate_sum_by(self, group_column: str, value_column: str) -> dict[str, float]: ...


class CsvDatasetAdapter:
    """Lazy, DuckDB-accelerated CSV adapter with O(1) header initialization."""

    def __init__(
        self,
        path: Path,
        rows: list[dict[str, str]] | None,
        fieldnames: list[str],
        raw_fieldnames: list[str] | None = None,
    ) -> None:
        self._path = path
        self._rows = rows
        self._fieldnames = fieldnames
        self._raw_fieldnames = raw_fieldnames or list(fieldnames)
        self._row_count: int | None = len(rows) if rows is not None else None

    @property
    def path(self) -> Path:
        return self._path

    @classmethod
    def from_path(cls, path: str | Path) -> CsvDatasetAdapter:
        csv_path = Path(path)
        if csv_path.suffix.lower() != ".csv":
            raise DataIngestionError(f"Unsupported dataset type for CSV adapter: {csv_path.suffix}")
        if not csv_path.exists():
            raise DataIngestionError(f"Dataset file does not exist: {csv_path}")

        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise DataIngestionError("CSV dataset must include a header row.")
            raw_fieldnames = list(reader.fieldnames)
            fieldnames = [field.strip() for field in raw_fieldnames]
            if any(not field for field in fieldnames):
                raise DataIngestionError("CSV dataset contains a blank column name.")
            if len(fieldnames) != len(set(fieldnames)):
                raise DataIngestionError("CSV dataset contains duplicate column names.")

        return cls(
            path=csv_path,
            rows=None,
            fieldnames=fieldnames,
            raw_fieldnames=raw_fieldnames,
        )

    def columns(self) -> list[str]:
        return list(self._fieldnames)

    def row_count(self) -> int:
        if self._row_count is None:
            if self._rows is not None:
                self._row_count = len(self._rows)
            elif self._path.stat().st_size > 2 * 1024 * 1024:
                self._row_count = DuckDBDatasetAdapter(self._path, self._fieldnames).row_count()
            else:
                self._row_count = len(self._ensure_rows())
        return self._row_count

    def preview(self, limit: int = 5) -> list[dict[str, str]]:
        bounded = max(limit, 0)
        if bounded == 0:
            return []
        if self._rows is not None:
            return [dict(row) for row in self._rows[:bounded]]
        out: list[dict[str, str]] = []
        with self._path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            for _, row in zip(range(bounded), reader, strict=False):
                out.append(
                    {
                        normalized: (row.get(raw) or "").strip()
                        for raw, normalized in zip(
                            self._raw_fieldnames, self._fieldnames, strict=True
                        )
                    }
                )
        return out

    def _ensure_rows(self) -> list[dict[str, str]]:
        if self._rows is None:
            with self._path.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                self._rows = [
                    {
                        normalized: (row.get(raw) or "").strip()
                        for raw, normalized in zip(
                            self._raw_fieldnames, self._fieldnames, strict=True
                        )
                    }
                    for row in reader
                ]
            self._row_count = len(self._rows)
        return self._rows

    def rows(self) -> list[dict[str, str]]:
        return [dict(row) for row in self._ensure_rows()]

    def aggregate_sum_by(self, group_column: str, value_column: str) -> dict[str, float]:
        self._assert_columns([group_column, value_column])
        if self._rows is None and self.row_count() > OUT_OF_CORE_ROW_THRESHOLD:
            return DuckDBDatasetAdapter(self._path, self._fieldnames).aggregate_sum_by(
                group_column, value_column
            )
        totals: dict[str, float] = defaultdict(float)
        for row in self._ensure_rows():
            value = row[value_column]
            if is_missing_value(value):
                continue
            try:
                numeric_value = float(value.replace(",", ""))
            except ValueError:
                continue
            group = row[group_column] if not is_missing_value(row[group_column]) else "<missing>"
            totals[group] += numeric_value
        return dict(sorted(totals.items()))

    def _assert_columns(self, columns: Iterable[str]) -> None:
        missing = sorted(set(columns) - set(self._fieldnames))
        if missing:
            raise DataIngestionError(f"Unknown dataset columns: {', '.join(missing)}")


def build_local_dataset_adapter(path: str | Path) -> tuple[DatasetQueryAdapter, str]:
    """Select CsvDatasetAdapter for CSV and DuckDBDatasetAdapter for Parquet/TSV/JSONL/XLSX."""
    file_path = Path(path)
    ext = file_path.suffix.lower()
    if ext == ".csv":
        return CsvDatasetAdapter.from_path(file_path), "CsvDatasetAdapter"
    if ext in SUPPORTED_TABULAR_EXTENSIONS:
        return DuckDBDatasetAdapter.from_path(file_path), "DuckDBDatasetAdapter"
    raise DataIngestionError(f"Unsupported dataset file type: {file_path.suffix}")
