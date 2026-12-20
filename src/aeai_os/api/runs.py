from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from aeai_os.agents.analyst_tools import (
    AnalystToolRequest,
    AnalystToolResponse,
    investigate_question,
)
from aeai_os.agents.run_questions import (
    RunQuestionRequest,
    RunQuestionResponse,
    answer_question,
    stream_answer_question,
)
from aeai_os.agents.sql_analyst import (
    GovernedSqlValidationError,
    SqlAnalystRequest,
    SqlAnalystResponse,
    execute_governed_sql_analysis,
    stream_governed_sql_analysis,
)
from aeai_os.api.auth import RunApprover, RunReader, RunWriter
from aeai_os.api.input_access import check_input, private_member
from aeai_os.api.run_schemas import (
    AgentEventResponse,
    ApprovalDecisionRequest,
    ArtifactLineageResponse,
    ArtifactResponse,
    AttachDatasetReferenceRequest,
    AuditEventResponse,
    CreateDeploymentRequest,
    CreateRunRequest,
    DeploymentApprovalDecisionRequest,
    EvaluationResponse,
    GraphNodeResponse,
    ImportRunArchiveRequest,
    RunDetailResponse,
    RunExecutionResponse,
    RunResponse,
    RunTimelineItemResponse,
    WorkflowJobControlRequest,
    WorkflowJobResponse,
    agent_event_to_response,
    artifact_lineage_to_response,
    artifact_to_response,
    audit_event_to_response,
    build_run_timeline,
    evaluation_to_response,
    graph_node_to_response,
    run_to_detail_response,
    run_to_execution_response,
    run_to_response,
    workflow_job_to_response,
)
from aeai_os.artifacts import ArtifactLineageService
from aeai_os.connectors import ConnectorRegistry
from aeai_os.data.cloud import PROVIDERS, CloudError, read_csv
from aeai_os.data.sources import (
    DataSourceNotFoundError,
    DataSourceRegistry,
    DataSourceValidationError,
)
from aeai_os.deployments import (
    DeploymentApprovalError,
    decide_deployment_approval,
    request_deployment_approval,
)
from aeai_os.llm.gateway import LLMError, build_llm_gateway
from aeai_os.observability.tracing import current_trace_id
from aeai_os.orchestration.service import OrchestrationError, OrchestrationResult
from aeai_os.runs.archive import (
    RunArchiveConflictError,
    RunArchiveError,
    export_run_archive,
    import_run_archive,
)
from aeai_os.runs.models import AgentEventRecord
from aeai_os.runs.repository import (
    ArtifactNotFoundError,
    GraphNodeNotFoundError,
    InMemoryRunRepository,
    RunNotFoundError,
    WorkflowJobNotFoundError,
    WorkflowJobStateError,
    utc_now,
)
from aeai_os.schemas.enums import AgentEventType, ArtifactType, RunStatus
from aeai_os.security.auth import AuthenticatedUser
from aeai_os.security.sessions import COOKIE
from aeai_os.settings import get_settings
from aeai_os.storage import ArtifactStorageError, ArtifactStore
from aeai_os.workflows import (
    DynamicWorkflowError,
    ProcurementWorkflowError,
    build_procurement_orchestrator,
    execute_dynamic_workflow,
    execute_procurement_workflow,
)
from aeai_os.workflows.queue import WorkflowQueueBackend
from aeai_os.workflows.worker import (
    WorkflowWorker,
    enqueue_dynamic_workflow,
    enqueue_procurement_workflow,
)

ALLOWED_UPLOAD_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".ndjson",
    ".parquet",
    ".xlsx",
}
PREVIEWABLE_ARTIFACT_TYPES = {
    ArtifactType.SCHEMA_PROFILE,
    ArtifactType.QUALITY_REPORT,
    ArtifactType.KPI_TABLE,
    ArtifactType.CHART,
    ArtifactType.DASHBOARD,
    ArtifactType.REPORT,
    ArtifactType.CODE,
    ArtifactType.EVALUATION,
    ArtifactType.DEPLOYMENT,
}
WorkflowJobControlBody = Annotated[
    WorkflowJobControlRequest,
    Body(default_factory=WorkflowJobControlRequest),
]


