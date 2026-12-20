import RiskScreeningPanel from '../components/RiskScreeningPanel';
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  ChartNoAxesCombined,
  CheckCircle2,
  Database,
  Download,
  Gauge,
  Layers,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import Dropdown from '../components/Dropdown';
import { Empty, ErrorBox, timeAgo } from '../components/Ui';
import type { ScalableGroup, ScalableSummary } from '../scaling-types';
import '../scalable.css';

const fmt = (n: number) => new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(n);

function RankedCard({ title, groups }: { title: string; groups: ScalableGroup }) {
  const max = Math.max(...groups.items.map((x) => Math.max(x.spend, 0)), 1);
  return (
    <section className="sota-card">
      <div className="sota-card-head">
        <div>
          <h2>{title}</h2>
          <p>
            {groups.groups_shown} visible cohorts · {groups.groups_suppressed} small cohorts suppressed
          </p>
        </div>
      </div>
      <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {groups.items.length ? (
          groups.items.slice(0, 10).map((x) => (
            <div key={x.name} style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 13 }}>
                <strong title={x.name} style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {x.name}
                </strong>
                <span className="sota-mono" style={{ color: 'var(--text-soft)', flexShrink: 0 }}>
                  {fmt(x.spend)} · {x.transactions} txns
                </span>
              </div>
              <div className="sota-meter-track">
                <div
                  className="sota-meter-fill"
                  style={{ width: `${Math.max(2, Math.min(100, (x.spend / max) * 100))}%` }}
                />
              </div>
            </div>
          ))
        ) : (
          <p className="subtle-copy" style={{ margin: 0 }}>
            No eligible grouped cohorts met the minimum display threshold.
          </p>
        )}
        <small style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>
          Headline spend total reconciles against the entire scanned CSV, including suppressed small groups.
        </small>
      </div>
    </section>
  );
}

