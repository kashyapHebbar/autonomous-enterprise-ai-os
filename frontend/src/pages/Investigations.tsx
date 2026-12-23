import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  CircleAlert,
  Clock3,
  DollarSign,
  Filter,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  UserRound,
} from 'lucide-react';
import { api } from '../api';
import Dropdown from '../components/Dropdown';
import { useSession } from '../components/SessionGate';
import { Empty, ErrorBox, Loading, Status, formatNumber, nice, timeAgo } from '../components/Ui';
import type { Investigation } from '../types';

const STATUS_OPTIONS = ['all', 'new', 'investigating', 'confirmed', 'dismissed', 'resolved'] as const;
const DISPOSITION_STATUSES = ['new', 'investigating', 'confirmed', 'dismissed', 'resolved'] as const;
const SEVERITY_OPTIONS = ['all', 'critical', 'high', 'medium', 'low'] as const;

function formatExposure(byCurrency?: Record<string, number>, fallback?: number | null): string {
  const entries = Object.entries(byCurrency ?? {}).filter(([, amt]) => typeof amt === 'number' && amt > 0);
  if (!entries.length) return typeof fallback === 'number' ? formatNumber(fallback, 2) : '—';
  return entries
    .slice(0, 2)
    .map(([cur, amt]) => {
      if (/^[A-Z]{3}$/.test(cur)) {
        try {
          return amt.toLocaleString(cur === 'INR' ? 'en-IN' : 'en-US', {
            style: 'currency',
            currency: cur,
            maximumFractionDigits: 0,
          });
        } catch {
          return `${formatNumber(amt, 0)} ${cur}`;
        }
      }
      return `${formatNumber(amt, 0)} ${cur}`;
    })
    .join(' · ');
}

function formatMoney(amount: number, currency: string): string {
  if (/^[A-Z]{3}$/.test(currency)) {
    try {
      return amount.toLocaleString(currency === 'INR' ? 'en-IN' : 'en-US', {
        style: 'currency',
        currency,
        maximumFractionDigits: 2,
      });
    } catch {
      /* fallback below */
    }
  }
  return `${formatNumber(amount, 2)} ${currency || ''}`.trim();
}

