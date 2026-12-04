import { describeChange } from '../lib/tripChanges'
import { ApiError } from '../services/api'

interface SaveErrorProps {
  error: Error
  /** How the failure starts, e.g. "Not saved" or "Not added". */
  lead?: string
  /** The trip version the section shows now; reapplying waits until the reload reaches the
   * version the conflict reported, so the change is reapplied on what the user can see. */
  currentVersion?: number
  /** Sends the same change again against the reloaded trip; omit when it cannot be. */
  onReapply?: () => void
  busy?: boolean
}

/** A refused write. A version conflict lists what others saved meanwhile and offers to
 * reapply the change; it never says the change was saved. */
export function SaveError({
  error,
  lead = 'Not saved',
  currentVersion,
  onReapply,
  busy = false,
}: SaveErrorProps) {
  const conflict = error instanceof ApiError ? error.conflict : null
  if (conflict === null) {
    return (
      <p role="alert" className="error">
        {lead}: {error.message}
      </p>
    )
  }
  const reloaded = currentVersion !== undefined && currentVersion >= conflict.current_version
  return (
    <div role="alert" className="error">
      <p>
        {lead}: {error.message}
      </p>
      <p>Changed since you loaded the trip:</p>
      <ul aria-label="Changes since your version">
        {conflict.events.map((change) => (
          <li key={change.id}>{describeChange(change)}</li>
        ))}
      </ul>
      {conflict.events_truncated && <p>Only the most recent changes are listed.</p>}
      <p>The trip has been reloaded below. Review it, then reapply your change if it still fits.</p>
      {onReapply && (
        <button type="button" disabled={busy || !reloaded} onClick={onReapply}>
          {reloaded ? 'Reapply my change' : 'Reloading…'}
        </button>
      )}
    </div>
  )
}
