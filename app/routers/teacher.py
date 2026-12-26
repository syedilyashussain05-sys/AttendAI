"""Teacher module routes: student approvals, GPS sessions, analytics, CSV reports."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.branches import branch_full_name, normalize_branch
from app.database import get_db
from app.models import (
    AttendanceRecord,
    AttendanceSession,
    StudentSubjectAssignment,
    StudentTeacherRequest,
    Subject,
    User,
    utc_now,
)
from app.schemas import (
    ApprovalDecisionRequest,
    ApprovalRequestOut,
    SessionCreateRequest,
    SessionOut,
    StudentApprovalRequest,
    StudentSubjectAssignRequest,
    StudentSubjectOut,
    TeacherStudentCreateRequest,
    UserOut,
)
from app.security import get_client_ip, hash_password, log_audit, require_teacher
from app.semesters import (
    require_active_semester,
    require_teacher_semester_assignment,
    teacher_can_teach_semester,
    teacher_semester_numbers,
)
from app.services.csv_export import build_csv_string

router = APIRouter(prefix="/api/teacher", tags=["Teacher"])


def _teacher_subject_condition(teacher: User, db: Session):
    """Restrict subject queries to a teacher's assigned semesters (legacy fallback: all)."""
    allowed = teacher_semester_numbers(teacher, db)
    if allowed is None:
        return True
    if not allowed:
        return False
    return Subject.semester.in_(allowed)


def _subject_roster_condition(subject: Subject, db: Session):
    """Scope a subject's roster to explicit assignments when present (legacy fallback otherwise)."""
    assigned_ids = list(
        db.scalars(
            select(StudentSubjectAssignment.student_id).where(
                StudentSubjectAssignment.subject_id == subject.id
            )
        ).all()
    )
    if assigned_ids:
        return User.id.in_(assigned_ids)
    return and_(User.semester == subject.semester, User.branch == subject.branch)


def _serialize_approval_request(req: StudentTeacherRequest, db: Session) -> ApprovalRequestOut:
    student = db.get(User, req.student_id)
    teacher = db.get(User, req.teacher_id)
    return ApprovalRequestOut(
        id=req.id,
        student_id=req.student_id,
        teacher_id=req.teacher_id,
        status=req.status,
        message=req.message,
        created_at=req.created_at,
        updated_at=req.updated_at,
        decided_at=req.decided_at,
        student_name=student.name if student else None,
        student_usn=student.usn if student else None,
        student_semester=student.semester if student else None,
        student_branch=student.branch if student else None,
        student_department=student.department if student else None,
        teacher_name=teacher.name if teacher else None,
        teacher_email=teacher.email if teacher else None,
        teacher_branch=teacher.branch if teacher else None,
        teacher_department=teacher.department if teacher else None,
    )


def _serialize_session(sess: AttendanceSession, db: Session) -> SessionOut:
    now = utc_now()
    subject = sess.subject
    is_open = bool(sess.is_active and sess.expires_at > now)
    remaining = max(0, int((sess.expires_at - now).total_seconds())) if is_open else 0
    present_count = (
        db.scalar(
            select(func.count(AttendanceRecord.id)).where(AttendanceRecord.session_id == sess.id)
        )
        or 0
    )
    total_students = (
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "student",
                User.approval_status == "approved",
                User.is_active.is_(True),
                _subject_roster_condition(subject, db),
            )
        )
        or 0
    )
    teacher_name = subject.teacher.name if subject.teacher else None
    return SessionOut(
        id=sess.id,
        subject_id=subject.id,
        subject_code=subject.code,
        subject_name=subject.name,
        semester=subject.semester,
        branch=subject.branch,
        teacher_id=sess.teacher_id,
        teacher_name=teacher_name,
        title=sess.title,
        latitude=sess.latitude,
        longitude=sess.longitude,
        radius_meters=sess.radius_meters,
        duration_minutes=sess.duration_minutes,
        started_at=sess.started_at,
        expires_at=sess.expires_at,
        is_active=sess.is_active,
        is_open=is_open,
        remaining_seconds=remaining,
        present_count=present_count,
        total_students=total_students,
    )


def _require_teacher_branch(teacher: User) -> str:
    if not teacher.branch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your account does not have an assigned branch. Contact an administrator first.",
        )
    try:
        return normalize_branch(teacher.branch)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Your assigned branch is invalid: {exc}",
        ) from exc


