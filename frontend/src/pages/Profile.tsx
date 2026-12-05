import { useEffect, useRef, useState } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { emailErrorMessage, updateEmail, type EmailAction } from '../api/accountEmail'
import { useAuth } from '../auth/AuthState'
import { useAccountEmail } from '../auth/EmailState'
import { EmailManagementDialog, type DialogAction } from '../components/EmailManagementDialog'
import { NotificationPreferencesCard } from '../components/NotificationPreferencesCard'
import { TimezoneCard } from '../components/TimezoneCard'
import { getInitials } from '../utils/initials'
import './Auth.css'

const successMessages = {
  remove: 'Email address removed.',
  cancel: 'Pending email change canceled.',
}

export default function Profile() {
  const { user } = useAuth()
  const { hash } = useLocation()
  const { email, error, refresh, apply } = useAccountEmail()
  const [query, setQuery] = useSearchParams()
  const [dialog, setDialog] = useState<DialogAction>()
  const [message, setMessage] = useState<{ text: string; error?: boolean }>()
  const [resending, setResending] = useState(false)
  const inFlight = useRef(false)
  const emailHeading = useRef<HTMLHeadingElement>(null)
  const opener = useRef<HTMLElement | null>(null)

  useEffect(() => { void refresh() }, [refresh])
  useEffect(() => {
    if (hash === '#timezone') document.getElementById('timezone-heading')?.focus()
  }, [hash])

  const current = email?.verified_email
  const pending = email?.pending_email
  const promptAdd = Boolean(email && !current && !pending && query.get('email') === 'add')
  const activeDialog = dialog ?? (promptAdd ? 'add' : undefined)

  function openDialog(action: DialogAction, button: HTMLButtonElement) {
    opener.current = button
    setMessage(undefined)
    setDialog(action)
  }

  function closeDialog() {
    setDialog(undefined)
    if (query.has('email')) setQuery({}, { replace: true })
    requestAnimationFrame(() => {
      if (opener.current?.isConnected) opener.current.focus()
      else emailHeading.current?.focus()
      opener.current = null
    })
  }

  async function perform(action: EmailAction, input?: { email?: string; password?: string }) {
    setMessage(undefined)
    try {
      const result = await updateEmail(action, input)
      apply(result)
      void refresh()
      if (result.delivery === 'unavailable') {
        setMessage({
          error: true,
          text: 'The verification email could not be sent. Your pending address is saved. Wait a minute and resend verification.',
        })
      } else if (result.delivery === 'accepted') {
        setMessage({ text: 'Verification email sent. Check your inbox.' })
      } else if (result.delivery === 'uncertain') {
        setMessage({ text: 'Delivery could not be confirmed. If a link arrives, you can still use it within 24 hours.' })
      } else if (action === 'remove' || action === 'cancel') {
        setMessage({ text: action === 'cancel' && !result.canceled
          ? 'There is no pending change to cancel. Review the current email state.'
          : successMessages[action] })
      }
    } catch (failure) {
      void refresh()
      return emailErrorMessage(failure)
    }
  }

  async function resend() {
    if (inFlight.current) return
    inFlight.current = true
    setResending(true)
    try {
      const failure = await perform('resend')
      if (failure) setMessage({ text: failure, error: true })
    } finally {
      inFlight.current = false
      setResending(false)
    }
  }

  if (!user) return null

  return (
    <section className="profile-page" aria-labelledby="profile-heading">
      <header className="profile-heading">
        <h1 id="profile-heading">Profile</h1>
        <p>Manage your account, email address, notification preferences and timezone.</p>
      </header>
      <section className="profile-card" aria-labelledby="identity-heading">
        <h2 id="identity-heading">Account</h2>
        <div className="profile-identity">
          <span className="account-card__avatar" aria-hidden="true">{getInitials(user.username)}</span>
          <div><strong>{user.username}</strong><small>Username</small></div>
        </div>
        <p>You sign in using your username. Adding an email address is optional.</p>
      </section>
      <section className="profile-card" id="email-address" aria-labelledby="email-heading">
        <h2 id="email-heading" ref={emailHeading} tabIndex={-1}>Email address</h2>
        <p>Use a verified email for password recovery and optional email notifications.</p>
        <p>During the email sandbox, only the authorized demonstration address can receive verification and password reset emails.</p>
        {error && <p role="alert">{error} <button className="email-button" type="button" onClick={refresh}>Try again</button></p>}
        {!email && !error && <p role="status">Loading email settings…</p>}
        {message && <p className={`auth-message auth-message--${message.error ? 'error' : 'success'}`} role={message.error ? 'alert' : 'status'}>{message.text}</p>}
        {email && !current && !pending && <div className="profile-email-row">
          <strong>No email address added</strong>
          <p>You can still use SquareOne without an email address.</p>
          <button className="email-button email-button--primary" type="button" onClick={(event) => openDialog('add', event.currentTarget)}>Add email address</button>
        </div>}
        {current && <div className="profile-email-row">
          <small>Current email address</small>
          <div className="profile-email-value">
            <strong>{current}</strong><span className="email-badge">Verified</span>
          </div>
          <p>{pending
            ? 'Your current email remains active until you verify its replacement.'
            : 'This address is used for password recovery and eligible email notifications.'}</p>
        </div>}
        {pending && <div className="profile-email-row">
          <small>{current ? 'Pending email change' : 'Email awaiting verification'}</small>
          <strong>{pending}</strong>
          <span className="email-badge email-badge--warning">{current ? 'Awaiting verification' : 'Not verified'}</span>
          <div className="email-notice">
            <strong>{current ? 'Your current email is still active' : 'Check your inbox'}</strong>
            <p>{current
              ? 'Your new address replaces it only after verification. Verification links expire in 24 hours.'
              : 'Use the verification link if you received one. Links expire in 24 hours, and you can request another if needed.'}</p>
          </div>
        </div>}
        {(current || pending) && <div className="email-actions profile-actions">
          {pending && <button className="email-button email-button--primary" disabled={resending} type="button" onClick={resend}>
            {resending ? 'Sending…' : 'Resend verification'}
          </button>}
          {current && pending
            ? <button className="email-button" type="button" onClick={(event) => openDialog('cancel', event.currentTarget)}>Cancel change</button>
            : <button className="email-button" type="button" onClick={(event) => openDialog('change', event.currentTarget)}>Change email</button>}
          <button className={`email-button${current && pending ? ' profile-actions__remove' : ''}`} type="button" onClick={(event) => openDialog('remove', event.currentTarget)}>Remove email</button>
        </div>}
      </section>
      <NotificationPreferencesCard key={user.id} needsVerifiedEmail={Boolean(email && !current)} />
      <TimezoneCard key={`timezone-${user.id}`} />
      {activeDialog && <EmailManagementDialog key={activeDialog} action={activeDialog}
        verified={Boolean(current)} submit={(input) => perform(activeDialog, input)} close={closeDialog} />}
    </section>
  )
}
