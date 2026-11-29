"""Domain errors.

Each error carries a stable machine-readable `code` and a human `title`.
The domain knows NOTHING about HTTP: the interface layer (app/interface/errors.py)
decides which HTTP status each error maps to.
"""


class DomainError(Exception):
    code = "domain_error"
    title = "Domain error"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.title)
        self.message = message or self.title


class InvalidCredentials(DomainError):
    code = "invalid_credentials"
    title = "Invalid username or password"


class ForbiddenAccess(DomainError):
    code = "forbidden"
    title = "You are not allowed to perform this action"


class SlotNotFound(DomainError):
    code = "slot_not_found"
    title = "Slot not found"


class AppointmentNotFound(DomainError):
    code = "appointment_not_found"
    title = "Appointment not found"


class SlotAlreadyBooked(DomainError):
    code = "slot_already_booked"
    title = "Slot already booked"


class ScheduleConflict(DomainError):
    code = "schedule_conflict"
    title = "Slot clashes with the tutor's other slots"


class SlotInPast(DomainError):
    code = "slot_in_past"
    title = "Slot has already started"


class TooLateToCancel(DomainError):
    code = "too_late_to_cancel"
    title = "Too late to cancel"


class BlockUnavailable(DomainError):
    code = "block_unavailable"
    title = "Not enough contiguous open slots for this block"


class InsufficientCredits(DomainError):
    code = "insufficient_credits"
    title = "Not enough campus credits"


class InvalidAppointmentState(DomainError):
    code = "invalid_appointment_state"
    title = "Appointment is not in a state that allows this action"


class IdempotencyKeyRequired(DomainError):
    code = "idempotency_key_required"
    title = "Idempotency-Key header is required"


class IdempotencyKeyReused(DomainError):
    code = "idempotency_key_reused"
    title = "Idempotency-Key was already used for a different request"


class ServiceUnavailable(DomainError):
    code = "not_ready"
    title = "Service is not ready"


class NotificationError(Exception):
    """Raised by a Notifier adapter when the foreign service call fails.
    permanent=True  -> retrying cannot help (e.g. 400 bad request): dead-letter now.
    permanent=False -> transient (timeout, 5xx, connection refused): retry with backoff.
    Not a DomainError: it never reaches an HTTP caller, only the background worker."""

    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class ValidationFailure(DomainError):
    code = "validation_error"
    title = "Request failed validation"
