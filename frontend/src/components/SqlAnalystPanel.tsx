import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { BarChart3, Database, Play, Radio, ShieldCheck, Sparkles, Terminal } from 'lucide-react';
import { api } from '../api';
import Dropdown from './Dropdown';
import { ErrorBox, Loading, formatNumber, timeAgo } from './Ui';
import type { SqlAnalystCalculation } from '../types';

const SQL_TEMPLATES = [
  {
    label: 'Preview 10 rows',
    sql: 'SELECT * FROM dataset LIMIT 10',
  },
  {
    label: 'Row count & column sample',
    sql: 'SELECT COUNT(*) AS total_rows FROM dataset',
  },
];

const NL_EXAMPLES = [
  'Top 10 segments by total numeric value and transaction count',
  'Monthly volume and spend trend across all periods',
  'Which groups have the highest average transaction size?',
];

export default function SqlAnalystPanel({
  runId,
  provider,
  model,
}: {
  runId: string;
  provider?: string;
  model?: string;
}) {
  const qc = useQueryClient();
  const [entryMode, setEntryMode] = useState<'direct_sql' | 'nl_to_sql'>('direct_sql');
  const [question, setQuestion] = useState('');
  const [sql, setSql] = useState('SELECT * FROM dataset LIMIT 10');
  const [chartKind, setChartKind] = useState<'bar' | 'line' | 'area' | 'table'>('bar');
  const [busy, setBusy] = useState(false);
  const [streamStage, setStreamStage] = useState('');
  const [streamPreview, setStreamPreview] = useState('');
  const [submitErr, setSubmitErr] = useState<string | null>(null);

  const history = useQuery({
    queryKey: ['sql-analyst', runId],
    queryFn: () => api.sqlAnalystQueries(runId),
    enabled: Boolean(runId),
  });

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setSubmitErr(null);
    setStreamStage('Opening live SSE DuckDB pipeline…');
    setStreamPreview('');
    try {
      const payload =
        entryMode === 'direct_sql'
          ? {
              question: question.trim() || 'Direct governed DuckDB query',
              sql,
              chart_kind: chartKind,
            }
          : {
              question: question.trim(),
              chart_kind: chartKind,
              provider,
              model,
            };
      await api.streamSqlAnalyst(runId, payload, (pkt) => {
        if (pkt.type === 'stage') {
          setStreamStage(pkt.message);
        } else if (pkt.type === 'delta') {
          setStreamPreview((prev) => (prev + pkt.text).slice(-1400));
        }
      });
      await qc.invalidateQueries({ queryKey: ['sql-analyst', runId] });
      if (entryMode === 'nl_to_sql') setQuestion('');
    } catch (err) {
      setSubmitErr(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
      setStreamStage('');
      setStreamPreview('');
    }
  }

  const items = [...(history.data ?? [])].reverse();

  return (
    <section className="sota-card">
      <div className="sota-card-head">
        <div>
          <h2>DuckDB &amp; Governed SQL Studio</h2>
          <p>
            Query files and cloud snapshots, or up to 50,000 warehouse rows subject to connector limits.
            with live SSE streaming and a <code className="sota-mono">sqlglot</code> read-only AST gate.
          </p>
        </div>
        <span className="sota-chip mint">
          <ShieldCheck size={13} /> AST Read-Only · SSE
        </span>
      </div>

      <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <button
            type="button"
            className={`btn ${entryMode === 'direct_sql' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => {
              setEntryMode('direct_sql');
              setSubmitErr(null);
            }}
          >
            <Terminal size={14} /> Direct DuckDB SQL (Offline-Ready)
          </button>
          <button
            type="button"
            className={`btn ${entryMode === 'nl_to_sql' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => {
              setEntryMode('nl_to_sql');
              setSubmitErr(null);
            }}
          >
            <Sparkles size={14} /> AI Text-to-SQL ({provider || 'routed'})
          </button>

          <div style={{ marginLeft: 'auto' }}>
            <Dropdown
              size="sm"
              align="right"
              searchable={false}
              icon={<BarChart3 size={13} />}
              prefix="View"
              ariaLabel="Chart visualization mode"
              value={chartKind}
              onChange={(val) => setChartKind(val as 'bar' | 'line' | 'area' | 'table')}
              options={[
                { value: 'bar', label: 'Bar chart + table', description: 'Compare ranked categories' },
                { value: 'line', label: 'Line chart + table', description: 'Track sequential trends' },
                { value: 'area', label: 'Area chart + table', description: 'Cumulative volume curve' },
                { value: 'table', label: 'Result table only', description: 'Raw tabular rows (<= 100)' },
              ]}
            />
          </div>
        </div>

        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {entryMode === 'direct_sql' ? (
            <>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {SQL_TEMPLATES.map((tpl) => (
                  <button
                    key={tpl.label}
                    type="button"
                    className="sota-chip"
                    style={{ cursor: 'pointer' }}
                    onClick={() => setSql(tpl.sql)}
                  >
                    {tpl.label}
                  </button>
                ))}
              </div>
              <label className="sota-field">
                <span>Read-only DuckDB SQL against virtual table `dataset`</span>
                <textarea
                  rows={4}
                  className="sota-mono"
                  required
                  value={sql}
                  onChange={(e) => setSql(e.target.value)}
                  placeholder="SELECT supplier, COUNT(*) AS tx_count FROM dataset GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
                />
              </label>
            </>
          ) : (
            <>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {NL_EXAMPLES.map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    className="sota-chip"
                    style={{ cursor: 'pointer' }}
                    onClick={() => setQuestion(ex)}
                  >
                    {ex}
                  </button>
                ))}
              </div>
              <label className="sota-field">
                <span>Ask any analytical question across any column or schema</span>
                <input
                  required
                  minLength={6}
                  maxLength={600}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="e.g., Show the top 10 suppliers by average transaction value where count >= 3"
                />
              </label>
            </>
          )}

          {busy && (
            <div
              className="sota-callout"
              style={{ flexDirection: 'column', gap: 8, padding: '11px 14px' }}
              aria-live="polite"
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                <Radio size={14} />
                <strong>{streamStage || 'Streaming DuckDB execution…'}</strong>
              </div>
              {streamPreview && (
                <pre
                  className="sota-mono"
                  style={{
                    margin: 0,
                    fontSize: 11.5,
                    whiteSpace: 'pre-wrap',
                    color: 'var(--text-muted)',
                    maxHeight: 110,
                    overflowY: 'auto',
                  }}
                >
                  {streamPreview}
                </pre>
              )}
            </div>
          )}

          {submitErr && (
            <div
              className="sota-callout"
              style={{ borderColor: 'var(--danger)', color: 'var(--danger)' }}
            >
              <span>{submitErr}</span>
            </div>
          )}

          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
            }}
          >
            <small style={{ color: 'var(--text-muted)' }}>
              DDL/DML, <code className="sota-mono">ATTACH</code>, <code className="sota-mono">PRAGMA</code>,
              and external file readers are blocked before execution.
            </small>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <Play size={14} /> {busy ? 'Streaming on DuckDB…' : 'Execute governed query'}
            </button>
          </div>
        </form>

        {history.isLoading ? (
          <Loading label="Loading governed SQL history…" />
        ) : history.isError ? (
          <ErrorBox error={history.error} />
        ) : items.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 6 }}>
            {items.map((item) => (
              <SqlResultCard key={item.id} item={item} />
            ))}
          </div>
        ) : null}
      </div>
    </section>
  );
}

