import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import * as emailApi from '../api/accountEmail'
import * as authApi from '../api/auth'
import * as applicationsApi from '../api/applications'
import * as preferencesApi from '../api/notificationPreferences'

vi.mock('../api/accountTimezone', async (original) => ({
  ...await original<typeof import('../api/accountTimezone')>(),
  readTimezone: async () => ({ timezone: 'UTC', initialized: true, revision: 1, source: 'manual' }),
}))

vi.mock('../api/auth', async (importOriginal) => ({
  ...await importOriginal<typeof authApi>(),
  restoreSession: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
}))
vi.mock('../api/accountEmail', () => ({ readEmailState: vi.fn() }))
vi.mock('../api/applications', async (importOriginal) => ({
  ...await importOriginal<typeof applicationsApi>(), getAllApplications: vi.fn(),
}))
vi.mock('../api/notificationPreferences', () => ({
  readNotificationPreferences: vi.fn(),
  updateNotificationPreference: vi.fn(),
}))

const resume = 'resume_upload_confirmation_emails'
const reminder = 'application_reminder_emails'
const defaults = { [resume]: true, [reminder]: true }
const customized = { ...defaults, [resume]: false }
const off = { [resume]: false, [reminder]: false }
const account = { id: 10, username: 'test_member', is_staff: false }
const noEmail = { verified_email: null, pending_email: null }

const read = vi.mocked(preferencesApi.readNotificationPreferences)
const update = vi.mocked(preferencesApi.updateNotificationPreference)
const resumeSwitch = () => screen.findByRole('switch', { name: 'Resume upload confirmation emails' })
const reminderSwitch = () => screen.findByRole('switch', { name: 'Application reminder emails' })
const card = () => screen.findByRole('region', { name: 'Notification preferences' })
const notice = 'Verify an email to receive notifications'

function start() {
  window.history.replaceState(null, '', '/profile')
  const user = userEvent.setup()
  render(<App />)
  return user
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

function rejectedUpdate() {
  const headers = new AxiosHeaders()
  return new AxiosError('Rejected update', undefined, undefined, undefined, {
    status: 400, statusText: 'Bad Request', headers, data: {}, config: { headers },
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  sessionStorage.clear()
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })))
  vi.mocked(authApi.restoreSession).mockResolvedValue(account)
  vi.mocked(emailApi.readEmailState).mockResolvedValue(noEmail)
  vi.mocked(applicationsApi.getAllApplications).mockResolvedValue([])
  read.mockResolvedValue(defaults)
})

