import { isAxiosError } from 'axios'
import { useEffect, useRef, useState } from 'react'
import {
  changeTimezone, detectBrowserTimezone, previewTimezoneChange, readTimezones, timezoneError,
  type SchedulePolicy, type TimezoneChangePreview, type TimezoneConflict, type TimezoneTarget,
} from '../api/accountTimezone'
import { useAccountTimezone } from '../auth/TimezoneState'
import { adjustmentMessage, formatSchedule, formatScheduleUtc, timezoneCity, timezoneDescription } from '../utils/reminderSchedule'
import './TimezoneCard.css'

const sourceLabels = {
  browser: 'Browser detected',
  manual: 'Manually selected',
  browser_restored: 'Browser timezone restored',
  fallback: 'UTC fallback',
}

type DialogState =
  | { kind: 'select' }
  | { kind: 'confirm'; target: TimezoneTarget; preview: TimezoneChangePreview }

export function TimezoneCard() {
  const account = useAccountTimezone()
  const [dialog, setDialog] = useState<DialogState>()
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ text: string; error?: boolean }>()
  const inFlight = useRef(false)
  const opener = useRef<HTMLButtonElement>(null)
  const modal = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const isOpen = Boolean(dialog)

  useEffect(() => {
    if (isOpen && modal.current && !modal.current.open) modal.current.showModal()
  }, [isOpen])

  useEffect(() => {
    if (dialog?.kind === 'confirm') heading.current?.focus()
  }, [dialog])

  if (!account) return null
  const { timezone: state, apply, refresh, error } = account

  function close() {
    modal.current?.close()
    setDialog(undefined)
    requestAnimationFrame(() => opener.current?.focus())
  }

  function cancel() {
    if (inFlight.current) return
    setMessage(undefined)
    close()
  }

  async function save(target: TimezoneTarget, preview: TimezoneChangePreview, policy?: SchedulePolicy) {
    try {
      const saved = await changeTimezone(target, preview.current.revision, policy)
      apply(saved)
      close()
      const { gap, overlap } = saved.adjustments
      const adjustments = [
        gap > 0 ? `${gap} shifted forward through clock changes.` : '',
        overlap > 0 ? `${overlap} used the first occurrence of a repeated local time.` : '',
      ].filter(Boolean).join(' ')
      setMessage({ text: [`Saved timezone is ${saved.timezone}.`, adjustments].filter(Boolean).join(' ') })
    } catch (failure) {
      const conflict = isAxiosError<TimezoneConflict>(failure) && failure.response?.status === 409
        ? failure.response.data : undefined
      if (conflict?.code === 'policy_required' && conflict.preview) {
        setDialog({ kind: 'confirm', target, preview: conflict.preview })
        return
      }
      if (conflict?.code === 'stale_timezone' && conflict.current) {
        apply(conflict.current)
        close()
      }
      setMessage({ text: timezoneError(failure, 'The timezone could not be changed. Try again.'), error: true })
    }
  }

  async function run(operation: () => Promise<void>) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setMessage(undefined)
    try {
      await operation()
    } finally {
      setBusy(false)
      inFlight.current = false
    }
  }

  function review(target: TimezoneTarget) {
    void run(async () => {
      try {
        const preview = await previewTimezoneChange(target)
        apply(preview.current)
        if (preview.affected_count > 0) {
          setDialog({ kind: 'confirm', target, preview })
        } else {
          await save(target, preview)
        }
      } catch (failure) {
        setMessage({ text: timezoneError(failure, 'The timezone could not be checked. Try again.'), error: true })
      }
    })
  }

  return <section className="profile-card timezone-card" id="timezone" aria-labelledby="timezone-heading">
    <h2 id="timezone-heading" tabIndex={-1}>Timezone</h2>
    <p>Choose the timezone used to calculate your application reminder email schedules.</p>
    {error && <p role="alert">{error} <button className="email-button" type="button" onClick={refresh}>Try again</button></p>}
    {!state && !error && <p role="status">Loading timezone settings…</p>}
    {state && <div className="profile-email-row">
      <small>Current timezone</small>
      <strong>{state.timezone}</strong>
      <span className={`email-badge${state.source === 'fallback' ? ' email-badge--warning' : ''}`}>
        {state.source ? sourceLabels[state.source] : 'Timezone setup pending'}
      </span>
      <p>{timezoneDescription(state.timezone)} · Daylight saving changes are handled automatically.</p>
      {state.source === 'fallback' && <p>UTC is used until you choose a timezone or restore a supported browser timezone.</p>}
    </div>}
    <div className="email-actions timezone-card__actions">
      <button className="email-button email-button--primary" type="button" disabled={busy}
        onClick={(event) => {
          opener.current = event.currentTarget
          setMessage(undefined)
          setDialog({ kind: 'select' })
        }}>Change timezone</button>
      <button className="email-button" type="button" disabled={busy} onClick={(event) => {
        opener.current = event.currentTarget
        const detected = detectBrowserTimezone()
        if (detected) review({ timezone: detected, source: 'browser_restored' })
        else setMessage({ text: 'Your browser timezone could not be detected. You can choose a timezone manually.', error: true })
      }}>Use browser timezone</button>
    </div>
    <p>Your saved timezone stays the same when you travel or sign in on another device, unless you choose to change it.</p>
    {!dialog && message && <p role={message.error ? 'alert' : 'status'} className={message.error ? 'auth-message auth-message--error' : undefined}>{message.text}</p>}
    {dialog && <dialog className="email-dialog timezone-dialog" aria-labelledby="timezone-dialog-heading" ref={modal}
      onCancel={(event) => { event.preventDefault(); cancel() }}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          cancel()
        }
      }}>
      {dialog.kind === 'select'
        ? <TimezoneSelector current={state?.timezone} busy={busy} error={message?.text}
            onCancel={cancel}
            onSelect={(timezone) => review({ timezone, source: 'manual' })} />
        : <TimezoneConfirmation {...dialog} busy={busy} error={message?.text} heading={heading}
            onCancel={cancel}
            onConfirm={(policy) => void run(() => save(dialog.target, dialog.preview, policy))} />}
    </dialog>}
  </section>
}

