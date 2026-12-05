import { useId, type ReactNode } from 'react';
import {
  Bar, BarChart, CartesianGrid, Cell, LabelList, Line, LineChart, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis, usePlotArea, type LabelProps,
} from 'recharts';
import type {
  AnalyticsCategory, AnalyticsDateBucket, AnalyticsGranularity, ApplicationAnalyticsResponse,
} from '../api/applicationAnalytics';

const STATUS_COLORS: Record<string, string> = {
  saved: '#53655f', applied: '#315f7d', interviewing: '#947022', offered: '#176b54',
  accepted: '#285f3d', rejected: '#8b443b', withdrawn: '#765331', closed: '#4f505d',
};
const DONUT_COLORS: Record<string, string> = {
  remote: '#497e99', hybrid: '#176b54', on_site: '#99701f', full_time: '#176b54',
  part_time: '#528371', internship: '#497e99', contract: '#99701f', unspecified: '#71837d',
};
const AXIS_TICK = { fill: 'var(--color-text-secondary)', fontSize: 11 };
const COUNT_FORMAT = new Intl.NumberFormat();
const PERCENT_FORMAT = new Intl.NumberFormat(undefined, {
  style: 'percent', maximumFractionDigits: 1,
});
const SHORT_DATE_FORMAT = new Intl.DateTimeFormat(undefined, {
  timeZone: 'UTC', month: 'short', day: 'numeric',
});
const MONTH_FORMAT = new Intl.DateTimeFormat(undefined, {
  timeZone: 'UTC', month: 'short', year: 'numeric',
});
const FULL_MONTH_FORMAT = new Intl.DateTimeFormat(undefined, {
  timeZone: 'UTC', month: 'long', year: 'numeric',
});
const FULL_DATE_FORMAT = new Intl.DateTimeFormat(undefined, {
  timeZone: 'UTC', month: 'long', day: 'numeric', year: 'numeric',
});

function displayLabel(category: AnalyticsCategory, data: AnalyticsCategory[]) {
  if (category.key === 'other') return 'Other (remaining)';
  if (category.key === 'unspecified' && data.some(({ key }) => key === 'value:unspecified')) {
    return 'Unspecified (missing)';
  }
  return category.label;
}

function formatBucket(value: string, granularity: AnalyticsGranularity | null, full = false) {
  const date = new Date(`${value}T00:00:00Z`);
  if (granularity === 'monthly') return (full ? FULL_MONTH_FORMAT : MONTH_FORMAT).format(date);
  if (granularity === 'yearly') return String(date.getUTCFullYear());
  if (granularity === 'centennial') {
    const year = date.getUTCFullYear();
    return full ? `${year}–${year + 99}` : String(year);
  }
  const label = (full ? FULL_DATE_FORMAT : SHORT_DATE_FORMAT).format(date);
  return full && granularity === 'weekly' ? `Week of ${label}` : label;
}

function ChartCard({ title, description, children }: {
  title: string; description: string; children: ReactNode;
}) {
  const id = useId();
  return (
    <section className="analytics-chart-card" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      {description && <p className="analytics-chart-caption">{description}</p>}
      {children}
    </section>
  );
}

function ChartData({ data }: { data: { key: string; label: string; count: number }[] }) {
  return (
    <details className="analytics-chart-data">
      <summary>View chart data</summary>
      <dl>
        {data.map(({ key, label, count }) => (
          <div key={key}><dt>{label}</dt><dd>{COUNT_FORMAT.format(count)}</dd></div>
        ))}
      </dl>
    </details>
  );
}

function BarCountLabel({ viewBox, value }: LabelProps) {
  const plot = usePlotArea();
  if (!plot || !viewBox || !('y' in viewBox) || typeof value !== 'number') return null;
  return (
    <text x={plot.x + plot.width + 32} y={(viewBox.y ?? 0) + (viewBox.height ?? 0) / 2}
      dy="0.32em" textAnchor="end" {...AXIS_TICK}>
      {COUNT_FORMAT.format(value)}
    </text>
  );
}

