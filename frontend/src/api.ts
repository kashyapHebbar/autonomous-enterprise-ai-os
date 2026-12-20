import type { RiskScreeningJob } from './risk-types';
import type { ScalableSummary } from './scaling-types';
import type { AgentEvent, AgentRegistration, Analysis, Artifact, Connector, ConnectorBrowse, ConnectorHealth, ConnectorInstallation, ConnectorPreview, CredentialProfile, DataSource, Evaluation, GraphNode, Investigation, InvestigationSummary, LlmProvidersStatusResponse, PolicyRegistry, Run, RunDetail, RunQuestion, AnalystCalculation, SqlAnalystCalculation, SseStreamPacket, UserSession, WorkflowJob, IntelligenceOverview, WorkspaceHealth, VisualizationCube, Monitor, MonitorAlert, MonitoringSummary, MonitorExecution, OperationsStatus, PerformanceSummary, RunVerification, UsageSummaryResponse } from './types';

export class ApiError extends Error { constructor(message: string, readonly status: number) { super(message); this.name = 'ApiError'; } }
function humanError(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map(humanError).join('; ');
  if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>;
    return humanError(d.message ?? d.msg ?? JSON.stringify(detail));
  }
  return detail ? String(detail) : 'Request failed';
}
let identity:string|null=null;
export function setIdentity(id:string|null){identity=id}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers=new Headers(init.headers);
  headers.set('X-AEAI-Client','workspace');
  if(identity&&/^[a-zA-Z0-9_.@-]+$/.test(identity))headers.set('X-AEAI-User',identity);
  const response = await fetch(path, { credentials: 'same-origin', ...init,headers });
  if(response.status===401&&identity&&!['/auth/login','/auth/register'].includes(path))window.dispatchEvent(new Event('aeai:expired'));
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => undefined);
    const detail = payload && typeof payload === 'object' && 'detail' in payload ? (payload as {detail: unknown}).detail : payload;
    throw new ApiError(humanError(detail) || `HTTP ${response.status}`, response.status);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get('content-type') || '';
  return contentType.includes('application/json') ? response.json() as Promise<T> : response.text() as Promise<T>;
}
const json = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const enc = encodeURIComponent;

export async function postSseStream<T>(
  path: string,
  body: unknown,
  onPacket: (pkt: SseStreamPacket<T>) => void,
): Promise<T> {
  const headers = new Headers({ 'Content-Type': 'application/json', 'X-AEAI-Client': 'workspace' });
  if (identity && /^[a-zA-Z0-9_.@-]+$/.test(identity)) headers.set('X-AEAI-User', identity);
  const response = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => undefined);
    const detail =
      payload && typeof payload === 'object' && 'detail' in payload
        ? (payload as { detail: unknown }).detail
        : payload;
    throw new ApiError(humanError(detail) || `HTTP ${response.status}`, response.status);
  }
  if (!response.body) throw new ApiError('Streaming body unavailable', 502);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let completedRecord: T | null = null;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line.startsWith('data:')) continue;
      const dataText = line.slice(5).trim();
      if (!dataText) continue;
      const pkt = JSON.parse(dataText) as SseStreamPacket<T>;
      onPacket(pkt);
      if (pkt.type === 'error') {
        throw new ApiError(pkt.detail, 502);
      }
      if (pkt.type === 'complete') {
        completedRecord = pkt.record;
      }
    }
  }
  if (!completedRecord) {
    throw new ApiError('Stream ended before completion record arrived.', 502);
  }
  return completedRecord;
}

