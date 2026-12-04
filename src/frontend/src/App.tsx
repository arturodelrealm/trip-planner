import { Navigate, Route, Routes } from 'react-router'

import { ProtectedLayout } from './components/ProtectedLayout'
import { LoginPage } from './pages/LoginPage'
import { NewTripPage } from './pages/NewTripPage'
import { RegisterPage } from './pages/RegisterPage'
import { TripPage } from './pages/TripPage'
import { TripsPage } from './pages/TripsPage'
import { Paths } from './routes'

export function AppRoutes() {
  return (
    <Routes>
      <Route path={Paths.login} element={<LoginPage />} />
      <Route path={Paths.register} element={<RegisterPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path={Paths.trips} element={<TripsPage />} />
        <Route path={Paths.newTrip} element={<NewTripPage />} />
        <Route path={Paths.trip(':tripId')} element={<TripPage />} />
      </Route>
      <Route path="*" element={<Navigate to={Paths.trips} replace />} />
    </Routes>
  )
}