def build_runs_router(
    repository: InMemoryRunRepository,
    artifact_root: Path,
    artifact_store: ArtifactStore,
    workflow_queue: WorkflowQueueBackend | None = None,
    workflow_execution_mode: str = "sync",
    procurement_workflow_max_attempts: int = 3,
    data_source_registry: DataSourceRegistry | None = None,
    connector_registry: ConnectorRegistry | None = None,
):
    router = APIRouter(prefix="/runs", tags=["runs"])
    lineage_service = ArtifactLineageService(repository)
    primary_execution_mode = workflow_execution_mode.strip().lower()
    if primary_execution_mode not in {"sync", "async"}:
        raise ValueError("workflow_execution_mode must be either 'sync' or 'async'.")

    @router.post("", response_model=RunDetailResponse, status_code=status.HTTP_201_CREATED)
    def create_run(
        request: Annotated[CreateRunRequest, Body(...)],
        actor: RunWriter,
    ) -> RunDetailResponse:
        if request.dataset_uri and request.data_source_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Use either dataset_uri or data_source_id when creating a run, not both.",
            )
        data_source = None
        if request.data_source_id:
            if data_source_registry is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Data source registry is not configured.",
                )
            try:
                data_source = data_source_registry.validate_for_execution(
                    request.data_source_id,
                    actor.organization_id,
                    actor.workspace_id,
                )
            except DataSourceNotFoundError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(exc),
                ) from exc
            except DataSourceValidationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "status": exc.result.status,
                        "message": exc.result.message,
                        "details": exc.result.details,
                    },
                ) from exc

        if request.dataset_uri:
            check_input(actor, request.dataset_uri)
        if data_source:
            check_input(actor, data_source.dataset_uri, data_source.source_type)
        if private_member(actor):
            request.metadata = {
                k: v
                for k, v in request.metadata.items()
                if k in {"source", "dataset_origin"}
                and v in ("guided-workflow-setup", "react-command-center", "demo")
            }
        run_metadata = dict(request.metadata)
        run_metadata.update(_tenant_metadata(actor))
        if data_source is not None:
            run_metadata.update(
                {
                    "data_source_id": data_source.id,
                    "data_source_name": data_source.name,
                    "data_source_type": data_source.source_type,
                    "connector_id": data_source.connector_id,
                    "credential_profile_id": data_source.credential_profile_id,
                }
            )

        uri = data_source.dataset_uri if data_source else request.dataset_uri
        snapshot = None
        snapshot_ext = ".csv"
        if (
            data_source is not None
            and data_source.source_type in {"s3_object", "gcs_object", "azure_blob"}
            and connector_registry is not None
        ):
            from aeai_os.connectors import ConnectorInstallationError
            from aeai_os.connectors.explorer import ConnectorExplorer

            inst_id = str(data_source.metadata.get("installation_id") or "").strip()
            asset_id = str(
                data_source.metadata.get("asset_id") or data_source.metadata.get("key") or ""
            ).strip()
            try:
                installation = connector_registry.get_installation(inst_id, actor.organization_id)
                snapshot = ConnectorExplorer(connector_registry).download_object_bytes(
                    installation, asset_id
                )
            except (KeyError, ValueError, ConnectorInstallationError) as exc:
                raise HTTPException(422, str(exc)) from None
            snapshot_ext = Path(asset_id).suffix.lower() or ".csv"
            run_metadata.update(
                data_source_type=data_source.source_type,
                cloud_uri=data_source.dataset_uri,
            )
        elif uri and uri.partition(":")[0].lower() in PROVIDERS:
            try:
                snapshot = read_csv(uri, actor.organization_id, actor.workspace_id)
            except CloudError as exc:
                raise HTTPException(422, str(exc)) from None
            run_metadata.update(data_source_type="cloud", cloud_uri=uri)
            if not data_source:
                run_metadata["data_source_name"] = uri.rsplit("/", 1)[-1]

        run = repository.create_run(task=request.task, metadata=run_metadata)
        if snapshot is not None:
            filename = (uri or "cloud-input.csv").rsplit("/", 1)[-1]
            stored = artifact_store.write_bytes(
                run_id=run.id,
                node_id="datasets",
                filename=f"cloud-input{snapshot_ext}",
                payload=snapshot,
                content_type="text/csv" if snapshot_ext == ".csv" else "application/octet-stream",
                metadata={"cloud_uri": uri, "filename": filename},
            )
            repository.add_artifact(
                run_id=run.id,
                artifact_type=ArtifactType.DATASET,
                uri=stored.uri,
                metadata={
                    **stored.metadata,
                    **run_metadata,
                    "source": "cloud_snapshot",
                    "format": snapshot_ext.lstrip("."),
                    "filename": filename,
                    "size_bytes": len(snapshot),
                },
            )
            run = repository.get_run(run.id)
        elif request.dataset_uri:
            repository.add_artifact(
                run_id=run.id,
                artifact_type=ArtifactType.DATASET,
                uri=request.dataset_uri,
                metadata={
                    "source": "reference",
                    **request.metadata,
                    **_tenant_metadata(actor),
                },
            )
            run = repository.get_run(run.id)
        elif data_source is not None:
            repository.add_artifact(
                run_id=run.id,
                artifact_type=ArtifactType.DATASET,
                uri=data_source.dataset_uri,
                metadata=data_source.dataset_metadata(),
            )
            run = repository.get_run(run.id)
        _record_audit_event(
            repository,
            run.id,
            actor,
            action="run.create",
            details={
                "dataset_uri": request.dataset_uri,
                "data_source_id": request.data_source_id,
                "metadata_keys": sorted(run_metadata),
            },
        )
        return run_to_detail_response(
            run,
            repository.list_artifacts(run.id),
            repository.list_evaluations(run.id),
            repository.list_events(run.id),
        )

    @router.get("", response_model=list[RunResponse])
    def list_runs(user: RunReader) -> list[RunResponse]:
        return [
            run_to_response(run) for run in repository.list_runs() if _run_is_visible_to(run, user)
        ]

    @router.post("/import", response_model=RunDetailResponse, status_code=status.HTTP_201_CREATED)
    def import_run(
        request: Annotated[ImportRunArchiveRequest, Body(...)],
        actor: RunWriter,
    ) -> RunDetailResponse:
        try:
            if private_member(actor):
                raise HTTPException(403, "Only the local owner can import archives.")
            archive = deepcopy(request.archive)
            archive.setdefault("run", {}).setdefault("metadata", {}).update(_tenant_metadata(actor))
            archive_run_id = str(archive.get("run", {}).get("id") or "").strip()
            if archive_run_id:
                try:
                    existing_run = repository.get_run(archive_run_id)
                except RunNotFoundError:
                    pass
                else:
                    if not _run_is_visible_to(existing_run, actor):
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Run not found: {archive_run_id}",
                        )
            run = import_run_archive(
                repository,
                archive,
                overwrite=request.overwrite,
            )
        except RunArchiveConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except RunArchiveError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        _record_audit_event(
            repository,
            run.id,
            actor,
            action="run.import_archive",
            target={"run_id": run.id},
            details={"overwrite": request.overwrite},
        )
        return run_to_detail_response(
            repository.get_run(run.id),
            repository.list_artifacts(run.id),
            repository.list_evaluations(run.id),
            repository.list_events(run.id),
        )

    @router.get("/{run_id}/export", response_model=dict[str, Any])
    def export_run(run_id: str, user: RunReader) -> dict[str, Any]:
        _get_run_or_404(repository, run_id, user)
        return export_run_archive(repository, run_id)

    @router.get("/{run_id}", response_model=RunDetailResponse)
    def get_run(run_id: str, user: RunReader) -> RunDetailResponse:
        run = _get_run_or_404(repository, run_id, user)
        return run_to_detail_response(
            run,
            repository.list_artifacts(run_id),
            repository.list_evaluations(run_id),
            repository.list_events(run_id),
        )

    @router.get("/{run_id}/questions", response_model=list[RunQuestionResponse])
    def list_run_questions(run_id: str, user: RunReader) -> list[RunQuestionResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            RunQuestionResponse.model_validate(event.payload["run_question_record"])
            for event in repository.list_events(run_id)
            if event.node_id == "run_questions" and "run_question_record" in event.payload
        ]

    @router.post("/{run_id}/questions", response_model=RunQuestionResponse)
    def ask_about_run(
        run_id: str,
        question: RunQuestionRequest,
        actor: RunWriter,
    ) -> RunQuestionResponse:
        run = _get_run_or_404(repository, run_id, actor)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409, detail="Finish the workflow before asking about its results."
            )
        settings = get_settings()
        if not settings.run_questions_enabled:
            raise HTTPException(
                status_code=409,
                detail="Run questions are disabled. Set AEAI_RUN_QUESTIONS_ENABLED=true in the backend terminal.",  # noqa: E501
            )
        prior = [
            event
            for event in repository.list_events(run_id)
            if event.node_id == "run_questions" and "run_question_record" in event.payload
        ]
        # Reuse an identical saved, run-scoped answer without an additional HF call.
        # Cached answers retain the original verified evidence references.
        normalized_question = " ".join(question.question.casefold().split())
        for earlier in reversed(prior):
            record = earlier.payload["run_question_record"]
            if " ".join(str(record.get("question", "")).casefold().split()) == normalized_question:
                return RunQuestionResponse.model_validate(record)
        if not settings.llm_enabled and not (
            question.provider and question.provider.strip().lower() in {"ollama", "vllm", "local"}
        ):
            raise HTTPException(
                status_code=503, detail="Hugging Face inference is not configured on the server."
            )
        max_questions = max(1, min(settings.run_questions_max_per_run, 100))
        if len(prior) >= max_questions:
            raise HTTPException(
                status_code=429, detail="Question allowance for this run has been reached."
            )
        source = next(
            (
                artifact
                for artifact in reversed(repository.list_artifacts(run_id))
                if artifact.type == ArtifactType.KPI_TABLE
                and artifact.metadata.get("source") == "analytics_code_agent"
                and artifact.metadata.get("format") == "json"
            ),
            None,
        )
        if source is None:
            raise HTTPException(
                status_code=422,
                detail="This workflow has no verified analytical results to ask about.",
            )
        try:
            analysis = artifact_store.read_json(source.uri)
            if not isinstance(analysis.get("kpis"), dict):
                raise ValueError("Calculated KPI evidence missing")
        except (ValueError, ArtifactStorageError, OSError, KeyError):
            raise HTTPException(
                status_code=422, detail="Verified analytical evidence is unavailable."
            ) from None
        gw_kwargs: dict[str, Any] = {"settings": settings, "purpose": "briefing"}
        if question.provider:
            gw_kwargs["provider_override"] = question.provider
        if question.model:
            gw_kwargs["model_override"] = question.model
        try:
            gateway = build_llm_gateway(**gw_kwargs)
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if gateway is None:
            raise HTTPException(status_code=503, detail="Hugging Face gateway is not configured.")
        question_id = f"question_{uuid4().hex}"
        try:
            result, usage = answer_question(
                question=question.question.strip(),
                analysis=analysis,
                source_artifact_id=source.id,
                gateway=gateway,
                settings=settings,
                question_id=question_id,
                conversation_history=[
                    {
                        "question": str(event.payload["run_question_record"].get("question", "")),
                        "answer": str(event.payload["run_question_record"].get("answer", "")),
                    }
                    for event in prior[-3:]
                ],
            )
        except (LLMError, ValueError, KeyError, TypeError):
            raise HTTPException(
                status_code=502,
                detail="The model could not provide a verified answer. No answer was saved. See the Hugging Face usage ledger for any billed attempt.",  # noqa: E501
            ) from None
        record = RunQuestionResponse(
            id=question_id,
            question=question.question.strip(),
            answer=result["answer"],
            evidence=result["evidence"],
            limitations=result["limitations"],
            model=gateway.model,
            estimated_cost_usd=usage["estimated_cost_usd"],
            created_at=utc_now().isoformat(),
        )
        repository.add_event(
            AgentEventRecord(
                id=f"event_{uuid4().hex}",
                run_id=run_id,
                node_id="run_questions",
                event_type=AgentEventType.LOG,
                created_at=utc_now(),
                payload={
                    "message": "User-requested answer grounded in existing verified run evidence.",
                    "run_question_record": record.model_dump(),
                    "question_usage_summary": usage,
                },
            )
        )
        return record

    @router.post("/{run_id}/questions/stream")
    def stream_ask_about_run(
        run_id: str,
        question: RunQuestionRequest,
        actor: RunWriter,
    ) -> StreamingResponse:
        run = _get_run_or_404(repository, run_id, actor)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409, detail="Finish the workflow before asking about its results."
            )
        settings = get_settings()
        if not settings.run_questions_enabled:
            raise HTTPException(
                status_code=409,
                detail="Run questions are disabled. Set AEAI_RUN_QUESTIONS_ENABLED=true first.",
            )
        prior = [
            event
            for event in repository.list_events(run_id)
            if event.node_id == "run_questions" and "run_question_record" in event.payload
        ]
        max_questions = max(1, min(settings.run_questions_max_per_run, 100))
        if len(prior) >= max_questions:
            raise HTTPException(
                status_code=429, detail="Question allowance for this run has been reached."
            )
        source = next(
            (
                artifact
                for artifact in reversed(repository.list_artifacts(run_id))
                if artifact.type == ArtifactType.KPI_TABLE
                and artifact.metadata.get("source") == "analytics_code_agent"
                and artifact.metadata.get("format") == "json"
            ),
            None,
        )
        if source is None:
            raise HTTPException(
                status_code=422,
                detail="This workflow has no verified analytical results to ask about.",
            )
        analysis = artifact_store.read_json(source.uri)
        gw_kwargs: dict[str, Any] = {"settings": settings, "purpose": "briefing"}
        if question.provider:
            gw_kwargs["provider_override"] = question.provider
        if question.model:
            gw_kwargs["model_override"] = question.model
        try:
            gateway = build_llm_gateway(**gw_kwargs)
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if gateway is None:
            raise HTTPException(status_code=503, detail="LLM inference gateway is not enabled.")

        history = [
            {
                "question": str(event.payload["run_question_record"].get("question", "")),
                "answer": str(event.payload["run_question_record"].get("answer", "")),
            }
            for event in prior[-3:]
        ]
        question_id = f"question_{uuid4().hex}"

        def event_stream():
            try:
                for pkt in stream_answer_question(
                    question=question.question.strip(),
                    analysis=analysis,
                    source_artifact_id=source.id,
                    gateway=gateway,
                    settings=settings,
                    question_id=question_id,
                    conversation_history=history,
                ):
                    if pkt["type"] == "result":
                        validated = pkt["validated"]
                        usage = pkt["usage"]
                        rec = RunQuestionResponse(
                            id=question_id,
                            question=question.question.strip(),
                            answer=validated["answer"],
                            evidence=validated["evidence"],
                            limitations=validated["limitations"],
                            model=gateway.model,
                            estimated_cost_usd=usage["estimated_cost_usd"],
                            created_at=utc_now().isoformat(),
                        )
                        repository.add_event(
                            AgentEventRecord(
                                id=f"event_{uuid4().hex}",
                                run_id=run_id,
                                node_id="run_questions",
                                event_type=AgentEventType.LOG,
                                created_at=utc_now(),
                                payload={
                                    "message": "Streamed grounded run question answer.",
                                    "run_question_record": rec.model_dump(),
                                    "question_usage_summary": usage,
                                },
                            )
                        )
                        done_pkt = json.dumps({"type": "complete", "record": rec.model_dump()})
                        yield f"data: {done_pkt}\n\n"
                    else:
                        yield f"data: {json.dumps(pkt)}\n\n"
            except Exception as exc:
                safe_msg = str(exc)[:260]
                yield f"data: {json.dumps({'type': 'error', 'detail': safe_msg})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.get("/{run_id}/visualization-cube")
    def get_visualization_cube(run_id: str, user: RunReader) -> dict[str, Any]:
        """Read-only, permission-scoped grouped data. No inference or raw rows."""
        run = _get_run_or_404(repository, run_id, user)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409, detail="Complete the investigation before visualizing its results."
            )
        artifacts = repository.list_artifacts(run_id)
        source = next(
            (
                a
                for a in reversed(artifacts)
                if a.type == ArtifactType.KPI_TABLE
                and a.metadata.get("source") == "analytics_code_agent"
                and a.metadata.get("format") == "json"
            ),
            None,
        )
        dataset = next((a for a in artifacts if a.type == ArtifactType.DATASET), None)
        empty = {
            "cells": [],
            "dimensions": [],
            "covered_transactions": 0,
            "suppressed_cells": 0,
            "note": "Fine-grained filtering is unavailable. Saved overview charts remain accessible.",  # noqa: E501
        }
        if not source or not dataset or get_settings().artifact_storage_backend != "local":
            return empty
        try:
            analysis = artifact_store.read_json(source.uri)
            if not isinstance(analysis, dict) or not isinstance(analysis.get("kpis"), dict):
                return empty
            from aeai_os.intelligence.visualizations import build_visualization_cube

            return build_visualization_cube(dataset.uri, analysis, artifact_root)
        except (ValueError, OSError, KeyError, TypeError, ArtifactStorageError):
            return empty

    @router.get("/{run_id}/analyst-tools", response_model=list[AnalystToolResponse])
    def list_analyst_tools(run_id: str, user: RunReader) -> list[AnalystToolResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            AnalystToolResponse.model_validate(event.payload["analyst_tool_record"])
            for event in repository.list_events(run_id)
            if event.node_id == "analyst_tools" and "analyst_tool_record" in event.payload
        ]

    @router.post("/{run_id}/analyst-tools", response_model=AnalystToolResponse)
    def calculate_analyst_followup(
        run_id: str,
        request: AnalystToolRequest,
        actor: RunWriter,
    ) -> AnalystToolResponse:
        run = _get_run_or_404(repository, run_id, actor)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409,
                detail="Complete the investigation before requesting a new calculation.",
            )
        settings = get_settings()
        if not settings.analyst_tools_enabled:
            raise HTTPException(
                status_code=409,
                detail="New AI calculations are disabled. Enable AEAI_ANALYST_TOOLS_ENABLED first.",
            )
        if not settings.llm_enabled or not settings.llm_api_key:
            raise HTTPException(status_code=503, detail="Hugging Face model is not configured.")
        prior = [
            e
            for e in repository.list_events(run_id)
            if e.node_id == "analyst_tools" and "analyst_tool_record" in e.payload
        ]
        if len(prior) >= max(1, min(settings.analyst_tools_max_per_run, 50)):
            raise HTTPException(
                status_code=429, detail="New-calculation allowance reached for this investigation."
            )
        all_artifacts = repository.list_artifacts(run_id)
        source = next(
            (
                a
                for a in reversed(all_artifacts)
                if a.type == ArtifactType.KPI_TABLE
                and a.metadata.get("source") == "analytics_code_agent"
                and a.metadata.get("format") == "json"
            ),
            None,
        )
        dataset = next((a for a in all_artifacts if a.type == ArtifactType.DATASET), None)
        if source is None or dataset is None:
            raise HTTPException(
                status_code=422,
                detail="A completed run with a local CSV and calculated evidence is required.",
            )
        if settings.artifact_storage_backend != "local":
            raise HTTPException(
                status_code=422,
                detail="New calculations currently support only managed local CSV datasets.",
            )
        try:
            analysis = artifact_store.read_json(source.uri)
            if not isinstance(analysis, dict) or not isinstance(analysis.get("kpis"), dict):
                raise ValueError("Verified analytics evidence missing.")
        except (ValueError, KeyError, OSError, ArtifactStorageError):
            raise HTTPException(
                status_code=422, detail="Saved analytics data is unavailable."
            ) from None
        gateway = build_llm_gateway(settings=settings, purpose="briefing")
        if gateway is None:
            raise HTTPException(status_code=503, detail="AI inference gateway not configured.")
        question_id = f"analyst_{uuid4().hex}"
        recent = [e.payload["analyst_tool_record"]["question"] for e in prior[-3:]]
        try:
            result, usage = investigate_question(
                question=request.question.strip(),
                dataset_uri=dataset.uri,
                analysis=analysis,
                source_artifact_id=source.id,
                artifact_root=artifact_root,
                gateway=gateway,
                settings=settings,
                question_id=question_id,
                recent_questions=recent,
            )
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail="The chosen calculation is unsupported or has insufficient aggregate data. Try a broader spending or monthly trend question.",  # noqa: E501
            ) from None
        except (LLMError, TypeError, KeyError):
            raise HTTPException(
                status_code=502,
                detail="Qwen could not select a verified calculation. No result was stored; see the AI usage ledger for charged attempts.",  # noqa: E501
            ) from None
        record = AnalystToolResponse(
            id=question_id,
            question=request.question.strip(),
            answer=result["answer"],
            tool=result["tool"],
            tool_label=result["tool_label"],
            chart_kind=result["chart_kind"],
            chart_title=result["chart_title"],
            currency=result["currency"],
            points=result["points"],
            verified_total=result["verified_total"],
            evidence_artifact_id=result["evidence_artifact_id"],
            limitations=result["limitations"],
            model=gateway.model,
            estimated_cost_usd=usage["estimated_cost_usd"],
            model_calls=usage["model_calls"],
            created_at=utc_now().isoformat(),
        )
        repository.add_event(
            AgentEventRecord(
                id=f"event_{uuid4().hex}",
                run_id=run_id,
                node_id="analyst_tools",
                event_type=AgentEventType.LOG,
                created_at=utc_now(),
                payload={
                    "message": "User-requested approved analytical calculation completed.",
                    "analyst_tool_record": record.model_dump(),
                    "analyst_usage_summary": usage,
                },
            )
        )
        return record

    @router.get("/{run_id}/sql-analyst", response_model=list[SqlAnalystResponse])
    def list_sql_analyst_queries(run_id: str, user: RunReader) -> list[SqlAnalystResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            SqlAnalystResponse.model_validate(event.payload["sql_analyst_record"])
            for event in repository.list_events(run_id)
            if event.node_id == "sql_analyst" and "sql_analyst_record" in event.payload
        ]

    @router.post("/{run_id}/sql-analyst", response_model=SqlAnalystResponse)
    def run_sql_analyst_query(
        run_id: str,
        request: SqlAnalystRequest,
        actor: RunWriter,
    ) -> SqlAnalystResponse:
        run = _get_run_or_404(repository, run_id, actor)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409,
                detail="Complete the workflow run before executing governed SQL queries.",
            )
        settings = get_settings()
        has_explicit_sql = bool(request.sql and request.sql.strip())
        if not has_explicit_sql and not settings.analyst_tools_enabled:
            raise HTTPException(
                status_code=409,
                detail=(
                    "AI Text-to-SQL is disabled. Enable AEAI_ANALYST_TOOLS_ENABLED "
                    "or use Direct SQL."
                ),
            )
        dataset = next(
            (a for a in repository.list_artifacts(run_id) if a.type == ArtifactType.DATASET),
            None,
        )
        if dataset is None:
            raise HTTPException(status_code=422, detail="No dataset artifact is attached to run.")

        gateway = None
        if not has_explicit_sql:
            is_local_override = bool(
                request.provider and request.provider.strip().lower() in {"ollama", "vllm", "local"}
            )
            if not settings.llm_enabled and not is_local_override:
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "LLM gateway is not configured for natural-language Text-to-SQL. "
                        "Provide a Direct SQL query or enable an LLM provider."
                    ),
                )
            gw_kwargs: dict[str, Any] = {"settings": settings, "purpose": "briefing"}
            if request.provider:
                gw_kwargs["provider_override"] = request.provider
            if request.model:
                gw_kwargs["model_override"] = request.model
            try:
                gateway = build_llm_gateway(**gw_kwargs)
            except LLMError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            if gateway is None:
                raise HTTPException(status_code=503, detail="AI inference gateway not configured.")

        query_id = f"sql_{uuid4().hex}"
        try:
            result, usage = execute_governed_sql_analysis(
                question=request.question,
                explicit_sql=request.sql,
                preferred_chart_kind=request.chart_kind,
                dataset_uri=dataset.uri,
                dataset_metadata=dataset.metadata,
                organization_id=actor.organization_id,
                artifact_root=artifact_root,
                gateway=gateway,
                settings=settings,
                query_id=query_id,
                connector_registry=connector_registry,
            )
        except GovernedSqlValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        record = SqlAnalystResponse(
            id=query_id,
            mode=result["mode"],
            question=result["question"],
            sql=result["sql"],
            rationale=result["rationale"],
            answer=result["answer"],
            chart_kind=result["chart_kind"],
            chart_title=result["chart_title"],
            columns=result["columns"],
            rows=result["rows"],
            points=result["points"],
            row_count_returned=result["row_count_returned"],
            dataset_row_count=result["dataset_row_count"],
            execution_ms=result["execution_ms"],
            engine=result["engine"],
            limitations=result["limitations"],
            model=gateway.model if gateway is not None else None,
            estimated_cost_usd=float(usage.get("estimated_cost_usd", 0.0)),
            model_calls=int(usage.get("model_calls", 0)),
            created_at=utc_now().isoformat(),
        )
        repository.add_event(
            AgentEventRecord(
                id=f"event_{uuid4().hex}",
                run_id=run_id,
                node_id="sql_analyst",
                event_type=AgentEventType.LOG,
                created_at=utc_now(),
                payload={
                    "message": "Governed DuckDB SQL analytical query executed.",
                    "sql_analyst_record": record.model_dump(),
                    "sql_usage_summary": usage,
                },
            )
        )
        return record

    @router.post("/{run_id}/sql-analyst/stream")
    def stream_sql_analyst_query(
        run_id: str,
        request: SqlAnalystRequest,
        actor: RunWriter,
    ) -> StreamingResponse:
        run = _get_run_or_404(repository, run_id, actor)
        if run.status != RunStatus.COMPLETED:
            raise HTTPException(
                status_code=409,
                detail="Complete the workflow run before executing governed SQL queries.",
            )
        settings = get_settings()
        has_explicit_sql = bool(request.sql and request.sql.strip())
        if not has_explicit_sql and not settings.analyst_tools_enabled:
            raise HTTPException(
                status_code=409,
                detail=(
                    "AI Text-to-SQL is disabled. Enable AEAI_ANALYST_TOOLS_ENABLED "
                    "or use Direct SQL."
                ),
            )
        dataset = next(
            (a for a in repository.list_artifacts(run_id) if a.type == ArtifactType.DATASET),
            None,
        )
        if dataset is None:
            raise HTTPException(status_code=422, detail="No dataset artifact is attached to run.")

        gateway = None
        if not has_explicit_sql:
            is_local_override = bool(
                request.provider and request.provider.strip().lower() in {"ollama", "vllm", "local"}
            )
            if not settings.llm_enabled and not is_local_override:
                raise HTTPException(
                    status_code=503,
                    detail="LLM gateway is not enabled. Use Direct SQL or configure a provider.",
                )
            gw_kwargs: dict[str, Any] = {"settings": settings, "purpose": "briefing"}
            if request.provider:
                gw_kwargs["provider_override"] = request.provider
            if request.model:
                gw_kwargs["model_override"] = request.model
            try:
                gateway = build_llm_gateway(**gw_kwargs)
            except LLMError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            if gateway is None:
                raise HTTPException(status_code=503, detail="AI inference gateway not configured.")

        query_id = f"sql_{uuid4().hex}"

        def event_stream():
            try:
                for pkt in stream_governed_sql_analysis(
                    question=request.question,
                    explicit_sql=request.sql,
                    preferred_chart_kind=request.chart_kind,
                    dataset_uri=dataset.uri,
                    dataset_metadata=dataset.metadata,
                    organization_id=actor.organization_id,
                    artifact_root=artifact_root,
                    gateway=gateway,
                    settings=settings,
                    query_id=query_id,
                    connector_registry=connector_registry,
                ):
                    if pkt["type"] == "result":
                        result = pkt["result"]
                        usage = pkt["usage"]
                        rec = SqlAnalystResponse(
                            id=query_id,
                            mode=result["mode"],
                            question=result["question"],
                            sql=result["sql"],
                            rationale=result["rationale"],
                            answer=result["answer"],
                            chart_kind=result["chart_kind"],
                            chart_title=result["chart_title"],
                            columns=result["columns"],
                            rows=result["rows"],
                            points=result["points"],
                            row_count_returned=result["row_count_returned"],
                            dataset_row_count=result["dataset_row_count"],
                            execution_ms=result["execution_ms"],
                            engine=result["engine"],
                            limitations=result["limitations"],
                            model=gateway.model if gateway is not None else None,
                            estimated_cost_usd=float(usage.get("estimated_cost_usd", 0.0)),
                            model_calls=int(usage.get("model_calls", 0)),
                            created_at=utc_now().isoformat(),
                        )
                        repository.add_event(
                            AgentEventRecord(
                                id=f"event_{uuid4().hex}",
                                run_id=run_id,
                                node_id="sql_analyst",
                                event_type=AgentEventType.LOG,
                                created_at=utc_now(),
                                payload={
                                    "message": "Streamed governed DuckDB SQL query completed.",
                                    "sql_analyst_record": rec.model_dump(),
                                    "sql_usage_summary": usage,
                                },
                            )
                        )
                        done_pkt = json.dumps({"type": "complete", "record": rec.model_dump()})
                        yield f"data: {done_pkt}\n\n"
                    else:
                        yield f"data: {json.dumps(pkt)}\n\n"
            except Exception as exc:
                safe_msg = str(exc)[:260]
                yield f"data: {json.dumps({'type': 'error', 'detail': safe_msg})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.post(
        "/{run_id}/execute",
        response_model=RunExecutionResponse,
    )
    def execute_dynamic_analysis(
        run_id: str,
        actor: RunWriter,
    ) -> RunExecutionResponse:
        _get_run_or_404(repository, run_id, actor)
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="run.execute_dynamic_analysis",
        )
        try:
            result = execute_dynamic_workflow(
                repository=repository,
                artifact_root=artifact_root,
                run_id=run_id,
                artifact_store=artifact_store,
                connector_registry=connector_registry,
            )
        except DynamicWorkflowError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        return _execution_response(repository, run_id, result)

    @router.post(
        "/{run_id}/execute/async",
        response_model=WorkflowJobResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def enqueue_dynamic_execution(
        run_id: str,
        actor: RunWriter,
        background_tasks: BackgroundTasks,
    ) -> WorkflowJobResponse:
        """Submit a generic workflow without blocking the HTTP request.

        Local in-memory development runs the job after the response in the API
        process. SQLAlchemy-backed setups use a dedicated worker process.
        """
        _get_run_or_404(repository, run_id, actor)
        try:
            job = enqueue_dynamic_workflow(
                repository=repository,
                run_id=run_id,
                queue=workflow_queue,
            )
        except ValueError as exc:
            message = str(exc)
            code = 400 if "Attach a dataset" in message else 409
            raise HTTPException(status_code=code, detail=message) from exc
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="run.enqueue_dynamic_analysis",
            target={"run_id": run_id, "workflow_job_id": job.id},
        )
        if type(repository) is InMemoryRunRepository:
            # Local mode: a separate Python process cannot share this repository.
            # The task executes after the 202 response is sent.
            def execute_local_job() -> None:
                worker = WorkflowWorker(
                    repository=repository,
                    artifact_root=artifact_root,
                    queue=workflow_queue,
                    artifact_store=artifact_store,
                    connector_registry=connector_registry,
                )
                worker.process_next_job()

            background_tasks.add_task(execute_local_job)
        return workflow_job_to_response(job)

    @router.get("/{run_id}/stream", include_in_schema=True)
    async def stream_run_progress(
        run_id: str,
        request: Request,
        user: RunReader,
    ) -> StreamingResponse:
        """SSE snapshots from persisted state; no fictional progress percentages."""
        _get_run_or_404(repository, run_id, user)

        async def snapshots():
            last_payload = None
            for tick in range(3600):  # Bound each connection to roughly an hour.
                if hasattr(request.app.state, "accounts") and not request.app.state.accounts.lookup(
                    request.cookies.get(COOKIE, "")
                ):
                    break
                if await request.is_disconnected():
                    break
                try:
                    current = repository.get_run(run_id)
                    snapshot = {
                        "run": run_to_response(current).model_dump(mode="json"),
                        "nodes": [
                            graph_node_to_response(node).model_dump(mode="json")
                            for node in repository.list_graph_nodes(run_id)
                        ],
                        "jobs": [
                            workflow_job_to_response(job).model_dump(mode="json")
                            for job in repository.list_workflow_jobs(run_id=run_id)
                        ],
                        "event_count": len(repository.list_events(run_id)),
                    }
                except RunNotFoundError:
                    break
                encoded = json.dumps(snapshot, separators=(",", ":"))
                if encoded != last_payload:
                    yield f"event: snapshot\ndata: {encoded}\n\n"
                    last_payload = encoded
                if current.status in {
                    RunStatus.COMPLETED,
                    RunStatus.FAILED,
                    RunStatus.WAITING_FOR_APPROVAL,
                }:
                    yield "event: finished\ndata: {}\n\n"
                    break
                if tick % 15 == 14:
                    yield ": keepalive\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(
            snapshots(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post(
        "/{run_id}/execute/procurement",
        response_model=RunExecutionResponse | WorkflowJobResponse,
    )
    def execute_procurement(
        run_id: str,
        actor: RunWriter,
        response: Response,
    ) -> RunExecutionResponse | WorkflowJobResponse:
        if primary_execution_mode == "async":
            response.status_code = status.HTTP_202_ACCEPTED
            return _enqueue_procurement_or_400(
                repository=repository,
                run_id=run_id,
                actor=actor,
                queue=workflow_queue,
                max_attempts=procurement_workflow_max_attempts,
            )

        _get_run_or_404(repository, run_id, actor)
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="run.execute_procurement",
        )
        try:
            result = execute_procurement_workflow(
                repository=repository,
                artifact_root=artifact_root,
                run_id=run_id,
                artifact_store=artifact_store,
                connector_registry=connector_registry,
            )
        except ProcurementWorkflowError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        run = repository.get_run(run_id)
        return _execution_response(repository, run.id, result)

    @router.post(
        "/{run_id}/execute/procurement/async",
        response_model=WorkflowJobResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def enqueue_procurement_execution(run_id: str, actor: RunWriter) -> WorkflowJobResponse:
        return _enqueue_procurement_or_400(
            repository=repository,
            run_id=run_id,
            actor=actor,
            queue=workflow_queue,
            max_attempts=procurement_workflow_max_attempts,
        )

    @router.get("/{run_id}/workflow-jobs", response_model=list[WorkflowJobResponse])
    def list_workflow_jobs(run_id: str, user: RunReader) -> list[WorkflowJobResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            workflow_job_to_response(job) for job in repository.list_workflow_jobs(run_id=run_id)
        ]

    @router.get(
        "/{run_id}/workflow-jobs/{job_id}",
        response_model=WorkflowJobResponse,
    )
    def get_workflow_job(run_id: str, job_id: str, user: RunReader) -> WorkflowJobResponse:
        _get_run_or_404(repository, run_id, user)
        try:
            job = repository.get_workflow_job(job_id)
        except WorkflowJobNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        if job.run_id != run_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow job not found for run: {job_id}",
            )
        return workflow_job_to_response(job)

    @router.post(
        "/{run_id}/workflow-jobs/{job_id}/retry",
        response_model=WorkflowJobResponse,
    )
    def retry_dead_letter_workflow_job(
        run_id: str,
        job_id: str,
        request: WorkflowJobControlBody,
        actor: RunWriter,
    ) -> WorkflowJobResponse:
        _get_run_or_404(repository, run_id, actor)
        _get_workflow_job_for_run_or_404(repository, run_id, job_id)
        try:
            if workflow_queue is None:
                job = repository.retry_dead_letter_workflow_job(
                    job_id=job_id,
                    reason=request.reason,
                )
            else:
                job = workflow_queue.retry_dead_letter(
                    job_id=job_id,
                    reason=request.reason,
                )
        except WorkflowJobStateError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="workflow.retry_dead_letter",
            target={"run_id": run_id, "workflow_job_id": job.id},
            details={"reason": request.reason, "attempt_count": job.attempt_count},
        )
        return workflow_job_to_response(job)

    @router.post(
        "/{run_id}/workflow-jobs/{job_id}/dismiss",
        response_model=WorkflowJobResponse,
    )
    def dismiss_dead_letter_workflow_job(
        run_id: str,
        job_id: str,
        request: WorkflowJobControlBody,
        actor: RunWriter,
    ) -> WorkflowJobResponse:
        _get_run_or_404(repository, run_id, actor)
        _get_workflow_job_for_run_or_404(repository, run_id, job_id)
        try:
            if workflow_queue is None:
                job = repository.dismiss_dead_letter_workflow_job(
                    job_id=job_id,
                    reason=request.reason,
                )
            else:
                job = workflow_queue.dismiss_dead_letter(
                    job_id=job_id,
                    reason=request.reason,
                )
        except WorkflowJobStateError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="workflow.dismiss_dead_letter",
            target={"run_id": run_id, "workflow_job_id": job.id},
            details={"reason": request.reason},
        )
        return workflow_job_to_response(job)

    @router.post(
        "/{run_id}/deployments",
        response_model=WorkflowJobResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def create_deployment_request(
        run_id: str,
        request: Annotated[CreateDeploymentRequest, Body(...)],
        actor: RunWriter,
    ) -> WorkflowJobResponse:
        _get_run_or_404(repository, run_id, actor)
        try:
            job = request_deployment_approval(
                repository,
                run_id=run_id,
                artifact_ids=request.artifact_ids,
                destination=request.destination,
                requested_by=request.requested_by,
                rationale=request.rationale,
                metadata=request.metadata,
            )
        except ArtifactNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except DeploymentApprovalError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="deployment.request",
            target={"run_id": run_id, "workflow_job_id": job.id},
            details={
                "artifact_ids": request.artifact_ids,
                "destination": request.destination,
                "requested_by": request.requested_by,
            },
        )
        return workflow_job_to_response(job)

    @router.post(
        "/{run_id}/deployments/{job_id}/approval",
        response_model=WorkflowJobResponse,
    )
    def decide_deployment_request(
        run_id: str,
        job_id: str,
        request: Annotated[DeploymentApprovalDecisionRequest, Body(...)],
        actor: RunApprover,
    ) -> WorkflowJobResponse:
        _get_run_or_404(repository, run_id, actor)
        try:
            result = decide_deployment_approval(
                repository,
                run_id=run_id,
                job_id=job_id,
                approved=request.approved,
                approver=request.approver,
                rationale=request.rationale,
            )
        except WorkflowJobNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ArtifactNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except DeploymentApprovalError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="deployment.approval",
            target={"run_id": run_id, "workflow_job_id": job_id},
            details={
                "approved": request.approved,
                "approver": request.approver,
                "rationale": request.rationale,
            },
        )
        return workflow_job_to_response(result.job)

    @router.get("/{run_id}/graph-nodes", response_model=list[GraphNodeResponse])
    def list_graph_nodes(run_id: str, user: RunReader) -> list[GraphNodeResponse]:
        _get_run_or_404(repository, run_id, user)
        return [graph_node_to_response(node) for node in repository.list_graph_nodes(run_id)]

    @router.get("/{run_id}/events", response_model=list[AgentEventResponse])
    def list_events(run_id: str, user: RunReader) -> list[AgentEventResponse]:
        _get_run_or_404(repository, run_id, user)
        return [agent_event_to_response(event) for event in repository.list_events(run_id)]

    @router.get("/{run_id}/audit-events", response_model=list[AuditEventResponse])
    def list_audit_events(run_id: str, user: RunReader) -> list[AuditEventResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            audit_event
            for event in repository.list_events(run_id)
            if (audit_event := audit_event_to_response(event)) is not None
        ]

    @router.get("/{run_id}/timeline", response_model=list[RunTimelineItemResponse])
    def get_run_timeline(run_id: str, user: RunReader) -> list[RunTimelineItemResponse]:
        run = _get_run_or_404(repository, run_id, user)
        return build_run_timeline(
            run=run,
            workflow_jobs=repository.list_workflow_jobs(run_id=run_id),
            graph_nodes=repository.list_graph_nodes(run_id),
            events=repository.list_events(run_id),
            artifacts=repository.list_artifacts(run_id),
            evaluations=repository.list_evaluations(run_id),
        )

    @router.post(
        "/{run_id}/graph-nodes/{node_id}/approval",
        response_model=RunExecutionResponse,
    )
    def decide_graph_node_approval(
        run_id: str,
        node_id: str,
        request: Annotated[ApprovalDecisionRequest, Body(...)],
        actor: RunApprover,
    ) -> RunExecutionResponse:
        _get_run_or_404(repository, run_id, actor)
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="graph_node.approval",
            target={"run_id": run_id, "node_id": node_id},
            details={"approved": request.approved, "comment": request.comment},
        )
        service = build_procurement_orchestrator(
            repository,
            artifact_root,
            artifact_store=artifact_store,
            connector_registry=connector_registry,
        )
        try:
            result = service.approve_node(
                run_id=run_id,
                node_id=node_id,
                approved=request.approved,
                comment=request.comment,
            )
        except GraphNodeNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except OrchestrationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return _execution_response(repository, run_id, result)

    @router.post(
        "/{run_id}/graph-nodes/{node_id}/retry",
        response_model=RunExecutionResponse,
    )
    def retry_graph_node(run_id: str, node_id: str, actor: RunWriter) -> RunExecutionResponse:
        _get_run_or_404(repository, run_id, actor)
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="graph_node.retry",
            target={"run_id": run_id, "node_id": node_id},
        )
        service = build_procurement_orchestrator(
            repository,
            artifact_root,
            artifact_store=artifact_store,
            connector_registry=connector_registry,
        )
        try:
            result = service.retry_failed_node(run_id=run_id, node_id=node_id)
        except GraphNodeNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except OrchestrationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return _execution_response(repository, run_id, result)

    @router.get("/{run_id}/evaluations", response_model=list[EvaluationResponse])
    def list_evaluations(run_id: str, user: RunReader) -> list[EvaluationResponse]:
        _get_run_or_404(repository, run_id, user)
        return [
            evaluation_to_response(evaluation) for evaluation in repository.list_evaluations(run_id)
        ]

    @router.get("/{run_id}/artifacts", response_model=list[ArtifactResponse])
    def list_artifacts(run_id: str, user: RunReader) -> list[ArtifactResponse]:
        _get_run_or_404(repository, run_id, user)
        return [artifact_to_response(artifact) for artifact in repository.list_artifacts(run_id)]

    @router.get("/{run_id}/artifacts/{artifact_id}", response_model=ArtifactResponse)
    def get_artifact(run_id: str, artifact_id: str, user: RunReader) -> ArtifactResponse:
        artifact = _get_artifact_or_404(repository, run_id, artifact_id, user)
        return artifact_to_response(artifact)

    @router.get("/{run_id}/artifacts/{artifact_id}/content")
    def get_artifact_content(
        run_id: str,
        artifact_id: str,
        user: RunReader,
        download: Annotated[bool, Query()] = False,
    ) -> Response:
        artifact = _get_artifact_or_404(repository, run_id, artifact_id, user)
        if artifact.type not in PREVIEWABLE_ARTIFACT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Artifact type is not available for browser preview: {artifact.type.value}."
                ),
            )
        try:
            payload = artifact_store.read_bytes(artifact.uri)
        except (ArtifactStorageError, OSError) as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Artifact payload is unavailable: {artifact.id}.",
            ) from exc
        headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if download:
            headers["Content-Disposition"] = (
                f'attachment; filename="{_artifact_download_filename(artifact)}"'
            )
        return Response(
            content=payload,
            media_type=_artifact_media_type(artifact),
            headers=headers,
        )

    @router.get(
        "/{run_id}/artifacts/{artifact_id}/lineage",
        response_model=ArtifactLineageResponse,
    )
    def get_artifact_lineage(
        run_id: str,
        artifact_id: str,
        user: RunReader,
    ) -> ArtifactLineageResponse:
        _get_artifact_or_404(repository, run_id, artifact_id, user)
        lineage = lineage_service.build_lineage(run_id, artifact_id)
        return artifact_lineage_to_response(lineage)

    @router.post(
        "/{run_id}/datasets/reference",
        response_model=ArtifactResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def attach_dataset_reference(
        run_id: str,
        request: Annotated[AttachDatasetReferenceRequest, Body(...)],
        actor: RunWriter,
    ) -> ArtifactResponse:
        _get_run_or_404(repository, run_id, actor)
        check_input(actor, request.uri, "local_file")
        if private_member(actor):
            request.metadata = {}
        artifact = repository.add_artifact(
            run_id=run_id,
            artifact_type=ArtifactType.DATASET,
            uri=request.uri,
            metadata={
                "source": "reference",
                "format": request.format,
                **request.metadata,
            },
        )
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="dataset.attach_reference",
            target={"run_id": run_id, "artifact_id": artifact.id},
            details={
                "uri": request.uri,
                "format": request.format,
                "metadata_keys": sorted(request.metadata),
            },
        )
        return artifact_to_response(artifact)

    @router.post(
        "/{run_id}/datasets/upload",
        response_model=ArtifactResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def upload_dataset(
        run_id: str,
        file: Annotated[UploadFile, File(...)],
        actor: RunWriter,
    ) -> ArtifactResponse:
        _get_run_or_404(repository, run_id, actor)
        filename = _validate_upload_filename(file.filename or "")
        payload = await file.read()
        if not payload:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded dataset is empty.",
            )

        extension = Path(filename).suffix.lower()
        artifact_id = repository.next_artifact_id()
        stored_dataset = artifact_store.write_bytes(
            run_id=run_id,
            node_id="datasets",
            filename=f"{artifact_id}{extension}",
            payload=payload,
            content_type=file.content_type,
            metadata={"source": "upload", "filename": filename},
        )

        artifact = repository.add_artifact(
            run_id=run_id,
            artifact_type=ArtifactType.DATASET,
            artifact_id=artifact_id,
            uri=stored_dataset.uri,
            metadata={
                "source": "upload",
                "filename": filename,
                "content_type": file.content_type,
                "size_bytes": len(payload),
                "format": extension.lstrip("."),
                **stored_dataset.metadata,
            },
        )
        _record_audit_event(
            repository,
            run_id,
            actor,
            action="dataset.upload",
            target={"run_id": run_id, "artifact_id": artifact.id},
            details={
                "filename": filename,
                "content_type": file.content_type,
                "size_bytes": len(payload),
                "format": extension.lstrip("."),
            },
        )
        return artifact_to_response(artifact)

    return router


