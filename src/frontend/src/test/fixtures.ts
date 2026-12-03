import { Currency, TripRole } from '../constants'
import type { Trip } from '../services/trips'

/** A trip as the backend returns it; override fields per test. */
export function tripFixture(overrides: Partial<Trip> = {}): Trip {
  return {
    id: '7d6c8a52-5b1e-4f8e-9a51-2f7f3f1a0b11',
    name: 'Lisbon team offsite',
    destinations: ['Lisbon', 'Porto'],
    starts_on: '2030-06-10',
    ends_on: '2030-06-13',
    travelers: 3,
    budget_amount: '3000.00',
    currency: Currency.Usd,
    version: 1,
    role: TripRole.Organizer,
    created_at: '2030-06-01T12:00:00Z',
    ...overrides,
  }
}
