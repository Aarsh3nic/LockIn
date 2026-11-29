"""HTTP routes. THIN on purpose: parse the request, call LockInService, shape the response.
No business rule lives in this file (ownership, 24h rule, locking, credits ... are all in
app/domain/services.py)."""
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.domain.services import LockInService

from .auth import create_token, current_user_id
from .rate_limit import booking_rate_limit
from .schemas import (
    AppointmentOut, BookingRequest, CreditsOut, CreditTransactionOut, HealthOut, LoginRequest,
    ProblemDetails, ReceiptOut, SlotCreate, SlotOut, SlotUpdate, TokenResponse,
    appointment_out, credit_tx_out, credits_out, receipt_out, slot_out,
)

router = APIRouter()

PROBLEM_MEDIA = {"application/problem+json": {"schema": {"$ref": "#/components/schemas/ProblemDetails"}}}


def problems(**codes: str) -> dict:
    """Documents error responses in OpenAPI, e.g. problems(r409="slot already booked")."""
    return {int(k[1:]): {"model": ProblemDetails, "description": v, "content": PROBLEM_MEDIA}
            for k, v in codes.items()}


def get_service(request: Request) -> LockInService:
    return request.app.state.service


Service = Annotated[LockInService, Depends(get_service)]
UserId = Annotated[str, Depends(current_user_id)]
IdemKey = Annotated[str, Header(alias="Idempotency-Key", description=(
    "Unique client-generated key (e.g. a UUID). Retrying with the same key never repeats "
    "the side effect; it replays the original response."))]


# ----------------------------------------------------------------- health
@router.get("/health/live", response_model=HealthOut, tags=["health"])
def live():
    """Liveness: the process is up and serving requests (no dependencies checked)."""
    return {"status": "ok"}


@router.get("/health/ready", response_model=HealthOut, tags=["health"],
            responses=problems(r503="database unreachable"))
def ready(service: Service):
    """Readiness: the service can do useful work (database reachable)."""
    service.check_ready()
    return {"status": "ready"}


# ------------------------------------------------------------------- auth
@router.post("/auth/login", response_model=TokenResponse, tags=["auth"],
             responses=problems(r401="invalid credentials"))
def login(body: LoginRequest, request: Request, service: Service):
    user = service.authenticate(body.username, body.password)
    s = request.app.state.settings
    token, expires_in = create_token(user.id, user.role.value, s.jwt_secret, s.jwt_expire_minutes)
    return TokenResponse(access_token=token, expires_in=expires_in, user_id=user.id,
                         display_name=user.display_name, role=user.role.value)


# ------------------------------------------------------------------ users
@router.get("/users/me/credits", response_model=CreditsOut, tags=["users"],
            responses=problems(r401="missing or invalid token"))
def my_credits(user_id: UserId, service: Service):
    return credits_out(service.get_account(user_id))


@router.get("/users/me/credits/history", response_model=list[CreditTransactionOut],
            tags=["users"], responses=problems(r401="missing or invalid token",
                                               r422="invalid limit"))
def my_credit_history(user_id: UserId, service: Service,
                      limit: Annotated[int, Query(description="1-200, newest first")] = 50):
    """The caller's credit ledger: every hold, refund, release and allocation."""
    return [credit_tx_out(t) for t in service.get_credit_history(user_id, limit)]


@router.get("/users/me/appointments", response_model=list[AppointmentOut], tags=["users"],
            responses=problems(r401="missing or invalid token"))
def my_appointments(user_id: UserId, service: Service):
    """Students: their own bookings. Tutors: bookings made on their slots."""
    return [appointment_out(v) for v in service.list_my_appointments(user_id)]


# ------------------------------------------------------------------ slots
@router.get("/slots", response_model=list[SlotOut], tags=["slots"],
            responses=problems(r422="invalid filter"))
def list_slots(
    service: Service,
    course_code: Annotated[str | None, Query(alias="courseCode", max_length=16)] = None,
    location: Annotated[str | None, Query(max_length=200)] = None,
    starts_after: Annotated[datetime | None, Query(alias="startsAfter")] = None,
    starts_before: Annotated[datetime | None, Query(alias="startsBefore")] = None,
    tutor_id: Annotated[str | None, Query(alias="tutorId", max_length=32)] = None,
    status: Annotated[str, Query(description="open (default), booked or all")] = "open",
):
    """Public listing of tutoring slots (no token needed)."""
    slots = service.list_slots(course_code, location, starts_after, starts_before, tutor_id, status)
    return [slot_out(s) for s in slots]


