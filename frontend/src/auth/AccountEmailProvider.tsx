import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { emailErrorMessage, readEmailState, type EmailState } from '../api/accountEmail'
import { useAuth } from './AuthState'
import { AccountEmailContext } from './EmailState'

export function AccountEmailProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const userId = user?.id
  const currentUser = useRef(userId)
  const requestId = useRef(0)
  const [snapshot, setSnapshot] = useState<{ userId: number; email: EmailState }>()
  const [failure, setFailure] = useState<{ userId: number; message: string }>()

  useLayoutEffect(() => {
    currentUser.current = userId
    requestId.current += 1
  }, [userId])

  const refresh = useCallback(async () => {
    if (userId === undefined || currentUser.current !== userId) return
    const id = ++requestId.current
    try {
      const state = await readEmailState()
      if (requestId.current === id) {
        setSnapshot({ userId, email: state })
        setFailure(undefined)
      }
    } catch (error) {
      if (requestId.current === id) setFailure({ userId, message: emailErrorMessage(error) })
    }
  }, [userId])

  const apply = useCallback((email: EmailState) => {
    if (userId === undefined || currentUser.current !== userId) return
    requestId.current += 1
    setSnapshot({ userId, email })
    setFailure(undefined)
  }, [userId])

  useEffect(() => {
    if (userId === undefined) return
    const onFocus = () => void refresh()
    onFocus()
    window.addEventListener('focus', onFocus)
    return () => {
      requestId.current += 1
      window.removeEventListener('focus', onFocus)
    }
  }, [userId, refresh])

  const email = userId !== undefined && snapshot?.userId === userId ? snapshot.email : null
  const error = userId !== undefined && failure?.userId === userId ? failure.message : null
  return (
    <AccountEmailContext.Provider value={{ email, error, refresh, apply }}>
      {children}
    </AccountEmailContext.Provider>
  )
}
