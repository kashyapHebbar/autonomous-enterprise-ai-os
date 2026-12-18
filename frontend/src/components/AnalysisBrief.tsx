import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  ArrowUpRight,
  ChartColumn,
  ChartSpline,
  Lightbulb,
  Sparkles,
  CalendarDays,
  ArrowRight,
  TrendingUp,
  ListChecks,
  CircleDot,
} from 'lucide-react';
import { api } from '../api';
import { useMotion } from '../hooks/useMotion';
import { ErrorBox, Loading, formatNumber } from './Ui';
import type { IntelligenceAnalysis } from '../types';

function period(label: string) {
  const match = /^(\d{4})-(0[1-9]|1[012])$/.exec(label);
  if (!match) return label;
  return new Date(Number(match[1]), Number(match[2]) - 1, 1).toLocaleDateString('en-US', {
    month: 'short',
    year: 'numeric',
  });
}

function Trend({ analysis }: { analysis: IntelligenceAnalysis }) {
  const [bars, setBars] = useState(false);
  const motion = useMotion();
  const procurement = analysis.analysis_type === 'procurement';
  const currency = procurement ? analysis.currency : null;
  const data = analysis.trend.filter((point) => Number.isFinite(point.value));
  const sameYear = data.every(
    (d) => /^\d{4}-\d\d$/.test(d.label) && d.label.slice(0, 4) === data[0].label.slice(0, 4),
  );
  const short = (label: string) => (sameYear ? period(label).split(' ')[0] : period(label));
  const amount = (n: number) =>
    currency && /^[A-Z]{3}$/.test(currency)
      ? n.toLocaleString('en-US', { style: 'currency', currency, maximumFractionDigits: 2 })
      : n.toLocaleString('en-US', { maximumFractionDigits: 2 });
  const total = analysis.figures.total_spend;
  const showSpend = procurement && Number.isFinite(total);
  const rows = analysis.figures.row_count;
  const metric = showSpend ? amount(total) : Number.isFinite(rows) ? formatNumber(rows) : '—';
  const axisStyle = { fontSize: 11, fill: 'var(--text-muted)' };
  const chartParts = [
    <CartesianGrid key="grid" vertical={false} stroke="var(--border)" strokeDasharray="3 5" />,
    <XAxis
      key="x"
      dataKey="label"
      tickFormatter={short}
      tick={axisStyle}
      axisLine={false}
      tickLine={false}
      tickMargin={10}
      minTickGap={13}
    />,
    <YAxis
      key="y"
      tick={axisStyle}
      width={46}
      tickLine={false}
      axisLine={false}
      tickFormatter={(n: number) =>
        n.toLocaleString('en-US', { notation: 'compact', maximumFractionDigits: 1 })
      }
    />,
    <Tooltip
      key="tip"
      labelFormatter={(label) => period(String(label))}
      formatter={(n) => [amount(Number(n)), procurement ? 'Spend' : 'Value']}
      cursor={{ fill: 'var(--accent-bg)', stroke: 'var(--accent)', strokeDasharray: '4 5' }}
      contentStyle={{
        background: 'var(--surface)',
        borderRadius: 10,
        border: '1px solid var(--border)',
        fontSize: 12,
        boxShadow: 'var(--shadow)',
      }}
      itemStyle={{ color: 'var(--accent)' }}
    />,
  ];
  const chart = { accessibilityLayer: true, data, margin: { left: 0, right: 20, bottom: 0, top: 10 } };
  return (
    <section className="brief-trend">
      <div className="brief-head">
        <div>
          <h3>{showSpend ? 'Total spend' : Number.isFinite(rows) ? 'Rows analyzed' : 'Recorded trend'}</h3>
          <strong>{metric}</strong>
        </div>
        {data.length > 0 && (
          <div className="brief-tools" role="group" aria-label="Trend style">
            <button
              type="button"
              title="Area chart"
              aria-label="Area chart"
              aria-pressed={!bars}
              onClick={() => setBars(false)}
            >
              <ChartSpline size={17} />
            </button>
            <button
              type="button"
              title="Bar chart"
              aria-label="Bar chart"
              aria-pressed={bars}
              onClick={() => setBars(true)}
            >
              <ChartColumn size={17} />
            </button>
          </div>
        )}
      </div>
      {data.length ? (
        <>
          <div className="brief-period">
            <CalendarDays size={13} />
            {period(data[0].label)}
            {data.length > 1 && ' – ' + period(data[data.length - 1].label)}
          </div>
          <div
            className="brief-plot"
            aria-label={procurement ? 'Recorded spending by period' : 'Recorded values by period'}
          >
            <ResponsiveContainer height="100%" width="100%">
              {bars ? (
                <BarChart {...chart}>
                  {chartParts}
                  <Bar
                    isAnimationActive={motion}
                    animationDuration={380}
                    dataKey="value"
                    fill="var(--accent)"
                    maxBarSize={44}
                    radius={[5, 5, 0, 0]}
                  />
                </BarChart>
              ) : (
                <AreaChart {...chart}>
                  <defs>
                    <linearGradient id="overview-spending" x1="0" x2="0" y1="0" y2="1">
                      <stop stopColor="var(--accent)" stopOpacity=".38" />
                      <stop offset="1" stopColor="var(--accent)" stopOpacity=".015" />
                    </linearGradient>
                  </defs>
                  {chartParts}
                  <Area
                    dataKey="value"
                    strokeWidth={2.6}
                    type="monotone"
                    stroke="var(--accent)"
                    fill="url(#overview-spending)"
                    isAnimationActive={motion}
                    animationBegin={0}
                    animationDuration={460}
                    dot={data.length <= 14 ? { r: 3.6, fill: 'var(--surface)', strokeWidth: 2 } : false}
                    activeDot={{ r: 5, fill: 'var(--accent)' }}
                  />
                </AreaChart>
              )}
            </ResponsiveContainer>
          </div>
        </>
      ) : (
        <div className="brief-no-series">
          This investigation has no time series.
          <Link to={'/workflows/' + encodeURIComponent(analysis.run_id)}>
            Explore saved evidence <ArrowRight size={15} />
          </Link>
        </div>
      )}
    </section>
  );
}

