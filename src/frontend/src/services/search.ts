import type { Currency, SearchCategory, SearchStatus, SupplierWarningCode } from '../constants'
import { apiFetch } from './api'

/** Omitted values default to the trip's on the backend. */
export interface SearchRequest {
  category: SearchCategory
  destination?: string
  origin?: string
  starts_on?: string
  ends_on?: string
  travelers?: number
}

/** A provider estimate: not a booking and not a guaranteed price. */
export interface Offer {
  id: string
  provider_id: string
  category: SearchCategory
  title: string
  description: string
  destination: string
  origin: string | null
  starts_at: string
  ends_at: string
  travelers: number
  /** Decimal string; the total for every traveler and the whole option. */
  price: string
  currency: Currency
  revision: string
  available: boolean
  valid_until: string
  restrictions: string[]
}

export interface SupplierWarning {
  provider_id: string
  code: SupplierWarningCode
  message: string
}

/** The outcome of one destination's search. */
export interface ResultGroup {
  destination: string
  status: SearchStatus
  searched_at: string | null
  cached: boolean
  offers: Offer[]
  warnings: SupplierWarning[]
  retry_after: number | null
  error_message: string | null
  provider_request_id: string | null
}

export interface SearchResult {
  trip_id: string
  category: SearchCategory
  origin: string | null
  starts_on: string
  ends_on: string
  travelers: number
  results: ResultGroup[]
}

export function searchTrip(tripId: string, request: SearchRequest): Promise<SearchResult> {
  return apiFetch<SearchResult>(`/trips/${encodeURIComponent(tripId)}/search`, {
    method: 'POST',
    body: JSON.stringify(request),
  })
}
