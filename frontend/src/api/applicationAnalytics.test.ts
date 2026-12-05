import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_ANALYTICS_FILTERS, getApplicationAnalytics } from './applicationAnalytics';

const client = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('./client', () => ({ default: client }));

describe('analytics API client', () => {
  beforeEach(() => client.get.mockResolvedValue({ data: { summary: { total_tracked: 0 } } }));

  it('uses the authenticated endpoint and omits the default status selection', async () => {
    const signal = new AbortController().signal;
    expect(await getApplicationAnalytics(DEFAULT_ANALYTICS_FILTERS, signal))
      .toEqual({ summary: { total_tracked: 0 } });
    const [path, options] = client.get.mock.lastCall!;
    expect(path).toBe('/applications/analytics/');
    expect(options.signal).toBe(signal);
    expect(options.params.toString()).toBe('archive_state=all&date_range=all_time');
  });

  it('serializes multiple statuses as repeated keys and passes the custom dates', async () => {
    await getApplicationAnalytics({
      ...DEFAULT_ANALYTICS_FILTERS, archiveState: 'archived', dateRange: 'custom',
      statuses: ['applied', 'offered'], startDate: '2026-02-01', endDate: '2026-03-02',
    });
    const params = client.get.mock.lastCall![1].params as URLSearchParams;
    expect(params.getAll('status')).toEqual(['applied', 'offered']);
    expect(params.get('archive_state')).toBe('archived');
    expect(params.get('date_range')).toBe('custom');
    expect(params.get('start_date')).toBe('2026-02-01');
    expect(params.get('end_date')).toBe('2026-03-02');
  });

  it('sends an explicit blank status when all statuses are deselected', async () => {
    await getApplicationAnalytics({ ...DEFAULT_ANALYTICS_FILTERS, statuses: [] });
    const params = client.get.mock.lastCall![1].params as URLSearchParams;
    expect(params.getAll('status')).toEqual(['']);
    expect(params.toString()).toContain('&status=');
  });
});
