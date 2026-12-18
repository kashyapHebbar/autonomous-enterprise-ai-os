import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock3,
  FileText,
  GitBranch,
  Server,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api';
import {
  ErrorBox,
  Loading,
  Metric,
  PageHeader,
  Panel,
  Refresh,
  Status,
  nice,
  formatNumber,
} from '../components/Ui';
function parseMetrics(text: string): Record<string, number> {
  const result: Record<string, number> = {};
  for (const line of text.split('\n')) {
    if (!line || line.startsWith('#')) continue;
    const match = line.match(/^([a-zA-Z_:][\w:]*)\s+([-+\d.eE]+)$/);
    if (match) result[match[1]] = Number(match[2]);
  }
  return result;
}
export default function Observability() {
  const metrics = useQuery({ queryKey: ['metrics'], queryFn: api.metrics, refetchInterval: 15000 });
  const health = useQuery({ queryKey: ['health'], queryFn: api.health, refetchInterval: 30000 });
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 10000 });
  const parsed = parseMetrics(metrics.data || '');
  const all = runs.data || [];
  return (
    <div className="page">
      <PageHeader
        eyebrow="PLATFORM OPERATIONS"
        title="Observability"
        description="Operational statistics and raw monitoring data from the running backend."
        action={
          <Refresh
            onClick={() => {
              void metrics.refetch();
              void health.refetch();
              void runs.refetch();
            }}
            loading={metrics.isFetching}
          />
        }
      />
      <div className="metrics-grid">
        <Metric
          label="Tracked runs"
          value={formatNumber(parsed.aeai_runs_total ?? all.length)}
          icon={<GitBranch size={18} />}
        />
        <Metric
          label="Completed runs"
          value={all.filter((r) => r.status === 'completed').length}
          icon={<CheckCircle2 size={18} />}
        />
        <Metric
          label="Failed runs"
          value={all.filter((r) => r.status === 'failed').length}
          icon={<AlertTriangle size={18} />}
        />
        <Metric
          label="Evaluations"
          value={formatNumber(parsed.aeai_evaluations_total)}
          icon={<ShieldAlert size={18} />}
        />
      </div>
      <div className="two-columns">
        <Panel title="Service status" description="FastAPI /health endpoint">
          {health.isLoading ? (
            <Loading />
          ) : health.isError ? (
            <ErrorBox error={health.error} />
          ) : (
            <div className="service-health">
              <div className="service-health-banner">
                <div className="health-icon">
                  <Server size={22} />
                </div>
                <div>
                  <strong>FastAPI · {nice(health.data?.environment)}</strong>
                  <p>Service configuration and availability</p>
                </div>
                <Status status={health.data?.status ?? 'unknown'} />
              </div>
              {health.data?.components.map((item) => (
                <div key={item.name} className="info-pair">
                  <span>
                    {item.name === 'api' ? 'API' : nice(item.name)}
                    {item.count !== undefined && item.count !== null
                      ? ' (' + item.count + ')'
                      : item.backend || item.mode
                        ? ' · ' + nice(item.backend || item.mode)
                        : ''}
                  </span>
                  <Status status={item.status} />
                </div>
              ))}
            </div>
          )}
        </Panel>
        <Panel title="Workflow health" description="Current repository status distribution">
          <div className="status-bars">
            {(['completed', 'running', 'pending', 'queued', 'waiting_for_approval', 'failed'] as const).map(
              (s) => {
                const count = all.filter((r) => r.status === s).length;
                return (
                  <div className="status-bar-row" key={s}>
                    <span>{s.replaceAll('_', ' ')}</span>
                    <div>
                      <i
                        style={{
                          width: `${all.length ? Math.max(count ? 2 : 0, (100 * count) / all.length) : 0}%`,
                        }}
                        className={`bar-color-${s}`}
                      />
                    </div>
                    <strong>{count}</strong>
                  </div>
                );
              },
            )}
          </div>
          <div className="subtle-copy" style={{ marginTop: 18 }}>
            <Clock3 size={14} /> Workflow counts refresh every 10 seconds.
          </div>
        </Panel>
      </div>
      <Panel
        title="Prometheus metrics"
        description="Raw text emitted by your existing monitoring endpoint"
        action={
          <span className="count-chip">
            <Activity size={13} /> Live source
          </span>
        }
      >
        {metrics.isLoading ? (
          <Loading />
        ) : metrics.isError ? (
          <ErrorBox error={metrics.error} />
        ) : (
          <pre className="metric-code">{metrics.data || 'No metrics available.'}</pre>
        )}
      </Panel>
      <div className="inline-notice">
        <FileText size={17} /> Current metrics are reconstructed from repository records. Production-grade
        latency counters and SLO reporting need further validation before being used as formal service
        targets.
      </div>
    </div>
  );
}
