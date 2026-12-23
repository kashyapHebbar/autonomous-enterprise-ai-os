import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Columns3,
  Database,
  FileSpreadsheet,
  Info,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../api';
import Dropdown from '../components/Dropdown';
import { Empty, ErrorBox, Loading, formatNumber, nice, timeAgo } from '../components/Ui';

type ColumnRole = 'measure' | 'dimension' | 'temporal' | 'identifier';
type ColumnInfo = {
  name: string;
  type: string;
  role: ColumnRole;
  missing: number | null;
  unique: number | null;
  description: string;
  summary: Record<string, number>;
};

function numericStats(value: unknown): Record<string, number> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value)
      .filter(([, v]) => typeof v === 'number' && Number.isFinite(v))
      .slice(0, 8),
  ) as Record<string, number>;
}

function inferRole(name: string, type: string, rawRole?: unknown): ColumnRole {
  const explicit = String(rawRole ?? '').toLowerCase();
  if (explicit.includes('measure') || explicit.includes('numeric') || explicit.includes('amount'))
    return 'measure';
  if (explicit.includes('date') || explicit.includes('time') || explicit.includes('temporal'))
    return 'temporal';
  if (explicit.includes('id') || explicit.includes('key')) return 'identifier';

  const lower = `${name} ${type}`.toLowerCase();
  if (/(date|time|month|year|timestamp)/.test(lower)) return 'temporal';
  if (/(^id$|_id$|invoice_no|number|uuid|code)/.test(name.toLowerCase())) return 'identifier';
  if (/(float|int|number|decimal|numeric|amount|spend|price|cost|qty|revenue)/.test(lower))
    return 'measure';
  return 'dimension';
}

function columnsFromProfile(raw: unknown): ColumnInfo[] {
  if (!raw || typeof raw !== 'object') return [];
  const object = raw as Record<string, unknown>;
  const candidate =
    object.columns ??
    (object.profile && typeof object.profile === 'object'
      ? (object.profile as Record<string, unknown>).columns
      : null);

  if (Array.isArray(candidate)) {
    return candidate.map((x, i) => {
      const c = (typeof x === 'object' && x !== null ? x : {}) as Record<string, unknown>;
      const name = String(c.name ?? c.column ?? `Column ${i + 1}`);
      const type = String(c.dtype ?? c.data_type ?? c.type ?? 'Not specified');
      return {
        name,
        type,
        role: inferRole(name, type, c.role ?? c.semantic_role),
        missing:
          typeof (c.missing_count ?? c.null_count) === 'number'
            ? Number(c.missing_count ?? c.null_count)
            : null,
        unique:
          typeof (c.unique_count ?? c.distinct_count) === 'number'
            ? Number(c.unique_count ?? c.distinct_count)
            : null,
        description: typeof c.description === 'string' ? c.description : '',
        summary: numericStats(c.summary_statistics ?? c.stats),
      };
    });
  }
  if (candidate && typeof candidate === 'object') {
    return Object.entries(candidate as Record<string, unknown>).map(([name, val]) => {
      const c = typeof val === 'object' && val !== null ? (val as Record<string, unknown>) : {};
      const type = String(c.dtype ?? c.type ?? val ?? 'Not specified');
      return {
        name,
        type,
        role: inferRole(name, type, c.role ?? c.semantic_role),
        missing:
          typeof (c.missing_count ?? c.null_count) === 'number'
            ? Number(c.missing_count ?? c.null_count)
            : null,
        unique:
          typeof (c.unique_count ?? c.distinct_count) === 'number'
            ? Number(c.unique_count ?? c.distinct_count)
            : null,
        description: typeof c.description === 'string' ? c.description : '',
        summary: numericStats(c.summary_statistics ?? c.stats),
      };
    });
  }
  const dtypes = object.dtypes ?? object.column_types;
  if (dtypes && typeof dtypes === 'object' && !Array.isArray(dtypes)) {
    return Object.entries(dtypes as Record<string, unknown>).map(([name, type]) => ({
      name,
      type: String(type),
      role: inferRole(name, String(type)),
      missing: null,
      unique: null,
      description: '',
      summary: {},
    }));
  }
  return [];
}

