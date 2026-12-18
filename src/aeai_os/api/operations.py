"""Authenticated, read-only runtime status for the React Operations Center.

No arbitrary shell commands, environment changes, process spawning or secret
reads are exposed. Business actions already live in governed routers.
"""

from __future__ import annotations

from collections import Counter
from heapq import nlargest

from fastapi import APIRouter

from aeai_os.api.auth import RunReader
from aeai_os.operations.heartbeat import read_heartbeat
from aeai_os.runs.repository import InMemoryRunRepository
from aeai_os.schemas.enums import WorkflowJobStatus
from aeai_os.security.redaction import redact_value
from aeai_os.settings import AppSettings


def build_operations_router(repository, settings: AppSettings) -> APIRouter:
    router = APIRouter(prefix="/operations", tags=["operations"])

    @router.get("/status")
    def status(actor: RunReader) -> dict:
        # Filter every run before counting jobs or returning task text.
        visible = {
            run.id: run
            for run in repository.list_runs()
            if actor.can_access(
                run.metadata.get("organization_id", "local-org"),
                run.metadata.get("workspace_id", "default"),
            )
        }
        # Count every accessible job, including retries on older runs. Bound
        # only the detail list, and avoid a database round trip per run.
        scoped = [job for job in repository.list_workflow_jobs() if job.run_id in visible]
        counts = Counter(job.status for job in scoped)
        tally = {state.value: counts[state] for state in WorkflowJobStatus}
        jobs = [
            {
                "id": job.id,
                "run_id": job.run_id,
                "task": visible[job.run_id].task[:160],
                "status": job.status.value,
                "created_at": job.created_at.isoformat(),
                "attempt_count": job.attempt_count,
                "max_attempts": job.max_attempts,
                "error_summary": redact_value(job.error_summary),
            }
            for job in nlargest(50, scoped, key=lambda item: item.created_at)
        ]
        embedded = type(repository) is InMemoryRunRepository
        worker = (
            {"online": True, "active": False, "last_seen": None} if embedded else read_heartbeat()
        )
        mode = "inline" if embedded else "managed"
        worker["mode"] = mode
        # The monitor store's heartbeat is already exposed at /monitoring/summary.
        # Do not read across tenants or mix monitor data into the run queue.
        if not embedded and not worker["online"]:
            guidance = "Workflow worker offline. Start the managed stack or check your deployment worker service."  # noqa: E501
        elif tally["queued"]:
            guidance = "Jobs are queued and should be claimed automatically."
        else:
            guidance = "No investigations waiting in this workspace."
        return {
            "workflow_worker": worker,
            "queue": tally,
            "guidance": guidance,
            "jobs": jobs,
            "execution_mode": settings.workflow_execution_mode,
            "repository": "persistent" if not embedded else "temporary",
            "actions": {"retry_dead_letter": True, "arbitrary_shell": False},
        }

    return router
