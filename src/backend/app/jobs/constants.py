from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobKind(StrEnum):
    """Production job kinds; the worker's registry maps each to its handler."""

    # Sends a booking intent to the provider; only this job ever calls `POST /bookings`.
    SUBMIT_BOOKING = "submit_booking"
    # Finds out what the provider did with a booking whose outcome is not final yet.
    CHECK_BOOKING = "check_booking"
    # Renders a trip document from its stored snapshot and stores the file.
    GENERATE_DOCUMENT = "generate_document"
