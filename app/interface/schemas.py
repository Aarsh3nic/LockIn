"""Request / response shapes (the JSON the outside world sees, camelCase)."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.domain.models import (
    AppointmentReceipt, AppointmentView, CreditTransaction, TutorSlot, User,
)


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True,
                              extra="forbid")  # unknown fields -> 422


class LoginRequest(ApiModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(ApiModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user_id: str
    display_name: str
    role: str


class SlotCreate(ApiModel):
    course_code: str = Field(max_length=16, examples=["MATH 204"])
    location: str = Field(max_length=200, examples=["Library, room 3"])
    start_time: datetime = Field(examples=["2026-12-01T15:00:00Z"])


class SlotUpdate(ApiModel):
    location: str | None = Field(default=None, max_length=200)
    start_time: datetime | None = None


class SlotOut(ApiModel):
    id: str
    tutor_id: str
    tutor_name: str | None
    course_code: str
    location: str
    start_time: datetime
    duration_minutes: int
    status: str
    version: int


class BookingRequest(ApiModel):
    student_id: str | None = Field(
        default=None, description="Optional. If sent it MUST equal the token's user id.")
    block_count: int = Field(
        default=1, ge=1, le=4,
        description="Added in v1.1 (optional, default 1): book this slot plus the next "
                    "blockCount-1 contiguous slots (same tutor, course and room) atomically; "
                    "costs blockCount credits.")


class ReceiptOut(ApiModel):
    appointment_id: str = Field(description="First (or only) appointment")
    slot_id: str
    status: str
    course: str
    block_count: int = Field(default=1, description="Added in v1.1")
    appointment_ids: list[str] = Field(default_factory=list, description="Added in v1.1")
    slot_ids: list[str] = Field(default_factory=list, description="Added in v1.1")


class AppointmentOut(ApiModel):
    appointment_id: str
    slot_id: str
    status: str
    course: str
    student_id: str
    student_name: str | None
    tutor_name: str | None
    start_time: datetime
    location: str


class CreditsOut(ApiModel):
    user_id: str
    display_name: str
    role: str
    credits: int
    hours_earned: float


class CreditTransactionOut(ApiModel):
    id: int
    amount: int = Field(description="Signed: positive adds credits, negative removes them")
    reason: str = Field(description="allocation | hold | release | refund")
    appointment_id: str | None
    balance_after: int
    created_at: datetime


class HealthOut(BaseModel):
    status: str


class ProblemDetails(BaseModel):
    """RFC 9457 problem details."""
    type: str
    title: str
    status: int
    code: str
    detail: str | None = None
    instance: str | None = None
    correlationId: str | None = None
    errors: list[dict] | None = None


def slot_out(s: TutorSlot) -> SlotOut:
    return SlotOut(id=s.id, tutor_id=s.tutor_id, tutor_name=s.tutor_name,
                   course_code=s.course_code, location=s.location, start_time=s.start_time,
                   duration_minutes=s.duration_minutes, status=s.status.value, version=s.version)


def receipt_out(r: AppointmentReceipt) -> ReceiptOut:
    return ReceiptOut(appointment_id=r.appointment_id, slot_id=r.slot_id,
                      status=r.status, course=r.course_code, block_count=r.block_count,
                      appointment_ids=r.appointment_ids, slot_ids=r.slot_ids)


def appointment_out(v: AppointmentView) -> AppointmentOut:
    return AppointmentOut(
        appointment_id=v.appointment.id, slot_id=v.slot.id, status=v.appointment.status.value,
        course=v.slot.course_code, student_id=v.appointment.student_id,
        student_name=v.student_name, tutor_name=v.slot.tutor_name,
        start_time=v.slot.start_time, location=v.slot.location)


def credits_out(u: User) -> CreditsOut:
    return CreditsOut(user_id=u.id, display_name=u.display_name, role=u.role.value,
                      credits=u.credits, hours_earned=u.hours_earned)


def credit_tx_out(tx: CreditTransaction) -> CreditTransactionOut:
    return CreditTransactionOut(id=tx.id, amount=tx.amount, reason=tx.reason.value,
                                appointment_id=tx.appointment_id, balance_after=tx.balance_after,
                                created_at=tx.created_at)
