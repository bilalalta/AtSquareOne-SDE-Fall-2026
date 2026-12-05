import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../api/accountTimezone'
import { AccountTimezoneProvider } from '../auth/AccountTimezoneProvider'
import { AuthContext } from '../auth/AuthState'
import { TimezoneCard } from './TimezoneCard'

vi.mock('../api/accountTimezone', async (original) => ({
  ...await original<typeof api>(),
  readTimezone: vi.fn(),
  initializeTimezone: vi.fn(),
  detectBrowserTimezone: vi.fn(),
  readTimezones: vi.fn(),
  previewTimezoneChange: vi.fn(),
  changeTimezone: vi.fn(),
}))

const chicago: api.TimezoneState = { timezone: 'America/Chicago', source: 'browser', initialized: true, revision: 1 }
const unset: api.TimezoneState = { timezone: 'UTC', source: null, initialized: false, revision: 0 }
const tokyo: api.TimezoneState = { timezone: 'Asia/Tokyo', source: 'manual', initialized: true, revision: 2 }
const noAdjustments = { gap: 0, overlap: 0 }
const currentSchedule: api.EmailSchedule = {
  scheduled_email_at: '2026-12-10T15:00:00Z', local_at: '2026-12-10T09:00:00-06:00',
  timezone: 'America/Chicago', abbreviation: 'CST', adjustment: '',
}

function failure(status: number, data: object) {
  const error = new AxiosError('request failed')
  error.response = { status, data, statusText: '', headers: {}, config: { headers: new AxiosHeaders() } }
  return error
}

function start() {
  const user = userEvent.setup()
  render(<AuthContext.Provider value={{
    user: { id: 5, username: 'applicant', is_staff: false },
    isAuthenticated: true, status: 'authenticated', login: vi.fn(), logout: vi.fn(), register: vi.fn(),
  }}>
    <AccountTimezoneProvider><TimezoneCard /></AccountTimezoneProvider>
  </AuthContext.Provider>)
  return user
}

async function selectYork(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Change timezone' }))
  const dialog = screen.getByRole('dialog')
  await user.type(within(dialog).getByRole('searchbox'), 'new york')
  await user.click(await within(dialog).findByRole('radio', { name: /America\/New_York/ }))
  await user.click(within(dialog).getByRole('button', { name: 'Continue' }))
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.detectBrowserTimezone).mockReturnValue('America/Chicago')
  vi.mocked(api.readTimezone).mockResolvedValue(chicago)
  vi.mocked(api.initializeTimezone).mockResolvedValue(chicago)
  vi.mocked(api.readTimezones).mockResolvedValue(['America/Chicago', 'America/New_York', 'Asia/Kolkata', 'Asia/Tokyo'])
  vi.mocked(api.previewTimezoneChange).mockResolvedValue({
    current: chicago, timezone: 'America/New_York', affected_count: 1,
    example: {
      current: currentSchedule,
      preserve_absolute: { ...currentSchedule, local_at: '2026-12-10T10:00:00-05:00', timezone: 'America/New_York', abbreviation: 'EST' },
      preserve_local: { ...currentSchedule, local_at: '2026-12-10T09:00:00-05:00', timezone: 'America/New_York', abbreviation: 'EST', scheduled_email_at: '2026-12-10T14:00:00Z' },
    },
  })
  vi.mocked(api.changeTimezone).mockResolvedValue({
    ...chicago, timezone: 'America/New_York', source: 'manual', revision: 2, adjustments: noAdjustments,
  })
})

