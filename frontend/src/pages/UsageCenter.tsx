import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowUpRight,
  BrainCircuit,
  CheckCircle2,
  ExternalLink,
  Gauge,
  RefreshCw,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, formatNumber } from '../components/Ui';

const usd = (n: number) => `$${(Number.isFinite(n) ? n : 0).toFixed(5)}`;

export default function UsageCenter() {
  const usageQ = useQuery({
    queryKey: ['usage-summary'],
    queryFn: api.usageSummary,
    refetchInterval: 15000,
  });

  const data = usageQ.data;
  const totals = data?.totals ?? {
    calls: 0,
    completed: 0,
    blocked: 0,
    failed: 0,
    input_tokens: 0,
    output_tokens: 0,
    estimated_cost_usd: 0,
  };
  const rows = data?.runs ?? [];
  const monthlyBudget = data?.ledger?.monthly_budget_usd ?? 4.5;
  const monthlyBooked = data?.ledger?.booked_usd ?? totals.estimated_cost_usd;
  const budgetPct = monthlyBudget > 0 ? Math.min(100, (monthlyBooked / monthlyBudget) * 100) : 0;

  return (
    <div className="page sota-page ux-usage-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Wallet size={13} /> AI FINOPS &amp; BUDGET GUARDRAILS
          </span>
          <h1>AI FinOps &amp; usage</h1>
          <p className="sota-head-sub">
            Audit recorded model token consumption, budget headroom, and zero-cost deterministic Python
            executions via a single server-aggregated ledger endpoint.
          </p>
        </div>
        <div className="sota-head-actions">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={usageQ.isFetching}
            onClick={() => void usageQ.refetch()}
          >
            <RefreshCw size={14} className={usageQ.isFetching ? 'spin' : ''} /> Refresh
          </button>
          <a
            className="btn btn-secondary"
            target="_blank"
            rel="noreferrer"
            href="https://huggingface.co/settings/billing"
          >
            Provider billing <ExternalLink size={14} />
          </a>
        </div>
      </header>

      <section className="sota-kpi-grid" aria-label="AI usage summary">
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <Wallet size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Estimated model cost</span>
            <strong className="sota-kpi-value">{usd(totals.estimated_cost_usd)}</strong>
            <span className="sota-kpi-meta">Across {rows.length} usage-tracked runs</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <BrainCircuit size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Model calls recorded</span>
            <strong className="sota-kpi-value">{formatNumber(totals.calls)}</strong>
            <span className="sota-kpi-meta">
              {formatNumber(totals.completed)} succeeded · {formatNumber(totals.blocked)} budget-blocked
            </span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <Activity size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Tokens accounted</span>
            <strong className="sota-kpi-value">
              {formatNumber(totals.input_tokens + totals.output_tokens)}
            </strong>
            <span className="sota-kpi-meta">
              {formatNumber(totals.input_tokens)} in · {formatNumber(totals.output_tokens)} out
            </span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <Gauge size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Zero-LLM deterministic runs</span>
            <strong className="sota-kpi-value">{data?.zero_llm_runs ?? 0}</strong>
            <span className="sota-kpi-meta">Out of latest {data?.runs_sampled ?? 0} investigations</span>
          </div>
        </article>
      </section>

      <div className="sota-grid-2">
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Monthly app-side budget guardrail</h2>
              <p>Conservative local ledger check enforced before each inference request</p>
            </div>
            <span className="sota-chip mint">{data?.ledger?.month || 'Current window'}</span>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
              <strong className="sota-mono" style={{ fontSize: 22 }}>
                {usd(monthlyBooked)}
              </strong>
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                of ${monthlyBudget.toFixed(2)} monthly cap ({budgetPct.toFixed(1)}%)
              </span>
            </div>
            <div className="sota-meter-track" style={{ height: 10 }}>
              <div
                className={`sota-meter-fill ${budgetPct >= 80 ? 'amber' : ''}`}
                style={{ width: `${Math.max(1, budgetPct)}%` }}
              />
            </div>
            <small style={{ color: 'var(--text-muted)', fontSize: 12 }}>
              Includes workflow briefings, grounded Q&amp;A, and analyst follow-up calculations. Provider
              billing remains authoritative.
            </small>
          </div>
        </section>

        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Active cost-control architecture</h2>
              <p>Why AEAI OS keeps inference spending near zero by default</p>
            </div>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            <div className="sota-callout" style={{ padding: '9px 12px', fontSize: 12.5 }}>
              <ShieldCheck size={16} />
              <span>
                <strong>Per-workflow call &amp; USD limits:</strong> Enforces max calls (default 3) and
                per-run USD ceiling ($0.05) inside the LLM gateway.
              </span>
            </div>
            <div className="sota-callout" style={{ padding: '9px 12px', fontSize: 12.5 }}>
              <CheckCircle2 size={16} />
              <span>
                <strong>Deterministic Python core:</strong> KPI calculations, anomaly scoring, Visualization
                Studio, Compare Runs, and Streaming Scale Lab consume $0.00 in LLM credits.
              </span>
            </div>
          </div>
        </section>
      </div>

      <section className="sota-card">
        <div className="sota-card-head">
          <div>
            <h2>Per-investigation usage ledger</h2>
            <p>Aggregated server-side across briefing, Q&amp;A, and calculation telemetry events</p>
          </div>
        </div>
        <div className="sota-card-body">
          {usageQ.isLoading ? (
            <Loading label="Reading aggregated usage ledger…" />
          ) : usageQ.isError ? (
            <ErrorBox error={usageQ.error} />
          ) : rows.length ? (
            <div className="sota-table-wrap">
              <table className="sota-table">
                <thead>
                  <tr>
                    <th>Investigation</th>
                    <th>Calls</th>
                    <th>Input / Output Tokens</th>
                    <th>Estimated Cost</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((x) => (
                    <tr key={x.run_id}>
                      <td>
                        <strong style={{ display: 'block' }}>{x.task.split('\n')[0]}</strong>
                        <small style={{ color: 'var(--text-muted)' }}>
                          {new Date(x.updated_at).toLocaleString()}
                        </small>
                      </td>
                      <td className="sota-mono">
                        {x.model_calls}
                        {x.model_calls_blocked ? ` (${x.model_calls_blocked} blocked)` : ''}
                      </td>
                      <td className="sota-mono">
                        {formatNumber(x.estimated_input_units)} in ·{' '}
                        {formatNumber(x.estimated_output_units)} out
                      </td>
                      <td>
                        <span className="sota-chip mint sota-mono">{usd(x.estimated_cost_usd)}</span>
                      </td>
                      <td>
                        <Link className="text-action" to={`/workflows/${encodeURIComponent(x.run_id)}`}>
                          Telemetry <ArrowUpRight size={13} />
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty
              title="No LLM usage events recorded yet"
              description="Runs executed in deterministic Python mode consume zero model tokens. Usage summaries appear here automatically when AI briefing or Q&A is enabled."
            />
          )}
        </div>
      </section>
    </div>
  );
}
