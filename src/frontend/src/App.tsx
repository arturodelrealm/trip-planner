import { Navigate, Route, Routes } from 'react-router'

import { ProtectedLayout } from './components/ProtectedLayout'
import { LoginPage } from './pages/LoginPage'
import { Paths } from './routes'

export function AppRoutes() {
  return (
    <Routes>
      <Route path={Paths.login} element={<LoginPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path={Paths.trips} element={<h1>Your trips</h1>} />
      </Route>
      <Route path="*" element={<Navigate to={Paths.trips} replace />} />
    </Routes>
  )
}
