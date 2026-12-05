import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import * as auth from '../api/auth'
import { authClient, getAccessHeaders, setAccessToken } from '../api/client'

vi.mock('../api/accountTimezone', async (original) => ({
  ...await original<typeof import('../api/accountTimezone')>(),
  readTimezone: async () => ({ timezone: 'UTC', initialized: true, revision: 1, source: 'manual' }),
}))

vi.mock('../api/auth', async (importOriginal) => ({
  ...await importOriginal<typeof auth>(),
  restoreSession: vi.fn(),
  login: vi.fn(),
}))
vi.mock('../api/accountEmail', async (importOriginal) => ({
  ...await importOriginal<typeof import('../api/accountEmail')>(),
  readEmailState: vi.fn().mockResolvedValue({ verified_email: 'fixture@example.test', pending_email: null }),
}))

const credential = {
  request: 'f86a4d85-f69b-4424-823c-61f76ccc0134',
  token: 'fake01-' + 'a'.repeat(32),
}
const resetPath = '/reset-password#' + new URLSearchParams(credential).toString()
const apiPath = '/auth/password-reset/'
const samplePassword = 'Test-only passphrase'
const spyOnPost = () => vi.spyOn(authClient, 'post')
let post: ReturnType<typeof spyOnPost>

function failure(status?: number, data?: object) {
  const error = new AxiosError('request failed')
  if (status) {
    error.response = {
      status, statusText: '', headers: new AxiosHeaders(), data,
      config: { headers: new AxiosHeaders() },
    }
  }
  return error
}

function start(path: string, authenticated = false) {
  if (authenticated) {
    vi.mocked(auth.restoreSession).mockResolvedValue({ id: 17, username: 'fixture', is_staff: false })
    setAccessToken('fixture-access')
  }
  window.history.replaceState(null, '', path)
  render(<App />)
  return userEvent.setup()
}

const main = () => within(screen.getByRole('main'))

async function enterPasswords(user: ReturnType<typeof userEvent.setup>, confirmation = samplePassword) {
  await user.type(await screen.findByLabelText('New password', { exact: true }), samplePassword)
  await user.type(screen.getByLabelText('Confirm new password', { exact: true }), confirmation)
}

beforeEach(() => {
  vi.restoreAllMocks()
  vi.mocked(auth.login).mockReset()
  vi.mocked(auth.restoreSession).mockReset().mockRejectedValue(new Error('Anonymous'))
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })))
  document.cookie = 'csrftoken=test-csrf; path=/'
  setAccessToken(null)
  localStorage.clear()
  sessionStorage.clear()
  post = spyOnPost().mockRejectedValue(new Error('Unexpected API call'))
})

describe('password reset request', () => {
  it('adds Forgot password to username sign-in and navigates to the recovery form', async () => {
    const user = start('/login')
    expect(await screen.findByLabelText('Username')).toBeRequired()
    await user.click(main().getByRole('link', { name: 'Forgot password?' }))
    expect(main().getByRole('heading', { name: 'Forgot your password?' })).toBeVisible()
    expect(screen.getByLabelText('Email address')).toHaveAttribute('autocomplete', 'email')
    expect(post).not.toHaveBeenCalled()
  })

  it('validates email locally and handles field-level server validation', async () => {
    post.mockRejectedValueOnce(failure(400, { email: ['Enter a valid email address.'] }))
    const user = start('/forgot-password')
    const input = screen.getByLabelText('Email address')
    const button = screen.getByRole('button', { name: 'Send reset link' })
    await user.type(input, 'invalid')
    await user.click(button)
    expect(input).toBeInvalid()
    expect(post).not.toHaveBeenCalled()
    await user.clear(input)
    await user.type(input, 'fixture@example.test')
    await user.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email address.')
    expect(input).toHaveAttribute('aria-invalid', 'true')
  })

  it('disables submission while pending, displays the generic confirmation and returns without sending', async () => {
    let finish: (value: { data: { result: string } }) => void = () => undefined
    post.mockReturnValueOnce(new Promise((resolve) => { finish = resolve }))
    const user = start('/forgot-password')
    await user.type(screen.getByLabelText('Email address'), 'fixture@example.test')
    await user.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(screen.getByRole('button', { name: 'Sending…' })).toBeDisabled()
    expect(post).toHaveBeenCalledWith(apiPath + 'request/', { email: 'fixture@example.test' }, {
      headers: { 'X-CSRFToken': 'test-csrf' },
    })
    await act(async () => finish({ data: { result: 'received' } }))
    expect(await screen.findByRole('heading', { name: 'Check your inbox' })).toHaveFocus()
    expect(screen.getByText(/eligible SquareOne account with a verified email/)).toBeVisible()
    expect(screen.getByText(/latest link within one hour/)).toBeVisible()
    expect(window.location.href).not.toContain('fixture')
    await user.click(screen.getByRole('button', { name: 'Request another link' }))
    expect(screen.getByLabelText('Email address')).toHaveValue('')
    expect(post).toHaveBeenCalledTimes(1)
  })

  it.each([
    [undefined, 'Unable to reach the server'],
    [429, 'Too many attempts'],
    [503, 'Please try again'],
  ])('renders retryable request failures for status %s', async (status, message) => {
    post.mockRejectedValueOnce(failure(status))
    const user = start('/forgot-password')
    await user.type(screen.getByLabelText('Email address'), 'fixture@example.test')
    await user.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(screen.getByRole('button', { name: 'Send reset link' })).toBeEnabled()
  })
})

