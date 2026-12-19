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

    @router.get("/usage-summary")
    def usage_summary(actor: RunReader) -> dict:
        visible_runs = sorted(
            (
                run
                for run in repository.list_runs()
                if actor.can_access(
                    run.metadata.get("organization_id", "local-org"),
                    run.metadata.get("workspace_id", "default"),
                )
            ),
            key=lambda item: item.updated_at,
            reverse=True,
        )[:50]
        rows = []
        totals = {
            "calls": 0,
            "completed": 0,
            "blocked": 0,
            "failed": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
        }
        latest_ledger = None
        for run in visible_runs:
            events = repository.list_events(run.id)
            run_calls = 0
            run_completed = 0
            run_blocked = 0
            run_failed = 0
            run_in = 0
            run_out = 0
            run_cost = 0.0
            has_usage = False
            for event in events:
                for key in ("llm_usage_summary", "question_usage_summary", "analyst_usage_summary"):
                    summary = event.payload.get(key)
                    if (
                        isinstance(summary, dict)
                        and isinstance(summary.get("model_calls"), int)
                        and isinstance(summary.get("estimated_cost_usd"), (int, float))
                    ):
                        has_usage = True
                        run_calls += int(summary.get("model_calls", 0))
                        run_completed += int(summary.get("model_calls_completed", 0))
                        run_blocked += int(summary.get("model_calls_blocked", 0))
                        run_failed += int(summary.get("model_calls_failed", 0))
                        run_in += int(summary.get("estimated_input_units", 0))
                        run_out += int(summary.get("estimated_output_units", 0))
                        run_cost += float(summary.get("estimated_cost_usd", 0.0))
                        if latest_ledger is None and isinstance(
                            summary.get("app_ledger_booked_usd"), (int, float)
                        ):
                            latest_ledger = {
                                "booked_usd": float(summary["app_ledger_booked_usd"]),
                                "monthly_budget_usd": float(
                                    summary.get(
                                        "monthly_app_budget_usd",
                                        settings.llm_monthly_budget_usd,
                                    )
                                ),
                                "month": summary.get("month"),
                            }
            if has_usage:
                totals["calls"] += run_calls
                totals["completed"] += run_completed
                totals["blocked"] += run_blocked
                totals["failed"] += run_failed
                totals["input_tokens"] += run_in
                totals["output_tokens"] += run_out
                totals["estimated_cost_usd"] = round(totals["estimated_cost_usd"] + run_cost, 6)
                rows.append(
                    {
                        "run_id": run.id,
                        "task": run.task[:160],
                        "updated_at": run.updated_at.isoformat(),
                        "model_calls": run_calls,
                        "model_calls_completed": run_completed,
                        "model_calls_blocked": run_blocked,
                        "estimated_input_units": run_in,
                        "estimated_output_units": run_out,
                        "estimated_cost_usd": round(run_cost, 6),
                    }
                )
        return {
            "runs_sampled": len(visible_runs),
            "zero_llm_runs": max(
                0, len(visible_runs) - sum(1 for r in rows if r["model_calls"] > 0)
            ),
            "totals": totals,
            "ledger": latest_ledger
            or {
                "booked_usd": totals["estimated_cost_usd"],
                "monthly_budget_usd": settings.llm_monthly_budget_usd,
                "month": None,
            },
            "runs": rows,
        }

    return router
