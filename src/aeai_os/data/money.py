"""Shared procurement amount syntax for Python, DuckDB and independent CSV audits."""

from __future__ import annotations

import math
import re
from typing import Any

# Keep the grammar portable across Python re and DuckDB RE2. Percentages and
# non-finite numbers aren't money. Parentheses denote a credit.
_SYMBOLS = ",$£€¥₹"
_REMOVE = str.maketrans("", "", _SYMBOLS)
_NUMBER = r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?"
_ACCOUNTING = r"^\(\s*([0-9.][^()]*)\)$"


def normalized_amount(value: Any) -> str | None:
    """Return decimal text so reconciliation can sum without float rounding."""
    if value is None:
        return None
    text = str(value).translate(_REMOVE).strip()
    if text.startswith("("):
        text = re.sub(_ACCOUNTING, r"-\1", text).strip()
    if not re.fullmatch(_NUMBER, text) or not math.isfinite(float(text)):
        return None
    return text


def sql_amount_expr(identifier: str) -> str:
    """Generate the same normalization for a quoted DuckDB column."""
    text = f"TRIM(TRANSLATE(CAST({identifier} AS VARCHAR), '{_SYMBOLS}', ''))"
    normalized = rf"TRIM(REGEXP_REPLACE({text}, '{_ACCOUNTING}', '-\1'))"
    amount = f"TRY_CAST({normalized} AS DOUBLE)"
    return (
        f"CASE WHEN REGEXP_FULL_MATCH({normalized}, '{_NUMBER}') "
        f"AND ISFINITE({amount}) THEN {amount} END"
    )
