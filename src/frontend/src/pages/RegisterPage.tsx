import { useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'

import { useAuth } from '../hooks/useAuth'
import { Paths } from '../routes'

export function RegisterPage() {
  const { user, signUp } = useAuth()
  const navigate = useNavigate()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)

  if (user !== null) return <Navigate to={Paths.trips} replace />

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      await signUp(username, password)
      navigate(Paths.trips, { replace: true })
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not create the account.')
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="narrow">
      <p className="brand-mark" aria-hidden="true">
        ✈ Travel planner
      </p>
      <h1>Create account</h1>
      <form onSubmit={(event) => void handleSubmit(event)}>
        <label>
          Username
          <input
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            maxLength={64}
            required
          />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            minLength={8}
            required
          />
        </label>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button type="submit" disabled={pending}>
          {pending ? 'Creating account…' : 'Create account'}
        </button>
      </form>
      <p>
        Already have an account? <Link to={Paths.login}>Sign in</Link>
      </p>
    </main>
  )
}
