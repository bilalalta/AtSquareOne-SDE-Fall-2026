import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { previewReminderSchedule, timezoneError, type EmailSchedule } from '../api/accountTimezone'
import { useAccountTimezone } from '../auth/TimezoneState'
import { adjustmentMessage, formatSchedule, formatScheduleUtc } from '../utils/reminderSchedule'
import './ReminderSchedule.css'

type Preview = Awaited<ReturnType<typeof previewReminderSchedule>>

export function ReminderSchedule({ dueDate, dueTime, retained }: {
  dueDate: string
  dueTime: string
  retained?: { schedule: EmailSchedule | null }
}) {
  const account = useAccountTimezone()
  const state = account?.timezone
  const waitingForTimezone = Boolean(account && !state && !account.error)
  const canPreview = Boolean(account && dueDate && !waitingForTimezone && !retained)
  const [retry, setRetry] = useState(0)
  const requestKey = JSON.stringify([dueDate, dueTime, state?.revision, retry])
  const [result, setResult] = useState<{ key: string; schedule?: Preview; error?: string }>()

  useEffect(() => {
    if (!canPreview) return
    const controller = new AbortController()
    const { signal } = controller
    void previewReminderSchedule(dueDate, dueTime || null, signal).then((schedule) => {
      if (!signal.aborted) setResult({ key: requestKey, schedule })
    }).catch((error) => {
      if (!signal.aborted) setResult({
        key: requestKey,
        error: timezoneError(error, 'The email schedule preview could not be loaded.'),
      })
    })
    return () => controller.abort()
  }, [canPreview, dueDate, dueTime, requestKey])

  const current = result?.key === requestKey ? result : undefined
  const schedule = retained ? retained.schedule : current?.schedule
  const previewTimezone = retained ? state : current?.schedule?.timezone_state ?? state
  const identifier = schedule?.timezone ?? state?.timezone
  const adjustment = schedule && adjustmentMessage(schedule)

  return <div className="reminder-schedule" aria-label="Reminder email scheduling">
    <p>{dueTime
      ? 'The time you enter is interpreted using your saved timezone.'
      : 'Leave the time blank to use the default email delivery time of 9:00 AM.'}</p>
    {account && <>
      <p>Scheduling timezone {identifier && <strong>{identifier}</strong>}
        {waitingForTimezone && !identifier && <span> is loading…</span>}
        {!identifier && !waitingForTimezone && <span> is unavailable</span>}
      </p>
      {previewTimezone?.source === 'fallback' && <p>UTC is used as a fallback until you choose a saved timezone.</p>}
      {current?.schedule && !retained && !previewTimezone?.initialized && <p>This preview uses UTC while timezone setup is pending. The schedule is confirmed when you save.</p>}
      <Link to="/profile#timezone">Manage your timezone in Profile</Link>
      {retained && <p>{retained.schedule
        ? 'This edit keeps the existing email schedule.'
        : 'This reminder has no email schedule. Change the date or time, or choose to reschedule.'}</p>}
      {canPreview && !current && <p role="status">Calculating email schedule…</p>}
      {canPreview && current?.error && <p role="alert">{current.error}{' '}
        <button type="button" className="email-button" onClick={() => setRetry((value) => value + 1)}>Retry preview</button>
      </p>}
      {schedule && <div className="reminder-schedule-preview" aria-live="polite">
        <strong>Email schedule preview</strong>
        <p>{formatSchedule(schedule)} <small>({formatScheduleUtc(schedule)})</small></p>
        {adjustment && <p>{adjustment}</p>}
      </div>}
      <p>Email delivery depends on your email and reminder settings and requires the reminder delivery service to be running. In the email sandbox, only authorized demonstration addresses can receive emails.</p>
    </>}
  </div>
}
