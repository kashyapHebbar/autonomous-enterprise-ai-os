import Modal from './Modal';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  ArrowUpRight,
  Database,
  FileStack,
  ChartNoAxesCombined,
  GitCompareArrows,
  Home,
  Keyboard,
  MessageCircle,
  Moon,
  Plus,
  RadioTower,
  ReceiptText,
  ServerCog,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Sun,
  Wallet,
  X,
} from 'lucide-react';
import { updateUiPrefs, useUiPrefs } from '../lib/uiPreferences';
import type { Run } from '../types';

const destinations = [
  { name: 'Payment Review', aliases: 'invoice AP payment duplicate credit recovery savings', hint: 'Match invoices and verify outcomes', path: '/payment-review', icon: ReceiptText },
  { name: 'Overview', aliases: 'home dashboard summary', hint: 'Home and recent activity', path: '/', icon: Home },
  { name: 'Investigations', aliases: 'workflows runs analyses history', hint: 'Workflow history and new analyses', path: '/workflows', icon: Activity },
  { name: 'Data & Connectors', aliases: 'data sources connectors warehouse cloud s3 snowflake', hint: 'Registered datasets and live connectors', path: '/data', icon: Database },
  { name: 'Deliverables Vault', aliases: 'results library artifacts reports pdf exports', hint: 'Reports, charts and saved deliverables', path: '/artifacts', icon: FileStack },
  { name: 'Executive Insights', aliases: 'ai insights intelligence forecast supplier risk kpis', hint: 'Forecasts, supplier risk and findings', path: '/intelligence', icon: Sparkles },
  { name: 'Visualization Studio', aliases: 'charts dashboard views cohorts filters', hint: 'Interactive charts, filters and saved views', path: '/visualizations', icon: ChartNoAxesCombined },
  { name: 'AI Analyst Copilot', aliases: 'ai analyst ask questions calculations python', hint: 'Ask grounded questions or run calculations', path: '/analyst', icon: MessageCircle },
  { name: 'Compare Runs', aliases: 'compare analyses diff delta baseline', hint: 'Side-by-side metric and finding diffs', path: '/compare', icon: GitCompareArrows },
  { name: 'Risk Case Triage', aliases: 'review cases investigations anomalies fraud risk queue', hint: 'Triage flagged anomalies and dispositions', path: '/investigations', icon: ShieldCheck },
  { name: 'Scheduled Watchtower', aliases: 'intelligence monitoring alerts schedules cron', hint: 'Scheduled checks and alert inbox', path: '/monitoring', icon: RadioTower },
  { name: 'Runtime & Queues', aliases: 'operations center workers dead letter retry health', hint: 'Worker heartbeats, job queue and retries', path: '/operations', icon: ServerCog },
  { name: 'Streaming Scale Lab', aliases: 'big data explorer large csv streaming risk scan', hint: 'Full-file streaming totals and risk scans', path: '/scale', icon: Database },
  { name: 'AI FinOps & Usage', aliases: 'ai usage cost budget tokens hugging face', hint: 'Model budget guardrails and run ledger', path: '/usage', icon: Wallet },
  { name: 'Workspace Settings', aliases: 'settings preferences theme invitations account', hint: 'Appearance, team invites and shortcuts', path: '/settings', icon: Settings2 },
  { name: 'Dataset Overview', aliases: 'data explorer columns schema missing profile', hint: 'Inspect column schema and completeness', path: '/data/explore', icon: Database },
  { name: 'Governance & Approvals', aliases: 'governance policies agents permissions approvals rbac', hint: 'Human approvals, agents and tool policies', path: '/governance', icon: ShieldCheck },
  { name: 'System Telemetry', aliases: 'system monitoring observability prometheus metrics slo', hint: 'Golden signals and Prometheus telemetry', path: '/observability', icon: Activity },
];