describe('password reset form and results', () => {
  it('cleans the URL, checks the link without changing the password, and toggles each field', async () => {
    post.mockResolvedValueOnce({ data: { result: 'valid' } })
    const user = start(resetPath)
    const first = await screen.findByLabelText('New password', { exact: true })
    const second = screen.getByLabelText('Confirm new password', { exact: true })
    expect(window.location.hash).toBe('')
    expect(post).toHaveBeenCalledExactlyOnceWith(apiPath + 'validate/', credential, {
      headers: { 'X-CSRFToken': 'test-csrf' },
    })
    expect(first).toHaveAttribute('autocomplete', 'new-password')
    await user.click(screen.getByRole('button', { name: 'Show new password' }))
    expect(first).toHaveAttribute('type', 'text')
    expect(second).toHaveAttribute('type', 'password')
    await user.click(screen.getByRole('button', { name: 'Show confirm new password' }))
    expect(second).toHaveAttribute('type', 'text')
    await user.click(screen.getByRole('button', { name: 'Hide new password' }))
    expect(first).toHaveAttribute('type', 'password')
    expect(localStorage.length + sessionStorage.length).toBe(0)
  })

  it('reports mismatch locally and Django field validation without consuming the reset', async () => {
    post.mockResolvedValueOnce({ data: { result: 'valid' } })
      .mockRejectedValueOnce(failure(400, { password: ['This password is too common.'] }))
    const user = start(resetPath)
    await enterPasswords(user, 'Mismatch')
    const submit = screen.getByRole('button', { name: 'Reset password' })
    await user.click(submit)
    expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match.')
    expect(post).toHaveBeenCalledTimes(1)
    const confirmation = screen.getByLabelText('Confirm new password', { exact: true })
    await user.clear(confirmation)
    await user.type(confirmation, samplePassword)
    await user.click(submit)
    expect(await screen.findByRole('alert')).toHaveTextContent('This password is too common.')
    expect(confirmation).toHaveValue(samplePassword)
    expect(submit).toBeEnabled()
  })

  it('clears the signed-in provider and access token after success and offers sign-in', async () => {
    let finish: (value: { data: { result: string } }) => void = () => undefined
    post.mockResolvedValueOnce({ data: { result: 'valid' } })
      .mockReturnValueOnce(new Promise((resolve) => { finish = resolve }))
    const user = start(resetPath, true)
    expect(await screen.findByRole('button', { name: /open account menu/i })).toBeVisible()
    await enterPasswords(user)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(screen.getByRole('button', { name: 'Resetting password…' })).toBeDisabled()
    expect(post).toHaveBeenLastCalledWith(apiPath + 'confirm/', {
      ...credential, password: samplePassword, password_confirm: samplePassword,
    }, { headers: { 'X-CSRFToken': 'test-csrf', Authorization: 'Bearer fixture-access' } })
    await act(async () => finish({ data: { result: 'reset' } }))
    expect(await screen.findByRole('heading', { name: 'Password reset successful' })).toHaveFocus()
    expect(screen.queryByRole('button', { name: /open account menu/i })).toBeNull()
    expect(screen.queryByLabelText('New password', { exact: true })).toBeNull()
    expect(getAccessHeaders()).toEqual({})
    expect(auth.login).not.toHaveBeenCalled()
    expect(main().getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login')
  })

  it.each([
    [410, 'expired', 'Reset link expired'],
    [400, 'unavailable', 'Reset link unavailable'],
  ])('shows the appropriate result for a link that is %s %s', async (status, result, heading) => {
    post.mockRejectedValueOnce(failure(status, { result }))
    start(resetPath)
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
    expect(main().getByRole('link', { name: 'Request a new reset link' })).toHaveAttribute('href', '/forgot-password')
    expect(post).toHaveBeenCalledTimes(1)
  })

  it('allows recovery after the fragment was lost on reload', async () => {
    start('/reset-password')
    expect(await screen.findByText(/reopen the original email link/i)).toBeVisible()
    expect(post).not.toHaveBeenCalled()
  })

  it('retry-checks temporary failures and handles expiration during final submission', async () => {
    post.mockRejectedValueOnce(failure(503))
      .mockResolvedValueOnce({ data: { result: 'valid' } })
      .mockRejectedValueOnce(failure(410, { result: 'expired' }))
    const user = start(resetPath)
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    await enterPasswords(user)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByRole('heading', { name: 'Reset link expired' })).toBeVisible()
    expect(auth.login).not.toHaveBeenCalled()
  })

  it('keeps passwords only in the current form after a retryable confirm failure', async () => {
    post.mockResolvedValueOnce({ data: { result: 'valid' } })
      .mockRejectedValueOnce(failure())
      .mockResolvedValueOnce({ data: { result: 'reset' } })
    const user = start(resetPath)
    await enterPasswords(user)
    const submit = screen.getByRole('button', { name: 'Reset password' })
    await user.click(submit)
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to reach the server')
    expect(submit).toBeEnabled()
    await user.click(submit)
    expect(await screen.findByRole('heading', { name: 'Password reset successful' })).toBeVisible()
    expect(localStorage.length + sessionStorage.length).toBe(0)
  })

  it('checks a second link opened by fragment navigation without reusing the prior credential', async () => {
    post.mockRejectedValueOnce(failure(400, { result: 'unavailable' }))
      .mockResolvedValueOnce({ data: { result: 'valid' } })
    start(resetPath)
    await screen.findByRole('heading', { name: 'Reset link unavailable' })
    const next = { ...credential, token: 'fake02-' + 'b'.repeat(32) }
    act(() => {
      window.location.hash = new URLSearchParams(next).toString()
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })
    expect(await screen.findByLabelText('New password', { exact: true })).toBeVisible()
    await waitFor(() => expect(window.location.hash).toBe(''))
    expect(post).toHaveBeenLastCalledWith(apiPath + 'validate/', next, expect.any(Object))
  })
})
