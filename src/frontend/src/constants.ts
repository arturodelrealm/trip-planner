// Machine-readable values shared with the backend. Defined once; compare against these.

export const ErrorCode = {
  ValidationError: 'VALIDATION_ERROR',
  NotAuthenticated: 'NOT_AUTHENTICATED',
  InvalidCredentials: 'INVALID_CREDENTIALS',
  UsernameTaken: 'USERNAME_TAKEN',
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
  OfferChanged: 'OFFER_CHANGED',
  ItemHasActiveBooking: 'ITEM_HAS_ACTIVE_BOOKING',
  BookingIntentConflict: 'BOOKING_INTENT_CONFLICT',
  BookingCheckNotAllowed: 'BOOKING_CHECK_NOT_ALLOWED',
  BookingNotFound: 'BOOKING_NOT_FOUND',
  DocumentNotFound: 'DOCUMENT_NOT_FOUND',
  DocumentNotReady: 'DOCUMENT_NOT_READY',
  DocumentRetryNotAllowed: 'DOCUMENT_RETRY_NOT_ALLOWED',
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

export const TripEventKind = {
  TripCreated: 'trip_created',
  TripUpdated: 'trip_updated',
  MemberAdded: 'member_added',
  MemberRoleChanged: 'member_role_changed',
  MemberRemoved: 'member_removed',
  ItemAdded: 'item_added',
  ItemRemoved: 'item_removed',
  BookingRequested: 'booking_requested',
  BookingStatusChanged: 'booking_status_changed',
} as const
export type TripEventKind = (typeof TripEventKind)[keyof typeof TripEventKind]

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
  Confirmed: 'confirmed',
  Pending: 'pending',
  Unknown: 'unknown',
} as const
export type PriceBasis = (typeof PriceBasis)[keyof typeof PriceBasis]

export const IssueCode = {
  ExpiredQuote: 'EXPIRED_QUOTE',
  OfferUnavailable: 'OFFER_UNAVAILABLE',
  ScheduleOverlap: 'SCHEDULE_OVERLAP',
  OutsideTripDates: 'OUTSIDE_TRIP_DATES',
  TravelersMismatch: 'TRAVELERS_MISMATCH',
  NightsWithoutAccommodation: 'NIGHTS_WITHOUT_ACCOMMODATION',
  BudgetExceeded: 'BUDGET_EXCEEDED',
} as const
export type IssueCode = (typeof IssueCode)[keyof typeof IssueCode]

export const BookingStatus = {
  Submitting: 'submitting',
  Unknown: 'unknown',
  Pending: 'pending',
  Confirmed: 'confirmed',
  Failed: 'failed',
  Rejected: 'rejected',
} as const
export type BookingStatus = (typeof BookingStatus)[keyof typeof BookingStatus]

/** A booking in one of these statuses may exist at the provider, or does. */
export const ACTIVE_BOOKING_STATUSES: readonly BookingStatus[] = [
  BookingStatus.Submitting,
  BookingStatus.Unknown,
  BookingStatus.Pending,
  BookingStatus.Confirmed,
]

/** A term of the item's quote that the live offer no longer matches. */
export const ReviewField = {
  Price: 'price',
  Revision: 'revision',
  Availability: 'availability',
  Schedule: 'schedule',
} as const
export type ReviewField = (typeof ReviewField)[keyof typeof ReviewField]

/** `failure_code` of a booking the provider refused to create. */
export const RejectionCode = {
  OfferChanged: 'OFFER_CHANGED',
  OfferUnavailable: 'OFFER_UNAVAILABLE',
  BadRequest: 'BAD_REQUEST',
  OfferNotFound: 'OFFER_NOT_FOUND',
} as const
export type RejectionCode = (typeof RejectionCode)[keyof typeof RejectionCode]

/** `generating` means a worker is rendering the document right now. */
export const DocumentStatus = {
  Queued: 'queued',
  Generating: 'generating',
  Ready: 'ready',
  Failed: 'failed',
} as const
export type DocumentStatus = (typeof DocumentStatus)[keyof typeof DocumentStatus]

/** sessionStorage key for the signed-in session (token and user). */
export const SESSION_STORAGE_KEY = 'travel.session'

export const ChatRole = {
  User: 'user',
  Assistant: 'assistant',
} as const
export type ChatRole = (typeof ChatRole)[keyof typeof ChatRole]

/** Server-sent event names of the assistant stream. */
export const AssistantEvent = {
  Tool: 'tool',
  Answer: 'answer',
  Error: 'error',
} as const
export type AssistantEvent = (typeof AssistantEvent)[keyof typeof AssistantEvent]