def _get_teacher_subject_or_403(subject_id: int, teacher: User, db: Session) -> Subject:
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found.")
    if subject.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not assigned to this subject.",
        )
    if teacher.branch and subject.branch != teacher.branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can only access subjects in your assigned branch ({teacher.branch}).",
        )
    require_teacher_semester_assignment(teacher, subject.semester, db)
    return subject


def _get_teacher_session_or_403(session_id: int, teacher: User, db: Session) -> AttendanceSession:
    sess = db.get(AttendanceSession, session_id)
    if not sess:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    if sess.subject.teacher_id != teacher.id and sess.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this session.",
        )
    if teacher.branch and sess.subject.branch != teacher.branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can only access sessions in your assigned branch ({teacher.branch}).",
        )
    require_teacher_semester_assignment(teacher, sess.subject.semester, db)
    return sess


@router.get("/overview")
def teacher_overview(
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    now = utc_now()
    if not teacher.branch:
        return {
            "branch": None,
            "semester_ids": teacher_semester_numbers(teacher, db) or [],
            "metrics": {
                "subjects": 0,
                "active_sessions": 0,
                "total_sessions": 0,
                "pending_students": 0,
                "approved_students": 0,
                "total_records": 0,
            },
        }

    subject_ids = list(
        db.scalars(
            select(Subject.id).where(
                Subject.teacher_id == teacher.id,
                Subject.branch == teacher.branch,
            )
        ).all()
    )
    active_sessions = (
        db.scalar(
            select(func.count(AttendanceSession.id)).where(
                AttendanceSession.subject_id.in_(subject_ids) if subject_ids else False,
                AttendanceSession.is_active.is_(True),
                AttendanceSession.expires_at > now,
            )
        )
        or 0
    )
    total_sessions = (
        db.scalar(
            select(func.count(AttendanceSession.id)).where(
                AttendanceSession.subject_id.in_(subject_ids) if subject_ids else False
            )
        )
        or 0
    )
    allowed_semesters = teacher_semester_numbers(teacher, db)
    student_semester_condition = (
        User.semester.in_(allowed_semesters) if allowed_semesters is not None else True
    )
    pending_students = (
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "student",
                User.branch == teacher.branch,
                User.approval_status == "pending",
                student_semester_condition,
            )
        )
        or 0
    )
    approved_students = (
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "student",
                User.branch == teacher.branch,
                User.approval_status == "approved",
                student_semester_condition,
            )
        )
        or 0
    )
    total_records = 0
    if subject_ids:
        total_records = (
            db.scalar(
                select(func.count(AttendanceRecord.id))
                .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
                .where(AttendanceSession.subject_id.in_(subject_ids))
            )
            or 0
        )

    return {
        "branch": teacher.branch,
        "semester_ids": teacher_semester_numbers(teacher, db) or [],
        "metrics": {
            "subjects": len(subject_ids),
            "active_sessions": active_sessions,
            "total_sessions": total_sessions,
            "pending_students": pending_students,
            "approved_students": approved_students,
            "total_records": total_records,
        },
    }


@router.get("/subjects")
def list_teacher_subjects(
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    if not teacher.branch:
        return []
    subjects = db.scalars(
        select(Subject)
        .where(
            Subject.teacher_id == teacher.id,
            Subject.branch == teacher.branch,
            _teacher_subject_condition(teacher, db),
        )
        .order_by(Subject.branch.asc(), Subject.semester.asc(), Subject.code.asc())
    ).all()
    results = []
    for subj in subjects:
        sess_count = (
            db.scalar(
                select(func.count(AttendanceSession.id)).where(
                    AttendanceSession.subject_id == subj.id
                )
            )
            or 0
        )
        student_count = (
            db.scalar(
                select(func.count(User.id)).where(
                    User.role == "student",
                    User.approval_status == "approved",
                    User.is_active.is_(True),
                    _subject_roster_condition(subj, db),
                )
            )
            or 0
        )
        results.append(
            {
                "id": subj.id,
                "code": subj.code,
                "name": subj.name,
                "semester": subj.semester,
                "branch": subj.branch,
                "sessions_count": sess_count,
                "enrolled_students": student_count,
            }
        )
    return results


@router.get("/students", response_model=list[UserOut])
def list_students(
    approval_status: str | None = Query(default=None),
    semester: int | None = Query(default=None, ge=1, le=8),
    branch: str | None = Query(default=None),
    q: str | None = Query(default=None),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    if not teacher.branch:
        return []
    teacher_branch = _require_teacher_branch(teacher)
    if branch:
        try:
            requested_branch = normalize_branch(branch)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if requested_branch != teacher_branch:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Teachers can only view students in their assigned branch ({teacher_branch}).",
            )

    allowed_semesters = teacher_semester_numbers(teacher, db)
    stmt = select(User).where(User.role == "student", User.branch == teacher_branch)
    if allowed_semesters is not None:
        stmt = stmt.where(User.semester.in_(allowed_semesters) if allowed_semesters else False)
    if approval_status:
        stmt = stmt.where(User.approval_status == approval_status.lower())
    if semester is not None:
        stmt = stmt.where(User.semester == semester)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.name.ilike(like), User.usn.ilike(like), User.email.ilike(like)))
    students = db.scalars(stmt.order_by(User.created_at.desc()).limit(300)).all()
    return [UserOut.model_validate(s) for s in students]


