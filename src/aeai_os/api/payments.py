"""Workspace-scoped AP review. Inputs are snapshots, never credentials or arbitrary URIs."""

from __future__ import annotations

import csv
from contextlib import contextmanager
from hashlib import sha256
from io import StringIO
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from aeai_os.api.auth import AdminUser, RunReader, RunWriter
from aeai_os.payments.domain import MAX_ROWS, Conflict, ReviewError, clean, money
from aeai_os.payments.imports import ingest
from aeai_os.payments.ingest import prepare, read_export
from aeai_os.payments.review import Decision, decide, detail, outcome_query, overview
from aeai_os.payments.store import Ledger, transaction
from aeai_os.runs.repository import ArtifactNotFoundError, RunNotFoundError
from aeai_os.schemas.enums import ArtifactType
from aeai_os.storage import ArtifactStorageError, ArtifactStore
from aeai_os.storage import payment_schema_v1 as db


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(default="", max_length=128)
    records: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_ROWS)


class Retention(BaseModel):
    days: int | None = Field(ge=1, le=3650)


class Purge(BaseModel):
    confirmation: str
    expired_only: bool = True


@contextmanager
def _errors():
    try:
        yield
    except KeyError as exc:
        raise HTTPException(404, "Payment review record not found.") from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ReviewError as exc:
        raise HTTPException(422, str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(409, "The ledger changed. Refresh before retrying.") from exc


def _safe_cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _register(ledger: Ledger) -> str:
    buf = StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "case_id",
            "outcome",
            "currency",
            "amount",
            "evidence_ref",
            "verified_by",
            "verified_at",
            "evidence_type",
            "source",
            "posting_id",
            "import_id",
        ]
    )
    verified = (
        outcome_query(ledger)
        .where(db.outcomes.c.state == "verified")
        .order_by(db.outcomes.c.verified_at)
    )
    for row in ledger.conn.execute(verified).mappings():
        writer.writerow(
            [
                row["case_id"],
                row["kind"],
                row["currency"],
                money(row["amount_minor"], row["currency"]),
                _safe_cell(row["reference"]),
                _safe_cell(row["verified_by"]),
                row["verified_at"],
                row["evidence_type"],
                _safe_cell(row["source"]),
                _safe_cell(row["posting_id"]),
                row["import_id"],
            ]
        )
    return buf.getvalue()


def build_payments_router(
    engine: Engine, repository, artifacts: ArtifactStore, *, max_bytes: int, independent: bool
) -> APIRouter:
    router = APIRouter(prefix="/payment-review", tags=["payment-review"])

    @router.get("")
    def queue(
        actor: RunReader,
        status: Annotated[str, Query(max_length=32)] = "all",
        currency: Annotated[str, Query(max_length=3)] = "",
        search: Annotated[str, Query(max_length=150)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        with transaction(engine, actor) as ledger:
            return overview(
                ledger,
                status=status,
                currency=currency.upper(),
                search=search,
                limit=limit,
                offset=offset,
            ) | {"independent_approval": independent}

    @router.post("/imports")
    def upload(
        actor: RunWriter,
        file: Annotated[UploadFile, File()],
        source: Annotated[str, Form(max_length=128)] = "",
    ):
        payload = file.file.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise HTTPException(413, "Payment file exceeds the configured limit.")
        with _errors():
            rows = read_export(payload, Path(file.filename or "").suffix.lower(), source)
            with transaction(engine, actor, write=True) as ledger:
                return ingest(ledger, rows)

    @router.post("/imports/records")
    def records(actor: RunWriter, payload: Payload):
        with _errors():
            rows = prepare(payload.records, payload.source)
            with transaction(engine, actor, write=True) as ledger:
                return ingest(ledger, rows)

    @router.post("/imports/runs/{run_id}")
    def import_run(
        run_id: str, actor: RunWriter, source: Annotated[str, Query(max_length=128)] = ""
    ):
        try:
            run = repository.get_run(run_id)
            if not actor.can_access(
                run.metadata.get("organization_id", "local-org"),
                run.metadata.get("workspace_id", "default"),
            ):
                raise HTTPException(404, "Run not found.")
            if not run.dataset_artifact_id:
                raise HTTPException(422, "Attach an uploaded payment export first.")
            artifact = repository.get_artifact(run.id, run.dataset_artifact_id)
            if (
                artifact.type != ArtifactType.DATASET
                or artifact.metadata.get("source") not in {"upload", "cloud_snapshot"}
                or not artifact.storage_key
                or not artifact.size_bytes
                or artifact.size_bytes > max_bytes
            ):
                raise HTTPException(
                    422, "Select a stored CSV, TSV or XLSX upload within the file limit."
                )
            ext = Path(artifact.storage_key).suffix.lower()
            if ext not in {".csv", ".tsv", ".xlsx"}:
                raise HTTPException(422, "Select a CSV, TSV or XLSX snapshot.")
            stem = artifact.id if artifact.metadata["source"] == "upload" else "cloud-input"
            data = artifacts.read_dataset_snapshot(
                run.id, stem + ext, artifact.storage_key, artifact.uri, max_bytes
            )
            digest = artifact.metadata.get("snapshot_sha256")
            if len(data) != artifact.size_bytes or digest != sha256(data).hexdigest():
                raise HTTPException(
                    409, "Cannot verify the original upload. Upload a fresh export."
                )
        except (ArtifactNotFoundError, RunNotFoundError, ArtifactStorageError, OSError) as exc:
            raise HTTPException(404, "Run upload unavailable.") from exc
        with _errors():
            rows = read_export(data, ext, source)
            with transaction(engine, actor, write=True) as ledger:
                return ingest(ledger, rows, run_id=run.id)

    @router.get("/cases/{case_id}")
    def view_case(case_id: str, actor: RunReader):
        with _errors(), transaction(engine, actor) as ledger:
            return detail(ledger, case_id)

    @router.post("/cases/{case_id}/decisions")
    def review(case_id: str, actor: RunReader, decision: Decision):
        with _errors(), transaction(engine, actor, write=True) as ledger:
            return decide(ledger, case_id, decision, independent=independent)

    @router.get("/register.csv")
    def download(actor: RunReader) -> Response:
        with transaction(engine, actor) as ledger:
            data = _register(ledger)
        return Response(
            content=data,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="verified-savings.csv"'},
        )

    @router.get("/audit")
    def audit(
        actor: AdminUser,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        with transaction(engine, actor) as ledger:
            events = db.events
            query = (
                ledger.query(events)
                .with_only_columns(*(c for c in events.c if c.name != "scope_id"))
                .order_by(events.c.at.desc(), events.c.id.desc())
                .offset(offset)
                .limit(limit + 1)
            )
            rows = [dict(row) for row in ledger.conn.execute(query).mappings()]
            return {"events": rows[:limit], "has_more": len(rows) > limit}

    @router.get("/retention")
    def retention(actor: AdminUser):
        with transaction(engine, actor) as ledger:
            return ledger.retention()

    @router.put("/retention")
    def policy(actor: AdminUser, request: Retention):
        with transaction(engine, actor, write=True) as ledger:
            ledger.update_settings(retention_days=request.days)
            ledger.event(None, "retention", days=request.days)
            return ledger.retention()

    @router.delete("/ledger", status_code=204)
    def erase(actor: AdminUser, request: Purge) -> Response:
        with _errors(), transaction(engine, actor, write=True) as ledger:
            ledger.purge(clean(request.confirmation, limit=300), expired_only=request.expired_only)
        return Response(status_code=204)

    return router
