from enum import StrEnum


class SupplierBehavior(StrEnum):
    NORMAL = "normal"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"


class OfferScenario(StrEnum):
    NONE = "none"
    # The price rises on the second quote retrieval.
    FLAKY_PRICE = "flaky_price"
    # The offer becomes unavailable after a number of quote retrievals.
    SELLS_OUT = "sells_out"


class BookingOutcome(StrEnum):
    CONFIRMED = "confirmed"
    FAILED = "failed"
    PENDING_THEN_CONFIRMED = "pending_then_confirmed"
    PENDING_THEN_FAILED = "pending_then_failed"


class FailureMode(StrEnum):
    NONE = "none"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"


SUPPLIER_FAILURE_CODE = "SUPPLIER_DECLINED"
