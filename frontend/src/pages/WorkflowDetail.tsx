import InvestigationHeader from '../components/InvestigationHeader';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CircleAlert,
  Clock3,
  Code2,
  Copy,
  Database,
  Download,
  FileJson,
  GitBranch,
  Layers,
  MessageCircle,
  RotateCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../api';
import { useRunStream } from '../hooks/useRunStream';
import { ArtifactExplorer } from '../components/ArtifactExplorer';
import { ExecutionTimeline } from '../components/ExecutionTimeline';
import { AiUsagePanel } from '../components/AiUsagePanel';
import { AskRunPanel } from '../components/AskRunPanel';
import Drawer from '../components/Drawer';
import VerificationPanel from '../components/VerificationPanel';
import ResultsSummary from '../components/ResultsSummary';
import { downloadInvestigationPackage } from '../lib/investigationExport';
import { Empty, ErrorBox, Loading, Panel, Status, nice, timeAgo } from '../components/Ui';
import type { Artifact, GraphNode } from '../types';
import '../components/artifact-explorer.css';

const AnalystCalculationsPanel = lazy(() => import('../components/AnalystCalculationsPanel'));

type DetailTab = 'brief' | 'outputs' | 'execution' | 'logs';
const preferred = ['data_profile', 'analytics', 'investigation', 'visualization', 'report', 'evaluation'];
const agentIcons: Record<string, typeof Database> = {
  data_profile: Database,
  analytics: Code2,
  investigation: Sparkles,
  visualization: Layers,
  report: FileJson,
  evaluation: CheckCircle2,
};
const statusEnd = new Set(['completed', 'failed', 'waiting_for_approval', 'cancelled']);
const displayName: Record<string, string> = {
  data_profile: '1. Data Profiler',
  analytics: '2. Analytics Engine',
  investigation: '3. Risk Investigator',
  visualization: '4. Viz Builder',
  report: '5. Executive Report',
  evaluation: '6. Quality Gate',
};

