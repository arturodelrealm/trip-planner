// Machine-readable values shared with the backend. Defined once; compare against these.

export const ErrorCode = {
  ValidationError: 'VALIDATION_ERROR',
  NotAuthenticated: 'NOT_AUTHENTICATED',
  InvalidCredentials: 'INVALID_CREDENTIALS',
  Forbidden: 'FORBIDDEN',
  NotFound: 'NOT_FOUND',
  AlreadyMember: 'ALREADY_MEMBER',
  MemberNotFound: 'MEMBER_NOT_FOUND',
  OrganizerMembershipLocked: 'ORGANIZER_MEMBERSHIP_LOCKED',
  VersionConflict: 'VERSION_CONFLICT',
  ItemNotFound: 'ITEM_NOT_FOUND',
  ItemAlreadyInItinerary: 'ITEM_ALREADY_IN_ITINERARY',
  OfferNotFound: 'OFFER_NOT_FOUND',
  OfferUnavailable: 'OFFER_UNAVAILABLE',
  ProviderUnavailable: 'PROVIDER_UNAVAILABLE',
  // Used when an error response has no body the backend wrote.
  HttpError: 'HTTP_ERROR',
  InternalError: 'INTERNAL_ERROR',
} as const
export type ErrorCode = (typeof ErrorCode)[keyof typeof ErrorCode]

export const TripRole = {
  Viewer: 'viewer',
  Editor: 'editor',
  Organizer: 'organizer',
} as const
export type TripRole = (typeof TripRole)[keyof typeof TripRole]

export const Currency = {
  Usd: 'USD',
} as const
export type Currency = (typeof Currency)[keyof typeof Currency]

export const SearchCategory = {
  Transport: 'transport',
  Accommodation: 'accommodation',
  Activity: 'activity',
} as const
export type SearchCategory = (typeof SearchCategory)[keyof typeof SearchCategory]

export const SearchStatus = {
  Complete: 'complete',
  Partial: 'partial',
  Empty: 'empty',
  Failed: 'failed',
} as const
export type SearchStatus = (typeof SearchStatus)[keyof typeof SearchStatus]

export const SupplierWarningCode = {
  ProviderUnavailable: 'PROVIDER_UNAVAILABLE',
  ProviderTimeout: 'PROVIDER_TIMEOUT',
  RateLimited: 'RATE_LIMITED',
} as const
export type SupplierWarningCode = (typeof SupplierWarningCode)[keyof typeof SupplierWarningCode]

export const PriceBasis = {
  Estimate: 'estimate',
  ExpiredEstimate: 'expired_estimate',
} as const
export type PriceBasis = (typeof PriceBasis)[keyof typeof PriceBasis]

export const IssueCode = {
  ExpiredQuote: 'EXPIRED_QUOTE',
  OfferUnavailable: 'OFFER_UNAVAILABLE',
  ScheduleOverlap: 'SCHEDULE_OVERLAP',
  OutsideTripDates: 'OUTSIDE_TRIP_DATES',
  TravelersMismatch: 'TRAVELERS_MISMATCH',
  NightsWithoutAccommodation: 'NIGHTS_WITHOUT_ACCOMMODATION',
} as const
export type IssueCode = (typeof IssueCode)[keyof typeof IssueCode]

/** sessionStorage key for the signed-in session (token and user). */
export const SESSION_STORAGE_KEY = 'travel.session'
