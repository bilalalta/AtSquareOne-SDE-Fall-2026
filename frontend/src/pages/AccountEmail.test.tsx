import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import * as accountApi from '../api/accountEmail'
import * as authApi from '../api/auth'
import * as preferencesApi from '../api/notificationPreferences'

vi.mock('../api/accountTimezone', async (original) => ({
  ...await original<typeof import('../api/accountTimezone')>(),
  readTimezone: async () => ({ timezone: 'UTC', initialized: true, revision: 1, source: 'manual' }),
}))

vi.mock('../api/auth', async (importOriginal) => ({
  ...await importOriginal<typeof authApi>(),
  restoreSession: vi.fn(),
  login: vi.fn(),
  register: vi.fn(),
}))
vi.mock('../api/accountEmail', async (importOriginal) => ({
  ...await importOriginal<typeof accountApi>(),
  readEmailState: vi.fn(),
  updateEmail: vi.fn(),
  verifyEmail: vi.fn(),
}))
vi.mock('../components/HealthCheck', () => ({ default: () => <p>Public health page</p> }))
vi.mock('../api/notificationPreferences', () => ({ readNotificationPreferences: vi.fn() }))

const account = { id: 42, username: 'sample_applicant', is_staff: false }
const empty = { verified_email: null, pending_email: null }
const pending = { ...empty, pending_email: 'pending@example.test' }
const verified = { ...empty, verified_email: 'verified@example.test' }
const both = { ...pending, ...verified, pending_email: pending.pending_email }
const token = 'A'.repeat(43)

function start(path: string, authenticated = true) {
  if (authenticated) vi.mocked(authApi.restoreSession).mockResolvedValue(account)
  else vi.mocked(authApi.restoreSession).mockRejectedValue(new Error('Anonymous'))
  window.history.replaceState(null, '', path)
  const user = userEvent.setup()
  render(<App />)
  return user
}

function apiFailure(status: number, data?: object) {
  const error = new AxiosError('request failed')
  error.response = {
    status, statusText: '', headers: { 'retry-after': '60' }, data,
    config: { headers: new AxiosHeaders() },
  }
  return error
}

beforeEach(() => {
  vi.resetAllMocks()
  sessionStorage.clear()
  vi.mocked(accountApi.readEmailState).mockResolvedValue(empty)
  vi.mocked(preferencesApi.readNotificationPreferences).mockResolvedValue({
    resume_upload_confirmation_emails: true, application_reminder_emails: true,
  })
  vi.mocked(authApi.register).mockResolvedValue(account)
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })))
})

