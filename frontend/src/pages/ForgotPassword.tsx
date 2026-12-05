import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { recoveryError, requestPasswordReset } from '../api/passwordRecovery'
import './Auth.css'
import './PasswordRecovery.css'

export default function ForgotPassword() {
  const [received, setReceived] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const heading = useRef<HTMLHeadingElement>(null)

  function showConfirmation(value: boolean) {
    setReceived(value)
    heading.current?.focus()
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    const email = String(new FormData(event.currentTarget).get('email')).trim()
    setSubmitting(true)
    setErrors({})
    try {
      await requestPasswordReset(email)
      showConfirmation(true)
    } catch (error) {
      setErrors(recoveryError(error, ['email']))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section className="auth-page recovery-page" aria-labelledby="recovery-heading">
      <div className="auth-card recovery-card">
        {received && <span className="email-badge">Request received</span>}
        <h1 ref={heading} id="recovery-heading" tabIndex={-1}>
          {received ? 'Check your inbox' : 'Forgot your password?'}
        </h1>
        {received ? (
          <>
            <p>If the address belongs to an eligible SquareOne account with a verified email, you may receive a password reset link.</p>
            <p>If an email arrives, use the latest link within one hour. Check your spam folder if needed.</p>
            <Link className="email-button email-button--primary" to="/login">Back to sign in</Link>
            <button className="recovery-link" type="button" onClick={() => showConfirmation(false)}>Request another link</button>
          </>
        ) : (
          <>
            <p>Enter the verified email address associated with your SquareOne account.</p>
            <form className="auth-form recovery-form" onSubmit={handleSubmit}>
              {errors.form && <p className="auth-message auth-message--error" role="alert">{errors.form}</p>}
              <label className="auth-field">
                <span>Email address</span>
                <input
                  type="email" name="email" autoComplete="email" required maxLength={254}
                  placeholder="you@example.com" aria-invalid={Boolean(errors.email)}
                  aria-describedby={errors.email ? 'reset-email-error' : undefined}
                />
                {errors.email && <small id="reset-email-error" role="alert">{errors.email}</small>}
              </label>
              <button className="auth-submit" disabled={submitting} type="submit">
                {submitting ? 'Sending…' : 'Send reset link'}
              </button>
            </form>
            <p>Password recovery requires a verified email. If you haven’t added and verified an email address, self-service password recovery is unavailable.</p>
            <p>During the email sandbox, only the authorized demonstration address can receive reset emails.</p>
            <Link className="recovery-link" to="/login">Back to sign in</Link>
          </>
        )}
      </div>
    </section>
  )
}