@router.post("/students", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_student(
    payload: TeacherStudentCreateRequest,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    teacher_branch = _require_teacher_branch(teacher)

    if payload.branch is not None and payload.branch != teacher_branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Teachers can only add students to their assigned branch ({teacher_branch}).",
        )

    if db.scalar(select(User).where(User.email == payload.email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )
    if db.scalar(select(User).where(User.usn == payload.usn)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"USN {payload.usn} is already registered.",
        )
    require_active_semester(payload.semester, db)
    require_teacher_semester_assignment(teacher, payload.semester, db)

    student = User(
        role="student",
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        usn=payload.usn,
        semester=payload.semester,
        branch=teacher_branch,
        department=branch_full_name(teacher_branch),
        approval_status="approved",
        is_active=True,
        face_enrolled=False,
        face_samples_count=0,
    )
    db.add(student)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A student with this email or USN already exists.",
        ) from exc
    db.refresh(student)

    log_audit(
        db,
        action="teacher.student_created",
        actor=teacher,
        target_type="user",
        target_id=student.id,
        details=f"Added student {student.usn}, Sem {student.semester} ({teacher_branch})",
        ip_address=get_client_ip(request),
    )
    return UserOut.model_validate(student)


@router.post("/students/{student_id}/approval", response_model=UserOut)
def approve_or_reject_student(
    student_id: int,
    payload: StudentApprovalRequest,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    student = db.get(User, student_id)
    if not student or student.role != "student":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")

    teacher_branch = _require_teacher_branch(teacher)
    if student.branch != teacher_branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Teachers can only approve or reject students in their assigned branch ({teacher_branch}).",
        )
    if payload.decision == "approved" and student.semester:
        require_teacher_semester_assignment(teacher, student.semester, db)

    student.approval_status = payload.decision
    if payload.decision == "approved":
        student.teacher_id = teacher.id
        _auto_assign_teacher_subjects(student, teacher, db)
        # Resolve any outstanding explicit requests for this student
        for req in db.scalars(
            select(StudentTeacherRequest).where(
                StudentTeacherRequest.student_id == student.id,
                StudentTeacherRequest.status == "pending",
            )
        ).all():
            if req.teacher_id == teacher.id:
                req.status = "approved"
            else:
                req.status = "rejected"
            req.decided_at = utc_now()
            req.decided_by_id = teacher.id
    db.commit()
    db.refresh(student)

    log_audit(
        db,
        action=f"teacher.student_{payload.decision}",
        actor=teacher,
        target_type="user",
        target_id=student.id,
        details=f"Set {student.usn or student.email} approval={payload.decision}",
        ip_address=get_client_ip(request),
    )
    return UserOut.model_validate(student)


def _auto_assign_teacher_subjects(student: User, teacher: User, db: Session) -> None:
    """Give an approved student the teacher's subjects matching their semester/branch."""
    if not student.semester or not student.branch:
        return
    subjects = db.scalars(
        select(Subject).where(
            Subject.teacher_id == teacher.id,
            Subject.branch == student.branch,
            Subject.semester == student.semester,
        )
    ).all()
    for subject in subjects:
        exists = db.scalar(
            select(StudentSubjectAssignment.id).where(
                StudentSubjectAssignment.student_id == student.id,
                StudentSubjectAssignment.subject_id == subject.id,
            )
        )
        if not exists:
            db.add(
                StudentSubjectAssignment(
                    student_id=student.id,
                    subject_id=subject.id,
                    assigned_by_id=teacher.id,
                )
            )


def _serialize_student_subject(subject: Subject) -> StudentSubjectOut:
    return StudentSubjectOut(
        id=subject.id,
        code=subject.code,
        name=subject.name,
        semester=subject.semester,
        branch=subject.branch,
        teacher_id=subject.teacher_id,
        teacher_name=subject.teacher.name if subject.teacher else None,
        assigned=True,
    )


@router.get("/approval-requests", response_model=list[ApprovalRequestOut])
def list_pending_approval_requests(
    status_filter: str | None = Query(default="pending", alias="status"),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    """Requests sent to this teacher (pending by default)."""
    _require_teacher_branch(teacher)
    stmt = select(StudentTeacherRequest).where(StudentTeacherRequest.teacher_id == teacher.id)
    if status_filter and status_filter.lower() != "all":
        stmt = stmt.where(StudentTeacherRequest.status == status_filter.lower())
    reqs = db.scalars(
        stmt.order_by(StudentTeacherRequest.created_at.desc(), StudentTeacherRequest.id.desc()).limit(200)
    ).all()
    return [_serialize_approval_request(r, db) for r in reqs]


@router.post("/approval-requests/{request_id}/decision", response_model=ApprovalRequestOut)
def decide_approval_request(
    request_id: int,
    payload: ApprovalDecisionRequest,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    """Accept or reject a student's explicit approval request (branch-checked)."""
    teacher_branch = _require_teacher_branch(teacher)
    approval_request = db.get(StudentTeacherRequest, request_id)
    if not approval_request:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found.")
    if approval_request.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This approval request is assigned to another teacher.",
        )
    if approval_request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This approval request has already been decided.",
        )
    student = db.get(User, approval_request.student_id)
    if not student or student.role != "student" or student.branch != teacher_branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Students can only be approved within your branch ({teacher_branch}).",
        )
    if payload.decision == "approved" and student.semester:
        require_teacher_semester_assignment(teacher, student.semester, db)

    now = utc_now()
    approval_request.status = payload.decision
    approval_request.decided_at = now
    approval_request.decided_by_id = teacher.id

    if payload.decision == "approved":
        student.approval_status = "approved"
        student.teacher_id = teacher.id
        _auto_assign_teacher_subjects(student, teacher, db)
        # Close out any other pending requests from this student
        for other in db.scalars(
            select(StudentTeacherRequest).where(
                StudentTeacherRequest.student_id == student.id,
                StudentTeacherRequest.status == "pending",
                StudentTeacherRequest.id != approval_request.id,
            )
        ).all():
            other.status = "rejected"
            other.decided_at = now
            other.decided_by_id = teacher.id
    else:
        # Declining one request does not block the student from asking another teacher.
        remaining_pending = db.scalar(
            select(func.count(StudentTeacherRequest.id)).where(
                StudentTeacherRequest.student_id == student.id,
                StudentTeacherRequest.status == "pending",
                StudentTeacherRequest.id != approval_request.id,
            )
        )
        if not remaining_pending and student.approval_status == "pending":
            student.approval_status = "rejected"

    db.commit()
    db.refresh(approval_request)
    log_audit(
        db,
        action=f"teacher.approval_request_{payload.decision}",
        actor=teacher,
        target_type="user",
        target_id=student.id,
        details=f"Request #{approval_request.id} from {student.usn or student.email} {payload.decision}",
        ip_address=get_client_ip(request),
    )
    return _serialize_approval_request(approval_request, db)


