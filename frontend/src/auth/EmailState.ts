import { createContext, useContext } from 'react'
import type { EmailState } from '../api/accountEmail'

export const AccountEmailContext = createContext<{
  email: EmailState | null
  error: string | null
  refresh: () => Promise<void>
  apply: (state: EmailState) => void
} | null>(null)

export function useAccountEmail() {
  const value = useContext(AccountEmailContext)
  if (!value) throw new Error('Account email context is missing.')
  return value
}
