import { describe, expect, it } from 'vitest'

import { Currency } from '../constants'
import { formatMoney } from './money'

describe('formatMoney', () => {
  it.each([
    ['0.00', '0.00 USD'],
    ['3000.00', '3,000.00 USD'],
    ['1234567890.12', '1,234,567,890.12 USD'],
    ['999.5', '999.50 USD'],
    ['12', '12.00 USD'],
    ['-1500.25', '-1,500.25 USD'],
  ])('formats %s as %s without changing any digit', (amount, expected) => {
    expect(formatMoney(amount, Currency.Usd)).toBe(expected)
  })

  it('never rounds through a float', () => {
    // Beyond 2^53 a float would change these digits.
    expect(formatMoney('12345678901234567.89', Currency.Usd)).toBe('12,345,678,901,234,567.89 USD')
  })
})
