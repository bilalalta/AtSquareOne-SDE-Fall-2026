import {
  APPLICATION_STATUSES,
  type ApplicationStatus,
} from '../constants/applicationStatuses';
import apiClient from './client';

export const ANALYTICS_DATE_RANGES = {
  all_time: 'All Time',
  last_7: 'Last 7 Days',
  last_30: 'Last 30 Days',
  last_90: 'Last 90 Days',
  last_365: 'Last 365 Days',
  custom: 'Custom date range',
} as const;

export type AnalyticsDateRange = keyof typeof ANALYTICS_DATE_RANGES;
export type AnalyticsArchiveState = 'all' | 'active' | 'archived';
export type AnalyticsGranularity = 'daily' | 'weekly' | 'monthly' | 'yearly' | 'centennial';

export interface AnalyticsFilters {
  statuses: ApplicationStatus[];
  archiveState: AnalyticsArchiveState;
  dateRange: AnalyticsDateRange;
  startDate: string;
  endDate: string;
}

export const ALL_ANALYTICS_STATUSES = APPLICATION_STATUSES.map(({ value }) => value);
export const DEFAULT_ANALYTICS_FILTERS: AnalyticsFilters = {
  statuses: ALL_ANALYTICS_STATUSES,
  archiveState: 'all',
  dateRange: 'all_time',
  startDate: '',
  endDate: '',
};

export interface AnalyticsCategory {
  key: string;
  label: string;
  count: number;
}

export interface AnalyticsDateBucket {
  bucket_start: string;
  count: number;
}

interface AnalyticsDateBounds {
  start_date: string | null;
  end_date: string | null;
}

export interface ApplicationAnalyticsResponse {
  summary: { total_tracked: number; active: number; archived: number };
  charts: {
    status_distribution: AnalyticsCategory[];
    location_distribution: AnalyticsCategory[];
    work_arrangement_distribution: AnalyticsCategory[];
    employment_type_distribution: AnalyticsCategory[];
    applications_over_time: AnalyticsDateBucket[];
    job_title_distribution: AnalyticsCategory[];
    company_distribution: AnalyticsCategory[];
  };
  metadata: {
    has_applications: boolean;
    filters: { status: ApplicationStatus[]; archive_state: AnalyticsArchiveState };
    date_range: AnalyticsDateBounds & { preset: AnalyticsDateRange };
    date_semantics: {
      general: 'created_at';
      time_series: 'applied_date';
      timezone: string;
      inclusive: boolean;
      week_starts_on: 'monday';
    };
    time_series: AnalyticsDateBounds & { granularity: AnalyticsGranularity | null };
  };
}

export async function getApplicationAnalytics(filters: AnalyticsFilters, signal?: AbortSignal) {
  const params = new URLSearchParams({
    archive_state: filters.archiveState,
    date_range: filters.dateRange,
  });
  if (filters.statuses.length === 0) {
    params.set('status', '');
  } else if (filters.statuses.length < ALL_ANALYTICS_STATUSES.length) {
    filters.statuses.forEach((status) => params.append('status', status));
  }
  if (filters.dateRange === 'custom') {
    params.set('start_date', filters.startDate);
    params.set('end_date', filters.endDate);
  }
  const { data } = await apiClient.get<ApplicationAnalyticsResponse>('/applications/analytics/', {
    params, signal,
  });
  return data;
}