function InteractiveDag({
  nodes,
  artifacts,
  selectedNodeId,
  onSelectNode,
  onViewOutputs,
  onRetryNode,
  retrying,
}: {
  nodes: GraphNode[];
  artifacts: Artifact[];
  selectedNodeId: string | null;
  onSelectNode: (id: string) => void;
  onViewOutputs: (nodeId: string) => void;
  onRetryNode: (nodeId: string) => void;
  retrying: boolean;
}) {
  const ordered = [...nodes].sort((a, b) => {
    const ia = preferred.indexOf(a.id);
    const ib = preferred.indexOf(b.id);
    return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib);
  });
  const activeNode = ordered.find((n) => n.id === selectedNodeId) ?? ordered[0];
  const nodeArtifacts = activeNode
    ? artifacts.filter((a) => a.producer_node_id === activeNode.id)
    : [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="sota-dag-grid" role="list" aria-label="Agent execution graph">
        {ordered.map((node) => {
          const Icon = agentIcons[node.id] || GitBranch;
          const count = artifacts.filter((a) => a.producer_node_id === node.id).length;
          const duration =
            node.started_at && node.finished_at
              ? Math.max(
                  0,
                  Math.round((+new Date(node.finished_at) - +new Date(node.started_at)) / 1000),
                )
              : null;
          const isSelected = activeNode?.id === node.id;
          return (
            <button
              type="button"
              role="listitem"
              key={node.id}
              onClick={() => onSelectNode(node.id)}
              className={`sota-dag-node ${isSelected ? 'is-selected' : ''}`}
            >
              <div className="sota-dag-node-top">
                <Icon size={16} style={{ color: 'var(--accent)' }} />
                <span className="sota-mono">{duration !== null ? `${duration}s` : '—'}</span>
              </div>
              <strong>{displayName[node.id] || nice(node.agent_type)}</strong>
              <Status status={node.status} />
              <small style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                {count} {count === 1 ? 'output' : 'outputs'}
                {node.retry_count > 0 ? ` · ${node.retry_count} retry` : ''}
              </small>
            </button>
          );
        })}
      </div>

      {activeNode && (
        <div
          style={{
            padding: '16px 18px',
            borderRadius: 14,
            background: 'var(--surface-soft)',
            border: '1px solid var(--border-soft)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 14,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5, minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className="sota-chip mint sota-mono">{activeNode.id}</span>
              <strong style={{ fontSize: 14.5 }}>
                {displayName[activeNode.id] || nice(activeNode.agent_type)}
              </strong>
              <Status status={activeNode.status} />
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
              Agent: <span className="sota-mono">{activeNode.agent_type}</span> · Dependencies:{' '}
              {activeNode.depends_on.length ? activeNode.depends_on.join(', ') : 'entry node'} · Required
              tools:{' '}
              <span className="sota-mono">
                {activeNode.required_tools.length ? activeNode.required_tools.join(', ') : 'read-only'}
              </span>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {activeNode.status === 'failed' && (
              <button
                type="button"
                className="btn btn-secondary"
                disabled={retrying}
                onClick={() => onRetryNode(activeNode.id)}
              >
                <RotateCw size={14} /> Retry failed node
              </button>
            )}
            {nodeArtifacts.length > 0 && (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => onViewOutputs(activeNode.id)}
              >
                Inspect {nodeArtifacts.length}{' '}
                {nodeArtifacts.length === 1 ? 'deliverable' : 'deliverables'} <ArrowRight size={14} />
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default function WorkflowDetail() {
  const { runId = '' } = useParams();
  const id = decodeURIComponent(runId);
  const qc = useQueryClient();

  const [approvalComment, setApprovalComment] = useState('');
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportNotice, setExportNotice] = useState('');
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [copiedTrace, setCopiedTrace] = useState(false);

  const [tab, setTab] = useState<DetailTab>('execution');
  const [focusNode, setFocusNode] = useState<string | null>(null);
  const [selectedDagNode, setSelectedDagNode] = useState<string | null>(null);
  const initializedTab = useRef(false);

  const run = useQuery({
    queryKey: ['run', id],
    queryFn: () => api.run(id),
    refetchInterval: (q) => (statusEnd.has(q.state.data?.status || '') ? false : 1500),
  });
  const { connection, jobs } = useRunStream(id, !statusEnd.has(run.data?.status || ''));
  const graph = useQuery({
    queryKey: ['graph', id],
    queryFn: () => api.graph(id),
    refetchInterval: 4000,
  });
  const events = useQuery({
    queryKey: ['events', id],
    queryFn: () => api.events(id),
    refetchInterval: 5000,
  });
  const executionError = useQuery({
    queryKey: ['execute-error', id],
    queryFn: () => Promise.resolve(qc.getQueryData<string>(['execute-error', id]) || ''),
    enabled: false,
  });

  useEffect(() => {
    document.title = `${run.data?.task?.slice(0, 35) || 'Workflow'} — AEAI OS`;
    return () => {
      document.title = 'Enterprise AI OS — Command Center';
    };
  }, [run.data?.task]);

  useEffect(() => {
    initializedTab.current = false;
    setTab('execution');
    setFocusNode(null);
    setSelectedDagNode(null);
  }, [id]);

  useEffect(() => {
    if (run.data && !initializedTab.current) {
      setTab(run.data.status === 'completed' ? 'brief' : 'execution');
      initializedTab.current = true;
    }
  }, [run.data]);

  const data = run.data;
  const nodes = graph.data || [];
  const artifacts = data?.artifacts || [];
  const evaluations = data?.evaluations || [];
  const completedNodes = nodes.filter((n) => n.status === 'completed').length;
  const waitingNodes = nodes.filter((n) => n.status === 'waiting_for_approval');

  async function decide(nodeId: string, approved: boolean) {
    setSaving(true);
    setActionError(null);
    try {
      await api.approve(id, nodeId, approved, approvalComment);
      await Promise.all([run.refetch(), graph.refetch(), events.refetch()]);
      setApprovalComment('');
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleRetryNode(nodeId: string) {
    setSaving(true);
    setActionError(null);
    try {
      await api.retryNode(id, nodeId);
      await Promise.all([run.refetch(), graph.refetch(), events.refetch()]);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  const viewOutputs = (nodeId: string | null) => {
    setFocusNode(nodeId);
    setTab('outputs');
    requestAnimationFrame(() =>
      document.getElementById('ae-run-output-anchor')?.scrollIntoView({ block: 'start' }),
    );
  };

  return (
    <div className="page sota-page ae-detail-page">
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          flexWrap: 'wrap',
        }}
      >
        <Link to="/workflows" className="back-link" style={{ margin: 0 }}>
          <ArrowLeft size={16} /> Back to investigations
        </Link>
        {data && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {data.artifacts.some(a => a.id === data.dataset_artifact_id &&
              ['upload', 'cloud_snapshot'].includes(String(a.metadata.source)) &&
              ['csv', 'tsv', 'xlsx'].includes(String(a.metadata.format))) && (
              <Link className="btn btn-secondary" to={`/payment-review?run=${encodeURIComponent(data.id)}`}>
                Review payments
              </Link>
            )}
            <span className="sota-chip">
              <span
                className={`live-dot ${connection === 'live' ? '' : 'live-muted'}`}
                style={{ width: 7, height: 7 }}
              />
              {connection === 'live' ? 'Live stream' : 'Synced'}
              {jobs.length ? ` · ${nice(jobs[0].status)}` : ''}
            </span>
            {data.status === 'completed' && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={exporting}
                  onClick={() => {
                    setExporting(true);
                    setExportNotice('');
                    void downloadInvestigationPackage(data)
                      .then((n) => setExportNotice(`Downloaded ${n} files.`))
                      .catch((e) => setExportNotice(e instanceof Error ? e.message : String(e)))
                      .finally(() => setExporting(false));
                  }}
                >
                  <Download size={15} />
                  {exporting ? 'Preparing ZIP…' : 'Export ZIP'}
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setCopilotOpen(true)}
                >
                  <MessageCircle size={15} /> Ask AI Copilot
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {exportNotice && (
        <div role="status" className="sota-callout">
          <CheckCircle2 size={16} />
          <span>{exportNotice}</span>
        </div>
      )}

      {run.isLoading ? (
        <Loading label="Loading investigation…" />
      ) : run.isError ? (
        <ErrorBox error={run.error} />
      ) : (
        data && (
          <>
            <InvestigationHeader run={data} />

            {(executionError.data || qc.getQueryData<string>(['execute-error', id])) && (
              <ErrorBox
                error={executionError.data || qc.getQueryData<string>(['execute-error', id])}
              />
            )}
            {data.error_summary && <ErrorBox error={data.error_summary} />}

            {/* Conditional Top Human Approval Gate */}
            {waitingNodes.length > 0 && (
              <Panel
                title="Human approval required"
                description="A governed tool operation is paused awaiting reviewer authorization"
              >
                <div className="approval-box">
                  <ShieldAlert size={22} />
                  <div className="approval-content">
                    <strong>Review node permissions before continuing</strong>
                    <p>Inspect the paused node and document your approval or denial rationale.</p>
                    <textarea
                      value={approvalComment}
                      onChange={(e) => setApprovalComment(e.target.value)}
                      placeholder="Approval or denial rationale"
                      rows={2}
                    />
                    <div className="approval-actions">
                      {waitingNodes.map((n) => (
                        <div key={n.id} className="approval-actions-inner">
                          <span className="sota-mono">{n.id}</span>
                          <button
                            type="button"
                            className="btn btn-danger"
                            disabled={saving}
                            onClick={() => void decide(n.id, false)}
                          >
                            Deny
                          </button>
                          <button
                            type="button"
                            className="btn btn-primary"
                            disabled={saving}
                            onClick={() => void decide(n.id, true)}
                          >
                            Approve
                          </button>
                        </div>
                      ))}
                    </div>
                    {actionError && <ErrorBox error={actionError} />}
                  </div>
                </div>
              </Panel>
            )}

            {/* Compact 4-Stat Strip */}
            <div className="sota-kpi-grid">
              <div className="sota-kpi">
                <span className="sota-kpi-icon">
                  <GitBranch size={18} />
                </span>
                <div className="sota-kpi-body">
                  <span className="sota-kpi-label">Agents completed</span>
                  <strong className="sota-kpi-value">
                    {completedNodes} / {nodes.length || '—'}
                  </strong>
                </div>
              </div>
              <div className="sota-kpi">
                <span className="sota-kpi-icon blue">
                  <Layers size={18} />
                </span>
                <div className="sota-kpi-body">
                  <span className="sota-kpi-label">Generated deliverables</span>
                  <strong className="sota-kpi-value">
                    {artifacts.filter((a) => a.type !== 'dataset').length}
                  </strong>
                </div>
              </div>
              <div className="sota-kpi">
                <span className="sota-kpi-icon iris">
                  <ShieldCheck size={18} />
                </span>
                <div className="sota-kpi-body">
                  <span className="sota-kpi-label">Quality gates passed</span>
                  <strong className="sota-kpi-value">
                    {evaluations.length
                      ? `${evaluations.filter((e) => e.passed).length} / ${evaluations.length}`
                      : '—'}
                  </strong>
                </div>
              </div>
              <div className="sota-kpi">
                <span className="sota-kpi-icon amber">
                  <Clock3 size={18} />
                </span>
                <div className="sota-kpi-body">
                  <span className="sota-kpi-label">Last activity</span>
                  <strong className="sota-kpi-value">{timeAgo(data.updated_at)}</strong>
                </div>
              </div>
            </div>

            {/* Immediate Top-Level Workspace Tabs */}
            <nav className="sota-tabs" role="tablist" aria-label="Workflow details">
              {(
                [
                  ...(data.status === 'completed'
                    ? ([['brief', 'Executive Brief', evaluations.length]] as Array<
                        [DetailTab, string, number]
                      >)
                    : []),
                  ['outputs', 'Deliverables & Reports', artifacts.length],
                  ['execution', 'Agent DAG & Quality', nodes.length],
                  ['logs', 'Telemetry, Cost & Logs', events.data?.length ?? 0],
                ] as Array<[DetailTab, string, number]>
              ).map(([key, label, count]) => (
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === key}
                  key={key}
                  className={`sota-tab ${tab === key ? 'is-active' : ''}`}
                  onClick={() => setTab(key)}
                >
                  {label}
                  <span className="sota-tab-count">{count}</span>
                </button>
              ))}
            </nav>

            {/* Tab 1: Executive Brief */}
            {tab === 'brief' && data.status === 'completed' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                <ResultsSummary
                  runId={id}
                  artifacts={artifacts}
                  evaluations={evaluations}
                  onOutputs={() => viewOutputs(null)}
                />
                <VerificationPanel runId={id} />
                <div className="sota-callout">
                  <MessageCircle size={18} />
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 12,
                      flexWrap: 'wrap',
                      width: '100%',
                    }}
                  >
                    <span>
                      Want to ask follow-up questions or run a new governed Python aggregation on this
                      dataset?
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setCopilotOpen(true)}
                    >
                      Open AI Copilot Drawer <ArrowRight size={14} />
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* Tab 2: Deliverables & Reports */}
            {tab === 'outputs' && (
              <div id="ae-run-output-anchor">
                <ArtifactExplorer
                  artifacts={artifacts}
                  focusNode={focusNode}
                  onClearFocus={() => setFocusNode(null)}
                />
                {artifacts.length === 0 && data.status === 'queued' && (
                  <Empty
                    title="Your workflow is queued"
                    description="Deliverables will stream in automatically as each agent finishes."
                  />
                )}
              </div>
            )}

            {/* Tab 3: Agent DAG & Quality Gates */}
            {tab === 'execution' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                <section className="sota-card">
                  <div className="sota-card-head">
                    <div>
                      <h2>Interactive agent execution graph</h2>
                      <p>Click any agent node to inspect tool authorization, duration, and outputs</p>
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => {
                        void run.refetch();
                        void graph.refetch();
                        void events.refetch();
                      }}
                    >
                      <RotateCw size={14} /> Refresh
                    </button>
                  </div>
                  <div className="sota-card-body">
                    {graph.isError ? (
                      <ErrorBox error={graph.error} />
                    ) : nodes.length ? (
                      <InteractiveDag
                        nodes={nodes}
                        artifacts={artifacts}
                        selectedNodeId={selectedDagNode}
                        onSelectNode={setSelectedDagNode}
                        onViewOutputs={viewOutputs}
                        onRetryNode={(nodeId) => void handleRetryNode(nodeId)}
                        retrying={saving}
                      />
                    ) : (
                      <div className="loading">
                        <Clock3 size={18} /> Waiting for the planner agent to register the execution
                        graph…
                      </div>
                    )}
                    {actionError && <ErrorBox error={actionError} />}
                  </div>
                </section>

                <section className="sota-card">
                  <div className="sota-card-head">
                    <div>
                      <h2>Deterministic evaluation &amp; trace</h2>
                      <p>Automated reconciliation rubrics and OpenTelemetry correlation</p>
                    </div>
                    {data.trace_id && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => {
                          void navigator.clipboard?.writeText(data.trace_id || '');
                          setCopiedTrace(true);
                          window.setTimeout(() => setCopiedTrace(false), 2000);
                        }}
                      >
                        <Copy size={14} /> {copiedTrace ? 'Copied trace ID' : 'Copy trace ID'}
                      </button>
                    )}
                  </div>
                  <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <div className="info-pair" style={{ padding: 0 }}>
                      <span>OpenTelemetry Trace ID</span>
                      <code className="sota-mono">{data.trace_id || 'Not available'}</code>
                    </div>
                    {evaluations.length ? (
                      evaluations.map((e) => (
                        <div className="evaluation-item" key={e.id}>
                          <div className="evaluation-top">
                            <strong>Evaluation rubric score: {Math.round(e.score * 100)}%</strong>
                            <Status status={e.passed ? 'completed' : 'failed'} />
                          </div>
                          <div className="sota-grid-2" style={{ marginTop: 8, gap: 8 }}>
                            {e.checks.map((check, i) => (
                              <div key={`${String(check.name)}-${i}`} className="evaluation-check">
                                {check.passed ? (
                                  <CheckCircle2 size={15} className="text-good" />
                                ) : (
                                  <CircleAlert size={15} className="text-bad" />
                                )}
                                {nice(check.name || `Check ${i + 1}`)}
                              </div>
                            ))}
                          </div>
                        </div>
                      ))
                    ) : (
                      <p className="subtle-copy" style={{ margin: 0 }}>
                        Evaluation checks will appear here as soon as the evaluation agent completes.
                      </p>
                    )}
                  </div>
                </section>
              </div>
            )}

            {/* Tab 4: Telemetry, AI Cost & Event Timeline */}
            {tab === 'logs' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                <AiUsagePanel events={events.data ?? []} />
                {events.isError ? (
                  <ErrorBox error={events.error} />
                ) : events.isLoading ? (
                  <Loading label="Loading execution telemetry…" />
                ) : (
                  <ExecutionTimeline
                    events={events.data ?? []}
                    nodes={nodes}
                    artifacts={artifacts}
                    onViewOutputs={viewOutputs}
                  />
                )}
              </div>
            )}

            {/* Docked Slide-Over AI Copilot Drawer */}
            {copilotOpen && (
              <Drawer
                wide
                title="AI Analyst Copilot"
                subtitle="Ask grounded questions about saved evidence or run a new AST-guarded Python calculation."
                onClose={() => setCopilotOpen(false)}
              >
                <AskRunPanel
                  runId={id}
                  onViewEvidence={() => {
                    setCopilotOpen(false);
                    setTab('outputs');
                  }}
                />
                <Suspense fallback={<div className="panel">Loading calculation sandbox…</div>}>
                  <AnalystCalculationsPanel runId={id} />
                </Suspense>
              </Drawer>
            )}
          </>
        )
      )}
    </div>
  );
}
