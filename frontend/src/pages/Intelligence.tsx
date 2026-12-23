import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowUpRight,
  ChartNoAxesCombined,
  Database,
  Gauge,
  Layers,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import Dropdown from '../components/Dropdown';
import { Empty, ErrorBox, Loading, Status, formatNumber, nice, timeAgo } from '../components/Ui';
import type { Analysis } from '../types';

const num = (x: unknown): number => (typeof x === 'number' && Number.isFinite(x) ? x : Number(x) || 0);

function formatCurrency(val: number | null | undefined, currency?: unknown): string {
  if (typeof val !== 'number' || !Number.isFinite(val)) return '—';
  if (typeof currency === 'string' && /^[A-Z]{3}$/.test(currency)) {
    try {
      return val.toLocaleString(currency === 'INR' ? 'en-IN' : 'en-US', {
        style: 'currency',
        currency,
        maximumFractionDigits: 0,
      });
    } catch {
      /* fallback */
    }
  }
  return formatNumber(val, 2);
}

export default function Intelligence() {
  const { data: runs = [] } = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const completed = useMemo(
    () =>
      runs
        .filter((r) => r.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runs],
  );
  const [selected, setSelected] = useState('');
  const id = selected || completed[0]?.id || '';

  const artifacts = useQuery({
    queryKey: ['artifacts', id],
    queryFn: () => api.artifacts(id),
    enabled: !!id,
  });
  const kpi = artifacts.data?.find((a) => a.type === 'kpi_table');
  const analysis = useQuery({
    queryKey: ['analysis', id, kpi?.id],
    queryFn: () => api.artifactContent(id, kpi!.id),
    enabled: !!kpi && !!id,
  });

  const a = analysis.data as Analysis | undefined;
  const procurement = a?.analysis_type !== 'generic' && Boolean(a?.spend_by_supplier);
  const currency = a?.dataset?.currency;
  const summary = useMemo(() => a?.insights || [], [a]);

  // Combine historical monthly spend + 3-month linear forecast cone when available
  const trajectoryData = useMemo(() => {
    if (!a) return [];
    if (procurement) {
      const hist = (a.spend_trend ?? []).map((x) => ({
        name: x.month.slice(0, 7),
        actual: num(x.spend),
        forecast: null as number | null,
        upper: null as number | null,
      }));
      const proj = (a.spend_forecast?.forecast ?? []).map((f) => ({
        name: `${f.month.slice(0, 7)}*`,
        actual: null as number | null,
        forecast: num(f.predicted_spend),
        upper: num(f.upper_bound),
      }));
      if (hist.length && proj.length) {
        const last = hist[hist.length - 1];
        return [
          ...hist.slice(0, -1),
          { ...last, forecast: last.actual, upper: last.actual },
          ...proj,
        ];
      }
      return hist;
    }
    return (a.time_series ?? []).map((x) => ({
      name: x.period.slice(0, 7),
      actual: num(x.value),
      forecast: null,
      upper: null,
    }));
  }, [a, procurement]);

  const supplierRisks = a?.supplier_risk_profiles ?? [];
  const barSegments = useMemo(
    () =>
      procurement
        ? a?.spend_by_supplier?.slice(0, 7).map((x) => ({ name: x.supplier, value: num(x.spend) }))
        : a?.measure_summaries?.slice(0, 7).map((x) => ({ name: x.column, value: num(x.sum) })),
    [a, procurement],
  );

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Sparkles size={13} /> EXECUTIVE BUSINESS INTELLIGENCE
          </span>
          <h1>Executive insights</h1>
          <p className="sota-head-sub">
            Verified KPIs, 3-month spend projections, and supplier risk concentration derived directly
            from persisted analytics artifacts.
          </p>
        </div>
        <div className="sota-head-actions">
          <Dropdown
            icon={<Database size={15} />}
            ariaLabel="Select completed workflow"
            placeholder="Select a completed workflow"
            maxWidth={340}
            value={id}
            onChange={(val) => setSelected(val)}
            options={completed.map((r) => ({
              value: r.id,
              label: r.task.slice(0, 74),
              description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
              badge: 'Completed',
              badgeTone: 'mint',
            }))}
          />
          {id && (
            <>
              <Link className="btn btn-secondary" to={`/workflows/${encodeURIComponent(id)}`}>
                Source run <ArrowUpRight size={14} />
              </Link>
              <Link className="btn btn-primary" to={`/visualizations?run=${encodeURIComponent(id)}`}>
                <ChartNoAxesCombined size={15} /> Visualization Studio
              </Link>
            </>
          )}
        </div>
      </header>

      {!id ? (
        <Empty
          title="No completed investigation yet"
          description="Run a procurement or exploratory investigation first to populate verified KPIs and forecasts."
          action={
            <Link to="/" className="btn btn-primary">
              <Sparkles size={16} /> Start an analysis
            </Link>
          }
        />
      ) : artifacts.isLoading || analysis.isLoading ? (
        <Loading label="Reading reconciled analytics output…" />
      ) : artifacts.isError || analysis.isError ? (
        <ErrorBox error={artifacts.error || analysis.error} />
      ) : !a ? (
        <Empty
          title="No KPI artifact found"
          description="This run did not save a machine-readable kpi_table output."
        />
      ) : (
        <>
          {/* Headline KPI Strip */}
          <section className="sota-kpi-grid" aria-label="Headline metrics">
            {procurement ? (
              <>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon">
                    <TrendingUp size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Total verified spend</span>
                    <strong className="sota-kpi-value">
                      {formatCurrency(a.kpis?.total_spend, currency)}
                    </strong>
                    <span className="sota-kpi-meta">
                      {typeof a.dataset?.valid_amount_rows === 'number'
                        ? `${formatNumber(a.dataset.valid_amount_rows)} valid rows`
                        : 'Reconciled source total'}
                    </span>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon blue">
                    <Layers size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Active suppliers</span>
                    <strong className="sota-kpi-value">{formatNumber(a.kpis?.supplier_count)}</strong>
                    <span className="sota-kpi-meta">
                      {typeof a.kpis?.at_risk_supplier_count === 'number'
                        ? `${a.kpis.at_risk_supplier_count} elevated risk profile(s)`
                        : 'Unique vendors detected'}
                    </span>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon amber">
                    <ShieldAlert size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Flagged anomalies</span>
                    <strong className="sota-kpi-value">{formatNumber(a.kpis?.anomaly_count)}</strong>
                    <span className="sota-kpi-meta">
                      {typeof a.kpis?.risk_exposure === 'number'
                        ? `${formatCurrency(a.kpis.risk_exposure, currency)} review exposure`
                        : 'Deterministic risk rules'}
                    </span>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon iris">
                    <Gauge size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Savings opportunity</span>
                    <strong className="sota-kpi-value">
                      {formatCurrency(a.kpis?.estimated_savings, currency)}
                    </strong>
                    <span className="sota-kpi-meta">Heuristic consolidation &amp; outlier hold</span>
                  </div>
                </article>
              </>
            ) : (
              <>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon">
                    <Database size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Rows analyzed</span>
                    <strong className="sota-kpi-value">{formatNumber(a.kpis?.row_count)}</strong>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon blue">
                    <Layers size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Columns profiled</span>
                    <strong className="sota-kpi-value">{formatNumber(a.kpis?.column_count)}</strong>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon iris">
                    <Activity size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Completeness</span>
                    <strong className="sota-kpi-value">
                      {typeof a.kpis?.completeness === 'number'
                        ? `${Math.round(a.kpis.completeness * 100)}%`
                        : '—'}
                    </strong>
                  </div>
                </article>
                <article className="sota-kpi">
                  <span className="sota-kpi-icon amber">
                    <ShieldAlert size={18} />
                  </span>
                  <div className="sota-kpi-body">
                    <span className="sota-kpi-label">Numeric outliers</span>
                    <strong className="sota-kpi-value">{formatNumber(a.kpis?.outlier_count)}</strong>
                  </div>
                </article>
              </>
            )}
          </section>

          {/* Bento Charts: Spend Trajectory + Forecast Cone & Supplier Risk Matrix */}
          <div className="sota-grid-2">
            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>
                    {procurement
                      ? 'Spend trajectory & 3-month projection'
                      : 'Primary temporal series'}
                  </h2>
                  <p>
                    {procurement && a.spend_forecast?.status === 'ready'
                      ? `Linear baseline (${nice(a.spend_forecast.direction)} · ${Math.round((a.spend_forecast.confidence ?? 0) * 100)}% fit confidence)`
                      : 'Observed values from saved structured analytics'}
                  </p>
                </div>
                {procurement && a.spend_forecast?.status === 'ready' && (
                  <span className="sota-chip mint">* Projected</span>
                )}
              </div>
              <div className="sota-card-body">
                {trajectoryData.length ? (
                  <div className="chart-box" style={{ height: 270 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart
                        data={trajectoryData}
                        margin={{ top: 10, right: 16, bottom: 0, left: -12 }}
                      >
                        <CartesianGrid
                          vertical={false}
                          stroke="var(--chart-grid)"
                          strokeDasharray="3 5"
                        />
                        <XAxis
                          dataKey="name"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                        />
                        <YAxis
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                          tickFormatter={(n) => formatNumber(Number(n))}
                        />
                        <Tooltip
                          contentStyle={{
                            background: 'var(--tooltip-bg)',
                            border: '1px solid var(--border)',
                            borderRadius: 12,
                            color: 'var(--text)',
                          }}
                          formatter={(v) => formatCurrency(Number(v), currency)}
                        />
                        <Area
                          dataKey="upper"
                          name="Upper uncertainty bound"
                          type="monotone"
                          fill="var(--accent)"
                          fillOpacity={0.12}
                          stroke="none"
                        />
                        <Line
                          dataKey="actual"
                          name="Recorded spend"
                          type="monotone"
                          stroke="var(--blue)"
                          strokeWidth={3}
                          dot={{ r: 4, fill: 'var(--blue)' }}
                        />
                        <Line
                          dataKey="forecast"
                          name="Baseline forecast"
                          type="monotone"
                          stroke="var(--accent)"
                          strokeWidth={2.5}
                          strokeDasharray="5 4"
                          dot={{ r: 4, fill: 'var(--accent)' }}
                        />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <Empty
                    title="No temporal series"
                    description="This dataset did not include enough dated records for a monthly trend."
                  />
                )}
                {procurement && a.spend_forecast?.limitations && (
                  <small style={{ display: 'block', marginTop: 10, fontSize: 11.5, color: 'var(--text-muted)' }}>
                    {a.spend_forecast.limitations}
                  </small>
                )}
              </div>
            </section>

            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h2>
                    {supplierRisks.length
                      ? 'Supplier concentration & risk profiles'
                      : procurement
                        ? 'Top suppliers by spend'
                        : 'Numeric measure totals'}
                  </h2>
                  <p>
                    {supplierRisks.length
                      ? 'Combines spend concentration share with flagged anomaly exposure'
                      : 'Largest recorded segments in the dataset'}
                  </p>
                </div>
                {procurement && (
                  <Link to="/investigations" className="text-action">
                    Triage cases →
                  </Link>
                )}
              </div>
              <div className="sota-card-body">
                {supplierRisks.length ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
                    {supplierRisks.slice(0, 6).map((sr) => (
                      <div
                        key={sr.supplier}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 11,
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
                            flexWrap: 'wrap',
                          }}
                        >
                          <strong style={{ fontSize: 13.5 }}>{sr.supplier}</strong>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <span className="sota-mono" style={{ fontSize: 12.5 }}>
                              {formatCurrency(sr.spend, currency)} ({Math.round(sr.spend_share * 100)}%)
                            </span>
                            <Status status={sr.risk_level} />
                          </div>
                        </div>
                        <div className="sota-meter-track">
                          <div
                            className={`sota-meter-fill ${sr.risk_level === 'high' ? 'amber' : 'blue'}`}
                            style={{ width: `${Math.max(4, Math.min(100, sr.spend_share * 100))}%` }}
                          />
                        </div>
                        <small style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          Risk score {sr.risk_score}/100 · {sr.risk_factors.join(' · ')}
                        </small>
                      </div>
                    ))}
                  </div>
                ) : barSegments?.length ? (
                  <div className="chart-box" style={{ height: 270 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={barSegments}
                        layout="vertical"
                        margin={{ left: 12, right: 18, top: 8, bottom: 0 }}
                      >
                        <CartesianGrid
                          horizontal={false}
                          stroke="var(--chart-grid)"
                          strokeDasharray="3 5"
                        />
                        <XAxis
                          type="number"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                          tickFormatter={(n) => formatNumber(Number(n))}
                        />
                        <YAxis
                          type="category"
                          dataKey="name"
                          width={108}
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                        />
                        <Tooltip
                          contentStyle={{
                            background: 'var(--tooltip-bg)',
                            border: '1px solid var(--border)',
                            borderRadius: 12,
                            color: 'var(--text)',
                          }}
                          formatter={(v) => formatNumber(Number(v), 2)}
                        />
                        <Bar dataKey="value" fill="var(--accent)" radius={[0, 6, 6, 0]} barSize={18} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <Empty
                    title="No segment breakdown"
                    description="This investigation did not produce a categorical breakdown."
                  />
                )}
              </div>
            </section>
          </div>

          {/* Key Narrative Findings */}
          <section className="sota-card">
            <div className="sota-card-head">
              <div>
                <h2>Key verified findings</h2>
                <p>Deterministic analytical observations synthesized from source figures</p>
              </div>
              <span className="sota-chip mint">
                <ShieldCheck size={13} /> Evidence-grounded
              </span>
            </div>
            <div className="sota-card-body">
              {summary.length ? (
                <div className="sota-grid-2">
                  {summary.map((insight, i) => (
                    <article
                      key={`${i}-${insight}`}
                      style={{
                        padding: 15,
                        borderRadius: 12,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                        display: 'flex',
                        gap: 12,
                      }}
                    >
                      <span className="sota-chip mint sota-mono" style={{ height: 'fit-content' }}>
                        {String(i + 1).padStart(2, '0')}
                      </span>
                      <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.5 }}>{insight}</p>
                    </article>
                  ))}
                </div>
              ) : (
                <Empty
                  title="No narrative findings"
                  description="This run did not record written summary statements."
                />
              )}
            </div>
          </section>

          {/* Structured KPI Ledger */}
          <section className="sota-card">
            <div className="sota-card-head">
              <div>
                <h2>Complete KPI ledger</h2>
                <p>All machine-readable metrics persisted in the run&apos;s kpi_table artifact</p>
              </div>
            </div>
            <div className="sota-card-body">
              <div className="kpi-grid">
                {Object.entries(a.kpis || {}).map(([key, val]) => (
                  <div key={key} className="kpi-row">
                    <span>{nice(key)}</span>
                    <strong className="sota-mono">
                      {typeof val === 'number' ? formatNumber(val, 2) : String(val ?? '—')}
                    </strong>
                  </div>
                ))}
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
