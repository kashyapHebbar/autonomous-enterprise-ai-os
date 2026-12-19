import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  GitCompareArrows,
  Info,
  ShieldCheck,
  Sparkles,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, formatNumber, nice } from '../components/Ui';
import type { Analysis } from '../types';

const safeNum = (x: unknown): number | null =>
  typeof x === 'number' && Number.isFinite(x) ? x : null;

const LOWER_IS_BETTER = new Set([
  'anomaly_count',
  'high_risk_count',
  'risk_exposure',
  'outlier_count',
  'at_risk_supplier_count',
  'invalid_amount_rows',
]);
const HIGHER_IS_BETTER = new Set(['completeness', 'estimated_savings']);

function toneForDelta(key: string, delta: number): 'mint' | 'amber' | 'blue' {
  if (delta === 0) return 'blue';
  if (LOWER_IS_BETTER.has(key)) return delta < 0 ? 'mint' : 'amber';
  if (HIGHER_IS_BETTER.has(key)) return delta > 0 ? 'mint' : 'amber';
  return 'blue';
}

export default function CompareRuns() {
  const [params, setParams] = useSearchParams();
  const runsQ = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const completed = useMemo(
    () =>
      [...(runsQ.data || [])]
        .filter((r) => r.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runsQ.data],
  );

  const [leftId, setLeft] = useState(() => params.get('left') || '');
  const [rightId, setRight] = useState(() => params.get('right') || '');

  const left = completed.some((r) => r.id === leftId) ? leftId : completed[1]?.id || completed[0]?.id || '';
  const right = completed.some((r) => r.id === rightId)
    ? rightId
    : completed.find((r) => r.id !== left)?.id || completed[0]?.id || '';

  const la = useQuery({
    queryKey: ['artifacts', left],
    queryFn: () => api.artifacts(left),
    enabled: Boolean(left),
  });
  const ra = useQuery({
    queryKey: ['artifacts', right],
    queryFn: () => api.artifacts(right),
    enabled: Boolean(right),
  });
  const lKpi = la.data?.find((a) => a.type === 'kpi_table');
  const rKpi = ra.data?.find((a) => a.type === 'kpi_table');
  const lv = useQuery({
    queryKey: ['compare-content', left, lKpi?.id],
    queryFn: () => api.artifactContent(left, lKpi!.id),
    enabled: Boolean(left && lKpi),
  });
  const rv = useQuery({
    queryKey: ['compare-content', right, rKpi?.id],
    queryFn: () => api.artifactContent(right, rKpi!.id),
    enabled: Boolean(right && rKpi),
  });

  const leftAnalysis = lv.data as Analysis | undefined;
  const rightAnalysis = rv.data as Analysis | undefined;
  const metricsLeft: Record<string, number | null> = leftAnalysis?.kpis || {};
  const metricsRight: Record<string, number | null> = rightAnalysis?.kpis || {};

  const rows = useMemo(() => {
    const keys = Object.keys(metricsLeft)
      .filter((k) => safeNum(metricsLeft[k]) !== null && safeNum(metricsRight[k]) !== null)
      .slice(0, 24);
    return keys.map((key) => {
      const a = safeNum(metricsLeft[key])!;
      const b = safeNum(metricsRight[key])!;
      const delta = b - a;
      const relative = a !== 0 ? (100 * delta) / Math.abs(a) : null;
      return { key, a, b, delta, relative };
    });
  }, [metricsLeft, metricsRight]);

  const topMovers = useMemo(
    () =>
      [...rows]
        .filter((r) => r.relative !== null && Math.abs(r.relative) > 0.01)
        .sort((x, y) => Math.abs(y.relative ?? 0) - Math.abs(x.relative ?? 0))
        .slice(0, 3),
    [rows],
  );

  const consistentType = leftAnalysis?.analysis_type === rightAnalysis?.analysis_type;
  const sameCurrency =
    (leftAnalysis?.dataset?.currency || 'USD') === (rightAnalysis?.dataset?.currency || 'USD');
  const idsMatch = left === right;
  const lRun = completed.find((r) => r.id === left);
  const rRun = completed.find((r) => r.id === right);

  function swap() {
    setLeft(right);
    setRight(left);
    setParams({ left: right, right: left }, { replace: true });
  }

  return (
    <div className="page sota-page ux-compare-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <GitCompareArrows size={13} /> DETERMINISTIC RUN DIFF
          </span>
          <h1>Compare runs</h1>
          <p className="sota-head-sub">
            Compare verified Python-calculated KPIs and findings between a baseline and candidate
            investigation—zero model calls required.
          </p>
        </div>
        {completed.length >= 2 && (
          <div className="sota-head-actions">
            <button type="button" className="btn btn-secondary" onClick={swap}>
              <ArrowLeftRight size={15} /> Swap baseline &amp; candidate
            </button>
          </div>
        )}
      </header>

      {runsQ.isLoading ? (
        <Loading />
      ) : runsQ.isError ? (
        <ErrorBox error={runsQ.error} />
      ) : completed.length < 2 ? (
        <Empty
          title="Complete at least two investigations to compare"
          description="Run a second investigation (for example Q3 vs. Q4 procurement or two different departments) to inspect side-by-side deltas."
          action={
            <Link to="/workflows" className="btn btn-primary">
              Open investigations <ArrowRight size={15} />
            </Link>
          }
        />
      ) : (
        <>
          {/* Baseline vs Candidate Selector Cards */}
          <div className="sota-grid-2">
            <section className="sota-card">
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span className="sota-chip">BASELINE (RUN A)</span>
                  {lRun && (
                    <Link
                      to={`/workflows/${encodeURIComponent(left)}`}
                      className="text-action"
                      style={{ fontSize: 12.5 }}
                    >
                      Open run <ArrowUpRight size={13} />
                    </Link>
                  )}
                </div>
                <select
                  aria-label="First analysis"
                  className="sota-select"
                  style={{ width: '100%', padding: '9px 11px', color: 'var(--text)' }}
                  value={left}
                  onChange={(e) => {
                    setLeft(e.target.value);
                    setParams({ left: e.target.value, right }, { replace: true });
                  }}
                >
                  {completed.map((r) => (
                    <option value={r.id} key={r.id}>
                      {r.task.slice(0, 84)}
                    </option>
                  ))}
                </select>
                {lRun && (
                  <small style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                    Completed {new Date(lRun.updated_at).toLocaleString()} · Currency:{' '}
                    {String(leftAnalysis?.dataset?.currency || 'Default')}
                  </small>
                )}
              </div>
            </section>

            <section className="sota-card" style={{ borderColor: 'color-mix(in srgb, var(--accent) 45%, var(--border-soft))' }}>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span className="sota-chip mint">CANDIDATE (RUN B)</span>
                  {rRun && (
                    <Link
                      to={`/workflows/${encodeURIComponent(right)}`}
                      className="text-action"
                      style={{ fontSize: 12.5 }}
                    >
                      Open run <ArrowUpRight size={13} />
                    </Link>
                  )}
                </div>
                <select
                  aria-label="Second analysis"
                  className="sota-select"
                  style={{ width: '100%', padding: '9px 11px', color: 'var(--text)' }}
                  value={right}
                  onChange={(e) => {
                    setRight(e.target.value);
                    setParams({ left, right: e.target.value }, { replace: true });
                  }}
                >
                  {completed.map((r) => (
                    <option value={r.id} key={r.id}>
                      {r.task.slice(0, 84)}
                    </option>
                  ))}
                </select>
                {rRun && (
                  <small style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                    Completed {new Date(rRun.updated_at).toLocaleString()} · Currency:{' '}
                    {String(rightAnalysis?.dataset?.currency || 'Default')}
                  </small>
                )}
              </div>
            </section>
          </div>

          {idsMatch ? (
            <div className="sota-callout warn">
              <Info size={17} />
              <span>Choose two distinct completed investigations above to compute a metric diff.</span>
            </div>
          ) : la.isLoading || ra.isLoading || lv.isLoading || rv.isLoading ? (
            <Loading label="Reconciling saved KPI artifacts…" />
          ) : la.isError || ra.isError || lv.isError || rv.isError ? (
            <ErrorBox error={la.error || ra.error || lv.error || rv.error} />
          ) : (
            <>
              {(!consistentType || !sameCurrency) && (
                <div className="sota-callout warn">
                  <Info size={17} />
                  <span>
                    <strong>Scope mismatch warning:</strong>{' '}
                    {!consistentType && 'These runs used different analysis recipes. '}
                    {!sameCurrency && 'Detected dataset currencies differ. '}
                    Confirm units, date windows, and source filters before interpreting business impact.
                  </span>
                </div>
              )}

              {/* Top 3 Movers */}
              {topMovers.length > 0 && (
                <section className="sota-kpi-grid sota-kpi-grid-3" aria-label="Largest relative shifts">
                  {topMovers.map((m) => {
                    const tone = toneForDelta(m.key, m.delta);
                    return (
                      <article key={m.key} className="sota-kpi">
                        <span className={`sota-kpi-icon ${tone === 'mint' ? '' : tone}`}>
                          {m.delta >= 0 ? <TrendingUp size={18} /> : <TrendingDown size={18} />}
                        </span>
                        <div className="sota-kpi-body">
                          <span className="sota-kpi-label">Top shift · {nice(m.key)}</span>
                          <strong className="sota-kpi-value">
                            {m.relative! > 0 ? '+' : ''}
                            {formatNumber(m.relative, 1)}%
                          </strong>
                          <span className="sota-kpi-meta">
                            {formatNumber(m.a, 2)} → {formatNumber(m.b, 2)}
                          </span>
                        </div>
                      </article>
                    );
                  })}
                </section>
              )}

              {/* Visual Diverging Delta Table */}
              {rows.length ? (
                <section className="sota-card">
                  <div className="sota-card-head">
                    <div>
                      <h2>Verified figures — side-by-side delta</h2>
                      <p>Arithmetic difference between persisted KPI artifacts (polarity-highlighted)</p>
                    </div>
                    <span className="sota-chip">
                      <ShieldCheck size={13} /> {rows.length} shared measures
                    </span>
                  </div>
                  <div className="sota-table-wrap">
                    <table className="sota-table">
                      <thead>
                        <tr>
                          <th>Measure</th>
                          <th>Baseline (A)</th>
                          <th>Candidate (B)</th>
                          <th>Magnitude</th>
                          <th>Change (B − A)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => {
                          const tone = toneForDelta(r.key, r.delta);
                          const pctWidth =
                            r.relative !== null ? Math.min(100, Math.max(4, Math.abs(r.relative))) : 4;
                          return (
                            <tr key={r.key}>
                              <td>
                                <strong>{nice(r.key)}</strong>
                              </td>
                              <td className="sota-mono" style={{ color: 'var(--text-soft)' }}>
                                {formatNumber(r.a, 2)}
                              </td>
                              <td className="sota-mono">
                                <strong>{formatNumber(r.b, 2)}</strong>
                              </td>
                              <td style={{ minWidth: 140 }}>
                                <div className="sota-meter-track">
                                  <div
                                    className={`sota-meter-fill ${tone === 'mint' ? '' : tone}`}
                                    style={{ width: `${r.delta === 0 ? 0 : pctWidth}%` }}
                                  />
                                </div>
                              </td>
                              <td>
                                <span className={`sota-chip sota-mono ${r.delta === 0 ? '' : tone}`}>
                                  {r.delta > 0 ? '+' : ''}
                                  {formatNumber(r.delta, 2)}
                                  {r.relative !== null &&
                                    ` (${r.relative > 0 ? '+' : ''}${formatNumber(r.relative, 1)}%)`}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>
              ) : (
                <Empty
                  title="No shared numerical KPIs"
                  description="The selected runs do not share numeric KPI keys. Inspect their individual reports instead."
                />
              )}

              {/* Narrative Findings Comparison */}
              {((leftAnalysis?.insights?.length ?? 0) > 0 ||
                (rightAnalysis?.insights?.length ?? 0) > 0) && (
                <div className="sota-grid-2">
                  <section className="sota-card">
                    <div className="sota-card-head">
                      <h3>Baseline findings (Run A)</h3>
                    </div>
                    <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {(leftAnalysis?.insights ?? []).slice(0, 4).map((ins, i) => (
                        <div key={i} className="sota-callout" style={{ padding: '9px 12px', fontSize: 12.5 }}>
                          <Sparkles size={14} />
                          <span>{ins}</span>
                        </div>
                      ))}
                    </div>
                  </section>
                  <section className="sota-card">
                    <div className="sota-card-head">
                      <h3>Candidate findings (Run B)</h3>
                    </div>
                    <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {(rightAnalysis?.insights ?? []).slice(0, 4).map((ins, i) => (
                        <div key={i} className="sota-callout" style={{ padding: '9px 12px', fontSize: 12.5 }}>
                          <Sparkles size={14} />
                          <span>{ins}</span>
                        </div>
                      ))}
                    </div>
                  </section>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
