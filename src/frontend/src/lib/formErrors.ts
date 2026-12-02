import { ApiError } from '../services/api'

export interface FormErrors {
  /** Backend messages for fields the form shows, keyed by field name. */
  fields: Record<string, string>
  /** Messages that belong to no field on the form, shown at form level. */
  formMessages: string[]
}

/**
 * Splits a failed submission into messages shown next to known fields and messages
 * shown for the whole form. An error without field details is a form-level message.
 */
export function formErrors(error: Error | null, knownFields: readonly string[]): FormErrors {
  if (error === null) return { fields: {}, formMessages: [] }
  const all = error instanceof ApiError ? error.fields : {}
  const fields: Record<string, string> = {}
  const formMessages: string[] = []
  for (const [field, message] of Object.entries(all)) {
    if (knownFields.includes(field)) fields[field] = message
    else formMessages.push(`${field}: ${message}`)
  }
  if (Object.keys(all).length === 0) formMessages.push(error.message)
  return { fields, formMessages }
}
