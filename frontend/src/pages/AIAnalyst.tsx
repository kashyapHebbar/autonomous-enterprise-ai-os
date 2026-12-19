import { lazy, Suspense, useMemo, useState } from 'react';
import '../upgrade10.css';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  ArrowUpRight,
  Code2,
  Database,
  MessageCircle,
  ShieldCheck,
  Sparkles,
  Wallet,
} from 'lucide-react';
import { api } from '../api';
import { AskRunPanel } from '../components/AskRunPanel';
import { Empty, ErrorBox, Loading, formatNumber, nice } from '../components/Ui';
import type { Analysis } from '../types';

const AnalystCalculationsPanel = lazy(() => import('../components/AnalystCalculationsPanel'));

type CopilotMode = 'qa' | 'calc' | 'both';

export default function AIAnalyst() {
  const navigate = useNavigate();
  const {
    data: runs = [],
    isLoading,
    isError,
    error,
  } = useQuery({ queryKey: ['runs'], queryFn: api.runs });

  const completed = useMemo(
    () =>
      [...runs]
        .filter((r) => r.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runs],
  );
  const [selected, setSelected] = useState('');
  const [mode, setMode] = useState<CopilotMode>('qa');
  const id = selected || completed[0]?.id || '';
  const active = completed.find((r) => r.id === id);

  const artifacts = useQuery({
    queryKey: ['artifacts', id],
    queryFn: () => api.artifacts(id),
    enabled: !!id,
  });
  const kpiArtifact = artifacts.data?.find((a) => a.type === 'kpi_table');
  const kpiContent = useQuery({
    queryKey: ['analyst-context', id, kpiArtifact?.id],
    queryFn: () => api.artifactContent(id, kpiArtifact!.id),
    enabled: !!id && !!kpiArtifact,
  });
  const analysis = kpiContent.data as Analysis | undefined;
  const topKpis = useMemo(
    () =>
      Object.entries(analysis?.kpis || {})
        .filter(([, v]) => typeof v === 'number' && Number.isFinite(v))
        .slice(0, 6),
    [analysis?.kpis],
  );

  return (
    <div className="page sota-page ux-analyst-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <MessageCircle size={13} /> EVIDENCE-GROUNDED AI COPILOT
          </span>
          <h1>AI Analyst Copilot</h1>
          <p className="sota-head-sub">
            Ask grounded questions over persisted findings or run a new AST-guarded Python calculation—zero
            background LLM calls happen until you submit.
          </p>
        </div>
        <div className="sota-head-actions">
          {completed.length > 0 && (
            <label className="sota-select">
              <Database size={15} />
              <select
                aria-label="Choose completed analysis"
                value={id}
                onChange={(e) => setSelected(e.target.value)}
              >
                {completed.map((r) => (
                  <option value={r.id} key={r.id}>
                    {r.task.slice(0, 72)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {id && (
            <Link className="btn btn-secondary" to={`/workflows/${encodeURIComponent(id)}`}>
              Source run <ArrowUpRight size={14} />
            </Link>
          )}
        </div>
      </header>

      {isLoading ? (
        <Loading />
      ) : isError ? (
        <ErrorBox error={error} />
      ) : !id ? (
        <Empty
          title="No completed investigation yet"
          description="Complete an investigation first so the AI Analyst has verified evidence and schema artifacts to ground its answers."
          action={
            <Link to="/workflows" className="btn btn-primary">
              Start an investigation <ArrowRight size={15} />
            </Link>
          }
        />
      ) : (
        <>
          {/* Mode Tabs */}
          <div className="sota-tabs" role="tablist" aria-label="Copilot modes">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'qa'}
              className={`sota-tab ${mode === 'qa' ? 'is-active' : ''}`}
              onClick={() => setMode('qa')}
            >
              <MessageCircle size={15} /> Grounded Evidence Q&amp;A
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'calc'}
              className={`sota-tab ${mode === 'calc' ? 'is-active' : ''}`}
              onClick={() => setMode('calc')}
            >
              <Code2 size={15} /> New Python Calculation
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'both'}
              className={`sota-tab ${mode === 'both' ? 'is-active' : ''}`}
              onClick={() => setMode('both')}
            >
              <Sparkles size={15} /> Split View (Both Tools)
            </button>
          </div>

          <div className="sota-split-wide-left">
            {/* Main Copilot Workbench */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
              {(mode === 'qa' || mode === 'both') && (
                <AskRunPanel
                  key={`qa-${id}`}
                  runId={id}
                  onViewEvidence={() => navigate(`/workflows/${encodeURIComponent(id)}`)}
                />
              )}
              {(mode === 'calc' || mode === 'both') && (
                <Suspense fallback={<div className="panel">Loading calculation sandbox…</div>}>
                  <AnalystCalculationsPanel key={`tools-${id}`} runId={id} />
                </Suspense>
              )}
            </div>

            {/* Right Rail: Pinned Verified Context & Cost Guardrails */}
            <aside style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
              <section className="sota-card">
                <div className="sota-card-head">
                  <div>
                    <h2>Pinned evidence snapshot</h2>
                    <p>Verified KPI baseline for the selected run</p>
                  </div>
                  <span className="sota-chip mint">Reconciled</span>
                </div>
                <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {active && (
                    <p style={{ margin: 0, fontSize: 13, fontWeight: 560, color: 'var(--text)' }}>
                      {active.task.split('\n')[0]}
                    </p>
                  )}
                  {topKpis.length ? (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                      {topKpis.map(([k, v]) => (
                        <div
                          key={k}
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            gap: 8,
                            padding: '7px 10px',
                            borderRadius: 8,
                            background: 'var(--surface-soft)',
                            border: '1px solid var(--border-soft)',
                            fontSize: 12.5,
                          }}
                        >
                          <span style={{ color: 'var(--text-soft)' }}>{nice(k)}</span>
                          <strong className="sota-mono">{formatNumber(v as number, 2)}</strong>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <small style={{ color: 'var(--text-muted)' }}>
                      Select a run with a saved KPI artifact to preview baseline numbers here.
                    </small>
                  )}
                  {analysis?.insights?.[0] && (
                    <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                      <Sparkles size={15} />
                      <span>{analysis.insights[0]}</span>
                    </div>
                  )}
                </div>
              </section>

              <section className="sota-card">
                <div className="sota-card-head">
                  <div>
                    <h3>Governance &amp; cost guardrails</h3>
                  </div>
                </div>
                <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                    <ShieldCheck size={16} />
                    <span>
                      <strong>Zero hallucinated math:</strong> Grounded Q&amp;A cites persisted KPI facts;
                      Python calculations run deterministic read-only aggregations before generating
                      commentary.
                    </span>
                  </div>
                  <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                    <Wallet size={16} />
                    <span>
                      Each submitted prompt may use at most 1 Hugging Face call under your workflow budget
                      cap. <Link to="/usage">View AI FinOps →</Link>
                    </span>
                  </div>
                </div>
              </section>
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
