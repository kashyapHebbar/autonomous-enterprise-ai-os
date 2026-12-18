import { CloudInput } from '../components/CloudInput';
import { useSession } from '../components/SessionGate';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Cable,
  CheckCircle2,
  Database,
  ExternalLink,
  FileSpreadsheet,
  Plus,
  Server,
  ArrowRight,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, PageHeader, Panel, Refresh, Status, nice } from '../components/Ui';
export default function DataSources() {
  const qc = useQueryClient();
  const { user } = useSession();
  const [cloud, setCloud] = useState(false),
    [uri, setUri] = useState('');
  const [open, setOpen] = useState(false),
    [error, setError] = useState<string | null>(null),
    [busy, setBusy] = useState(false),
    [form, setForm] = useState({
      id: '',
      name: '',
      dataset_uri: 'examples/procurement_demo.csv',
      owner: user.user_id,
    });
  const sources = useQuery({ queryKey: ['data-sources'], queryFn: api.dataSources });
  const connectors = useQuery({ queryKey: ['connectors'], queryFn: api.connectors });
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.registerDataSource({
        ...form,
        source_type: cloud ? 'cloud' : 'local_file',
        dataset_uri: cloud ? uri : form.dataset_uri,
      });
      await qc.invalidateQueries({ queryKey: ['data-sources'] });
      setOpen(false);
      setUri('');
      setForm({ id: '', name: '', dataset_uri: 'examples/procurement_demo.csv', owner: user.user_id });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="page">
      <PageHeader
        eyebrow="DATA INFRASTRUCTURE"
        title="Data & connectors"
        description="Manage trusted datasets and discover the sources available to your workflows."
        action={
          <button className="btn btn-primary" onClick={() => setOpen((o) => !o)}>
            <Plus size={17} />
            {open ? 'Close' : 'Register dataset'}
          </button>
        }
      />
      {open && (
        <Panel title="Register dataset" description="Save a local or cloud reference in this workspace.">
          <form onSubmit={submit} className="form-grid">
            <label>
              Source ID
              <input
                required
                minLength={3}
                maxLength={100}
                placeholder="my_procurement_data"
                value={form.id}
                onChange={(e) => setForm({ ...form, id: e.target.value })}
              />
            </label>
            <label>
              Display name
              <input
                required
                minLength={3}
                placeholder="Procurement transactions"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
            <label>
              Storage location
              <select
                value={cloud ? 'cloud' : 'local'}
                onChange={(e) => {
                  setCloud(e.target.value === 'cloud');
                  setError(null);
                }}
              >
                <option value="local">Local file</option>
                <option value="cloud">Cloud storage</option>
              </select>
            </label>
            {!cloud && (
              <label>
                Dataset path
                <input
                  required
                  placeholder="examples/procurement_demo.csv"
                  value={form.dataset_uri}
                  onChange={(e) => setForm({ ...form, dataset_uri: e.target.value })}
                />
              </label>
            )}
            <label>
              Owner
              <input
                required
                placeholder="local-operator"
                value={form.owner}
                onChange={(e) => setForm({ ...form, owner: e.target.value })}
              />
            </label>
            <div className="form-full">
              {cloud ? (
                <CloudInput value={uri} onChange={setUri} />
              ) : (
                <p className="subtle-copy">
                  Use a CSV path accessible to the server. For a private workspace, use data/
                  {user.organization_id}/ or a bundled example.
                </p>
              )}
              {error && <ErrorBox error={error} />}
              <button className="btn btn-primary" disabled={busy || (cloud && !uri)} type="submit">
                {busy ? 'Registering…' : 'Register dataset'}
              </button>
            </div>
          </form>
        </Panel>
      )}
      <div className="ux-data-explorer-cta">
        <div>
          <FileSpreadsheet size={22} />
          <span>
            <strong>Want to understand a dataset before reviewing the results?</strong>
            <small>
              Explore the saved column descriptions, types, and missing-data counts from completed runs.
            </small>
          </span>
        </div>
        <Link className="btn btn-secondary" to="/data/explore">
          Explore dataset <ArrowRight size={15} />
        </Link>
      </div>
      <div className="data-quick-row">
        <div>
          <Database size={19} />
          <span>
            <strong>{sources.data?.length ?? 0}</strong> registered data sources
          </span>
        </div>
        <div>
          <Cable size={19} />
          <span>
            <strong>{connectors.data?.length ?? 0}</strong> connector definitions
          </span>
        </div>
        <div>
          <Server size={19} />
          <span>Local backend connection</span>
        </div>
      </div>
      <Panel
        title="Registered datasets"
        description="Existing source references from the FastAPI catalog"
        action={<Refresh onClick={() => void sources.refetch()} loading={sources.isFetching} />}
      >
        {sources.isLoading ? (
          <Loading />
        ) : sources.isError ? (
          <ErrorBox error={sources.error} />
        ) : sources.data?.length ? (
          <div className="data-card-grid">
            {sources.data.map((s) => (
              <div className="source-card" key={s.id}>
                <div className="source-card-head">
                  <div className="source-large-icon">
                    <FileSpreadsheet size={20} />
                  </div>
                  <Status
                    status={
                      s.source_type === 'cloud' ? 'registered' : s.latest_validation?.status || 'registered'
                    }
                  />
                </div>
                <h3>{s.name}</h3>
                <p>{s.dataset_uri}</p>
                <div className="source-card-meta">
                  <span>{nice(s.source_type)}</span>
                  <span>{s.owner}</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Empty
            title="No registered data sources"
            description="You can use demo datasets immediately or register local and cloud sources above."
          />
        )}
      </Panel>
      <Panel title="Connector catalog" description="Providers known to the existing backend">
        {connectors.isLoading ? (
          <Loading />
        ) : connectors.isError ? (
          <ErrorBox error={connectors.error} />
        ) : (
          <div className="connector-grid">
            {connectors.data?.map((c) => (
              <div className="connector-card" key={c.id}>
                <div className="connector-icon">
                  <Cable size={20} />
                </div>
                <div>
                  <h3>{c.name}</h3>
                  <p>
                    {nice(c.kind)} · {c.provider}
                  </p>
                  <div className="connector-tags">
                    {c.capabilities.slice(0, 3).map((x) => (
                      <span key={x}>{nice(x)}</span>
                    ))}
                  </div>
                </div>
                <ExternalLink size={15} className="connector-arrow" />
              </div>
            ))}
          </div>
        )}
      </Panel>
      <div className="inline-notice">
        <CheckCircle2 size={17} />
        <span>
          Connector definitions are not proof of an active live installation. Use the original connector
          explorer for installation testing and asset browsing until those flows are migrated.
        </span>
      </div>
    </div>
  );
}
