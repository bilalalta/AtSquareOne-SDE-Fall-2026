import type { EmailSchedule } from '../api/accountTimezone'

export function timezoneCity(identifier: string) {
  return identifier.split('/').at(-1)?.replaceAll('_', ' ') ?? identifier
}

export function timezoneDescription(identifier: string) {
  try {
    const name = new Intl.DateTimeFormat(undefined, { timeZone: identifier, timeZoneName: 'longGeneric' })
      .formatToParts().find((part) => part.type === 'timeZoneName')?.value
    if (name) return name
  } catch {
    // The server can support zones newer than the browser database.
  }
  return timezoneCity(identifier)
}

const localFormat = new Intl.DateTimeFormat(undefined, {
  timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit',
})

export function formatSchedule(schedule: EmailSchedule) {
  // Format the wall time the server returned independently of the browser's tzdata.
  const wallTime = new Date(schedule.local_at.slice(0, 19) + 'Z')
  return `${localFormat.format(wallTime)} ${schedule.abbreviation ?? schedule.timezone}`
}

export function formatScheduleUtc(schedule: EmailSchedule) {
  return `${localFormat.format(new Date(schedule.scheduled_email_at))} UTC`
}

export function adjustmentMessage(schedule: EmailSchedule) {
  if (schedule.adjustment === 'gap') {
    return 'The clocks move forward at the time you entered. The schedule advances by the size of the clock change.'
  }
  if (schedule.adjustment === 'overlap') {
    return `This local time occurs twice. The schedule uses the first occurrence (UTC${schedule.local_at.slice(19).match(/[+-].*$/)?.[0] ?? '+00:00'}).`
  }
  return ''
}