function Findings({ analysis }: { analysis: IntelligenceAnalysis }) {
  const [actions, setActions] = useState(false);
  const insights = analysis.insights;
  const skipTotal = insights.length > 3 && /^total analyzed procurement spend/i.test(insights[0]);
  const items = actions ? analysis.recommendations : insights.slice(skipTotal ? 1 : 0);
  const icons = actions ? [ListChecks, ListChecks, ListChecks] : [TrendingUp, CircleDot, Lightbulb];
  return (
    <section className="brief-findings">
      <div className="brief-head">
        <h3>
          <Sparkles size={17} /> Investigation brief
        </h3>
        <button type="button" onClick={() => setActions(!actions)}>
          {actions ? 'Key findings' : 'Next steps'} <ArrowRight size={14} />
        </button>
      </div>
      <ul>
        {items.slice(0, 3).map((item, i) => {
          const Icon = icons[i];
          return (
            <li key={i}>
              <span>
                <Icon size={16} />
              </span>
              <div>
                {item
                  .split(/([€£₹$¥]?[0-9][0-9,]*(?:\.[0-9]+)?%?)/)
                  .map((part, index) => (index % 2 ? <b key={index}>{part}</b> : part))}
              </div>
            </li>
          );
        })}
      </ul>
      {!items.length && (
        <p>No {actions ? 'recommended actions' : 'findings'} recorded for this investigation.</p>
      )}
      <Link to={'/workflows/' + encodeURIComponent(analysis.run_id)}>
        View full investigation <ArrowUpRight size={15} />
      </Link>
    </section>
  );
}

export default function AnalysisBrief() {
  const query = useQuery({
    queryKey: ['intelligence-overview'],
    queryFn: api.intelligenceOverview,
    refetchInterval: 30000,
  });
  const [selected, setSelected] = useState('');
  const analyses = query.data?.analyses ?? [];
  const current = analyses.find((item) => item.run_id === selected) ?? analyses[0];
  if (query.isLoading) return <Loading label="Loading completed analyses…" />;
  if (query.isError) return <ErrorBox error={query.error} />;
  if (!current) return null;
  return (
    <section className="analysis-brief" aria-label="Analysis highlights">
      <header>
        <h2>{current === analyses[0] ? 'Latest analysis' : 'Analysis highlights'}</h2>
        {analyses.length > 1 ? (
          <select
            value={current.run_id}
            aria-label="Choose analysis for overview"
            onChange={(event) => setSelected(event.target.value)}
          >
            {analyses.map((a) => (
              <option key={a.run_id} value={a.run_id}>
                {a.task.split('\n')[0].slice(0, 90)} · {new Date(a.updated_at).toLocaleDateString()}
              </option>
            ))}
          </select>
        ) : (
          <Link title={current.task} to={'/workflows/' + encodeURIComponent(current.run_id)}>
            {current.task.split('\n')[0]}
          </Link>
        )}
      </header>
      <div className="brief-columns">
        <Trend analysis={current} />
        <Findings key={current.run_id} analysis={current} />
      </div>
    </section>
  );
}
