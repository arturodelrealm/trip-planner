import type { Currency } from '../constants'

/**
 * Formats a backend decimal string such as "1234567.50" as "1,234,567.50 USD".
 * Works on the string only, so no amount ever passes through a float.
 */
export function formatMoney(amount: string, currency: Currency): string {
  const negative = amount.startsWith('-')
  const [whole, fraction = '00'] = (negative ? amount.slice(1) : amount).split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${negative ? '-' : ''}${grouped}.${fraction.padEnd(2, '0')} ${currency}`
}