def _record_audit_event(
    repository: InMemoryRunRepository,
    run_id: str,
    actor: AuthenticatedUser,
    *,
    action: str,
    target: dict[str, str] | None = None,
    details: dict[str, object] | None = None,
) -> AgentEventRecord:
    created_at = utc_now()
    run = repository.get_run(run_id)
    payload: dict[str, object] = {
        "message": f"{actor.id} performed {action}.",
        "audit": True,
        "run_id": run_id,
        "trace_id": run.trace_id,
        "action": action,
        "actor": actor.to_audit_payload(),
        "target": target or {"run_id": run_id},
        "timestamp": created_at.isoformat(),
    }
    if details:
        payload["details"] = details
    active_trace_id = current_trace_id()
    if active_trace_id:
        payload["otel_trace_id"] = active_trace_id
    return repository.add_event(
        AgentEventRecord(
            id=f"event_{uuid4().hex}",
            run_id=run_id,
            node_id="api",
            event_type=AgentEventType.AUDIT.value,
            payload=payload,
            created_at=created_at,
        )
    )


def _enqueue_procurement_or_400(
    *,
    repository: InMemoryRunRepository,
    run_id: str,
    actor: AuthenticatedUser,
    queue: WorkflowQueueBackend | None,
    max_attempts: int,
) -> WorkflowJobResponse:
    run = _get_run_or_404(repository, run_id, actor)
    if not run.dataset_artifact_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "A dataset artifact must be attached before enqueueing the procurement workflow."
            ),
        )
    job = enqueue_procurement_workflow(
        repository=repository,
        run_id=run_id,
        queue=queue,
        max_attempts=max_attempts,
    )
    _record_audit_event(
        repository,
        run_id,
        actor,
        action="workflow.enqueue_procurement",
        target={"run_id": run_id, "workflow_job_id": job.id},
    )
    return workflow_job_to_response(job)


