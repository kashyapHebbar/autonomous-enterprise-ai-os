"""Reconcile a full export under the workspace lock, or commit nothing."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, replace
from uuid import uuid4

from aeai_os.payments.domain import ADJUSTMENTS, Conflict, Posting, ReviewError, key, money
from aeai_os.payments.matching import RULE_VERSION, Finding, adjustments, find_exceptions
from aeai_os.payments.store import Ledger, now
from aeai_os.storage import payment_schema_v1 as db


def _new_postings(ledger: Ledger, batch_id: str, additions: list[Posting], position: int) -> None:
    suppliers, contracts, invoices, records = {}, {}, {}, []
    for n, p in enumerate(additions, 1):
        supplier = p.supplier_ref
        suppliers[supplier] = {"id": supplier, "name": p.supplier, "entity": p.entity}
        contract = key(supplier, p.contract_id) if p.contract_id else None
        if contract:
            contracts[contract] = {"id": contract, "ref": p.contract_id, "supplier_ref": supplier}
        invoice = p.invoice_ref
        if invoice not in invoices or p.invoice_total:
            invoices[invoice] = {
                "id": invoice,
                "ref": p.invoice_id,
                "supplier_ref": supplier,
                "invoice_date": p.invoice_date,
                "currency": p.currency,
                "total_minor": p.invoice_total,
                "contract_ref": contract,
            }
        records.append(
            {
                "id": p.id,
                "entity": p.entity,
                "invoice_ref": invoice,
                "import_id": batch_id,
                "position": position + n,
                "source": p.source,
                "posting_id": p.posting_id,
                "currency": p.currency,
                "status": p.status,
                "amount_minor": p.amount,
                "document": asdict(p),
                "related_id": p.target if p.status in ADJUSTMENTS else None,
                "evidence_key": key(p.entity, p.evidence_ref.casefold())
                if p.status in ADJUSTMENTS
                else None,
            }
        )
    ledger.bulk(db.suppliers, list(suppliers.values()), unique=True)
    ledger.bulk(db.contracts, list(contracts.values()), unique=True)
    if invoices:
        # Never erase a declared total when a subsequent partial export omits it.
        insert = ledger.insert(db.invoices)
        ledger.conn.execute(
            insert.on_conflict_do_update(
                index_elements=["scope_id", "id"],
                set_={"total_minor": insert.excluded.total_minor},
                where=db.invoices.c.total_minor.is_(None)
                & insert.excluded.total_minor.is_not(None),
            ),
            [{**row, "scope_id": ledger.scope} for row in invoices.values()],
        )
    ledger.bulk(db.postings, records)
    ledger.update_settings(sequence=position + len(additions))


def _finding(f: Finding) -> dict:
    return {
        "original": f.original.id,
        "extra": f.extra.id,
        "excess_minor": f.excess,
        "signature": f.signature,
        "rule_version": RULE_VERSION,
        "score": f.score,
        "reasons": f.reasons,
    }


def _open_cases(ledger: Ledger, new: list[Finding], batch_id: str) -> None:
    # Each match needs a finding, case and event. Insert them in bounded
    # groups so a high-duplicate export does not require three round trips per row.
    for i in range(0, len(new), 500):
        chunk = new[i : i + 500]
        start = {f.id: now() for f in chunk}
        ledger.bulk(db.findings, [dict(id=f.id, **_finding(f)) for f in chunk])
        ledger.bulk(
            db.cases,
            [
                dict(
                    id=f.id,
                    state="new",
                    assignee="",
                    version=1,
                    created_at=start[f.id],
                    updated_at=start[f.id],
                )
                for f in chunk
            ],
        )
        ledger.bulk(
            db.events,
            [
                dict(
                    id=uuid4().hex,
                    case_id=f.id,
                    at=start[f.id],
                    actor=ledger.actor.id,
                    action="detected",
                    detail=dict(
                        import_id=batch_id,
                        rule=RULE_VERSION,
                        amount=money(f.excess, f.extra.currency),
                        currency=f.extra.currency,
                    ),
                )
                for f in chunk
            ],
        )


def _record_finding(
    ledger: Ledger,
    f: Finding,
    batch_id: str,
    prior: dict | None,
    corrections: list[Posting],
    existing: dict[str, dict],
    creators: dict[str, str],
) -> None:
    stamp = now()
    changed = prior is not None and (
        prior["signature"] != f.signature or prior["state"] == "superseded"
    )
    if changed:
        ledger.update(db.findings, f.id, **_finding(f))
        ledger.event(
            f.id,
            "evidence_changed",
            import_id=batch_id,
            prior_status=prior["state"],
            prior_signature=prior["signature"],
            signature=f.signature,
        )
    pending = False
    remaining = f.excess
    for adj in corrections:
        allowed = min(adj.amount, remaining)
        remaining -= allowed
        previous = existing.get(adj.id)
        if previous:
            if changed or previous["amount_minor"] != allowed:
                ledger.update(
                    db.outcomes,
                    adj.id,
                    state="pending" if allowed else "excluded",
                    amount_minor=allowed,
                    verified_by=None,
                    verified_at=None,
                )
                pending = pending or bool(allowed)
            continue
        if not allowed:
            continue
        ledger.add(
            db.outcomes,
            id=adj.id,
            case_id=f.id,
            kind="prevented" if adj.status == "void" else "recovered",
            amount_minor=allowed,
            currency=f.extra.currency,
            reference=adj.evidence_ref,
            submitted_by=creators[adj.id],
            at=stamp,
            state="pending",
        )
        ledger.event(
            f.id,
            "evidence_received",
            reference=adj.evidence_ref,
            kind=adj.status,
            amount=money(allowed, adj.currency),
            currency=adj.currency,
        )
        pending = True
    if pending or changed:
        status = "awaiting_verification" if pending or corrections else "in_review"
        ledger.update(
            db.cases,
            f.id,
            state=status,
            version=prior["version"] + 1 if prior else 1,
            updated_at=stamp,
        )


def _refresh_cases(
    ledger: Ledger, posts: list[Posting], batch_id: str, creators: dict[str, str]
) -> int:
    cases = {row["id"]: row for row in ledger.rows(db.cases)}
    outcomes = {row["id"]: row for row in ledger.rows(db.outcomes)}
    disputed = {i for i, o in outcomes.items() if o["state"] == "disputed"}
    linked = adjustments([p for p in posts if p.id not in disputed])
    matches = find_exceptions(posts, linked)
    for row in ledger.rows(db.findings):
        cases[row["id"]]["signature"] = row["signature"]
    new = [f for f in matches if f.id not in cases]
    _open_cases(ledger, new, batch_id)
    for f in matches:
        prior = cases.pop(f.id, None)
        if not prior and not linked.get(f.extra.id):
            continue
        _record_finding(ledger, f, batch_id, prior, linked.get(f.extra.id, []), outcomes, creators)
    for ident, prior in cases.items():
        if prior["state"] == "superseded":
            continue
        ledger.update(
            db.cases, ident, state="superseded", version=prior["version"] + 1, updated_at=now()
        )
        ledger.conn.execute(
            db.outcomes.update()
            .where(
                db.outcomes.c.scope_id == ledger.scope,
                db.outcomes.c.case_id == ident,
                db.outcomes.c.state != "disputed",
            )
            .values(state="excluded")
        )
        ledger.event(ident, "superseded", import_id=batch_id, prior_status=prior["state"])
    return len(new)


def _stored_postings(ledger: Ledger) -> tuple[dict[str, Posting], dict[str, str]]:
    documents = {}
    creators = {}
    # Rebuild from the ordered canonical ledger, never from a truncated report.
    stored = ledger.conn.execute(
        ledger.query(db.postings)
        .with_only_columns(db.postings.c.id, db.postings.c.document, db.imports.c.actor)
        .join(
            db.imports,
            (db.imports.c.id == db.postings.c.import_id)
            & (db.imports.c.scope_id == db.postings.c.scope_id),
        )
        .order_by(db.postings.c.position)
    )
    for ident, document, actor in stored:
        documents[ident] = Posting(**document)
        creators[ident] = actor
    return documents, creators


def reconcile_dispute(ledger: Ledger, evidence_id: str) -> None:
    """Rejecting or reinstating an offset can change other installments on the bill."""
    origin = ledger.get(db.postings, evidence_id)["import_id"]
    documents, creators = _stored_postings(ledger)
    _refresh_cases(ledger, list(documents.values()), origin, creators)


def ingest(ledger: Ledger, rows: list[Posting], *, run_id: str | None = None) -> dict:
    batch_id = uuid4().hex
    digest = key(sorted(key(p.content()) for p in rows))
    stamp = now()
    sources = sorted({p.source for p in rows})
    totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for p in rows:
        totals[p.currency][p.status] += p.amount
    report = {
        "id": batch_id,
        "at": stamp,
        "rows": sum(len(p.rows) for p in rows),
        "postings": len(rows),
        "added": 0,
        "updated": 0,
        "unchanged": len(rows),
        "new_cases": 0,
        "replayed": False,
        "totals": {
            cur: {k: money(v, cur) for k, v in group.items()} for cur, group in totals.items()
        },
        "sources": sources,
        "run_id": run_id,
    }
    if len(sources) > 100:
        raise ReviewError("Use at most 100 source systems per import.")
    prior = ledger.rows(db.imports, db.imports.c.digest == digest, limit=1)
    report["replayed"] = bool(prior)
    ledger.add(
        db.imports,
        id=batch_id,
        digest=digest,
        source=", ".join(sources),
        at=stamp,
        actor=ledger.actor.id,
        run_id=run_id,
        report=report,
    )
    if not prior:
        position = ledger.workspace()["sequence"]
        documents, creators = _stored_postings(ledger)
        additions = []
        for p in rows:
            old = documents.get(p.id)
            if old is None:
                additions.append(p)
            elif old.content() == p.content():
                continue
            elif (
                old.status == "proposed"
                and p.status == "paid"
                and replace(old, status="paid").content() == p.content()
            ):
                # A proposal settling later must not become the original payment
                # solely because its first export was earlier than the paid ledger.
                position += 1
                del documents[p.id]
                ledger.update(
                    db.postings,
                    p.id,
                    status=p.status,
                    document=asdict(p),
                    import_id=batch_id,
                    position=position,
                )
                report["updated"] += 1
            elif (
                old.status == "paid"
                and p.status == "proposed"
                and replace(p, status="paid").content() == old.content()
            ):
                continue
            else:
                raise Conflict(
                    f"Row {p.rows[0]} conflicts with an existing posting. Use a linked adjustment."
                    if p.rows
                    else "This evidence reference is already in use."
                )
            documents[p.id] = p
            creators[p.id] = ledger.actor.id
        report["added"] = len(additions)
        report["unchanged"] -= len(additions) + report["updated"]
        if additions or report["updated"]:
            if len(documents) > 100_000:
                raise ReviewError("Workspace exceeds the supported 100,000-posting review size.")
            # Reconcile under the same transaction. A bad link rolls back the full batch.
            inserted = {p.id for p in additions}
            posts = [p for k, p in documents.items() if k not in inserted] + additions
            refs = set()
            for p in posts:
                if p.status in ADJUSTMENTS:
                    identity = (p.entity, p.evidence_ref.casefold())
                    if identity in refs:
                        raise ReviewError("An evidence reference may be used only once per entity.")
                    refs.add(identity)
            _new_postings(ledger, batch_id, additions, position)
            report["new_cases"] = _refresh_cases(ledger, posts, batch_id, creators)
        ledger.update(db.imports, batch_id, report=report)
    ledger.event(None, "import", import_id=batch_id, added=report["added"], replayed=bool(prior))
    return report
