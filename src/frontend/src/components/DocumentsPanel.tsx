import { DocumentStatus, TripRole } from '../constants'
import {
  useDocuments,
  useDownloadDocument,
  useRequestDocument,
  useRetryDocument,
} from '../hooks/useDocuments'
import { formatInstant } from '../lib/dates'
import type { TripDocument } from '../services/documents'

const STATUS_LABELS: Record<DocumentStatus, string> = {
  [DocumentStatus.Queued]: 'Waiting to be generated',
  [DocumentStatus.Generating]: 'Generating…',
  [DocumentStatus.Ready]: 'Ready',
  [DocumentStatus.Failed]: 'Failed',
}

/** Trip summaries generated in the background. Every participant can download a ready one;
 * editors and organizers can generate and retry. The server enforces the same rules. */
export function DocumentsPanel({ tripId, role }: { tripId: string; role: TripRole }) {
  const documents = useDocuments(tripId)
  const requestDocument = useRequestDocument(tripId)
  const retryDocument = useRetryDocument(tripId)
  const downloadDocument = useDownloadDocument(tripId)
  const canGenerate = role !== TripRole.Viewer
  const error = requestDocument.error ?? retryDocument.error ?? downloadDocument.error

  return (
    <section aria-labelledby="documents-heading">
      <h2 id="documents-heading">Trip documents</h2>
      <p className="muted">
        A document shows the itinerary, costs and booking statuses as they were when it was
        requested. Later changes appear only in a new document.
      </p>
      {canGenerate && (
        <button
          type="button"
          className="primary"
          disabled={requestDocument.isPending}
          onClick={() => requestDocument.mutate(null)}
        >
          Generate document
        </button>
      )}
      {error && (
        <p role="alert" className="error">
          {error.message}
        </p>
      )}
      {documents.isPending && <p className="muted">Loading documents…</p>}
      {documents.isError && (
        <p role="alert" className="error">
          Could not load the documents: {documents.error.message}
        </p>
      )}
      {documents.data?.length === 0 && <p className="muted">No documents yet.</p>}
      {documents.data && documents.data.length > 0 && (
        <ul aria-label="Documents" className="document-list">
          {documents.data.map((document) => (
            <DocumentRow
              key={document.id}
              document={document}
              canGenerate={canGenerate}
              busy={retryDocument.isPending || downloadDocument.isPending}
              onRetry={() => retryDocument.mutate(document.id)}
              onDownload={() => downloadDocument.mutate(document)}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

function DocumentRow({
  document,
  canGenerate,
  busy,
  onRetry,
  onDownload,
}: {
  document: TripDocument
  canGenerate: boolean
  busy: boolean
  onRetry: () => void
  onDownload: () => void
}) {
  return (
    <li>
      <strong>Trip version {document.trip_version}</strong>, as of{' '}
      {formatInstant(document.snapshot_at)} —{' '}
      <span className="badge" data-status={document.status}>
        {STATUS_LABELS[document.status]}
      </span>
      {document.outdated && <span className="muted"> (the trip has changed since)</span>}
      {document.status === DocumentStatus.Failed && document.failure_message && (
        <span className="error"> {document.failure_message}</span>
      )}{' '}
      {document.status === DocumentStatus.Ready && (
        <button type="button" disabled={busy} onClick={onDownload}>
          Download
        </button>
      )}
      {document.status === DocumentStatus.Failed && canGenerate && (
        <button type="button" disabled={busy} onClick={onRetry}>
          Retry
        </button>
      )}
    </li>
  )
}
