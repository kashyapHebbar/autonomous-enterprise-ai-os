import Drawer from '../components/Drawer';
import Dropdown from '../components/Dropdown';
import { useSession } from '../components/SessionGate';
import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  ChartNoAxesCombined,
  CheckCircle2,
  CircleAlert,
  Database,
  Download,
  FilterX,
  GitCompareArrows,
  LayoutGrid,
  LockKeyhole,
  Save,
  ShieldCheck,
  X,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, timeAgo } from '../components/Ui';
import { downloadChartCSV, saveBlob, VizCard } from '../components/VizCharts';
import {
  deriveCharts,
  EMPTY_FILTERS,
  formatViz,
  SECTION_LABELS,
  valuesFor,
  visibleCells,
} from '../lib/vizModels';
import type { VizFilters, VizKind, VizSection } from '../lib/vizModels';
import type { Analysis } from '../types';
import '../viz-studio.css';

type View = {
  id: string;
  name: string;
  section: VizSection;
  filters: VizFilters;
  kinds: Record<string, VizKind>;
  created_at: string;
};
const sections: VizSection[] = ['spending', 'risk', 'opportunities', 'quality', 'relationships'];
const keys: Array<keyof VizFilters> = ['supplier', 'category', 'department', 'month'];
const labels: Record<keyof VizFilters, string> = {
  supplier: 'Supplier',
  category: 'Category',
  department: 'Department',
  month: 'Month',
};

