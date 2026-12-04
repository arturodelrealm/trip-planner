import { Currency, TripRole } from '../constants'
import type { Budget, Itinerary } from '../services/itinerary'
import type { TripMembers } from '../services/members'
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

/** Members of the trip as the backend returns them: organizer, editor, viewer. */
export function membersFixture(overrides: Partial<TripMembers> = {}): TripMembers {
  return {
    trip_version: 1,
    members: [
      {
        user_id: 'u-org',
        username: 'organizer',
        display_name: 'Olivia Organizer',
        role: TripRole.Organizer,
      },
      {
        user_id: 'u-edit',
        username: 'editor',
        display_name: 'Eddie Editor',
        role: TripRole.Editor,
      },
      { user_id: 'u-view', username: 'viewer', display_name: 'Vera Viewer', role: TripRole.Viewer },
    ],
    ...overrides,
  }
}

/** An itinerary as the backend returns it; empty unless overridden. */
export function itineraryFixture(overrides: Partial<Itinerary> = {}): Itinerary {
  return {
    trip_version: 1,
    items: [],
    issues: [],
    budget: budgetFixture(),
    ...overrides,
  }
}

/** Budget totals as the backend returns them; all zero unless overridden. */
export function budgetFixture(overrides: Partial<Budget> = {}): Budget {
  return {
    budget_amount: '2500.00',
    confirmed: '0.00',
    pending: '0.00',
    unknown: '0.00',
    estimate: '0.00',
    expired_estimate: '0.00',
    outstanding_estimates: '0.00',
    projected_total: '0.00',
    budget_remaining: '2500.00',
    projected_per_traveler: '0.00',
    currency: Currency.Usd,
    ...overrides,
  }
}
