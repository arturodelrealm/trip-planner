import { Link, Navigate, Outlet } from 'react-router'

import { useAuth } from '../hooks/useAuth'
import { Paths } from '../routes'

export function ProtectedLayout() {
  const { user, signOut } = useAuth()
  if (user === null) return <Navigate to={Paths.login} replace />

  return (
    <>
      <header className="app-header">
        <Link to={Paths.trips} className="brand">
          <span aria-hidden="true">✈</span> Travel planner
        </Link>
        <span>
          Signed in as <strong>{user.display_name}</strong>{' '}
          <button type="button" onClick={() => void signOut()}>
            Sign out
          </button>
        </span>
      </header>
      <main>
        <Outlet />
      </main>
    </>
  )
}
