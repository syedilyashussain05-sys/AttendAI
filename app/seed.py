"""Idempotent database seeding for initial Admin account and optional demo records."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.branches import branch_full_name
from app.config import get_settings
from app.models import Subject, User
from app.security import hash_password


def seed_database(db: Session) -> None:
    settings = get_settings()

    # Always ensure at least one Admin account exists
    existing_admin = db.scalar(select(User).where(User.role == "admin").limit(1))
    if not existing_admin:
        admin = User(
            role="admin",
            name=settings.admin_name,
            email=settings.admin_email,
            password_hash=hash_password(settings.admin_password),
            department="Administration",
            branch=None,
            approval_status="approved",
            is_active=True,
        )
        db.add(admin)
        db.commit()

    if not settings.seed_demo_data:
        return

    # Demo Teacher (do not overwrite existing real teacher accounts if user modified them)
    teacher = db.scalar(select(User).where(User.email == settings.demo_teacher_email))
    if not teacher:
        teacher = User(
            role="teacher",
            name="Dr. Priya Nair",
            email=settings.demo_teacher_email,
            password_hash=hash_password(settings.demo_teacher_password),
            branch="CSE",
            department=branch_full_name("CSE"),
            approval_status="approved",
            is_active=True,
        )
        db.add(teacher)
        db.commit()
        db.refresh(teacher)

    # Demo Subjects (only seeded when subjects table is empty to respect admin deletions/edits)
    has_any_subject = db.scalar(select(Subject.id).limit(1))
    if not has_any_subject:
        sample_subjects = [
            ("BCS601", "Artificial Intelligence & ML", 6, "AIML"),
            ("BCS602", "Full Stack Web Development", 6, "CSE"),
            ("BCS603", "Database Management Systems", 6, "CSE"),
        ]
        for code, name, sem, branch in sample_subjects:
            db.add(
                Subject(
                    code=code,
                    name=name,
                    semester=sem,
                    branch=branch,
                    teacher_id=teacher.id,
                )
            )
        db.commit()

    # Demo Student (approved so they can immediately test face enrollment)
    student = db.scalar(select(User).where(User.email == settings.demo_student_email))
    if not student:
        student = User(
            role="student",
            name="Aarav Sharma",
            email=settings.demo_student_email,
            password_hash=hash_password(settings.demo_student_password),
            usn=settings.demo_student_usn,
            semester=6,
            branch="CSE",
            department=branch_full_name("CSE"),
            approval_status="approved",
            is_active=True,
        )
        db.add(student)
        db.commit()
