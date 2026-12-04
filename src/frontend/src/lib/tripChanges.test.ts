import { describe, expect, it } from 'vitest'

import { TripEventKind } from '../constants'
import type { TripChange } from '../services/api'
import { describeChange } from './tripChanges'

function change(overrides: Partial<TripChange>): TripChange {
  return {
    id: 1,
    trip_version: 12,
    kind: TripEventKind.ItemRemoved,
    actor: 'Ana',
    payload: {},
    created_at: '2030-06-01T12:00:00Z',
    ...overrides,
  }
}

describe('describeChange', () => {
  it('names who removed which item at which version', () => {
    expect(describeChange(change({ payload: { title: 'Hotel Sol' } }))).toBe(
      'v12: Ana removed “Hotel Sol”',
    )
  })

  it('lists every changed trip detail with its old and new value', () => {
    const text = describeChange(
      change({
        kind: TripEventKind.TripUpdated,
        payload: {
          changes: {
            destinations: { from: ['Lisbon', 'Porto'], to: ['Porto'] },
            travelers: { from: 3, to: 4 },
          },
        },
      }),
    )
    expect(text).toBe(
      'v12: Ana changed the destinations from Lisbon, Porto to Porto; the travelers from 3 to 4',
    )
  })

  it('attributes booking updates without an actor to the system', () => {
    const text = describeChange(
      change({
        kind: TripEventKind.BookingStatusChanged,
        actor: null,
        payload: { from: 'pending', to: 'confirmed' },
      }),
    )
    expect(text).toBe('v12: The system moved a booking from pending to confirmed')
  })
})
