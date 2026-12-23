import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient, useMutation } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  ChevronRight,
  Download,
  FileUp,
  ReceiptText,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import { request } from '../api';
import { useSession } from '../components/SessionGate';
import ImportDialog from '../payments/ImportDialog';
import DecisionDialog from '../payments/DecisionDialog';
import CasePanel from '../payments/CasePanel';
import {
  amount,
  caseUrl,
  errorMessage,
  route,
  short,
  states,
  when,
  type Action,
  type Proof,
  type Queue,
  type Receipt,
  type Review,
} from '../payments/model';

const size = 25;
const measures = [
  ['possible', 'Potential exposure'],
  ['pending', 'Awaiting verification'],
  ['prevented', 'Verified prevention'],
  ['recovered', 'Cash recovered'],
] as const;

function Register({ data }: { data: Queue }) {
  const entries = Object.entries(data.currencies);
  const download = useMutation({
    mutationFn: () => request<string>(route + '/register.csv'),
    onSuccess: (csv) => {
      const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'verified-savings.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  });
  return (
    <section className="sota-card ap-register" aria-label="Savings register">
      <div className="ap-flex">
        <h2>Savings register</h2>
        <button className="ap-link" onClick={() => download.mutate()} disabled={download.isPending}>
          <Download size={14} /> Export verified CSV
        </button>
      </div>
      {download.isError && <p role="alert">{errorMessage(download.error)}</p>}
      {entries.length > 0 ? (
        <div className="ap-totals">
          {measures.map(([key, label]) => (
            <div key={key} className={'ap-metric ap-' + key}>
              <span>{label}</span>
              {entries.map(([unit, values]) => (
                <strong key={unit}>
                  {amount(key === 'recovered' ? data.cash_recovered[unit] : values[key], unit)}
                </strong>
              ))}
            </div>
          ))}
        </div>
      ) : (
        <p>Verified savings appear here once a reviewer confirms a correction.</p>
      )}
      {Object.entries(data.verified_recoveries).map(([unit, values]) => (
        <p className="ap-breakdown" key={unit}>
          Verified credits {amount(values.credit, unit)} · Reversals {amount(values.reversal, unit)}
        </p>
      ))}
    </section>
  );
}

function RecentImports({ data }: { data: Queue }) {
  return (
    <details className="sota-card ap-fold ap-recent">
      <summary>Recent imports · {data.import_count} total</summary>
      {data.imports.map((item) => (
        <div key={item.id}>
          <div className="ap-flex">
            <strong>{item.sources.join(' · ')}</strong>
            <time dateTime={item.at}>{when(item.at)}</time>
          </div>
          <p>
            {short(item.id)} · {item.actor} · {item.rows} rows · {item.added} added · {item.updated} updated ·{' '}
            {item.unchanged} unchanged · {item.new_cases} new cases {item.replayed && ' · Reimport'}
          </p>
          {Object.entries(item.totals).map(([cur, totals]) => (
            <p key={cur}>
              {Object.entries(totals)
                .map(([k, v]) => k + ' ' + amount(v, cur))
                .join(' · ')}
            </p>
          ))}
        </div>
      ))}
    </details>
  );
}

type Dialog = { review: Review; action: Action; proof?: Proof };
export default function PaymentReview() {
  const { user } = useSession();
  const canWrite = user.permissions.includes('runs:write');
  const canApprove = user.permissions.includes('runs:approve');
  const [params, setParams] = useSearchParams();
  const runId = params.get('run');
  const [upload, setUpload] = useState(false);
  const [dialog, setDialog] = useState<Dialog>();
  const [receipt, setReceipt] = useState<Receipt>();
  const [status, setStatus] = useState('all');
  const [currency, setCurrency] = useState('');
  const [text, setText] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState('');
  const detailRef = useRef<HTMLDivElement>(null);
  const client = useQueryClient();
  const scope = [route, user.organization_id, user.active_workspace_id, user.user_id];
  const query = new URLSearchParams({
    status,
    currency,
    search,
    offset: String(offset),
    limit: String(size),
  });
  const queue = useQuery({
    queryKey: [...scope, 'queue', query.toString()],
    queryFn: () => request<Queue>(route + '?' + query),
  });
  const data = queue.data;
  const rows = data?.cases || [];
  const current = rows.find((r) => r.id === selected) || rows[0];
  const id = current?.id;
  const detail = useQuery({
    queryKey: [...scope, 'case', id, current?.version],
    queryFn: () => request<Review>(caseUrl(id)),
    enabled: Boolean(id),
  });
  const review = detail.data;
  const refresh = () => {
    setDialog(undefined);
    void client.invalidateQueries({ queryKey: scope });
  };
  const reset = () => {
    setStatus('all');
    setCurrency('');
    setText('');
    setSearch('');
    setOffset(0);
    setSelected('');
  };
  const closeUpload = () => {
    setUpload(false);
    if (runId) setParams({}, { replace: true });
  };
  useEffect(() => {
    const timer = setTimeout(() => {
      if (search !== text.trim()) {
        setSearch(text.trim());
        setOffset(0);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [text, search]);
  useEffect(() => {
    if (data && offset > 0 && offset >= data.matched) setOffset(0);
  }, [data, offset]);
  function choose(next: string) {
    setSelected(next);
    if (window.matchMedia('(max-width: 960px)').matches)
      detailRef.current?.scrollIntoView({ block: 'start' });
  }
  function changed(next: Review) {
    client.setQueryData([...scope, 'case', next.id, next.version], next);
    client.setQueryData([...scope, 'case', next.id, next.version - 1], next);
    setSelected(next.id);
    setDialog(undefined);
    void client.invalidateQueries({ queryKey: [...scope, 'queue'] });
  }
  const empty = data?.import_count === 0;
  return (
    <div className="page sota-page ap-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <ReceiptText size={15} /> Accounts payable
          </span>
          <h1>Payment review</h1>
          <p className="sota-head-sub">
            Compare proposed and paid invoices across imports. Only verified outcomes count as savings.
          </p>
        </div>
        <div className="sota-head-actions">
          <button
            className="btn btn-secondary"
            aria-label="Refresh payment review"
            onClick={refresh}
            disabled={queue.isFetching}
          >
            <RefreshCw size={15} />
          </button>
          {canWrite && (
            <button className="btn btn-primary" onClick={() => setUpload(true)}>
              <FileUp size={16} /> Import payments
            </button>
          )}
        </div>
      </header>
      {receipt && (
        <div className="ap-notice ap-flex" role="status">
          <div>
            <strong>{receipt.replayed ? 'Already imported' : 'Comparison complete'}</strong> · {receipt.added}{' '}
            added · {receipt.updated} updated · {receipt.unchanged} unchanged · {receipt.new_cases} new cases
          </div>
          <button
            className="ap-icon"
            aria-label="Dismiss import result"
            onClick={() => setReceipt(undefined)}
          >
            <X size={16} />
          </button>
        </div>
      )}
      {queue.isError && <p role="alert">{errorMessage(queue.error)}</p>}
      {queue.isPending && !search && !offset && status === 'all' && !currency && (
        <p role="status">Loading payment review…</p>
      )}
      {empty ? (
        <section className="sota-card ap-start">
          <ReceiptText size={36} />
          <h2>Start with a paid ledger and a payment batch</h2>
          <p>
            Import CSV, TSV or XLSX files together or one at a time. Include stable posting IDs so each
            payment is counted once. Keep a shared supplier key across accounting systems.
          </p>
          <a className="btn btn-secondary" href="/app/payment-review-example.csv" download>
            <Download size={15} /> Download example CSV
          </a>
          {!canWrite && <p>Ask a workspace editor to import payments.</p>}
        </section>
      ) : (
        <>
          {data && <Register data={data} />}
          <div className="ap-workbench">
            <section className="sota-card ap-queue" aria-label="Review queue">
              <div className="ap-flex">
                <h2>Review queue</h2>
                <span>{data ? data.open + ' open · ' + data.total + ' total' : 'Updating…'}</span>
              </div>
              <div className="ap-filters">
                <label>
                  <Search size={15} />
                  <input
                    type="search"
                    value={text}
                    aria-label="Search payments"
                    maxLength={150}
                    placeholder="Supplier, invoice or assignee"
                    onChange={(e) => setText(e.target.value)}
                  />
                </label>
                <select
                  aria-label="Filter by status"
                  value={status}
                  onChange={(e) => {
                    setStatus(e.target.value);
                    setOffset(0);
                  }}
                >
                  <option value="all">All cases</option>
                  <option value="open">Open only</option>
                  {Object.entries(states).map(([v, label]) => (
                    <option key={v} value={v}>
                      {label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Filter by currency"
                  value={currency}
                  onChange={(e) => {
                    setCurrency(e.target.value);
                    setOffset(0);
                  }}
                >
                  <option value="">All currencies</option>
                  {Object.keys(data?.currencies || {}).map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
              </div>
              <div className="ap-list">
                {rows.map((row) => (
                  <button key={row.id} onClick={() => choose(row.id)} aria-pressed={row.id === id}>
                    <div className="ap-flex">
                      <strong>{row.supplier}</strong>
                      <ChevronRight size={16} />
                    </div>
                    <span>
                      {row.invoice_id} · {row.entity}
                    </span>
                    <div className="ap-flex">
                      <span className={'ap-state ap-' + row.state}>{states[row.state]}</span>
                      <b>{amount(row.amount, row.currency)}</b>
                    </div>
                  </button>
                ))}
              </div>
              {data && rows.length === 0 && (
                <p>
                  No matching cases.{' '}
                  <button className="ap-link" onClick={reset}>
                    Clear filters
                  </button>
                </p>
              )}
              {data && data.matched > size && (
                <div className="ap-flex ap-pages">
                  <button
                    className="ap-icon"
                    aria-label="Previous cases"
                    disabled={!offset}
                    onClick={() => setOffset(offset - size)}
                  >
                    <ArrowLeft size={16} />
                  </button>
                  {offset + 1}–{offset + rows.length} of {data.matched}
                  <button
                    className="ap-icon"
                    aria-label="Next cases"
                    disabled={offset + size >= data.matched}
                    onClick={() => setOffset(offset + size)}
                  >
                    <ArrowRight size={16} />
                  </button>
                </div>
              )}
            </section>
            <div className="ap-selected" ref={detailRef}>
              {detail.isError && <p role="alert">{errorMessage(detail.error)}</p>}
              {data && review && id && (
                <CasePanel
                  key={id}
                  review={review}
                  canWrite={canWrite}
                  canApprove={canApprove}
                  actor={user.user_id}
                  independent={data.independent_approval}
                  decide={(action, proof) => setDialog({ action, proof, review })}
                />
              )}
              {id && detail.isPending && <p role="status">Loading evidence…</p>}
              {data && !id && (
                <div className="sota-card ap-start">
                  <h2>{data.total ? 'No cases in this view' : 'No duplicate payments found'}</h2>
                  <p>
                    {data.total
                      ? 'Try a different search or filter.'
                      : 'Future imports will also be compared with the payments already on file.'}
                  </p>
                </div>
              )}
            </div>
          </div>
          {data && <RecentImports data={data} />}
        </>
      )}
      {canWrite && (upload || runId) && (
        <ImportDialog
          runId={runId}
          close={closeUpload}
          onDone={(result) => {
            setReceipt(result);
            closeUpload();
            reset();
            refresh();
          }}
        />
      )}
      {dialog && (
        <DecisionDialog
          {...dialog}
          close={() => setDialog(undefined)}
          onChanged={changed}
          refresh={refresh}
        />
      )}
    </div>
  );
}
