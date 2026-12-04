import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { DocumentStatus } from '../constants'
import {
  downloadDocument,
  listDocuments,
  requestDocument,
  retryDocument,
  type TripDocument,
} from '../services/documents'
import { tripKeys } from './useTrips'

export const documentKeys = {
  list: (tripId: string) => [...tripKeys.detail(tripId), 'documents'] as const,
}

export const DOCUMENT_POLL_MS = 2000

const IN_PROGRESS: readonly DocumentStatus[] = [DocumentStatus.Queued, DocumentStatus.Generating]

/** True while some document may still change status on its own. */
export function hasDocumentInProgress(documents: TripDocument[] | undefined): boolean {
  return (documents ?? []).some((document) => IN_PROGRESS.includes(document.status))
}

/** Polls while a document is being prepared; a reload restores the same state from the server. */
export function useDocuments(tripId: string) {
  return useQuery({
    queryKey: documentKeys.list(tripId),
    queryFn: () => listDocuments(tripId),
    refetchInterval: (query) =>
      hasDocumentInProgress(query.state.data) ? DOCUMENT_POLL_MS : false,
  })
}

function useDocumentMutation<Variables>(
  tripId: string,
  mutationFn: (tripId: string, variables: Variables) => Promise<unknown>,
) {
  const queryClient = useQueryClient()
  return useMutation<unknown, Error, Variables>({
    mutationFn: (variables) => mutationFn(tripId, variables),
    onSettled: () => queryClient.invalidateQueries({ queryKey: documentKeys.list(tripId) }),
  })
}

export function useRequestDocument(tripId: string) {
  return useDocumentMutation<null>(tripId, (id) => requestDocument(id))
}

export function useRetryDocument(tripId: string) {
  return useDocumentMutation<string>(tripId, retryDocument)
}

/** Saves the verified file; a refused download reloads the list, which then shows it failed. */
export function useDownloadDocument(tripId: string) {
  return useDocumentMutation<TripDocument>(tripId, async (id, document) => {
    const blob = await downloadDocument(id, document.id)
    const url = URL.createObjectURL(blob)
    const link = window.document.createElement('a')
    link.href = url
    link.download = `trip-v${document.trip_version}-${document.id}.${document.format ?? 'bin'}`
    link.click()
    URL.revokeObjectURL(url)
  })
}