function DistributionBars({ title, description, data, statusColors = false }: {
  title: string; description: string; data: AnalyticsCategory[]; statusColors?: boolean;
}) {
  const categories = data.map((item) => ({
    ...item,
    label: displayLabel(item, data),
  }));
  const labels = new Map(categories.map(({ key, label }) => [key, label]));
  const hasCounts = categories.some(({ count }) => count > 0);
  return (
    <ChartCard title={title} description={description}>
      {hasCounts ? (
        <>
          <ResponsiveContainer width="100%" height={Math.max(204, categories.length * 27 + 30)}>
            <BarChart data={categories} layout="vertical" margin={{ top: 6, right: 36, bottom: 2 }}>
              <XAxis type="number" allowDecimals={false} tick={AXIS_TICK} tickLine={false}
                axisLine={false} tickCount={5} />
              <YAxis type="category" dataKey="key" width={116} interval={0}
                axisLine={false} tickLine={false}
                tick={({ x, y, payload }) => {
                  const label = labels.get(String(payload.value)) ?? String(payload.value);
                  return (
                    <foreignObject x={Number(x) - 105} y={Number(y) - 9} width={103} height={18}>
                      <div className="analytics-bar-label" title={label}>{label}</div>
                    </foreignObject>
                  );
                }}
              />
              <Tooltip labelFormatter={(key) => labels.get(String(key)) ?? String(key)}
                cursor={{ fill: 'var(--color-background)' }} />
              <Bar dataKey="count" name="Applications" fill="var(--color-primary)"
                barSize={12} radius={3} background={{ fill: '#edf2ee', radius: 3 }}
                isAnimationActive={false}>
                {statusColors && categories.map(({ key }) => (
                  <Cell key={key} fill={STATUS_COLORS[key]} />
                ))}
                <LabelList dataKey="count" content={<BarCountLabel />} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <ChartData data={categories} />
        </>
      ) : <p className="analytics-chart-empty">No matching application data.</p>}
    </ChartCard>
  );
}

function DistributionDonut({ title, data }: { title: string; data: AnalyticsCategory[] }) {
  const total = data.reduce((sum, { count }) => sum + count, 0);
  const categories = data.map((item) => ({
    ...item,
    label: displayLabel(item, data),
    fill: DONUT_COLORS[item.key] ?? 'var(--color-text-secondary)',
  }));
  return (
    <ChartCard title={title} description="Share of matching applications">
      {total > 0 ? (
        <div className="analytics-donut">
          <div className="analytics-donut-plot">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={categories.filter(({ count }) => count > 0)} dataKey="count"
                  nameKey="label" innerRadius="67%" outerRadius="91%" paddingAngle={2}
                  isAnimationActive={false} />
                <Tooltip formatter={(value) => [
                  `${COUNT_FORMAT.format(Number(value))} (${PERCENT_FORMAT.format(Number(value) / total)})`,
                  'Applications',
                ]} />
              </PieChart>
            </ResponsiveContainer>
            <div className="analytics-donut-total">
              <strong>{COUNT_FORMAT.format(total)}</strong>
              <span>Applications</span>
            </div>
          </div>
          <ul className="analytics-legend">
            {categories.map(({ key, label, count, fill }) => (
              <li key={key}>
                <span className="analytics-legend-mark" style={{ backgroundColor: fill }} aria-hidden="true" />
                <span>{label}</span>
                <span className="analytics-legend-count">{COUNT_FORMAT.format(count)} · {PERCENT_FORMAT.format(count / total)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : <p className="analytics-chart-empty">No matching application data.</p>}
    </ChartCard>
  );
}

export function ApplicationsOverTime({ data, granularity }: {
  data: AnalyticsDateBucket[]; granularity: AnalyticsGranularity | null;
}) {
  const total = data.reduce((sum, { count }) => sum + count, 0);
  const periodLabel = granularity === 'centennial' ? '100-year periods' : granularity;
  return (
    <ChartCard title="Applications Over Time" description={`By actual application date${periodLabel ? ` · ${periodLabel}` : ''}`}>
      {total > 0 ? (
        <>
          <div className="analytics-time-plot">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 2 }}>
                <CartesianGrid vertical={false} stroke="var(--color-border)" />
                <XAxis dataKey="bucket_start" tick={AXIS_TICK} tickLine={false}
                  axisLine={false} minTickGap={28}
                  tickFormatter={(date: string) => formatBucket(date, granularity)} />
                <YAxis width={36} tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false}
                  domain={[0, 'auto']} />
                <Tooltip labelFormatter={(date) => formatBucket(String(date), granularity, true)} />
                <Line dataKey="count" name="Applications" stroke="var(--color-primary)"
                  strokeWidth={2} isAnimationActive={false} dot={data.length <= 30} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <p className="analytics-chart-caption">
            {COUNT_FORMAT.format(total)} dated {total === 1 ? 'application' : 'applications'}.
            {' '}Records without an application date are excluded.
          </p>
        </>
      ) : (
        <p className="analytics-chart-empty">
          No matching applications have an application date. Records without an application date are excluded.
        </p>
      )}
    </ChartCard>
  );
}

export function AnalyticsDistributions({ charts }: { charts: ApplicationAnalyticsResponse['charts'] }) {
  return (
    <div className="analytics-chart-grid">
      <DistributionBars title="Application Status" description="Current status across matching applications"
        data={charts.status_distribution} statusColors />
      <DistributionBars title="Job Location" description="Top 10 locations and Other"
        data={charts.location_distribution} />
      <DistributionDonut title="Work Arrangement" data={charts.work_arrangement_distribution} />
      <DistributionDonut title="Employment Type" data={charts.employment_type_distribution} />
      <DistributionBars title="Job Titles" description="Top 10 titles and Other"
        data={charts.job_title_distribution} />
      <DistributionBars title="Companies" description="Top 10 companies and Other"
        data={charts.company_distribution} />
    </div>
  );
}