function SqlResultCard({ item }: { item: SqlAnalystCalculation }) {
  return (
    <article
      style={{
        padding: 15,
        borderRadius: 13,
        background: 'var(--surface-soft)',
        border: '1px solid var(--border-soft)',
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
        <div>
          <strong style={{ fontSize: 14.5 }}>{item.chart_title || item.question}</strong>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
            {timeAgo(item.created_at)} · Scanned {formatNumber(item.dataset_row_count, 0)} rows in{' '}
            <strong>{item.execution_ms} ms</strong> ({item.engine})
            {item.model ? ` · ${item.model}` : ''}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          <span className="sota-chip">
            <Database size={12} /> {item.row_count_returned} rows
          </span>
          <span className="sota-chip mint">
            {item.mode === 'nl_to_sql' ? 'AI Text-to-SQL' : 'Direct SQL'}
          </span>
        </div>
      </div>

      <pre
        className="sota-mono"
        style={{
          margin: 0,
          padding: '10px 12px',
          borderRadius: 9,
          background: 'var(--bg-elevated, rgba(0,0,0,0.18))',
          border: '1px solid var(--border-soft)',
          fontSize: 12,
          overflowX: 'auto',
          whiteSpace: 'pre-wrap',
        }}
      >
        {item.sql}
      </pre>

      {item.source_warning ? (
        <strong role="alert" style={{ lineHeight: 1.5 }}>{item.source_warning}</strong>
      ) : (
        <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.5 }}>{item.answer}</p>
      )}

      {item.chart_kind !== 'table' && item.points.length > 0 && (
        <div style={{ width: '100%', height: 220 }}>
          <ResponsiveContainer width="100%" height="100%">
            {item.chart_kind === 'line' ? (
              <LineChart data={item.points}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.18} />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Line type="monotone" dataKey="value" stroke="#38bdf8" strokeWidth={2.2} />
              </LineChart>
            ) : item.chart_kind === 'area' ? (
              <AreaChart data={item.points}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.18} />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Area
                  type="monotone"
                  dataKey="value"
                  stroke="#34d399"
                  fill="#34d399"
                  fillOpacity={0.22}
                />
              </AreaChart>
            ) : (
              <BarChart data={item.points}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.18} />
                <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="value" fill="#6366f1" radius={[5, 5, 0, 0]} />
              </BarChart>
            )}
          </ResponsiveContainer>
        </div>
      )}

      {item.columns.length > 0 && item.rows.length > 0 && (
        <div style={{ overflowX: 'auto', maxHeight: 260 }}>
          <table className="sota-table" style={{ fontSize: 12.5 }}>
            <thead>
              <tr>
                {item.columns.map((col) => (
                  <th key={col}>{col}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {item.rows.slice(0, 30).map((row, idx) => (
                <tr key={idx}>
                  {item.columns.map((col) => (
                    <td key={col} className="sota-mono">
                      {row[col] === null || row[col] === undefined ? '—' : String(row[col])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </article>
  );
}
