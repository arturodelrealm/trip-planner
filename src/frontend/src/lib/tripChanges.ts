import { Currency, TripEventKind } from '../constants'
import type { TripChange } from '../services/api'
import { formatMoney } from './money'

const FIELD_LABELS: Record<string, string> = {
  name: 'the name',
  destinations: 'the destinations',
  starts_on: 'the start date',
  ends_on: 'the end date',
  travelers: 'the travelers',
  budget_amount: 'the budget',
}

interface FieldChange {
  from: unknown
  to: unknown
}

function show(field: string, value: unknown): string {
  if (Array.isArray(value)) return value.join(', ')
  if (field === 'budget_amount') return formatMoney(String(value), Currency.Usd)
  return String(value)
}

function text(payload: Record<string, unknown>, key: string): string {
  return String(payload[key] ?? '')
}

function describeDetails(changes: Record<string, FieldChange>): string {
  const parts = Object.entries(changes).map(
    ([field, { from, to }]) =>
      `${FIELD_LABELS[field] ?? field} from ${show(field, from)} to ${show(field, to)}`,
  )
  return parts.length > 0 ? `changed ${parts.join('; ')}` : 'saved the trip details unchanged'
}

/** One line a participant can read, e.g. "v12: Ana removed “Hotel Sol”". */
export function describeChange(change: TripChange): string {
  const who = change.actor ?? 'The system'
  const p = change.payload
  let what: string
  switch (change.kind) {
    case TripEventKind.TripCreated:
      what = 'created the trip'
      break
    case TripEventKind.TripUpdated:
      what = describeDetails((p.changes ?? {}) as Record<string, FieldChange>)
      break
    case TripEventKind.MemberAdded:
      what = `added ${text(p, 'username')} as ${text(p, 'role')}`
      break
    case TripEventKind.MemberRoleChanged:
      what = `changed ${text(p, 'username')} from ${text(p, 'previous_role')} to ${text(p, 'role')}`
      break
    case TripEventKind.MemberRemoved:
      what = `removed ${text(p, 'username')}`
      break
    case TripEventKind.ItemAdded:
      what = `added “${text(p, 'title')}”`
      break
    case TripEventKind.ItemRemoved:
      what = `removed “${text(p, 'title')}”`
      break
    case TripEventKind.BookingRequested:
      what = `requested a booking for “${text(p, 'title')}”`
      break
    case TripEventKind.BookingStatusChanged:
      what = `moved a booking from ${text(p, 'from')} to ${text(p, 'to')}`
      break
  }
  return `v${change.trip_version}: ${who} ${what}`
}
