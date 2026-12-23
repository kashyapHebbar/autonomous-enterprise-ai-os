import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import {
  ArrowRight,
  ArrowUpDown,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Filter,
  Layers,
  ListFilter,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { api } from '../api';
import { Empty, ErrorBox, Loading, nice } from '../components/Ui';
import Composer from '../components/Composer';
import Modal from '../components/Modal';
import RunTable from '../components/RunTable';
import { sourceName } from '../components/InvestigationHeader';
import { templates } from '../components/QuickStartWizard';
import TemplateArt from '../components/TemplateArt';
import type { Run } from '../types';

const groups = [
  { key: 'all', title: 'All', icon: Layers },
  { key: 'active', title: 'In progress', icon: LoaderCircle },
  { key: 'attention', title: 'Needs attention', icon: CircleAlert },
  { key: 'completed', title: 'Completed', icon: CheckCircle2 },
];
const descriptions = [
  'Spot duplicate invoices and unusual spending.',
  'Compare products, regions and sales trends.',
  'Find missing values and inconsistent records.',
];
const pageSize = 10;
const statuses = [
  'all',
  'active',
  'attention',
  'pending',
  'queued',
  'running',
  'waiting_for_approval',
  'completed',
  'failed',
  'cancelled',
];
function matches(run: Run, filter: string) {
  if (filter === 'all') return true;
  if (filter === 'attention') return ['failed', 'waiting_for_approval'].includes(run.status);
  if (filter === 'active') return ['pending', 'queued', 'running'].includes(run.status);
  return run.status === filter;
}

export default function Workflows() {
  const [custom, setCustom] = useState(false);
  const [params, setParams] = useSearchParams();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 7000 });
  const runs = query.data ?? [];
  const status = statuses.includes(params.get('status') || '') ? params.get('status')! : 'all';
  const [search, setSearch] = useState('');
  const sort = params.get('sort') || 'updated';
  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (key !== 'page') next.delete('page');
    if (
      !value ||
      (key === 'status' && value === 'all') ||
      (key === 'sort' && value === 'updated') ||
      (key === 'page' && value === '1')
    )
      next.delete(key);
    else next.set(key, value);
    if (next.toString() !== params.toString()) setParams(next, { replace: true, preventScrollReset: true });
  }
  const searched = useMemo(() => {
    const term = search.trim().toLowerCase();
    return term
      ? runs.filter((r) => [r.task, r.id, sourceName(r)].some((v) => v.toLowerCase().includes(term)))
      : runs;
  }, [runs, search]);
  const filtered = useMemo(
    () =>
      searched
        .filter((r) => matches(r, status))
        .sort((a, b) => {
          if (sort === 'name') return a.task.localeCompare(b.task);
          if (sort === 'oldest') return Date.parse(a.created_at) - Date.parse(b.created_at);
          if (sort === 'newest') return Date.parse(b.created_at) - Date.parse(a.created_at);
          return Date.parse(b.updated_at) - Date.parse(a.updated_at);
        }),
    [searched, sort, status],
  );
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const page = Math.max(1, Math.min(pages, Math.floor(Number(params.get('page')) || 1)));
  const start = (page - 1) * pageSize;
  const refresh = () => {
    void query.refetch();
    void client.invalidateQueries({ queryKey: ['investigation-preview'] });
  };
  return (
    <div className="page investigations-page">
      <header className="investigations-head">
        <div>
          <h1>Investigations</h1>
          <p>Start an analysis, follow agent progress and review results.</p>
        </div>
        <div className="investigation-create">
          <button type="button" className="btn btn-secondary" onClick={() => setCustom(true)}>
            <SlidersHorizontal size={16} />
            Custom setup
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => window.dispatchEvent(new Event('aeai:new-workflow'))}
          >
            <Plus size={18} />
            New investigation
          </button>
        </div>
      </header>
      {custom && (
        <Modal className="investigation-setup" title="Custom setup" onClose={() => setCustom(false)}>
          <header>
            <h2>Custom investigation</h2>
            <button
              type="button"
              className="icon-button"
              aria-label="Close custom setup"
              onClick={() => setCustom(false)}
            >
              <X size={19} />
            </button>
          </header>
          <Composer compact />
        </Modal>
      )}
      <section className="investigation-templates" aria-label="Start from a template">
        {templates.map((template, index) => (
          <button
            type="button"
            key={template.name}
            onClick={() => window.dispatchEvent(new CustomEvent('aeai:new-workflow', { detail: index }))}
          >
            <TemplateArt index={index} />
            <strong>{template.name}</strong>
            <span>{descriptions[index]}</span>
            <b>
              Use template <ArrowRight size={15} />
            </b>
          </button>
        ))}
      </section>
      <section className="history-library" aria-label="Investigation history">
        <header>
          <h2>Investigation history</h2>
          <div className="history-poll">
            <span className={query.isError ? 'poll-error' : ''}>
              <i />
              {query.isError ? 'Update failed' : query.data ? 'Live' : 'Connecting'}
            </span>
            <button
              type="button"
              disabled={query.isFetching}
              onClick={refresh}
              aria-label="Refresh investigations"
              title="Auto-refreshes every 7 seconds"
            >
              <RefreshCw size={16} className={query.isFetching ? 'spin' : ''} />
            </button>
          </div>
        </header>
        <div role="group" aria-label="Investigation groups" className="history-groups">
          {groups.map(({ key, title, icon: Icon }) => (
            <button
              type="button"
              key={key}
              aria-pressed={status === key}
              onClick={() => update('status', key)}
            >
              <Icon size={16} />
              {title}
              <span>{query.data ? searched.filter((r) => matches(r, key)).length : '–'}</span>
            </button>
          ))}
        </div>
        <div className="history-tools">
          <div>
            <Search size={17} />
            <input
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                update('page', '1');
              }}
              placeholder="Search objective, dataset or run ID"
              aria-label="Search workflows"
            />
            {search && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => {
                  setSearch('');
                  update('page', '1');
                }}
              >
                <X size={15} />
              </button>
            )}
          </div>
          <div>
            <Filter size={15} />
            <select
              aria-label="Filter workflow status"
              value={status}
              onChange={(e) => update('status', e.target.value)}
            >
              {statuses.map((key) => (
                <option key={key} value={key}>
                  {key === 'all'
                    ? 'All statuses'
                    : groups.find((group) => group.key === key)?.title || nice(key)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <ArrowUpDown size={16} />
            <select
              aria-label="Sort investigations"
              value={sort}
              onChange={(e) => update('sort', e.target.value)}
            >
              <option value="updated">Last updated</option>
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="name">Objective A–Z</option>
            </select>
          </div>
        </div>
        {query.isError && <ErrorBox error={query.error} />}
        {query.isLoading ? (
          <Loading label="Loading investigations…" />
        ) : (
          query.data &&
          (filtered.length ? (
            <RunTable runs={filtered.slice(start, start + pageSize)} key={page} />
          ) : runs.length ? (
            <Empty
              title="No matching investigations"
              description="Try a different search or change the selected status."
              action={
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => {
                    setSearch('');
                    setParams({}, { replace: true });
                  }}
                >
                  <ListFilter size={15} />
                  Clear filters
                </button>
              }
            />
          ) : (
            <Empty
              title="Your first investigation starts here"
              description="Choose a template above or create a new investigation with your own question."
              action={
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => window.dispatchEvent(new Event('aeai:new-workflow'))}
                >
                  <Plus size={16} />
                  Get started
                </button>
              }
            />
          ))
        )}
        {filtered.length > 0 && (
          <footer>
            <span aria-live="polite">
              Showing{' '}
              {pages > 1 ? start + 1 + '–' + Math.min(start + pageSize, filtered.length) : filtered.length} of{' '}
              {filtered.length} {filtered.length === 1 ? 'investigation' : 'investigations'}
            </span>
            {pages > 1 && (
              <div>
                <button
                  type="button"
                  disabled={page === 1}
                  aria-label="Previous page"
                  onClick={() => update('page', String(page - 1))}
                >
                  <ChevronLeft size={16} />
                </button>
                {page} / {pages}
                <button
                  type="button"
                  disabled={page === pages}
                  aria-label="Next page"
                  onClick={() => update('page', String(page + 1))}
                >
                  <ChevronRight size={16} />
                </button>
              </div>
            )}
          </footer>
        )}
      </section>
    </div>
  );
}