function TimezoneSelector({ current, busy, error, onCancel, onSelect }: {
  current?: string
  busy: boolean
  error?: string
  onCancel: () => void
  onSelect: (timezone: string) => void
}) {
  const [zones, setZones] = useState<string[]>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState('')
  const search = useRef<HTMLInputElement>(null)

  useEffect(() => {
    search.current?.focus()
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void readTimezones(controller.signal).then((data) => {
      if (!controller.signal.aborted) setZones(data)
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    })
    return () => controller.abort()
  }, [attempt])

  const terms = query.toLowerCase().replaceAll('_', ' ').trim().split(/\s+/)
  const matches = zones?.filter((zone) => terms.every((term) => zone.toLowerCase().replaceAll('_', ' ').includes(term)))
  if (matches && current) {
    const index = matches.indexOf(current)
    if (index > 0) matches.unshift(...matches.splice(index, 1))
  }

  return <form className="timezone-dialog__body" onSubmit={(event) => {
    event.preventDefault()
    if (selected && !busy) onSelect(selected)
  }}>
    <header>
      <h2 id="timezone-dialog-heading">Change timezone</h2>
      <p>Search for a city or IANA timezone identifier.</p>
    </header>
    <label className="auth-field">Search timezones
      <input ref={search} autoFocus value={query} type="search" placeholder="Search by city or timezone"
        onChange={(event) => {
          setQuery(event.target.value)
          setSelected('')
        }} />
    </label>
    {failed && <p role="alert">Timezones could not be loaded. <button className="email-button" type="button"
      onClick={() => { setFailed(false); setAttempt((value) => value + 1) }}>Try again</button></p>}
    {!failed && !zones && <p role="status">Loading timezones…</p>}
    {matches && <>
      <p role="status">{matches.length
        ? `${matches.length} matching ${matches.length === 1 ? 'timezone' : 'timezones'}`
        : 'No matching timezones.'}</p>
      {matches.length > 0 && <fieldset aria-label="Matching timezones" className="timezone-options timezone-options--scroll">
        {matches.map((zone) => <label className="timezone-choice timezone-choice--zone" key={zone}>
          <input type="radio" name="timezone" checked={selected === zone} onChange={() => setSelected(zone)} />
          <span><strong>{zone}</strong><small>{timezoneCity(zone)}</small></span>
          <span className="timezone-choice__status">{[current === zone ? 'Current timezone' : '', selected === zone ? 'Selected' : '']
            .filter(Boolean).join(' · ') || 'Select'}</span>
        </label>)}
      </fieldset>}
    </>}
    {error && <p className="auth-message auth-message--error" role="alert">{error}</p>}
    <div className="email-actions email-dialog__actions">
      <button className="email-button" type="button" onClick={onCancel} disabled={busy}>Cancel</button>
      <button className="email-button email-button--primary" type="submit" disabled={!selected || busy}>{busy ? 'Checking…' : 'Continue'}</button>
    </div>
  </form>
}