describe('profile and account navigation', () => {
  it('redirects anonymous Profile visitors to sign in', async () => {
    start('/profile', false)
    expect(await screen.findByRole('heading', { name: 'Sign in to SquareOne' })).toBeVisible()
    expect(window.location.pathname).toBe('/login')
    expect(accountApi.readEmailState).not.toHaveBeenCalled()
  })

  it('opens Profile from the account menu and keeps logout', async () => {
    const user = start('/health')
    await user.click(await screen.findByRole('button', { name: /open account menu/i }))
    const menu = screen.getByRole('menu')
    expect(within(menu).getByRole('menuitem', { name: 'Log out' })).toBeVisible()
    await user.click(within(menu).getByRole('menuitem', { name: 'Profile' }))
    expect(await screen.findByRole('heading', { name: 'Profile' })).toBeVisible()
    expect(await screen.findByText('No email address added')).toBeVisible()
  })

  it.each([
    [pending, 'Not verified'],
    [verified, 'Verified'],
    [both, 'Awaiting verification'],
  ])('shows the correct email state for %j', async (state, label) => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(state)
    start('/profile')
    expect(await screen.findByText(label, { exact: true })).toBeVisible()
    if (state.verified_email) expect(screen.getByText(state.verified_email)).toBeVisible()
    if (state.pending_email) expect(screen.getByText(state.pending_email)).toBeVisible()
  })

  it.each([
    [verified, 'This address is used for password recovery and eligible email notifications.'],
    [both, 'Your current email remains active until you verify its replacement.'],
  ])('describes the current verified email for %j', async (state, wording) => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(state)
    start('/profile')
    expect(await screen.findByText(wording)).toBeVisible()
  })

  it('shows loading, a safe API failure, and a working retry', async () => {
    let reject: (error: Error) => void = () => undefined
    vi.mocked(accountApi.readEmailState).mockReturnValue(new Promise((_, fail) => { reject = fail }))
    const user = start('/profile')
    expect(await screen.findByText('Loading email settings…')).toBeVisible()
    await act(async () => reject(new Error('network')))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to reach SquareOne')
    vi.mocked(accountApi.readEmailState).mockResolvedValue(empty)
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No email address added')).toBeVisible()
  })

  it('adds an email, refreshes Profile and shows failed delivery distinctly', async () => {
    const user = start('/profile')
    await user.click(await screen.findByRole('button', { name: 'Add email address' }))
    const dialog = within(screen.getByRole('dialog'))
    await user.type(dialog.getByLabelText('Email address'), pending.pending_email!)
    const reads = vi.mocked(accountApi.readEmailState).mock.calls.length
    vi.mocked(accountApi.updateEmail).mockResolvedValue({ ...pending, delivery: 'unavailable' })
    vi.mocked(accountApi.readEmailState).mockResolvedValue(pending)
    await user.click(dialog.getByRole('button', { name: 'Send verification email' }))
    expect(accountApi.updateEmail).toHaveBeenCalledWith('add', { email: pending.pending_email })
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be sent')
    expect(screen.getByText('Not verified')).toBeVisible()
    expect(vi.mocked(accountApi.readEmailState).mock.calls.length).toBeGreaterThan(reads)
  })

  it('requires a masked current password for Change and renders inline API errors', async () => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(verified)
    vi.mocked(accountApi.updateEmail).mockRejectedValue(apiFailure(400, { password: ['Enter your current password.'] }))
    const user = start('/profile')
    const opener = await screen.findByRole('button', { name: 'Change email' })
    await user.click(opener)
    const dialog = within(screen.getByRole('dialog'))
    const password = dialog.getByLabelText('Current password')
    expect(password).toHaveAttribute('type', 'password')
    expect(password).toBeRequired()
    await user.type(dialog.getByLabelText('New email address'), pending.pending_email!)
    await user.type(password, 'test password')
    await user.click(dialog.getByRole('button', { name: 'Send verification email' }))
    expect(accountApi.updateEmail).toHaveBeenCalledWith('change', { email: pending.pending_email, password: 'test password' })
    expect(await dialog.findByRole('alert')).toHaveTextContent('Enter your current password.')
    await user.click(dialog.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(opener).toHaveFocus())
    await user.click(opener)
    expect(screen.getByLabelText('Current password')).toHaveValue('')
  })

  it('warns before removing email and clears Profile after password confirmation', async () => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(both)
    const user = start('/profile')
    await user.click(await screen.findByRole('button', { name: 'Remove email' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/invalidates outstanding password reset links/i)).toBeVisible()
    expect(dialog.getByText(/uploaded documents, in-app reminders/i)).toBeVisible()
    await user.type(dialog.getByLabelText('Current password'), 'current password')
    vi.mocked(accountApi.updateEmail).mockResolvedValue(empty)
    vi.mocked(accountApi.readEmailState).mockResolvedValue(empty)
    await user.click(dialog.getByRole('button', { name: 'Remove email' }))
    expect(accountApi.updateEmail).toHaveBeenCalledWith('remove', { password: 'current password' })
    expect(await screen.findByText('No email address added')).toBeVisible()
  })

  it('cancels a replacement and preserves the current address', async () => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(both)
    const user = start('/profile')
    await user.click(await screen.findByRole('button', { name: 'Cancel change' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(await dialog.findByText(/verification link will be invalidated/i)).toBeVisible()
    vi.mocked(accountApi.readEmailState).mockResolvedValue(verified)
    vi.mocked(accountApi.updateEmail).mockResolvedValue({ ...verified, canceled: true })
    await user.click(dialog.getByRole('button', { name: 'Cancel change' }))
    expect(await screen.findByText('Pending email change canceled.')).toBeVisible()
    expect(screen.getByText(verified.verified_email!)).toBeVisible()
    expect(screen.queryByText(pending.pending_email!)).toBeNull()
  })

  it('reports resend cooldown and successful retry', async () => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(pending)
    vi.mocked(accountApi.updateEmail)
      .mockRejectedValueOnce(apiFailure(429))
      .mockResolvedValueOnce({ ...pending, delivery: 'accepted' })
    const user = start('/profile')
    const resend = await screen.findByRole('button', { name: 'Resend verification' })
    await user.click(resend)
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many attempts')
    await user.click(resend)
    expect(await screen.findByText('Verification email sent. Check your inbox.')).toBeVisible()
  })
})

