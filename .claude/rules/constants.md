# Constants, not magic strings

Use `StrEnum` (backend) and matching `const` objects or enums (frontend) for every non-copy value that is compared, stored as a status, or sent as a machine-readable code: booking states, document states, item statuses, roles, job kinds, error codes, provider error codes.

```python
# Good
if booking.status == BookingStatus.UNKNOWN:
    ...

# Bad
if booking.status == "unknown":
    ...
```

```tsx
if (booking.status === BookingStatus.Unknown) { ... }
```

Define each constant once. Provider codes from `openAPI.json` come from the generated contract models; do not retype them.

**Exception:** user-facing prose.
