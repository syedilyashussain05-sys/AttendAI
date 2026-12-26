"""SQLAlchemy ORM models for the Attendance System."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    """Return timezone-naive UTC datetime compatible with both SQLite and PostgreSQL."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # admin | teacher | student
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # Academic identity (branch uses canonical code: AIML, CSE, ISE, ECE, ME, CE, IoT)
    usn: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    semester: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    branch: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    department: Mapped[str | None] = mapped_column(String(80), nullable=True)

    # Account lifecycle
    approval_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", index=True
    )  # pending | approved | rejected
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Biometric status metadata (actual encrypted vectors live in FaceTemplate)
    biometric_consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    face_enrolled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    face_samples_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    # Student -> approved teacher connection
    teacher_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    face_template: Mapped[FaceTemplate | None] = relationship(
        "FaceTemplate", back_populates="student", uselist=False, cascade="all, delete-orphan"
    )
    subjects_taught: Mapped[list[Subject]] = relationship("Subject", back_populates="teacher")
    attendance_records: Mapped[list[AttendanceRecord]] = relationship(
        "AttendanceRecord", back_populates="student", cascade="all, delete-orphan"
    )
    approval_requests_sent: Mapped[list[StudentTeacherRequest]] = relationship(
        "StudentTeacherRequest",
        foreign_keys="StudentTeacherRequest.student_id",
        back_populates="student",
        cascade="all, delete-orphan",
    )
    approval_requests_received: Mapped[list[StudentTeacherRequest]] = relationship(
        "StudentTeacherRequest",
        foreign_keys="StudentTeacherRequest.teacher_id",
        back_populates="teacher",
    )
    subject_assignments: Mapped[list[StudentSubjectAssignment]] = relationship(
        "StudentSubjectAssignment",
        foreign_keys="StudentSubjectAssignment.student_id",
        back_populates="student",
        cascade="all, delete-orphan",
    )
    teacher_semester_links: Mapped[list[TeacherSemester]] = relationship(
        "TeacherSemester",
        back_populates="teacher",
        cascade="all, delete-orphan",
    )


class FaceTemplate(Base):
    """Stores Fernet-encrypted facial embeddings. Raw photos are never stored on disk."""

    __tablename__ = "face_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    model_name: Mapped[str] = mapped_column(String(64), nullable=False, default="sface_2021dec")
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=128)
    encrypted_centroid: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_samples: Mapped[str] = mapped_column(Text, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    student: Mapped[User] = relationship("User", back_populates="face_template")


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        UniqueConstraint("code", "semester", "branch", name="uq_subject_code_sem_branch"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    semester: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    branch: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    teacher_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    teacher: Mapped[User | None] = relationship("User", back_populates="subjects_taught")
    sessions: Mapped[list[AttendanceSession]] = relationship(
        "AttendanceSession", back_populates="subject", cascade="all, delete-orphan"
    )
    student_assignments: Mapped[list[StudentSubjectAssignment]] = relationship(
        "StudentSubjectAssignment", back_populates="subject", cascade="all, delete-orphan"
    )


class AttendanceSession(Base):
    __tablename__ = "attendance_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    subject_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    teacher_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="Classroom Lecture")
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    radius_meters: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    subject: Mapped[Subject] = relationship("Subject", back_populates="sessions")
    records: Mapped[list[AttendanceRecord]] = relationship(
        "AttendanceRecord", back_populates="session", cascade="all, delete-orphan"
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (
        UniqueConstraint("session_id", "student_id", name="uq_session_student_attendance"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("attendance_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="present")
    face_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    liveness_score: Mapped[float] = mapped_column(Float, nullable=False)
    liveness_challenge: Mapped[str] = mapped_column(String(32), nullable=False, default="motion")
    gps_distance_meters: Mapped[float] = mapped_column(Float, nullable=False)
    gps_accuracy_meters: Mapped[float | None] = mapped_column(Float, nullable=True)
    student_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    student_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    marked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    session: Mapped[AttendanceSession] = relationship("AttendanceSession", back_populates="records")
    student: Mapped[User] = relationship("User", back_populates="attendance_records")


class LivenessChallenge(Base):
    """Short-lived single-use challenge nonce bound to (student, session) against replay."""

    __tablename__ = "liveness_challenges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nonce: Mapped[str] = mapped_column(String(96), unique=True, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("attendance_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    challenge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_text: Mapped[str] = mapped_column(String(180), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class AuditLog(Base):
    """Security and administrative audit log."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    actor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class StudentTeacherRequest(Base):
    """Explicit student -> teacher approval request (one per student/teacher pair)."""

    __tablename__ = "student_teacher_requests"
    __table_args__ = (
        UniqueConstraint("student_id", "teacher_id", name="uq_student_teacher_request"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    teacher_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", index=True
    )  # pending | approved | rejected | cancelled
    message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    student: Mapped[User] = relationship(
        "User", foreign_keys=[student_id], back_populates="approval_requests_sent"
    )
    teacher: Mapped[User] = relationship(
        "User", foreign_keys=[teacher_id], back_populates="approval_requests_received"
    )


class StudentSubjectAssignment(Base):
    """Subjects explicitly assigned to an approved student by a teacher or admin."""

    __tablename__ = "student_subject_assignments"
    __table_args__ = (
        UniqueConstraint("student_id", "subject_id", name="uq_student_subject_assignment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assigned_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    student: Mapped[User] = relationship(
        "User", foreign_keys=[student_id], back_populates="subject_assignments"
    )
    subject: Mapped[Subject] = relationship("Subject", back_populates="student_assignments")


class Semester(Base):
    """Admin-managed academic semester (Semester 1..8) with active/inactive lifecycle."""

    __tablename__ = "semesters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    number: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    teacher_assignments: Mapped[list[TeacherSemester]] = relationship(
        "TeacherSemester", back_populates="semester", cascade="all, delete-orphan"
    )


class TeacherSemester(Base):
    """Explicit semester teaching assignment for a teacher (multiple semesters allowed)."""

    __tablename__ = "teacher_semesters"
    __table_args__ = (
        UniqueConstraint("teacher_id", "semester_id", name="uq_teacher_semester"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    semester_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("semesters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    teacher: Mapped[User] = relationship("User", back_populates="teacher_semester_links")
    semester: Mapped[Semester] = relationship("Semester", back_populates="teacher_assignments")