export default function CommandPalette({
  open,
  onClose,
  runs,
}: {
  open: boolean;
  onClose: () => void;
  runs: Run[];
}) {
  const [query, setQuery] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const prefs = useUiPrefs();

  useEffect(() => {
    if (open) {
      setQuery('');
      window.setTimeout(() => input.current?.focus(), 0);
    }
  }, [open]);

  const q = query.trim().toLowerCase();
  const quickActions = useMemo(
    () =>
      [
        {
          id: 'new-run',
          name: 'Start a new investigation',
          hint: 'Launch the guided investigation wizard',
          keywords: 'new create start investigation workflow analysis',
          icon: Plus,
          run: () => {
            onClose();
            window.dispatchEvent(new Event('aeai:new-workflow'));
          },
        },
        {
          id: 'toggle-theme',
          name: `Switch to ${prefs.theme === 'dark' ? 'light' : 'dark'} appearance`,
          hint: 'Toggle workspace color theme',
          keywords: 'theme dark light mode appearance',
          icon: prefs.theme === 'dark' ? Sun : Moon,
          run: () => {
            updateUiPrefs({ theme: prefs.theme === 'dark' ? 'light' : 'dark' });
            onClose();
          },
        },
      ].filter((a) => (q ? `${a.name} ${a.hint} ${a.keywords}`.toLowerCase().includes(q) : true)),
    [q, prefs.theme, onClose],
  );

  const links = useMemo(
    () => destinations.filter((x) => `${x.name} ${x.aliases} ${x.hint}`.toLowerCase().includes(q)),
    [q],
  );
  const matches = useMemo(
    () =>
      [...runs]
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at))
        .filter((r) => `${r.task} ${r.id}`.toLowerCase().includes(q))
        .slice(0, q ? 7 : 4),
    [runs, q],
  );
  if (!open) return null;
  const go = (path: string) => {
    onClose();
    navigate(path);
  };
  return (
    <Modal title="Search the AI OS" className="ux-command" onClose={onClose}>
      <div className="ux-command-input">
        <Search size={20} />
        <input
          ref={input}
          value={query}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown' || event.key === 'Enter') {
              const first = event.currentTarget
                .closest('.ux-command')
                ?.querySelector<HTMLButtonElement>('.ux-command-group button');
              if (first) {
                event.preventDefault();
                if (event.key === 'Enter') first.click();
                else first.focus();
              }
            }
          }}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Find pages, workflows, risk cases, actions…"
          aria-label="Search pages and workflows"
        />
        <button type="button" aria-label="Close search" onClick={onClose}>
          <X size={19} />
        </button>
      </div>
      <div className="ux-command-results">
        {links.length > 0 && (
          <div className="ux-command-group">
            <span>PAGES & WORKBENCHES</span>
            {links.map((x) => {
              const Icon = x.icon;
              return (
                <button type="button" key={x.path} onClick={() => go(x.path)}>
                  <Icon size={18} />
                  <span>
                    <strong>{x.name}</strong>
                    <small>{x.hint}</small>
                  </span>
                  <ArrowUpRight size={15} />
                </button>
              );
            })}
          </div>
        )}
        {quickActions.length > 0 && (
          <div className="ux-command-group">
            <span>QUICK ACTIONS</span>
            {quickActions.map((action) => {
              const Icon = action.icon;
              return (
                <button type="button" key={action.id} onClick={action.run}>
                  <Icon size={18} />
                  <span>
                    <strong>{action.name}</strong>
                    <small>{action.hint}</small>
                  </span>
                  <ArrowUpRight size={15} />
                </button>
              );
            })}
          </div>
        )}
        {matches.length > 0 && (
          <div className="ux-command-group">
            <span>RECENT INVESTIGATIONS</span>
            {matches.map((r) => (
              <button type="button" key={r.id} onClick={() => go(`/workflows/${encodeURIComponent(r.id)}`)}>
                <Activity size={18} />
                <span>
                  <strong>{r.task}</strong>
                  <small>
                    {r.status.replaceAll('_', ' ')} · {new Date(r.updated_at).toLocaleDateString()}
                  </small>
                </span>
                <ArrowUpRight size={15} />
              </button>
            ))}
          </div>
        )}
        {!links.length && !quickActions.length && !matches.length && (
          <div className="ux-command-empty">No matches. Try a different name or phrase.</div>
        )}
      </div>
      <footer className="ux-command-foot">
        <Keyboard size={15} /> Open with <kbd>⌘ K</kbd> or <kbd>Ctrl K</kbd>
        <span>Escape to close</span>
      </footer>
    </Modal>
  );
}
