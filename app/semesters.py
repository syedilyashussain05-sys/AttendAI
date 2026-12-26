"""Shared academic semester helpers used across Admin, Teacher, Student and Auth routers."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AttendanceRecord,
    AttendanceSession,
    Semester,
    StudentSubjectAssignment,
    Subject,
    TeacherSemester,
    User,
)


def get_semester_by_number(number: int, db: Session) -> Semester | None:
    return db.scalar(select(Semester).where(Semester.number == number))


def require_active_semester(number: int, db: Session) -> Semester:
    """Ensure the integer semester exists and is active before new academic assignments."""
    sem = get_semester_by_number(number, db)
    if not sem:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Semester {number} does not exist. Ask an administrator to create it.",
        )
    if not sem.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Semester {number} is inactive and cannot be assigned to new students or subjects.",
        )
    return sem


def teacher_semester_numbers(teacher: User, db: Session) -> list[int] | None:
    """Return explicit teaching semester numbers, or None for legacy unrestricted teachers."""
    rows = db.execute(
        select(Semester.number)
        .join(TeacherSemester, TeacherSemester.semester_id == Semester.id)
        .where(TeacherSemester.teacher_id == teacher.id)
        .order_by(Semester.number.asc())
    ).scalars().all()
    return [int(n) for n in rows] or None


def teacher_can_teach_semester(teacher: User, semester: int, db: Session) -> bool:
    """Legacy teachers with no explicit semester links may teach all active semesters."""
    allowed = teacher_semester_numbers(teacher, db)
    if allowed is None:
        return True
    return semester in allowed


def require_teacher_semester_assignment(teacher: User, semester: int, db: Session) -> None:
    """Block assigning subjects or sessions outside a teacher's semester assignments."""
    allowed = teacher_semester_numbers(teacher, db)
    if allowed is not None and semester not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"You are assigned to semesters {', '.join(str(s) for s in allowed)} only; "
                f"semester {semester} is not in your teaching assignments."
            ),
        )


def sync_teacher_semesters(teacher: User, semester_ids: list[int], db: Session) -> None:
    """Replace a teacher's semester assignments atomically after validating inputs."""
    clean_ids = sorted({int(sid) for sid in semester_ids if int(sid) > 0})
    if clean_ids:
        semesters = db.scalars(select(Semester).where(Semester.id.in_(clean_ids))).all()
        found_ids = {s.id for s in semesters}
        if len(found_ids) != len(clean_ids):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more selected semesters do not exist.",
            )
        inactive = [s.number for s in semesters if not s.is_active]
        if inactive:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot assign inactive semesters: {', '.join(f'Sem {n}' for n in inactive)}.",
            )

    db.query(TeacherSemester).filter(TeacherSemester.teacher_id == teacher.id).delete()
    for sem in semesters if clean_ids else []:
        db.add(TeacherSemester(teacher_id=teacher.id, semester_id=sem.id))
    db.flush()


def semester_usage(semester_number: int, db: Session) -> dict[str, int]:
    """Compute where a semester number is referenced before editing or deleting it."""
    student_ids = db.scalars(
        select(User.id).where(User.role == "student", User.semester == semester_number)
    ).all()

    subject_ids = db.scalars(
        select(Subject.id).where(Subject.semester == semester_number)
    ).all()

    session_ids = db.scalars(
        select(AttendanceSession.id)
        .join(Subject, AttendanceSession.subject_id == Subject.id)
        .where(Subject.semester == semester_number)
    ).all()

    record_ids = set(
        db.scalars(
            select(AttendanceRecord.id).where(AttendanceRecord.session_id.in_(session_ids))
        ).all()
    ) if session_ids else set()
    if student_ids:
        record_ids |= set(
            db.scalars(
                select(AttendanceRecord.id).where(AttendanceRecord.student_id.in_(student_ids))
            ).all()
        )

    assignment_count = (
        db.scalar(
            select(func.count(TeacherSemester.id))
            .join(Semester, TeacherSemester.semester_id == Semester.id)
            .where(Semester.number == semester_number)
        )
        or 0
    )

    return {
        "students": len(student_ids),
        "subjects": len(subject_ids),
        "sessions": len(session_ids),
        "attendance_records": len(record_ids),
        "teacher_assignments": assignment_count,
    }


def assert_semester_deletable(semester_number: int, db: Session) -> None:
    usage = semester_usage(semester_number, db)
    blockers = [f"{count} {label}" for label, count in usage.items() if count > 0]
    if blockers:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Semester {semester_number} is in use ({', '.join(blockers)}). "
                "Deactivate it instead of deleting to preserve existing records."
            ),
        )


def prune_student_assignments_for_semester_change(
    student_id: int, new_semester: int, db: Session
) -> int:
    """Remove explicit subject assignments that no longer match a student's new semester."""
    rows = db.execute(
        select(StudentSubjectAssignment.id, Subject.semester)
        .join(Subject, StudentSubjectAssignment.subject_id == Subject.id)
        .where(StudentSubjectAssignment.student_id == student_id)
    ).all()
    stale_ids = [row_id for row_id, sem in rows if sem != new_semester]
    if stale_ids:
        db.query(StudentSubjectAssignment).filter(
            StudentSubjectAssignment.id.in_(stale_ids)
        ).delete(synchronize_session=False)
    return len(stale_ids)
