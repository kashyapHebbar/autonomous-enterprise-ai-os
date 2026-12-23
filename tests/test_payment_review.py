"""Regression coverage for the same review over multiple files, users and processes."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from aeai_os.api.app import create_app
from aeai_os.payments.domain import ReviewError, money, units
from aeai_os.payments.ingest import prepare
from aeai_os.payments.matching import adjustments, find_exceptions
from aeai_os.runs.sqlalchemy_repository import SQLAlchemyRunRepository
from aeai_os.storage import payment_schema_v1 as db
from aeai_os.storage.migrations import upgrade_database

ROOT = "/payment-review"
SAMPLE = Path(__file__).resolve().parents[1] / "frontend/public/payment-review-example.csv"
PAID = {
    "posting_id": "A",
    "supplier": "Harbor Supply Ltd",
    "invoice_id": "INV-1042",
    "invoice_date": "2026-04-06",
    "amount": "1000.00",
    "currency": "USD",
    "payment_status": "paid",
}
EXTRA = {**PAID, "posting_id": "B", "payment_status": "proposed"}
TOKEN_PROFILES = (
    "view=viewer|Read|viewer|acme|finance;op=operator|Write|operator|acme|finance;"
    "rev=reviewer|Review|reviewer|acme|finance;own=owner|Own|admin|acme|finance,ops;"
    "else=other|Other|admin|beta|finance"
)


def auth(name):
    return {"Authorization": f"Bearer {name}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_PAYMENT_DB_PATH", str(tmp_path / "ap.db"))
    with TestClient(create_app(artifact_root=tmp_path)) as api:
        yield api


def send(c, *records, source="Ledger", code=200, headers=None):
    r = c.post(
        ROOT + "/imports/records", json={"source": source, "records": records}, headers=headers
    )
    assert r.status_code == code, r.text
    return r.json()


def decision(c, case, action, code=200, headers=None, **kwargs):
    response = c.post(
        ROOT + f"/cases/{case['id']}/decisions",
        headers=headers,
        json={
            "action": action,
            "version": case["version"],
            "reason": "Source record checked",
            **kwargs,
        },
    )
    assert response.status_code == code, response.text
    return response.json()


def report(c, headers=None):
    r = c.get(ROOT, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_payment_prevention_idempotent_across_runs_and_restarts(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'run.db'}"
    upgrade_database(url)

    def app():
        return create_app(SQLAlchemyRunRepository.from_url(url), tmp_path)

    with TestClient(app()) as api:
        send(api, PAID)
        send(
            api,
            {
                **EXTRA,
                "supplier": "Harbor Supply",
                "invoice_id": "inv1042",
                "invoice_date": "2026-04-07",
            },
            source="Batch",
        )
        summary = report(api)
        assert summary["total"] == 1
        assert summary["currencies"]["USD"] == dict(
            possible="1000.00", pending="0.00", recovered="0.00", prevented="0.00"
        )
        case = summary["cases"][0]
        decision(api, case, "verify", 409)
        reviewing = decision(api, case, "refer", assignee="finance")
        decision(api, case, "dismiss", 409)
        assert (
            reviewing["original"]["source"] == "Ledger" and reviewing["extra"]["source"] == "Batch"
        )
        decision(api, reviewing, "evidence", 422, kind="refund", amount="100", reference="R-1")
        decision(api, reviewing, "evidence", 422, kind="void", amount="1100", reference="V-2")
        pending = decision(api, reviewing, "evidence", kind="void", amount="1000", reference="V-1")
        assert pending["state"] == "awaiting_verification" and pending["prevented"] == "0.00"
        assert pending["pending"] == "1000.00"
        evidence = pending["outcomes"][0]["id"]
        case = decision(api, pending, "verify", outcome_id=evidence)
        assert case["state"] == "prevented"
        decision(api, pending, "verify", 409, outcome_id=evidence)
    with TestClient(app()) as other:
        assert send(other, PAID)["replayed"]
        second = report(other)
        assert second["total"] == 1 and second["open"] == 0
        assert second["currencies"]["USD"]["prevented"] == "1000.00"
        assert second["cases"][0]["id"] == case["id"]
        assert other.get(ROOT + "/register.csv").text.count("V-1") == 1
        reopened = decision(other, case, "reopen")
        assert reopened["prevented"] == "0.00"
        disputed = decision(other, reopened, "dispute", outcome_id=evidence)
        assert disputed["open_amount"] == "1000.00"
        assert "V-1" not in other.get(ROOT + "/register.csv").text
        assert any(e["action"] == "verify" for e in disputed["history"])


def test_partial_recovery_cash_and_credit_are_never_prevention(client):
    send(client, PAID, {**EXTRA, "payment_status": "paid"})
    case = decision(client, report(client)["cases"][0], "refer")
    decision(client, case, "evidence", 422, kind="void", amount="1000", reference="V-9")
    for amount, kind, expected in [("120.01", "credit", "879.99"), ("879.99", "refund", "0.00")]:
        case = decision(client, case, "evidence", kind=kind, amount=amount, reference=kind + "-9")
        evidence = next(v for v in case["outcomes"] if v["state"] == "pending")
        case = decision(client, case, "verify", outcome_id=evidence["id"])
        assert case["open_amount"] == expected
    assert case["state"] == "recovered"
    assert case["recovered"] == "1000.00" and case["prevented"] == "0.00"
    saved = list(csv.DictReader(io.StringIO(client.get(ROOT + "/register.csv").text)))
    assert [s["amount"] for s in saved] == ["120.01", "879.99"]


def test_imported_credit_requires_confirmation_and_binds_to_identity(client):
    paid = {**EXTRA, "payment_status": "paid"}
    credit = {
        **paid,
        "posting_id": "credit",
        "related_posting_id": "B",
        "payment_status": "credit",
        "amount": "(250.35)",
        "evidence_ref": "CM1",
    }
    send(client, PAID, paid, credit)
    summary = report(client)
    assert summary["currencies"]["USD"] == dict(
        possible="749.65", pending="250.35", recovered="0.00", prevented="0.00"
    )
    for fields in [
        {"currency": "GBP"},
        {"amount": "1001"},
        {"supplier": "Unrelated"},
        {"related_posting_id": "missing"},
        {"invoice_id": "bad"},
    ]:
        send(client, {**credit, "evidence_ref": "CM2", "posting_id": "C2", **fields}, code=422)
    send(client, {**credit, "posting_id": "another"}, code=422)
    assert report(client) == summary


def test_new_evidence_reopens_only_a_materially_changed_case(client):
    send(client, PAID, EXTRA)
    closed = decision(client, report(client)["cases"][0], "dismiss")
    send(client, EXTRA, PAID)
    assert report(client)["cases"][0]["state"] == "dismissed"
    send(client, {**EXTRA, "payment_status": "paid"})
    latest = report(client)["cases"][0]
    assert latest["id"] == closed["id"] and latest["state"] == "in_review"
    send(
        client,
        {
            **PAID,
            "posting_id": "A2",
            "payment_status": "reversal",
            "related_posting_id": "A",
            "evidence_ref": "VR-1",
        },
    )
    assert report(client)["cases"][0]["state"] == "superseded"
    assert report(client)["currencies"]["USD"]["possible"] == "0.00"


@pytest.mark.parametrize(
    ("code", "value", "minor"),
    [
        ("JPY", "100", 100),
        ("USD", ".01", 1),
        ("KWD", "0.001", 1),
        ("INR", "(₹1,000.10)", -100010),
        ("USD", "90071992547409.91", 9007199254740991),
    ],
)
def test_ledger_never_rounds_amounts(code, value, minor):
    assert units(value, code) == minor
    assert units(money(minor, code), code) == minor


@pytest.mark.parametrize(
    ("code", "value"),
    [
        ("JPY", "0.5"),
        ("GBP", "€99"),
        ("USD", "0.001"),
        ("BAD", "2"),
        ("USD", "5%"),
        ("USD", "NaN"),
        ("USD", "1,2"),
        ("USD", "1e9999"),
        ("USD", "-0.00"),
    ],
)
def test_reject_unsafe_amounts(code, value):
    with pytest.raises(ReviewError):
        units(value, code)


def test_multi_currency_never_blends_or_matches(client):
    send(client, PAID, {**EXTRA, "currency": "EUR"})
    assert report(client)["total"] == 0
    send(client, {**PAID, "posting_id": "C", "currency": "EUR"}, {**EXTRA, "posting_id": "D"})
    counts = report(client)
    assert set(counts["currencies"]) == {"USD", "EUR"} and counts["total"] == 2
    assert "possible" not in counts
    assert client.get(ROOT + "?currency=EUR").json()["matched"] == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"supplier": "Bridge Foods"}, 0),
        ({"entity": "Elsewhere"}, 0),
        ({"invoice_id": "INV1042", "invoice_date": "2026-04-07"}, 1),
        ({"invoice_id": "INV-1024"}, 1),
        ({"invoice_id": "INV-1043"}, 0),
        ({"invoice_id": "INV-1042", "invoice_date": "2027-04-06"}, 0),
        ({"supplier": "Harbour Supply"}, 1),
        ({"supplier": "Harbor Supply LLC"}, 1),
        ({"source": "second", "supplier_key": "HS-4", "supplier": "Harbor group"}, 1),
        ({"supplier_key": "HS-9"}, 0),
    ],
)
def test_labeled_vendor_invoice_and_date_cases(changes, expected):
    rows = prepare([{**PAID, "supplier_key": "HS-4"}, {**EXTRA, **changes}], "Ledger")
    assert len(find_exceptions(rows, adjustments(rows))) == expected


def test_installments_and_invoice_lines_are_not_distinct_invoices(client):
    first = {**PAID, "invoice_total": "1200", "amount": "300.00", "installment_id": "one"}
    second = {**EXTRA, "amount": "600.00", "installment_id": "two", "invoice_total": "1200"}
    batch = send(client, {**first, "line_id": "1"}, {**first, "line_id": "2"}, second)
    assert batch["postings"] == 2 and batch["rows"] == 3
    assert report(client)["total"] == 0
    send(client, {**second, "posting_id": "over", "amount": "100"})
    assert report(client)["currencies"]["USD"]["possible"] == "100.00"


def test_transaction_rolls_back_on_conflict_and_ignores_unrelated_fields(client):
    send(client, PAID)
    send(client, EXTRA, {**PAID, "amount": "19.00"}, code=409)
    send(client, EXTRA, EXTRA, code=422)
    send(client, {**EXTRA, "account_notes": "never-store-this-field"})
    assert report(client)["import_count"] == 2
    with client.app.state.payment_engine.connect() as conn:
        assert "never-store" not in str(conn.execute(select(db.postings.c.document)).all())


def test_two_concurrent_imports_and_competing_review_decisions(client):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(client, PAID, EXTRA), range(2)))
        assert sorted(r["added"] for r in results) == [0, 2]
        c = report(client)["cases"][0]

        def decide(action):
            return client.post(
                ROOT + f"/cases/{c['id']}/decisions",
                json={"action": action, "reason": "Fields checked", "version": 1},
            ).status_code

        assert sorted(pool.map(decide, ["dismiss", "refer"])) == [200, 409]


def test_upload_and_duplicate_run_import_preserve_original_case(client):
    payload = SAMPLE.read_bytes()
    response = client.post(ROOT + "/imports", files={"file": ("input.csv", payload)})
    assert response.status_code == 200 and response.json()["new_cases"] == 2
    for _ in range(2):
        run = client.post("/runs", json={"task": "Review vendor payment data"}).json()
        assert (
            client.post(
                f"/runs/{run['id']}/datasets/upload",
                files={"file": ("payments.csv", payload, "text/csv")},
            ).status_code
            == 201
        )
        r = client.post(ROOT + "/imports/runs/" + run["id"])
        assert r.status_code == 200 and r.json()["replayed"], r.text
    assert report(client)["total"] == 2


def test_acl_and_approvals(monkeypatch, client):
    monkeypatch.setenv("AEAI_AUTH_MODE", "token")
    monkeypatch.setenv("AEAI_AUTH_TOKEN_PROFILES", TOKEN_PROFILES)
    send(client, PAID, EXTRA, code=403, headers=auth("view"))
    send(client, PAID, EXTRA, headers=auth("op"))
    case = report(client, auth("view"))["cases"][0]
    for headers in [auth("else"), {**auth("own"), "X-AEAI-Workspace-ID": "ops"}]:
        assert report(client, headers)["total"] == 0
        assert client.get(ROOT + "/cases/" + case["id"], headers=headers).status_code == 404
        decision(client, case, "dismiss", 404, headers=headers)
    decision(client, case, "refer", 403, headers=auth("view"))
    reviewing = decision(client, case, "refer", headers=auth("op"))
    pending = decision(
        client,
        reviewing,
        "evidence",
        headers=auth("op"),
        kind="void",
        reference="V-1",
        amount="1000",
    )
    evidence = pending["outcomes"][0]["id"]
    decision(client, pending, "verify", 403, headers=auth("op"), outcome_id=evidence)
    decided = decision(client, pending, "verify", headers=auth("rev"), outcome_id=evidence)
    assert decided["outcomes"][0]["verified_by"] == "reviewer"
    assert "V-1" not in client.get(ROOT + "/register.csv", headers=auth("else")).text


def test_retention_requires_scope_confirmation_and_preserves_other_workspaces(monkeypatch, client):
    monkeypatch.setenv("AEAI_AUTH_MODE", "token")
    monkeypatch.setenv("AEAI_AUTH_TOKEN_PROFILES", TOKEN_PROFILES)
    for owner in ("own", "else"):
        send(client, PAID, EXTRA, headers=auth(owner))
    assert client.put(ROOT + "/retention", headers=auth("op"), json={"days": 1}).status_code == 403
    assert (
        client.put(ROOT + "/retention", headers=auth("own"), json={"days": 1}).json()["eligible"]
        is False
    )

    def purge(confirm):
        return client.request(
            "DELETE", ROOT + "/ledger", headers=auth("own"), json={"confirmation": confirm}
        )

    assert purge("DELETE acme/finance").status_code == 409
    assert purge("DELETE beta/finance").status_code == 422
    with client.app.state.payment_engine.begin() as conn:
        conn.execute(
            db.events.update().values(at=(datetime.now(UTC) - timedelta(days=3)).isoformat())
        )
    assert purge("DELETE acme/finance").status_code == 204
    assert report(client, auth("own"))["total"] == 0
    assert report(client, auth("else"))["total"] == 1
    events = client.get(ROOT + "/audit", headers=auth("own")).json()["events"]
    assert [event["action"] for event in events] == ["purge"]
    assert events[0]["actor"] == "owner" and events[0]["detail"]["expired_only"]


def test_admin_audit_paginates_workspace_only(monkeypatch, client):
    monkeypatch.setenv("AEAI_AUTH_MODE", "token")
    monkeypatch.setenv("AEAI_AUTH_TOKEN_PROFILES", TOKEN_PROFILES)
    send(client, PAID, EXTRA, headers=auth("op"))
    case = report(client, auth("op"))["cases"][0]
    decision(client, case, "refer", headers=auth("op"))
    endpoint = ROOT + "/audit"
    assert client.get(endpoint, headers=auth("op")).status_code == 403
    assert client.get(endpoint, headers=auth("else")).json()["events"] == []
    page = client.get(endpoint + "?limit=2", headers=auth("own")).json()
    assert page["has_more"]
    assert [e["action"] for e in page["events"]] == ["refer", "import"]
    last = client.get(endpoint + "?limit=2&offset=2", headers=auth("own")).json()
    assert not last["has_more"]
    assert [e["action"] for e in last["events"]] == ["detected"]
    assert all(
        event["actor"] == "operator" and "scope_id" not in event
        for event in page["events"] + last["events"]
    )


def test_snapshot_requires_original_bytes_and_server_provenance(client, tmp_path):
    run = client.post("/runs", json={"task": "Compare open invoices"}).json()
    root = "/runs/" + run["id"]
    raw = SAMPLE.read_bytes()
    attached = client.post(root + "/datasets/upload", files={"file": ("invoices.csv", raw)}).json()
    endpoint = ROOT + "/imports/runs/" + run["id"]
    artifact = client.app.state.run_repository.get_artifact(run["id"], attached["id"])
    digest = artifact.metadata.pop("snapshot_sha256")
    assert client.post(endpoint).status_code == 409
    artifact.metadata["snapshot_sha256"] = digest
    Path(attached["uri"]).write_bytes(raw.replace(b"1000", b"9000"))
    assert client.post(endpoint).status_code == 409
    r = client.post(
        root + "/datasets/reference",
        json={
            "uri": str(SAMPLE),
            "format": "csv",
            "metadata": {
                "source": "upload",
                "size_bytes": len(raw),
                "storage_key": attached["storage_key"],
            },
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["metadata"]["source"] == "reference"
    assert client.post(endpoint).status_code == 422
    assert not report(client)["imports"]


@pytest.mark.parametrize("file", ["export.xlsx", "export.tsv"])
def test_tabular_exports_and_atomic_formula_rejection(client, file):
    from openpyxl import Workbook

    rows = list(csv.reader(io.StringIO(SAMPLE.read_text())))

    def submit(rows):
        if file.endswith("xlsx"):
            book = Workbook()
            for record in rows:
                book.active.append(record)
            out = io.BytesIO()
            book.save(out)
            data = out.getvalue()
        else:
            data = "\n".join("\t".join(r) for r in rows).encode()
        return client.post(ROOT + "/imports", files={"file": (file, data)})

    if file.endswith("xlsx"):
        rows[-1][8] = "=40+2"
        assert submit(rows).status_code == 422
        assert report(client)["import_count"] == 0
        rows[-1][8] = "425.80"
    assert submit(rows).json()["new_cases"] == 2
    assert submit(rows).json()["replayed"]
    assert submit([rows[0] + ["Invoice number"], *rows[1:]]).status_code == 422


def test_export_formula_guard_and_confidential_validation(client):
    send(client, PAID, EXTRA)
    start = decision(client, report(client)["cases"][0], "refer")
    proof = decision(client, start, "evidence", kind="void", amount="1000", reference="=SUM(1)")
    decision(client, proof, "verify", outcome_id=proof["outcomes"][0]["id"])
    data = client.get(ROOT + "/register.csv")
    assert "'=SUM(1)" in data.text
    assert data.headers["cache-control"] == "no-store"
    response = client.post(ROOT + "/imports/records", json={"records": ["private invoice"]})
    assert response.status_code == 422 and "private invoice" not in response.text


def test_partial_credit_reduces_replacement_exposure_only_once(client):
    correction = {
        **PAID,
        "posting_id": "credit",
        "amount": "250",
        "payment_status": "credit",
        "related_posting_id": "A",
        "evidence_ref": "CM-42",
    }
    send(client, PAID, correction, EXTRA, {**EXTRA, "posting_id": "third"})
    assert report(client)["currencies"]["USD"]["possible"] == "1750.00"


def test_replacing_disputed_evidence_keeps_an_audit_trail(client):
    send(client, PAID, EXTRA)
    case = decision(client, report(client)["cases"][0], "refer")
    case = decision(client, case, "evidence", kind="void", amount="1000", reference="wrong")
    case = decision(client, case, "dispute", outcome_id=case["outcomes"][0]["id"])
    case = decision(client, case, "evidence", kind="void", amount="1000", reference="correct")
    assert case["pending"] == "1000.00"
    right = next(o for o in case["outcomes"] if o["reference"] == "correct")
    assert right["state"] == "pending"
    case = decision(client, case, "verify", outcome_id=right["id"])
    case = decision(client, case, "reopen")
    assert [o["state"] for o in case["outcomes"]] == ["disputed", "pending"]
    assert case["pending"] == "1000.00" and case["prevented"] == "0.00"


def test_proposal_before_ledger_stays_the_same_case_after_settlement(client):
    send(client, EXTRA)
    send(client, PAID)
    case = decision(client, report(client)["cases"][0], "refer")
    send(client, {**EXTRA, "payment_status": "paid"})
    current = report(client)
    assert current["total"] == 1
    assert current["cases"][0]["id"] == case["id"]
    assert current["cases"][0]["version"] == case["version"] + 1


def test_bulk_matching_and_search_both_sides(client):
    from dataclasses import replace

    row = prepare([PAID], "Ledger")[0]
    records = [
        replace(row, posting_id=str(i), invoice_id=f"INV{i:05d}{i:05d}") for i in range(3200)
    ]
    records.append(replace(records[2190], posting_id="extra", status="proposed"))
    findings = find_exceptions(records, adjustments(records))
    assert len(findings) == 1 and findings[0].original.posting_id == "2190"
    send(client, PAID, {**EXTRA, "invoice_id": "INV1042", "source": "Batch"})
    for term in ("INV-1042", "Ledger", "Batch", "INV1042"):
        assert client.get(ROOT, params={"search": term}).json()["matched"] == 1
    assert client.get(ROOT, params={"search": "%"}).json()["matched"] == 0


def test_dispute_immediately_recalculates_installments_and_reopen_reverses_it(client):
    def installment(posting_id, amount):
        return {**PAID, "invoice_total": "1000", "amount": amount, "posting_id": posting_id}

    send(
        client,
        installment("A", "600"),
        installment("B", "600"),
        {
            **installment("CREDIT", "600"),
            "related_posting_id": "B",
            "payment_status": "credit",
            "evidence_ref": "CR-1",
        },
        installment("C", "200"),
    )
    initial = report(client)
    assert initial["total"] == 1 and initial["currencies"]["USD"]["pending"] == "200.00"
    case = client.get(ROOT + "/cases/" + initial["cases"][0]["id"]).json()
    disputed = decision(client, case, "dispute", outcome_id=case["outcomes"][0]["id"])
    # Without the credit, both B and C exceed the total by 200 each.
    assert report(client)["currencies"]["USD"]["possible"] == "400.00"
    assert report(client)["open"] == 2
    decision(client, disputed, "reopen")
    after = report(client)
    assert after["open"] == 1 and after["counts"]["superseded"] == 1
    assert after["currencies"] == initial["currencies"]


def test_corrections_are_separated_from_returned_cash(client):
    send(client, PAID, dict(EXTRA, payment_status="paid"))
    case = decision(client, report(client)["cases"][0], "refer")
    for kind, value in (("credit", "150"), ("refund", "800"), ("reversal", "50")):
        case = decision(client, case, "evidence", kind=kind, amount=value, reference=kind + "-42")
        pending = next(o for o in case["outcomes"] if o["state"] == "pending")
        assert pending["evidence_type"] == kind
        case = decision(client, case, "verify", outcome_id=pending["id"])
    assert report(client)["verified_recoveries"]["USD"] == {
        "credit": "150.00",
        "refund": "800.00",
        "reversal": "50.00",
    }
    exported = csv.DictReader(io.StringIO(client.get(ROOT + "/register.csv").text))
    assert [r["evidence_type"] for r in exported] == ["credit", "refund", "reversal"]


def test_versioned_payment_evaluation_tracks_misses_amounts_and_false_alarms():
    import json

    from scripts.evaluate_payment_review import EXAMPLES, evaluate

    fixture = json.loads(EXAMPLES.read_text())
    result = evaluate(fixture)
    assert result["scenarios"] >= 31 and result["true_positives"] >= 17
    assert not result["false_positives"] and not result["missed"] and not result["wrong_amounts"]
    fixture["cases"][0]["expected"] = {"wrong": "USD 10.00"}
    fixture["cases"][1]["expected"] = {"B": "USD 0.01"}
    changed = evaluate(fixture)
    assert changed["missed"] == [["paid-twice", "wrong"]]
    assert changed["false_positives"] == [["paid-twice", "B"]]
    assert changed["wrong_amounts"] == [["bank-batch", "B"]]
    assert changed["precision"] < 1 and changed["recall"] < 1
