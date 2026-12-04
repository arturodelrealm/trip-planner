from enum import StrEnum


class DocumentStatus(StrEnum):
    QUEUED = "queued"
    # Never stored: reported while a worker holds the document's job, because the handler
    # cannot commit a status before its job completes.
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"


class DocumentFailure(StrEnum):
    """`failure_code` of a failed document; each one can be retried from the snapshot."""

    RENDER_FAILED = "RENDER_FAILED"
    FILE_MISSING = "FILE_MISSING"
    HASH_MISMATCH = "HASH_MISMATCH"


# The handler records the document as failed on the last attempt instead of raising, so a
# document never waits for a job the queue has given up on.
DOCUMENT_MAX_ATTEMPTS = 3
