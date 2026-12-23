import {useSession} from './SessionGate';
import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  Bell,
  ReceiptText,
  BookOpen,
  ChevronRight,
  Database,
  FileStack,
  ChartNoAxesCombined,
  GitCompareArrows,
  LayoutDashboard,
  MessageCircle,
  Menu,
  RadioTower,
  ServerCog,
  Moon,
  PanelLeftClose,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Sun,
  Wallet,
} from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api';
import CommandPalette from './CommandPalette';
import QuickStartWizard, { templates } from './QuickStartWizard';
import { timeAgo } from './Ui';
import { updateUiPrefs, useUiPrefs } from '../lib/uiPreferences';

const mainLinks = [
  { path: '/', title: 'Overview', icon: LayoutDashboard },
  { path: '/payment-review', title: 'Payment Review', icon: ReceiptText },
  { path: '/workflows', title: 'Investigations', icon: Activity },
  { path: '/data', title: 'Data & Connectors', icon: Database },
  { path: '/artifacts', title: 'Deliverables Vault', icon: FileStack },
  { path: '/intelligence', title: 'Executive Insights', icon: Sparkles },
  { path: '/visualizations', title: 'Visualization Studio', icon: ChartNoAxesCombined },
  { path: '/analyst', title: 'AI Analyst Copilot', icon: MessageCircle },
  { path: '/compare', title: 'Compare Runs', icon: GitCompareArrows },
];
const platformLinks = [
  { path: '/investigations', title: 'Risk Case Triage', icon: ShieldCheck },
  { path: '/monitoring', title: 'Scheduled Watchtower', icon: RadioTower },
  { path: '/operations', title: 'Runtime & Queues', icon: ServerCog },
  { path: '/scale', title: 'Streaming Scale Lab', icon: Database },
  { path: '/usage', title: 'AI FinOps & Usage', icon: Wallet },
  { path: '/settings', title: 'Workspace Settings', icon: Settings2 },
];
const advancedLinks = [
  { path: '/governance', title: 'Governance & Approvals', icon: ShieldCheck },
  { path: '/observability', title: 'System Telemetry', icon: Activity },
];
const allLinks = [...mainLinks, ...platformLinks, ...advancedLinks];
export default function Layout() {
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width:710px)').matches);
  useEffect(() => {
    const mq = window.matchMedia('(max-width:710px)');
    const resize = () => {
      setNarrow(mq.matches);
      setMobileOpen(false);
    };
    mq.addEventListener('change', resize);
    return () => mq.removeEventListener('change', resize);
  }, []);
  const prefs = useUiPrefs();
  const [mobileOpen, setMobileOpen] = useState(false),
    [collapsed, setCollapsed] = useState(false),
    [searchOpen, setSearchOpen] = useState(false),
    [wizard, setWizard] = useState<{ initial: number; question?: string } | null>(null),
    [notificationsOpen, setNotificationsOpen] = useState(false);
  const notificationsRef = useRef<HTMLDivElement>(null);
  const location = useLocation();
  const {user}=useSession();
  const { data: health, isError: offline } = useQuery({
    queryKey: ['health'],
    queryFn: api.health,
    retry: false,
    refetchInterval: 30000,
  });
  const { data: runs = [] } = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 7000 });
  const { data: caseSummary } = useQuery({
    queryKey: ['investigations-summary'],
    queryFn: api.investigationSummary,
    refetchInterval: 20000,
    retry: false,
  });
  const { data: monitorSummary } = useQuery({
    queryKey: ['monitoring-summary'],
    queryFn: api.monitoringSummary,
    refetchInterval: 25000,
    retry: false,
  });
  useEffect(() => {
    document.documentElement.dataset.theme = prefs.theme;
    document.documentElement.dataset.density = prefs.density;
    document.documentElement.dataset.motion = prefs.motion ? 'enabled' : 'disabled';
  }, [prefs]);
  useEffect(() => {
    setMobileOpen(false);
    setNotificationsOpen(false);
    window.scrollTo(0, 0);
  }, [location.pathname]);
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (wizard === null && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen((v) => !v);
      }
      if (e.key === 'Escape') {
        setNotificationsOpen(false);
        setMobileOpen(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [wizard]);
  useEffect(() => {
    const open = (e: Event) => {
      const detail = e instanceof CustomEvent ? e.detail : null;
      setWizard({
        initial: typeof detail === 'number' && templates[detail] ? detail : 0,
        question: typeof detail === 'string' ? detail.trim().slice(0, 4000) : undefined,
      });
    };
    window.addEventListener('aeai:new-workflow', open);
    return () => window.removeEventListener('aeai:new-workflow', open);
  }, []);
  useEffect(() => {
    if (!notificationsOpen) return;
    const close = (e: MouseEvent) => {
      if (notificationsRef.current && !notificationsRef.current.contains(e.target as Node))
        setNotificationsOpen(false);
    };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [notificationsOpen]);
  const attention = [...runs]
    .filter((r) => r.status === 'failed' || r.status === 'waiting_for_approval')
    .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at));
  const recent = [...runs].sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)).slice(0, 5);
  const breadcrumb =
    allLinks.find((x) => x.path === location.pathname)?.title ||
    (location.pathname.startsWith('/workflows/') ? 'Analysis results' : 'Data Explorer');
  function badgeFor(path: string): number {
    if (path === '/workflows') return attention.length;
    if (path === '/investigations') return caseSummary?.new ?? 0;
    if (path === '/monitoring') return monitorSummary?.open_alerts ?? 0;
    return 0;
  }
  function navLinks(items: typeof mainLinks) {
    return items.map((item) => {
      const badge = badgeFor(item.path);
      return (
        <NavLink
          key={item.path}
          to={item.path}
          end={item.path === '/'}
          title={item.title}
          aria-label={item.title}
          className={({ isActive }) => `nav-link ${isActive ? 'nav-active' : ''}`}
        >
          <item.icon size={18} strokeWidth={1.8} />
          <span className="nav-label">{item.title}</span>
          {badge > 0 && <span className="nav-count">{badge}</span>}
        </NavLink>
      );
    });
  }
  return (
    <div className={`app-layout ux-app ${collapsed ? 'sidebar-collapsed' : ''}`}>
      {mobileOpen && <div className="mobile-backdrop" onClick={() => setMobileOpen(false)} />}
      <aside
        onClick={(event) => {
          if ((event.target as Element).closest('a')) setMobileOpen(false);
        }}
        inert={!mobileOpen && narrow}
        className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`}
      >
        <Link to="/" className="brand" aria-label="AEAI OS overview">
          <svg width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
            <path fill="currentColor" d="M1 31 15 5h7L8 31zm11 0 11-21 12 21h-8l-4-8-4 8Z" />
          </svg>
          <div className="brand-text">
            <b>
              AEAI <span>OS</span>
            </b>
          </div>
        </Link>
        <nav className="sidebar-navigation" aria-label="Main navigation">
          <div className="nav-section">
            <div className="nav-heading">WORKSPACE</div>
            {navLinks(mainLinks.slice(0, 5))}
          </div>
          <div className="nav-section">
            <div className="nav-heading">INTELLIGENCE</div>
            {navLinks(mainLinks.slice(5))}
          </div>
          <div className="nav-section">
            <div className="nav-heading">RISK & OPS</div>
            {navLinks(platformLinks)}
          </div>
          {prefs.advanced && (
            <div className="nav-section">
              <div className="nav-heading">GOVERNANCE & SRE</div>
              {navLinks(advancedLinks)}
            </div>
          )}
        </nav>
        <div className="sidebar-bottom">
          <a className="nav-link side-doc-link" href="/docs" target="_blank" rel="noreferrer">
            <BookOpen size={17} />
            <span className="nav-label">API documentation</span>
          </a>
          <a className="nav-link side-doc-link" href="/legacy-app" target="_blank" rel="noreferrer">
            <BookOpen size={17} />
            <span className="nav-label">Original UI</span>
          </a>
        </div>
        <Link
          className="profile"
          aria-label="User settings"
          to="/settings"
          title={user?.organization_id || 'Settings'}
        >
          <div className="topbar-user">
            <span className="user-avatar">
              {(user?.name || user?.user_id || 'Local operator')
                .split(' ')
                .map((word) => word[0])
                .join('')
                .slice(0, 2)
                .toUpperCase()}
            </span>
            <div>
              <strong>{user?.name || 'Local operator'}</strong>
              <small>{user?.roles?.[0] || 'Developer'}</small>
            </div>
          </div>
          <Settings2 size={17} />
        </Link>
      </aside>
      <div className="main-area" inert={mobileOpen}>
        <header className="topbar ux-topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="icon-button desktop-collapse"
              aria-label="Toggle sidebar"
              onClick={() => setCollapsed((v) => !v)}
            >
              <PanelLeftClose size={19} />
            </button>
            <button
              type="button"
              className="icon-button mobile-toggle"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
            >
              <Menu size={20} />
            </button>
            <span className="topbar-crumb">
              {user?.active_workspace_id && user.active_workspace_id !== 'default'
                ? user.active_workspace_id
                : 'Workspace'}
            </span>
            <ChevronRight size={14} className="crumb-chevron" />
            <b>{breadcrumb}</b>
          </div>
          <div className="topbar-right">
            <button
              type="button"
              className="ux-global-search"
              aria-label="Search workspace"
              onClick={() => setSearchOpen(true)}
            >
              <Search size={16} />
              <span>Search workspace</span>
              <kbd>⌘ K</kbd>
            </button>
            <Link to="/operations" title="Operations Center — view worker and queue status" className="backend-state">
              <span className={`live-dot ${health?.status === 'ok' && !offline ? '' : 'live-muted'}`} />
              {offline
                ? 'Offline'
                : health
                  ? health.status === 'ok'
                    ? 'Connected'
                    : 'Degraded'
                  : 'Checking'}
            </Link>
            <button
              type="button"
              className="icon-button"
              aria-label={`Switch to ${prefs.theme === 'dark' ? 'light' : 'dark'} mode`}
              title="Toggle appearance"
              onClick={() => updateUiPrefs({ theme: prefs.theme === 'dark' ? 'light' : 'dark' })}
            >
              {prefs.theme === 'dark' ? <Sun size={19} /> : <Moon size={19} />}
            </button>
            <div className="ux-notification-wrap" ref={notificationsRef}>
              <button
                type="button"
                className="icon-button top-icon-alert"
                aria-label="Notifications"
                aria-expanded={notificationsOpen}
                onClick={() => setNotificationsOpen((v) => !v)}
              >
                <Bell size={19} />
                {attention.length > 0 && <i />}
              </button>
              {notificationsOpen && (
                <div className="ux-notifications">
                  <strong>Recent activity</strong>
                  <span>
                    {attention.length
                      ? `${attention.length} ${attention.length === 1 ? 'analysis needs' : 'analyses need'} attention`
                      : 'No items need urgent action'}
                  </span>
                  {(attention.length ? attention : recent).slice(0, 5).map((r) => (
                    <Link
                      key={r.id}
                      to={`/workflows/${encodeURIComponent(r.id)}`}
                      className="ux-notification-item"
                    >
                      <span className={`ux-activity-indicator ux-status-${r.status}`} />
                      <span>
                        <b>{r.task}</b>
                        <small>
                          {r.status.replaceAll('_', ' ')} · {timeAgo(r.updated_at)}
                        </small>
                      </span>
                      <ArrowRight size={14} />
                    </Link>
                  ))}
                  {!recent.length && <p>Run an investigation to see activity here.</p>}
                </div>
              )}
            </div>
          </div>
        </header>
        <div className="content">
          <Outlet />
        </div>
        <footer className="bottomline">
          <span>AEAI OS · Enterprise Intelligence</span>
          <span>
            {import.meta.env.PROD && (
              <>
                <a href="/app/third-party-notices.txt" target="_blank" rel="noreferrer">
                  Open-source notices
                </a>{' '}
                <span className="dot-separator">•</span>
              </>
            )}{' '}
            <Link to="/settings">Preferences</Link>
          </span>
        </footer>
      </div>
      <CommandPalette open={searchOpen} onClose={() => setSearchOpen(false)} runs={runs} />
      {wizard !== null && <QuickStartWizard {...wizard} onClose={() => setWizard(null)} />}
    </div>
  );
}
