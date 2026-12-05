import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { previewReminderSchedule, type EmailSchedule, type TimezoneState } from '../api/accountTimezone'
import { TimezoneContext } from '../auth/TimezoneState'
import { ReminderSchedule } from './ReminderSchedule'

vi.mock('../api/accountTimezone', async (original) => ({
  ...await original<typeof import('../api/accountTimezone')>(),
  previewReminderSchedule: vi.fn(),
}))

const timezone: TimezoneState = { timezone: 'America/Chicago', initialized: true, revision: 1, source: 'browser' }
const dateOnly: EmailSchedule = {
  scheduled_email_at: '2027-03-14T14:00:00Z', local_at: '2027-03-14T09:00:00-05:00',
  timezone: 'America/Chicago', abbreviation: 'CDT', adjustment: '',
}

function form(time: string, retained?: EmailSchedule) {
  return <MemoryRouter><TimezoneContext.Provider value={{ timezone, error: null, refresh: vi.fn(), apply: vi.fn() }}>
    <ReminderSchedule dueDate="2027-03-14" dueTime={time} retained={retained ? { schedule: retained } : undefined} />
  </TimezoneContext.Provider></MemoryRouter>
}

it('previews the date-only default and uses the adjusted backend time for explicit times', async () => {
  vi.mocked(previewReminderSchedule).mockResolvedValueOnce({ ...dateOnly, timezone_state: timezone })
  const { rerender } = render(form(''))
  expect(screen.getByText(/default email delivery time of 9:00 AM/)).toBeVisible()
  expect(screen.getByText(/only authorized demonstration addresses/)).toBeVisible()
  expect(await screen.findByText(/9:00 AM CDT/)).toBeVisible()
  expect(previewReminderSchedule).toHaveBeenCalledWith('2027-03-14', null, expect.any(AbortSignal))
  expect(screen.getByRole('link', { name: /Manage your timezone/ })).toHaveAttribute('href', '/profile#timezone')
  vi.mocked(previewReminderSchedule).mockResolvedValueOnce({
    ...dateOnly, local_at: '2027-03-14T03:30:00-05:00', scheduled_email_at: '2027-03-14T08:30:00Z',
    adjustment: 'gap', timezone_state: timezone,
  })
  rerender(form('02:30'))
  expect(screen.getByText(/interpreted using your saved timezone/)).toBeVisible()
  expect(screen.queryByText(/9:00 AM CDT/)).not.toBeInTheDocument()
  expect(await screen.findByText(/3:30 AM CDT/)).toBeVisible()
  expect(screen.getByText(/clocks move forward/)).toBeVisible()
})

it('retains the authoritative local delivery time for unrelated edits', () => {
  vi.mocked(previewReminderSchedule).mockClear()
  render(form('', { ...dateOnly, local_at: '2027-03-14T10:00:00-04:00', timezone: 'America/New_York', abbreviation: 'EDT' }))
  expect(screen.getByText(/This edit keeps the existing email schedule/)).toBeVisible()
  expect(screen.getByText(/10:00 AM EDT/)).toBeVisible()
  expect(previewReminderSchedule).not.toHaveBeenCalled()
})
