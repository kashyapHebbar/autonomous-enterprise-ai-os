import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  Fingerprint,
  KeyRound,
  LockKeyhole,
  Search,
  ShieldCheck,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, Status, nice } from '../components/Ui';

function ApprovalQueueItem({
  id,
  task,
  onResolved,
}: {
  id: string;
  task: string;
  onResolved: () => void;
}) {
  const query = useQuery({ queryKey: ['graph', id], queryFn: () => api.graph(id) });
  const [comment, setComment] = useState('');
  const [saving, setSaving] = useState('');
  const [err, setErr] = useState<string | null>(null);

  const waiting = (query.data ?? []).filter((n) => n.status === 'waiting_for_approval');

  async function decide(nodeId: string, approved: boolean) {
    setSaving(nodeId);
    setErr(null);
    try {
      await api.approve(
        id,
        nodeId,
        approved,
        comment.trim() ||
          (approved
            ? 'Approved by authorized reviewer in Governance Center'
            : 'Denied by authorized reviewer in Governance Center'),
      );
      setComment('');
      onResolved();
      void query.refetch();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving('');
    }
  }

  return (
    <article
      style={{
        padding: 15,
        borderRadius: 12,
        background: 'var(--surface-soft)',
        border: '1px solid var(--border-soft)',
        display: 'flex',
        flexDirection: 'column',
        gap: 10,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
        <div>
          <strong style={{ display: 'block', fontSize: 14 }}>{task.split('\n')[0]}</strong>
          <small className="sota-mono" style={{ color: 'var(--text-muted)' }}>
            Run: {id.slice(0, 22)}
          </small>
        </div>
        <Link to={`/workflows/${encodeURIComponent(id)}`} className="text-action">
          Full context <ArrowUpRight size={13} />
        </Link>
      </div>

      <input
        className="sota-select"
        style={{ width: '100%', padding: '7px 11px', color: 'var(--text)' }}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        placeholder="Reviewer rationale (recorded in audit events)…"
        aria-label={`Approval rationale for ${task.slice(0, 30)}`}
      />

      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <small style={{ color: 'var(--text-muted)' }}>
          Paused node(s):{' '}
          <span className="sota-mono">
            {waiting.map((n) => n.id).join(', ') || 'Loading paused nodes…'}
          </span>
        </small>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {waiting.map((n) => (
            <div key={n.id} style={{ display: 'flex', gap: 6 }}>
              <button
                type="button"
                className="btn btn-danger"
                style={{ padding: '5px 11px', fontSize: 12.5 }}
                disabled={Boolean(saving)}
                onClick={() => void decide(n.id, false)}
              >
                Deny {nice(n.id)}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                style={{ padding: '5px 11px', fontSize: 12.5 }}
                disabled={Boolean(saving)}
                onClick={() => void decide(n.id, true)}
              >
                Approve {nice(n.id)}
              </button>
            </div>
          ))}
        </div>
      </div>
      {err && <ErrorBox error={err} />}
    </article>
  );
}

export default function Governance() {
  const qc = useQueryClient();
  const {
    data: agents = [],
    isError: aError,
    error: agentError,
  } = useQuery({ queryKey: ['agents'], queryFn: api.agents, retry: false });
  const policies = useQuery({ queryKey: ['policies'], queryFn: api.policies, retry: false });
  const { data: runs = [] } = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const approvalRuns = runs.filter((r) => r.status === 'waiting_for_approval');
  const { data: session } = useQuery({ queryKey: ['me'], queryFn: api.me });
  const { data: authMode } = useQuery({ queryKey: ['auth-mode'], queryFn: api.authMode });

  const [toolSearch, setToolSearch] = useState('');
  const [policyFilter, setPolicyFilter] = useState<'all' | 'allowed' | 'approval' | 'blocked'>('all');

  const filteredTools = useMemo(() => {
    const q = toolSearch.trim().toLowerCase();
    return (policies.data?.permissions ?? []).filter((p) => {
      const state = p.blocked ? 'blocked' : p.approval_required ? 'approval' : 'allowed';
      if (policyFilter !== 'all' && state !== policyFilter) return false;
      if (!q) return true;
      return `${p.tool ?? p.name ?? ''} ${p.risk ?? ''} ${p.permission_level ?? ''}`
        .toLowerCase()
        .includes(q);
    });
  }, [policies.data?.permissions, toolSearch, policyFilter]);

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <ShieldCheck size={13} /> ENTERPRISE TRUST, RBAC &amp; POLICY
          </span>
          <h1>Governance &amp; approvals</h1>
          <p className="sota-head-sub">
            Authorize human-in-the-loop workflow gates, verify tenant isolation claims, and audit agent
            tool permission policies.
          </p>
        </div>
      </header>

      <section className="sota-kpi-grid" aria-label="Governance summary">
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <Bot size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Registered agents</span>
            <strong className="sota-kpi-value">{agents.length}</strong>
            <span className="sota-kpi-meta">Typed execution capabilities</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <ShieldCheck size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Policy rules</span>
            <strong className="sota-kpi-value">{policies.data?.rules.length ?? '—'}</strong>
            <span className="sota-kpi-meta">Pre-execution authorization gates</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <LockKeyhole size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Tool permissions</span>
            <strong className="sota-kpi-value">{policies.data?.permissions.length ?? '—'}</strong>
            <span className="sota-kpi-meta">Read / write risk classification</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <AlertTriangle size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Pending HITL approvals</span>
            <strong className="sota-kpi-value">{approvalRuns.length}</strong>
            <span className="sota-kpi-meta">Paused awaiting reviewer sign-off</span>
          </div>
        </article>
      </section>

      {/* Approval Queue + Tenant Passport */}
      <div className="sota-grid-2">
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Human-in-the-loop approval queue</h2>
              <p>Approve or deny paused nodes with an audited reviewer rationale</p>
            </div>
            <span className="sota-chip amber">{approvalRuns.length} waiting</span>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {approvalRuns.length ? (
              approvalRuns.map((r) => (
                <ApprovalQueueItem
                  key={r.id}
                  id={r.id}
                  task={r.task}
                  onResolved={() => void qc.invalidateQueries({ queryKey: ['runs'] })}
                />
              ))
            ) : (
              <Empty
                title="No pending approvals"
                description="Workflows paused by high-risk tool policy gates appear here for reviewer authorization."
              />
            )}
          </div>
        </section>

        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Tenant isolation &amp; RBAC passport</h2>
              <p>Server-derived identity claims from /auth/me</p>
            </div>
            <span className="sota-chip mint">Auth: {nice(authMode?.mode || 'session')}</span>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <span className="sota-kpi-icon">
                <Fingerprint size={22} />
              </span>
              <div>
                <strong style={{ fontSize: 15, display: 'block' }}>
                  {session?.name || session?.user_id || 'Authenticated operator'}
                </strong>
                <small className="sota-mono" style={{ color: 'var(--text-muted)' }}>
                  Org: {session?.organization_id || '—'} · Workspace:{' '}
                  {session?.active_workspace_id || '—'}
                </small>
              </div>
            </div>

            <div className="info-pair" style={{ padding: '6px 0' }}>
              <span>Assigned roles</span>
              <strong>{session?.roles?.join(', ') || '—'}</strong>
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {session?.permissions.map((p) => (
                <span key={p} className="sota-chip">
                  <KeyRound size={12} /> {p}
                </span>
              ))}
            </div>

            <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
              <AlertTriangle size={16} />
              <span>
                Production deployments enforce <code className="sota-mono">token</code> or{' '}
                <code className="sota-mono">oidc</code> authentication with JWKS verification and HSTS
                headers.
              </span>
            </div>
          </div>
        </section>
      </div>

      {/* Registered Agent Risk Matrix */}
      <section className="sota-card">
        <div className="sota-card-head">
          <div>
            <h2>Registered multi-agent registry</h2>
            <p>Declared agent risk profiles and permitted execution capabilities</p>
          </div>
        </div>
        <div className="sota-card-body">
          {aError ? (
            <ErrorBox error={agentError} />
          ) : agents.length ? (
            <div className="sota-grid-3">
              {agents.map((a) => (
                <article
                  key={a.agent_type}
                  style={{
                    padding: 15,
                    borderRadius: 13,
                    background: 'var(--surface-soft)',
                    border: '1px solid var(--border-soft)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 9,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong style={{ fontSize: 14.5 }}>{nice(a.agent_type)}</strong>
                    <Status status={a.risk_profile} />
                  </div>
                  <p style={{ margin: 0, fontSize: 12.5, color: 'var(--text-soft)', lineHeight: 1.45 }}>
                    {a.description}
                  </p>
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 'auto' }}>
                    {a.capabilities.slice(0, 4).map((c) => (
                      <span key={c} className="sota-chip">
                        {nice(c)}
                      </span>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <Empty
              title="Agent registry requires administrator scope"
              description="Sign in with an administrator account to inspect registered agent manifests."
            />
          )}
        </div>
      </section>

      {/* Filterable Tool Authorization Policy Table */}
      <section className="sota-card">
        <div className="sota-card-head">
          <div>
            <h2>Tool authorization policy matrix</h2>
            <p>Orchestrator enforcement rules evaluated before each node runs</p>
          </div>
          <label className="sota-search" style={{ minHeight: 35, flex: '0 1 240px' }}>
            <Search size={15} />
            <input
              value={toolSearch}
              onChange={(e) => setToolSearch(e.target.value)}
              placeholder="Filter tools…"
              aria-label="Filter tool policies"
            />
          </label>
        </div>
        <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="sota-pills" role="group" aria-label="Filter policy decisions">
            {(
              [
                ['all', 'All tools'],
                ['allowed', 'Allowed'],
                ['approval', 'Approval required'],
                ['blocked', 'Blocked'],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                aria-pressed={policyFilter === k}
                className={`sota-pill ${policyFilter === k ? 'is-active' : ''}`}
                onClick={() => setPolicyFilter(k)}
              >
                {label}
              </button>
            ))}
          </div>

          {policies.isLoading ? (
            <Loading />
          ) : policies.isError ? (
            <ErrorBox error={policies.error} />
          ) : (
            <div className="sota-table-wrap">
              <table className="sota-table">
                <thead>
                  <tr>
                    <th>Tool Identifier</th>
                    <th>Risk Tier</th>
                    <th>Permission Level</th>
                    <th>Policy Decision</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredTools.map((p, i) => (
                    <tr key={i}>
                      <td>
                        <strong className="sota-mono">{String(p.tool || p.name || 'unknown')}</strong>
                      </td>
                      <td>
                        <Status status={String(p.risk || 'low')} />
                      </td>
                      <td style={{ color: 'var(--text-soft)' }}>
                        {nice(String(p.permission_level || 'read_only'))}
                      </td>
                      <td>
                        {p.blocked ? (
                          <Status status="blocked" />
                        ) : p.approval_required ? (
                          <Status status="waiting_for_approval" />
                        ) : (
                          <Status status="ok" />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