def _get_run_or_404(
    repository: InMemoryRunRepository,
    run_id: str,
    actor: AuthenticatedUser,
):
    try:
        run = repository.get_run(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if not _run_is_visible_to(run, actor):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run not found: {run_id}",
        )
    return run


def _get_artifact_or_404(
    repository: InMemoryRunRepository,
    run_id: str,
    artifact_id: str,
    actor: AuthenticatedUser,
):
    _get_run_or_404(repository, run_id, actor)
    try:
        return repository.get_artifact(run_id, artifact_id)
    except ArtifactNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


def _get_workflow_job_for_run_or_404(
    repository: InMemoryRunRepository,
    run_id: str,
    job_id: str,
):
    try:
        job = repository.get_workflow_job(job_id)
    except WorkflowJobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if job.run_id != run_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow job not found for run: {job_id}",
        )
    return job


def _tenant_metadata(actor: AuthenticatedUser) -> dict[str, str]:
    return {
        "organization_id": actor.organization_id,
        "workspace_id": actor.workspace_id,
    }


def _run_is_visible_to(run: Any, actor: AuthenticatedUser) -> bool:
    return actor.can_access(
        run.metadata.get("organization_id", "local-org"),
        run.metadata.get("workspace_id", "default"),
    )


def _execution_response(
    repository: InMemoryRunRepository,
    run_id: str,
    result: OrchestrationResult,
) -> RunExecutionResponse:
    run = repository.get_run(run_id)
    return run_to_execution_response(
        run=run,
        artifacts=repository.list_artifacts(run_id),
        evaluations=repository.list_evaluations(run_id),
        events=repository.list_events(run_id),
        completed_node_ids=result.completed_node_ids,
        failed_node_ids=result.failed_node_ids,
        waiting_for_approval_node_id=result.waiting_for_approval_node_id,
    )


