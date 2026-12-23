"""The AP import contract. Monetary values never pass through a binary float."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Any

from aeai_os.data.currencies import PLACES, SYMBOLS
from aeai_os.security.redaction import redact_text

MAX_UNITS = 10**17 - 1
MAX_ROWS = 25_000
ADJUSTMENTS = {"void", "credit", "refund", "reversal"}


class ReviewError(ValueError):
    """Safe, actionable errors. Do not echo uploaded values in validation messages."""


class Conflict(ReviewError):
    """A stale change or a conflicting immutable source identity."""


def key(*values: object) -> str:
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def clean(value: object, *, limit: int = 128) -> str:
    if value is None:
        return ""
    if isinstance(value, bool | float | list | dict):
        raise ReviewError("Use plain text or integer fields. Send decimal amounts as strings.")
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if len(text) > limit or any(unicodedata.category(c).startswith("C") for c in text):
        raise ReviewError("Field contains unsupported characters or is too long.")
    return text


def token(value: str) -> str:
    return "".join(c for c in value.casefold() if c.isalnum())


def vendor_name(name: str) -> str:
    parts = re.findall(r"[^\W_]+", name.casefold())
    while len(parts) > 1 and parts[-1] in {
        "limited",
        "ltd",
        "inc",
        "incorporated",
        "llc",
        "plc",
        "corp",
        "corporation",
        "pvt",
        "gmbh",
    }:
        parts.pop()
    return "".join(parts)


def units(raw: object, currency: str) -> int:
    if currency not in PLACES:
        raise ReviewError("Provide a supported three-letter currency code on every row.")
    text = clean(raw, limit=48)
    parens = text.startswith("(") and text.endswith(")")
    if parens:
        text = text[1:-1].strip()
    match = re.fullmatch(
        r"([+-]?)([$£€¥₹]?)\s*((?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?|\.[0-9]+)", text
    )
    if not match or (parens and match[1]):
        raise ReviewError("Use a decimal amount with an optional sign or accounting parentheses.")
    if match[2] and currency not in SYMBOLS[match[2]]:
        raise ReviewError("The money symbol conflicts with the currency column.")
    amount = Decimal(match[3].replace(",", ""))
    if amount > MAX_UNITS:
        raise ReviewError("Amount exceeds the supported range.")
    # Check the fractional digits before scaling, including digits beyond Decimal precision.
    if len(match[3].partition(".")[2].rstrip("0")) > PLACES[currency]:
        raise ReviewError("Amount has excess precision for its currency.")
    scaled = amount.scaleb(PLACES[currency])
    if not 0 < scaled <= MAX_UNITS:
        raise ReviewError("Amount must be nonzero and within the supported range.")
    return int(scaled) * (-1 if parens or match[1] == "-" else 1)


def money(n: int, currency: str) -> str:
    precision = PLACES[currency]
    a, b = divmod(abs(n), 10**precision)
    return ("-" if n < 0 else "") + str(a) + (f".{b:0{precision}d}" if precision else "")


@dataclass(frozen=True)
class Posting:
    entity: str
    source: str
    posting_id: str
    supplier: str
    invoice_id: str
    invoice_date: str
    currency: str
    amount: int
    status: str
    supplier_id: str = ""
    supplier_key: str = ""
    contract_id: str = ""
    installment_id: str = ""
    invoice_total: int | None = None
    related_posting_id: str = ""
    related_source: str = ""
    evidence_ref: str = ""
    lines: dict[str, int] = field(default_factory=dict)
    rows: list[int] = field(default_factory=list)

    @cached_property
    def id(self) -> str:
        return key(self.entity, self.source, self.posting_id)

    @cached_property
    def target(self) -> str:
        return key(self.entity, self.related_source or self.source, self.related_posting_id)

    @cached_property
    def supplier_ref(self) -> str:
        if self.supplier_key:
            return key(self.entity, "canonical", self.supplier_key)
        if self.supplier_id:
            return key(self.entity, "vendor", self.source, self.supplier_id)
        return key(self.entity, "name", vendor_name(self.supplier))

    @cached_property
    def invoice_ref(self) -> str:
        return key(
            self.supplier_ref,
            self.currency,
            token(self.invoice_id),
            self.invoice_date,
            self.contract_id,
        )

    def content(self) -> dict[str, Any]:
        doc = asdict(self)
        doc.pop("rows")
        return doc

    def public(self) -> dict[str, Any]:
        doc = asdict(self)
        doc["amount"] = money(self.amount, self.currency)
        doc["invoice_total"] = (
            money(self.invoice_total, self.currency) if self.invoice_total else None
        )
        doc["lines"] = {k: money(v, self.currency) for k, v in self.lines.items()}
        return doc


ALIASES = {
    "supplier_name": "supplier",
    "vendor": "supplier",
    "vendor_name": "supplier",
    "vendor_id": "supplier_id",
    "canonical_supplier_id": "supplier_key",
    "invoice_number": "invoice_id",
    "invoice_no": "invoice_id",
    "bill_number": "invoice_id",
    "invoice_amount": "amount",
    "spend_amount": "amount",
    "payment_amount": "amount",
    "currency_code": "currency",
    "invoice_currency": "currency",
    "date": "invoice_date",
    "transaction_id": "posting_id",
    "payment_id": "posting_id",
    "record_id": "posting_id",
    "status": "payment_status",
    "entity_id": "entity",
    "company_code": "entity",
    "source_system": "source",
    "system": "source",
    "invoice_line_id": "line_id",
    "original_posting_id": "related_posting_id",
    "applies_to": "related_posting_id",
    "reference": "evidence_ref",
    "credit_reference": "evidence_ref",
    "contract": "contract_id",
    "instalment_id": "installment_id",
}
FIELDS = {
    "entity",
    "source",
    "posting_id",
    "supplier",
    "supplier_id",
    "supplier_key",
    "invoice_id",
    "invoice_date",
    "currency",
    "amount",
    "payment_status",
    "invoice_total",
    "line_id",
    "installment_id",
    "related_posting_id",
    "related_source",
    "evidence_ref",
    "contract_id",
}


def canonical_header(value: str) -> str:
    h = re.sub("[^a-z0-9]+", "_", clean(value).casefold()).strip("_")
    return ALIASES.get(h, h)


def parse_row(raw: dict[str, Any], source: str, number: int) -> Posting:
    values: dict[str, str] = {}
    for name, value in raw.items():
        field_name = canonical_header(name)
        if field_name not in FIELDS:
            continue
        if field_name in values:
            raise ReviewError(f"Ambiguous column {field_name}.")
        values[field_name] = clean(value)
    source = values.get("source") or source
    if any(redact_text(field) != field for field in (source, *values.values())):
        raise ReviewError("Remove credentials from the payment fields.")
    if not source:
        raise ReviewError("Specify the source system for this export.")
    for name in (
        "posting_id",
        "supplier",
        "invoice_date",
        "invoice_id",
        "currency",
        "amount",
        "payment_status",
    ):
        if not values.get(name):
            raise ReviewError(f"Missing {name}.")
    if not vendor_name(values["supplier"]) or not token(values["invoice_id"]):
        raise ReviewError("Supplier and invoice number require letters or digits.")
    try:
        when = date.fromisoformat(values["invoice_date"])
        if when.isoformat() != values["invoice_date"]:
            raise ValueError
    except ValueError as exc:
        raise ReviewError("Use YYYY-MM-DD for invoice_date.") from exc
    status = values["payment_status"].casefold().replace(" ", "_")
    status = {
        "pending": "proposed",
        "scheduled": "proposed",
        "settled": "paid",
        "credit_note": "credit",
        "credit_memo": "credit",
        "reversed": "reversal",
        "voided": "void",
    }.get(status, status)
    if status not in {"paid", "proposed", *ADJUSTMENTS}:
        raise ReviewError("Expected paid, proposed, void, credit, refund or reversal.")
    currency = values["currency"].upper()
    value = units(values["amount"], currency)
    total = units(values["invoice_total"], currency) if values.get("invoice_total") else None
    linked = values.get("related_posting_id", "")
    if status in ADJUSTMENTS:
        if not linked or not values.get("evidence_ref"):
            raise ReviewError("Adjustments require related_posting_id and evidence_ref.")
        value = abs(value)
    elif linked or values.get("related_source") or value < 0:
        raise ReviewError("Use a linked adjustment for a credit or reversal.")
    if total is not None and total <= 0:
        raise ReviewError("Invoice total must be positive.")
    line = values.get("line_id", "")
    return Posting(
        entity=values.get("entity") or "default",
        source=source,
        posting_id=values["posting_id"],
        supplier=values["supplier"],
        supplier_id=values.get("supplier_id", ""),
        supplier_key=values.get("supplier_key", ""),
        invoice_id=values["invoice_id"],
        invoice_date=when.isoformat(),
        currency=currency,
        amount=value,
        status=status,
        contract_id=values.get("contract_id", ""),
        installment_id=values.get("installment_id", ""),
        invoice_total=total,
        related_posting_id=linked,
        related_source=values.get("related_source", ""),
        evidence_ref=values.get("evidence_ref", ""),
        lines={line: value} if line else {},
        rows=[number],
    )
