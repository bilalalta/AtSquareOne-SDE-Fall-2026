import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useAuth } from '../auth/AuthState'
import { useAccountEmail } from '../auth/EmailState'

export function EmailEncouragement() {
  const { user } = useAuth()
  const { email } = useAccountEmail()
  const { pathname } = useLocation()
  const [dismissed, setDismissed] = useState<string | null>(null)

  if (!user || !email || email.verified_email ||
      ['/profile', '/verify-email', '/forgot-password', '/reset-password'].includes(pathname)) return null

  const pending = Boolean(email.pending_email)
  const key = `squareone.email-prompt.${user.id}.${pending ? 'verify' : 'add'}`
  let hidden = dismissed === key
  try {
    hidden ||= sessionStorage.getItem(key) === '1'
  } catch {
    // In-memory dismissal also covers browsers that disable storage.
  }
  if (hidden) return null

  return (
    <aside className="email-prompt" aria-label="Email address setup">
      <div>
        <strong>{pending ? 'Verify your email address' : 'Add an email to your account'}</strong>
        <p>{pending
          ? 'Verify your email for password recovery and optional notifications.'
          : 'Add an email for password recovery and optional notifications.'}</p>
      </div>
      <div className="email-actions">
        <Link className="email-button email-button--primary" to={pending ? '/profile#email-address' : '/profile?email=add'}>
          {pending ? 'Verify email' : 'Add email'}
        </Link>
        <button className="email-button" type="button" onClick={() => {
          setDismissed(key)
          try {
            sessionStorage.setItem(key, '1')
          } catch {
            // The current session can still dismiss this banner.
          }
        }}>Dismiss</button>
      </div>
    </aside>
  )
}
