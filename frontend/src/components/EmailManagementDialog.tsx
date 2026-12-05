import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { EmailAction } from '../api/accountEmail'

export type DialogAction = Exclude<EmailAction, 'resend'>

const titles: Record<DialogAction, string> = {
  add: 'Add an email address',
  change: 'Change your email address',
  remove: 'Remove email address?',
  cancel: 'Cancel email change?',
}

export function EmailManagementDialog({ action, verified, submit, close }: {
  action: DialogAction
  verified: boolean
  submit: (input: { email?: string; password?: string }) => Promise<string | undefined>
  close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const inFlight = useRef(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string>()
  const editsAddress = action === 'add' || action === 'change'
  const needsPassword = action === 'change' || action === 'remove'
  const label = action === 'remove' ? 'Remove email' : action === 'cancel' ? 'Cancel change' : 'Send verification email'

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])

  function closeDialog() {
    if (inFlight.current) return
    dialog.current?.close()
    close()
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current) return
    const form = event.currentTarget
    const data = new FormData(form)
    const input = {
      ...(editsAddress && { email: String(data.get('email')).trim() }),
      ...(needsPassword && { password: String(data.get('password')) }),
    }
    inFlight.current = true
    setSubmitting(true)
    setError(undefined)
    try {
      const failure = await submit(input)
      if (failure) {
        setError(failure)
        return
      }
      form.reset()
      dialog.current?.close()
      close()
    } finally {
      inFlight.current = false
      setSubmitting(false)
    }
  }

  return (
    <dialog className="email-dialog" ref={dialog} aria-labelledby="email-dialog-title" onCancel={(event) => {
      event.preventDefault()
      closeDialog()
    }}>
      <form method="dialog" className="auth-form" onSubmit={onSubmit}>
        <div>
          <h2 id="email-dialog-title">{titles[action]}</h2>
          {action === 'add' && <p>We’ll send a verification link to your email. Your account remains usable without email.</p>}
          {action === 'change' && <p>{verified
            ? 'Your current verified email stays active until you verify the replacement. Once the replacement is verified, outstanding password reset links will stop working.'
            : 'We’ll send a link to the new address and invalidate the earlier verification link.'}</p>}
          {action === 'cancel' && <p>The pending address and its verification link will be invalidated. Your current verified email will stay active.</p>}
          {action === 'remove' && <p>Confirm your current password to remove the email from your account.</p>}
        </div>
        {action === 'remove' && <div className="email-notice">
          <strong>What will change</strong>
          <p>Removing your email disables password recovery and invalidates outstanding password reset links. Pending email changes and verification links will be canceled. Email notifications require a verified address.</p>
          <p>You can still sign in with your username and access your applications, uploaded documents, in-app reminders and other SquareOne features.</p>
        </div>}
        {editsAddress && <label className="auth-field">
          {action === 'change' ? 'New email address' : 'Email address'}
          <input name="email" type="email" autoComplete="email" maxLength={254} placeholder="you@example.com" required autoFocus />
        </label>}
        {needsPassword && <label className="auth-field">
          Current password
          <input name="password" type="password" autoComplete="current-password" placeholder="Enter your current password" required autoFocus={!editsAddress} />
        </label>}
        {error && <p className="auth-message auth-message--error" role="alert">{error}</p>}
        <div className="email-actions email-dialog__actions">
          <button className="email-button" type="button" onClick={closeDialog} disabled={submitting}>Cancel</button>
          <button className={`email-button email-button--${action === 'remove' ? 'danger' : 'primary'}`} disabled={submitting} type="submit">
            {submitting ? 'Working…' : label}
          </button>
        </div>
      </form>
    </dialog>
  )
}