describe('registration and encouragement', () => {
  it.each(['', 'new@example.test'])('registers with optional email value "%s"', async (email) => {
    const user = start('/register', false)
    const field = await screen.findByLabelText('Email address (optional)')
    expect(field).not.toBeRequired()
    if (email) await user.type(field, email)
    await user.type(screen.getByLabelText('Username'), account.username)
    await user.type(screen.getByLabelText('Password', { exact: true }), 'Test password')
    await user.type(screen.getByLabelText('Confirm password', { exact: true }), 'Test password')
    await user.click(within(screen.getByRole('main')).getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('status')).toHaveTextContent(email ? 'verification link' : 'Account created')
    expect(authApi.register).toHaveBeenCalledWith({
      username: account.username, password: 'Test password', password_confirm: 'Test password', ...(email && { email }),
    })
  })

  it.each([
    [empty, 'Add email'],
    [pending, 'Verify email'],
  ])('dismisses the banner for %j without mutating email state', async (state, label) => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(state)
    const user = start('/health')
    const banner = await screen.findByRole('complementary', { name: 'Email address setup' })
    expect(within(banner).getByRole('link', { name: label })).toHaveAttribute('href', expect.stringContaining('/profile'))
    await user.click(within(banner).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('complementary', { name: 'Email address setup' })).toBeNull()
    expect(sessionStorage.length).toBe(1)
    expect(accountApi.updateEmail).not.toHaveBeenCalled()
  })

  it('suppresses the banner when a verified address has a pending replacement', async () => {
    vi.mocked(accountApi.readEmailState).mockResolvedValue(both)
    start('/health')
    await waitFor(() => expect(accountApi.readEmailState).toHaveBeenCalled())
    expect(screen.queryByRole('complementary', { name: 'Email address setup' })).toBeNull()
  })
})

describe('public verification', () => {
  it.each([
    ['verified', 'Email verified'],
    ['expired', 'Verification link expired'],
    ['unavailable', 'Verification link unavailable'],
  ] as const)('waits for explicit confirmation then shows %s', async (result, heading) => {
    vi.mocked(accountApi.verifyEmail).mockResolvedValue(result)
    const user = start(`/verify-email#token=${token}`, false)
    const confirm = await screen.findByRole('button', { name: 'Verify email address' })
    expect(window.location.hash).toBe('')
    expect(accountApi.verifyEmail).not.toHaveBeenCalled()
    await waitFor(() => expect(confirm).toBeEnabled())
    await user.click(confirm)
    expect(accountApi.verifyEmail).toHaveBeenCalledWith(token, false)
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
    expect(authApi.login).not.toHaveBeenCalled()
  })

  it('keeps a token in memory after a network failure and refreshes the signed-in account after retry', async () => {
    vi.mocked(accountApi.verifyEmail).mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce('verified')
    const user = start(`/verify-email#token=${token}`)
    const confirm = screen.getByRole('button', { name: 'Verify email address' })
    await waitFor(() => expect(confirm).toBeEnabled())
    await user.click(confirm)
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to reach SquareOne')
    const reads = vi.mocked(accountApi.readEmailState).mock.calls.length
    await user.click(confirm)
    expect(await screen.findByRole('link', { name: 'Return to Profile' })).toHaveAttribute('href', '/profile')
    expect(vi.mocked(accountApi.readEmailState).mock.calls.length).toBeGreaterThan(reads)
    expect(sessionStorage.length).toBe(0)
  })

  it('handles a second verification link opened in the same tab', async () => {
    vi.mocked(accountApi.verifyEmail).mockResolvedValueOnce('verified').mockResolvedValueOnce('unavailable')
    const user = start(`/verify-email#token=${token}`, false)
    const confirm = await screen.findByRole('button', { name: 'Verify email address' })
    await waitFor(() => expect(confirm).toBeEnabled())
    await user.click(confirm)
    expect(await screen.findByRole('heading', { name: 'Email verified' })).toBeVisible()

    act(() => {
      window.location.hash = `token=${'B'.repeat(43)}`
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })
    expect(accountApi.verifyEmail).toHaveBeenCalledTimes(1)
    expect(window.location.hash).toBe('')
    await user.click(await screen.findByRole('button', { name: 'Verify email address' }))
    expect(await screen.findByRole('heading', { name: 'Verification link unavailable' })).toBeVisible()
  })

  it('handles malformed links without a verification request', async () => {
    start('/verify-email#token=invalid', false)
    expect(await screen.findByRole('heading', { name: 'Verification link unavailable' })).toBeVisible()
    expect(window.location.hash).toBe('')
    expect(accountApi.verifyEmail).not.toHaveBeenCalled()
  })
})
