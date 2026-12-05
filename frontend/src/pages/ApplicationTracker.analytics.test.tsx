import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_ANALYTICS_FILTERS, getApplicationAnalytics, type ApplicationAnalyticsResponse,
} from '../api/applicationAnalytics';
import { getAllApplications } from '../api/applications';
import { makeApplication } from '../test/fixtures/applications';
import ApplicationTracker from './ApplicationTracker';

vi.mock('../api/applicationAnalytics', async (importOriginal) => ({
  ...await importOriginal<typeof import('../api/applicationAnalytics')>(),
  getApplicationAnalytics: vi.fn(),
}));
vi.mock('../api/applications', async (importOriginal) => ({
  ...await importOriginal<typeof import('../api/applications')>(),
  getAllApplications: vi.fn(),
}));

const analytics = vi.mocked(getApplicationAnalytics);
const applications = vi.mocked(getAllApplications);
const PREFERENCE = 'squareone.applicationTracker.view';
const dates = { start_date: null, end_date: null };

function analyticsResponse(hasApplications = true, count = 3): ApplicationAnalyticsResponse {
  return {
    summary: { total_tracked: count, active: count, archived: 0 },
    charts: {
      status_distribution: [{ key: 'saved', label: 'Saved', count }],
      location_distribution: [{ key: 'value:chicago', label: 'Chicago', count }],
      work_arrangement_distribution: [{ key: 'hybrid', label: 'Hybrid', count }],
      employment_type_distribution: [{ key: 'contract', label: 'Contract', count }],
      applications_over_time: count ? [{ bucket_start: '2026-11-24', count }] : [],
      job_title_distribution: [{ key: 'value:engineer', label: 'Engineer', count }],
      company_distribution: [
        { key: 'value:other', label: 'Other', count },
        { key: 'other', label: 'Other', count: 0 },
      ],
    },
    metadata: {
      has_applications: hasApplications,
      filters: { status: DEFAULT_ANALYTICS_FILTERS.statuses, archive_state: 'all' },
      date_range: { ...dates, preset: 'all_time' },
      date_semantics: {
        general: 'created_at', time_series: 'applied_date', inclusive: true,
        timezone: 'UTC', week_starts_on: 'monday',
      },
      time_series: { ...dates, granularity: 'daily' },
    },
  };
}

function renderTracker() {
  return render(<MemoryRouter><ApplicationTracker /></MemoryRouter>);
}

async function openAnalytics() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Analytics' }));
  });
  expect(screen.getByRole('heading', { name: 'Application Analytics' })).toBeInTheDocument();
}

