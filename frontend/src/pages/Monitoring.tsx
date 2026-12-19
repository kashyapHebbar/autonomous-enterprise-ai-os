import Drawer from '../components/Drawer';
import { useSession } from '../components/SessionGate';
import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  ArrowUpRight,
  BellRing,
  CheckCircle2,
  Clock3,
  Database,
  Eye,
  Pause,
  Play,
  Plus,
  RadioTower,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, Status, nice, timeAgo } from '../components/Ui';
import type { Monitor } from '../types';

const blank = {
  name: '',
  task: 'Monitor procurement activity and investigate risks using validated calculations.',
  source_id: '',
  interval: 'daily',
  only_on_change: true,
  anomaly_limit: 1,
  spend_change_pct: 20,
  minimum_completeness: 0.95,
};

type WatchTab = 'alerts' | 'monitors';

export default function Monitoring() {
  const qc = useQueryClient();
  const summary = useQuery({
    queryKey: ['monitoring-summary'],
    queryFn: api.monitoringSummary,
    refetchInterval: 20000,
  });
  const monitorQuery = useQuery({
    queryKey: ['monitoring-monitors'],
    queryFn: api.monitors,
    refetchInterval: 20000,
  });
  const alertQuery = useQuery({
    queryKey: ['monitoring-alerts'],
    queryFn: api.monitorAlerts,
    refetchInterval: 20000,
  });
  const sources = useQuery({ queryKey: ['data-sources'], queryFn: api.dataSources });

  const [tab, setTab] = useState<WatchTab>('alerts');
  const [s3Path, setS3Path] = useState('');
  const [draft, setDraft] = useState({ ...blank, ai_escalation: false });
  const [showForm, setShowForm] = useState(false);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [historyMonitor, setHistoryMonitor] = useState<Monitor | null>(null);
  const [filter, setFilter] = useState<'open' | 'acknowledged' | 'resolved' | 'all'>('open');

  const history = useQuery({
    queryKey: ['monitoring-history', historyMonitor?.id],
    queryFn: () => api.monitorHistory(historyMonitor!.id),
    enabled: Boolean(historyMonitor),
    refetchInterval: 20000,
  });

  const { user, accounts } = useSession();
  const allowS3 = !accounts || user.permissions.includes('administer');
  const localSources = (sources.data ?? []).filter(
    (s) => ['local_file', 'cloud'].includes(s.source_type) && /\.(csv|tsv)$/i.test(s.dataset_uri),
  );
  const visibleAlerts = useMemo(
    () => (alertQuery.data ?? []).filter((a) => filter === 'all' || a.status === filter),
    [alertQuery.data, filter],
  );

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['monitoring-summary'] });
    void qc.invalidateQueries({ queryKey: ['monitoring-monitors'] });
    void qc.invalidateQueries({ queryKey: ['monitoring-alerts'] });
    void qc.invalidateQueries({ queryKey: ['monitoring-history'] });
  };

  async function mutate(id: string, operation: () => Promise<unknown>) {
    setBusy(id);
    setError('');
    setNotice('');
    try {
      await operation();
      setNotice(
        id === 'create'
          ? 'Monitor created paused. Enable it under Scheduled Monitors when ready.'
          : 'Watchtower updated.',
      );
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy('');
    }
  }

  async function create() {
    await mutate('create', async () => {
      await api.createMonitor({
        ...draft,
        name: draft.name.trim(),
        task: draft.task.trim(),
        source_id: s3Path.trim() || draft.source_id,
        ai_escalation: Boolean(summary.data?.auto_ai_enabled && draft.ai_escalation),
      });
      setShowForm(false);
      setDraft({ ...blank, ai_escalation: false });
      setS3Path('');
      setTab('monitors');
    });
  }

  const stat = summary.isError ? undefined : summary.data;
  const validSource = Boolean(draft.source_id) || /^s3:\/\/[^/\s]+\/.+\.(csv|tsv)$/i.test(s3Path.trim());

  return (
    <div className="page sota-page monitor-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <RadioTower size={13} /> AUTONOMOUS INTELLIGENCE WATCHTOWER
          </span>
          <h1>Scheduled Watchtower</h1>
          <p className="sota-head-sub">
            Triage threshold-triggered alerts and manage change-aware dataset schedules. New schedules
            start paused until explicitly enabled.
          </p>
        </div>
        <div className="sota-head-actions">
          <Link to="/operations" className="btn btn-secondary">
            Worker health <ArrowUpRight size={14} />
          </Link>
          <button type="button" className="btn btn-secondary" onClick={refresh}>
            <RefreshCw size={14} /> Refresh
          </button>
          <button type="button" className="btn btn-primary" onClick={() => setShowForm(true)}>
            <Plus size={16} /> New monitor
          </button>
        </div>
      </header>

      {/* 4-Card Watchtower Pulse */}
      <section className="sota-kpi-grid" aria-label="Monitoring summary">
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <BellRing size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Open alerts</span>
            <strong className="sota-kpi-value">{stat?.open_alerts ?? '—'}</strong>
            <span className="sota-kpi-meta">{stat?.critical_alerts ?? 0} high priority</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <Activity size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Scheduled monitors</span>
            <strong className="sota-kpi-value">{stat?.monitor_count ?? '—'}</strong>
            <span className="sota-kpi-meta">{stat?.enabled_monitors ?? 0} actively enabled</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <Clock3 size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Monitoring worker</span>
            <strong className="sota-kpi-value" style={{ fontSize: 20 }}>
              {summary.isError ? 'Unknown' : !stat ? 'Checking' : stat.worker_online ? 'Online' : 'Offline'}
            </strong>
            <span className="sota-kpi-meta">
              {stat?.worker_last_seen
                ? `Heartbeat ${timeAgo(stat.worker_last_seen)}`
                : 'Managed background scheduler'}
            </span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <ShieldCheck size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">AI alert escalation</span>
            <strong className="sota-kpi-value" style={{ fontSize: 20 }}>
              {!stat ? 'Unknown' : stat.auto_ai_enabled ? 'Available' : 'Disabled'}
            </strong>
            <span className="sota-kpi-meta">
              {stat?.auto_ai_enabled ? 'Opt-in per monitor' : 'Zero-LLM deterministic mode'}
            </span>
          </div>
        </article>
      </section>

      {summary.isError && <ErrorBox error={summary.error} />}
      {error && <ErrorBox error={error} />}
      {notice && (
        <div className="sota-callout" role="status">
          <CheckCircle2 size={16} />
          <span>{notice}</span>
        </div>
      )}

      {/* Alerts-First Tabs */}
      <nav className="sota-tabs" role="tablist" aria-label="Watchtower views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'alerts'}
          className={`sota-tab ${tab === 'alerts' ? 'is-active' : ''}`}
          onClick={() => setTab('alerts')}
        >
          Alert Inbox
          <span className="sota-tab-count">{(alertQuery.data ?? []).length}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'monitors'}
          className={`sota-tab ${tab === 'monitors' ? 'is-active' : ''}`}
          onClick={() => setTab('monitors')}
        >
          Scheduled Monitors
          <span className="sota-tab-count">{(monitorQuery.data ?? []).length}</span>
        </button>
      </nav>

      {/* Tab 1: Alert Inbox */}
      {tab === 'alerts' && (
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Evidence-backed alert inbox</h2>
              <p>Threshold breaches detected by scheduled deterministic runs</p>
            </div>
            <div className="sota-pills" role="group" aria-label="Filter alerts">
              {(['open', 'acknowledged', 'resolved', 'all'] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  aria-pressed={filter === st}
                  className={`sota-pill ${filter === st ? 'is-active' : ''}`}
                  onClick={() => setFilter(st)}
                >
                  {st === 'all' ? 'All alerts' : nice(st)}
                </button>
              ))}
            </div>
          </div>
          <div className="sota-card-body">
            {alertQuery.isError ? (
              <ErrorBox error={alertQuery.error} />
            ) : alertQuery.isLoading ? (
              <Loading label="Loading alerts…" />
            ) : !visibleAlerts.length ? (
              <Empty
                title="No matching alerts"
                description="Alerts appear here whenever an enabled scheduled monitor crosses an anomaly, spend delta, or completeness threshold."
              />
            ) : (
              <div className="sota-list">
                {visibleAlerts.map((a) => (
                  <article
                    key={a.id}
                    className="sota-list-item"
                    style={{ cursor: 'default', gap: 10 }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        justifyContent: 'space-between',
                        gap: 10,
                        flexWrap: 'wrap',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <Status status={a.severity} />
                        <Status status={a.status} />
                        <strong style={{ fontSize: 14.5 }}>{a.title}</strong>
                      </div>
                      <small style={{ color: 'var(--text-muted)' }}>{timeAgo(a.created_at)}</small>
                    </div>
                    <p style={{ margin: 0, fontSize: 13.5, color: 'var(--text-soft)', lineHeight: 1.5 }}>
                      {a.description}
                    </p>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                        flexWrap: 'wrap',
                      }}
                    >
                      <span className="sota-chip sota-mono">Rule: {a.rule}</span>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        {a.run_id && (
                          <Link
                            className="btn btn-secondary"
                            style={{ padding: '5px 11px', fontSize: 12.5 }}
                            to={`/workflows/${encodeURIComponent(a.run_id)}`}
                          >
                            View investigation <ArrowUpRight size={13} />
                          </Link>
                        )}
                        {a.status === 'open' && (
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '5px 11px', fontSize: 12.5 }}
                            disabled={busy === a.id}
                            onClick={() =>
                              void mutate(a.id, () => api.updateMonitorAlert(a.id, 'acknowledged'))
                            }
                          >
                            Acknowledge
                          </button>
                        )}
                        {a.status !== 'resolved' && (
                          <button
                            type="button"
                            className="btn btn-primary"
                            style={{ padding: '5px 11px', fontSize: 12.5 }}
                            disabled={busy === a.id}
                            onClick={() =>
                              void mutate(a.id, () => api.updateMonitorAlert(a.id, 'resolved'))
                            }
                          >
                            Resolve
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {/* Tab 2: Scheduled Monitors */}
      {tab === 'monitors' && (
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Scheduled dataset monitors</h2>
              <p>Enable a paused schedule when ready, or queue an immediate background check</p>
            </div>
            <button type="button" className="btn btn-primary" onClick={() => setShowForm(true)}>
              <Plus size={15} /> New monitor
            </button>
          </div>
          <div className="sota-card-body">
            {monitorQuery.isError ? (
              <ErrorBox error={monitorQuery.error} />
            ) : monitorQuery.isLoading ? (
              <Loading label="Loading scheduled monitors…" />
            ) : !(monitorQuery.data ?? []).length ? (
              <Empty
                title="No scheduled monitors yet"
                description="Choose a registered CSV source and configure automated anomaly, spend, and completeness thresholds."
                action={
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => setShowForm(true)}
                  >
                    <Plus size={15} /> Create first monitor
                  </button>
                }
              />
            ) : (
              <div className="sota-grid-2">
                {(monitorQuery.data ?? []).map((m) => (
                  <article
                    key={m.id}
                    style={{
                      padding: 16,
                      borderRadius: 14,
                      background: 'var(--surface-soft)',
                      border: '1px solid var(--border-soft)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10 }}>
                      <strong style={{ fontSize: 15 }}>{m.name}</strong>
                      <Status status={m.enabled ? 'ok' : 'pending'} />
                    </div>
                    <p style={{ margin: 0, fontSize: 13, color: 'var(--text-soft)', lineHeight: 1.45 }}>
                      {m.task}
                    </p>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <span className="sota-chip">Every {m.interval.replace('ly', '')}</span>
                      <span className="sota-chip sota-mono">Source: {m.source_id}</span>
                      {m.only_on_change && <span className="sota-chip mint">SHA-256 skip unchanged</span>}
                    </div>
                    <small style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                      Next check: {m.enabled ? new Date(m.next_due_at).toLocaleString() : 'Paused'}
                    </small>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 'auto' }}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: '5px 11px', fontSize: 12.5 }}
                        disabled={busy === m.id}
                        onClick={() => void mutate(m.id, () => api.enableMonitor(m.id, !m.enabled))}
                      >
                        {m.enabled ? <Pause size={13} /> : <Play size={13} />}{' '}
                        {m.enabled ? 'Pause' : 'Enable'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-primary"
                        style={{ padding: '5px 11px', fontSize: 12.5 }}
                        disabled={!m.enabled || busy === m.id}
                        onClick={() => void mutate(m.id, () => api.runMonitor(m.id))}
                      >
                        <Play size={13} /> Run check
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: '5px 11px', fontSize: 12.5 }}
                        onClick={() => setHistoryMonitor(m)}
                      >
                        <Eye size={13} /> History
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {/* Slide-Over Drawer 1: New Monitor Builder (Preserves exact Playwright labels & placeholders) */}
      {showForm && (
        <Drawer
          wide
          title="Create a scheduled monitor"
          subtitle="Select a registered dataset or allowlisted S3 path and define alert thresholds."
          onClose={() => setShowForm(false)}
        >
          <form
            className="sota-form-grid"
            onSubmit={(event) => {
              event.preventDefault();
              if (busy !== 'create' && validSource) void create();
            }}
          >
            {sources.isError && (
              <div className="sota-field-wide">
                <ErrorBox error={sources.error} />
              </div>
            )}
            <label className="sota-field">
              <span>Monitor name</span>
              <input
                value={draft.name}
                maxLength={100}
                placeholder="Weekly procurement review"
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </label>
            <label className="sota-field">
              <span>Registered data source</span>
              <select
                value={draft.source_id}
                onChange={(e) => {
                  setS3Path('');
                  setDraft({ ...draft, source_id: e.target.value });
                }}
              >
                <option value="">Choose a local or cloud dataset</option>
                {localSources.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            {!sources.isError && !sources.isLoading && !localSources.length && (
              <small className="sota-field-wide" style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                No registered CSV source found.{' '}
                <Link to="/data">Register one in Data &amp; Connectors</Link>.
              </small>
            )}
            {allowS3 && (
              <label className="sota-field sota-field-wide">
                <span>Or enter an allowlisted S3 CSV/TSV path</span>
                <input
                  value={s3Path}
                  maxLength={512}
                  placeholder="s3://approved-bucket/path/data.csv"
                  onChange={(e) => {
                    setS3Path(e.target.value);
                    setDraft({ ...draft, source_id: '' });
                  }}
                />
                {s3Path && !validSource && <small>Enter an S3 URI ending in .csv or .tsv</small>}
              </label>
            )}
            <label className="sota-field sota-field-wide">
              <span>Business objective</span>
              <textarea
                rows={3}
                value={draft.task}
                maxLength={1500}
                onChange={(e) => setDraft({ ...draft, task: e.target.value })}
              />
            </label>
            <label className="sota-field">
              <span>Frequency</span>
              <select
                value={draft.interval}
                onChange={(e) => setDraft({ ...draft, interval: e.target.value })}
              >
                <option value="hourly">Every hour</option>
                <option value="daily">Every day</option>
                <option value="weekly">Every week</option>
              </select>
            </label>
            <label className="sota-field">
              <span>Alert when anomaly count reaches</span>
              <input
                required
                type="number"
                min={1}
                max={100000}
                value={draft.anomaly_limit}
                onChange={(e) => setDraft({ ...draft, anomaly_limit: Number(e.target.value) })}
              />
            </label>
            <label className="sota-field">
              <span>Alert on spending change (%)</span>
              <input
                required
                type="number"
                min={1}
                max={500}
                step="any"
                value={draft.spend_change_pct}
                onChange={(e) => setDraft({ ...draft, spend_change_pct: Number(e.target.value) })}
              />
            </label>
            <label className="sota-field">
              <span>Minimum data completeness (0–1)</span>
              <input
                required
                type="number"
                min={0}
                max={1}
                step="any"
                value={draft.minimum_completeness}
                onChange={(e) => setDraft({ ...draft, minimum_completeness: Number(e.target.value) })}
              />
            </label>
            <label
              className="sota-field-wide"
              style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13 }}
            >
              <input
                type="checkbox"
                checked={draft.only_on_change}
                onChange={(e) => setDraft({ ...draft, only_on_change: e.target.checked })}
              />
              <span>Skip unchanged files</span>
            </label>
            <label
              className="sota-field-wide"
              style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13 }}
            >
              <input
                type="checkbox"
                checked={Boolean(stat?.auto_ai_enabled && draft.ai_escalation)}
                onChange={(e) => setDraft({ ...draft, ai_escalation: e.target.checked })}
                disabled={!stat?.auto_ai_enabled}
              />
              <span>Optional AI alert explanation (billed; only after a threshold is crossed)</span>
            </label>
            <div className="sota-field-wide" style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button className="btn btn-secondary" type="button" onClick={() => setShowForm(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                type="submit"
                disabled={
                  busy === 'create' ||
                  draft.name.trim().length < 3 ||
                  draft.task.trim().length < 10 ||
                  !validSource
                }
              >
                Save monitor (paused)
              </button>
            </div>
          </form>
        </Drawer>
      )}

      {/* Slide-Over Drawer 2: Execution History */}
      {historyMonitor && (
        <Drawer
          title={`History · ${historyMonitor.name}`}
          subtitle={`Source: ${historyMonitor.source_id} · Cadence: ${historyMonitor.interval}`}
          onClose={() => setHistoryMonitor(null)}
        >
          {history.isError ? (
            <ErrorBox error={history.error} />
          ) : history.isLoading ? (
            <Loading label="Loading monitor check history…" />
          ) : (history.data ?? []).length ? (
            <div className="sota-list">
              {(history.data ?? []).map((item) => (
                <div key={item.id} className="sota-list-item" style={{ cursor: 'default' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
                      {new Date(item.started_at).toLocaleString()}
                    </span>
                    <Status status={item.status} />
                  </div>
                  {item.ai_review?.status === 'created' && (
                    <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                      <Sparkles size={15} />
                      <div>
                        <strong style={{ display: 'block', color: 'var(--text)' }}>
                          AI escalation review
                        </strong>
                        <p style={{ margin: '3px 0' }}>{item.ai_review.interpretation}</p>
                        {item.ai_review.recommended_next_step && (
                          <small>{item.ai_review.recommended_next_step}</small>
                        )}
                      </div>
                    </div>
                  )}
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <small style={{ color: 'var(--text-muted)' }}>
                      {item.error || (item.run_id ? 'Completed scheduled check' : 'Skipped (file unchanged)')}
                    </small>
                    {item.run_id && (
                      <Link
                        className="text-action"
                        to={`/workflows/${encodeURIComponent(item.run_id)}`}
                        onClick={() => setHistoryMonitor(null)}
                      >
                        Open run <ArrowUpRight size={13} />
                      </Link>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <Empty
              title="No checks recorded yet"
              description="Enable this monitor or click Run check to queue its first scheduled inspection."
            />
          )}
        </Drawer>
      )}

      <div className="sota-callout">
        <Database size={17} />
        <span>
          <strong>Deterministic watchtower:</strong> Scheduled checks run Python analytics on local CSVs
          and approved cloud datasets with zero Hugging Face calls unless optional AI escalation is
          enabled and a threshold is crossed.
        </span>
      </div>
    </div>
  );
}