def _get_manageable_student(student_id: int, teacher: User, db: Session) -> User:
    teacher_branch = _require_teacher_branch(teacher)
    student = db.get(User, student_id)
    if not student or student.role != "student":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    if student.branch != teacher_branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Teachers can only manage students in their assigned branch ({teacher_branch}).",
        )
    if student.teacher_id is not None and student.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This student is connected to a different teacher.",
        )
    if student.approval_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only approved students can be assigned subjects.",
        )
    return student


@router.get("/assigned-students")
def list_assigned_students(
    q: str | None = Query(default=None),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    """Approved students managed by this teacher, with their assigned subjects."""
    teacher_branch = _require_teacher_branch(teacher)
    allowed_semesters = teacher_semester_numbers(teacher, db)
    stmt = select(User).where(
        User.role == "student",
        User.branch == teacher_branch,
        User.approval_status == "approved",
        User.is_active.is_(True),
        or_(User.teacher_id == teacher.id, User.teacher_id.is_(None)),
    )
    if allowed_semesters is not None:
        stmt = stmt.where(User.semester.in_(allowed_semesters) if allowed_semesters else False)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.name.ilike(like), User.usn.ilike(like), User.email.ilike(like)))
    students = db.scalars(stmt.order_by(User.usn.asc()).limit(300)).all()
    teacher_subject_ids = set(
        db.scalars(select(Subject.id).where(Subject.teacher_id == teacher.id)).all()
    )
    result = []
    for student in students:
        assignments = db.scalars(
            select(StudentSubjectAssignment)
            .where(StudentSubjectAssignment.student_id == student.id)
        ).all()
        subject_ids = [a.subject_id for a in assignments]
        result.append(
            {
                **UserOut.model_validate(student).model_dump(mode="json"),
                "subject_ids": subject_ids,
                "teacher_subject_ids": sorted(
                    sid for sid in subject_ids if sid in teacher_subject_ids
                ),
                "connected": student.teacher_id == teacher.id,
            }
        )
    return result


