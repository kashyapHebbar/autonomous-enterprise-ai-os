import { useMemo, useState } from 'react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ChartSpline, Table2 } from 'lucide-react';
import type { Run } from '../types';
import { useMotion } from '../hooks/useMotion';

const periods = [
  { name: '7 days', count: 7, daily: true },
  { name: '6 months', count: 6, daily: false },
  { name: '12 months', count: 12, daily: false },
];
const groups = [
  { key: 'completed', label: 'Completed', color: 'var(--accent)' },
  { key: 'active', label: 'In progress', color: 'var(--blue)' },
  { key: 'review', label: 'Needs attention', color: 'var(--amber)' },
  { key: 'other', label: 'Other', color: 'var(--iris)' },
] as const;

function groupFor(status: string) {
  if (status === 'completed') return 'completed';
  if (['failed', 'waiting_for_approval'].includes(status)) return 'review';
  if (['running', 'queued', 'pending'].includes(status)) return 'active';
  return 'other';
}
function series(runs: Run[], period: (typeof periods)[number], today: Date) {
  const { daily, count } = period;
  const buckets = Array.from({ length: count }, (_, index) => {
    const offset = index - count + 1;
    const date = new Date(
      today.getFullYear(),
      today.getMonth() + (daily ? 0 : offset),
      daily ? today.getDate() + offset : 1,
    );
    return {
      start: +date,
      label: date.toLocaleDateString('en-US', daily ? { weekday: 'short' } : { month: 'short' }),
      date: date.toLocaleDateString(
        'en-US',
        daily ? { month: 'short', day: 'numeric' } : { month: 'long', year: 'numeric' },
      ),
      completed: 0,
      active: 0,
      review: 0,
      other: 0,
      total: 0,
    };
  });
  for (const run of runs) {
    const created = Date.parse(run.created_at);
    if (created > +today) continue;
    for (let i = count - 1; i >= 0; i--) {
      if (created >= buckets[i].start) {
        buckets[i][groupFor(run.status)]++;
        buckets[i].total++;
        break;
      }
    }
  }
  return buckets;
}

export default function ActivityReport({ runs }: { runs: Run[] }) {
  const [period, setPeriod] = useState(periods[1]);
  const [table, setTable] = useState(false);
  const motion = useMotion();
  const day = new Date().toDateString();
  const data = useMemo(() => series(runs, period, new Date()), [runs, period, day]);
  const total = data.reduce((n, d) => n + d.total, 0);
  const counts = groups
    .map((g) => ({ ...g, count: data.reduce((n, d) => n + d[g.key], 0) }))
    .filter((g) => g.count || g.key !== 'other');
  const completed = counts[0].count;
  let offset = 0;
  const tick = { fontSize: 11, fill: 'var(--text-muted)' };
  return (
    <section className="panel activity-report" aria-label="Investigation activity">
      <div className="panel-head">
        <div>
          <h2>Investigation activity</h2>
          <p>Current status by creation date</p>
        </div>
        <div className="activity-tools">
          <div role="group" aria-label="Activity period">
            {periods.map((p) => (
              <button type="button" key={p.name} aria-pressed={period === p} onClick={() => setPeriod(p)}>
                {p.name}
              </button>
            ))}
          </div>
          <button
            type="button"
            aria-label={table ? 'Show activity chart' : 'Show activity table'}
            title={table ? 'Show chart' : 'Show data table'}
            onClick={() => setTable(!table)}
          >
            {table ? <ChartSpline size={16} /> : <Table2 size={16} />}
          </button>
        </div>
      </div>
      <div className="activity-body">
        <div className="activity-plot">
          {table ? (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Period</th>
                    {counts.map((g) => (
                      <th key={g.key}>{g.label}</th>
                    ))}
                    <th>Total</th>
                  </tr>
                </thead>
                <tbody>
                  {data.map((d) => (
                    <tr key={d.start}>
                      <td>{d.date}</td>
                      {counts.map((g) => (
                        <td key={g.key}>{d[g.key]}</td>
                      ))}
                      <td>{d.total}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : !total ? (
            <div className="activity-empty">No investigations started in this period.</div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart accessibilityLayer data={data} margin={{ left: 0, right: 18, top: 14, bottom: 0 }}>
                <defs>
                  <linearGradient id="runVolume" x1="0" x2="0" y1="0" y2="1">
                    <stop stopColor="var(--accent)" stopOpacity=".36" />
                    <stop offset="1" stopColor="var(--accent)" stopOpacity=".015" />
                  </linearGradient>
                </defs>
                <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="3 5" />
                <XAxis
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  dataKey="label"
                  tickMargin={10}
                  minTickGap={12}
                />
                <YAxis
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  width={36}
                  allowDecimals={false}
                  domain={[0, Math.max(...data.map((d) => d.total), 1)]}
                  tickCount={Math.min(5, Math.max(...data.map((d) => d.total)) + 1)}
                />
                <Tooltip
                  cursor={{ stroke: 'var(--accent)', strokeDasharray: '4 4' }}
                  content={({ active, payload }) => {
                    const row = payload?.[0]?.payload as (typeof data)[number] | undefined;
                    return active && row ? (
                      <div className="activity-tooltip">
                        <b>
                          {row.date} · {row.total}
                        </b>
                        {counts.map((g) => (
                          <span key={g.key}>
                            {g.label} <b>{row[g.key]}</b>
                          </span>
                        ))}
                      </div>
                    ) : null;
                  }}
                />
                <Area
                  dataKey="total"
                  name="Investigations"
                  type="monotone"
                  strokeWidth={2.5}
                  stroke="var(--accent)"
                  fill="url(#runVolume)"
                  dot={{ r: 3, fill: 'var(--surface)', strokeWidth: 2 }}
                  activeDot={{ r: 5, fill: 'var(--accent)' }}
                  isAnimationActive={motion}
                  animationBegin={0}
                  animationDuration={380}
                />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </div>
        <div className="activity-breakdown">
          <div className="completion-ring">
            <svg viewBox="0 0 110 110" aria-hidden="true">
              <circle cx="55" cy="55" r="48" fill="none" stroke="var(--border)" strokeWidth="9" />
              {counts.map((g) => {
                const length = total ? (100 * g.count) / total : 0;
                const start = offset;
                offset += length;
                return (
                  <circle
                    key={g.key}
                    cx="55"
                    cy="55"
                    r="48"
                    fill="none"
                    pathLength="100"
                    strokeWidth="9"
                    stroke={g.color}
                    strokeDasharray={
                      Math.max(0, length - (length < 100 ? Math.min(0.75, length * 0.12) : 0)) + ' 100'
                    }
                    strokeDashoffset={-start}
                  />
                );
              })}
            </svg>
            <strong>{total ? Math.round((completed * 100) / total) + '%' : '—'}</strong>
            <small>Complete</small>
          </div>
          <div className="activity-key">
            {counts.map((g) => (
              <span key={g.key}>
                <i style={{ background: g.color }} />
                {g.label}
                <b>{g.count}</b>
              </span>
            ))}
            <span>
              Total<b>{total}</b>
            </span>
          </div>
        </div>
      </div>
    </section>
  );
}
