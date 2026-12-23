import { lazy, Suspense, useMemo, useState } from 'react';
import '../upgrade10.css';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRight,
  ArrowUpRight,
  Code2,
  Cpu,
  Database,
  MessageCircle,
  Radio,
  ShieldCheck,
  Sparkles,
  Terminal,
  Wallet,
} from 'lucide-react';
import { api } from '../api';
import { AskRunPanel } from '../components/AskRunPanel';
import Dropdown, { type DropdownOption } from '../components/Dropdown';
import { useSession } from '../components/SessionGate';
import { Empty, ErrorBox, Loading, formatNumber, nice, timeAgo } from '../components/Ui';
import type { Analysis } from '../types';

const AnalystCalculationsPanel = lazy(() => import('../components/AnalystCalculationsPanel'));
const SqlAnalystPanel = lazy(() => import('../components/SqlAnalystPanel'));

type CopilotMode = 'qa' | 'sql' | 'calc' | 'both';

export default function AIAnalyst() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { user, accounts } = useSession();
  const canAdmin = !accounts || user.permissions.includes('administer');

  const {
    data: runs = [],
    isLoading,
    isError,
    error,
  } = useQuery({ queryKey: ['runs'], queryFn: api.runs });

  const llmStatus = useQuery({
    queryKey: ['llm-providers'],
    queryFn: api.llmProviders,
    retry: false,
  });

  const completed = useMemo(
    () =>
      [...runs]
        .filter((r) => r.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runs],
  );
  const [selected, setSelected] = useState('');
  const [mode, setMode] = useState<CopilotMode>('qa');
  const [selectedRoute, setSelectedRoute] = useState('');

  const id = selected || completed[0]?.id || '';
  const active = completed.find((r) => r.id === id);

  const defaultRoute = llmStatus.data
    ? `${llmStatus.data.active_provider}::${llmStatus.data.active_model}`
    : 'huggingface::Qwen/Qwen3-32B';
  const activeRoute = selectedRoute || defaultRoute;
  const [activeProvider, activeModel] = activeRoute.split('::');

  const modelOptions = useMemo<DropdownOption[]>(() => {
    const providers = llmStatus.data?.providers ?? [];
    const out: DropdownOption[] = [];
    for (const p of providers) {
      for (const m of p.models) {
        out.push({
          value: `${p.id}::${m}`,
          label: `${p.vendor} · ${m}`,
          description: p.description,
          badge: p.local_vpc ? 'Local VPC' : p.configured ? 'Configured' : `Set ${p.env_keys[0]}`,
          badgeTone: p.configured ? 'mint' : p.local_vpc ? 'blue' : 'amber',
          group: p.name,
        });
      }
    }
    return out;
  }, [llmStatus.data]);

  async function handleModelRouteChange(nextRoute: string) {
    setSelectedRoute(nextRoute);
    const [prov, mod] = nextRoute.split('::');
    if (canAdmin && prov && mod) {
      try {
        await api.updateLlmRuntimeConfig({ provider: prov, model: mod });
        await qc.invalidateQueries({ queryKey: ['llm-providers'] });
      } catch {
        // Per-request override still applies even for non-admin sessions
      }
    }
  }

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
            <Radio size={13} /> MULTI-PROVIDER STREAMING AI COPILOT
          </span>
          <h1>AI Analyst Copilot</h1>
          <p className="sota-head-sub">
            Stream grounded answers over SSE, synthesize AST-verified DuckDB SQL on 1M+ rows, and
            route across OpenAI, Anthropic, Gemini, Azure OpenAI, Hugging Face, or local Ollama.
          </p>
        </div>
        <div className="sota-head-actions">
          {modelOptions.length > 0 && (
            <Dropdown
              icon={<Cpu size={15} />}
              prefix="Model"
              ariaLabel="Choose LLM provider and model"
              searchPlaceholder="Search OpenAI, Claude, Gemini, Qwen, Ollama…"
              maxWidth={310}
              value={activeRoute}
              onChange={(val) => void handleModelRouteChange(val)}
              options={modelOptions}
            />
          )}
          {completed.length > 0 && (
            <Dropdown
              icon={<Database size={15} />}
              ariaLabel="Choose completed analysis"
              searchPlaceholder="Search completed workflow runs…"
              maxWidth={320}
              value={id}
              onChange={(val) => setSelected(val)}
              options={completed.map((r) => ({
                value: r.id,
                label: r.task.slice(0, 72),
                description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
                badge: 'Completed',
                badgeTone: 'mint',
              }))}
            />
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
              aria-selected={mode === 'sql'}
              className={`sota-tab ${mode === 'sql' ? 'is-active' : ''}`}
              onClick={() => setMode('sql')}
            >
              <Terminal size={15} /> DuckDB &amp; Governed SQL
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
              <Sparkles size={15} /> Split View (All Tools)
            </button>
          </div>

          <div className="sota-split-wide-left">
            {/* Main Copilot Workbench */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
              {(mode === 'qa' || mode === 'both') && (
                <AskRunPanel
                  key={`qa-${id}`}
                  runId={id}
                  provider={activeProvider}
                  model={activeModel}
                  onViewEvidence={() => navigate(`/workflows/${encodeURIComponent(id)}`)}
                />
              )}
              {(mode === 'sql' || mode === 'both') && (
                <Suspense fallback={<div className="panel">Loading DuckDB SQL Studio…</div>}>
                  <SqlAnalystPanel
                    key={`sql-${id}`}
                    runId={id}
                    provider={activeProvider}
                    model={activeModel}
                  />
                </Suspense>
              )}
              {(mode === 'calc' || mode === 'both') && (
                <Suspense fallback={<div className="panel">Loading calculation sandbox…</div>}>
                  <AnalystCalculationsPanel key={`tools-${id}`} runId={id} />
                </Suspense>
              )}
            </div>

            {/* Right Rail: Pinned Verified Context, Multi-Provider Router & Cost Guardrails */}
            <aside style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
              <section className="sota-card">
                <div className="sota-card-head">
                  <div>
                    <h2>Multi-provider LLM router</h2>
                    <p>Active model route, retry backoff &amp; SSE status</p>
                  </div>
                  <span className="sota-chip mint">
                    <Radio size={12} /> SSE Ready
                  </span>
                </div>
                <div
                  className="sota-card-body"
                  style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      padding: '8px 10px',
                      borderRadius: 9,
                      background: 'var(--surface-soft)',
                      border: '1px solid var(--border-soft)',
                      fontSize: 12.5,
                    }}
                  >
                    <span style={{ color: 'var(--text-soft)' }}>Active route</span>
                    <strong className="sota-mono">
                      {activeProvider}:{activeModel}
                    </strong>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {(llmStatus.data?.providers ?? []).map((p) => (
                      <span
                        key={p.id}
                        className={`sota-chip ${p.configured ? 'mint' : p.local_vpc ? 'blue' : ''}`}
                        title={p.description}
                      >
                        {p.vendor} · {p.configured ? 'Ready' : 'Env key'}
                      </span>
                    ))}
                  </div>
                  <small style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>
                    Circuit breaker: up to {llmStatus.data?.max_retries ?? 2} automatic exponential
                    backoff retries on transient 429/503 responses.
                  </small>
                </div>
              </section>

              <section className="sota-card">
                <div className="sota-card-head">
                  <div>
                    <h2>Pinned evidence snapshot</h2>
                    <p>Verified KPI baseline for the selected run</p>
                  </div>
                  <span className="sota-chip mint">Reconciled</span>
                </div>
                <div
                  className="sota-card-body"
                  style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
                >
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
                <div
                  className="sota-card-body"
                  style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
                >
                  <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                    <ShieldCheck size={16} />
                    <span>
                      <strong>Zero hallucinated math:</strong> Grounded Q&amp;A cites persisted KPI
                      facts; DuckDB SQL Studio enforces <code className="sota-mono">sqlglot</code>{' '}
                      read-only AST verification.
                    </span>
                  </div>
                  <div className="sota-callout" style={{ padding: '10px 12px', fontSize: 12.5 }}>
                    <Wallet size={16} />
                    <span>
                      Every provider call reserves against your shared FinOps ledger before dispatch.{' '}
                      <Link to="/usage">View AI FinOps →</Link>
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
