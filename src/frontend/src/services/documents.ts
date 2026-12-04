import type { DocumentStatus } from '../constants'
import { apiDownload, apiFetch } from './api'

/** A trip document rendered from a snapshot of the trip at `snapshot_at` (trip version
 * `trip_version`). `outdated` means the trip changed since; the document itself never does.
 * The file fields are set once it is `ready`. */
export interface TripDocument {
  id: string
  trip_id: string
  trip_version: number
  snapshot_at: string
  status: DocumentStatus
  outdated: boolean
  format: string | null
  media_type: string | null
  size_bytes: number | null
  sha256: string | null
  failure_code: string | null
  failure_message: string | null
  created_at: string
  updated_at: string
}

function documentsPath(tripId: string): string {
  return `/trips/${encodeURIComponent(tripId)}/documents`
}

export function listDocuments(tripId: string): Promise<TripDocument[]> {
  return apiFetch<TripDocument[]>(documentsPath(tripId))
}

/** Accepted, not ready: answers the existing document when one of the same trip state exists. */
export function requestDocument(tripId: string): Promise<TripDocument> {
  return apiFetch<TripDocument>(documentsPath(tripId), { method: 'POST' })
}

export function retryDocument(tripId: string, documentId: string): Promise<TripDocument> {
  return apiFetch<TripDocument>(
    `${documentsPath(tripId)}/${encodeURIComponent(documentId)}/retry`,
    { method: 'POST' },
  )
}

/** The verified file; a missing or altered file is refused and the document becomes failed. */
export function downloadDocument(tripId: string, documentId: string): Promise<Blob> {
  return apiDownload(`${documentsPath(tripId)}/${encodeURIComponent(documentId)}/file`)
}
