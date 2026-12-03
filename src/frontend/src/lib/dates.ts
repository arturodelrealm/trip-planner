/**
 * Formats an ISO instant such as "2031-01-10T15:00:00-03:00" as "2031-01-10 15:00 UTC-03:00",
 * keeping the offset it was sent with, so a schedule reads in the destination's local time.
 */
export function formatInstant(iso: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.exec(
    iso,
  )
  if (match === null) return iso
  const [, day, time, offset] = match
  return `${day} ${time} ${offset === 'Z' || offset === '+00:00' ? 'UTC' : `UTC${offset}`}`
}

/** True when the instant is in the past. */
export function isPast(iso: string, now: number = Date.now()): boolean {
  return Date.parse(iso) <= now
}