describe('Profile notification preferences', () => {
  it('loads defaults, renders accessible switches below email and auto-saves on keyboard activation', async () => {
    update.mockResolvedValue(customized)
    const user = start()
    const section = await card()
    expect(section.previousElementSibling).toHaveAttribute('id', 'email-address')
    expect(within(section).getByText('Changes are saved automatically.')).toBeVisible()
    expect(within(section).getByText(/delivery is limited to authorized demonstration addresses/)).toBeVisible()
    expect(within(section).getByText(/require the reminder delivery service to be running/)).toBeVisible()
    expect(within(section).queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    const control = await resumeSwitch()
    expect(control).toBeChecked()
    expect(control).toHaveAccessibleDescription('Receive a confirmation after a successful resume upload.')
    expect(await reminderSwitch()).toBeChecked()
    control.focus()
    await user.keyboard(' ')
    expect(update).toHaveBeenCalledExactlyOnceWith(resume, false, expect.any(AbortSignal))
    expect(await within(section).findByText('Preference saved.')).toBeVisible()
    expect(control).not.toBeChecked()
    expect(control).toHaveTextContent('Off')
    expect(control).toHaveFocus()
    expect(await reminderSwitch()).toBeChecked()
  })

  it('loads customized persisted values', async () => {
    read.mockResolvedValue(customized)
    start()
    expect(await resumeSwitch()).not.toBeChecked()
    expect(await reminderSwitch()).toBeChecked()
  })

  it('shows initial loading until persisted values are available', async () => {
    const first = deferred<never>()
    read.mockReturnValueOnce(first.promise)
    start()
    expect(await screen.findByText('Loading notification preferences…')).toBeVisible()
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
  })

  it('reloads after an initial request fails', async () => {
    read.mockRejectedValueOnce(new Error('Offline'))
    const user = start()
    expect(await screen.findByText('Could not load notification preferences.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Reload preferences' }))
    expect(await resumeSwitch()).toBeChecked()
  })

  it('prevents duplicate submissions and ignores unrelated values in out-of-order responses', async () => {
    const first = deferred<typeof defaults>()
    const second = deferred<typeof defaults>()
    update.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const user = start()
    const resumeControl = await resumeSwitch()
    const reminderControl = await reminderSwitch()
    await user.click(resumeControl)
    expect(await screen.findByText('Saving…')).toBeVisible()
    expect(resumeControl).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(resumeControl)
    expect(update).toHaveBeenCalledTimes(1)
    expect(reminderControl).not.toHaveAttribute('aria-disabled', 'true')
    await user.click(reminderControl)
    expect(update).toHaveBeenLastCalledWith(reminder, false, expect.any(AbortSignal))
    await act(async () => second.resolve(off))
    expect(reminderControl).not.toBeChecked()
    await act(async () => first.resolve(customized))
    expect(resumeControl).not.toBeChecked()
    expect(reminderControl).not.toBeChecked()
  })

  it('keeps the confirmed value after rejection and retries the requested change', async () => {
    update.mockRejectedValueOnce(rejectedUpdate()).mockResolvedValueOnce(customized)
    const user = start()
    const control = await resumeSwitch()
    await user.click(control)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save this preference.')
    expect(control).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Try saving again' }))
    expect(await screen.findByText('Preference saved.')).toBeVisible()
    expect(control).not.toBeChecked()
    expect(read).toHaveBeenCalledTimes(1)
  })

  it('reconciles a lost response and applies only the affected preference', async () => {
    update.mockRejectedValueOnce(new Error('Connection closed'))
    read.mockResolvedValueOnce(defaults).mockResolvedValueOnce(off)
    const user = start()
    const control = await resumeSwitch()
    await user.click(control)
    expect(await screen.findByText('Preference saved.')).toBeVisible()
    expect(control).not.toBeChecked()
    expect(await reminderSwitch()).toBeChecked()
  })

  it('reports an unconfirmed save and allows the user to check server state', async () => {
    update.mockRejectedValueOnce(new Error('Connection closed')).mockResolvedValueOnce(customized)
    read.mockResolvedValueOnce(defaults).mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce(defaults)
    const user = start()
    const control = await resumeSwitch()
    await user.click(control)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not confirm whether this preference was saved')
    expect(control).toBeChecked()
    expect(control).toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByText('Preference saved.')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Check saved setting' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The latest saved setting differs from your request.')
    await user.click(screen.getByRole('button', { name: 'Try saving again' }))
    expect(await screen.findByText('Preference saved.')).toBeVisible()
    expect(control).not.toBeChecked()
  })

  it.each([
    [noEmail, true],
    [{ ...noEmail, pending_email: 'pending@example.test' }, true],
    [{ ...noEmail, verified_email: 'active@example.test' }, false],
    [{ verified_email: 'active@example.test', pending_email: 'pending@example.test' }, false],
  ])('uses verified ownership in the email provider to show guidance for %j', async (email, showNotice) => {
    vi.mocked(emailApi.readEmailState).mockResolvedValue(email)
    start()
    expect(await resumeSwitch()).not.toHaveAttribute('aria-disabled', 'true')
    expect(await reminderSwitch()).not.toHaveAttribute('aria-disabled', 'true')
    if (showNotice) expect(await screen.findByText(notice)).toBeVisible()
    else {
      await screen.findByText(email.verified_email!)
      expect(screen.queryByText(notice)).not.toBeInTheDocument()
    }
  })

  it('abandons pending work on sign-out and loads another account from scratch', async () => {
    const oldSave = deferred<typeof defaults>()
    update.mockReturnValueOnce(oldSave.promise)
    read.mockResolvedValueOnce(defaults).mockResolvedValueOnce(off)
    vi.mocked(authApi.login).mockResolvedValue({ ...account, id: 11, username: 'other_member' })
    const user = start()
    await user.click(await resumeSwitch())
    const signal = update.mock.calls[0][2]
    await user.click(screen.getByRole('button', { name: /open account menu/i }))
    await user.click(screen.getByRole('menuitem', { name: 'Log out' }))
    expect(await screen.findByRole('heading', { name: 'Sign in to SquareOne' })).toBeVisible()
    await waitFor(() => expect(signal.aborted).toBe(true))
    await user.type(screen.getByLabelText('Username'), 'other_member')
    await user.type(screen.getByLabelText('Password'), 'example-password')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await user.click(await screen.findByRole('button', { name: /open account menu/i }))
    await user.click(screen.getByRole('menuitem', { name: 'Profile' }))
    expect(await reminderSwitch()).not.toBeChecked()
    await act(async () => oldSave.resolve(defaults))
    expect(await resumeSwitch()).not.toBeChecked()
    expect(screen.queryByText('Preference saved.')).not.toBeInTheDocument()
  })
})
