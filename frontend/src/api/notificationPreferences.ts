import apiClient from './client'

const path = '/auth/notification-preferences/'
const timeout = 10000

export interface NotificationPreferences {
  resume_upload_confirmation_emails: boolean
  application_reminder_emails: boolean
}

export async function readNotificationPreferences(signal: AbortSignal) {
  const { data } = await apiClient.get<NotificationPreferences>(path, { signal, timeout })
  return data
}

export async function updateNotificationPreference(
  field: keyof NotificationPreferences, value: boolean, signal: AbortSignal,
) {
  const { data } = await apiClient.patch<NotificationPreferences>(path, { [field]: value }, { signal, timeout })
  return data
}
