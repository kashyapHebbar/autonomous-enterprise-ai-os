import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import ActivityReport from '../components/ActivityReport';
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Database,
  FileStack,
  MessageCircle,
  Plus,
  Sparkles,
  ChevronDown,
  Gauge,
  RadioTower,
  Layers3,
  SlidersHorizontal,
  ShieldCheck,
  Wallet,
  ScanSearch,
  ChartSpline,
  ListChecks,
} from 'lucide-react';
import SignalGlobe from '../components/SignalGlobe';
import AnalysisBrief from '../components/AnalysisBrief';
import { templates } from '../components/QuickStartWizard';
import { api } from '../api';
import Composer from '../components/Composer';

import IntelligenceOverview from '../components/IntelligenceOverview';
import OperationsBanner from '../components/OperationsBanner';
import MonitoringSnapshot from '../components/MonitoringSnapshot';
import IntelligencePerformance from '../components/IntelligencePerformance';
import { ErrorBox, Loading, Panel, Status, timeAgo } from '../components/Ui';

function InvestigationPrompt() {
  const [question, setQuestion] = useState('');
  const icons = [ScanSearch, ChartSpline, ListChecks];
  const shortNames = ['Procurement', 'Sales', 'Data quality'];
  return (
    <section className="investigate">
      <SignalGlobe />
      <div className="investigate-body">
        <div className="investigate-date">
          <CalendarDays size={14} />
          {new Date().toLocaleDateString('en-US', {
            weekday: 'long',
            month: 'long',
            day: 'numeric',
            year: 'numeric',
          })}
        </div>
        <h1>
          What should we investigate<span>?</span>
        </h1>
        <form
          className="question-box"
          onSubmit={(e) => {
            e.preventDefault();
            window.dispatchEvent(new CustomEvent('aeai:new-workflow', { detail: question }));
          }}
        >
          <Sparkles size={20} />
          <input
            aria-label="Investigation question"
            placeholder="Ask a question about your data…"
            maxLength={4000}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <button type="submit" title="Start an investigation" aria-label="Start an investigation">
            <ArrowRight size={21} />
          </button>
        </form>
        <div className="starter" role="group" aria-label="Investigation templates">
          {templates.map(({ name }, i) => {
            const Icon = icons[i];
            return (
              <button
                type="button"
                aria-label={name}
                key={name}
                onClick={() => window.dispatchEvent(new CustomEvent('aeai:new-workflow', { detail: i }))}
              >
                <Icon size={14} />
                <span className="long-template">{name}</span>
                <span className="short-template">{shortNames[i]}</span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}

export default function Home() {
  const q = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 7000 });
  const runs = q.data ?? [];
  const cases = useQuery({
    queryKey: ['investigations-summary'],
    queryFn: api.investigationSummary,
    refetchInterval: 15000,
  });
  const ordered = useMemo(
    () => [...runs].sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runs],
  );
  const completed = runs.filter((r) => r.status === 'completed').length;
  const attention = runs.filter((r) => r.status === 'failed' || r.status === 'waiting_for_approval');
  const stats = [
    {
      label: 'Investigations',
      value: q.data?.length,
      icon: Activity,
      tone: 'mint',
      path: '/workflows',
    },
    {
      label: 'Completed',
      value: q.data && completed,
      icon: CheckCircle2,
      tone: 'blue',
      path: '/workflows?status=completed',
    },
    {
      label: 'Needs attention',
      value: q.data && attention.length,
      icon: CircleAlert,
      tone: 'gold',
      path: '/workflows?status=attention',
    },
    {
      label: 'Risk cases',
      value: cases.data?.total,
      icon: ShieldCheck,
      tone: 'iris',
      path: '/investigations',
    },
  ];
  const actions = [
    { title: 'Review payments', path: '/payment-review', icon: ShieldCheck, tone: 'iris' },
    { title: 'Browse results', path: '/artifacts', icon: FileStack, tone: 'mint' },
    { title: 'Explore data', path: '/data/explore', icon: Database, tone: 'mint' },
    { title: 'Ask AI Analyst', path: '/analyst', icon: MessageCircle, tone: 'iris' },
    { title: 'Compare analyses', path: '/compare', icon: BarChart3, tone: 'blue' },
    { title: 'Track AI usage', path: '/usage', icon: Wallet, tone: 'gold' },
  ];
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const tools = [
    { name: 'All findings', Icon: Layers3, Component: IntelligenceOverview },
    { name: 'Monitoring & alerts', Icon: RadioTower, Component: MonitoringSnapshot },
    { name: 'Performance', Icon: Gauge, Component: IntelligencePerformance },
    { name: 'Custom investigation', Icon: SlidersHorizontal, Component: Composer },
  ];
  const SelectedTool = tools.find((t) => t.name === activeTool)?.Component;
  return (
    <div className="page overview">
      <InvestigationPrompt />
      <div className="summary-grid pulse-strip">
        {stats.map((item) => (
          <Link key={item.label} to={item.path} className="summary-item">
            <span className={'tile ' + item.tone}>
              <item.icon size={21} />
            </span>
            <div>
              <span>{item.label}</span>
              <strong>{item.value ?? '—'}</strong>
            </div>
            <ArrowUpRight size={15} />
          </Link>
        ))}
      </div>
      {cases.isError && <ErrorBox error={cases.error} />}
      {completed > 0 && <AnalysisBrief />}
      <div className="launch-grid">
        <Panel
          title="Recent investigations"
          className="recent-panel"
          action={
            <Link className="text-action" to="/workflows">
              View all <ArrowRight size={14} />
            </Link>
          }
        >
          {q.isLoading ? (
            <Loading />
          ) : q.isError ? (
            <ErrorBox error={q.error} />
          ) : ordered.length ? (
            ordered.slice(0, 5).map((r) => (
              <Link
                key={r.id}
                className="launch-row recent-run"
                to={'/workflows/' + encodeURIComponent(r.id)}
              >
                <Activity size={17} />
                <b title={r.task}>{r.task.split('\n')[0]}</b>
                <Status status={r.status} />
                <small>{timeAgo(r.updated_at)}</small>
                <ChevronRight size={16} />
              </Link>
            ))
          ) : (
            <p className="no-runs">
              Choose a template above or enter a question to start your first investigation.
            </p>
          )}
        </Panel>
        <Panel title="Quick actions" className="shortcuts">
          {actions.map((item) => (
            <Link className="launch-row" key={item.path} to={item.path}>
              <item.icon className={item.tone} size={18} />
              <b>{item.title}</b>
              <ArrowUpRight size={16} />
            </Link>
          ))}
        </Panel>
      </div>
      {runs.length > 0 && <ActivityReport runs={runs} />}
      <OperationsBanner />
      <section className="sota-card" aria-label="Workspace dock">
        <div className="sota-card-head">
          <div>
            <h2>Workspace dock</h2>
            <p>Open cross-run findings, live watchtower alerts, verification metrics, or custom setup</p>
          </div>
          <button
            type="button"
            className="text-action"
            onClick={()=>window.dispatchEvent(new Event('aeai:new-workflow'))}
          >
            <Plus size={15} />
            New investigation
          </button>
        </div>
        <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="sota-tabs" role="tablist" aria-label="Workspace tools">
            {tools.map(({ name, Icon }) => {
              const selected = activeTool === name;
              return (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  className={`sota-tab ${selected ? 'is-active' : ''}`}
                  onClick={() => setActiveTool((prev) => (prev === name ? null : name))}
                >
                  <Icon size={15} />
                  {name}
                  <ChevronDown
                    size={14}
                    style={{
                      transform: selected ? 'rotate(180deg)' : 'none',
                      transition: 'transform 0.16s',
                    }}
                  />
                </button>
              );
            })}
          </div>
          {SelectedTool ? (
            <div className="tool-body">
              <SelectedTool />
            </div>
          ) : (
            <p style={{ margin: 0, fontSize: 13, color: 'var(--text-muted)' }}>
              Select a workspace tool tab above to inspect cross-run findings, active schedules, or launch
              a custom dataset recipe without leaving Overview.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
