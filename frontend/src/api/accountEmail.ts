import { AxiosError } from 'axios'
import apiClient, { authClient } from './client'

const path = '/auth/email/'

export interface EmailState {
  verified_email: string | null
  pending_email: string | null
}

export type EmailAction = 'add' | 'change' | 'remove' | 'cancel' | 'resend'

export async function readEmailState() {
  const { data } = await apiClient.get<EmailState>(path)
  return data
}

export async function updateEmail(action: EmailAction, input?: { email?: string; password?: string }) {
  const { data } = await apiClient.post<EmailState & { delivery?: 'accepted' | 'unavailable' | 'uncertain'; canceled?: boolean }>(
    `${path}${action}/`, input,
  )
  return data
}

export async function verifyEmail(token: string, authenticated: boolean) {
  try {
    const client = authenticated ? apiClient : authClient
    await client.post(`${path}verify/`, { token }, { withCredentials: authenticated })
    return 'verified'
  } catch (error) {
    if (error instanceof AxiosError) {
      if (error.response?.status === 410) return 'expired'
      if (error.response?.status === 400) return 'unavailable'
    }
    throw error
  }
}

export function emailErrorMessage(error: unknown) {
  if (!(error instanceof AxiosError) || !error.response) {
    return 'Unable to reach SquareOne. Try again.'
  }
  if (error.response.status === 429) {
    const wait = Number(error.response.headers['retry-after'])
    return Number.isFinite(wait) && wait > 0
      ? `Too many attempts. Try again in about ${Math.ceil(wait / 60)} minute(s).`
      : 'Too many attempts. Please wait before trying again.'
  }
  if ([400, 409].includes(error.response.status)) {
    const { detail, email, password } = error.response.data ?? {}
    const message = detail ?? email?.[0] ?? password?.[0]
    if (typeof message === 'string') return message
  }
  return 'SquareOne could not complete the request. Try again.'
}
