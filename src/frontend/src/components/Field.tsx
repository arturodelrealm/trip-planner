import { useId, type InputHTMLAttributes } from 'react'

/** A labelled input whose error is linked as its accessible description. */
export function Field({
  label,
  error,
  ...input
}: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string }) {
  const errorId = useId()
  return (
    <div className="field">
      <label>
        {label}
        <input aria-describedby={error ? errorId : undefined} aria-invalid={!!error} {...input} />
      </label>
      {error && (
        <span id={errorId} className="error">
          {error}
        </span>
      )}
    </div>
  )
}
