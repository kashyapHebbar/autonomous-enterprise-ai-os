"""Case projection and human decisions. Never submit a payment or call an ERP."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field

from aeai_os.payments.domain import (
    ADJUSTMENTS,
    Conflict,
    Posting,
    ReviewError,
    clean,
    key,
    money,
    units,
)
from aeai_os.payments.imports import ingest, reconcile_dispute
from aeai_os.payments.store import Ledger, now
from aeai_os.security.auth import AuthPermission
from aeai_os.security.redaction import redact_text
from aeai_os.storage import payment_schema_v1 as db

CLOSED = {"prevented", "recovered", "dismissed", "superseded"}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["refer", "dismiss", "reopen", "evidence", "verify", "dispute", "assign"]
    version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)
    assignee: str | None = Field(default=None, max_length=128)
    kind: Literal["void", "refund", "credit", "reversal"] | None = None
    amount: str | None = Field(default=None, max_length=48)
    reference: str | None = Field(default=None, max_length=128)
    outcome_id: str | None = Field(default=None, max_length=64)


def _join(left, right, left_key):
    return (left.c.scope_id == right.c.scope_id) & (left_key == right.c.id)


def _cases(ledger: Ledger) -> sa.Select:
    c, f, p = db.cases, db.findings, db.postings
    return (
        ledger.query(c)
        .join(f, _join(c, f, c.c.id))
        .join(p, _join(f, p, f.c.extra))
        .add_columns(
            f.c.excess_minor, f.c.score, f.c.original, f.c.extra, p.c.currency, p.c.document
        )
        .order_by(c.c.updated_at.desc(), c.c.id)
    )


def outcome_query(ledger: Ledger) -> sa.Select:
    o, p = db.outcomes, db.postings
    return (
        ledger.query(o)
        .join(p, _join(o, p, o.c.id))
        .add_columns(p.c.status.label("evidence_type"), p.c.source, p.c.posting_id, p.c.import_id)
    )


def _totals(outcomes: list[dict]) -> dict[str, int]:
    sums = {"prevented": 0, "recovered": 0, "pending": 0}
    for item in outcomes:
        if item["state"] == "verified":
            sums[item["kind"]] += item["amount_minor"]
        elif item["state"] == "pending":
            sums["pending"] += item["amount_minor"]
    return sums


def _case_view(row: dict, outcomes: list[dict]) -> dict:
    p = row["document"]
    cur = row["currency"]
    sums = _totals(outcomes)
    remaining = max(0, row["excess_minor"] - sum(sums.values()))
    if row["state"] in CLOSED:
        remaining = 0
    return {
        **{
            k: row[k]
            for k in (
                "id",
                "state",
                "assignee",
                "version",
                "created_at",
                "updated_at",
                "score",
                "currency",
            )
        },
        "supplier": p["supplier"],
        "invoice_id": p["invoice_id"],
        "entity": p["entity"],
        "amount": money(row["excess_minor"], cur),
        "open_amount": money(remaining, cur),
        **{k: money(v, cur) for k, v in sums.items()},
    }


def overview(
    ledger: Ledger,
    *,
    status: str = "all",
    currency: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    c, f, p, o = db.cases, db.findings, db.postings, db.outcomes
    grouped: dict[str, list[dict]] = defaultdict(list)
    recoveries = defaultdict(lambda: {"refund": 0, "credit": 0, "reversal": 0})
    outcomes = (
        outcome_query(ledger)
        .with_only_columns(
            o.c.case_id,
            o.c.state,
            o.c.currency,
            o.c.kind,
            o.c.amount_minor,
            p.c.status.label("evidence_type"),
        )
        .where(o.c.state.in_(["pending", "verified"]))
    )
    for item in ledger.conn.execute(outcomes).mappings():
        grouped[item["case_id"]].append(item)
        if item["state"] == "verified" and item["kind"] == "recovered":
            recoveries[item["currency"]][item["evidence_type"]] += item["amount_minor"]
    sums = defaultdict(lambda: {"possible": 0, "pending": 0, "prevented": 0, "recovered": 0})
    counts: dict[str, int] = defaultdict(int)
    # Keep cross-case sums in arbitrary precision. Even valid Int64 amounts can
    # overflow SQLite SUM. Only fetch full documents for the requested page.
    query = _cases(ledger)
    summary = query.with_only_columns(c.c.id, c.c.state, f.c.excess_minor, p.c.currency).order_by(
        None
    )
    for ident, state, excess, cur in ledger.conn.execute(summary.execution_options(yield_per=1000)):
        totals = _totals(grouped.get(ident, []))
        counts[state] += 1
        if state not in CLOSED:
            sums[cur]["possible"] += max(0, excess - sum(totals.values()))
        for k, v in totals.items():
            sums[cur][k] += v
    if currency:
        query = query.where(p.c.currency == currency)
    if status == "open":
        query = query.where(c.c.state.not_in(CLOSED))
    elif status != "all":
        query = query.where(c.c.state == status)
    needle = search.strip()
    if needle:
        original = p.alias("original")
        query = query.join(original, _join(f, original, f.c.original))
        fields = [c.c.id, c.c.assignee, p.c.entity]
        for side in (p, original):
            fields.extend(
                [
                    side.c.source,
                    side.c.posting_id,
                    side.c.document["supplier"].as_string(),
                    side.c.document["invoice_id"].as_string(),
                    side.c.document["supplier_key"].as_string(),
                ]
            )
        query = query.where(sa.or_(*(field.icontains(needle, autoescape=True) for field in fields)))
    matched = ledger.conn.scalar(query.order_by(None).with_only_columns(sa.func.count(c.c.id)))
    queue = [
        _case_view(row, grouped.get(row["id"], []))
        for row in ledger.conn.execute(query.offset(offset).limit(limit)).mappings()
    ]
    imports = ledger.rows(db.imports, order=db.imports.c.at.desc(), limit=10)
    count = ledger.conn.scalar(
        sa.select(sa.func.count())
        .select_from(db.imports)
        .where(db.imports.c.scope_id == ledger.scope)
    )
    return {
        "cases": queue,
        "matched": matched,
        "counts": dict(counts),
        "total": sum(counts.values()),
        "open": sum(v for k, v in counts.items() if k not in CLOSED),
        "currencies": {
            cur: {k: money(v, cur) for k, v in values.items()}
            for cur, values in sorted(sums.items())
        },
        "cash_recovered": {
            cur: money(recoveries.get(cur, {}).get("refund", 0), cur) for cur in sums
        },
        "verified_recoveries": {
            cur: {k: money(v, cur) for k, v in values.items()}
            for cur, values in sorted(recoveries.items())
        },
        "imports": [{**r["report"], "actor": r["actor"]} for r in imports],
        "import_count": count,
    }


def detail(ledger: Ledger, ident: str) -> dict:
    row = ledger.conn.execute(_cases(ledger).where(db.cases.c.id == ident)).mappings().first()
    if row is None:
        raise KeyError("Case not found")
    f = ledger.get(db.findings, ident)
    outcomes = list(
        ledger.conn.execute(
            outcome_query(ledger)
            .where(db.outcomes.c.case_id == ident)
            .order_by(db.outcomes.c.at, db.outcomes.c.id)
        ).mappings()
    )
    record = _case_view(row, outcomes)
    for side in ("original", "extra"):
        src = ledger.get(db.postings, row[side])
        record[side] = {**Posting(**src["document"]).public(), "import_id": src["import_id"]}
    return {
        **record,
        "reasons": f["reasons"],
        "rule_version": f["rule_version"],
        "outcomes": [
            {k: v for k, v in r.items() if k not in {"scope_id", "amount_minor"}}
            | {"amount": money(r["amount_minor"], r["currency"])}
            for r in outcomes
        ],
        "history": [
            {k: r[k] for k in ("actor", "at", "action", "detail")}
            for r in ledger.rows(db.events, db.events.c.case_id == ident, order=db.events.c.at)
        ],
    }


def _evidence(ledger: Ledger, case: dict, request: Decision) -> None:
    ref = clean(request.reference)
    if not ref or redact_text(ref) != ref or request.kind not in ADJUSTMENTS:
        raise ReviewError("Provide an evidence type and a non-sensitive external reference.")
    if not request.amount:
        raise ReviewError("Provide the amount on the correction.")
    f = ledger.get(db.findings, case["id"])
    payment = Posting(**ledger.get(db.postings, f["extra"])["document"])
    amount = units(request.amount, payment.currency)
    if amount <= 0 or amount > units(case["open_amount"], payment.currency):
        raise ReviewError("Evidence must be positive and may not exceed the remaining exposure.")
    adj = replace(
        payment,
        posting_id="evidence-" + key(payment.entity, ref.casefold()),
        status=request.kind,
        amount=amount,
        related_posting_id=payment.posting_id,
        related_source=payment.source,
        evidence_ref=ref,
        lines={},
        rows=[],
        invoice_total=None,
    )
    ingest(ledger, [adj])


def decide(ledger: Ledger, ident: str, request: Decision, *, independent: bool) -> dict:
    action = request.action
    permission = (
        AuthPermission.APPROVE_RUNS
        if action in {"verify", "dispute"}
        else AuthPermission.MUTATE_RUNS
    )
    if not ledger.actor.has_permission(permission):
        raise PermissionError("This operation requires the corresponding payment review role.")
    case = detail(ledger, ident)
    if case["version"] != request.version:
        raise Conflict("Another reviewer changed this case. Refresh before continuing.")
    state = case["state"]
    if state == "superseded":
        raise Conflict("The underlying match is no longer active.")
    reason = redact_text(clean(request.reason, limit=500))
    who = case["assignee"]
    changed_offset = None
    audit = {"reason": reason, "previous": state}
    if action == "assign":
        who = redact_text(clean(request.assignee))
        audit["assignee"] = who
    elif action == "refer" and state == "new":
        state = "in_review"
        who = redact_text(clean(request.assignee)) or who or ledger.actor.id
    elif action == "dismiss" and state in {"new", "in_review"}:
        if any(o["state"] == "verified" for o in case["outcomes"]):
            raise Conflict("Reopen verified outcomes before dismissing.")
        state = "dismissed"
    elif action == "evidence" and state == "in_review":
        _evidence(ledger, case, request)
        result = detail(ledger, ident)
        if result["state"] != "awaiting_verification":
            raise Conflict("Evidence did not create a new verifiable amount.")
        ledger.event(ident, action, **audit)
        return detail(ledger, ident)
    elif action in {"verify", "dispute"} and state == "awaiting_verification":
        items = ledger.rows(db.outcomes, db.outcomes.c.case_id == ident)
        item = next(
            (o for o in items if o["state"] == "pending" and o["id"] == request.outcome_id), None
        )
        if not item:
            raise Conflict("Select current pending evidence.")
        if independent and ledger.actor.id == item["submitted_by"]:
            raise PermissionError("Another approver must review this evidence.")
        item["state"] = "verified" if action == "verify" else "disputed"
        if action == "dispute":
            changed_offset = item["id"]
        ledger.update(
            db.outcomes,
            item["id"],
            state=item["state"],
            verified_by=ledger.actor.id,
            verified_at=now(),
        )
        audit.update(
            reference=item["reference"],
            kind=item["kind"],
            amount=money(item["amount_minor"], item["currency"]),
            currency=item["currency"],
        )
        totals = _totals(items)
        if not totals["pending"]:
            state = "in_review"
            if sum(totals.values()) == units(case["amount"], case["currency"]):
                state = item["kind"]
    elif action == "reopen" and state in {"prevented", "recovered", "dismissed", "in_review"}:
        if state != "dismissed" and not ledger.actor.has_permission(AuthPermission.APPROVE_RUNS):
            raise PermissionError("Reopening financial evidence requires approval permission.")
        state = "in_review"
        # A replacement voucher and the disputed voucher must never be claimable together.
        reopen = [o for o in case["outcomes"] if o["state"] == "verified"]
        if not reopen and case["state"] != "dismissed":
            reopen = [o for o in case["outcomes"] if o["state"] == "disputed"][-1:]
        for item in reopen:
            if item["state"] == "disputed":
                changed_offset = item["id"]
            ledger.update(
                db.outcomes, item["id"], state="pending", verified_by=None, verified_at=None
            )
            state = "awaiting_verification"
        if state == case["state"]:
            raise Conflict("No decision to reopen.")
    else:
        raise Conflict("That decision is not valid for the current case state.")
    ledger.update(
        db.cases, ident, state=state, assignee=who, version=case["version"] + 1, updated_at=now()
    )
    ledger.event(ident, action, status=state, **audit)
    if changed_offset:
        reconcile_dispute(ledger, changed_offset)
    return detail(ledger, ident)
