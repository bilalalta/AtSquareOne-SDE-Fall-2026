import { useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { getRegistrationErrors } from '../api/auth'
import { useAuth } from '../auth/AuthState'
import './Auth.css'

interface RegistrationErrors {
  username?: string
  email?: string
  password?: string
  passwordConfirm?: string
  form?: string
}

function Register() {
  const { register } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const from = (location.state as { from?: string } | null)?.from
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirm, setPasswordConfirm] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [showConfirmation, setShowConfirmation] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [errors, setErrors] = useState<RegistrationErrors>({})

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return

    if (password !== passwordConfirm) {
      setErrors({ passwordConfirm: 'Passwords do not match.' })
      return
    }

    setSubmitting(true)
    setErrors({})
    try {
      await register({
        username,
        password,
        password_confirm: passwordConfirm,
        ...(email.trim() && { email: email.trim() }),
      })
      navigate('/login', {
        replace: true,
        state: {
          from,
          registrationSuccess: email.trim()
            ? 'Account created. If a verification link arrives, follow it to verify your email. You can request another link in Profile.'
            : 'Account created. Sign in to continue.',
        },
      })
    } catch (requestError) {
      setErrors(getRegistrationErrors(requestError))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section className="auth-page auth-registration" aria-labelledby="register-heading">
      <div className="auth-card auth-card--registration">
        <div className="auth-card__heading">
          <h1 id="register-heading">Create your account</h1>
          <p>Use a username and a secure password to join SquareOne.</p>
        </div>

        {errors.form && (
          <div className="auth-message auth-message--error" role="alert">
            {errors.form}
          </div>
        )}

        <form className="auth-form" onSubmit={handleSubmit}>
          <label className="auth-field">
            <span id="register-username-label">Username</span>
            <input
              aria-labelledby="register-username-label"
              aria-describedby={errors.username ? 'username-error' : undefined}
              aria-invalid={Boolean(errors.username)}
              autoComplete="username"
              autoFocus
              name="username"
              required
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
            {errors.username && <small id="username-error">{errors.username}</small>}
          </label>

          <label className="auth-field">
            <span id="register-email-label">Email address (optional)</span>
            <input
              aria-labelledby="register-email-label"
              aria-describedby={errors.email ? 'register-email-error' : 'register-email-help'}
              aria-invalid={Boolean(errors.email)}
              autoComplete="email"
              maxLength={254}
              name="email"
              placeholder="you@example.com"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
            {errors.email
              ? <small id="register-email-error">{errors.email}</small>
              : <small className="auth-field__hint" id="register-email-help">
                You can add an email later in Profile. During the email sandbox, verification emails go only to the authorized demonstration address.
              </small>}
          </label>

          <label className="auth-field">
            <span id="register-password-label">Password</span>
            <span className="auth-password">
              <input
                aria-labelledby="register-password-label"
                aria-describedby={errors.password ? 'password-error' : 'password-help'}
                aria-invalid={Boolean(errors.password)}
                autoComplete="new-password"
                name="password"
                required
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
              <button
                className="auth-password__toggle"
                type="button"
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                aria-pressed={showPassword}
                onClick={() => setShowPassword((visible) => !visible)}
              >
                {showPassword ? 'Hide' : 'Show'}
              </button>
            </span>
            {errors.password ? (
              <small id="password-error">{errors.password}</small>
            ) : (
              <small className="auth-field__hint" id="password-help">
                Use a strong password that is not similar to your username.
              </small>
            )}
          </label>

          <label className="auth-field">
            <span id="register-confirmation-label">Confirm password</span>
            <span className="auth-password">
              <input
                aria-labelledby="register-confirmation-label"
                aria-describedby={errors.passwordConfirm ? 'confirmation-error' : undefined}
                aria-invalid={Boolean(errors.passwordConfirm)}
                autoComplete="new-password"
                name="password_confirm"
                required
                type={showConfirmation ? 'text' : 'password'}
                value={passwordConfirm}
                onChange={(event) => setPasswordConfirm(event.target.value)}
              />
              <button
                className="auth-password__toggle"
                type="button"
                aria-label={showConfirmation ? 'Hide password confirmation' : 'Show password confirmation'}
                aria-pressed={showConfirmation}
                onClick={() => setShowConfirmation((visible) => !visible)}
              >
                {showConfirmation ? 'Hide' : 'Show'}
              </button>
            </span>
            {errors.passwordConfirm && (
              <small id="confirmation-error">{errors.passwordConfirm}</small>
            )}
          </label>

          <button className="auth-submit" disabled={submitting} type="submit">
            {submitting ? 'Creating account…' : 'Create account'}
          </button>
        </form>

        <p className="auth-card__alternate">
          Already have an account?{' '}
          <Link to="/login" state={{ from }}>Sign in</Link>
        </p>
      </div>
    </section>
  )
}

export default Register