describe('account timezone', () => {
  it('initializes with the browser timezone only when the account is unset', async () => {
    vi.mocked(api.readTimezone).mockResolvedValue(unset)
    start()
    expect(await screen.findByText('Browser detected')).toBeVisible()
    expect(screen.getByText('America/Chicago')).toBeVisible()
    expect(api.initializeTimezone).toHaveBeenCalledWith('America/Chicago', expect.any(AbortSignal))
  })

  it.each(['missing', 'unsupported'])('shows UTC fallback for a %s browser timezone', async (problem) => {
    vi.mocked(api.readTimezone).mockResolvedValue(unset)
    if (problem === 'missing') vi.mocked(api.detectBrowserTimezone).mockReturnValue(null)
    else vi.mocked(api.initializeTimezone).mockRejectedValueOnce(failure(400, { timezone: 'Unsupported' }))
    vi.mocked(api.initializeTimezone).mockResolvedValue({ ...unset, source: 'fallback', initialized: true, revision: 1 })
    start()
    expect(await screen.findByText('UTC fallback')).toBeVisible()
    expect(screen.getByText(/UTC is used until/)).toBeVisible()
    expect(api.initializeTimezone).toHaveBeenLastCalledWith(null, expect.any(AbortSignal))
  })

  it('loads a persistent manual choice without detecting or initializing again', async () => {
    vi.mocked(api.readTimezone).mockResolvedValue(tokyo)
    start()
    expect(await screen.findByText('Manually selected')).toBeVisible()
    expect(screen.getByText('Asia/Tokyo')).toBeVisible()
    expect(api.detectBrowserTimezone).not.toHaveBeenCalled()
    expect(api.initializeTimezone).not.toHaveBeenCalled()
  })

  it('filters real worldwide choices and supports keyboard selection and cancel', async () => {
    const user = start()
    await screen.findByText('Browser detected')
    const opener = screen.getByRole('button', { name: 'Change timezone' })
    await user.click(opener)
    const dialog = screen.getByRole('dialog')
    const search = within(dialog).getByRole('searchbox')
    expect(search).toHaveFocus()
    expect(await within(dialog).findByText('Current timezone')).toBeVisible()
    await user.type(search, 'ASIA/kolkata')
    expect(within(dialog).queryByText('Asia/Tokyo')).not.toBeInTheDocument()
    await user.tab()
    await user.keyboard(' ')
    const choice = within(dialog).getByRole('radio', { name: /Asia\/Kolkata/ })
    expect(choice).toBeChecked()
    expect(within(dialog).getByText('Selected')).toBeVisible()
    await user.type(search, ' elsewhere')
    expect(within(dialog).getByText('No matching timezones.')).toBeVisible()
    expect(within(dialog).getByRole('button', { name: 'Continue' })).toBeDisabled()
    fireEvent(dialog, new Event('cancel', { cancelable: true }))
    await waitFor(() => expect(opener).toHaveFocus())
    expect(api.changeTimezone).not.toHaveBeenCalled()
  })

  it('handles catalog failure and retry', async () => {
    const user = start()
    vi.mocked(api.readTimezones).mockRejectedValueOnce(new Error('offline'))
    await user.click(await screen.findByRole('button', { name: 'Change timezone' }))
    const dialog = screen.getByRole('dialog')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Timezones could not be loaded.')
    await user.click(within(dialog).getByRole('button', { name: 'Try again' }))
    expect(await within(dialog).findByRole('radio', { name: /Asia\/Tokyo/ })).toBeVisible()
  })

  it('preselects preserve absolute, shows actual conversions, and cancels without saving', async () => {
    const user = start()
    await selectYork(user)
    const dialog = await screen.findByRole('dialog', { name: 'Change your timezone?' })
    expect(within(dialog).getByRole('radio', { name: /Keep scheduled times/ })).toBeChecked()
    expect(within(dialog).getByText(/10:00 AM EST.*3:00 PM UTC/)).toBeVisible()
    expect(within(dialog).getByText(/9:00 AM EST.*2:00 PM UTC/)).toBeVisible()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(api.changeTimezone).not.toHaveBeenCalled()
    expect(screen.getByText('America/Chicago')).toBeVisible()
  })

  it('applies preserve local and displays the resulting saved state', async () => {
    const user = start()
    await selectYork(user)
    const dialog = await screen.findByRole('dialog', { name: 'Change your timezone?' })
    await user.click(within(dialog).getByRole('radio', { name: /Keep local dates and times/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Change timezone' }))
    expect(await screen.findByText('Saved timezone is America/New_York.')).toBeVisible()
    expect(api.changeTimezone).toHaveBeenCalledWith(
      { timezone: 'America/New_York', source: 'manual' }, 1, 'preserve_local',
    )
  })

  it('leaves the confirmation open after a failed save and handles a stale retry', async () => {
    vi.mocked(api.changeTimezone)
      .mockRejectedValueOnce(failure(400, { schedule_policy: 'Choose Keep scheduled times.' }))
      .mockRejectedValueOnce(failure(409, {
        code: 'stale_timezone', detail: 'Your saved timezone changed. Review it and try again.', current: tokyo,
      }))
    const user = start()
    await selectYork(user)
    const dialog = await screen.findByRole('dialog', { name: 'Change your timezone?' })
    const submit = within(dialog).getByRole('button', { name: 'Change timezone' })
    await user.click(submit)
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Choose Keep scheduled times.')
    await user.click(submit)
    expect(await screen.findByRole('alert')).toHaveTextContent('Your saved timezone changed')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText('Asia/Tokyo')).toBeVisible()
  })

  it('restores a different browser timezone through the same confirmation flow', async () => {
    vi.mocked(api.detectBrowserTimezone).mockReturnValue('America/New_York')
    vi.mocked(api.changeTimezone).mockResolvedValue({
      ...chicago, timezone: 'America/New_York', source: 'browser_restored', revision: 2, adjustments: noAdjustments,
    })
    const user = start()
    await user.click(await screen.findByRole('button', { name: 'Use browser timezone' }))
    const dialog = await screen.findByRole('dialog', { name: 'Change your timezone?' })
    expect(api.changeTimezone).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Change timezone' }))
    expect(await screen.findByText('Browser timezone restored')).toBeVisible()
    expect(api.changeTimezone).toHaveBeenCalledWith(
      { timezone: 'America/New_York', source: 'browser_restored' }, 1, 'preserve_absolute',
    )
  })

  it('offers a manual choice when explicit browser detection fails', async () => {
    vi.mocked(api.detectBrowserTimezone).mockReturnValue(null)
    const user = start()
    await user.click(await screen.findByRole('button', { name: 'Use browser timezone' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be detected')
    expect(api.previewTimezoneChange).not.toHaveBeenCalled()
  })
})