export default function Investigations() {
  const qc = useQueryClient();
  const { user } = useSession();
  const {
    data: cases = [],
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ['investigations'],
    queryFn: api.investigations,
    refetchInterval: 12000,
  });
  const { data: summary } = useQuery({
    queryKey: ['investigations-summary'],
    queryFn: api.investigationSummary,
    refetchInterval: 15000,
  });

  const [selectedId, setSelectedId] = useState('');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [severityFilter, setSeverityFilter] = useState<string>('all');
  const [assigneeFilter, setAssigneeFilter] = useState<'all' | 'unassigned' | 'mine'>('all');

  const [newStatus, setNewStatus] = useState('investigating');
  const [assignee, setAssignee] = useState('');
  const [comment, setComment] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState('');
  const [err, setErr] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return cases.filter((c) => {
      if (statusFilter !== 'all' && c.status !== statusFilter) return false;
      if (severityFilter !== 'all' && c.severity.toLowerCase() !== severityFilter) return false;
      if (assigneeFilter === 'unassigned' && c.assignee) return false;
      if (assigneeFilter === 'mine' && c.assignee !== user.user_id) return false;
      if (!q) return true;
      return `${c.supplier} ${c.category} ${c.reason} ${c.anomaly_id} ${c.assignee ?? ''}`
        .toLowerCase()
        .includes(q);
    });
  }, [cases, statusFilter, severityFilter, assigneeFilter, query, user.user_id]);

  const selected: Investigation | undefined =
    filtered.find((c) => c.id === selectedId) ??
    cases.find((c) => c.id === selectedId) ??
    filtered[0];

  useEffect(() => {
    if (selected) {
      setNewStatus(selected.status);
      setAssignee(selected.assignee || '');
      setErr(null);
    }
  }, [selected?.id]);

  const requiresRationale =
    (newStatus === 'confirmed' || newStatus === 'dismissed') && !comment.trim();

  async function saveDecision() {
    if (!selected) return;
    if (requiresRationale) {
      setErr('Confirmed or dismissed dispositions require an audited rationale.');
      return;
    }
    setSaving(true);
    setErr(null);
    setSaveNotice('');
    try {
      await api.updateInvestigation(selected.run_id, selected.anomaly_id, {
        status: newStatus,
        comment: comment.trim() || undefined,
        disposition_reason:
          newStatus === 'confirmed' || newStatus === 'dismissed'
            ? comment.trim() || undefined
            : undefined,
        assignee: assignee.trim() || undefined,
      });
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['investigations'] }),
        qc.invalidateQueries({ queryKey: ['investigations-summary'] }),
      ]);
      setComment('');
      setSaveNotice('Disposition saved to immutable audit history.');
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  function selectCase(c: Investigation) {
    setSelectedId(c.id);
    setNewStatus(c.status);
    setAssignee(c.assignee || '');
    setComment('');
    setSaveNotice('');
    setErr(null);
  }

  const openQueueCount =
    summary != null ? summary.new + summary.investigating : undefined;
  const closedCount =
    summary != null ? summary.resolved + summary.dismissed : undefined;

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <ShieldAlert size={13} /> FINANCIAL RISK OPERATIONS
          </span>
          <h1>Risk case triage</h1>
          <p className="sota-head-sub">
            Inspect explainable anomaly score contributions, assign reviewers, and record audited human
            dispositions.
          </p>
        </div>
        <div className="sota-head-actions">
          <Link to="/payment-review" className="btn btn-secondary">
            Review payments <ArrowUpRight size={15} />
          </Link>
          <Link to="/workflows" className="btn btn-secondary">
            Source investigations <ArrowUpRight size={15} />
          </Link>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={isFetching}
            onClick={() => void refetch()}
          >
            <RefreshCw size={15} className={isFetching ? 'spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      {/* Currency-Aware Exposure Strip */}
      <section className="sota-kpi-grid" aria-label="Risk queue summary">
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <CircleAlert size={19} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Active triage queue</span>
            <strong className="sota-kpi-value">{openQueueCount ?? '—'}</strong>
            <span className="sota-kpi-meta">
              {summary ? `${summary.critical} critical · ${summary.high} high severity` : 'Awaiting summary'}
            </span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <DollarSign size={19} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Flagged transaction value</span>
            <strong className="sota-kpi-value">
              {summary ? formatExposure(summary.risk_exposure_by_currency, summary.risk_exposure) : '—'}
            </strong>
            <span className="sota-kpi-meta">Per investigation · Repeated uploads may overlap</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <ShieldAlert size={19} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Confirmed escalations</span>
            <strong className="sota-kpi-value">{summary?.confirmed ?? '—'}</strong>
            <span className="sota-kpi-meta">{summary ? `${summary.new} unreviewed new` : 'Human-verified'}</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <CheckCircle2 size={19} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Resolved &amp; dismissed</span>
            <strong className="sota-kpi-value">{closedCount ?? '—'}</strong>
            <span className="sota-kpi-meta">{summary ? `${summary.total} total cases tracked` : 'Audited'}</span>
          </div>
        </article>
      </section>

      {/* Filter & Triage Bar */}
      <section className="sota-card">
        <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="sota-pills" role="group" aria-label="Filter case status">
            {STATUS_OPTIONS.map((st) => {
              const count =
                st === 'all' ? cases.length : cases.filter((item) => item.status === st).length;
              return (
                <button
                  key={st}
                  type="button"
                  className={`sota-pill ${statusFilter === st ? 'is-active' : ''}`}
                  aria-pressed={statusFilter === st}
                  onClick={() => setStatusFilter(st)}
                >
                  {st === 'all' ? 'All cases' : nice(st)}
                  <span className="sota-mono" style={{ opacity: 0.8 }}>
                    {count}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="sota-toolbar">
            <label className="sota-search">
              <Search size={16} />
              <input
                aria-label="Search investigations"
                placeholder="Search supplier, category, anomaly ID or reason…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            <Dropdown
              icon={<Filter size={14} />}
              ariaLabel="Filter case severity"
              searchable={false}
              value={severityFilter}
              onChange={(val) => setSeverityFilter(val)}
              options={SEVERITY_OPTIONS.map((sev) => ({
                value: sev,
                label: sev === 'all' ? 'All severities' : `${nice(sev)} severity`,
                badgeTone:
                  sev === 'critical'
                    ? 'amber'
                    : sev === 'high'
                      ? 'amber'
                      : sev === 'medium'
                        ? 'blue'
                        : 'mint',
              }))}
            />
            <Dropdown
              icon={<UserRound size={14} />}
              ariaLabel="Filter case assignee"
              searchable={false}
              value={assigneeFilter}
              onChange={(val) => setAssigneeFilter(val as 'all' | 'unassigned' | 'mine')}
              options={[
                { value: 'all', label: 'All assignees', description: 'Show every triaged & open case' },
                { value: 'unassigned', label: 'Unassigned only', description: 'Cases awaiting owner' },
                {
                  value: 'mine',
                  label: `Assigned to me (${user.user_id})`,
                  description: 'Your personal triage queue',
                  badge: 'Mine',
                  badgeTone: 'mint',
                },
              ]}
            />
          </div>
        </div>
      </section>

      {/* Master-Detail Triage Workbench */}
      <div className="sota-split">
        <section className="sota-card" aria-label="Case queue">
          <div className="sota-card-head">
            <div>
              <h2>Priority case queue</h2>
              <p>Ranked by composite anomaly risk score and financial exposure</p>
            </div>
            <span className="sota-chip">{filtered.length} shown</span>
          </div>
          <div className="sota-card-body">
            {isLoading ? (
              <Loading label="Loading flagged anomaly cases…" />
            ) : isError ? (
              <ErrorBox error={error} />
            ) : filtered.length ? (
              <div className="sota-list">
                {filtered.map((c) => {
                  const active = selected?.id === c.id;
                  return (
                    <button
                      type="button"
                      key={c.id}
                      onClick={() => selectCase(c)}
                      className={`sota-list-item ${active ? 'is-selected' : ''}`}
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'flex-start',
                          justifyContent: 'space-between',
                          gap: 10,
                          width: '100%',
                        }}
                      >
                        <div style={{ minWidth: 0 }}>
                          <strong style={{ display: 'block', fontSize: 14 }}>{c.supplier}</strong>
                          <small style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                            {c.category}
                            {c.row_number ? ` · Row #${c.row_number}` : ''}
                          </small>
                        </div>
                        <span
                          className={`sota-chip sota-mono ${
                            c.risk_score >= 80 ? 'amber' : c.risk_score >= 60 ? 'iris' : 'blue'
                          }`}
                        >
                          {c.risk_score}/100
                        </span>
                      </div>
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          flexWrap: 'wrap',
                          width: '100%',
                        }}
                      >
                        <strong className="sota-mono">{formatMoney(c.amount, c.currency)}</strong>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                          <Status status={c.severity} />
                          <Status status={c.status} />
                          <small style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>
                            {c.assignee || 'Unassigned'}
                          </small>
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            ) : (
              <Empty
                title={cases.length ? 'No cases match current filters' : 'No anomaly cases detected yet'}
                description={
                  cases.length
                    ? 'Clear one or more status, severity, or search filters to view cases.'
                    : 'Completed procurement investigations automatically populate this triage queue when transactions exceed risk thresholds.'
                }
              />
            )}
          </div>
        </section>

        {/* Evidence & Audited Disposition Pane */}
        <section className="sota-card" aria-label="Case evidence and disposition">
          <div className="sota-card-head">
            <div>
              <h2>Evidence &amp; disposition</h2>
              <p>Deterministic signal weights, recommended action, and audit log</p>
            </div>
            {selected && (
              <Link
                className="btn btn-secondary"
                to={`/workflows/${encodeURIComponent(selected.run_id)}`}
              >
                Source run <ArrowUpRight size={14} />
              </Link>
            )}
          </div>
          <div className="sota-card-body">
            {selected ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    justifyContent: 'space-between',
                    gap: 12,
                    flexWrap: 'wrap',
                    paddingBottom: 14,
                    borderBottom: '1px solid var(--border-soft)',
                  }}
                >
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <h3 style={{ margin: 0, fontSize: 19 }}>{selected.supplier}</h3>
                      <Status status={selected.status} />
                      <Status status={selected.severity} />
                    </div>
                    <p style={{ margin: '5px 0 0', fontSize: 12.5, color: 'var(--text-muted)' }}>
                      {selected.category} · Case <span className="sota-mono">{selected.anomaly_id}</span>
                      {selected.row_number ? ` · CSV Row #${selected.row_number}` : ''} ·{' '}
                      {Math.round((selected.confidence || 0) * 100)}% field confidence
                    </p>
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <span style={{ fontSize: 11, color: 'var(--text-muted)', display: 'block' }}>
                      FLAGGED AMOUNT
                    </span>
                    <strong className="sota-mono" style={{ fontSize: 20 }}>
                      {formatMoney(selected.amount, selected.currency)}
                    </strong>
                  </div>
                </div>

                {/* Weighted Signal Contribution Bars */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span style={{ fontSize: 12, fontWeight: 620, color: 'var(--text-muted)' }}>
                      EXPLAINABLE RISK SCORE BREAKDOWN
                    </span>
                    <strong className="sota-mono" style={{ fontSize: 14 }}>
                      {selected.risk_score} / 100
                    </strong>
                  </div>
                  <div className="sota-meter-track" style={{ height: 9 }}>
                    <div
                      className={`sota-meter-fill ${selected.risk_score >= 80 ? 'amber' : ''}`}
                      style={{ width: `${Math.min(100, selected.risk_score)}%` }}
                    />
                  </div>
                  {selected.signals.length > 0 && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 9, marginTop: 4 }}>
                      {selected.signals.map((sig, idx) => {
                        const weight = typeof sig.weight === 'number' ? sig.weight : 25;
                        const label = String(sig.label || sig.name || nice(String(sig.code || `Signal ${idx + 1}`)));
                        return (
                          <div
                            key={`${sig.code ?? idx}`}
                            style={{
                              padding: '10px 12px',
                              borderRadius: 10,
                              background: 'var(--surface-soft)',
                              border: '1px solid var(--border-soft)',
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 6,
                            }}
                          >
                            <div
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                gap: 8,
                              }}
                            >
                              <strong style={{ fontSize: 13, display: 'flex', alignItems: 'center', gap: 6 }}>
                                <AlertTriangle size={14} style={{ color: 'var(--amber)' }} />
                                {label}
                              </strong>
                              {typeof sig.weight === 'number' && (
                                <span className="sota-chip sota-mono">Weight {weight}</span>
                              )}
                            </div>
                            <div className="sota-meter-track">
                              <div
                                className="sota-meter-fill blue"
                                style={{ width: `${Math.min(100, weight * 1.6)}%` }}
                              />
                            </div>
                            {typeof sig.evidence === 'string' && sig.evidence && (
                              <small style={{ fontSize: 12, color: 'var(--text-muted)' }}>{sig.evidence}</small>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Why Flagged & Recommended Action */}
                <div className="sota-grid-2">
                  <div className="sota-callout">
                    <CircleAlert size={17} />
                    <div>
                      <strong style={{ display: 'block', color: 'var(--text)', marginBottom: 3 }}>
                        Why this transaction was flagged
                      </strong>
                      <span>{selected.reason}</span>
                    </div>
                  </div>
                  <div className="sota-callout">
                    <ShieldCheck size={17} />
                    <div>
                      <strong style={{ display: 'block', color: 'var(--text)', marginBottom: 3 }}>
                        Recommended investigator action
                      </strong>
                      <span>{selected.recommended_action}</span>
                    </div>
                  </div>
                </div>

                {/* Segmented Disposition Form */}
                <div
                  style={{
                    paddingTop: 14,
                    borderTop: '1px solid var(--border-soft)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 13,
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 10,
                      flexWrap: 'wrap',
                    }}
                  >
                    <strong style={{ fontSize: 14 }}>Record disposition decision</strong>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: '5px 10px', fontSize: 12 }}
                      onClick={() => setAssignee(user.user_id)}
                    >
                      <UserCheck size={14} /> Assign to me ({user.user_id})
                    </button>
                  </div>

                  <div className="sota-pills" role="group" aria-label="Choose case status">
                    {DISPOSITION_STATUSES.map((st) => (
                      <button
                        key={st}
                        type="button"
                        className={`sota-pill ${newStatus === st ? 'is-active' : ''}`}
                        aria-pressed={newStatus === st}
                        onClick={() => setNewStatus(st)}
                      >
                        {nice(st)}
                      </button>
                    ))}
                  </div>

                  <div className="sota-form-grid">
                    <label className="sota-field">
                      <span>Reviewer / Assignee</span>
                      <input
                        value={assignee}
                        onChange={(e) => setAssignee(e.target.value)}
                        placeholder="Owner username or finance team"
                      />
                    </label>
                    <label className="sota-field">
                      <span>Source investigation</span>
                      <input readOnly value={selected.run_task.slice(0, 80)} />
                    </label>
                    <label className="sota-field sota-field-wide">
                      <span>
                        Decision rationale / audit note{' '}
                        {(newStatus === 'confirmed' || newStatus === 'dismissed') && (
                          <em style={{ color: 'var(--amber)', fontStyle: 'normal' }}>(Required)</em>
                        )}
                      </span>
                      <textarea
                        rows={3}
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        placeholder="Document PO verification, vendor confirmation, or false-positive rationale…"
                      />
                    </label>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={saving}
                      onClick={() => void saveDecision()}
                    >
                      {saving ? 'Recording audit event…' : 'Save case disposition'}
                    </button>
                    {saveNotice && (
                      <span role="status" style={{ fontSize: 12.5, color: 'var(--accent)' }}>
                        {saveNotice}
                      </span>
                    )}
                  </div>
                  {err && <ErrorBox error={err} />}
                </div>

                {/* Immutable Actor Audit History */}
                <div
                  style={{
                    paddingTop: 14,
                    borderTop: '1px solid var(--border-soft)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  <span style={{ fontSize: 12, fontWeight: 620, color: 'var(--text-muted)' }}>
                    IMMUTABLE AUDIT TRAIL
                  </span>
                  <div className="sota-timeline">
                    {(selected.history ?? []).map((h, idx) => {
                      const actorId = String(
                        h.actor?.user_id || h.actor?.id || h.actor?.name || 'reviewer',
                      );
                      return (
                        <div key={`${h.created_at}-${idx}`} className="sota-timeline-item">
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <strong style={{ color: 'var(--text)' }}>{actorId}</strong>
                            <Status status={h.status} />
                            {h.assignee && <span className="sota-chip">→ {h.assignee}</span>}
                            <small style={{ color: 'var(--text-muted)' }}>
                              <Clock3 size={11} style={{ verticalAlign: 'middle', marginRight: 3 }} />
                              {timeAgo(h.created_at)}
                            </small>
                          </div>
                          {(h.comment || h.disposition_reason) && (
                            <p style={{ margin: '4px 0 0', color: 'var(--text-soft)' }}>
                              {h.comment || h.disposition_reason}
                            </p>
                          )}
                        </div>
                      );
                    })}
                    <div className="sota-timeline-item">
                      <strong style={{ color: 'var(--text)' }}>anomaly_intelligence</strong> flagged case in{' '}
                      <span className="sota-mono">{selected.run_id.slice(0, 14)}</span> with score{' '}
                      <strong className="sota-mono">{selected.risk_score}/100</strong> ·{' '}
                      <small style={{ color: 'var(--text-muted)' }}>
                        {timeAgo(selected.created_at || selected.updated_at)}
                      </small>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <Empty
                title="Select a case from the queue"
                description="Choose an anomaly case on the left to inspect its weighted risk signals and record an audited disposition."
              />
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
