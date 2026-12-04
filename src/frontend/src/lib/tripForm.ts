import type { Trip, TripCreate } from '../services/trips'

export const TRIP_FORM_FIELDS = [
  'name',
  'destinations',
  'starts_on',
  'ends_on',
  'travelers',
  'budget_amount',
] as const

/** The trip form as typed; the backend validates it. */
export interface TripFormValues {
  name: string
  destinations: string[]
  starts_on: string
  ends_on: string
  travelers: string
  budget_amount: string
}

export const EMPTY_TRIP_FORM: TripFormValues = {
  name: '',
  destinations: [''],
  starts_on: '',
  ends_on: '',
  travelers: '',
  budget_amount: '',
}

export function tripFormValues(trip: Trip): TripFormValues {
  return {
    name: trip.name,
    destinations: trip.destinations,
    starts_on: trip.starts_on,
    ends_on: trip.ends_on,
    travelers: String(trip.travelers),
    budget_amount: trip.budget_amount,
  }
}

export function toTripCreate(values: TripFormValues): TripCreate {
  return { ...values, travelers: values.travelers === '' ? null : Number(values.travelers) }
}