function csvValue(v: unknown) {
  let text = String(v ?? '');
  if (typeof v !== 'number' && /^[\s]*[=+@\-]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

function exportCSV(result: ScalableSummary) {
  const lines = [
    ['section', 'name', 'spend', 'transactions'],
    ...result.suppliers.items.map((x) => ['supplier', x.name, x.spend, x.transactions]),
    ...result.categories.items.map((x) => ['category', x.name, x.spend, x.transactions]),
    ...result.monthly_spend.map((x) => ['month', x.month, x.spend, '']),
  ];
  const csv = lines.map((row) => row.map(csvValue).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = 'streaming-financial-overview.csv';
  a.click();
  URL.revokeObjectURL(url);
}

export default function ScalableData() {
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const [id, setId] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ScalableSummary | null>(null);
  const [error, setError] = useState('');

  const eligible = useMemo(
    () => runs.data?.filter((r) => Boolean(r.dataset_artifact_id)) || [],
    [runs.data],
  );
  const selected = id || eligible[0]?.id || '';

  async function selectRun(runId: string) {
    setId(runId);
    setResult(null);
    setError('');
    if (!runId) return;
    try {
      const saved = await api.scalableSummary(runId);
      if (saved.status === 'completed') setResult(saved);
    } catch {
      /* No cached streaming scan yet */
    }
  }

  async function scan() {
    if (!selected) return;
    setBusy(true);
    setError('');
    try {
      const output = await api.computeScalableSummary(selected);
      setResult(output);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page sota-page scale-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Database size={13} /> STREAMING LARGE-DATA LAB
          </span>
          <h1>Streaming Scale Lab</h1>
          <p className="sota-head-sub">
            Compute exact full-file financial aggregates and resumable risk screens without loading entire
            CSVs into memory or consuming LLM tokens.
          </p>
        </div>
        <div className="sota-head-actions">
          {result && (
            <button type="button" className="btn btn-secondary" onClick={() => exportCSV(result)}>
              <Download size={15} /> Export aggregate CSV
            </button>
          )}
          <Link className="btn btn-secondary" to="/operations">
            <Activity size={15} /> Runtime &amp; queues <ArrowRight size={14} />
          </Link>
        </div>
      </header>

      {/* Dual-Engine Launch Control Bar */}
      <section className="sota-card">
        <div
          className="sota-card-body"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 14,
            flexWrap: 'wrap',
          }}
        >
          <div className="sota-field" style={{ flex: '1 1 320px' }}>
            <span>Source investigation (local dataset)</span>
            <Dropdown
              fullWidth
              icon={<Database size={15} />}
              ariaLabel="Source investigation"
              placeholder="Select a saved investigation"
              value={selected}
              onChange={(val) => void selectRun(val)}
              options={eligible.map((r) => ({
                value: r.id,
                label: r.task.slice(0, 92),
                description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
                badge: 'Streamable',
                badgeTone: 'mint',
              }))}
            />
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <span className="sota-chip mint">
              <Gauge size={13} /> 0 LLM credits
            </span>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!selected || busy}
              onClick={() => void scan()}
            >
              {busy ? <RefreshCw className="spin" size={16} /> : <ChartNoAxesCombined size={16} />}
              {busy ? 'Streaming complete CSV…' : 'Calculate financial overview'}
            </button>
          </div>
        </div>
      </section>

      {/* Engine 2: Resumable Background Risk Screening */}
      {selected && <RiskScreeningPanel runId={selected}/>}

      {error && <ErrorBox error={new Error(error)} />}

      {/* Engine 1 Results */}
      {!result ? (
        <Empty
          title="Ready for full-file streaming aggregation"
          description="Select an investigation backed by a local procurement CSV above and click Calculate financial overview to verify exact spend totals."
        />
      ) : (
        <>
          <section className="sota-kpi-grid" aria-label="Streaming financial metrics">
            <article className="sota-kpi">
              <span className="sota-kpi-icon">
                <CheckCircle2 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Total recorded spend</span>
                <strong className="sota-kpi-value">{fmt(result.metrics.total_spend)}</strong>
                <span className="sota-kpi-meta">Source currency units · Reconciled</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon blue">
                <Database size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Rows streamed</span>
                <strong className="sota-kpi-value">{fmt(result.metrics.rows_scanned)}</strong>
                <span className="sota-kpi-meta">
                  Completed in {result.duration_seconds}s · {fmt(result.metrics.valid_amount_rows)} valid
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon iris">
                <Layers size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Distinct suppliers</span>
                <strong className="sota-kpi-value">{fmt(result.metrics.supplier_count)}</strong>
                <span className="sota-kpi-meta">{fmt(result.metrics.category_count)} spend categories</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon amber">
                <ShieldCheck size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Invalid / missing rows</span>
                <strong className="sota-kpi-value">{fmt(result.metrics.invalid_amount_rows)}</strong>
                <span className="sota-kpi-meta">Excluded from monetary sum</span>
              </div>
            </article>
          </section>

          <div className="sota-grid-2">
            <RankedCard title="Top supplier spending" groups={result.suppliers} />
            <RankedCard title="Spending by category" groups={result.categories} />
          </div>

          <div className="sota-grid-2">
            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>Monthly spend trajectory</h2>
                  <p>Recorded transaction months (last 30 periods · zero interpolation)</p>
                </div>
              </div>
              <div className="sota-card-body">
                {result.monthly_spend.length > 1 ? (
                  <div className="chart-box" style={{ height: 240 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={result.monthly_spend.slice(-30)}
                        margin={{ top: 10, right: 16, bottom: 0, left: -12 }}
                      >
                        <CartesianGrid
                          vertical={false}
                          stroke="var(--chart-grid)"
                          strokeDasharray="3 5"
                        />
                        <XAxis
                          dataKey="month"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                        />
                        <YAxis
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                          tickFormatter={(n) => fmt(Number(n))}
                        />
                        <Tooltip
                          contentStyle={{
                            background: 'var(--tooltip-bg)',
                            border: '1px solid var(--border)',
                            borderRadius: 12,
                            color: 'var(--text)',
                          }}
                          formatter={(v) => fmt(Number(v))}
                        />
                        <Area
                          type="monotone"
                          dataKey="spend"
                          name="Monthly spend"
                          stroke="var(--accent)"
                          strokeWidth={2.5}
                          fill="var(--accent)"
                          fillOpacity={0.14}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <p className="subtle-copy" style={{ margin: 0 }}>
                    At least two valid dated months are required to plot a time series.
                  </p>
                )}
              </div>
            </section>

            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>Reconciliation &amp; scope certificate</h2>
                  <p>File stability check and explicit analytical boundaries</p>
                </div>
              </div>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div className="sota-callout">
                  <ShieldCheck size={17} />
                  <span>{result.verification}</span>
                </div>
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: 'var(--text-soft)', lineHeight: 1.6 }}>
                  {result.data_limitations.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
