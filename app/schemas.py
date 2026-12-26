"""Pydantic schemas for request validation and safe API serialization."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.branches import normalize_branch


def _clean_email(val: str) -> str:
    cleaned = val.strip().lower()
    if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
        raise ValueError("Please provide a valid email address.")
    return cleaned


def _clean_password(val: str) -> str:
    if len(val) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(val) > 128:
        raise ValueError("Password must be at most 128 characters long.")
    return val


# ---------------- Auth ----------------

class StudentRegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    usn: str = Field(..., min_length=3, max_length=32)
    semester: int = Field(..., ge=1, le=8)
    branch: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        return " ".join(v.strip().split())

    @field_validator("usn")
    @classmethod
    def upper_strip(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("USN cannot be blank.")
        return cleaned

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str) -> str:
        return normalize_branch(v)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _clean_email(v)

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _clean_password(v)


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=3, max_length=160, description="Email or Student USN")
    password: str = Field(..., min_length=1, max_length=128)
    role: Literal["admin", "teacher", "student"] | None = Field(
        default=None, description="Selected login role (admin, teacher, or student)"
    )


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    name: str
    email: str
    usn: str | None = None
    semester: int | None = None
    semester_ids: list[int] = Field(default_factory=list)
    branch: str | None = None
    department: str | None = None
    approval_status: str
    teacher_id: int | None = None
    is_active: bool
    face_enrolled: bool
    face_samples_count: int
    biometric_consent_at: datetime | None = None
    created_at: datetime


class AuthResponse(BaseModel):
    user: UserOut
    redirect_url: str
    message: str


# ---------------- Admin ----------------

class TeacherCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    branch: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)
    semester_ids: list[int] = Field(default_factory=list)

    @field_validator("semester_ids")
    @classmethod
    def clean_semester_ids(cls, v: list[int]) -> list[int]:
        return sorted({int(sid) for sid in v if int(sid) > 0})

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str) -> str:
        return normalize_branch(v)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _clean_email(v)

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _clean_password(v)


class TeacherUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    email: str | None = Field(default=None, min_length=5, max_length=160)
    branch: str | None = Field(default=None, min_length=2, max_length=80)
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=128)
    semester_ids: list[int] | None = None

    @field_validator("semester_ids")
    @classmethod
    def clean_semester_ids(cls, v: list[int] | None) -> list[int] | None:
        return sorted({int(sid) for sid in v if int(sid) > 0}) if v is not None else None

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str | None) -> str | None:
        return normalize_branch(v) if v is not None else None

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        return _clean_email(v) if v is not None else None

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str | None) -> str | None:
        return _clean_password(v) if v is not None else None


class AdminStudentCreateRequest(StudentRegisterRequest):
    approval_status: Literal["pending", "approved", "rejected"] = "approved"


class TeacherStudentCreateRequest(StudentRegisterRequest):
    branch: str | None = Field(default=None, max_length=80)

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str | None) -> str | None:
        if v is None or not str(v).strip():
            return None
        return normalize_branch(v)


class UserStatusUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    branch: str | None = Field(default=None, min_length=2, max_length=80)
    semester: int | None = Field(default=None, ge=1, le=8)
    is_active: bool | None = None
    approval_status: Literal["pending", "approved", "rejected"] | None = None

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str | None) -> str | None:
        return normalize_branch(v) if v is not None else None


class SubjectCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=160)
    semester: int = Field(..., ge=1, le=8)
    branch: str = Field(..., min_length=2, max_length=80)
    teacher_id: int | None = None

    @field_validator("code")
    @classmethod
    def upper_strip(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str) -> str:
        return normalize_branch(v)


class SubjectUpdateRequest(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=32)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    semester: int | None = Field(default=None, ge=1, le=8)
    branch: str | None = Field(default=None, min_length=2, max_length=80)
    teacher_id: int | None = None

    @field_validator("code")
    @classmethod
    def upper_strip(cls, v: str | None) -> str | None:
        return v.strip().upper() if v is not None else None

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str | None) -> str | None:
        return normalize_branch(v) if v is not None else None


class SubjectOut(BaseModel):
    id: int
    code: str
    name: str
    semester: int
    branch: str
    teacher_id: int | None
    teacher_name: str | None = None
    sessions_count: int = 0
    created_at: datetime


# ---------------- Teacher ----------------

class StudentApprovalRequest(BaseModel):
    decision: Literal["approved", "rejected"]


class SessionCreateRequest(BaseModel):
    subject_id: int
    title: str = Field(default="Classroom Lecture", min_length=2, max_length=160)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    radius_meters: float = Field(default=50.0, ge=10.0, le=2000.0)
    duration_minutes: int = Field(default=15, ge=2, le=300)


class SessionOut(BaseModel):
    id: int
    subject_id: int
    subject_code: str
    subject_name: str
    semester: int
    branch: str
    teacher_id: int | None
    teacher_name: str | None = None
    title: str
    latitude: float
    longitude: float
    radius_meters: float
    duration_minutes: int
    started_at: datetime
    expires_at: datetime
    is_active: bool
    is_open: bool
    remaining_seconds: int
    present_count: int = 0
    total_students: int = 0


# ---------------- Student ----------------

class FaceEnrollRequest(BaseModel):
    consent_accepted: bool = Field(..., description="Explicit biometric processing consent")
    frames: list[str] = Field(..., min_length=2, max_length=10, description="Base64 JPEG/PNG webcam frames")


class ChallengeRequest(BaseModel):
    session_id: int


class ChallengeResponse(BaseModel):
    nonce: str
    challenge_type: str
    prompt_text: str
    expires_at: datetime
    ttl_seconds: int
    min_frames: int


class AttendanceMarkRequest(BaseModel):
    session_id: int
    challenge_nonce: str = Field(..., min_length=10, max_length=128)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    accuracy_meters: float | None = Field(default=None, ge=0.0, le=50000.0)
    frames: list[str] = Field(..., min_length=3, max_length=12, description="Ordered live webcam frames")


class GpsPreviewRequest(BaseModel):
    session_id: int
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    accuracy_meters: float | None = Field(default=None, ge=0.0, le=50000.0)


# ---------------- Student <-> Teacher Connection & Subject Assignment ----------------

class TeacherRegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    branch: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        return " ".join(v.strip().split())

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, v: str) -> str:
        return normalize_branch(v)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _clean_email(v)

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _clean_password(v)


class ApprovalRequestCreate(BaseModel):
    teacher_id: int = Field(..., ge=1)
    message: str | None = Field(default=None, max_length=300)

    @field_validator("message")
    @classmethod
    def clean_message(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = " ".join(v.strip().split())
        return cleaned or None


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]


class ApprovalRequestOut(BaseModel):
    id: int
    student_id: int
    teacher_id: int
    status: str
    message: str | None = None
    created_at: datetime
    updated_at: datetime
    decided_at: datetime | None = None
    student_name: str | None = None
    student_usn: str | None = None
    student_semester: int | None = None
    student_branch: str | None = None
    student_department: str | None = None
    teacher_name: str | None = None
    teacher_email: str | None = None
    teacher_branch: str | None = None
    teacher_department: str | None = None


class TeacherDirectorySubjectOut(BaseModel):
    id: int
    code: str
    name: str
    semester: int
    branch: str


class TeacherDirectoryOut(BaseModel):
    id: int
    name: str
    email: str
    branch: str | None = None
    department: str | None = None
    subjects: list[TeacherDirectorySubjectOut] = Field(default_factory=list)


class StudentSubjectOut(BaseModel):
    id: int
    code: str
    name: str
    semester: int
    branch: str
    teacher_id: int | None = None
    teacher_name: str | None = None
    assigned: bool = True


class StudentSubjectAssignRequest(BaseModel):
    subject_ids: list[int] = Field(default_factory=list, max_length=40)

    @field_validator("subject_ids")
    @classmethod
    def clean_ids(cls, v: list[int]) -> list[int]:
        cleaned = sorted({int(sid) for sid in v if int(sid) > 0})
        return cleaned


class AdminAssignmentCreate(BaseModel):
    student_id: int = Field(..., ge=1)
    subject_id: int = Field(..., ge=1)


class AdminTeacherApprovalRequest(BaseModel):
    approval_status: Literal["approved", "rejected"]


# ---------------- Semesters ----------------

class SemesterCreateRequest(BaseModel):
    number: int = Field(..., ge=1, le=8)
    name: str | None = Field(default=None, max_length=64)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = " ".join(v.strip().split())
        return cleaned or None


class SemesterUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=64)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str | None) -> str | None:
        return " ".join(v.strip().split()) if v is not None else None


class SemesterOut(BaseModel):
    id: int
    number: int
    name: str
    is_active: bool
    usage: dict[str, int] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
