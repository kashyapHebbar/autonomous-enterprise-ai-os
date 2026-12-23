"""A continuously running concurrent workflow worker pool with a truthful liveness heartbeat.

Use as a managed server process, not from an HTTP request. Database and artifact
storage must be identical to those used by the API. Supports multiple concurrent
worker slots (default 4, configurable via --concurrency or AEAI_WORKER_CONCURRENCY)
so several queued investigations execute simultaneously without head-of-line blocking.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _default_concurrency() -> int:
    raw = os.getenv("AEAI_WORKER_CONCURRENCY", "4").strip()
    try:
        return max(1, min(16, int(raw)))
    except ValueError:
        return 4


def main() -> int:
    from aeai_os.connectors import (
        build_connector_installation_repository,
        build_default_connector_registry,
        build_default_credential_provider_registry,
    )
    from aeai_os.operations.heartbeat import write_heartbeat
    from aeai_os.runs.factory import build_run_repository
    from aeai_os.settings import get_settings
    from aeai_os.storage import build_artifact_store
    from aeai_os.workflows.queue import build_workflow_queue
    from aeai_os.workflows.worker import WorkflowWorker

    parser = argparse.ArgumentParser(description="AEAI managed concurrent workflow worker")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--max-jobs", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=_default_concurrency())
    args = parser.parse_args()
    if args.poll_interval < 0.2:
        parser.error("--poll-interval must be at least 0.2 seconds")
    if not 1 <= args.concurrency <= 16:
        parser.error("--concurrency must be between 1 and 16")

    settings = get_settings()
    if settings.run_repository_backend != "sqlalchemy":
        parser.error("Managed workflow worker requires persistent SQLAlchemy repository")
    repo = build_run_repository(settings)
    queue = build_workflow_queue(settings, repo)
    artifact_store = build_artifact_store(settings)
    registry = build_default_connector_registry(
        settings,
        installation_store=build_connector_installation_repository(settings),
        credential_resolver=build_default_credential_provider_registry(),
    )
    pool_id = "managed_" + uuid4().hex[:12]
    stopping = threading.Event()
    counter_lock = threading.Lock()
    active_jobs = 0
    processed = 0

    def stop(*_args):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def heartbeat():
        while not stopping.is_set():
            with counter_lock:
                current_active = active_jobs
            write_heartbeat(
                worker_id=pool_id,
                active=current_active > 0,
                concurrency=args.concurrency,
                active_jobs=current_active,
            )
            stopping.wait(3)

    def run_slot(slot_index: int):
        nonlocal active_jobs, processed
        slot_worker = WorkflowWorker(
            repository=repo,
            artifact_root=settings.artifact_root,
            worker_id=f"{pool_id}_s{slot_index}",
            queue=queue,
            artifact_store=artifact_store,
            connector_registry=registry,
            claim_timeout_seconds=settings.workflow_queue_timeout_seconds,
        )
        while not stopping.is_set():
            with counter_lock:
                if args.max_jobs is not None and processed >= args.max_jobs:
                    stopping.set()
                    break
                active_jobs += 1
            job = None
            try:
                job = slot_worker.process_next_job()
            except Exception:
                logging.exception("Workflow worker slot %s could not process a job", slot_index)
                stopping.wait(2)
            finally:
                with counter_lock:
                    active_jobs = max(0, active_jobs - 1)
            if job is None:
                stopping.wait(args.poll_interval)
                continue
            print(
                f"Workflow {job.run_id}: {job.status} (job {job.id}, slot {slot_index})",
                flush=True,
            )
            with counter_lock:
                processed += 1
                if args.max_jobs is not None and processed >= args.max_jobs:
                    stopping.set()
                    break

    pulse = threading.Thread(target=heartbeat, daemon=True)
    pulse.start()
    print(
        f"AEAI workflow worker online ({args.concurrency} concurrent slots). "
        "Waiting for queued jobs…",
        flush=True,
    )
    threads = [
        threading.Thread(target=run_slot, args=(idx,), name=f"aeai-worker-{idx}")
        for idx in range(args.concurrency)
    ]
    try:
        for t in threads:
            t.start()
        for t in threads:
            while t.is_alive():
                t.join(timeout=0.5)
    finally:
        stopping.set()
        for t in threads:
            t.join(timeout=4)
        pulse.join(timeout=4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
