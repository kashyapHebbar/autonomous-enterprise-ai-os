import { filename, sourceName, headline, RunId } from './InvestigationHeader';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  ChartColumn,
  Check,
  ChevronDown,
  Clock3,
  Database,
  FileChartColumn,
  FileSpreadsheet,
  FolderSearch,
  GitBranch,
  GitCompareArrows,
  Layers,
  ListChecks,
  ScanSearch,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import type { Run, GraphNode } from '../types';
import { api } from '../api';
import { ErrorBox, Loading, Status, timeAgo, nice } from './Ui';

const steps: Record<string, [string, typeof Database]> = {
  data_profile: ['Profile data', Database],
  analytics: ['Analyze', ChartColumn],
  investigation: ['Investigate', ScanSearch],
  visualization: ['Visualize', Layers],
  report: ['Report', FileChartColumn],
  evaluation: ['Evaluate', ShieldCheck],
};

function AgentSteps({ nodes }: { nodes: GraphNode[] }) {
  const completed = nodes.filter((node) => node.status === 'completed').length;
  return (
    <section className="run-steps">
      <header>
        <h3>Agent progress</h3>
        <span>
          {nodes.length ? completed + ' of ' + nodes.length + ' complete' : 'Awaiting execution plan'}
        </span>
      </header>
      {nodes.length > 0 && (
        <ol>
          {nodes.map((node) => {
            const [label, Icon] = steps[node.id] ?? [nice(node.agent_type), GitBranch];
            return (
              <li key={node.id} data-state={node.status} title={label + ' · ' + nice(node.status)}>
                <span>
                  <Icon size={18} />
                  {node.status === 'completed' && <Check size={12} />}
                </span>
                <div>
                  {label}
                  <small>{nice(node.status)}</small>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

function Preview({
  run,
  compared,
  onToggleCompare,
}: {
  run: Run;
  compared?: boolean;
  onToggleCompare?: (id: string) => void;
}) {
  const active = ['running', 'queued', 'pending', 'waiting_for_approval'].includes(run.status);
  const options = { refetchInterval: active ? 4000 : (false as const), staleTime: 5000 };
  const graph = useQuery({
    queryKey: ['investigation-preview', run.id, 'steps', run.status],
    queryFn: () => api.graph(run.id),
    ...options,
  });
  const files = useQuery({
    queryKey: ['investigation-preview', run.id, 'files', run.status],
    queryFn: () => api.artifacts(run.id),
    ...options,
  });
  const source = files.data?.find((f) => f.id === run.dataset_artifact_id);
  const file = filename(source);
  const generated = files.data?.filter((item) => item.type !== 'dataset');
  const path = '/workflows/' + encodeURIComponent(run.id);
  return (
    <div className="run-preview">
      {run.error_summary && <ErrorBox error={run.error_summary} />}
      {graph.isLoading ? (
        <Loading label="Loading agent progress…" />
      ) : graph.isError ? (
        <ErrorBox error={graph.error} />
      ) : (
        <AgentSteps nodes={graph.data ?? []} />
      )}
      {files.isError && <ErrorBox error={files.error} />}
      <div className="preview-actions">
        <div>
          {file && (
            <span title="Recorded dataset file">
              <FileSpreadsheet size={15} />
              {file}
            </span>
          )}
          {generated && (
            <span>
              <Layers size={15} />
              {generated.length} {generated.length === 1 ? 'output' : 'outputs'}
            </span>
          )}
          <RunId id={run.id} />
        </div>
        <div>
          {run.status === 'completed' && onToggleCompare && (
            <button
              type="button"
              className={`btn btn-secondary ${compared ? 'is-active' : ''}`}
              aria-pressed={!!compared}
              onClick={() => onToggleCompare(run.id)}
            >
              <GitCompareArrows size={15} />
              {compared ? 'Selected' : 'Compare'}
            </button>
          )}
          {run.status === 'completed' && generated?.some((f) => f.type === 'kpi_table') && (
            <Link className="btn btn-secondary" to={'/visualizations?run=' + encodeURIComponent(run.id)}>
              <ChartColumn size={15} />
              Charts
            </Link>
          )}
          <Link className="btn btn-primary" to={path}>
            {run.status === 'completed'
              ? 'View results'
              : run.status === 'failed'
                ? 'Review failure'
                : run.status === 'waiting_for_approval'
                  ? 'Review approval'
                  : 'Open investigation'}
            <ArrowRight size={15} />
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function RunTable({ runs }: { runs: Run[] }) {
  const [selected, setSelected] = useState<string | null>();
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const expanded = selected === null ? null : (runs.find((run) => run.id === selected)?.id ?? runs[0]?.id);
  const toggleCompare = (id: string) =>
    setCompareIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev.slice(-1), id],
    );
  return (
    <div className="investigation-list">
      {runs.map((run) => {
        const open = expanded === run.id;
        const title = headline(run);
        const Icon =
          run.status === 'completed'
            ? FolderSearch
            : run.status === 'waiting_for_approval'
              ? ListChecks
              : Sparkles;
        return (
          <article key={run.id} className="investigation-record" data-expanded={open}>
            <header>
              <span className="record-icon">
                <Icon size={21} />
              </span>
              <div className="record-text">
                <h3>
                  <Link title={run.task} to={'/workflows/' + encodeURIComponent(run.id)}>
                    {title}
                  </Link>
                </h3>
                <div>
                  <span title={sourceName(run)}>
                    <Database size={14} />
                    {sourceName(run)}
                  </span>
                  <time dateTime={run.updated_at} title={new Date(run.updated_at).toLocaleString()}>
                    <Clock3 size={13} />
                    {timeAgo(run.updated_at)}
                  </time>
                </div>
              </div>
              <Status status={run.status} />
              <button
                type="button"
                aria-label={(open ? 'Collapse ' : 'Preview ') + title}
                aria-expanded={open}
                onClick={() => setSelected(open ? null : run.id)}
              >
                <ChevronDown size={18} />
              </button>
            </header>
            {open && (
              <Preview
                run={run}
                compared={compareIds.includes(run.id)}
                onToggleCompare={toggleCompare}
              />
            )}
          </article>
        );
      })}
      {compareIds.length === 2 && (
        <div className="sota-compare-dock" role="region" aria-label="Compare selected runs">
          <span style={{ fontSize: 13, fontWeight: 560 }}>
            <GitCompareArrows size={16} style={{ verticalAlign: 'middle', marginRight: 7, color: 'var(--accent)' }} />
            2 completed investigations selected for side-by-side diff
          </span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setCompareIds([])}
            >
              Clear
            </button>
            <Link
              className="btn btn-primary"
              to={`/compare?left=${encodeURIComponent(compareIds[0])}&right=${encodeURIComponent(compareIds[1])}`}
            >
              Compare runs <ArrowRight size={14} />
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
