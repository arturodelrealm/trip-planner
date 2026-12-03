import type { Currency, IssueCode, PriceBasis } from '../constants'
import { apiFetch } from './api'
import type { Offer } from './search'

/** A selected option with its last quote: an estimate, never a booking. */
export interface ItineraryItem {
  id: string
  position: number
  offer: Offer
  price_basis: PriceBasis
  quoted_at: string
}

export interface ItineraryIssue {
  code: IssueCode
  message: string
  item_ids: string[]
  dates: string[]
}

/** The itinerary with the trip version it was read at; every write returns it too. */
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

export interface ItemsReorder {
  item_ids: string[]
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

export function reorderItems(tripId: string, order: ItemsReorder): Promise<Itinerary> {
  return apiFetch<Itinerary>(`${itemsPath(tripId)}/order`, {
    method: 'PUT',
    body: JSON.stringify(order),
  })
}