@router.get("/students/{student_id}/subjects", response_model=list[StudentSubjectOut])
def get_student_subjects(
    student_id: int,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    student = _get_manageable_student(student_id, teacher, db)
    assignments = db.scalars(
        select(StudentSubjectAssignment).where(
            StudentSubjectAssignment.student_id == student.id
        )
    ).all()
    subjects = [
        db.get(Subject, a.subject_id) for a in assignments
    ]
    return [
        _serialize_student_subject(s)
        for s in sorted((s for s in subjects if s), key=lambda x: (x.code, x.id))
    ]


@router.put("/students/{student_id}/subjects", response_model=list[StudentSubjectOut])
def assign_student_subjects(
    student_id: int,
    payload: StudentSubjectAssignRequest,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    """Assign or update this teacher's subjects for an approved student."""
    student = _get_manageable_student(student_id, teacher, db)
    valid_subjects = [_get_teacher_subject_or_403(sid, teacher, db) for sid in payload.subject_ids]
    for subject in valid_subjects:
        if subject.semester != student.semester:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{subject.code} is for semester {subject.semester}, but the student is in semester {student.semester}.",
            )
        if subject.branch != student.branch:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{subject.code} belongs to {subject.branch}, but the student is in {student.branch}.",
            )

    teacher_subject_ids = {
        sid for sid in db.scalars(select(Subject.id).where(Subject.teacher_id == teacher.id)).all()
    }
    existing = db.scalars(
        select(StudentSubjectAssignment).where(
            StudentSubjectAssignment.student_id == student.id
        )
    ).all()
    for row in existing:
        # Only manage assignments for subjects this teacher owns; preserve admin/other assignments
        if row.subject_id in teacher_subject_ids:
            db.delete(row)
    db.flush()

    wanted = {s.id for s in valid_subjects}
    for subject in valid_subjects:
        db.add(
            StudentSubjectAssignment(
                student_id=student.id,
                subject_id=subject.id,
                assigned_by_id=teacher.id,
            )
        )
    if student.teacher_id is None:
        student.teacher_id = teacher.id
    db.commit()

    log_audit(
        db,
        action="teacher.student_subjects_assigned",
        actor=teacher,
        target_type="user",
        target_id=student.id,
        details=f"Assigned subjects {sorted(wanted)} to {student.usn or student.email}",
        ip_address=get_client_ip(request),
    )
    return get_student_subjects(student.id, teacher, db)


