import Drawer from '../components/Drawer';
import { useMemo, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Database,
  LoaderCircle,
  PauseCircle,
  RefreshCw,
  RotateCcw,
  Search,
  ServerCog,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, Status, timeAgo } from '../components/Ui';
import type { OperationsJob } from '../types';

type QueueFilter = 'all' | 'waiting' | 'running' | 'attention' | 'completed';
const retryable = (job: OperationsJob) => job.status === 'dead_letter';
const isAttention = (status: string) => ['dead_letter', 'failed', 'waiting_for_approval'].includes(status);
const isWaiting = (status: string) => ['queued', 'pending', 'retrying'].includes(status);

function readable(iso: string | null | undefined) {
  if (!iso) return 'No check-in yet';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? 'Not available' : date.toLocaleString();
}

export default function Operations() {
  const qc = useQueryClient();
  const { data, error, isLoading, isError, isFetching, dataUpdatedAt } = useQuery({
    queryKey: ['operations'],
    queryFn: api.operations,
    refetchInterval: 5000,
  });
  const monitors = useQuery({
    queryKey: ['monitoring-summary'],
    queryFn: api.monitoringSummary,
    refetchInterval: 10000,
    retry: false,
  });

  const [filter, setFilter] = useState<QueueFilter>('all');
  const [search, setSearch] = useState('');
  const [recoveryModal, setRecoveryModal] = useState<{
    job: OperationsJob;
    mode: 'retry' | 'dismiss';
  } | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [failure, setFailure] = useState('');

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['operations'] });
    void qc.invalidateQueries({ queryKey: ['runs'] });
    void qc.invalidateQueries({ queryKey: ['monitoring-summary'] });
  };

  async function submitRecovery(e: FormEvent) {
    e.preventDefault();
    if (!recoveryModal || !reason.trim()) return;
    setBusy(true);
    setFailure('');
    setNotice('');
    try {
      const rationale = reason.trim() || window.prompt('Why should this failed job be retried?')?.trim() || '';
      if (!rationale) return;
      if (recoveryModal.mode === 'retry') {
        await api.retryDeadLetter(recoveryModal.job.run_id, recoveryModal.job.id, rationale);
        setNotice('Dead-letter job returned to the queue with an audited rationale.');
      } else {
        await api.dismissDeadLetter(recoveryModal.job.run_id, recoveryModal.job.id, rationale);
        setNotice('Dead-letter job marked as dismissed.');
      }
      setRecoveryModal(null);
      setReason('');
      refresh();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const worker = data?.workflow_worker;
  const queue = data?.queue;
  const monitorOnline = monitors.isError ? undefined : monitors.data?.worker_online;
  const monitorUnknown = monitors.isError || !monitors.data;
  const workflowOnline = !isError && Boolean(worker?.online);
  const attentionCount =
    (queue?.failed ?? 0) + (queue?.dead_letter ?? 0) + (queue?.waiting_for_approval ?? 0);
  const waitingCount = queue?.queued ?? 0;
  const completedCount = queue?.completed ?? 0;
  const runningCount = queue?.running ?? 0;
  const totalCount = waitingCount + runningCount + completedCount + attentionCount;

  const jobs = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data?.jobs ?? []).filter((job) => {
      const match =
        filter === 'all' ||
        (filter === 'waiting' && isWaiting(job.status)) ||
        (filter === 'running' && job.status === 'running') ||
        (filter === 'attention' && isAttention(job.status)) ||
        (filter === 'completed' && job.status === 'completed');
      return match && (!q || `${job.task} ${job.id} ${job.run_id} ${job.status}`.toLowerCase().includes(q));
    });
  }, [data?.jobs, filter, search]);

  const filters: { key: QueueFilter; label: string; count: number }[] = [
    { key: 'all', label: 'All jobs', count: data?.jobs.length ?? 0 },
    { key: 'waiting', label: 'Waiting', count: (data?.jobs ?? []).filter((j) => isWaiting(j.status)).length },
    { key: 'running', label: 'Running', count: (data?.jobs ?? []).filter((j) => j.status === 'running').length },
    {
      key: 'attention',
      label: 'Needs attention',
      count: (data?.jobs ?? []).filter((j) => isAttention(j.status)).length,
    },
    {
      key: 'completed',
      label: 'Completed',
      count: (data?.jobs ?? []).filter((j) => j.status === 'completed').length,
    },
  ];

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <ServerCog size={13} /> RUNTIME &amp; QUEUE CONTROL PLANE
          </span>
          <h1>Runtime &amp; queues</h1>
          <p className="sota-head-sub">
            Inspect live worker heartbeats, storage persistence, and workflow queue health—with audited
            dead-letter recovery.
          </p>
        </div>
        <div className="sota-head-actions">
          <span className="sota-chip">
            <span className={`live-dot ${workflowOnline ? '' : 'live-muted'}`} style={{ width: 7, height: 7 }} />
            {dataUpdatedAt
              ? `Synced ${new Date(dataUpdatedAt).toLocaleTimeString([], {
                  hour: '2-digit',
                  minute: '2-digit',
                  second: '2-digit',
                })}`
              : 'Connecting…'}
          </span>
          <Link className="btn btn-secondary" to="/monitoring">
            Scheduled Watchtower <ArrowUpRight size={14} />
          </Link>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={refresh}
            disabled={isFetching}
          >
            <RefreshCw size={14} className={isFetching ? 'spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      {isLoading && <Loading label="Checking backend worker heartbeats…" />}
      {isError && <ErrorBox error={error} />}
      {failure && <ErrorBox error={failure} />}
      {notice && (
        <div className="sota-callout" role="status">
          <CheckCircle2 size={16} />
          <span>{notice}</span>
        </div>
      )}

      {data && (
        <>
          {/* 4-Card Workload Strip */}
          <section className="sota-kpi-grid" aria-label="Operations statistics">
            <article className="sota-kpi">
              <span className="sota-kpi-icon blue">
                <Clock3 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Waiting in queue</span>
                <strong className="sota-kpi-value">{waitingCount}</strong>
                <span className="sota-kpi-meta">
                  {waitingCount ? 'Ready for worker pickup' : 'Queue clear'}
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon iris">
                <Activity size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Currently running</span>
                <strong className="sota-kpi-value">{runningCount}</strong>
                <span className="sota-kpi-meta">
                  {runningCount ? 'Active execution' : 'Workers idle'}
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon">
                <CheckCircle2 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Completed jobs</span>
                <strong className="sota-kpi-value">{completedCount}</strong>
                <span className="sota-kpi-meta">{totalCount} total tracked jobs</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon amber">
                <AlertCircle size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Needs attention</span>
                <strong className="sota-kpi-value">{attentionCount}</strong>
                <span className="sota-kpi-meta">
                  {queue?.dead_letter ? `${queue.dead_letter} dead-lettered` : 'No dead-letter jobs'}
                </span>
              </div>
            </article>
          </section>

          {!workflowOnline && waitingCount > 0 && (
            <div className="sota-callout warn" role="status">
              <AlertTriangle size={18} />
              <span>
                <strong>Workflow worker offline:</strong> Investigations are queued, but no worker
                heartbeat was detected recently. Start the supervised local stack (<code className="sota-mono">make dev</code>) or check your worker deployment.
              </span>
            </div>
          )}

          {/* Service Topology & Workload Split */}
          <div className="sota-grid-2">
            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>Service heartbeat matrix</h2>
                  <p>Live backend health and storage durability</p>
                </div>
                <span className="sota-chip mint">Live</span>
              </div>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div
                  style={{
                    padding: '11px 14px',
                    borderRadius: 11,
                    background: 'var(--surface-soft)',
                    border: '1px solid var(--border-soft)',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 10,
                  }}
                >
                  <div>
                    <strong style={{ display: 'block', fontSize: 13.5 }}>Workflow execution worker pool</strong>
                    <small style={{ color: 'var(--text-muted)' }}>
                      Mode: {worker?.mode || data.execution_mode} · {worker?.concurrency ?? 1} concurrent slots ({worker?.active_jobs ?? (worker?.active ? 1 : 0)} active) · Last check-in {timeAgo(worker?.last_seen)}
                    </small>
                  </div>
                  <Status status={workflowOnline ? 'ok' : 'failed'} />
                </div>

                <div
                  style={{
                    padding: '11px 14px',
                    borderRadius: 11,
                    background: 'var(--surface-soft)',
                    border: '1px solid var(--border-soft)',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 10,
                  }}
                >
                  <div>
                    <strong style={{ display: 'block', fontSize: 13.5 }}>Scheduled monitoring worker</strong>
                    <small style={{ color: 'var(--text-muted)' }}>
                      {monitors.data?.enabled_monitors ?? 0} active schedules · Last check-in{' '}
                      {timeAgo(monitors.data?.worker_last_seen)}
                    </small>
                  </div>
                  <Status status={monitorUnknown ? 'pending' : monitorOnline ? 'ok' : 'failed'} />
                </div>

                <div
                  style={{
                    padding: '11px 14px',
                    borderRadius: 11,
                    background: 'var(--surface-soft)',
                    border: '1px solid var(--border-soft)',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 10,
                  }}
                >
                  <div>
                    <strong style={{ display: 'block', fontSize: 13.5 }}>Run repository &amp; queue</strong>
                    <small style={{ color: 'var(--text-muted)' }}>
                      Storage: {data.repository} · Execution: {data.execution_mode}
                    </small>
                  </div>
                  <Status status={data.repository === 'persistent' ? 'ok' : 'pending'} />
                </div>
              </div>
            </section>

            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>Workload &amp; deployment guidance</h2>
                  <p>Proportional job state breakdown across active workspace runs</p>
                </div>
              </div>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div
                  style={{
                    height: 12,
                    borderRadius: 999,
                    background: 'var(--surface-2)',
                    overflow: 'hidden',
                    display: 'flex',
                  }}
                >
                  {totalCount > 0 && (
                    <>
                      <div
                        style={{
                          width: `${(100 * completedCount) / totalCount}%`,
                          background: 'var(--accent)',
                        }}
                      />
                      <div
                        style={{
                          width: `${(100 * runningCount) / totalCount}%`,
                          background: 'var(--iris)',
                        }}
                      />
                      <div
                        style={{
                          width: `${(100 * waitingCount) / totalCount}%`,
                          background: 'var(--blue)',
                        }}
                      />
                      <div
                        style={{
                          width: `${(100 * attentionCount) / totalCount}%`,
                          background: 'var(--amber)',
                        }}
                      />
                    </>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 12.5 }}>
                  <span className="sota-chip mint">Completed: {completedCount}</span>
                  <span className="sota-chip iris">Running: {runningCount}</span>
                  <span className="sota-chip blue">Queued: {waitingCount}</span>
                  <span className="sota-chip amber">Attention: {attentionCount}</span>
                </div>
                <details style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
                  <summary style={{ cursor: 'pointer', fontWeight: 560, color: 'var(--text-soft)' }}>
                    <PauseCircle size={14} style={{ verticalAlign: 'middle', marginRight: 5 }} />
                    Technical check-in timestamps &amp; governance notes{' '}
                    <ChevronDown size={13} style={{ verticalAlign: 'middle' }} />
                  </summary>
                  <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Workflow heartbeat: {readable(worker?.last_seen)}</span>
                    <span>Monitoring heartbeat: {readable(monitors.data?.worker_last_seen)}</span>
                    <span>{data.guidance}</span>
                  </div>
                </details>
              </div>
            </section>
          </div>

          {/* Workflow Job Queue Table */}
          <section className="sota-card">
            <div className="sota-card-head">
              <div>
                <h2>Workflow job queue</h2>
                <p>Up to 50 recent background jobs · Dead-letter recovery requires an audited rationale</p>
              </div>
              <Link to="/workflows" className="text-action">
                All investigations <ArrowUpRight size={14} />
              </Link>
            </div>
            <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div className="sota-toolbar">
                <div className="sota-pills" role="group" aria-label="Filter workflow jobs">
                  {filters.map((f) => (
                    <button
                      key={f.key}
                      type="button"
                      aria-pressed={filter === f.key}
                      className={`sota-pill ${filter === f.key ? 'is-active' : ''}`}
                      onClick={() => setFilter(f.key)}
                    >
                      {f.label} <span className="sota-mono">{f.count}</span>
                    </button>
                  ))}
                </div>
                <label className="sota-search" style={{ minHeight: 35, flex: '1 1 200px' }}>
                  <Search size={15} />
                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search jobs by objective or ID…"
                    aria-label="Search workflow jobs"
                  />
                </label>
              </div>

              {jobs.length ? (
                <div className="sota-table-wrap">
                  <table className="sota-table">
                    <thead>
                      <tr>
                        <th>Investigation</th>
                        <th>Status</th>
                        <th>Attempts</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jobs.map(job => (
                        <tr key={job.id}>
                          <td>
                            <Link
                              to={`/workflows/${encodeURIComponent(job.run_id)}`}
                              style={{ fontWeight: 600, color: 'var(--text)', textDecoration: 'none' }}
                            >
                              {job.task.split('\n')[0]}
                            </Link>
                            <small style={{ display: 'block', color: 'var(--text-muted)', marginTop: 2 }}>
                              {readable(job.created_at)}
                              {job.error_summary ? ` · ${job.error_summary}` : ''}
                            </small>
                          </td>
                          <td>
                            <Status status={job.status} />
                          </td>
                          <td className="sota-mono">
                            {job.attempt_count} / {job.max_attempts}
                          </td>
                          <td>
                            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                              <Link
                                className="btn btn-secondary"
                                style={{ padding: '5px 10px', fontSize: 12 }}
                                to={`/workflows/${encodeURIComponent(job.run_id)}`}
                              >
                                Inspect <ArrowUpRight size={13} />
                              </Link>
                              {retryable(job) && (
                                <>
                                  <button
                                    type="button"
                                    className="btn btn-primary"
                                    style={{ padding: '5px 10px', fontSize: 12 }}
                                    onClick={() => {
                                      setReason('');
                                      setRecoveryModal({ job, mode: 'retry' });
                                    }}
                                  >
                                    <RotateCcw size={13} /> Retry
                                  </button>
                                  <button
                                    type="button"
                                    className="btn btn-secondary"
                                    style={{ padding: '5px 10px', fontSize: 12 }}
                                    onClick={() => {
                                      setReason('');
                                      setRecoveryModal({ job, mode: 'dismiss' });
                                    }}
                                  >
                                    <Trash2 size={13} /> Dismiss
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty
                  title={search || filter !== 'all' ? 'No matching jobs' : 'Workflow queue is clear'}
                  description={
                    search || filter !== 'all'
                      ? 'Adjust your search term or status filter.'
                      : 'Queued and completed background jobs appear here automatically.'
                  }
                />
              )}
            </div>
          </section>
        </>
      )}

      {/* Audited Dead-Letter Recovery Drawer (Replaces window.prompt!) */}
      {recoveryModal && (
        <Drawer
          title={
            recoveryModal.mode === 'retry'
              ? 'Audited dead-letter job retry'
              : 'Dismiss dead-letter job'
          }
          subtitle={`Job ${recoveryModal.job.id} · Attempts ${recoveryModal.job.attempt_count}/${recoveryModal.job.max_attempts}`}
          onClose={() => setRecoveryModal(null)}
        >
          <form onSubmit={submitRecovery} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="sota-callout warn">
              <AlertTriangle size={17} />
              <div>
                <strong style={{ display: 'block', color: 'var(--text)' }}>
                  {recoveryModal.job.task.split('\n')[0]}
                </strong>
                <span>
                  {recoveryModal.job.error_summary ||
                    'Exhausted maximum automatic attempts. Review root cause before requeueing.'}
                </span>
              </div>
            </div>

            <label className="sota-field">
              <span>Audited operator rationale (Required)</span>
              <textarea
                required
                minLength={3}
                rows={3}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder={
                  recoveryModal.mode === 'retry'
                    ? 'e.g. Restored warehouse connectivity; safe to requeue.'
                    : 'e.g. Superseded by corrected CSV upload.'
                }
              />
              <small>
                Recorded in the run&apos;s immutable audit log. Retrying may consume Hugging Face budget if
                AI briefing is enabled.
              </small>
            </label>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setRecoveryModal(null)}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy || !reason.trim()}>
                {busy && <LoaderCircle size={14} className="spin" />}
                {recoveryModal.mode === 'retry' ? 'Confirm & requeue job' : 'Confirm dismissal'}
              </button>
            </div>
          </form>
        </Drawer>
      )}

      <div className="sota-callout" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap' }}>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <ShieldCheck size={17} />
          <Database size={14} />
          Arbitrary shell commands and raw database credentials are intentionally excluded from the
          browser control plane.
        </span>
        <span style={{ display: 'inline-flex', gap: 12 }}>
          <Link to="/data" className="text-action">Data &amp; Connectors</Link>
          <Link to="/usage" className="text-action">AI FinOps</Link>
        </span>
      </div>
    </div>
  );
}
