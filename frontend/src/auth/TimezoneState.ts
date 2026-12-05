import { createContext, useContext } from 'react'
import type { TimezoneState } from '../api/accountTimezone'

export const TimezoneContext = createContext<{
  timezone: TimezoneState | null
  error: string | null
  refresh: () => void
  apply: (state: TimezoneState) => void
} | null>(null)

export function useAccountTimezone() {
  return useContext(TimezoneContext)
}
