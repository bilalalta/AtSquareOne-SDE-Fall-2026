import { useEffect, useId, useRef, useState } from 'react';
import {
  ALL_ANALYTICS_STATUSES, ANALYTICS_DATE_RANGES, DEFAULT_ANALYTICS_FILTERS,
  getApplicationAnalytics,
  type AnalyticsArchiveState, type AnalyticsDateRange,
  type AnalyticsFilters, type ApplicationAnalyticsResponse,
} from '../api/applicationAnalytics';
import { getApiErrorMessage } from '../api/auth';
import {
  APPLICATION_STATUSES, APPLICATION_STATUS_LABELS, type ApplicationStatus,
} from '../constants/applicationStatuses';
import { AnalyticsDistributions, ApplicationsOverTime } from './ApplicationAnalyticsCharts';
import './ApplicationAnalytics.css';

const MAX_CUSTOM_DAYS = 3660;
const MILLISECONDS_PER_DAY = 86_400_000;

function isCalendarDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function customDateError({ dateRange, startDate, endDate }: AnalyticsFilters) {
  if (dateRange !== 'custom') return null;
  if (!startDate || !endDate) return 'Choose a start date and an end date.';
  if (!isCalendarDate(startDate) || !isCalendarDate(endDate)) return 'Enter valid calendar dates.';
  if (startDate > endDate) return 'End date must be on or after the start date.';
  const days = (Date.parse(endDate) - Date.parse(startDate)) / MILLISECONDS_PER_DAY + 1;
  if (days > MAX_CUSTOM_DAYS) return 'Choose a date range of 3,660 days or fewer.';
  return null;
}

