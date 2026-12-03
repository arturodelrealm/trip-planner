import type { Currency, IssueCode, PriceBasis } from '../constants'
import { apiFetch } from './api'
import type { Booking } from './bookings'
import type { Offer } from './search'

/** A selected option with its last quote (an estimate) and its booking attempts. */
export interface ItineraryItem {
  id: string
  offer: Offer
  price_basis: PriceBasis
  quoted_at: string
  /** Every booking attempt, newest first; the first one is the current booking. */
  bookings: Booking[]
}

export interface ItineraryIssue {
  code: IssueCode
  message: string
  item_ids: string[]
  dates: string[]
}

/** The itinerary, in schedule order, with the trip version it was read at; every write returns it too. */
export interface Itinerary {
  trip_version: number
  items: ItineraryItem[]
  issues: ItineraryIssue[]
  /** Decimal string: the sum of the items' quoted totals. */
  estimated_total: string
  currency: Currency
}

export interface ItemCreate {
  offer_id: string
  expected_version: number
}

export interface ItemRemoval {
  itemId: string
  expected_version: number
}

function itemsPath(tripId: string): string {
  return `/trips/${encodeURIComponent(tripId)}/items`
}

export function getItinerary(tripId: string): Promise<Itinerary> {
  return apiFetch<Itinerary>(itemsPath(tripId))
}

export function addItem(tripId: string, item: ItemCreate): Promise<Itinerary> {
  return apiFetch<Itinerary>(itemsPath(tripId), { method: 'POST', body: JSON.stringify(item) })
}

export function removeItem(
  tripId: string,
  { itemId, expected_version }: ItemRemoval,
): Promise<Itinerary> {
  const query = new URLSearchParams({ expected_version: String(expected_version) })
  return apiFetch<Itinerary>(`${itemsPath(tripId)}/${encodeURIComponent(itemId)}?${query}`, {
    method: 'DELETE',
  })
}
