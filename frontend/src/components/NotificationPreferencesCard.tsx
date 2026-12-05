import { useCallback, useEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import {
  readNotificationPreferences,
  updateNotificationPreference,
  type NotificationPreferences,
} from '../api/notificationPreferences'
import switchOff from '../assets/notification-switch-off.svg'
import switchOn from '../assets/notification-switch-on.svg'
import './NotificationPreferencesCard.css'

const rows = [
  {
    field: 'resume_upload_confirmation_emails',
    label: 'Resume upload confirmation emails',
    description: 'Receive a confirmation after a successful resume upload.',
  },
  {
    field: 'application_reminder_emails',
    label: 'Application reminder emails',
    description: 'Receive email notifications for eligible scheduled application reminders.',
  },
] as const

type Field = keyof NotificationPreferences
type Feedback =
  | { kind: 'saving' | 'checking' | 'saved' }
  | { kind: 'rejected' | 'different' | 'uncertain'; target: boolean }

export function NotificationPreferencesCard({ needsVerifiedEmail }: { needsVerifiedEmail: boolean }) {
  const [preferences, setPreferences] = useState<NotificationPreferences>()
  const [loadFailed, setLoadFailed] = useState(false)
  const [feedback, setFeedback] = useState<Partial<Record<Field, Feedback>>>({})
  const controller = useRef<AbortController>(null)
  const inFlight = useRef(new Set<Field>())

  const load = useCallback(async (signal: AbortSignal) => {
    setLoadFailed(false)
    try {
      const state = await readNotificationPreferences(signal)
      if (!signal.aborted) setPreferences(state)
    } catch {
      if (!signal.aborted) setLoadFailed(true)
    }
  }, [])

  useEffect(() => {
    const request = new AbortController()
    controller.current = request
    void load(request.signal)
    return () => request.abort()
  }, [load])

  async function save(field: Field, target: boolean, checkOnly = false) {
    const signal = controller.current?.signal
    if (!signal || signal.aborted || inFlight.current.has(field)) return
    inFlight.current.add(field)
    const report = (state: Feedback) => {
      if (!signal.aborted) setFeedback((previous) => ({ ...previous, [field]: state }))
    }
    const confirm = (state: NotificationPreferences) => {
      if (signal.aborted) return
      // Full responses can arrive out of order when both preferences are in flight.
      setPreferences((previous) => previous && { ...previous, [field]: state[field] })
      report(state[field] === target ? { kind: 'saved' } : { kind: 'different', target })
    }

    report({ kind: checkOnly ? 'checking' : 'saving' })
    try {
      if (!checkOnly) {
        try {
          confirm(await updateNotificationPreference(field, target, signal))
          return
        } catch (error) {
          if (signal.aborted) return
          const status = isAxiosError(error) ? error.response?.status : undefined
          if (status && status >= 400 && status < 500 && status !== 408) {
            report({ kind: 'rejected', target })
            return
          }
          report({ kind: 'checking' })
        }
      }
      confirm(await readNotificationPreferences(signal))
    } catch {
      report({ kind: 'uncertain', target })
    } finally {
      inFlight.current.delete(field)
    }
  }

  return (
    <section className="profile-card notification-preferences" aria-labelledby="notification-heading">
      <h2 id="notification-heading">Notification preferences</h2>
      <p>Choose which optional emails SquareOne sends to you.</p>
      {needsVerifiedEmail && <div className="email-notice">
        <strong>Verify an email to receive notifications</strong>
        <p>You can still change your preferences. Emails will not be sent until you have a verified email address.</p>
      </div>}
      {loadFailed && <div className="notification-preferences__load-error">
        <p role="alert">Could not load notification preferences.</p>
        <button className="email-button" type="button" onClick={() => {
          if (controller.current) void load(controller.current.signal)
        }}>Reload preferences</button>
      </div>}
      {!preferences && !loadFailed && <p role="status">Loading notification preferences…</p>}
      {preferences && <div className="notification-preferences__rows">
        {rows.map(({ field, label, description }) => {
          const checked = preferences[field]
          const state = feedback[field]
          const busy = state?.kind === 'saving' || state?.kind === 'checking'
          const unavailable = busy || state?.kind === 'uncertain'
          return (
            <div className="notification-preferences__row" key={field}>
              <div className="notification-preferences__details">
                <strong id={`${field}-label`}>{label}</strong>
                <p id={`${field}-description`}>{description}</p>
                <div role="status" className="notification-preferences__feedback">
                  {state?.kind === 'saving' && <p>Saving…</p>}
                  {state?.kind === 'checking' && <p>Checking saved preference…</p>}
                  {state?.kind === 'saved' && <p className="notification-preferences__saved">Preference saved.</p>}
                </div>
                {(state?.kind === 'rejected' || state?.kind === 'different') && <>
                  <p role="alert">{state.kind === 'rejected' ? 'Could not save this preference.' : 'The latest saved setting differs from your request.'}</p>
                  <button className="email-button" type="button" onClick={() => void save(field, state.target)}>Try saving again</button>
                </>}
                {state?.kind === 'uncertain' && <>
                  <p role="alert">Could not confirm whether this preference was saved. The switch shows its last confirmed setting.</p>
                  <button className="email-button" type="button" onClick={() => void save(field, state.target, true)}>Check saved setting</button>
                </>}
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={checked}
                aria-disabled={unavailable}
                aria-labelledby={`${field}-label`}
                aria-describedby={`${field}-description`}
                className="notification-preferences__switch"
                onClick={() => { if (!unavailable) void save(field, !checked) }}
              >
                <img src={checked ? switchOn : switchOff} alt="" width={44} height={26} />
                <span aria-hidden="true">{checked ? 'On' : 'Off'}</span>
              </button>
            </div>
          )
        })}
      </div>}
      <div className="notification-preferences__guidance">
        <p>Security emails, including verification and password reset, are not affected by these settings. In-app reminders remain available even when reminder emails are off.</p>
        <p>In the email sandbox, delivery is limited to authorized demonstration addresses. Scheduled reminder emails also require the reminder delivery service to be running.</p>
        <p>Changes are saved automatically.</p>
      </div>
    </section>
  )
}
