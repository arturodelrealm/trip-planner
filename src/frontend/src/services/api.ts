// The only place that talks HTTP to the backend.

import { ErrorCode, type TripEventKind } from '../constants'

const API_BASE = '/api'

/** A saved change to the trip, from its event log. */
export interface TripChange {
  id: number
  trip_version: number
  kind: TripEventKind
  /** Display name of the participant; null for changes the system made. */
  actor: string | null
  payload: Record<string, unknown>
  created_at: string
}

/** Why a write was refused with VERSION_CONFLICT: what others saved since the client's version. */
export interface VersionConflict {
  current_version: number
  events: TripChange[]
  events_truncated: boolean
}

/** An error response from the backend, with field messages keyed by form field name. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: Record<string, string>
  readonly conflict: VersionConflict | null

  constructor(
    status: number,
    code: string,
    message: string,
    fields: Record<string, string>,
    conflict: VersionConflict | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.fields = fields
    this.conflict = conflict
  }
}

interface ErrorBody {
  code?: string
  message?: string
  details?: { fields?: { field: string; message: string }[] } & Partial<VersionConflict>
}

function toConflict(body: ErrorBody): VersionConflict | null {
  const details = body.details
  if (body.code !== ErrorCode.VersionConflict || details?.current_version === undefined) {
    return null
  }
  return {
    current_version: details.current_version,
    events: details.events ?? [],
    events_truncated: details.events_truncated ?? false,
  }
}

let authToken: string | null = null
let onUnauthorized: () => void = () => {}

export function setAuthToken(token: string | null): void {
  authToken = token
}

export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler
}

/** `body.destinations.1` → `destinations`: the form field a backend error belongs to. */
function formField(location: string): string {
  const [first, second] = location.split('.')
  return first === 'body' && second !== undefined ? second : location
}

function toFields(body: ErrorBody): Record<string, string> {
  const fields: Record<string, string> = {}
  for (const { field, message } of body.details?.fields ?? []) {
    fields[formField(field)] ??= message
  }
  return fields
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, init)
  return (response.status === 204 ? undefined : await response.json()) as T
}

/** A file response as a blob, for downloads that need the session's bearer token. */
export async function apiDownload(path: string): Promise<Blob> {
  return (await send(path, {})).blob()
}

/** The session header, for services that cannot use `apiFetch` (streams). */
export function authHeaders(): Record<string, string> {
  return authToken ? { Authorization: `Bearer ${authToken}` } : {}
}

async function send(path: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers)
  if (init.body !== undefined) headers.set('Content-Type', 'application/json')
  if (authToken) headers.set('Authorization', `Bearer ${authToken}`)

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers })
  if (response.ok) return response
  throw await errorFrom(response)
}

/** The ApiError for a failed response; a 401 also ends the session. */
export async function errorFrom(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => ({}))) as ErrorBody
  const error = new ApiError(
    response.status,
    body.code ?? ErrorCode.HttpError,
    body.message ?? `Request failed with status ${response.status}.`,
    toFields(body),
    toConflict(body),
  )
  // A failed sign-in is also a 401, but there is no session to end.
  if (response.status === 401 && authToken) onUnauthorized()
  return error
}
