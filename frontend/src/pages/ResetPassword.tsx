import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  checkPasswordReset, confirmPasswordReset, recoveryError, type ResetCredential,
} from '../api/passwordRecovery'
import { useAuth } from '../auth/AuthState'
import './Auth.css'
import './PasswordRecovery.css'

type ResetResult = 'reset' | 'expired' | 'unavailable'

const results: Record<ResetResult, { badge: string; heading: string; description: string; detail?: string }> = {
  reset: {
    badge: 'Password reset complete',
    heading: 'Password reset successful',
    description: 'Your password has been updated.',
    detail: 'Your existing sessions have ended. Sign in with your username and new password to return to SquareOne.',
  },
  expired: {
    badge: 'Reset link issue',
    heading: 'Reset link expired',
    description: 'Password reset links expire after one hour. Request a new link to continue.',
  },
  unavailable: {
    badge: 'Reset link issue',
    heading: 'Reset link unavailable',
    description: 'This link may be invalid, already used, revoked, or replaced by a newer request.',
    detail: 'If you refreshed this page, reopen the original email link. If you’re signed in to another account, sign out before opening the link.',
  },
}

type Phase = ResetResult | 'checking' | 'retry' | 'valid'

function readCredential() {
  const params = new URLSearchParams(window.location.hash.slice(1))
  const request = params.get('request')
  const token = params.get('token')
  if (!request || !token || !/^[\da-f-]{36}$/i.test(request) || !/^[\da-z]{1,13}-[\da-f]{32}$/.test(token)) {
    return null
  }
  return { request, token }
}

function clearFragment() {
  if (window.location.hash) {
    const { pathname, search } = window.location
    window.history.replaceState(window.history.state, '', pathname + search)
  }
}

function PasswordField({ confirm = false, error }: { confirm?: boolean; error?: string }) {
  const [visible, setVisible] = useState(false)
  const name = confirm ? 'password_confirm' : 'password'
  const label = confirm ? 'Confirm new password' : 'New password'
  const id = `reset-${name}`
  return (
    <div className="auth-field">
      <label htmlFor={id}>{label}</label>
      <span className="auth-password">
        <input
          id={id} name={name} type={visible ? 'text' : 'password'} autoComplete="new-password" required
          maxLength={4096} placeholder={confirm ? 'Re-enter your new password' : 'Enter a new password'}
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-error` : confirm ? undefined : 'reset-password-hint'}
        />
        <button
          className="auth-password__toggle" type="button" aria-pressed={visible}
          aria-label={`${visible ? 'Hide' : 'Show'} ${label.toLowerCase()}`}
          onClick={() => setVisible(!visible)}
        >
          {visible ? 'Hide' : 'Show'}
        </button>
      </span>
      {error && <small id={`${id}-error`} role="alert">{error}</small>}
      {!confirm && <small className="auth-field__hint" id="reset-password-hint">Use at least 8 characters and avoid passwords similar to your username.</small>}
    </div>
  )
}

function ResetFlow({ credential }: { credential: ResetCredential | null }) {
  const { status } = useAuth()
  const ready = status !== 'initializing'
  const [phase, setPhase] = useState<Phase>(credential ? 'checking' : 'unavailable')
  const [checkAttempt, setCheckAttempt] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const heading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (!credential || !ready) return
    let active = true
    checkPasswordReset(credential)
      .then((result) => { if (active) setPhase(result) })
      .catch((error) => {
        if (active) {
          setErrors(recoveryError(error))
          setPhase('retry')
        }
      })
    return () => { active = false }
  }, [credential, ready, checkAttempt])

  useLayoutEffect(() => {
    if (phase !== 'checking') heading.current?.focus()
  }, [phase])

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!credential || submitting) return
    const form = new FormData(event.currentTarget)
    const password = String(form.get('password'))
    const confirmation = String(form.get('password_confirm'))
    if (password !== confirmation) {
      setErrors({ password_confirm: 'Passwords do not match.' })
      return
    }
    setSubmitting(true)
    setErrors({})
    try {
      setPhase(await confirmPasswordReset(credential, password, confirmation))
    } catch (error) {
      setErrors(recoveryError(error, ['password', 'password_confirm']))
    } finally {
      setSubmitting(false)
    }
  }

  const copy = phase === 'reset' || phase === 'expired' || phase === 'unavailable' ? results[phase] : null
  return (
    <section className="auth-page recovery-page" aria-labelledby="reset-heading">
      <div className="auth-card recovery-card">
        {copy && <span className={`email-badge${phase === 'reset' ? '' : ' email-badge--warning'}`}>{copy.badge}</span>}
        <h1 id="reset-heading" className={phase === 'reset' ? 'recovery-success-heading' : phase === 'valid' ? 'recovery-reset-heading' : undefined} tabIndex={-1} ref={heading}>
          {copy?.heading ?? 'Reset your password'}
        </h1>
        {copy ? (
          <>
            <p>{copy.description}</p>
            {copy.detail && <p>{copy.detail}</p>}
            <Link className="email-button email-button--primary" to={phase === 'reset' ? '/login' : '/forgot-password'}>
              {phase === 'reset' ? 'Sign in' : 'Request a new reset link'}
            </Link>
          </>
        ) : phase === 'valid' ? (
          <>
            <p>Choose a new password for your SquareOne account.</p>
            <form className="auth-form recovery-form" onSubmit={handleSubmit}>
              {errors.form && <p className="auth-message auth-message--error" role="alert">{errors.form}</p>}
              <PasswordField error={errors.password} />
              <PasswordField confirm error={errors.password_confirm} />
              <div className="recovery-session-notice">
                <strong>Your existing sessions will end.</strong>
                <p>After resetting your password, sign in again on all devices using your new password.</p>
              </div>
              <button className="auth-submit" disabled={submitting} type="submit">
                {submitting ? 'Resetting password…' : 'Reset password'}
              </button>
            </form>
          </>
        ) : phase === 'retry' ? (
          <>
            <p className="auth-message auth-message--error" role="alert">{errors.form}</p>
            <button className="auth-submit" type="button" onClick={() => {
              setErrors({})
              setPhase('checking')
              setCheckAttempt((attempt) => attempt + 1)
            }}>Try again</button>
          </>
        ) : <p role="status">Checking your reset link…</p>}
        {phase !== 'reset' && <Link className="recovery-link" to="/login">Back to sign in</Link>}
      </div>
    </section>
  )
}

export default function ResetPassword() {
  const [link, setLink] = useState(() => ({ credential: readCredential(), version: 0 }))

  useLayoutEffect(() => {
    clearFragment()
    function openNewLink() {
      if (window.location.pathname !== '/reset-password' || !window.location.hash) return
      const credential = readCredential()
      clearFragment()
      setLink(({ version }) => ({ credential, version: version + 1 }))
    }

    window.addEventListener('hashchange', openNewLink)
    return () => window.removeEventListener('hashchange', openNewLink)
  }, [])

  return <ResetFlow key={link.version} credential={link.credential} />
}
