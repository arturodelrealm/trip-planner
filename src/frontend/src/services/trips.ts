import type { Currency, TripRole } from '../constants'
import { apiFetch } from './api'

export interface Trip {
  id: string
  name: string
  destinations: string[]
  starts_on: string
  ends_on: string
  travelers: number
  /** Decimal string with two decimals, e.g. "2500.00". */
  budget_amount: string
  currency: Currency
  version: number
  role: TripRole
  created_at: string
}

/** Values are sent as entered; the backend validates and reports field errors. */
export interface TripCreate {
  name: string
  destinations: string[]
  starts_on: string
  ends_on: string
  travelers: number | null
  budget_amount: string
}

export interface TripUpdate extends TripCreate {
  expected_version: number
}

export function listTrips(): Promise<Trip[]> {
  return apiFetch<Trip[]>('/trips')
}

export function getTrip(tripId: string): Promise<Trip> {
  return apiFetch<Trip>(`/trips/${encodeURIComponent(tripId)}`)
}

export function createTrip(trip: TripCreate): Promise<Trip> {
  return apiFetch<Trip>('/trips', { method: 'POST', body: JSON.stringify(trip) })
}

export function updateTrip(tripId: string, trip: TripUpdate): Promise<Trip> {
  return apiFetch<Trip>(`/trips/${encodeURIComponent(tripId)}`, {
    method: 'PUT',
    body: JSON.stringify(trip),
  })
}
