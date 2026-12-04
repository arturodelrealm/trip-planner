// The only place that talks HTTP to the backend.

import { ErrorCode } from '../constants'

const API_BASE = '/api'

/** An error response from the backend, with field messages keyed by form field name. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: Record<string, string>

  constructor(status: number, code: string, message: string, fields: Record<string, string>) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.fields = fields
  }
}

interface ErrorBody {
  code?: string
  message?: string
  details?: { fields?: { field: string; message: string }[] }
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

async function send(path: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers)
  if (init.body !== undefined) headers.set('Content-Type', 'application/json')
  if (authToken) headers.set('Authorization', `Bearer ${authToken}`)

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers })
  if (response.ok) return response

  const body = (await response.json().catch(() => ({}))) as ErrorBody
  const error = new ApiError(
    response.status,
    body.code ?? ErrorCode.HttpError,
    body.message ?? `Request failed with status ${response.status}.`,
    toFields(body),
  )
  // A failed sign-in is also a 401, but there is no session to end.
  if (response.status === 401 && authToken) onUnauthorized()
  throw error
}