function TimezoneConfirmation({ preview, busy, error, heading, onCancel, onConfirm }: {
  preview: TimezoneChangePreview
  busy: boolean
  error?: string
  heading: React.RefObject<HTMLHeadingElement | null>
  onCancel: () => void
  onConfirm: (policy: SchedulePolicy) => void
}) {
  const [policy, setPolicy] = useState<SchedulePolicy>('preserve_absolute')
  const options = [
    { id: 'preserve_absolute', title: 'Keep scheduled times',
      details: 'Keep each UTC instant. The displayed local delivery time may change.' },
    { id: 'preserve_local', title: 'Keep local dates and times',
      details: 'Recalculate from the originally entered date and time. Date-only reminders use 9:00 AM in the new timezone.' },
  ] as const

  return <form className="timezone-dialog__body" onSubmit={(event) => { event.preventDefault(); onConfirm(policy) }}>
    <header>
      <h2 id="timezone-dialog-heading" ref={heading} tabIndex={-1}>Change your timezone?</h2>
      <p>Choose what happens to {preview.affected_count} future {preview.affected_count === 1 ? 'reminder' : 'reminders'}.</p>
    </header>
    <dl className="timezone-comparison">
      <div><dt>Current timezone</dt><dd>{preview.current.timezone}</dd></div>
      <div><dt>New timezone</dt><dd>{preview.timezone}</dd></div>
    </dl>
    {preview.example && <p>Example reminder currently scheduled for {formatSchedule(preview.example.current)} ({formatScheduleUtc(preview.example.current)}).</p>}
    <fieldset aria-label="Reminder scheduling policy" className="timezone-options">
      {options.map(({ id, title, details }) => {
        const example = preview.example?.[id]
        return <label className="timezone-choice timezone-choice--policy" key={id}>
          <input type="radio" name="schedule-policy" checked={policy === id} onChange={() => setPolicy(id)} disabled={busy} />
          <span>
            <strong>{title}{id === 'preserve_absolute' && <small> (default)</small>}</strong>
            <span>{details}</span>
            {example && <small>{formatSchedule(example)} · {formatScheduleUtc(example)}</small>}
            {example?.adjustment && <small>{adjustmentMessage(example)}</small>}
          </span>
        </label>
      })}
    </fieldset>
    {error && <p className="auth-message auth-message--error" role="alert">{error}</p>}
    <div className="email-actions email-dialog__actions">
      <button className="email-button" type="button" onClick={onCancel} disabled={busy}>Cancel</button>
      <button className="email-button email-button--primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Change timezone'}</button>
    </div>
  </form>
}
