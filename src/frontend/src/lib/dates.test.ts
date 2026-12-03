import { describe, expect, it } from 'vitest'

import { formatInstant, isPast } from './dates'

describe('formatInstant', () => {
  it.each([
    ['2031-01-10T15:00:00-03:00', '2031-01-10 15:00 UTC-03:00'],
    ['2031-01-10T15:00:00Z', '2031-01-10 15:00 UTC'],
    ['2031-01-10T15:00:00.123+00:00', '2031-01-10 15:00 UTC'],
    ['not a date', 'not a date'],
  ])('formats %s in the offset it was sent with', (iso, expected) => {
    expect(formatInstant(iso)).toBe(expected)
  })
})

describe('isPast', () => {
  it('compares instants, not local wall-clock times', () => {
    const now = Date.parse('2031-01-10T18:00:00Z')
    expect(isPast('2031-01-10T15:00:00-03:00', now)).toBe(true)
    expect(isPast('2031-01-10T15:01:00-03:00', now)).toBe(false)
  })
})