@router.delete("/students/{student_id}/subjects/{subject_id}")
def remove_student_subject(
    student_id: int,
    subject_id: int,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    student = _get_manageable_student(student_id, teacher, db)
    _get_teacher_subject_or_403(subject_id, teacher, db)
    assignment = db.scalar(
        select(StudentSubjectAssignment).where(
            StudentSubjectAssignment.student_id == student.id,
            StudentSubjectAssignment.subject_id == subject_id,
        )
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    db.delete(assignment)
    db.commit()
    log_audit(
        db,
        action="teacher.student_subject_removed",
        actor=teacher,
        target_type="user",
        target_id=student.id,
        details=f"Removed subject #{subject_id} from {student.usn or student.email}",
        ip_address=get_client_ip(request),
    )
    return {"message": "Subject assignment removed."}


@router.post("/sessions", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def create_session(
    payload: SessionCreateRequest,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    subject = _get_teacher_subject_or_403(payload.subject_id, teacher, db)
    now = utc_now()
    expires = now + timedelta(minutes=payload.duration_minutes)

    sess = AttendanceSession(
        subject_id=subject.id,
        teacher_id=teacher.id,
        title=" ".join(payload.title.strip().split()),
        latitude=payload.latitude,
        longitude=payload.longitude,
        radius_meters=payload.radius_meters,
        duration_minutes=payload.duration_minutes,
        started_at=now,
        expires_at=expires,
        is_active=True,
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)

    log_audit(
        db,
        action="teacher.session_created",
        actor=teacher,
        target_type="session",
        target_id=sess.id,
        details=(
            f"{subject.code} Sem {subject.semester} ({subject.branch}), "
            f"radius={sess.radius_meters}m, duration={sess.duration_minutes}m"
        ),
        ip_address=get_client_ip(request),
    )
    return _serialize_session(sess, db)


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    subject_id: int | None = Query(default=None),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    if not teacher.branch:
        return []
    stmt = (
        select(AttendanceSession)
        .join(Subject, AttendanceSession.subject_id == Subject.id)
        .where(
            Subject.teacher_id == teacher.id,
            Subject.branch == teacher.branch,
            _teacher_subject_condition(teacher, db),
        )
    )
    if subject_id is not None:
        stmt = stmt.where(AttendanceSession.subject_id == subject_id)
    sessions = db.scalars(stmt.order_by(AttendanceSession.started_at.desc()).limit(100)).all()
    return [_serialize_session(s, db) for s in sessions]


@router.post("/sessions/{session_id}/close", response_model=SessionOut)
def close_session(
    session_id: int,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    sess = _get_teacher_session_or_403(session_id, teacher, db)
    sess.is_active = False
    db.commit()
    db.refresh(sess)

    log_audit(
        db,
        action="teacher.session_closed",
        actor=teacher,
        target_type="session",
        target_id=sess.id,
        details="Closed attendance session early",
        ip_address=get_client_ip(request),
    )
    return _serialize_session(sess, db)


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: int,
    request: Request,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    sess = _get_teacher_session_or_403(session_id, teacher, db)
    db.delete(sess)
    db.commit()
    log_audit(
        db,
        action="teacher.session_deleted",
        actor=teacher,
        target_type="session",
        target_id=session_id,
        details="Deleted attendance session",
        ip_address=get_client_ip(request),
    )
    return {"message": "Attendance session deleted."}


@router.get("/sessions/{session_id}/records")
def get_session_records(
    session_id: int,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    sess = _get_teacher_session_or_403(session_id, teacher, db)
    subject = sess.subject

    students = db.scalars(
        select(User)
        .where(
            User.role == "student",
            User.approval_status == "approved",
            User.is_active.is_(True),
            _subject_roster_condition(subject, db),
        )
        .order_by(User.usn.asc())
    ).all()

    records = db.scalars(
        select(AttendanceRecord).where(AttendanceRecord.session_id == sess.id)
    ).all()
    record_by_student = {r.student_id: r for r in records}

    roster = []
    for stu in students:
        rec = record_by_student.get(stu.id)
        if rec:
            roster.append(
                {
                    "student_id": stu.id,
                    "usn": stu.usn,
                    "name": stu.name,
                    "status": "present",
                    "marked_at": rec.marked_at.isoformat() + "Z",
                    "face_confidence": round(rec.face_confidence, 4),
                    "liveness_score": round(rec.liveness_score, 3),
                    "liveness_challenge": rec.liveness_challenge,
                    "gps_distance_meters": round(rec.gps_distance_meters, 2),
                    "gps_accuracy_meters": rec.gps_accuracy_meters,
                }
            )
        else:
            roster.append(
                {
                    "student_id": stu.id,
                    "usn": stu.usn,
                    "name": stu.name,
                    "status": "absent",
                    "marked_at": None,
                    "face_confidence": None,
                    "liveness_score": None,
                    "liveness_challenge": None,
                    "gps_distance_meters": None,
                    "gps_accuracy_meters": None,
                }
            )

    return {
        "session": _serialize_session(sess, db).model_dump(mode="json"),
        "roster": roster,
    }


@router.get("/analytics/percentages")
def get_subject_percentages(
    subject_id: int = Query(...),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    subject = _get_teacher_subject_or_403(subject_id, teacher, db)
    session_ids = list(
        db.scalars(
            select(AttendanceSession.id).where(AttendanceSession.subject_id == subject.id)
        ).all()
    )
    total_sessions = len(session_ids)

    students = db.scalars(
        select(User)
        .where(
            User.role == "student",
            User.approval_status == "approved",
            User.is_active.is_(True),
            _subject_roster_condition(subject, db),
        )
        .order_by(User.usn.asc())
    ).all()

    counts: dict[int, int] = {}
    if session_ids:
        rows = db.execute(
            select(AttendanceRecord.student_id, func.count(AttendanceRecord.id))
            .where(AttendanceRecord.session_id.in_(session_ids))
            .group_by(AttendanceRecord.student_id)
        ).all()
        counts = {sid: int(cnt) for sid, cnt in rows}

    summary = []
    for stu in students:
        attended = counts.get(stu.id, 0)
        pct = round((attended / total_sessions) * 100.0, 2) if total_sessions > 0 else 0.0
        summary.append(
            {
                "student_id": stu.id,
                "usn": stu.usn,
                "name": stu.name,
                "semester": stu.semester,
                "branch": stu.branch,
                "face_enrolled": stu.face_enrolled,
                "attended": attended,
                "total_sessions": total_sessions,
                "percentage": pct,
                "status": "good" if pct >= 75.0 else ("warning" if pct >= 60.0 else "critical"),
            }
        )

    avg_pct = (
        round(sum(item["percentage"] for item in summary) / len(summary), 2) if summary else 0.0
    )
    return {
        "subject": {
            "id": subject.id,
            "code": subject.code,
            "name": subject.name,
            "semester": subject.semester,
            "branch": subject.branch,
            "total_sessions": total_sessions,
            "average_percentage": avg_pct,
        },
        "students": summary,
    }


@router.get("/reports/session/{session_id}.csv")
def download_session_csv(
    session_id: int,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    data = get_session_records(session_id, teacher, db)
    sess = data["session"]
    headers = [
        "Subject Code",
        "Subject Name",
        "Semester",
        "Branch",
        "Session Title",
        "USN",
        "Student Name",
        "Status",
        "Marked At (UTC)",
        "Face Similarity Score",
        "Liveness Score",
        "Liveness Challenge",
        "GPS Distance (m)",
        "GPS Accuracy (m)",
    ]
    rows = [
        [
            sess["subject_code"],
            sess["subject_name"],
            sess["semester"],
            sess["branch"],
            sess["title"],
            item["usn"],
            item["name"],
            item["status"].upper(),
            item["marked_at"] or "",
            item["face_confidence"] if item["face_confidence"] is not None else "",
            item["liveness_score"] if item["liveness_score"] is not None else "",
            item["liveness_challenge"] or "",
            item["gps_distance_meters"] if item["gps_distance_meters"] is not None else "",
            item["gps_accuracy_meters"] if item["gps_accuracy_meters"] is not None else "",
        ]
        for item in data["roster"]
    ]
    csv_content = build_csv_string(headers, rows)
    filename = f"attendance_{sess['subject_code']}_sem{sess['semester']}_{sess['branch']}_session_{session_id}.csv"
    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/reports/subject/{subject_id}.csv")
def download_subject_summary_csv(
    subject_id: int,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    data = get_subject_percentages(subject_id, teacher, db)
    subj = data["subject"]
    headers = [
        "Subject Code",
        "Subject Name",
        "Semester",
        "Branch",
        "USN",
        "Student Name",
        "Sessions Attended",
        "Total Sessions",
        "Attendance Percentage (%)",
        "Eligibility",
    ]
    rows = [
        [
            subj["code"],
            subj["name"],
            subj["semester"],
            subj["branch"],
            item["usn"],
            item["name"],
            item["attended"],
            item["total_sessions"],
            f"{item['percentage']:.2f}",
            "Eligible (>=75%)" if item["percentage"] >= 75.0 else "Shortage (<75%)",
        ]
        for item in data["students"]
    ]
    csv_content = build_csv_string(headers, rows)
    filename = f"attendance_summary_{subj['code']}_sem{subj['semester']}_{subj['branch']}.csv"
    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
