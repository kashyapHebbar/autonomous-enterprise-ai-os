"""Durable scheduled reviews with tenant-scoped history and atomic worker claims."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa

from aeai_os.storage.job_database import job_engine, upsert, write
from aeai_os.storage.job_schema_v1 import alerts, monitors, workers
from aeai_os.storage.job_schema_v1 import monitor_runs as runs

INTERVALS = {"hourly": 3600, "daily": 86400, "weekly": 604800}
ALERT_STATES = {"open", "acknowledged", "resolved"}


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _tenant(table, org, workspace):
    return sa.and_(table.c.organization_id == org, table.c.workspace_id == workspace)


def _dispatch(monitor):
    return sa.and_(
        _tenant(runs, monitor["organization_id"], monitor["workspace_id"]),
        runs.c.monitor_id == monitor["id"],
        runs.c.id == monitor["dispatch_id"],
    )


class MonitorStore:
    def __init__(self, path: str | Path | None = None, *, engine: sa.Engine | None = None) -> None:
        self.engine = job_engine("monitor", path, shared=engine)

    @staticmethod
    def _row(row):
        if row is None:
            return None
        data = dict(row)
        for key in ("enabled", "only_on_change", "ai_escalation", "force_once"):
            if key in data:
                data[key] = bool(data[key])
        for key in ("metrics_json", "evidence_json", "ai_review_json"):
            if key in data:
                data[key.removesuffix("_json")] = json.loads(data.pop(key))
        return data

    def _many(self, query):
        with self.engine.connect() as db:
            return [self._row(row) for row in db.execute(query).mappings()]

    def _one(self, query):
        with self.engine.connect() as db:
            return self._row(db.execute(query.limit(1)).mappings().first())

    def create(
        self,
        *,
        organization_id: str,
        workspace_id: str,
        name: str,
        task: str,
        source_id: str,
        interval: str,
        only_on_change: bool = True,
        ai_escalation: bool = False,
        anomaly_limit: int = 1,
        spend_change_pct: float = 20,
        minimum_completeness: float = 0.95,
    ) -> dict:
        if interval not in INTERVALS:
            raise ValueError("Unsupported monitoring interval.")
        now = utcnow()
        monitor_id = f"mon_{uuid4().hex}"
        with write(self.engine, "monitor", organization_id, workspace_id) as db:
            count = db.scalar(
                sa.select(sa.func.count())
                .select_from(monitors)
                .where(_tenant(monitors, organization_id, workspace_id))
            )
            if count >= 40:
                raise ValueError("Workspace monitoring limit (40) reached.")
            db.execute(
                monitors.insert().values(
                    id=monitor_id,
                    organization_id=organization_id,
                    workspace_id=workspace_id,
                    name=name,
                    task=task,
                    source_id=source_id,
                    interval=interval,
                    enabled=0,
                    only_on_change=int(only_on_change),
                    ai_escalation=int(ai_escalation),
                    anomaly_limit=anomaly_limit,
                    spend_change_pct=spend_change_pct,
                    minimum_completeness=minimum_completeness,
                    next_due_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
        return self.get(monitor_id, organization_id, workspace_id)

    def get(self, monitor_id: str, org: str, workspace: str) -> dict | None:
        return self._one(
            sa.select(monitors).where(
                _tenant(monitors, org, workspace), monitors.c.id == monitor_id
            )
        )

    def list(self, org: str, workspace: str) -> list[dict]:
        return self._many(
            sa.select(monitors)
            .where(_tenant(monitors, org, workspace))
            .order_by(monitors.c.created_at.desc())
        )

    def set_enabled(self, monitor_id: str, org: str, workspace: str, enabled: bool) -> bool:
        with write(self.engine) as db:
            return bool(
                db.execute(
                    monitors.update()
                    .where(_tenant(monitors, org, workspace), monitors.c.id == monitor_id)
                    .values(enabled=int(enabled), updated_at=utcnow())
                ).rowcount
            )

    def trigger(self, monitor_id: str, org: str, workspace: str) -> bool:
        with write(self.engine) as db:
            return bool(
                db.execute(
                    monitors.update()
                    .where(
                        _tenant(monitors, org, workspace),
                        monitors.c.id == monitor_id,
                        monitors.c.enabled == 1,
                    )
                    .values(next_due_at=utcnow(), force_once=1, updated_at=utcnow())
                ).rowcount
            )

    def heartbeat(self, worker_id: str):
        stmt = upsert(self.engine, workers).values(worker_id=worker_id, heartbeat_at=utcnow())
        with write(self.engine) as db:
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["worker_id"], set_={"heartbeat_at": stmt.excluded.heartbeat_at}
                )
            )

    def latest_heartbeat(self) -> str | None:
        with self.engine.connect() as db:
            return db.scalar(sa.select(sa.func.max(workers.c.heartbeat_at)))

    def claim(self, *, limit: int = 2, now: str | None = None) -> list[dict]:
        """Advance next_due before executing. Other PostgreSQL workers skip locked rows."""
        now = now or utcnow()
        claimed = []
        with write(self.engine) as db:
            query = (
                sa.select(monitors)
                .where(monitors.c.enabled == 1, monitors.c.next_due_at <= now)
                .order_by(monitors.c.next_due_at, monitors.c.id)
                .limit(max(1, min(limit, 5)))
                .with_for_update(skip_locked=True)
            )
            for row in db.execute(query).mappings().all():
                record = self._row(row)
                next_due = (_dt(now) + timedelta(seconds=INTERVALS[record["interval"]])).isoformat()
                dispatch_id = f"dispatch_{uuid4().hex}"
                db.execute(
                    monitors.update()
                    .where(monitors.c.id == record["id"])
                    .values(next_due_at=next_due, force_once=0, updated_at=now)
                )
                db.execute(
                    runs.insert().values(
                        id=dispatch_id,
                        monitor_id=record["id"],
                        organization_id=record["organization_id"],
                        workspace_id=record["workspace_id"],
                        started_at=now,
                        status="running",
                    )
                )
                record["dispatch_id"] = dispatch_id
                claimed.append(record)
        return claimed

    def finish(
        self,
        monitor: dict,
        *,
        status: str,
        fingerprint: str | None = None,
        run_id: str | None = None,
        metrics: dict | None = None,
        ai_review: dict | None = None,
        error: str | None = None,
    ):
        if status not in {"completed", "skipped", "failed"}:
            raise ValueError("Invalid monitor dispatch status")
        now = utcnow()
        with write(self.engine) as db:
            owner = _tenant(monitors, monitor["organization_id"], monitor["workspace_id"])
            if not db.scalar(
                sa.select(monitors.c.id)
                .where(owner, monitors.c.id == monitor["id"])
                .with_for_update()
            ):
                return False
            result = db.execute(
                runs.update()
                .where(_dispatch(monitor), runs.c.status == "running")
                .values(
                    finished_at=now,
                    status=status,
                    fingerprint=fingerprint,
                    run_id=run_id,
                    metrics_json=json.dumps(metrics or {}),
                    ai_review_json=json.dumps(ai_review or {}),
                    error=str(error or "")[:300] or None,
                )
                .returning(runs.c.started_at)
            ).scalar_one_or_none()
            if result is None:
                return False
            newer = (
                sa.select(runs.c.id)
                .where(
                    runs.c.monitor_id == monitor["id"],
                    runs.c.started_at > result,
                    runs.c.finished_at.is_not(None),
                )
                .exists()
            )
            values = {"last_checked_at": now, "updated_at": now}
            if run_id is not None:
                values["last_run_id"] = run_id
            if status == "completed":
                values["last_fingerprint"] = fingerprint
            db.execute(
                monitors.update()
                .where(owner, monitors.c.id == monitor["id"], ~newer)
                .values(**values)
            )
            return True

    def last_completed(self, monitor_id: str, org: str, workspace: str) -> dict | None:
        return self._one(
            sa.select(runs)
            .where(
                _tenant(runs, org, workspace),
                runs.c.monitor_id == monitor_id,
                runs.c.status == "completed",
            )
            .order_by(runs.c.started_at.desc())
        )

    def history(self, monitor_id: str, org: str, workspace: str) -> list[dict]:
        return self._many(
            sa.select(runs)
            .where(_tenant(runs, org, workspace), runs.c.monitor_id == monitor_id)
            .order_by(runs.c.started_at.desc())
            .limit(30)
        )

    def create_alert(
        self,
        monitor: dict,
        *,
        rule: str,
        severity: str,
        title: str,
        description: str,
        evidence: dict,
        run_id: str | None,
    ):
        now = utcnow()
        with write(self.engine) as db:
            if not db.scalar(sa.select(runs.c.id).where(_dispatch(monitor))):
                return False
            stmt = (
                upsert(self.engine, alerts)
                .values(
                    id=f"alert_{uuid4().hex}",
                    monitor_id=monitor["id"],
                    organization_id=monitor["organization_id"],
                    workspace_id=monitor["workspace_id"],
                    dispatch_id=monitor["dispatch_id"],
                    run_id=run_id,
                    rule=rule,
                    severity=severity,
                    title=title[:160],
                    description=description[:400],
                    evidence_json=json.dumps(evidence),
                    status="open",
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(index_elements=["monitor_id", "dispatch_id", "rule"])
            )
            return db.scalar(stmt.returning(alerts.c.id)) is not None

    def alerts(self, org: str, workspace: str, *, state: str | None = None) -> list[dict]:
        if state is not None and state not in ALERT_STATES:
            raise ValueError("Invalid alert state")
        query = sa.select(alerts).where(_tenant(alerts, org, workspace))
        if state:
            query = query.where(alerts.c.status == state)
        return self._many(query.order_by(alerts.c.created_at.desc()).limit(200))

    def update_alert(self, alert_id: str, org: str, workspace: str, state: str) -> bool:
        if state not in ALERT_STATES:
            raise ValueError("Invalid alert state")
        with write(self.engine) as db:
            return bool(
                db.execute(
                    alerts.update()
                    .where(_tenant(alerts, org, workspace), alerts.c.id == alert_id)
                    .values(status=state, updated_at=utcnow())
                ).rowcount
            )

    def summary(self, org: str, workspace: str) -> dict:
        monitors = self.list(org, workspace)
        alerts = self.alerts(org, workspace)
        heartbeat = self.latest_heartbeat()
        recent_worker = bool(heartbeat and (_dt(utcnow()) - _dt(heartbeat)).total_seconds() < 180)
        return {
            "monitor_count": len(monitors),
            "enabled_monitors": sum(m["enabled"] for m in monitors),
            "open_alerts": sum(a["status"] == "open" for a in alerts),
            "critical_alerts": sum(
                a["status"] == "open" and a["severity"] == "high" for a in alerts
            ),
            "worker_online": recent_worker,
            "worker_last_seen": heartbeat,
            "recent_alerts": alerts[:5],
            "auto_ai_enabled": bool(
                os.getenv("AEAI_MONITOR_AI_ESCALATION_ENABLED", "").lower() in {"true", "1", "yes"}
            ),
            "note": "A separate monitoring worker is required. AI escalation is opt-in and billed via Hugging Face.",  # noqa: E501
        }
