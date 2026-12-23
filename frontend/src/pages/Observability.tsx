import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Copy,
  FileText,
  GitBranch,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api';
import { ErrorBox, Loading, Status, formatNumber, nice } from '../components/Ui';

interface MetricRow {
  name: string;
  labels: string;
  value: number;
}

function parseMetricRows(text: string): { summary: Record<string, number>; rows: MetricRow[] } {
  const summary: Record<string, number> = {};
  const rows: MetricRow[] = [];
  for (const line of text.split('\n')) {
    if (!line || line.startsWith('#')) continue;
    const match = line.match(/^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+([-+\d.eE]+)$/);
    if (match) {
      const name = match[1];
      const labels = match[2] ? match[2].slice(1, -1) : '';
      const value = Number(match[3]);
      if (!labels) summary[name] = value;
      rows.push({ name, labels, value });
    }
  }
  return { summary, rows };
}

export default function Observability() {
  const metrics = useQuery({ queryKey: ['metrics'], queryFn: api.metrics, refetchInterval: 15000 });
  const health = useQuery({ queryKey: ['health'], queryFn: api.health, refetchInterval: 30000 });
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 10000 });

  const [query, setQuery] = useState('');
  const [copied, setCopied] = useState(false);

  const { summary: parsed, rows: metricRows } = useMemo(
    () => parseMetricRows(metrics.data || ''),
    [metrics.data],
  );
  const all = runs.data || [];
  const completedCount = all.filter((r) => r.status === 'completed').length;
  const failedCount = all.filter((r) => r.status === 'failed').length;
  const terminalCount = completedCount + failedCount;
  const successRate = terminalCount > 0 ? ((completedCount / terminalCount) * 100).toFixed(1) : null;

  const filteredMetrics = useMemo(() => {
    const q = query.trim().toLowerCase();
    return metricRows.filter((r) => !q || `${r.name} ${r.labels}`.toLowerCase().includes(q));
  }, [metricRows, query]);

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Activity size={13} /> SRE &amp; PLATFORM TELEMETRY
          </span>
          <h1>System telemetry</h1>
          <p className="sota-head-sub">
            Golden reliability signals, backend component readiness, and structured Prometheus metrics
            emitted by the running platform.
          </p>
        </div>
        <div className="sota-head-actions">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={metrics.isFetching}
            onClick={() => {
              void metrics.refetch();
              void health.refetch();
              void runs.refetch();
            }}
          >
            <RefreshCw size={14} className={metrics.isFetching ? 'spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      {/* Golden Signals Strip */}
      <section className="sota-kpi-grid" aria-label="Platform golden signals">
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <GitBranch size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Tracked investigations</span>
            <strong className="sota-kpi-value">
              {formatNumber(parsed.aeai_runs_total ?? all.length)}
            </strong>
            <span className="sota-kpi-meta">Visible in current tenant scope</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <CheckCircle2 size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Terminal success rate</span>
            <strong className="sota-kpi-value">
              {successRate !== null ? `${successRate}%` : '—'}
            </strong>
            <span className="sota-kpi-meta">{completedCount} completed runs</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <AlertTriangle size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Failed runs</span>
            <strong className="sota-kpi-value">{failedCount}</strong>
            <span className="sota-kpi-meta">Eligible for node retry</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <ShieldAlert size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Quality evaluations</span>
            <strong className="sota-kpi-value">{formatNumber(parsed.aeai_evaluations_total)}</strong>
            <span className="sota-kpi-meta">Deterministic rubric checks</span>
          </div>
        </article>
      </section>

      {/* Component Readiness + Workflow Distribution */}
      <div className="sota-grid-2">
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Component readiness (/health)</h2>
              <p>FastAPI environment and subsystem availability</p>
            </div>
            {health.data && <Status status={health.data.status} />}
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {health.isLoading ? (
              <Loading />
            ) : health.isError ? (
              <ErrorBox error={health.error} />
            ) : (
              <>
                <div
                  style={{
                    padding: '10px 13px',
                    borderRadius: 10,
                    background: 'var(--surface-soft)',
                    border: '1px solid var(--border-soft)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                  }}
                >
                  <Server size={18} style={{ color: 'var(--accent)' }} />
                  <div>
                    <strong style={{ display: 'block', fontSize: 13.5 }}>
                      FastAPI Control Plane · {nice(health.data?.environment)}
                    </strong>
                    <small style={{ color: 'var(--text-muted)' }}>OpenTelemetry x-trace-id active</small>
                  </div>
                </div>
                {health.data?.components.map((item) => (
                  <div
                    key={item.name}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '8px 12px',
                      borderRadius: 9,
                      background: 'var(--surface-soft)',
                      border: '1px solid var(--border-soft)',
                      fontSize: 13,
                    }}
                  >
                    <span>
                      <strong>{item.name === 'api' ? 'API' : nice(item.name)}</strong>
                      {item.count !== undefined && item.count !== null
                        ? ` (${item.count})`
                        : item.backend || item.mode
                          ? ` · ${nice(item.backend || item.mode)}`
                          : ''}
                    </span>
                    <Status status={item.status} />
                  </div>
                ))}
              </>
            )}
          </div>
        </section>

        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Run state distribution</h2>
              <p>Live repository breakdown (auto-refreshes every 10s)</p>
            </div>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
            {(
              ['completed', 'running', 'queued', 'pending', 'waiting_for_approval', 'failed'] as const
            ).map((s) => {
              const count = all.filter((r) => r.status === s).length;
              const pct = all.length ? Math.max(count ? 3 : 0, (100 * count) / all.length) : 0;
              const tone =
                s === 'completed'
                  ? ''
                  : s === 'failed' || s === 'waiting_for_approval'
                    ? 'amber'
                    : s === 'running'
                      ? 'iris'
                      : 'blue';
              return (
                <div key={s} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                    <span>{nice(s)}</span>
                    <strong className="sota-mono">{count}</strong>
                  </div>
                  <div className="sota-meter-track">
                    <div className={`sota-meter-fill ${tone}`} style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {/* Parsed Structured Prometheus Explorer + Collapsible Raw Scrape */}
      <section className="sota-card">
        <div className="sota-card-head">
          <div>
            <h2>Parsed Prometheus metrics (/metrics)</h2>
            <p>Searchable counters and gauges reconstructed from repository state</p>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <label className="sota-search" style={{ minHeight: 34, flex: '0 1 230px' }}>
              <Search size={15} />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter metric series…"
                aria-label="Filter Prometheus metrics"
              />
            </label>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!metrics.data}
              onClick={() => {
                void navigator.clipboard?.writeText(metrics.data || '');
                setCopied(true);
                window.setTimeout(() => setCopied(false), 1800);
              }}
            >
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Copied' : 'Copy raw'}
            </button>
          </div>
        </div>
        <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {metrics.isLoading ? (
            <Loading />
          ) : metrics.isError ? (
            <ErrorBox error={metrics.error} />
          ) : (
            <>
              {filteredMetrics.length > 0 && (
                <div className="sota-table-wrap">
                  <table className="sota-table">
                    <thead>
                      <tr>
                        <th>Metric Series</th>
                        <th>Labels</th>
                        <th>Value</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredMetrics.slice(0, 40).map((m, idx) => (
                        <tr key={`${m.name}-${m.labels}-${idx}`}>
                          <td className="sota-mono">
                            <strong>{m.name}</strong>
                          </td>
                          <td className="sota-mono" style={{ color: 'var(--text-muted)' }}>
                            {m.labels || '—'}
                          </td>
                          <td className="sota-mono">
                            <strong>{formatNumber(m.value, 3)}</strong>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <details>
                <summary
                  style={{
                    cursor: 'pointer',
                    fontSize: 13,
                    fontWeight: 560,
                    color: 'var(--text-soft)',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                  }}
                >
                  View raw Prometheus text exposition <ChevronDown size={14} />
                </summary>
                <pre className="metric-code" style={{ marginTop: 10 }}>
                  {metrics.data || 'No metrics available.'}
                </pre>
              </details>
            </>
          )}
        </div>
      </section>

      <div className="sota-callout">
        <FileText size={17} />
        <span>
          Metrics respect tenant visibility scopes in session mode. Pair with your Prometheus &amp;
          Grafana containers (<code className="sota-mono">deploy/prometheus</code>) for time-series
          retention.
        </span>
      </div>
    </div>
  );
}
