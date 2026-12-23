"""Explainable candidate selection. At most one finding per excess posting."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from difflib import SequenceMatcher
from functools import cached_property

from aeai_os.payments.domain import (
    ADJUSTMENTS,
    Posting,
    ReviewError,
    key,
    token,
    vendor_name,
)

RULE_VERSION = "ap-1"


@dataclass(frozen=True)
class Finding:
    original: Posting
    extra: Posting
    excess: int
    score: int
    reasons: list[str]

    @cached_property
    def id(self) -> str:
        return key("payment-review", self.extra.id)

    @cached_property
    def signature(self) -> str:
        return key(RULE_VERSION, self.original.content(), self.extra.content(), self.excess)


def _supplier(left: Posting, right: Posting) -> tuple[int, str] | None:
    if left.supplier_key and right.supplier_key:
        if left.supplier_key != right.supplier_key:
            return None
        return 3, "Same canonical supplier ID"
    if left.source == right.source and left.supplier_id and right.supplier_id:
        if left.supplier_id != right.supplier_id:
            return None
        return 3, "Same supplier ID in source"
    a, b = vendor_name(left.supplier), vendor_name(right.supplier)
    if a == b:
        return 2, "Same normalized supplier name"
    if min(len(a), len(b)) >= 8 and SequenceMatcher(None, a, b).ratio() >= 0.91:
        return 1, "Similar supplier names. Confirm the legal entity."
    return None


def _near_invoice(a: str, b: str) -> bool:
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) != len(b):
        if len(a) < len(b):
            a, b = b, a
        i = next((i for i, ch in enumerate(b) if a[i] != ch), len(b))
        return a[i + 1 :] == b[i:]
    diffs = [i for i, x in enumerate(a) if b[i] != x]
    if len(diffs) == 1:
        # Sequential invoice numbers are common for recurring services.
        i = diffs[0]
        return not (a[i].isdigit() and b[i].isdigit())
    return (
        len(diffs) == 2
        and diffs[1] == diffs[0] + 1
        and a[diffs[0]] == b[diffs[1]]
        and a[diffs[1]] == b[diffs[0]]
    )


def _match(original: Posting, p: Posting) -> Finding | None:
    if original.contract_id and p.contract_id and original.contract_id != p.contract_id:
        return None
    if original.installment_id != p.installment_id or original.amount != p.amount:
        return None
    invoice_a, invoice_b = token(original.invoice_id), token(p.invoice_id)
    days = abs(
        (date.fromisoformat(original.invoice_date) - date.fromisoformat(p.invoice_date)).days
    )
    if days > 90 or (
        invoice_a != invoice_b and (days > 7 or not _near_invoice(invoice_a, invoice_b))
    ):
        return None
    supplier = _supplier(original, p)
    if not supplier or (supplier[0] == 1 and (days > 7 or invoice_a != invoice_b)):
        return None
    reasons = [supplier[1], "Same amount and currency"]
    if invoice_a == invoice_b:
        reasons.append(
            "Same invoice number"
            if original.invoice_id == p.invoice_id
            else "Invoice references agree after normalization"
        )
    else:
        reasons.append("Possible invoice reference typo")
    reasons.append(
        "Same invoice date"
        if days == 0
        else f"Invoice dates differ by {days} day" + ("s" if days != 1 else "")
    )
    score = 95 if invoice_a == invoice_b and supplier[0] >= 2 else 75
    return Finding(original, p, p.amount, score, reasons)


def adjustments(postings: list[Posting]) -> dict[str, list[Posting]]:
    index = {p.id: p for p in postings}
    linked: dict[str, list[Posting]] = defaultdict(list)
    used: set[tuple[str, str]] = set()
    amounts: dict[str, int] = defaultdict(int)
    for adj in postings:
        if adj.status not in ADJUSTMENTS:
            continue
        target = index.get(adj.target)
        if not target or target.status in ADJUSTMENTS:
            raise ReviewError("Adjustment must reference an existing payment in the same entity.")
        supplier = _supplier(target, adj)
        if (
            not supplier
            or supplier[0] < 2
            or target.currency != adj.currency
            or token(target.invoice_id) != token(adj.invoice_id)
        ):
            raise ReviewError(
                "Adjustment supplier, currency or invoice does not match the payment."
            )
        if target.status == "proposed" and adj.status != "void":
            raise ReviewError("Only a void can offset a proposed payment.")
        if target.status == "paid" and adj.status == "void":
            raise ReviewError("Use credit, refund or reversal for a paid posting.")
        reference = (adj.entity, adj.evidence_ref.casefold())
        if reference in used:
            raise ReviewError("An evidence reference may be used only once per entity.")
        used.add(reference)
        amounts[target.id] += adj.amount
        if amounts[target.id] > target.amount:
            raise ReviewError("Adjustments exceed the referenced payment.")
        linked[target.id].append(adj)
    return linked


class _Candidates:
    """Lookup by exact reference and single-character deletion signatures.

    Index each distinct reference once per block. A substitution or transposition
    shares a deletion signature. The final comparison still checks the complete
    strings, dates, vendor identities, contracts and amounts.
    """

    def __init__(self):
        self.exact = defaultdict(list)
        self.near = defaultdict(list)

    @staticmethod
    def variants(ref):
        yield ref
        if 5 <= len(ref) <= 32:
            for i, ch in enumerate(ref):
                if not i or ref[i - 1] != ch:
                    yield ref[:i] + ref[i + 1 :]

    def add(self, scope, ref, posting):
        bucket = self.exact[scope, ref]
        if not bucket and 5 <= len(ref) <= 32:
            for variant in self.variants(ref):
                self.near[scope, variant].append(ref)
        bucket.append(posting)

    def lookup(self, scope, ref):
        yield from self.exact.get((scope, ref), ())
        if not 5 <= len(ref) <= 32:
            return
        seen = {ref}
        for variant in self.variants(ref):
            for other in self.near.get((scope, variant), ()):
                if other not in seen:
                    seen.add(other)
                    if _near_invoice(ref, other):
                        yield from self.exact[scope, other]


def find_exceptions(postings: list[Posting], linked: dict[str, list[Posting]]) -> list[Finding]:
    """Block by entity and currency, then by reference or amount and vendor.

    Use the original settled payment as the baseline. Keep an offset on an excess
    posting available for verification, but never use a reversed payment as a baseline.
    """
    payments = sorted(
        (p for p in postings if p.status not in ADJUSTMENTS), key=lambda p: p.status != "paid"
    )
    limits: dict[str, int] = {}
    for p in payments:
        if p.invoice_total:
            prior = limits.setdefault(p.invoice_ref, p.invoice_total)
            if prior != p.invoice_total:
                raise ReviewError("Conflicting totals for the same invoice.")
    allocated: dict[str, int] = defaultdict(int)
    first: dict[str, Posting] = {}
    candidates = _Candidates()
    unapplied: dict[str, int] = {}
    findings = []
    for p in payments:
        amounts = sum(a.amount for a in linked.get(p.id, []))
        net = p.amount - amounts
        scope = (p.entity, p.currency, p.amount, p.installment_id)
        ref = token(p.invoice_id)
        best = None
        total = limits.get(p.invoice_ref)
        if total is not None:
            left = max(0, total - allocated[p.invoice_ref])
            excess = max(0, p.amount - left)
            if excess:
                best = Finding(
                    first.get(p.invoice_ref, p),
                    p,
                    excess,
                    98,
                    [
                        "Payments exceed the declared invoice total",
                        "Prior installments allocated first",
                    ],
                )
            if net:
                first.setdefault(p.invoice_ref, p)
                allocated[p.invoice_ref] += net
        # A full bill in a different system can have a different invoice key
        # (source-local vendor ID or date drift). Still compare it with other
        # full payments. Leave partial installments to their own allocation.
        full = total is None or p.amount == total
        if not best and full:
            for i, candidate in enumerate(candidates.lookup(scope, ref)):
                if i >= 6000:
                    raise ReviewError("Too many ambiguous matches for one invoice reference.")
                match = _match(candidate, p)
                if match and (not best or match.score > best.score):
                    best = match
                    if best.score == 95:
                        break
            if best:
                # A partly reversed original frees capacity for one replacement.
                # Do not subtract the same credit from every subsequent duplicate.
                available = unapplied.get(best.original.id, 0)
                if available:
                    best = replace(
                        best,
                        excess=max(0, best.excess - available),
                        reasons=[*best.reasons, "Original payment reduced by a linked correction"],
                    )
                    if best.score >= 90:
                        unapplied[best.original.id] = max(0, available - net)
        if best and best.excess:
            findings.append(best)
        # Do not propagate a possible typo as a second independent baseline.
        if net and not best and full:
            candidates.add(scope, ref, p)
            if amounts:
                unapplied[p.id] = amounts
    return findings
