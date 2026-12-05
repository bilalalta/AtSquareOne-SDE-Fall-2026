import { isAxiosError } from 'axios'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { detectBrowserTimezone, initializeTimezone, readTimezone, type TimezoneState } from '../api/accountTimezone'
import { useAuth } from './AuthState'
import { TimezoneContext } from './TimezoneState'

export function AccountTimezoneProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const userId = user?.id
  const activeUser = useRef(userId)
  const request = useRef<AbortController | null>(null)
  const [snapshot, setSnapshot] = useState<{ userId: number; state: TimezoneState }>()
  const [failure, setFailure] = useState<{ userId: number; message: string }>()

  useLayoutEffect(() => {
    activeUser.current = userId
    return () => {
      activeUser.current = undefined
      request.current?.abort()
      request.current = null
    }
  }, [userId])

  const apply = useCallback((state: TimezoneState) => {
    if (userId === undefined || activeUser.current !== userId) return
    setSnapshot((saved) => saved?.userId === userId && saved.state.revision > state.revision
      ? saved : { userId, state })
    setFailure(undefined)
  }, [userId])

  const refresh = useCallback(async () => {
    if (userId === undefined || activeUser.current !== userId || request.current) return
    const controller = new AbortController()
    const { signal } = controller
    request.current = controller
    try {
      let state = await readTimezone(signal)
      if (!state.initialized && !signal.aborted) {
        const detected = detectBrowserTimezone()
        try {
          state = await initializeTimezone(detected, signal)
        } catch (error) {
          if (!detected || !isAxiosError(error) || error.response?.status !== 400 || signal.aborted) throw error
          state = await initializeTimezone(null, signal)
        }
      }
      if (!signal.aborted) apply(state)
    } catch {
      if (!signal.aborted) setFailure({ userId, message: 'Your saved timezone could not be loaded.' })
    } finally {
      if (request.current === controller) request.current = null
    }
  }, [apply, userId])

  useEffect(() => {
    if (userId === undefined) return
    const onFocus = () => void refresh()
    onFocus()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [refresh, userId])

  const timezone = snapshot?.userId === userId ? snapshot?.state ?? null : null
  const error = failure?.userId === userId ? failure?.message ?? null : null
  return <TimezoneContext.Provider value={{ timezone, error, refresh, apply }}>{children}</TimezoneContext.Provider>
}