export const api = {
  llmProviders: () => request<LlmProvidersStatusResponse>('/llm/providers'),
  updateLlmRuntimeConfig: (payload: {provider?: string; model?: string; fallback_provider?: string; fallback_model?: string}) => request<LlmProvidersStatusResponse>('/llm/runtime-config', json(payload)),
  authMode:()=>request<{mode:string}>('/auth/mode'),
  signIn:(register:boolean,body:unknown)=>request(register?'/auth/register':'/auth/login',json(body)),
  signOut:()=>request('/auth/logout',{method:'POST'}),
  invite:()=>request<{invitation:string}>('/auth/invitations',{method:'POST'}),
  cloudProviders:()=>request<Array<{scheme:string;name:string;roots:string[];installed:boolean}>>('/data-sources/cloud/providers'),
  health: () => request<{status:string; environment:string; components:Array<{name:string;status:string;backend?:string;mode?:string;count?:number}>}>('/health'),
  operations: () => request<OperationsStatus>('/operations/status'),
  usageSummary: () => request<UsageSummaryResponse>('/operations/usage-summary'),
  performanceSummary: () => request<PerformanceSummary>('/performance/summary'),
  scalableSummary: (runId:string) => request<ScalableSummary>(`/scaling/runs/${enc(runId)}/financial-overview`),
  computeScalableSummary: (runId:string) => request<ScalableSummary>(`/scaling/runs/${enc(runId)}/financial-overview`, {method:'POST'}),
  riskScan: (runId:string) => request<RiskScreeningJob>(`/scaling/runs/${enc(runId)}/risk-scan`),
  startRiskScan: (runId:string) => request<RiskScreeningJob>(`/scaling/runs/${enc(runId)}/risk-scan`,{method:'POST'}),
  riskScanAction: (runId:string,scanId:string,action:'cancel'|'resume') => request<RiskScreeningJob>(`/scaling/runs/${enc(runId)}/risk-scan/${enc(scanId)}/${action}`,{method:'POST'}),
  runVerification: (runId: string) => request<RunVerification>(`/performance/runs/${enc(runId)}/verification`),
  retryDeadLetter: (runId:string, jobId:string, reason:string) => request<WorkflowJob>(`/runs/${enc(runId)}/workflow-jobs/${enc(jobId)}/retry`,json({reason})),
  dismissDeadLetter: (runId:string, jobId:string, reason:string) => request<WorkflowJob>(`/runs/${enc(runId)}/workflow-jobs/${enc(jobId)}/dismiss`,json({reason})),
  me: () => request<UserSession>('/auth/me'),
  runs: () => request<Run[]>('/runs'),
  run: (id: string) => request<RunDetail>(`/runs/${enc(id)}`),
  createRun: (payload: {task: string; dataset_uri?: string; data_source_id?: string; metadata: Record<string, unknown>}) => request<RunDetail>('/runs', json(payload)),
  executeRun: (id: string) => request<RunDetail>(`/runs/${enc(id)}/execute`, {method: 'POST'}),
  enqueueRun: (id: string) => request<WorkflowJob>(`/runs/${enc(id)}/execute/async`, {method: 'POST'}),
  jobs: (id: string) => request<WorkflowJob[]>(`/runs/${enc(id)}/workflow-jobs`),
  streamUrl: (id: string) => `/runs/${enc(id)}/stream`,
  graph: (id: string) => request<GraphNode[]>(`/runs/${enc(id)}/graph-nodes`),
  analystCalculations: (id: string) => request<AnalystCalculation[]>(`/runs/${enc(id)}/analyst-tools`),
  calculateFollowup: (id: string, question: string) => request<AnalystCalculation>(`/runs/${enc(id)}/analyst-tools`, json({question})),
  sqlAnalystQueries: (id: string) => request<SqlAnalystCalculation[]>(`/runs/${enc(id)}/sql-analyst`),
  runSqlAnalyst: (id: string, payload: {question?: string; sql?: string; chart_kind?: 'bar'|'line'|'area'|'table'; provider?: string; model?: string}) => request<SqlAnalystCalculation>(`/runs/${enc(id)}/sql-analyst`, json(payload)),
  streamSqlAnalyst: (id: string, payload: {question?: string; sql?: string; chart_kind?: 'bar'|'line'|'area'|'table'; provider?: string; model?: string}, onPacket: (pkt: SseStreamPacket<SqlAnalystCalculation>) => void) => postSseStream<SqlAnalystCalculation>(`/runs/${enc(id)}/sql-analyst/stream`, payload, onPacket),
  runQuestions: (id: string) => request<RunQuestion[]>(`/runs/${enc(id)}/questions`),
  askRun: (id: string, question: string, provider?: string, model?: string) => request<RunQuestion>(`/runs/${enc(id)}/questions`, json({question, provider, model})),
  streamAskRun: (id: string, payload: {question: string; provider?: string; model?: string}, onPacket: (pkt: SseStreamPacket<RunQuestion>) => void) => postSseStream<RunQuestion>(`/runs/${enc(id)}/questions/stream`, payload, onPacket),
  events: (id: string) => request<AgentEvent[]>(`/runs/${enc(id)}/events`),
  artifacts: (id: string) => request<Artifact[]>(`/runs/${enc(id)}/artifacts`),
  evaluations: (id: string) => request<Evaluation[]>(`/runs/${enc(id)}/evaluations`),
  approve: (id: string, nodeId: string, approved: boolean, comment: string) => request<RunDetail>(`/runs/${enc(id)}/graph-nodes/${enc(nodeId)}/approval`, json({approved, comment})),
  retryNode: (id: string, nodeId: string) => request<RunDetail>(`/runs/${enc(id)}/graph-nodes/${enc(nodeId)}/retry`, {method: 'POST'}),
  artifactContent: (runId: string, artifactId: string) => request<Analysis>(`/runs/${enc(runId)}/artifacts/${enc(artifactId)}/content`),
  artifactUrl: (runId: string, artifactId: string, download = false) => `/runs/${enc(runId)}/artifacts/${enc(artifactId)}/content${download ? '?download=true' : ''}`,
  dataSources: () => request<DataSource[]>('/data-sources'),
  registerDataSource: (payload: {id: string; name: string; source_type: string; dataset_uri: string; owner: string}) => request<DataSource>('/data-sources', json(payload)),
  validateDataSource: (id: string) => request<{status: string; message: string}>(`/data-sources/${enc(id)}/validate`, {method: 'POST'}),
  connectors: () => request<Connector[]>('/connectors'),
  credentialProfiles: () => request<CredentialProfile[]>('/connectors/credential-profiles'),
  connectorHealth: (id: string) => request<ConnectorHealth>(`/connectors/${enc(id)}/health`),
  connectorInstallations: () => request<ConnectorInstallation[]>('/connectors/installations'),
  createConnectorInstallation: (payload: {connector_id: string; name: string; credential_reference?: string; configuration: Record<string, string>}) => request<ConnectorInstallation>('/connectors/installations', json(payload)),
  testConnectorInstallation: (id: string, probe = true) => request<ConnectorHealth>(`/connectors/installations/${enc(id)}/test?probe=${probe ? 'true' : 'false'}`, {method: 'POST'}),
  browseConnectorInstallation: (id: string, path = '') => request<ConnectorBrowse>(`/connectors/installations/${enc(id)}/browse${path ? `?path=${enc(path)}` : ''}`),
  previewConnectorAsset: (id: string, assetId: string, limit = 25) => request<ConnectorPreview>(`/connectors/installations/${enc(id)}/preview`, json({asset_id: assetId, limit})),
  publishConnectorAsset: (id: string, payload: {asset_id: string; data_source_id: string; name: string; owner: string; metadata?: Record<string, unknown>}) => request<DataSource>(`/connectors/installations/${enc(id)}/sources`, json(payload)),
  investigations: () => request<Investigation[]>('/investigations'),
  intelligenceOverview: () => request<IntelligenceOverview>('/investigations/intelligence-overview'),
  visualizationCube: (runId: string) => request<VisualizationCube>(`/runs/${enc(runId)}/visualization-cube`),
  workspaceHealth: () => request<WorkspaceHealth>('/investigations/workspace-health'),
  investigationSummary: () => request<InvestigationSummary>('/investigations/summary'),
  updateInvestigation: (runId: string, anomalyId: string, payload: {status?: string; comment?: string; assignee?: string; disposition_reason?: string}) => request<Investigation>(`/investigations/${enc(runId)}/${enc(anomalyId)}`, {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)}),
  agents: () => request<AgentRegistration[]>('/admin/agents'),
  policies: () => request<PolicyRegistry>('/admin/policies'),
  monitoringSummary: () => request<MonitoringSummary>('/monitoring/summary'),
  monitors: () => request<Monitor[]>('/monitoring/monitors'),
  createMonitor: (payload: {name:string;task:string;source_id:string;interval:string;only_on_change:boolean;anomaly_limit:number;spend_change_pct:number;minimum_completeness:number;ai_escalation?:boolean}) => request<Monitor>('/monitoring/monitors',json(payload)),
  enableMonitor: (id:string,enabled:boolean) => request<Monitor>(`/monitoring/monitors/${enc(id)}/enabled`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled})}),
  runMonitor: (id:string) => request<{queued:boolean;message:string}>(`/monitoring/monitors/${enc(id)}/run-now`,{method:'POST'}),
  monitorHistory: (id:string) => request<MonitorExecution[]>(`/monitoring/monitors/${enc(id)}/history`),
  monitorAlerts: () => request<MonitorAlert[]>('/monitoring/alerts'),
  updateMonitorAlert: (id:string,status:'open'|'acknowledged'|'resolved') => request<{id:string;status:string}>(`/monitoring/alerts/${enc(id)}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status})}),
  metrics: () => request<string>('/metrics'),
};
