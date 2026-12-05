import { AxiosError } from 'axios'
import { getApiErrorMessage } from './auth'
import {
  authClient, getAccessHeaders, getCsrfHeaders, invalidateSession, waitForPendingRefresh,
} from './client'

export interface ResetCredential {
  request: string
  token: string
}

type LinkFailure = 'expired' | 'unavailable'

export async function requestPasswordReset(email: string) {
  const headers = await getCsrfHeaders()
  await authClient.post('/auth/password-reset/request/', { email }, { headers })
}

async function sendReset<T extends 'valid' | 'reset'>(
  action: 'validate' | 'confirm',
  payload: ResetCredential,
): Promise<T | LinkFailure> {
  const headers = { ...await getCsrfHeaders(), ...getAccessHeaders() }
  try {
    const { data } = await authClient.post<{ result: T }>(
      `/auth/password-reset/${action}/`, payload, { headers },
    )
    return data.result
  } catch (error) {
    if (error instanceof AxiosError) {
      const status = error.response?.status
      const result = error.response?.data?.result
      if (status === 410 && result === 'expired') return result
      if (status === 400 && result === 'unavailable') return result
    }
    throw error
  }
}

export function checkPasswordReset(credential: ResetCredential) {
  return sendReset<'valid'>('validate', credential)
}

export async function confirmPasswordReset(
  credential: ResetCredential, password: string, passwordConfirm: string,
) {
  await waitForPendingRefresh()
  const payload = { ...credential, password, password_confirm: passwordConfirm }
  const result = await sendReset<'reset'>('confirm', payload)
  if (result === 'reset') invalidateSession()
  return result
}

export function recoveryError(error: unknown, fields: readonly string[] = []) {
  const errors: Record<string, string> = {}
  if (error instanceof AxiosError && error.response?.status === 400) {
    for (const field of fields) {
      const value = error.response.data?.[field]
      if (Array.isArray(value) && value.every((message) => typeof message === 'string')) {
        errors[field] = value.join(' ')
      }
    }
  }
  if (Object.keys(errors).length) return errors
  const status = error instanceof AxiosError ? error.response?.status : undefined
  return {
    form: (status === undefined && error instanceof AxiosError) || status === 429
      ? getApiErrorMessage(error)
      : 'We couldn’t complete this step. Please try again.',
  }
}