@router.get("/slots/{slot_id}", response_model=SlotOut, tags=["slots"],
            responses=problems(r404="slot not found"))
def get_slot(slot_id: str, service: Service):
    return slot_out(service.get_slot(slot_id))


@router.post("/slots", response_model=SlotOut, status_code=201, tags=["slots"],
             responses=problems(r401="unauthenticated", r403="not a tutor",
                                r409="clashes with the tutor's other slots (schedule_conflict)",
                                r422="validation error"))
def publish_slot(body: SlotCreate, user_id: UserId, service: Service):
    return slot_out(service.publish_slot(user_id, body.course_code, body.location, body.start_time))


@router.patch("/slots/{slot_id}", response_model=SlotOut, tags=["slots"],
              responses=problems(r401="unauthenticated", r403="not your slot",
                                 r404="slot not found",
                                 r409="slot already booked, or schedule_conflict",
                                 r422="validation error"))
def edit_slot(slot_id: str, body: SlotUpdate, user_id: UserId, service: Service):
    return slot_out(service.update_slot(user_id, slot_id, body.location, body.start_time))


@router.delete("/slots/{slot_id}", status_code=204, tags=["slots"],
               responses=problems(r401="unauthenticated", r403="not your slot",
                                  r404="slot not found", r409="slot already booked"))
def delete_slot(slot_id: str, user_id: UserId, service: Service):
    service.remove_slot(user_id, slot_id)
    return Response(status_code=204)


# ----------------------------------------------------------- appointments
BOOK_RESPONSES = {
    **problems(r400="Idempotency-Key missing", r401="unauthenticated",
               r403="not a student / studentId mismatch", r404="slot not found",
               r409="slot_already_booked, slot_in_past, block_unavailable or insufficient_credits",
               r422="Idempotency-Key reused for a different request, or blockCount out of range",
               r429="rate_limited: too many booking requests (see Retry-After)"),
    201: {"description": "Booked, or a replay of an identical earlier request",
          "headers": {"Idempotent-Replayed": {
              "description": "'true' when this is a replayed response",
              "schema": {"type": "string"}}}},
}


@router.post("/slots/{slot_id}/appointments", response_model=ReceiptOut, status_code=201,
             tags=["appointments"], responses=BOOK_RESPONSES,
             dependencies=[Depends(booking_rate_limit)])
def book_slot(slot_id: str, idempotency_key: IdemKey, user_id: UserId, service: Service,
              response: Response, body: BookingRequest | None = None):
    """Book a slot. State-changing and idempotent (see the Idempotency-Key header)."""
    receipt = service.book_slot(user_id, slot_id, idempotency_key,
                                claimed_student_id=body.student_id if body else None,
                                block_count=body.block_count if body else 1)
    if receipt.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return receipt_out(receipt)


@router.post("/appointments/{appointment_id}/complete", response_model=ReceiptOut,
             tags=["appointments"],
             responses=problems(r400="Idempotency-Key missing", r401="unauthenticated",
                                r403="not the tutor of this session",
                                r404="appointment not found",
                                r409="appointment not confirmed",
                                r422="Idempotency-Key reused for a different request"))
def complete_appointment(appointment_id: str, idempotency_key: IdemKey, user_id: UserId,
                         service: Service, response: Response):
    """Tutor marks the session as attended: credit transfer + hours counter."""
    receipt = service.complete_appointment(user_id, appointment_id, idempotency_key)
    if receipt.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return receipt_out(receipt)


@router.delete("/appointments/{appointment_id}", response_model=ReceiptOut,
               tags=["appointments"],
               responses=problems(r401="unauthenticated",
                                  r403="appointment belongs to someone else (IDOR defence)",
                                  r404="appointment not found",
                                  r409="too_late_to_cancel (<24h) or not confirmed"))
def cancel_appointment(appointment_id: str, user_id: UserId, service: Service):
    return receipt_out(service.cancel_appointment(user_id, appointment_id))
