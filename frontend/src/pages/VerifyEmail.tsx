import { useLayoutEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { emailErrorMessage, verifyEmail } from '../api/accountEmail'
import { useAuth } from '../auth/AuthState'
import { useAccountEmail } from '../auth/EmailState'
import './Auth.css'

const results = {
  verified: {
    title: 'Email verified',
    heading: 'Verification complete',
    message: 'Your email address is verified and can be used for password recovery and optional email notifications.',
  },
  expired: {
    title: 'Verification link expired',
    heading: 'Verification link issue',
    message: 'This link has expired. Open Profile to request a new verification email.',
  },
  unavailable: {
    title: 'Verification link unavailable',
    heading: 'Verification link issue',
    message: 'This link is invalid, has already been used, or was replaced. If you opened it while signed in to a different account, sign out and reopen the original link.',
  },
}

function readToken() {
  const value = new URLSearchParams(window.location.hash.slice(1)).get('token')
  return value && /^[A-Za-z0-9_-]{43}$/.test(value) ? value : null
}

function clearFragment() {
  if (!window.location.hash) return
  const { pathname, search } = window.location
  window.history.replaceState(window.history.state, '', pathname + search)
}

export default function VerifyEmail() {
  const { status } = useAuth()
  const { refresh } = useAccountEmail()
  const [token, setToken] = useState(readToken)
  const [result, setResult] = useState<keyof typeof results | null>(token ? null : 'unavailable')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string>()
  const inFlight = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const linkVersion = useRef(0)

  useLayoutEffect(() => {
    clearFragment()

    function openNewLink() {
      if (window.location.pathname !== '/verify-email' || !window.location.hash) return
      const next = readToken()
      clearFragment()
      linkVersion.current += 1
      inFlight.current = false
      setToken(next)
      setResult(next ? null : 'unavailable')
      setSubmitting(false)
      setError(undefined)
      heading.current?.focus()
    }

    // Opening a fresh link in the same tab can be a fragment-only navigation.
    window.addEventListener('hashchange', openNewLink)
    return () => window.removeEventListener('hashchange', openNewLink)
  }, [])

  useLayoutEffect(() => {
    if (result) heading.current?.focus()
  }, [result])

  async function confirm() {
    if (!token || inFlight.current || status === 'initializing') return
    inFlight.current = true
    setSubmitting(true)
    setError(undefined)
    const requestVersion = linkVersion.current
    try {
      const outcome = await verifyEmail(token, status === 'authenticated')
      if (requestVersion !== linkVersion.current) return
      setToken(null)
      setResult(outcome)
      if (outcome === 'verified' && status === 'authenticated') void refresh()
    } catch (failure) {
      if (requestVersion === linkVersion.current) setError(emailErrorMessage(failure))
    } finally {
      if (requestVersion === linkVersion.current) {
        setSubmitting(false)
        inFlight.current = false
      }
    }
  }

  const copy = result ? results[result] : null
  const signedIn = status === 'authenticated'

  return (
    <section className="auth-page email-verification" aria-labelledby="verification-heading">
      <div className="auth-card email-verification__card">
        {copy && <span className={`email-badge${result === 'verified' ? '' : ' email-badge--warning'}`}>{copy.heading}</span>}
        <h1 id="verification-heading" tabIndex={-1} ref={heading}>{copy?.title ?? 'Confirm your email address'}</h1>
        {copy ? (
          <>
            <p>{copy.message}</p>
            {result === 'verified' && !signedIn && <p>Sign in with your username to return to SquareOne.</p>}
            {result !== 'verified' && !signedIn && <p>Sign in with your username to open Profile.</p>}
            <Link className="email-button email-button--primary" to={signedIn ? '/profile' : '/login'} state={signedIn ? undefined : { from: '/profile' }}>
              {signedIn ? 'Return to Profile' : 'Sign in'}
            </Link>
          </>
        ) : (
          <>
            <p>Select Verify email address to confirm this request.</p>
            {error && <p className="auth-message auth-message--error" role="alert">{error}</p>}
            <button className="email-button email-button--primary" type="button" onClick={confirm} disabled={submitting || status === 'initializing'}>
              {submitting ? 'Verifying…' : 'Verify email address'}
            </button>
            <p className="email-verification__note">Sign-in is separate. If you did not request verification, you can close this page.</p>
          </>
        )}
      </div>
    </section>
  )
}