export default function DataExplorer() {
  const runsQ = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const sorted = useMemo(
    () =>
      [...(runsQ.data || [])]
        .filter((x) => x.status === 'completed')
        .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runsQ.data],
  );
  const [selected, setSelected] = useState('');
  const [query, setQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<'all' | ColumnRole | 'missing'>('all');

  const id = selected || sorted[0]?.id || '';
  const artifacts = useQuery({
    queryKey: ['artifacts', id],
    queryFn: () => api.artifacts(id),
    enabled: !!id,
  });
  const profileArtifact = artifacts.data?.find((a) => a.type === 'schema_profile');
  const raw = useQuery({
    queryKey: ['dataset-profile', id, profileArtifact?.id],
    queryFn: () => api.artifactContent(id, profileArtifact!.id),
    enabled: !!id && !!profileArtifact,
  });

  const cols = useMemo(() => columnsFromProfile(raw.data), [raw.data]);
  const data = raw.data && typeof raw.data === 'object' ? (raw.data as Record<string, unknown>) : {};
  const rowsRaw =
    data.row_count ??
    data.rows ??
    (data.dataset && typeof data.dataset === 'object'
      ? (data.dataset as Record<string, unknown>).row_count
      : undefined);
  const rowCount = typeof rowsRaw === 'number' && rowsRaw > 0 ? rowsRaw : null;

  const overallCompleteness = useMemo(() => {
    if (!rowCount || !cols.length) return null;
    const withMissing = cols.filter((c) => typeof c.missing === 'number');
    if (!withMissing.length) return null;
    const totalCells = rowCount * withMissing.length;
    const missingCells = withMissing.reduce((sum, c) => sum + (c.missing ?? 0), 0);
    return Math.max(0, Math.min(100, ((totalCells - missingCells) / totalCells) * 100));
  }, [rowCount, cols]);

  const recipe = String(data.selected_recipe || data.recipe || 'Governed profile');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return cols.filter((c) => {
      if (roleFilter === 'missing' && (!c.missing || c.missing <= 0)) return false;
      if (roleFilter !== 'all' && roleFilter !== 'missing' && c.role !== roleFilter) return false;
      return !q || `${c.name} ${c.type} ${c.role} ${c.description}`.toLowerCase().includes(q);
    });
  }, [cols, roleFilter, query]);

  return (
    <div className="page sota-page ux-data-explorer">
      <Link className="back-link" to="/data" style={{ margin: 0 }}>
        <ArrowLeft size={15} /> Back to Data &amp; Connectors
      </Link>

      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <FileSpreadsheet size={13} /> SCHEMA &amp; QUALITY PROFILER
          </span>
          <h1>Dataset overview</h1>
          <p className="sota-head-sub">
            Inspect inferred semantic roles, field completeness bars, and numeric distributions without
            exposing raw CSV rows to an LLM.
          </p>
        </div>
        <div className="sota-head-actions">
          <Dropdown
            icon={<Database size={15} />}
            ariaLabel="Select analysis"
            placeholder="Choose a completed analysis"
            maxWidth={340}
            value={id}
            onChange={(val) => setSelected(val)}
            options={sorted.map((r) => ({
              value: r.id,
              label: r.task.slice(0, 74),
              description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
              badge: nice(r.status),
              badgeTone: r.status === 'completed' ? 'mint' : 'neutral',
            }))}
          />
          {id && (
            <Link to={`/workflows/${encodeURIComponent(id)}`} className="btn btn-secondary">
              <ShieldCheck size={15} /> Source run <ArrowRight size={14} />
            </Link>
          )}
        </div>
      </header>

      {!id ? (
        <Empty
          title="No completed analyses yet"
          description="Run an investigation to generate a reusable schema and completeness profile."
          action={
            <Link to="/workflows" className="btn btn-primary">
              Start an investigation <ArrowRight size={15} />
            </Link>
          }
        />
      ) : artifacts.isLoading || raw.isLoading ? (
        <Loading label="Reading saved schema profile…" />
      ) : artifacts.isError || raw.isError ? (
        <ErrorBox error={artifacts.error || raw.error} />
      ) : !profileArtifact ? (
        <Empty
          title="Schema profile unavailable"
          description="This investigation did not persist a schema_profile artifact. Other deliverables remain in Deliverables Vault."
        />
      ) : (
        <>
          <section className="sota-kpi-grid" aria-label="Dataset quality scorecard">
            <article className="sota-kpi">
              <span className="sota-kpi-icon">
                <Database size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Profiled rows</span>
                <strong className="sota-kpi-value">
                  {rowCount !== null ? formatNumber(rowCount) : '—'}
                </strong>
                <span className="sota-kpi-meta">Read-only profiling pass</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon blue">
                <Columns3 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Detected columns</span>
                <strong className="sota-kpi-value">{cols.length || '—'}</strong>
                <span className="sota-kpi-meta">
                  {cols.filter((c) => c.role === 'measure').length} measures ·{' '}
                  {cols.filter((c) => c.role === 'dimension').length} dimensions
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon iris">
                <CheckCircle2 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Field completeness</span>
                <strong className="sota-kpi-value">
                  {overallCompleteness !== null ? `${overallCompleteness.toFixed(1)}%` : '—'}
                </strong>
                <span className="sota-kpi-meta">
                  {cols.filter((c) => (c.missing ?? 0) > 0).length} columns with nulls
                </span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon amber">
                <Sparkles size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Selected recipe</span>
                <strong className="sota-kpi-value" style={{ fontSize: 19 }}>
                  {nice(recipe)}
                </strong>
                <span className="sota-kpi-meta">Schema-routed execution plan</span>
              </div>
            </article>
          </section>

          <section className="sota-card">
            <div className="sota-card-head">
              <div>
                <h2>Column dictionary &amp; completeness matrix</h2>
                <p>Semantic roles, null ratios, cardinality, and summary statistics</p>
              </div>
              <label className="sota-search" style={{ minHeight: 35, flex: '0 1 250px' }}>
                <Search size={15} />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Find a column…"
                  aria-label="Find a dataset column"
                />
              </label>
            </div>
            <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div className="sota-pills" role="group" aria-label="Filter column roles">
                {(
                  [
                    ['all', 'All fields', cols.length],
                    ['measure', 'Measures', cols.filter((c) => c.role === 'measure').length],
                    ['dimension', 'Dimensions', cols.filter((c) => c.role === 'dimension').length],
                    ['temporal', 'Dates', cols.filter((c) => c.role === 'temporal').length],
                    ['identifier', 'Identifiers', cols.filter((c) => c.role === 'identifier').length],
                    ['missing', 'Has missing', cols.filter((c) => (c.missing ?? 0) > 0).length],
                  ] as const
                ).map(([key, label, count]) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={roleFilter === key}
                    className={`sota-pill ${roleFilter === key ? 'is-active' : ''}`}
                    onClick={() => setRoleFilter(key)}
                  >
                    {label} <span className="sota-mono">{count}</span>
                  </button>
                ))}
              </div>

              {filtered.length ? (
                <div className="sota-table-wrap">
                  <table className="sota-table">
                    <thead>
                      <tr>
                        <th>Column Name</th>
                        <th>Role &amp; Type</th>
                        <th>Completeness</th>
                        <th>Cardinality</th>
                        <th>Distribution / Notes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.map((c) => {
                        const compPct =
                          rowCount && c.missing !== null
                            ? Math.max(0, Math.min(100, ((rowCount - c.missing) / rowCount) * 100))
                            : null;
                        const roleTone =
                          c.role === 'measure'
                            ? 'mint'
                            : c.role === 'temporal'
                              ? 'iris'
                              : c.role === 'identifier'
                                ? 'amber'
                                : 'blue';
                        return (
                          <tr key={c.name}>
                            <td>
                              <strong className="sota-mono">{c.name}</strong>
                            </td>
                            <td>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                <span className={`sota-chip ${roleTone}`}>{nice(c.role)}</span>
                                <small style={{ color: 'var(--text-muted)' }}>{nice(c.type)}</small>
                              </div>
                            </td>
                            <td style={{ minWidth: 165 }}>
                              {compPct !== null ? (
                                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                                    <span className="sota-mono">{compPct.toFixed(1)}%</span>
                                    <small style={{ color: 'var(--text-muted)' }}>
                                      {c.missing ? `${formatNumber(c.missing)} null` : '0 null'}
                                    </small>
                                  </div>
                                  <div className="sota-meter-track">
                                    <div
                                      className={`sota-meter-fill ${compPct < 95 ? 'amber' : ''}`}
                                      style={{ width: `${compPct}%` }}
                                    />
                                  </div>
                                </div>
                              ) : (
                                <span style={{ color: 'var(--text-muted)' }}>
                                  {c.missing === null ? 'Not recorded' : `${formatNumber(c.missing)} missing`}
                                </span>
                              )}
                            </td>
                            <td className="sota-mono">
                              {c.unique === null ? '—' : `${formatNumber(c.unique)} unique`}
                            </td>
                            <td>
                              {Object.keys(c.summary).length > 0 ? (
                                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                                  {Object.entries(c.summary)
                                    .slice(0, 4)
                                    .map(([k, v]) => (
                                      <span key={k} className="sota-chip sota-mono">
                                        {nice(k)}: {formatNumber(v, 2)}
                                      </span>
                                    ))}
                                </div>
                              ) : (
                                <small style={{ color: 'var(--text-muted)' }}>
                                  {c.description || 'Categorical / non-numeric column'}
                                </small>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty
                  title="No columns match filter"
                  description="Clear the search query or switch the semantic role filter."
                />
              )}
            </div>
          </section>

          <div className="sota-callout">
            <Info size={17} />
            <span>
              Privacy by design: only aggregate schema statistics and missing-data counts are stored here.
              Use <strong>Data &amp; Connectors → Browse &amp; preview</strong> for permission-checked,
              redacted row previews.
            </span>
          </div>
        </>
      )}
    </div>
  );
}
