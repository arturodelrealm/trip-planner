import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'

import { SESSION_STORAGE_KEY } from '../constants'
import { AuthContext, type AuthState } from '../hooks/useAuth'
import { Paths } from '../routes'
import { setAuthToken, setUnauthorizedHandler } from '../services/api'
import { login, logout, register, type LoginResponse, type User } from '../services/auth'

interface StoredSession {
  token: string
  user: User
}

function readSession(): StoredSession | null {
  const raw = sessionStorage.getItem(SESSION_STORAGE_KEY)
  if (raw === null) return null
  try {
    return JSON.parse(raw) as StoredSession
  } catch {
    return null
  }
}

/** Keeps the session token in memory and sessionStorage; a 401 returns to the sign-in page. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [session, setSession] = useState<StoredSession | null>(() => {
    const stored = readSession()
    setAuthToken(stored?.token ?? null)
    return stored
  })

  const clear = useCallback(() => {
    sessionStorage.removeItem(SESSION_STORAGE_KEY)
    setAuthToken(null)
    setSession(null)
    queryClient.clear()
  }, [queryClient])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clear()
      navigate(Paths.login, { replace: true })
    })
  }, [clear, navigate])

  const value = useMemo<AuthState>(() => {
    function start(result: LoginResponse) {
      const next = { token: result.access_token, user: result.user }
      sessionStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(next))
      setAuthToken(next.token)
      setSession(next)
    }
    return {
      user: session?.user ?? null,
      signIn: async (username, password) => start(await login(username, password)),
      signUp: async (username, password) => start(await register(username, password)),
      signOut: async () => {
        try {
          await logout()
        } finally {
          clear()
          navigate(Paths.login, { replace: true })
        }
      },
    }
  }, [session, clear, navigate])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
