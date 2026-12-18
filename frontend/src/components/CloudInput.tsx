import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Cloud, CloudCog, CloudSun } from 'lucide-react';
import { api } from '../api';
import { useSession } from './SessionGate';
import { ErrorBox, Loading } from './Ui';

const examples: Record<string, string> = {
  s3: 's3://bucket/folder/data.csv',
  gs: 'gs://bucket/folder/data.csv',
  az: 'az://account/container/folder/data.csv',
};
export function CloudInput({ value, onChange }: { value: string; onChange: (uri: string) => void }) {
  const { user } = useSession();
  const query = useQuery({ queryKey: ['cloud-providers'], queryFn: api.cloudProviders });
  const [current, setCurrent] = useState(value.split(':')[0]);
  const [path, setPath] = useState(value);
  if (query.isError) return <ErrorBox error={query.error} />;
  if (!query.data) return <Loading label="Checking workspace storage…" />;
  const provider =
    query.data.find((item) => item.scheme === current) ??
    query.data.find((item) => item.installed && item.roots.length) ??
    query.data[0];
  const enabled = provider.installed && provider.roots.length > 0;
  function edit(input: string) {
    setPath(input);
    const uri = input.trim();
    onChange(
      enabled &&
        provider.roots.some((root) => uri.startsWith(root)) &&
        /\.csv$/i.test(uri) &&
        !/[?#]/.test(uri)
        ? uri
        : '',
    );
  }
  return (
    <section className="cloud-input">
      <div className="storage-options" role="group" aria-label="Cloud provider">
        {query.data.map((item, i) => {
          const Icon = [Cloud, CloudSun, CloudCog][i] ?? Cloud;
          return (
            <button
              type="button"
              aria-pressed={item.scheme === provider.scheme}
              key={item.scheme}
              onClick={() => {
                setCurrent(item.scheme);
                setPath('');
                onChange('');
              }}
            >
              <Icon size={19} />
              <strong>{item.name}</strong>
              <small>
                {!item.installed ? 'SDK missing' : item.roots.length ? 'Location enabled' : 'Setup required'}
              </small>
            </button>
          );
        })}
      </div>
      {enabled ? (
        <>
          <label className="ux-field">
            Cloud object URI
            <input
              autoComplete="off"
              spellCheck={false}
              value={path}
              onChange={(e) => edit(e.target.value)}
              placeholder={examples[provider.scheme]}
              maxLength={2048}
            />
          </label>
          <div className="cloud-roots">
            Allowed locations{' '}
            {provider.roots.map((root) => (
              <button key={root} type="button" onClick={() => edit(root)}>
                {root}
              </button>
            ))}
          </div>
          {path && !value && (
            <small>Use an approved prefix and a direct .csv path without a query string.</small>
          )}
        </>
      ) : (
        <div className="cloud-setup">
          <b>{provider.name} needs setup</b>
          <p>
            {provider.installed
              ? 'Ask the server administrator to allow a location for this workspace in AEAI_CLOUD_ROOTS.'
              : 'Install the cloud-inputs extra on the server.'}
          </p>
          <code>
            {user.organization_id} / {user.active_workspace_id}
          </code>
          <code>{examples[provider.scheme]}</code>
        </div>
      )}
      <p>
        UTF-8 CSV up to 50 MiB. The server reads a snapshot at the start of each run. Use a direct path
        without keys or signed URLs.
      </p>
    </section>
  );
}
