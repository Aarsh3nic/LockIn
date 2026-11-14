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


class SlotInPast(DomainError):
    code = "slot_in_past"
    title = "Slot has already started"


class TooLateToCancel(DomainError):
    code = "too_late_to_cancel"
    title = "Too late to cancel"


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


class ValidationFailure(DomainError):
    code = "validation_error"
    title = "Request failed validation"