function StatusFilter({ selected, onChange }: {
  selected: ApplicationStatus[];
  onChange: (statuses: ApplicationStatus[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const labelId = useId();
  const valueId = useId();
  const panelId = useId();
  const all = selected.length === APPLICATION_STATUSES.length;
  const selection = selected.length === 1
    ? APPLICATION_STATUS_LABELS[selected[0]]
    : `${selected.length} statuses selected`;

  useEffect(() => {
    if (!open) return;
    function closeOutside(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, [open]);

  return (
    <div className="analytics-filter-field analytics-status-filter" ref={root}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          event.stopPropagation();
          setOpen(false);
          trigger.current?.focus();
        }
      }}>
      <span id={labelId}>Application status</span>
      <button className="analytics-status-trigger" type="button" ref={trigger}
        aria-labelledby={`${labelId} ${valueId}`} aria-controls={open ? panelId : undefined}
        aria-expanded={open} onClick={() => setOpen(!open)}>
        <span id={valueId}>{all ? 'All 8 statuses' : selection}</span>
      </button>
      {open && (
        <fieldset className="application-column-manager__panel analytics-status-panel" id={panelId}>
          <legend>Application statuses</legend>
          <div className="analytics-status-actions">
            <button className="application-tracker-clear" type="button"
              onClick={() => onChange(ALL_ANALYTICS_STATUSES)}>Select all</button>
            <button className="application-tracker-clear" type="button"
              onClick={() => onChange([])}>Deselect all</button>
          </div>
          {APPLICATION_STATUSES.map(({ value, label }) => (
            <label key={value}>
              <input type="checkbox" checked={selected.includes(value)}
                onChange={(event) => onChange(event.target.checked
                  ? [...selected, value]
                  : selected.filter((status) => status !== value))} />
              {label}
            </label>
          ))}
        </fieldset>
      )}
    </div>
  );
}

function AnalyticsFilterControls({ filters, setFilters, dateError }: {
  filters: AnalyticsFilters;
  setFilters: (filters: AnalyticsFilters) => void;
  dateError: string | null;
}) {
  const dateErrorId = useId();
  return (
    <div className="analytics-filters" role="group" aria-label="Analytics filters">
      <label className="analytics-filter-field">
        <span>Date range</span>
        <select value={filters.dateRange} onChange={(event) => {
          setFilters({ ...filters, dateRange: event.target.value as AnalyticsDateRange });
        }}>
          {Object.entries(ANALYTICS_DATE_RANGES).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </label>
      <label className="analytics-filter-field">
        <span>Archive view</span>
        <select value={filters.archiveState} onChange={(event) => {
          setFilters({ ...filters, archiveState: event.target.value as AnalyticsArchiveState });
        }}>
          <option value="all">All</option>
          <option value="active">Active</option>
          <option value="archived">Archived</option>
        </select>
      </label>
      <StatusFilter selected={filters.statuses}
        onChange={(statuses) => setFilters({ ...filters, statuses })} />
      <button className="application-tracker-clear analytics-reset" type="button"
        onClick={() => setFilters(DEFAULT_ANALYTICS_FILTERS)}>Reset filters</button>
      {filters.dateRange === 'custom' && (
        <div className="analytics-custom-dates" role="group" aria-label="Custom date range">
          <label className="analytics-filter-field">
            <span>Start date</span>
            <input type="date" min="0001-01-01" max="9999-12-31" value={filters.startDate}
              aria-describedby={dateError ? dateErrorId : undefined}
              onChange={(event) => setFilters({ ...filters, startDate: event.target.value })} />
          </label>
          <label className="analytics-filter-field">
            <span>End date</span>
            <input type="date" min="0001-01-01" max="9999-12-31" value={filters.endDate}
              aria-describedby={dateError ? dateErrorId : undefined}
              onChange={(event) => setFilters({ ...filters, endDate: event.target.value })} />
          </label>
          {dateError && <p className="analytics-date-error" id={dateErrorId} role="status">{dateError}</p>}
        </div>
      )}
    </div>
  );
}

function AnalyticsResults({ data, onReset, onReturnToTracker }: {
  data: ApplicationAnalyticsResponse;
  onReset: () => void;
  onReturnToTracker: () => void;
}) {
  const { summary, charts, metadata } = data;
  const hasMatches = summary.total_tracked > 0;
  const hasDatedMatches = charts.applications_over_time.some(({ count }) => count > 0);
  const metrics = [
    ['Total tracked applications', summary.total_tracked],
    ['Active applications', summary.active],
    ['Archived applications', summary.archived],
  ] as const;
  return (
    <>
      <div className="application-overview analytics-overview" role="group" aria-label="Analytics summary">
        {metrics.map(([label, value]) => (
          <article className="application-overview__card" key={label}>
            <strong>{value.toLocaleString()}</strong>
            <span>{label}</span>
          </article>
        ))}
      </div>
      {!hasMatches && (
        <div className="application-tracker-state analytics-empty">
          {metadata.has_applications ? (
            <>
              <h3>{hasDatedMatches ? 'No applications added in this range' : 'No matching applications'}</h3>
              <p>{hasDatedMatches
                ? 'The time series below still includes applications with an application date in this range.'
                : 'Try selecting more statuses, changing the archive filter, or expanding your date range.'}</p>
              <button type="button" onClick={onReset}>Reset filters</button>
            </>
          ) : (
            <>
              <h3>No applications yet</h3>
              <p>Add your first application to start seeing trends and insights here.</p>
              <button type="button" onClick={onReturnToTracker}>Go to Application Tracker</button>
            </>
          )}
        </div>
      )}
      {(hasMatches || hasDatedMatches) && (
        <>
          <ApplicationsOverTime data={charts.applications_over_time}
            granularity={metadata.time_series.granularity} />
          {hasMatches && <AnalyticsDistributions charts={charts} />}
          <p className="analytics-date-note">
            General analytics use the date an application was added ({metadata.date_semantics.timezone}).
            {' '}Applications Over Time uses its actual application date. Date ranges include both endpoints,
            and weeks start on Monday.
          </p>
        </>
      )}
    </>
  );
}

type AnalyticsRequest = { filters: AnalyticsFilters; retry: number; revision: number };
type AnalyticsResult = AnalyticsRequest & ({ data: ApplicationAnalyticsResponse } | { error: string });

export default function ApplicationAnalytics({ filters, onFiltersChange, revision, onReturnToTracker }: {
  filters: AnalyticsFilters;
  onFiltersChange: (filters: AnalyticsFilters) => void;
  revision: number;
  onReturnToTracker: () => void;
}) {
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<AnalyticsResult>();
  const dateError = customDateError(filters);
  const current = result?.filters === filters && result.retry === retry && result.revision === revision
    ? result : undefined;

  useEffect(() => {
    if (dateError) return;
    const controller = new AbortController();
    const request = { filters, retry, revision };
    getApplicationAnalytics(filters, controller.signal).then((data) => {
      if (!controller.signal.aborted) setResult({ ...request, data });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        setResult({ ...request, error: getApiErrorMessage(error, 'Unable to load application analytics.') });
      }
    });
    return () => controller.abort();
  }, [filters, retry, revision, dateError]);

  return (
    <section className="application-analytics" aria-labelledby="analytics-heading">
      <header className="analytics-heading">
        <h2 id="analytics-heading">Application Analytics</h2>
        <p>Explore your tracked applications and job search activity.</p>
      </header>
      <AnalyticsFilterControls filters={filters} setFilters={onFiltersChange} dateError={dateError} />
      {!dateError && !current && (
        <div className="application-tracker-state" role="status">
          <h3>Loading application analytics…</h3>
        </div>
      )}
      {!dateError && current && 'error' in current && (
        <div className="application-tracker-state application-tracker-state--error" role="alert">
          <h3>We couldn’t load application analytics.</h3>
          <p>{current.error}</p>
          <button type="button" onClick={() => setRetry((value) => value + 1)}>Retry</button>
        </div>
      )}
      {!dateError && current && 'data' in current && (
        <AnalyticsResults data={current.data} onReset={() => onFiltersChange(DEFAULT_ANALYTICS_FILTERS)}
          onReturnToTracker={onReturnToTracker} />
      )}
    </section>
  );
}
