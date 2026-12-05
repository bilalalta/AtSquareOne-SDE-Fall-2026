import { isAxiosError } from 'axios'
import apiClient from './client'

export interface TimezoneState {
  timezone: string
  source: 'browser' | 'manual' | 'browser_restored' | 'fallback' | null
  initialized: boolean
  revision: number
}

export type TimezoneTarget = {
  timezone: string
  source: 'manual' | 'browser_restored'
}

export type SchedulePolicy = 'preserve_absolute' | 'preserve_local'

export interface EmailSchedule {
  scheduled_email_at: string
  local_at: string
  timezone: string
  abbreviation: string | null
  adjustment: '' | 'gap' | 'overlap'
}

export interface TimezoneChangePreview {
  current: TimezoneState
  timezone: string
  affected_count: number
  example: ({ current: EmailSchedule; preserve_absolute: EmailSchedule; preserve_local: EmailSchedule | null }) | null
}

export interface TimezoneChangeResult extends TimezoneState {
  adjustments: { gap: number; overlap: number }
}

export interface TimezoneConflict {
  code: 'stale_timezone' | 'policy_required'
  detail: string
  current?: TimezoneState
  preview?: TimezoneChangePreview
}

const endpoint = '/auth/timezone/'

export function detectBrowserTimezone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null
  } catch {
    return null
  }
}

export async function readTimezone(signal?: AbortSignal) {
  const { data } = await apiClient.get<TimezoneState>(endpoint, { signal })
  return data
}

export async function initializeTimezone(timezone: string | null, signal?: AbortSignal) {
  const { data } = await apiClient.post<TimezoneState>(endpoint + 'initialize/', { timezone }, { signal })
  return data
}

export async function readTimezones(signal?: AbortSignal) {
  const { data } = await apiClient.get<{ timezones: string[] }>('/auth/timezones/', { signal })
  return data.timezones
}

export async function previewTimezoneChange(target: TimezoneTarget) {
  const { data } = await apiClient.post<TimezoneChangePreview>(endpoint + 'change-preview/', target)
  return data
}

export async function changeTimezone(target: TimezoneTarget, revision: number, policy?: SchedulePolicy) {
  const { data } = await apiClient.post<TimezoneChangeResult>(endpoint + 'change/', {
    ...target,
    expected_revision: revision,
    schedule_policy: policy,
  })
  return data
}

export async function previewReminderSchedule(due_date: string, due_time: string | null, signal: AbortSignal) {
  const { data } = await apiClient.post<EmailSchedule & { timezone_state: TimezoneState }>(
    endpoint + 'reminder-preview/', { due_date, due_time }, { signal },
  )
  return data
}

export function timezoneError(error: unknown, fallback: string): string {
  if (!isAxiosError(error)) return fallback
  const data = error.response?.data as Record<string, unknown> | undefined
  for (const key of ['detail', 'schedule_policy', 'timezone', 'due_date', 'due_time']) {
    const field = data?.[key]
    if (typeof field === 'string') return field
    if (Array.isArray(field) && typeof field[0] === 'string') return field[0]
  }
  return fallback
}