function readViews(key: string): View[] {
  try {
    const raw = JSON.parse(localStorage.getItem(key) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw
      .slice(0, 12)
      .filter(
        (v) =>
          v &&
          typeof v.name === 'string' &&
          sections.includes(v.section) &&
          v.filters &&
          typeof v.filters === 'object' &&
          v.kinds &&
          typeof v.kinds === 'object',
      ) as View[];
  } catch {
    return [];
  }
}

export default function Visualizations() {
  const [params, setParams] = useSearchParams();
  const requested = params.get('run') || '';
  const [section, setSection] = useState<VizSection>('spending');
  const [filters, setFilters] = useState<VizFilters>(EMPTY_FILTERS);
  const [kinds, setKinds] = useState<Record<string, VizKind>>({});
  const [viewsOpen, setViewsOpen] = useState(false);
  const [name, setName] = useState('');
  const [notice, setNotice] = useState('');

  const runsQ = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const completed = useMemo(
    () =>
      [...(runsQ.data || [])]
        .filter((r) => r.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runsQ.data],
  );
  const id = completed.some((r) => r.id === requested) ? requested : completed[0]?.id || '';

  const artifacts = useQuery({
    queryKey: ['artifacts', id],
    queryFn: () => api.artifacts(id),
    enabled: !!id,
  });
  const source =
    artifacts.data?.find(
      (a) => a.type === 'kpi_table' && a.metadata?.source === 'analytics_code_agent',
    ) || artifacts.data?.find((a) => a.type === 'kpi_table');
  const saved = useQuery({
    queryKey: ['visualization-source', id, source?.id],
    queryFn: () => api.artifactContent(id, source!.id),
    enabled: !!id && !!source,
  });
  const cubeQ = useQuery({
    queryKey: ['visualization-cube', id],
    queryFn: () => api.visualizationCube(id),
    enabled: !!id,
    retry: false,
    staleTime: 300000,
  });

  const cube = cubeQ.data;
  const analysis = saved.data as Analysis | undefined;
  const activeFilters = keys.filter((key) => filters[key]);
  const filtered = activeFilters.length > 0;
  const charts = useMemo(() => deriveCharts(analysis, cube, filters), [analysis, cube, filters]);
  const visible = charts.filter((c) => c.section === section);

  const { user, accounts } = useSession();
  const storageKey = accounts ? `aeai.viz.115:${user.user_id}:${id}` : `aeai.viz.115:${id}`;
  const [views, setViews] = useState<View[]>([]);

  useEffect(() => {
    if (id) {
      setViews(readViews(storageKey));
      setFilters(EMPTY_FILTERS);
      setKinds({});
      setSection('spending');
      setNotice('');
    }
  }, [id, storageKey]);

  const availableCounts = useMemo(
    () =>
      Object.fromEntries(
        sections.map((s) => [s, charts.filter((c) => c.section === s).length]),
      ) as Record<VizSection, number>,
    [charts],
  );

  const eligible = visibleCells(cube, filters);
  const covered = eligible.reduce((sum, c) => sum + c.transactions, 0);
  const amount = eligible.reduce((sum, c) => sum + c.amount, 0);

  function selectRun(runId: string) {
    setParams({ run: runId });
  }
  function clearFilters() {
    setFilters(EMPTY_FILTERS);
    setNotice('');
  }
  function updateFilter(key: keyof VizFilters, value: string) {
    if (section !== 'relationships') setSection('spending');
    setFilters((old) => ({ ...old, [key]: value }));
  }
  function drilldown(chartId: string, label: string) {
    const key: keyof VizFilters | undefined = chartId.includes('supplier')
      ? 'supplier'
      : chartId.includes('category')
        ? 'category'
        : chartId.includes('month')
          ? 'month'
          : chartId.includes('department')
            ? 'department'
            : undefined;
    if (!key) return;
    if (!valuesFor(cube, key).includes(label)) {
      setNotice(
        'This chart uses full-run summary totals. No privacy-safe cohort drill-down is available for that group.',
      );
      return;
    }
    updateFilter(key, label);
    setNotice(`Filtered to privacy-eligible cohorts for ${labels[key]}: ${label}.`);
  }
  function saveView() {
    const label = name.trim().slice(0, 60);
    if (!label) {
      setNotice('Enter a view name before saving.');
      return;
    }
    const view: View = {
      id: Math.random().toString(36).slice(2),
      name: label,
      section,
      filters: { ...filters },
      kinds: { ...kinds },
      created_at: new Date().toISOString(),
    };
    const next = [view, ...views].slice(0, 12);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setViews(next);
      setName('');
      setNotice(`Saved view "${label}".`);
    } catch {
      setNotice('Browser localStorage is unavailable. Export JSON settings instead.');
    }
  }
  function restoreView(view: View) {
    setSection(view.section);
    setFilters({ ...EMPTY_FILTERS, ...view.filters });
    setKinds(view.kinds);
    setViewsOpen(false);
    setNotice(`Loaded saved view: ${view.name}`);
  }
  function removeView(view: View) {
    const next = views.filter((x) => x.id !== view.id);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setViews(next);
    } catch {
      setNotice('Unable to update browser localStorage.');
    }
  }
  function exportView() {
    const payload = {
      schema: 'aeai-visualization-view/v1',
      run_id: id,
      section,
      filters,
      kinds,
      chart_ids: visible.map((c) => c.id),
      created_at: new Date().toISOString(),
      notice: 'Visualization settings only. Not a dataset or verified evidence export.',
    };
    saveBlob(
      new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }),
      `aeai-dashboard-view-${id.slice(0, 15)}.json`,
    );
  }

  return (
    <div className="page sota-page vz-page">
      <Link to="/intelligence" className="back-link" style={{ margin: 0 }}>
        <ArrowLeft size={15} /> Back to Executive Insights
      </Link>

      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <ChartNoAxesCombined size={13} /> INTERACTIVE BI CANVAS
          </span>
          <h1>Visualization Studio</h1>
          <p className="sota-head-sub">
            Switch chart families, drill into privacy-safe transaction cohorts, export PNG/SVG/CSV, and
            save custom views—zero LLM credits used.
          </p>
        </div>
        <div className="sota-head-actions">
          {id && (
            <>
              <Dropdown
                icon={<Database size={15} />}
                ariaLabel="Select a completed investigation"
                maxWidth={340}
                value={id}
                onChange={(val) => selectRun(val)}
                options={completed.map((r) => ({
                  value: r.id,
                  label: r.task.slice(0, 72),
                  description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
                  badge: 'Completed',
                  badgeTone: 'mint',
                }))}
              />
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setViewsOpen(true)}
              >
                <Bookmark size={15} /> Saved views ({views.length})
              </button>
              <Link to={`/workflows/${encodeURIComponent(id)}`} className="btn btn-secondary">
                <ShieldCheck size={15} /> Source run
              </Link>
            </>
          )}
        </div>
      </header>

      {runsQ.isError ? (
        <ErrorBox error={runsQ.error} />
      ) : !id ? (
        runsQ.isLoading ? (
          <Loading label="Loading investigations…" />
        ) : (
          <Empty
            title="No completed investigation yet"
            description="Complete an investigation to explore its verified analytical figures in the studio."
            action={
              <Link to="/workflows" className="btn btn-primary">
                Create an investigation <ArrowRight size={15} />
              </Link>
            }
          />
        )
      ) : artifacts.isLoading || saved.isLoading ? (
        <Loading label="Preparing charts from verified saved results…" />
      ) : artifacts.isError || saved.isError ? (
        <ErrorBox error={artifacts.error || saved.error} />
      ) : !analysis ? (
        <Empty
          title="No analytical evidence found"
          description="This run did not save a machine-readable analytics output."
        />
      ) : (
        <>
          <section className="sota-kpi-grid" aria-label="Studio summary">
            <article className="sota-kpi">
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Available chart cards</span>
                <strong className="sota-kpi-value">{charts.length}</strong>
                <span className="sota-kpi-meta">
                  {new Set(charts.flatMap((c) => c.allowed)).size} compatible chart families
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">
                  {filtered ? 'Visible transactions' : 'Source rows'}
                </span>
                <strong className="sota-kpi-value">
                  {filtered
                    ? covered.toLocaleString('en-IN')
                    : typeof (analysis.dataset as Record<string, unknown> | undefined)?.row_count ===
                        'number'
                      ? Number((analysis.dataset as Record<string, unknown>).row_count).toLocaleString(
                          'en-IN',
                        )
                      : '—'}
                </strong>
                <span className="sota-kpi-meta">
                  {filtered ? 'K-anonymity eligible cohorts' : 'From saved analytics'}
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">
                  {filtered ? 'Visible cohort spend' : 'Verified spending'}
                </span>
                <strong className="sota-kpi-value">
                  {filtered
                    ? formatViz(
                        amount,
                        'money',
                        String(
                          (analysis.dataset as Record<string, unknown> | undefined)?.currency || 'USD',
                        ),
                      )
                    : typeof analysis.kpis?.total_spend === 'number'
                      ? formatViz(
                          analysis.kpis.total_spend,
                          'money',
                          String(
                            (analysis.dataset as Record<string, unknown> | undefined)?.currency || 'USD',
                          ),
                        )
                      : '—'}
                </strong>
                <span className="sota-kpi-meta">
                  {filtered ? 'Filtered cohort subset' : 'Original calculated KPI'}
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Privacy guard</span>
                <strong className="sota-kpi-value" style={{ fontSize: 19 }}>
                  {filtered ? 'Cohort ≥ 2 txns' : 'Full-run totals'}
                </strong>
                <span className="sota-kpi-meta">No raw invoice PII exposed</span>
              </div>
            </article>
          </section>

          {/* Compact Cohort Filter Ribbon */}
          <section className="sota-card">
            <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <strong style={{ fontSize: 13.5 }}>Cohort filters</strong>
                  <span className="sota-chip">
                    {filtered ? <LockKeyhole size={12} /> : <ShieldCheck size={12} />}
                    {filtered
                      ? `Showing ${covered} transactions in cohorts with ≥ 2 records`
                      : 'Click any chart bar or choose a cohort slice below'}
                  </span>
                </div>
                {filtered && (
                  <button type="button" className="btn btn-secondary" onClick={clearFilters}>
                    <FilterX size={14} /> Clear filters
                  </button>
                )}
              </div>

              <div className="vz-filter-row">
                {keys.map((key) => {
                  const vals = valuesFor(cube, key);
                  return (
                    <div key={key} className="sota-field">
                      <span>{labels[key]}</span>
                      <Dropdown
                        fullWidth
                        size="sm"
                        ariaLabel={`Filter ${labels[key]}`}
                        disabled={!vals.length}
                        value={filters[key]}
                        onChange={(val) => updateFilter(key, val)}
                        options={[
                          { value: '', label: `All ${labels[key].toLowerCase()}s` },
                          ...vals.map((v) => ({ value: v, label: v })),
                        ]}
                      />
                    </div>
                  );
                })}
              </div>

              {activeFilters.length > 0 && (
                <div className="sota-pills">
                  {activeFilters.map((k) => (
                    <button
                      key={k}
                      type="button"
                      className="sota-pill is-active"
                      onClick={() => updateFilter(k, '')}
                    >
                      {labels[k]}: {filters[k]} <X size={13} />
                    </button>
                  ))}
                </div>
              )}
              {notice && (
                <small role="status" style={{ color: 'var(--accent)', fontSize: 12.5 }}>
                  {notice}
                </small>
              )}
            </div>
          </section>

          {/* Section Tabs */}
          <div className="sota-tabs" role="tablist" aria-label="Business dashboard sections">
            {sections.map((key) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={section === key}
                className={`sota-tab ${section === key ? 'is-active' : ''}`}
                onClick={() => setSection(key)}
              >
                {SECTION_LABELS[key]}
                <span className="sota-tab-count">{availableCounts[key]}</span>
              </button>
            ))}
          </div>

          {/* Chart Grid (Preserves VizCard & all Playwright export assertions) */}
          {visible.length ? (
            <div className="vz-chart-grid">
              {visible.map((spec) => (
                <VizCard
                  key={id + spec.id}
                  spec={spec}
                  currency={String(
                    (analysis.dataset as Record<string, unknown> | undefined)?.currency || 'USD',
                  )}
                  kind={spec.allowed.includes(kinds[spec.id]) ? kinds[spec.id] : spec.kind}
                  onKindChange={(kind) => setKinds((old) => ({ ...old, [spec.id]: kind }))}
                  onSelect={(label) => drilldown(spec.id, label)}
                />
              ))}
            </div>
          ) : (
            <div className="vz-empty">
              <CircleAlert size={26} />
              <h3>No verified chart is available for this selection</h3>
              <p>
                {filtered
                  ? 'This filter combination has too few transactions to display safely. Remove one or more filters.'
                  : 'This analysis does not contain the evidence required for charts in this section.'}
              </p>
              <button className="btn btn-secondary" type="button" onClick={clearFilters}>
                Clear filters
              </button>
            </div>
          )}

          {/* Quick Bottom Actions */}
          <div className="vz-bottom-links">
            <Link to="/compare">
              <GitCompareArrows size={16} /> Compare runs <ArrowRight size={14} />
            </Link>
            <Link to="/analyst">
              <LayoutGrid size={16} /> Ask AI Copilot for a new calculation <ArrowRight size={14} />
            </Link>
            <button type="button" onClick={() => visible.forEach(downloadChartCSV)}>
              <Download size={15} /> Download section CSVs
            </button>
          </div>

          {/* Slide-Over Saved Views Drawer */}
          {viewsOpen && (
            <Drawer
              title="Saved dashboard views"
              subtitle="Persist your active section, cohort filters, and chart-type preferences in this browser."
              onClose={() => setViewsOpen(false)}
              footer={
                <button className="btn btn-secondary" type="button" onClick={exportView}>
                  <Download size={14} /> Export active view JSON
                </button>
              }
            >
              <div className="sota-form-grid">
                <label className="sota-field sota-field-wide">
                  <span>Save current canvas configuration</span>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <input
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      maxLength={60}
                      placeholder="e.g. Q4 Supplier Concentration Review"
                      aria-label="Name this dashboard view"
                    />
                    <button type="button" className="btn btn-primary" onClick={saveView}>
                      <Save size={15} /> Save
                    </button>
                  </div>
                </label>
              </div>
              {views.length ? (
                <div className="sota-list">
                  {views.map((v) => (
                    <div
                      key={v.id}
                      className="sota-list-item"
                      style={{
                        cursor: 'default',
                        flexDirection: 'row',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                      }}
                    >
                      <div>
                        <strong style={{ display: 'block', fontSize: 14 }}>{v.name}</strong>
                        <small style={{ color: 'var(--text-muted)' }}>
                          {SECTION_LABELS[v.section]} · {new Date(v.created_at).toLocaleDateString()}
                        </small>
                      </div>
                      <div style={{ display: 'flex', gap: 8 }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          style={{ padding: '5px 11px', fontSize: 12 }}
                          onClick={() => restoreView(v)}
                        >
                          <CheckCircle2 size={13} /> Load
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: '5px 11px', fontSize: 12 }}
                          aria-label={`Delete saved view ${v.name}`}
                          onClick={() => removeView(v)}
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <Empty
                  title="No saved views yet"
                  description="Name and save your preferred filters and chart types above."
                />
              )}
            </Drawer>
          )}
        </>
      )}
    </div>
  );
}