describe('Application Tracker analytics', () => {
  beforeAll(async () => {
    // Resolve the chart module before exercising data loading and view transitions.
    await import('../components/ApplicationAnalytics');
  });

  beforeEach(() => {
    window.localStorage.clear();
    analytics.mockReset().mockResolvedValue(analyticsResponse());
    applications.mockReset().mockResolvedValue([makeApplication()]);
  });

  it('loads analytics on demand from Kanban or List and keeps the ordinary preference across reloads', async () => {
    const user = userEvent.setup();
    const firstVisit = await act(async () => renderTracker());
    expect(screen.getByRole('region', { name: 'Saved' })).toHaveTextContent('Software Engineer');
    expect(analytics).not.toHaveBeenCalled();
    await openAnalytics();
    expect(window.localStorage.getItem(PREFERENCE)).toBe('kanban');
    expect(screen.queryByLabelText('Application overview')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'List' }));
    expect(screen.getByRole('table', { name: 'Tracked application records' })).toBeInTheDocument();
    await openAnalytics();
    expect(window.localStorage.getItem(PREFERENCE)).toBe('list');
    await user.selectOptions(screen.getByLabelText('Archive view'), 'archived');
    firstVisit.unmount();
    renderTracker();
    expect(screen.getByRole('button', { name: 'List', pressed: true })).toBeInTheDocument();
    await openAnalytics();
    expect(screen.getByLabelText('Archive view')).toHaveValue('all');
  });

  it('shows the API summary and all seven named datasets with accessible category values', async () => {
    renderTracker();
    await openAnalytics();
    const summary = await screen.findByRole('group', { name: 'Analytics summary' });
    expect(summary).toHaveTextContent('3Total tracked applications3Active applications0Archived applications');
    expect(analytics).toHaveBeenCalledWith(DEFAULT_ANALYTICS_FILTERS, expect.any(AbortSignal));
    for (const [name, data] of [
      ['Applications Over Time', '3 dated applications'],
      ['Application Status', 'Saved'],
      ['Job Location', 'Chicago'],
      ['Work Arrangement', 'Hybrid'],
      ['Employment Type', 'Contract'],
      ['Job Titles', 'Engineer'],
      ['Companies', 'Other (remaining)'],
    ]) {
      expect(screen.getByRole('region', { name })).toHaveTextContent(data);
    }
  });

  it('combines status, archive, and date filters, preserving them across views until reset', async () => {
    const user = userEvent.setup();
    renderTracker();
    await openAnalytics();
    await user.selectOptions(screen.getByLabelText('Archive view'), 'archived');
    await user.selectOptions(screen.getByLabelText('Date range'), 'last_30');
    await user.click(screen.getByRole('button', { name: 'Application status All 8 statuses' }));
    await user.click(screen.getByRole('button', { name: 'Deselect all' }));
    expect(analytics).toHaveBeenLastCalledWith(expect.objectContaining({
      archiveState: 'archived', dateRange: 'last_30', statuses: [],
    }), expect.any(AbortSignal));
    await user.click(screen.getByRole('checkbox', { name: 'Saved' }));
    await user.click(screen.getByRole('checkbox', { name: 'Offered' }));
    expect(screen.getByRole('button', { name: 'Application status 2 statuses selected' })).toBeInTheDocument();
    expect(analytics).toHaveBeenLastCalledWith(expect.objectContaining({
      statuses: ['saved', 'offered'],
    }), expect.any(AbortSignal));
    await user.click(screen.getByRole('button', { name: 'Kanban' }));
    expect(screen.getByLabelText('Filter by archive state')).toHaveValue('active');
    await openAnalytics();
    expect(screen.getByLabelText('Date range')).toHaveValue('last_30');
    expect(screen.getByRole('button', { name: 'Application status 2 statuses selected' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(analytics).toHaveBeenLastCalledWith(DEFAULT_ANALYTICS_FILTERS, expect.any(AbortSignal));
  });

  it('does not request incomplete, reversed, or oversized custom date ranges', async () => {
    const user = userEvent.setup();
    renderTracker();
    await openAnalytics();
    analytics.mockClear();
    await user.selectOptions(screen.getByLabelText('Date range'), 'custom');
    fireEvent.change(screen.getByLabelText('Start date'), { target: { value: '2026-11-24' } });
    expect(screen.getByText('Choose a start date and an end date.')).toBeInTheDocument();
    expect(analytics).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('End date'), { target: { value: '2026-11-23' } });
    expect(screen.getByText('End date must be on or after the start date.')).toBeInTheDocument();
    expect(analytics).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('End date'), { target: { value: '2040-11-24' } });
    expect(screen.getByText('Choose a date range of 3,660 days or fewer.')).toBeInTheDocument();
    expect(analytics).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('End date'), { target: { value: '2026-11-24' } });
    await waitFor(() => expect(analytics).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      dateRange: 'custom', startDate: '2026-11-24', endDate: '2026-11-24',
    }), expect.any(AbortSignal)));
    await screen.findByLabelText('Analytics summary');
  });

  it('shows loading without zero metrics, then an error and a successful retry', async () => {
    const user = userEvent.setup();
    let rejectRequest!: (error: Error) => void;
    analytics.mockReturnValueOnce(new Promise((_, reject) => { rejectRequest = reject; }));
    renderTracker();
    await openAnalytics();
    expect(screen.getByText('Loading application analytics…')).toBeInTheDocument();
    expect(screen.queryByLabelText('Analytics summary')).not.toBeInTheDocument();
    await act(async () => rejectRequest(new Error('Offline')));
    expect(await screen.findByRole('alert')).toHaveTextContent('Offline');
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByLabelText('Analytics summary')).toBeInTheDocument();
  });

  it('returns an empty account to the ordinary tracker and offers reset for filtered results', async () => {
    const user = userEvent.setup();
    analytics.mockResolvedValueOnce(analyticsResponse(false, 0))
      .mockResolvedValueOnce(analyticsResponse(true, 0));
    renderTracker();
    await openAnalytics();
    expect(await screen.findByRole('heading', { name: 'No applications yet' })).toBeInTheDocument();
    expect(screen.getByLabelText('Analytics summary')).toHaveTextContent('0Total tracked applications');
    await user.click(screen.getByRole('button', { name: 'Go to Application Tracker' }));
    expect(screen.getByRole('button', { name: 'Kanban', pressed: true })).toBeInTheDocument();
    await openAnalytics();
    expect(await screen.findByRole('heading', { name: 'No matching applications' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Reset filters' })).toHaveLength(2);
  });

  it('shows an independently populated time series when general metrics are zero', async () => {
    const data = analyticsResponse(true, 0);
    data.charts.applications_over_time = [
      { bucket_start: '2026-11-24', count: 2 },
      { bucket_start: '2026-11-25', count: 0 },
    ];
    analytics.mockResolvedValue(data);
    renderTracker();
    await openAnalytics();
    expect(await screen.findByText('No applications added in this range')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Applications Over Time' })).toHaveTextContent('2 dated applications');
    expect(screen.queryByRole('region', { name: 'Job Location' })).not.toBeInTheDocument();
  });

  it('ignores a superseded response even when the original request still resolves', async () => {
    const user = userEvent.setup();
    let resolveRequest!: (data: ApplicationAnalyticsResponse) => void;
    analytics.mockReturnValueOnce(new Promise((resolve) => { resolveRequest = resolve; }));
    renderTracker();
    await openAnalytics();
    const previousSignal = analytics.mock.calls[0][1];
    await user.selectOptions(screen.getByLabelText('Date range'), 'last_7');
    expect(previousSignal?.aborted).toBe(true);
    const summary = await screen.findByLabelText('Analytics summary');
    await act(async () => resolveRequest(analyticsResponse(true, 91)));
    expect(within(summary).getAllByText('3')).toHaveLength(2);
    expect(within(summary).queryByText('91')).not.toBeInTheDocument();
  });
});
