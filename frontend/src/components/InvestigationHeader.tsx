import { useState } from 'react';
import { Copy, Database, FileSpreadsheet, CalendarDays, ChevronDown } from 'lucide-react';
import type { Run, Artifact, RunDetail } from '../types';
import { Status } from './Ui';

export function sourceName(run: Run) {
  const name = run.metadata?.data_source_name;
  if (typeof name === 'string' && name.trim()) return name;
  return run.dataset_artifact_id ? 'Dataset attached' : 'No dataset';
}

export function filename(source?: Artifact) {
  if(source?.metadata?.source==='cloud_snapshot'&&typeof source.metadata.filename==='string')return source.metadata.filename;
  if (!source?.uri) return '';
  return source.uri.split(/[?#]/)[0].split(/[\\/]/).pop() || '';
}

export function RunId({ id }: { id: string }) {
  const [message, setMessage] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(id);
      setMessage('Copied');
    } catch {
      setMessage(id);
    }
  }
  return (
    <button type="button" className="run-copy" title={id} aria-label="Copy run ID" onClick={copy}>
      <Copy size={13} />
      <span aria-live="polite">{message || id.slice(0, 12) + '…'}</span>
    </button>
  );
}

export function headline(run: Run) {
  const first = run.task.trim().split('\n')[0];
  return first.length > 115 ? first.slice(0, 112).trimEnd() + '…' : first;
}

export default function InvestigationHeader({ run }: { run: RunDetail }) {
  const title = headline(run);
  const file = filename(run.artifacts.find((item) => item.id === run.dataset_artifact_id));
  return (
    <header className="investigation-heading">
      <div className="record-title">
        <h1>{title}</h1>
        <Status status={run.status} />
      </div>
      <div className="record-properties">
        <span>
          <CalendarDays size={15} />
          Created {new Date(run.created_at).toLocaleString()}
        </span>
        <span>
          <Database size={15} />
          {sourceName(run)}
        </span>
        {file && (
          <span>
            <FileSpreadsheet size={15} />
            {file}
          </span>
        )}
        <RunId id={run.id} />
      </div>
      {run.task.trim() !== title && (
        <details>
          <summary>
            Full objective <ChevronDown size={15} />
          </summary>
          <p>{run.task}</p>
        </details>
      )}
    </header>
  );
}
