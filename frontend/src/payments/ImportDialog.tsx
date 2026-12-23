import { useState, type FormEvent } from 'react';
import { Download, FileSpreadsheet, ShieldCheck, X } from 'lucide-react';
import { useMutation } from '@tanstack/react-query';
import Modal from '../components/Modal';
import { request } from '../api';
import { errorMessage, route, short, type Receipt } from './model';

export default function ImportDialog({
  runId,
  onDone,
  close,
}: {
  runId: string | null;
  onDone: (report: Receipt) => void;
  close: () => void;
}) {
  const [source, setSource] = useState('');
  const [file, setFile] = useState<File>();
  const upload = useMutation({
    mutationFn: async () => {
      if (runId) {
        const path = route + '/imports/runs/' + encodeURIComponent(runId);
        return request<Receipt>(path + '?' + new URLSearchParams({ source }), { method: 'POST' });
      }
      if (!file) throw new Error('Choose a file to import.');
      const body = new FormData();
      body.append('file', file);
      body.append('source', source);
      return request<Receipt>(route + '/imports', { method: 'POST', body });
    },
    onSuccess: onDone,
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!upload.isPending) upload.mutate();
  }
  const cancel = () => {
    if (!upload.isPending) close();
  };
  return (
    <Modal title="Import payments" className="ap-dialog" onClose={cancel}>
      <form onSubmit={submit}>
        <div className="ap-flex">
          <div>
            <span className="ap-label">Payment review</span>
            <h2>Import payments</h2>
          </div>
          <button
            type="button"
            className="ap-icon"
            aria-label="Close"
            disabled={upload.isPending}
            onClick={cancel}
          >
            <X size={18} />
          </button>
        </div>
        {runId ? (
          <div className="ap-info">
            <FileSpreadsheet size={18} /> Use the attached export from investigation {short(runId)}.
          </div>
        ) : (
          <label className="ap-field">
            Payment file
            <input
              type="file"
              required
              accept=".csv,.tsv,.xlsx"
              onChange={(event) => {
                setFile(event.target.files?.[0]);
                upload.reset();
              }}
            />
            <small>CSV, TSV or single-sheet XLSX · Up to 25,000 rows per file</small>
          </label>
        )}
        <label className="ap-field">
          Source system
          <input
            type="text"
            value={source}
            onChange={(event) => setSource(event.target.value)}
            maxLength={128}
            placeholder="e.g. Main ledger"
          />
          <small>Keep this name consistent across exports. A source column takes precedence.</small>
        </label>
        <div className="ap-format">
          <h3>Required fields</h3>
          <p>
            Posting ID, supplier, invoice ID, invoice date (YYYY-MM-DD), currency, amount and payment status.
            Use a line ID for each row of a multi-line posting.
          </p>
          <p>
            Import paid and proposed records together or in separate batches. Use the same entity and supplier
            key when comparing systems.
          </p>
          <a download href="/app/payment-review-example.csv">
            <Download size={14} /> Download example CSV
          </a>
        </div>
        <div className="ap-info">
          <ShieldCheck size={18} />
          Read-only review. This adds records to the current workspace and cannot move money.
        </div>
        {upload.isError && <div role="alert">{errorMessage(upload.error)}</div>}
        <div className="ap-buttons">
          <button type="button" className="btn btn-secondary" disabled={upload.isPending} onClick={cancel}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={upload.isPending || (!file && !runId)}>
            {upload.isPending ? 'Reconciling…' : 'Import and compare'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
