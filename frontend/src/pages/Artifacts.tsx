import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  BarChart3,
  BookOpenText,
  FileCode2,
  FileStack,
  FolderOpen,
  LayoutDashboard,
  Sparkles,
} from 'lucide-react';
import { api } from '../api';
import { ArtifactExplorer } from '../components/ArtifactExplorer';
import Dropdown from '../components/Dropdown';
import { Empty, ErrorBox, Loading, Status, nice, timeAgo } from '../components/Ui';
import type { Artifact } from '../types';
import './report-gallery.css';

export default function Artifacts() {
  const {
    data: runs = [],
    isError: runsError,
    error: runsFailure,
  } = useQuery({ queryKey: ['runs'], queryFn: api.runs });

  const sorted = useMemo(
    () => [...runs].sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at)),
    [runs],
  );
  const [selectedRun, setSelectedRun] = useState('');
  const activeRun = selectedRun || sorted[0]?.id || '';

  const query = useQuery({
    queryKey: ['artifacts', activeRun],
    queryFn: () => api.artifacts(activeRun),
    enabled: Boolean(activeRun),
  });
  const artifacts: Artifact[] = query.data ?? [];
  const currentRun = sorted.find((r) => r.id === activeRun);

  const reportCount = artifacts.filter((a) => a.type === 'report').length;
  const dashboardCount = artifacts.filter((a) => a.type === 'dashboard').length;
  const chartCount = artifacts.filter((a) => a.type === 'chart').length;
  const evidenceCount = artifacts.filter(
    (a) => !['report', 'dashboard', 'chart', 'dataset'].includes(a.type),
  ).length;

  return (
    <div className="page sota-page reports-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <FileStack size={13} /> DELIVERABLES &amp; PROVENANCE VAULT
          </span>
          <h1>Deliverables vault</h1>
          <p className="sota-head-sub">
            Preview executive HTML reports, export PDFs, inspect interactive dashboards, and download
            agent-verified evidence artifacts.
          </p>
        </div>
        <div className="sota-head-actions">
          <Dropdown
            icon={<FolderOpen size={15} />}
            ariaLabel="Choose workflow"
            placeholder="Choose an investigation"
            maxWidth={340}
            value={activeRun}
            onChange={(val) => setSelectedRun(val)}
            options={sorted.map((r) => ({
              value: r.id,
              label: r.task.slice(0, 74),
              description: `${timeAgo(r.updated_at)} · ${r.id.slice(0, 14)}`,
              badge: nice(r.status),
              badgeTone: r.status === 'completed' ? 'mint' : 'neutral',
            }))}
          />
          {activeRun && (
            <Link to={`/workflows/${encodeURIComponent(activeRun)}`} className="btn btn-secondary">
              Investigation details <ArrowRight size={14} />
            </Link>
          )}
        </div>
      </header>

      {runsError ? (
        <ErrorBox error={runsFailure} />
      ) : !activeRun ? (
        <Empty
          title="No deliverables generated yet"
          description="Start an investigation to automatically produce executive briefings, charts, dashboards, and evaluation certificates."
          action={
            <Link to="/" className="btn btn-primary">
              <Sparkles size={16} /> Start an investigation
            </Link>
          }
        />
      ) : query.isLoading ? (
        <Loading label="Loading saved deliverables…" />
      ) : query.isError ? (
        <ErrorBox error={query.error} />
      ) : (
        <>
          <section className="sota-kpi-grid" aria-label="Deliverable counts">
            <article className="sota-kpi">
              <span className="sota-kpi-icon">
                <BookOpenText size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Executive reports</span>
                <strong className="sota-kpi-value">{reportCount}</strong>
                <span className="sota-kpi-meta">Previewable HTML &amp; PDF export</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon blue">
                <LayoutDashboard size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Dashboards</span>
                <strong className="sota-kpi-value">{dashboardCount}</strong>
                <span className="sota-kpi-meta">Self-contained visual briefings</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon iris">
                <BarChart3 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Generated charts</span>
                <strong className="sota-kpi-value">{chartCount}</strong>
                <span className="sota-kpi-meta">Source-reconciled visuals</span>
              </div>
            </article>
            <article className="sota-kpi">
              <span className="sota-kpi-icon amber">
                <FileCode2 size={18} />
              </span>
              <div className="sota-kpi-body">
                <span className="sota-kpi-label">Evidence &amp; code</span>
                <strong className="sota-kpi-value">{evidenceCount}</strong>
                <span className="sota-kpi-meta">KPI JSON, schema &amp; scripts</span>
              </div>
            </article>
          </section>

          {currentRun && (
            <div
              className="sota-card"
              style={{
                padding: '13px 18px',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', minWidth: 0 }}>
                <span className="sota-chip mint">ACTIVE INVESTIGATION</span>
                <strong style={{ fontSize: 14 }}>{currentRun.task.split('\n')[0]}</strong>
                <small style={{ color: 'var(--text-muted)' }}>Updated {timeAgo(currentRun.updated_at)}</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <Status status={currentRun.status} />
                <Link
                  to={`/visualizations?run=${encodeURIComponent(activeRun)}`}
                  className="btn btn-secondary"
                  style={{ padding: '6px 12px', fontSize: 12.5 }}
                >
                  Open in Studio <ArrowRight size={13} />
                </Link>
              </div>
            </div>
          )}

          <ArtifactExplorer key={activeRun} artifacts={artifacts} />
        </>
      )}
    </div>
  );
}