def _validate_upload_filename(filename: str) -> str:
    safe_name = Path(filename).name.strip()
    if not safe_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded dataset must include a filename.",
        )

    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported dataset file type. Allowed extensions: {allowed}.",
        )

    return safe_name


def allowed_upload_extensions() -> Iterable[str]:
    return sorted(ALLOWED_UPLOAD_EXTENSIONS)


def _artifact_media_type(artifact) -> str:
    content_type = artifact.content_type or artifact.metadata.get("content_type")
    if content_type:
        return str(content_type)
    if artifact.type in {ArtifactType.CHART, ArtifactType.DASHBOARD}:
        return "text/html; charset=utf-8"
    if artifact.type == ArtifactType.REPORT:
        return "text/markdown; charset=utf-8"
    if artifact.type == ArtifactType.CODE:
        return "text/plain; charset=utf-8"
    return "application/json"


def _artifact_download_filename(artifact) -> str:
    storage_key = artifact.storage_key or artifact.metadata.get("storage_key") or artifact.uri
    parsed = urlparse(str(storage_key))
    candidate = Path(parsed.path).name if parsed.path else Path(str(storage_key)).name
    if candidate:
        return candidate.replace('"', "")
    suffix = {
        ArtifactType.CHART: ".html",
        ArtifactType.DASHBOARD: ".html",
        ArtifactType.REPORT: ".md",
        ArtifactType.CODE: ".txt",
    }.get(artifact.type, ".json")
    return f"{artifact.id}{suffix}"
