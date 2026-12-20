import { CloudInput } from '../components/CloudInput';
import Drawer from '../components/Drawer';
import Dropdown from '../components/Dropdown';
import { useSession } from '../components/SessionGate';
import { useMemo, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  ArrowRight,
  Cable,
  CheckCircle2,
  Cloud,
  Database,
  Eye,
  FileSpreadsheet,
  FolderOpen,
  KeyRound,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, Status, nice, timeAgo } from '../components/Ui';
import type {
  ConnectorAsset,
  ConnectorHealth,
  ConnectorInstallation,
  ConnectorPreview,
} from '../types';

type HubTab = 'datasets' | 'installations' | 'catalog';

export default function DataSources() {
  const qc = useQueryClient();
  const { user, accounts } = useSession();
  const canAdmin = !accounts || user.permissions.includes('administer');

  const [tab, setTab] = useState<HubTab>('datasets');
  const [search, setSearch] = useState('');

  // Dataset registration drawer
  const [registerOpen, setRegisterOpen] = useState(false);
  const [cloud, setCloud] = useState(false);
  const [regSourceType, setRegSourceType] = useState<string>('local_file');
  const [uri, setUri] = useState('');
  const [regError, setRegError] = useState<string | null>(null);
  const [regBusy, setRegBusy] = useState(false);
  const [form, setForm] = useState({
    id: '',
    name: '',
    dataset_uri: 'examples/procurement_demo.csv',
    owner: user.user_id,
  });

  // Validation state per data source
  const [validatingId, setValidatingId] = useState('');
  const [validationNotes, setValidationNotes] = useState<Record<string, { status: string; message: string }>>({});

  // Connector installation drawer
  const [installOpen, setInstallOpen] = useState(false);
  const [instConnectorId, setInstConnectorId] = useState('local-file');
  const [instName, setInstName] = useState('');
  const [instCredRef, setInstCredRef] = useState('');
  const [instConfig, setInstConfig] = useState<Record<string, string>>({});
  const [instBusy, setInstBusy] = useState(false);
  const [instError, setInstError] = useState<string | null>(null);

  // Live probe & asset browser drawer
  const [probingId, setProbingId] = useState('');
  const [probeResults, setProbeResults] = useState<Record<string, ConnectorHealth>>({});
  const [probeErrors, setProbeErrors] = useState<Record<string, string>>({});
  const [browsingInst, setBrowsingInst] = useState<ConnectorInstallation | null>(null);
  const [browsePath, setBrowsePath] = useState('');
  const [previewData, setPreviewData] = useState<ConnectorPreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  const [publishNotice, setPublishNotice] = useState('');

  const sources = useQuery({ queryKey: ['data-sources'], queryFn: api.dataSources });
  const connectors = useQuery({ queryKey: ['connectors'], queryFn: api.connectors });
  const installations = useQuery({
    queryKey: ['connector-installations'],
    queryFn: api.connectorInstallations,
    retry: false,
  });
  const profiles = useQuery({
    queryKey: ['credential-profiles'],
    queryFn: api.credentialProfiles,
    retry: false,
  });
  const cloudProviders = useQuery({
    queryKey: ['cloud-providers'],
    queryFn: api.cloudProviders,
    retry: false,
  });
  const browseQuery = useQuery({
    queryKey: ['connector-browse', browsingInst?.id, browsePath],
    queryFn: () => api.browseConnectorInstallation(browsingInst!.id, browsePath),
    enabled: Boolean(browsingInst && canAdmin),
    retry: false,
  });

  const activeConnector = useMemo(
    () => (connectors.data ?? []).find((c) => c.id === instConnectorId) ?? connectors.data?.[0],
    [connectors.data, instConnectorId],
  );

  const filteredSources = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (sources.data ?? []).filter((s) =>
      !q ? true : `${s.name} ${s.id} ${s.dataset_uri} ${s.source_type} ${s.owner}`.toLowerCase().includes(q),
    );
  }, [sources.data, search]);

  const totalCloudRoots = useMemo(
    () => (cloudProviders.data ?? []).reduce((sum, p) => sum + (p.roots?.length ?? 0), 0),
    [cloudProviders.data],
  );

  async function submitDataset(e: FormEvent) {
    e.preventDefault();
    setRegBusy(true);
    setRegError(null);
    try {
      await api.registerDataSource({
        ...form,
        source_type: cloud ? 'cloud' : regSourceType,
        dataset_uri: cloud ? uri : form.dataset_uri,
      });
      await qc.invalidateQueries({ queryKey: ['data-sources'] });
      setRegisterOpen(false);
      setUri('');
      setForm({ id: '', name: '', dataset_uri: 'examples/procurement_demo.csv', owner: user.user_id });
    } catch (err) {
      setRegError(err instanceof Error ? err.message : String(err));
    } finally {
      setRegBusy(false);
    }
  }

  async function handleValidateSource(id: string) {
    setValidatingId(id);
    try {
      const res = await api.validateDataSource(id);
      setValidationNotes((prev) => ({ ...prev, [id]: res }));
      await qc.invalidateQueries({ queryKey: ['data-sources'] });
    } catch (err) {
      setValidationNotes((prev) => ({
        ...prev,
        [id]: { status: 'failed', message: err instanceof Error ? err.message : String(err) },
      }));
    } finally {
      setValidatingId('');
    }
  }

  async function submitInstallation(e: FormEvent) {
    e.preventDefault();
    if (!activeConnector) return;
    setInstBusy(true);
    setInstError(null);
    try {
      const cleanedConfig = Object.fromEntries(
        Object.entries(instConfig)
          .map(([k, v]) => [k, v.trim()])
          .filter(([, v]) => Boolean(v)),
      );
      await api.createConnectorInstallation({
        connector_id: activeConnector.id,
        name: instName.trim(),
        credential_reference: instCredRef.trim() || undefined,
        configuration: cleanedConfig,
      });
      await qc.invalidateQueries({ queryKey: ['connector-installations'] });
      setInstallOpen(false);
      setInstName('');
      setInstCredRef('');
      setInstConfig({});
      setTab('installations');
    } catch (err) {
      setInstError(err instanceof Error ? err.message : String(err));
    } finally {
      setInstBusy(false);
    }
  }

  async function handleProbe(instId: string) {
    setProbingId(instId);
    setProbeErrors((prev) => ({ ...prev, [instId]: '' }));
    try {
      const health = await api.testConnectorInstallation(instId, true);
      setProbeResults((prev) => ({ ...prev, [instId]: health }));
    } catch (err) {
      setProbeErrors((prev) => ({
        ...prev,
        [instId]: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      setProbingId('');
    }
  }

  async function handlePreviewAsset(asset: ConnectorAsset) {
    if (!browsingInst) return;
    setPreviewBusy(true);
    setPreviewErr(null);
    try {
      const res = await api.previewConnectorAsset(browsingInst.id, asset.id, 20);
      setPreviewData(res);
    } catch (err) {
      setPreviewErr(err instanceof Error ? err.message : String(err));
    } finally {
      setPreviewBusy(false);
    }
  }

  async function handlePublishAsset(asset: ConnectorAsset) {
    if (!browsingInst) return;
    setPreviewErr(null);
    setPublishNotice('');
    const slug = `${browsingInst.connector_id}_${asset.name}`
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '_')
      .replace(/^_+|_+$/g, '')
      .slice(0, 64);
    try {
      await api.publishConnectorAsset(browsingInst.id, {
        asset_id: asset.id,
        data_source_id: `${slug}_${Date.now().toString(36).slice(-4)}`,
        name: `${browsingInst.name} · ${asset.name}`,
        owner: user.user_id,
      });
      await qc.invalidateQueries({ queryKey: ['data-sources'] });
      setPublishNotice(`Published "${asset.name}" to Registered Datasets.`);
    } catch (err) {
      setPreviewErr(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="page sota-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Database size={13} /> DATA INFRASTRUCTURE &amp; CONNECTOR HUB
          </span>
          <h1>Data &amp; connectors</h1>
          <p className="sota-head-sub">
            Register reusable local or cloud datasets, test tenant-scoped connector installations, and
            browse permitted tables without exposing credentials.
          </p>
        </div>
        <div className="sota-head-actions">
          <Link className="btn btn-secondary" to="/data/explore">
            <FileSpreadsheet size={15} /> Schema explorer
          </Link>
          {canAdmin && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setInstError(null);
                setInstallOpen(true);
              }}
            >
              <Cable size={15} /> New installation
            </button>
          )}
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setRegError(null);
              setRegisterOpen(true);
            }}
          >
            <Plus size={16} /> Register dataset
          </button>
        </div>
      </header>

      {/* 4-Card Infrastructure Pulse */}
      <section className="sota-kpi-grid" aria-label="Data catalog summary">
        <article className="sota-kpi">
          <span className="sota-kpi-icon">
            <Database size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Registered datasets</span>
            <strong className="sota-kpi-value">{sources.data?.length ?? 0}</strong>
            <span className="sota-kpi-meta">Reusable workflow catalog</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon blue">
            <Cable size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Installed connectors</span>
            <strong className="sota-kpi-value">{installations.data?.length ?? 0}</strong>
            <span className="sota-kpi-meta">Workspace-isolated connections</span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon iris">
            <KeyRound size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Connector manifests</span>
            <strong className="sota-kpi-value">{connectors.data?.length ?? 0}</strong>
            <span className="sota-kpi-meta">
              {(profiles.data ?? []).filter((p) => p.configured).length} env profiles ready
            </span>
          </div>
        </article>
        <article className="sota-kpi">
          <span className="sota-kpi-icon amber">
            <Cloud size={18} />
          </span>
          <div className="sota-kpi-body">
            <span className="sota-kpi-label">Approved cloud roots</span>
            <strong className="sota-kpi-value">{totalCloudRoots}</strong>
            <span className="sota-kpi-meta">S3, GCS &amp; Azure allowlisted prefixes</span>
          </div>
        </article>
      </section>

      {/* Tabs */}
      <nav className="sota-tabs" role="tablist" aria-label="Data hub sections">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'datasets'}
          className={`sota-tab ${tab === 'datasets' ? 'is-active' : ''}`}
          onClick={() => setTab('datasets')}
        >
          Registered Datasets
          <span className="sota-tab-count">{sources.data?.length ?? 0}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'installations'}
          className={`sota-tab ${tab === 'installations' ? 'is-active' : ''}`}
          onClick={() => setTab('installations')}
        >
          Installed Connectors
          <span className="sota-tab-count">{installations.data?.length ?? 0}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'catalog'}
          className={`sota-tab ${tab === 'catalog' ? 'is-active' : ''}`}
          onClick={() => setTab('catalog')}
        >
          Provider Catalog &amp; Cloud Roots
          <span className="sota-tab-count">{connectors.data?.length ?? 0}</span>
        </button>
      </nav>

      {/* Tab 1: Registered Datasets */}
      {tab === 'datasets' && (
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Registered datasets</h2>
              <p>Validated dataset references ready for one-click investigations and scheduled monitors</p>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <label className="sota-search" style={{ minHeight: 34, flex: '0 1 240px' }}>
                <Search size={15} />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Filter datasets…"
                  aria-label="Filter registered datasets"
                />
              </label>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={sources.isFetching}
                onClick={() => void sources.refetch()}
              >
                <RefreshCw size={14} className={sources.isFetching ? 'spin' : ''} /> Refresh
              </button>
            </div>
          </div>
          <div className="sota-card-body">
            {sources.isLoading ? (
              <Loading label="Loading registered datasets…" />
            ) : sources.isError ? (
              <ErrorBox error={sources.error} />
            ) : filteredSources.length ? (
              <div className="sota-grid-2">
                {filteredSources.map((s) => {
                  const note = validationNotes[s.id];
                  const statusValue =
                    note?.status ||
                    (s.source_type === 'cloud' ? 'registered' : s.latest_validation?.status || 'registered');
                  return (
                    <article
                      key={s.id}
                      style={{
                        padding: 16,
                        borderRadius: 14,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 10,
                        minWidth: 0,
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'flex-start',
                          justifyContent: 'space-between',
                          gap: 10,
                        }}
                      >
                        <div style={{ minWidth: 0 }}>
                          <strong style={{ fontSize: 15, display: 'block' }}>{s.name}</strong>
                          <small className="sota-mono" style={{ color: 'var(--text-muted)' }}>
                            ID: {s.id}
                          </small>
                        </div>
                        <Status status={statusValue} />
                      </div>
                      <div
                        className="sota-mono"
                        style={{
                          padding: '7px 10px',
                          borderRadius: 8,
                          background: 'var(--surface)',
                          border: '1px solid var(--border-soft)',
                          color: 'var(--text-soft)',
                        }}
                      >
                        {s.dataset_uri}
                      </div>
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          flexWrap: 'wrap',
                          marginTop: 'auto',
                        }}
                      >
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          <span className="sota-chip">{nice(s.source_type)}</span>
                          <span className="sota-chip">Owner: {s.owner}</span>
                        </div>
                        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '6px 11px', fontSize: 12.5 }}
                            disabled={validatingId === s.id}
                            onClick={() => void handleValidateSource(s.id)}
                          >
                            <ShieldCheck size={14} />
                            {validatingId === s.id ? 'Checking…' : 'Validate'}
                          </button>
                          <button
                            type="button"
                            className="btn btn-primary"
                            style={{ padding: '6px 11px', fontSize: 12.5 }}
                            onClick={() =>
                              window.dispatchEvent(
                                new CustomEvent('aeai:new-workflow', {
                                  detail: `Analyze ${s.name} and identify key trends, anomalies, and opportunities.`,
                                }),
                              )
                            }
                          >
                            <Sparkles size={14} /> Investigate
                          </button>
                        </div>
                      </div>
                      {note?.message && (
                        <small style={{ fontSize: 12, color: 'var(--text-muted)' }}>{note.message}</small>
                      )}
                    </article>
                  );
                })}
              </div>
            ) : (
              <Empty
                title={sources.data?.length ? 'No datasets match filter' : 'No registered datasets yet'}
                description=" Bundled demo datasets work immediately, or register a reusable local CSV or cloud URI."
                action={
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => setRegisterOpen(true)}
                  >
                    <Plus size={15} /> Register first dataset
                  </button>
                }
              />
            )}
          </div>
        </section>
      )}

      {/* Tab 2: Live Connector Installations */}
      {tab === 'installations' && (
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Installed enterprise connectors</h2>
              <p>Run live reachability probes, browse permitted schemas or folders, and publish sources</p>
            </div>
            {canAdmin && (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setInstallOpen(true)}
              >
                <Plus size={15} /> New installation
              </button>
            )}
          </div>
          <div className="sota-card-body">
            {installations.isLoading ? (
              <Loading label="Loading connector installations…" />
            ) : installations.isError ? (
              <ErrorBox error={installations.error} />
            ) : installations.data?.length ? (
              <div className="sota-grid-2">
                {installations.data.map((inst) => {
                  const probe = probeResults[inst.id];
                  const pErr = probeErrors[inst.id];
                  return (
                    <article
                      key={inst.id}
                      style={{
                        padding: 16,
                        borderRadius: 14,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 10,
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'flex-start',
                          justifyContent: 'space-between',
                          gap: 10,
                        }}
                      >
                        <div>
                          <strong style={{ fontSize: 15, display: 'block' }}>{inst.name}</strong>
                          <small style={{ color: 'var(--text-muted)' }}>
                            Provider: <span className="sota-mono">{inst.connector_id}</span> · Updated{' '}
                            {timeAgo(inst.updated_at)}
                          </small>
                        </div>
                        <Status status={probe?.status || inst.status} />
                      </div>

                      {Object.keys(inst.configuration).length > 0 && (
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          {Object.entries(inst.configuration).map(([k, v]) => (
                            <span key={k} className="sota-chip sota-mono">
                              {k}: {v}
                            </span>
                          ))}
                        </div>
                      )}
                      {inst.credential_reference && (
                        <small className="sota-mono" style={{ color: 'var(--text-muted)' }}>
                          Secret ref: {inst.credential_reference}
                        </small>
                      )}

                      {probe && (
                        <div className="sota-callout" style={{ padding: '9px 12px', fontSize: 12.5 }}>
                          <CheckCircle2 size={15} />
                          <span>
                            <strong>Probe {probe.status.toUpperCase()}:</strong> {probe.message}
                          </span>
                        </div>
                      )}
                      {pErr && <ErrorBox error={pErr} />}

                      {canAdmin && (
                        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 'auto' }}>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={probingId === inst.id}
                            onClick={() => void handleProbe(inst.id)}
                          >
                            <Activity size={14} />
                            {probingId === inst.id ? 'Probing…' : 'Test live probe'}
                          </button>
                          <button
                            type="button"
                            className="btn btn-primary"
                            onClick={() => {
                              setBrowsingInst(inst);
                              setBrowsePath('');
                              setPreviewData(null);
                              setPreviewErr(null);
                              setPublishNotice('');
                            }}
                          >
                            <FolderOpen size={14} /> Browse &amp; preview
                          </button>
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            ) : (
              <Empty
                title="No connector installations configured"
                description="Save a scoped installation for local folders, SQLite warehouses, Snowflake, or S3-compatible object stores to browse and publish tables."
                action={
                  canAdmin ? (
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => setInstallOpen(true)}
                    >
                      <Plus size={15} /> Create installation
                    </button>
                  ) : undefined
                }
              />
            )}
          </div>
        </section>
      )}

      {/* Tab 3: Provider Catalog, Credential Profiles & Cloud Roots */}
      {tab === 'catalog' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <section className="sota-card">
            <div className="sota-card-head">
              <div>
                <h2>Supported enterprise connector manifests</h2>
                <p>Capabilities and secret-free configuration contracts declared by the backend</p>
              </div>
            </div>
            <div className="sota-card-body">
              {connectors.isLoading ? (
                <Loading />
              ) : connectors.isError ? (
                <ErrorBox error={connectors.error} />
              ) : (
                <div className="sota-grid-3">
                  {(connectors.data ?? []).map((c) => (
                    <article
                      key={c.id}
                      style={{
                        padding: 15,
                        borderRadius: 13,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 10,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong style={{ fontSize: 14.5 }}>{c.name}</strong>
                        <Status status={c.status} />
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                        <small style={{ color: 'var(--text-muted)' }}>
                          {nice(c.kind)} · {c.provider}
                        </small>
                        {typeof c.metadata?.sdk_installed === 'boolean' && (
                          <span className={`sota-chip ${c.metadata.sdk_installed ? 'mint' : ''}`}>
                            {c.metadata.sdk_installed
                              ? `SDK Ready · ${String(c.metadata.sdk_package || c.provider)}`
                              : `SDK Missing · ${String(c.metadata.sdk_package || c.provider)}`}
                          </span>
                        )}
                      </div>
                      <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                        {c.capabilities.slice(0, 4).map((cap) => (
                          <span key={cap} className="sota-chip">
                            {nice(cap)}
                          </span>
                        ))}
                      </div>
                      {canAdmin && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ marginTop: 'auto', fontSize: 12.5 }}
                          onClick={() => {
                            setInstConnectorId(c.id);
                            setInstName(`${c.name} (${user.active_workspace_id})`);
                            setInstConfig({});
                            setInstallOpen(true);
                          }}
                        >
                          Configure installation <ArrowRight size={13} />
                        </button>
                      )}
                    </article>
                  ))}
                </div>
              )}
            </div>
          </section>

          <div className="sota-grid-2">
            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h3>Allowlisted cloud storage prefixes</h3>
                  <p>Server-enforced prefixes for Amazon S3, GCS, and Azure Blob</p>
                </div>
              </div>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {(cloudProviders.data ?? []).length ? (
                  (cloudProviders.data ?? []).map((p) => (
                    <div
                      key={p.scheme}
                      style={{
                        padding: 12,
                        borderRadius: 10,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong>
                          {p.name} (<span className="sota-mono">{p.scheme}://</span>)
                        </strong>
                        <Status status={p.installed ? 'ok' : 'unavailable'} />
                      </div>
                      <small style={{ display: 'block', marginTop: 4, color: 'var(--text-muted)' }}>
                        {p.roots.length
                          ? `Approved roots: ${p.roots.join(', ')}`
                          : 'No prefixes configured in AEAI_CLOUD_ROOTS for this workspace'}
                      </small>
                    </div>
                  ))
                ) : (
                  <p className="subtle-copy" style={{ margin: 0 }}>
                    Configure <code className="sota-mono">AEAI_CLOUD_ROOTS</code> to enable direct cloud
                    CSV reads.
                  </p>
                )}
              </div>
            </section>

            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h3>Sanitized credential profiles</h3>
                  <p>Environment key presence check (secret values are never transmitted)</p>
                </div>
              </div>
              <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {(profiles.data ?? []).length ? (
                  (profiles.data ?? []).map((prof) => (
                    <div
                      key={prof.id}
                      style={{
                        padding: 12,
                        borderRadius: 10,
                        background: 'var(--surface-soft)',
                        border: '1px solid var(--border-soft)',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong className="sota-mono">{prof.id}</strong>
                        <Status status={prof.configured ? 'ok' : 'pending'} />
                      </div>
                      <small style={{ display: 'block', marginTop: 4, color: 'var(--text-muted)' }}>
                        {prof.description}
                      </small>
                    </div>
                  ))
                ) : (
                  <p className="subtle-copy" style={{ margin: 0 }}>
                    No environment credential profiles reported.
                  </p>
                )}
              </div>
            </section>
          </div>
        </div>
      )}

      {/* Drawer 1: Register Dataset */}
      {registerOpen && (
        <Drawer
          title="Register reusable dataset"
          subtitle="Save a trusted local CSV path or approved cloud storage URI in this workspace."
          onClose={() => setRegisterOpen(false)}
        >
          <form onSubmit={submitDataset} className="sota-form-grid">
            <label className="sota-field">
              <span>Source ID</span>
              <input
                required
                minLength={3}
                maxLength={100}
                placeholder="q4_procurement_ledger"
                value={form.id}
                onChange={(e) => setForm({ ...form, id: e.target.value })}
              />
            </label>
            <label className="sota-field">
              <span>Display name</span>
              <input
                required
                minLength={3}
                placeholder="Q4 Procurement Transactions"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
            <div className="sota-field">
              <span>Source provider</span>
              <Dropdown
                fullWidth
                ariaLabel="Source provider"
                value={cloud ? 'cloud' : regSourceType}
                onChange={(val) => {
                  if (val === 'cloud') {
                    setCloud(true);
                  } else {
                    setCloud(false);
                    setRegSourceType(val);
                  }
                  setRegError(null);
                }}
                options={[
                  {
                    value: 'local_file',
                    label: 'Local server file',
                    description: 'CSV, TSV, Parquet, JSONL, or Excel (.xlsx)',
                    badge: 'DuckDB',
                    badgeTone: 'mint',
                    group: 'Files & Cloud Lakes',
                  },
                  {
                    value: 'cloud',
                    label: 'Cloud object prefix',
                    description: 'Amazon S3, Google Cloud Storage, or Azure Blob',
                    badge: 'S3 / GCS / AZ',
                    badgeTone: 'blue',
                    group: 'Files & Cloud Lakes',
                  },
                  {
                    value: 'snowflake',
                    label: 'Snowflake Data Cloud',
                    description: 'snowflake://DATABASE/SCHEMA/TABLE',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'postgres',
                    label: 'PostgreSQL / RDS / Supabase / Neon',
                    description: 'postgresql://DATABASE/SCHEMA/TABLE',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'bigquery',
                    label: 'Google BigQuery',
                    description: 'bigquery://PROJECT/DATASET/TABLE',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'databricks',
                    label: 'Databricks Lakehouse SQL',
                    description: 'databricks://CATALOG/SCHEMA/TABLE',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'mysql',
                    label: 'MySQL / Aurora / Cloud SQL',
                    description: 'mysql://DATABASE/TABLE',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'duckdb',
                    label: 'DuckDB Analytical Database',
                    description: 'duckdb:///path/analytics.duckdb#table',
                    group: 'Enterprise Warehouses & Databases',
                  },
                  {
                    value: 'sqlite',
                    label: 'SQLite Database',
                    description: 'sqlite:///path/warehouse.sqlite#table',
                    group: 'Enterprise Warehouses & Databases',
                  },
                ]}
              />
            </div>
            <label className="sota-field">
              <span>Dataset owner</span>
              <input
                required
                placeholder="finance-ops"
                value={form.owner}
                onChange={(e) => setForm({ ...form, owner: e.target.value })}
              />
            </label>
            {!cloud ? (
              <label className="sota-field sota-field-wide">
                <span>Dataset path or warehouse URI</span>
                <input
                  required
                  placeholder={
                    regSourceType === 'local_file'
                      ? 'examples/procurement_demo.csv'
                      : `${regSourceType}://database/schema/table`
                  }
                  value={form.dataset_uri}
                  onChange={(e) => setForm({ ...form, dataset_uri: e.target.value })}
                />
                <small>
                  Supports CSV, TSV, Parquet, JSONL, Excel (.xlsx), or direct warehouse URIs. For browsable
                  S3 / GCS / Azure / DB catalogs, use the <strong>Connector Installations</strong> tab.
                </small>
              </label>
            ) : (
              <div className="sota-field-wide">
                <CloudInput value={uri} onChange={setUri} />
              </div>
            )}
            {regError && (
              <div className="sota-field-wide">
                <ErrorBox error={regError} />
              </div>
            )}
            <div className="sota-field-wide" style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setRegisterOpen(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={regBusy || (cloud && !uri)}>
                {regBusy ? 'Registering…' : 'Register dataset'}
              </button>
            </div>
          </form>
        </Drawer>
      )}

      {/* Drawer 2: Create Connector Installation */}
      {installOpen && (
        <Drawer
          title="New connector installation"
          subtitle="Bind a tenant-scoped connector configuration using opaque secret references—never raw passwords."
          onClose={() => setInstallOpen(false)}
        >
          <form onSubmit={submitInstallation} className="sota-form-grid">
            <div className="sota-field">
              <span>Connector provider</span>
              <Dropdown
                fullWidth
                ariaLabel="Connector provider"
                value={activeConnector?.id || ''}
                onChange={(val) => {
                  setInstConnectorId(val);
                  setInstConfig({});
                }}
                options={(connectors.data ?? []).map((c) => ({
                  value: c.id,
                  label: c.name,
                  description: `${nice(c.kind)} · ${c.provider} (${c.id})`,
                  badge: c.metadata?.sdk_installed ? 'SDK Ready' : undefined,
                  badgeTone: 'mint',
                  group:
                    c.kind === 'object_storage'
                      ? 'Cloud Object Data Lakes'
                      : c.kind === 'warehouse'
                        ? 'Enterprise Warehouses & Databases'
                        : 'Files & Integrations',
                }))}
              />
            </div>
            <label className="sota-field">
              <span>Installation name</span>
              <input
                required
                minLength={2}
                placeholder="Finance Warehouse Read-Only"
                value={instName}
                onChange={(e) => setInstName(e.target.value)}
              />
            </label>
            {(activeConnector?.configuration_fields ?? []).map((field, idx) => {
              const key = String(field.name || field.key || `field_${idx}`);
              return (
                <label key={key} className="sota-field sota-field-wide">
                  <span>
                    {String(field.label || nice(key))}
                    {field.required ? ' *' : ''}
                  </span>
                  <input
                    required={Boolean(field.required)}
                    placeholder={String(field.placeholder || '')}
                    value={instConfig[key] || ''}
                    onChange={(e) => setInstConfig((prev) => ({ ...prev, [key]: e.target.value }))}
                  />
                  {field.description && <small>{String(field.description)}</small>}
                </label>
              );
            })}
            <label className="sota-field sota-field-wide">
              <span>
                Opaque credential reference{' '}
                {activeConnector?.credential_required ? '(Required)' : '(Optional)'}
              </span>
              <input
                required={Boolean(activeConnector?.credential_required)}
                placeholder="env://SNOWFLAKE_USER/SNOWFLAKE_PASSWORD or vault://acme/data"
                value={instCredRef}
                onChange={(e) => setInstCredRef(e.target.value)}
              />
              <small>
                Never enter raw passwords or tokens. Use <code className="sota-mono">env://</code>,{' '}
                <code className="sota-mono">aws-secrets://</code>,{' '}
                <code className="sota-mono">azure-key-vault://</code>, or{' '}
                <code className="sota-mono">vault://</code>.
              </small>
            </label>
            {instError && (
              <div className="sota-field-wide">
                <ErrorBox error={instError} />
              </div>
            )}
            <div className="sota-field-wide" style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setInstallOpen(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={instBusy || !instName.trim()}>
                {instBusy ? 'Saving…' : 'Save installation'}
              </button>
            </div>
          </form>
        </Drawer>
      )}

      {/* Drawer 3: Live Asset Browser & Redacted Preview */}
      {browsingInst && (
        <Drawer
          wide
          title={`Browse · ${browsingInst.name}`}
          subtitle={`Connector: ${browsingInst.connector_id} · Path: ${browsePath || '/'}`}
          onClose={() => setBrowsingInst(null)}
        >
          {publishNotice && (
            <div className="sota-callout" role="status">
              <CheckCircle2 size={16} />
              <span>{publishNotice}</span>
            </div>
          )}
          {browsePath && (
            <div>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setBrowsePath('');
                  setPreviewData(null);
                }}
              >
                ← Back to root
              </button>
            </div>
          )}
          {browseQuery.isLoading ? (
            <Loading label="Browsing permitted connector assets…" />
          ) : browseQuery.isError ? (
            <ErrorBox error={browseQuery.error} />
          ) : (browseQuery.data?.assets ?? []).length ? (
            <div className="sota-list">
              {(browseQuery.data?.assets ?? []).map((asset) => (
                <div
                  key={asset.id}
                  className="sota-list-item"
                  style={{ cursor: 'default', flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' }}
                >
                  <div style={{ minWidth: 0 }}>
                    <strong className="sota-mono" style={{ display: 'block', fontSize: 13.5 }}>
                      {asset.name}
                    </strong>
                    <small style={{ color: 'var(--text-muted)' }}>
                      {nice(asset.kind)} · {asset.path}
                    </small>
                  </div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    {asset.can_browse && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: '5px 10px', fontSize: 12 }}
                        onClick={() => {
                          setBrowsePath(asset.path);
                          setPreviewData(null);
                        }}
                      >
                        <FolderOpen size={13} /> Open
                      </button>
                    )}
                    {asset.can_preview && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: '5px 10px', fontSize: 12 }}
                        disabled={previewBusy}
                        onClick={() => void handlePreviewAsset(asset)}
                      >
                        <Eye size={13} /> Preview rows
                      </button>
                    )}
                    {asset.can_select && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        style={{ padding: '5px 10px', fontSize: 12 }}
                        onClick={() => void handlePublishAsset(asset)}
                      >
                        <Plus size={13} /> Publish source
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <Empty
              title="No assets discovered at this path"
              description="Verify the installation root folder, database schema, or bucket prefix."
            />
          )}

          {previewErr && <ErrorBox error={previewErr} />}
          {previewBusy && <Loading label="Fetching redacted sample preview…" />}
          {previewData && (
            <section className="sota-card">
              <div className="sota-card-head">
                <div>
                  <h3>Redacted sample · {previewData.asset_name}</h3>
                  <p>Showing {previewData.rows.length} bounded sample rows (secrets automatically redacted)</p>
                </div>
              </div>
              <div className="sota-table-wrap">
                <table className="sota-table">
                  <thead>
                    <tr>
                      {previewData.columns.slice(0, 8).map((col, idx) => (
                        <th key={String(col.name ?? idx)}>{String(col.name ?? `Col ${idx + 1}`)}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {previewData.rows.slice(0, 12).map((row, rIdx) => (
                      <tr key={rIdx}>
                        {previewData.columns.slice(0, 8).map((col, cIdx) => {
                          const key = String(col.name ?? cIdx);
                          return (
                            <td key={key} className="sota-mono">
                              {String(row[key] ?? '—').slice(0, 64)}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </Drawer>
      )}
    </div>
  );
}
