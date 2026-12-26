"""Admin module routes: manage teachers, users, subjects, audit logs & RBAC oversight."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.branches import branch_full_name, normalize_branch
from app.database import get_db
from app.models import (
    AttendanceRecord,
    AttendanceSession,
    AuditLog,
    FaceTemplate,
    Semester,
    StudentSubjectAssignment,
    StudentTeacherRequest,
    Subject,
    TeacherSemester,
    User,
    utc_now,
)
from app.schemas import (
    AdminAssignmentCreate,
    AdminStudentCreateRequest,
    AdminTeacherApprovalRequest,
    ApprovalRequestOut,
    SemesterCreateRequest,
    SemesterOut,
    SemesterUpdateRequest,
    StudentSubjectOut,
    SubjectCreateRequest,
    SubjectOut,
    SubjectUpdateRequest,
    TeacherCreateRequest,
    TeacherUpdateRequest,
    UserOut,
    UserStatusUpdateRequest,
)
from app.security import get_client_ip, hash_password, log_audit, require_admin
from app.semesters import (
    assert_semester_deletable,
    prune_student_assignments_for_semester_change,
    require_active_semester,
    require_teacher_semester_assignment,
    semester_usage,
    sync_teacher_semesters,
    teacher_semester_numbers,
)
from app.services.face_engine import face_engine

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def _serialize_user(user: User, db: Session, include_semesters: bool = False) -> UserOut:
    data = UserOut.model_validate(user)
    if include_semesters and user.role == "teacher":
        data.semester_ids = teacher_semester_numbers(user, db) or []
    return data


# ---------------- Semesters Management ----------------

def _serialize_semester(semester: Semester, db: Session) -> SemesterOut:
    return SemesterOut(
        id=semester.id,
        number=semester.number,
        name=semester.name,
        is_active=semester.is_active,
        usage=semester_usage(semester.number, db),
        created_at=semester.created_at,
        updated_at=semester.updated_at,
    )


@router.get("/semesters", response_model=list[SemesterOut])
def list_semesters(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    semesters = db.scalars(select(Semester).order_by(Semester.number.asc())).all()
    return [_serialize_semester(s, db) for s in semesters]


@router.post("/semesters", response_model=SemesterOut, status_code=status.HTTP_201_CREATED)
def create_semester(
    payload: SemesterCreateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.scalar(select(Semester).where(Semester.number == payload.number)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Semester {payload.number} already exists.",
        )
    semester = Semester(
        number=payload.number,
        name=payload.name or f"Semester {payload.number}",
        is_active=payload.is_active,
    )
    db.add(semester)
    db.commit()
    db.refresh(semester)
    log_audit(
        db,
        action="admin.semester_created",
        actor=admin,
        target_type="semester",
        target_id=semester.id,
        details=f"Created {semester.name} (active={semester.is_active})",
        ip_address=get_client_ip(request),
    )
    return _serialize_semester(semester, db)


@router.patch("/semesters/{semester_id}", response_model=SemesterOut)
def update_semester(
    semester_id: int,
    payload: SemesterUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    semester = db.get(Semester, semester_id)
    if not semester:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Semester not found.")
    changes = []
    if payload.name is not None:
        semester.name = payload.name
        changes.append(f"name={semester.name}")
    if payload.is_active is not None:
        semester.is_active = payload.is_active
        changes.append(f"active={semester.is_active}")
    if changes:
        db.commit()
        db.refresh(semester)
        log_audit(
            db,
            action="admin.semester_updated",
            actor=admin,
            target_type="semester",
            target_id=semester.id,
            details=f"Updated Sem {semester.number}: {', '.join(changes)}",
            ip_address=get_client_ip(request),
        )
    return _serialize_semester(semester, db)


@router.delete("/semesters/{semester_id}")
def delete_semester(
    semester_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    semester = db.get(Semester, semester_id)
    if not semester:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Semester not found.")
    assert_semester_deletable(semester.number, db)
    number, name = semester.number, semester.name
    db.delete(semester)
    db.commit()
    log_audit(
        db,
        action="admin.semester_deleted",
        actor=admin,
        target_type="semester",
        target_id=semester_id,
        details=f"Deleted {name} (Sem {number})",
        ip_address=get_client_ip(request),
    )
    return {"message": f"Semester {number} deleted successfully."}


@router.get("/overview")
def admin_overview(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    now = utc_now()
    teachers_count = db.scalar(select(func.count(User.id)).where(User.role == "teacher")) or 0
    students_count = db.scalar(select(func.count(User.id)).where(User.role == "student")) or 0
    pending_students = (
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "student", User.approval_status == "pending"
            )
        )
        or 0
    )
    pending_teachers = (
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "teacher", User.approval_status == "pending"
            )
        )
        or 0
    )
    enrolled_students = (
        db.scalar(
            select(func.count(User.id)).where(User.role == "student", User.face_enrolled.is_(True))
        )
        or 0
    )
    subjects_count = db.scalar(select(func.count(Subject.id))) or 0
    total_sessions = db.scalar(select(func.count(AttendanceSession.id))) or 0
    active_sessions = (
        db.scalar(
            select(func.count(AttendanceSession.id)).where(
                AttendanceSession.is_active.is_(True), AttendanceSession.expires_at > now
            )
        )
        or 0
    )
    total_records = db.scalar(select(func.count(AttendanceRecord.id))) or 0

    logs = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(15)).all()
    recent_logs = [
        {
            "id": l.id,
            "actor_role": l.actor_role,
            "action": l.action,
            "target_type": l.target_type,
            "target_id": l.target_id,
            "details": l.details,
            "ip_address": l.ip_address,
            "created_at": l.created_at.isoformat() + "Z",
        }
        for l in logs
    ]

    return {
        "metrics": {
            "teachers": teachers_count,
            "pending_teachers": pending_teachers,
            "students": students_count,
            "pending_students": pending_students,
            "enrolled_students": enrolled_students,
            "subjects": subjects_count,
            "total_sessions": total_sessions,
            "active_sessions": active_sessions,
            "total_attendance_records": total_records,
        },
        "ai_engine": face_engine.get_status(),
        "recent_audit_logs": recent_logs,
    }


# ---------------- Teachers CRUD ----------------

@router.get("/teachers", response_model=list[UserOut])
def list_teachers(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    teachers = db.scalars(
        select(User).where(User.role == "teacher").order_by(User.created_at.desc())
    ).all()
    return [_serialize_user(t, db, include_semesters=True) for t in teachers]


@router.post("/teachers", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_teacher(
    payload: TeacherCreateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.scalar(select(User).where(User.email == payload.email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
        )

    teacher = User(
        role="teacher",
        name=" ".join(payload.name.strip().split()),
        email=payload.email,
        password_hash=hash_password(payload.password),
        branch=payload.branch,
        department=branch_full_name(payload.branch),
        approval_status="approved",
        is_active=True,
    )
    db.add(teacher)
    db.flush()
    sync_teacher_semesters(teacher, payload.semester_ids, db)
    db.commit()
    db.refresh(teacher)
    assigned = teacher_semester_numbers(teacher, db) or []
    log_audit(
        db,
        action="admin.teacher_created",
        actor=admin,
        target_type="user",
        target_id=teacher.id,
        details=(
            f"Created teacher {teacher.email} ({teacher.branch}) "
            f"semesters={','.join(str(s) for s in assigned) or 'all'}"
        ),
        ip_address=get_client_ip(request),
    )
    return _serialize_user(teacher, db, include_semesters=True)


def _require_approved_teacher(target_id: int | None, db: Session) -> None:
    if target_id is None:
        return
    teacher = db.get(User, target_id)
    if not teacher or teacher.role != "teacher" or teacher.approval_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned teacher must be an admin-approved, active teacher account.",
        )


@router.post("/teachers/{teacher_id}/approval", response_model=UserOut)
def decide_teacher_registration(
    teacher_id: int,
    payload: AdminTeacherApprovalRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Approve or reject a teacher application submitted via /teacher-register."""
    teacher = db.get(User, teacher_id)
    if not teacher or teacher.role != "teacher":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher not found.")
    if teacher.approval_status == "approved" and payload.approval_status == "rejected":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Use the deactivate option to disable an approved teacher instead.",
        )

    teacher.approval_status = payload.approval_status
    teacher.is_active = payload.approval_status == "approved"
    db.commit()
    db.refresh(teacher)
    log_audit(
        db,
        action=f"admin.teacher_registration_{payload.approval_status}",
        actor=admin,
        target_type="user",
        target_id=teacher.id,
        details=f"Teacher application {teacher.email} ({teacher.branch}) {payload.approval_status}",
        ip_address=get_client_ip(request),
    )
    return UserOut.model_validate(teacher)


@router.patch("/teachers/{teacher_id}", response_model=UserOut)
def update_teacher(
    teacher_id: int,
    payload: TeacherUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    teacher = db.get(User, teacher_id)
    if not teacher or teacher.role != "teacher":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher not found.")

    if payload.email and payload.email != teacher.email:
        if db.scalar(select(User).where(User.email == payload.email)):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Email is already in use."
            )
        teacher.email = payload.email

    if payload.name is not None:
        teacher.name = " ".join(payload.name.strip().split())
    if payload.branch is not None:
        teacher.branch = payload.branch
        teacher.department = branch_full_name(payload.branch)
    if payload.is_active is not None:
        teacher.is_active = payload.is_active
    if payload.new_password:
        teacher.password_hash = hash_password(payload.new_password)
    if payload.semester_ids is not None:
        sync_teacher_semesters(teacher, payload.semester_ids, db)

    db.commit()
    db.refresh(teacher)
    assigned = teacher_semester_numbers(teacher, db) or []
    log_audit(
        db,
        action="admin.teacher_updated",
        actor=admin,
        target_type="user",
        target_id=teacher.id,
        details=(
            f"Updated teacher {teacher.email} ({teacher.branch or 'unassigned'}) "
            f"semesters={','.join(str(s) for s in assigned) or 'all'}"
        ),
        ip_address=get_client_ip(request),
    )
    return _serialize_user(teacher, db, include_semesters=True)


@router.delete("/teachers/{teacher_id}")
def delete_teacher(
    teacher_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    teacher = db.get(User, teacher_id)
    if not teacher or teacher.role != "teacher":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher not found.")
    email = teacher.email
    db.delete(teacher)
    db.commit()
    log_audit(
        db,
        action="admin.teacher_deleted",
        actor=admin,
        target_type="user",
        target_id=teacher_id,
        details=f"Deleted teacher {email}",
        ip_address=get_client_ip(request),
    )
    return {"message": "Teacher account deleted."}


# ---------------- Users Management ----------------

@router.get("/users", response_model=list[UserOut])
def list_users(
    role: str | None = Query(default=None),
    approval_status: str | None = Query(default=None),
    semester: int | None = Query(default=None, ge=1, le=8),
    branch: str | None = Query(default=None),
    q: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(User)
    if role:
        stmt = stmt.where(User.role == role.lower())
    if approval_status:
        stmt = stmt.where(User.approval_status == approval_status.lower())
    if semester is not None:
        stmt = stmt.where(User.semester == semester)
    if branch:
        try:
            stmt = stmt.where(User.branch == normalize_branch(branch))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.name.ilike(like), User.email.ilike(like), User.usn.ilike(like)))
    users = db.scalars(stmt.order_by(User.created_at.desc()).limit(250)).all()
    return [_serialize_user(u, db, include_semesters=True) for u in users]


@router.post("/students", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_student(
    payload: AdminStudentCreateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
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

    student = User(
        role="student",
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        usn=payload.usn,
        semester=payload.semester,
        branch=payload.branch,
        department=branch_full_name(payload.branch),
        approval_status=payload.approval_status,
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
        action="admin.student_created",
        actor=admin,
        target_type="user",
        target_id=student.id,
        details=f"Created student {student.usn}, Sem {student.semester} ({student.branch}), status={student.approval_status}",
        ip_address=get_client_ip(request),
    )
    return UserOut.model_validate(student)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user_status(
    user_id: int,
    payload: UserStatusUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if user.id == admin.id and payload.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own admin account.",
        )

    changes = []
    if payload.name is not None:
        user.name = " ".join(payload.name.strip().split())
        changes.append("name updated")
    if payload.branch is not None:
        user.branch = payload.branch
        user.department = branch_full_name(payload.branch)
        changes.append(f"branch={payload.branch}")
    if payload.semester is not None and user.role == "student":
        require_active_semester(payload.semester, db)
        user.semester = payload.semester
        changes.append(f"semester={payload.semester}")
        pruned = prune_student_assignments_for_semester_change(user.id, payload.semester, db)
        if pruned:
            changes.append(f"removed {pruned} outdated subject assignments")
    if payload.is_active is not None:
        user.is_active = payload.is_active
        changes.append(f"is_active={payload.is_active}")
    if payload.approval_status is not None:
        user.approval_status = payload.approval_status
        changes.append(f"approval_status={payload.approval_status}")
        if user.role == "teacher":
            user.is_active = payload.approval_status == "approved"
            changes.append(f"is_active={user.is_active}")

    db.commit()
    db.refresh(user)
    log_audit(
        db,
        action="admin.user_status_updated",
        actor=admin,
        target_type="user",
        target_id=user.id,
        details=", ".join(changes) or "No changes",
        ip_address=get_client_ip(request),
    )
    return UserOut.model_validate(user)


@router.post("/users/{user_id}/reset-face")
def reset_student_biometrics(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user or user.role != "student":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")

    template = db.scalar(select(FaceTemplate).where(FaceTemplate.student_id == user.id))
    if template:
        db.delete(template)
    user.face_enrolled = False
    user.face_samples_count = 0
    user.biometric_consent_at = None
    db.commit()

    log_audit(
        db,
        action="admin.biometric_reset",
        actor=admin,
        target_type="user",
        target_id=user.id,
        details=f"Cleared face template for {user.usn or user.email}",
        ip_address=get_client_ip(request),
    )
    return {"message": f"Biometric enrollment reset for {user.name}. Student may re-enroll."}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if user.id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own admin account.",
        )

    label = f"{user.role}:{user.email}"
    db.delete(user)
    db.commit()
    log_audit(
        db,
        action="admin.user_deleted",
        actor=admin,
        target_type="user",
        target_id=user_id,
        details=f"Deleted {label}",
        ip_address=get_client_ip(request),
    )
    return {"message": "User deleted successfully."}


# ---------------- Subjects CRUD ----------------

def _serialize_subject(subject: Subject, db: Session) -> SubjectOut:
    sessions_count = (
        db.scalar(
            select(func.count(AttendanceSession.id)).where(
                AttendanceSession.subject_id == subject.id
            )
        )
        or 0
    )
    return SubjectOut(
        id=subject.id,
        code=subject.code,
        name=subject.name,
        semester=subject.semester,
        branch=subject.branch,
        teacher_id=subject.teacher_id,
        teacher_name=subject.teacher.name if subject.teacher else None,
        sessions_count=sessions_count,
        created_at=subject.created_at,
    )


@router.get("/subjects", response_model=list[SubjectOut])
def list_subjects(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    subjects = db.scalars(
        select(Subject).order_by(Subject.branch.asc(), Subject.semester.asc(), Subject.code.asc())
    ).all()
    return [_serialize_subject(s, db) for s in subjects]


@router.post("/subjects", response_model=SubjectOut, status_code=status.HTTP_201_CREATED)
def create_subject(
    payload: SubjectCreateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_approved_teacher(payload.teacher_id, db)
    require_active_semester(payload.semester, db)
    if payload.teacher_id is not None:
        teacher = db.get(User, payload.teacher_id)
        require_teacher_semester_assignment(teacher, payload.semester, db)

    subject = Subject(
        code=payload.code,
        name=" ".join(payload.name.strip().split()),
        semester=payload.semester,
        branch=payload.branch,
        teacher_id=payload.teacher_id,
    )
    db.add(subject)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subject {payload.code} already exists for Sem {payload.semester} ({payload.branch}).",
        ) from exc
    db.refresh(subject)
    log_audit(
        db,
        action="admin.subject_created",
        actor=admin,
        target_type="subject",
        target_id=subject.id,
        details=f"{subject.code} ({subject.name}) Sem {subject.semester} {subject.branch}",
        ip_address=get_client_ip(request),
    )
    return _serialize_subject(subject, db)


@router.patch("/subjects/{subject_id}", response_model=SubjectOut)
def update_subject(
    subject_id: int,
    payload: SubjectUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found.")

    if payload.code is not None:
        subject.code = payload.code
    if payload.name is not None:
        subject.name = " ".join(payload.name.strip().split())
    if payload.semester is not None:
        require_active_semester(payload.semester, db)
        subject.semester = payload.semester
    if payload.branch is not None:
        subject.branch = payload.branch
    if "teacher_id" in payload.model_fields_set:
        _require_approved_teacher(payload.teacher_id, db)
        subject.teacher_id = payload.teacher_id
    effective_teacher_id = subject.teacher_id
    if effective_teacher_id is not None:
        require_teacher_semester_assignment(
            db.get(User, effective_teacher_id), subject.semester, db
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another subject with this code, semester, and branch already exists.",
        ) from exc
    db.refresh(subject)
    log_audit(
        db,
        action="admin.subject_updated",
        actor=admin,
        target_type="subject",
        target_id=subject.id,
        details=f"Updated {subject.code} ({subject.branch})",
        ip_address=get_client_ip(request),
    )
    return _serialize_subject(subject, db)


@router.delete("/subjects/{subject_id}")
def delete_subject(
    subject_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found.")
    label = f"{subject.code} Sem {subject.semester} ({subject.branch})"
    db.delete(subject)
    db.commit()
    log_audit(
        db,
        action="admin.subject_deleted",
        actor=admin,
        target_type="subject",
        target_id=subject_id,
        details=f"Deleted subject {label}",
        ip_address=get_client_ip(request),
    )
    return {"message": "Subject deleted successfully."}


# ---------------- Approval Requests & Subject Assignments Oversight ----------------

def _serialize_request(req: StudentTeacherRequest, db: Session) -> ApprovalRequestOut:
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


@router.get("/approval-requests", response_model=list[ApprovalRequestOut])
def list_all_approval_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(StudentTeacherRequest)
    if status_filter:
        stmt = stmt.where(StudentTeacherRequest.status == status_filter.lower())
    reqs = db.scalars(
        stmt.order_by(StudentTeacherRequest.created_at.desc(), StudentTeacherRequest.id.desc()).limit(300)
    ).all()
    return [_serialize_request(r, db) for r in reqs]


@router.get("/assignments")
def list_all_assignments(
    student_id: int | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(StudentSubjectAssignment)
    if student_id is not None:
        stmt = stmt.where(StudentSubjectAssignment.student_id == student_id)
    rows = db.scalars(stmt.order_by(StudentSubjectAssignment.created_at.desc()).limit(500)).all()
    result = []
    for row in rows:
        subject = db.get(Subject, row.subject_id)
        student = db.get(User, row.student_id)
        if subject:
            result.append(
                {
                    "student_id": row.student_id,
                    "student_name": student.name if student else None,
                    "student_usn": student.usn if student else None,
                    "subject_id": subject.id,
                    "code": subject.code,
                    "name": subject.name,
                    "semester": subject.semester,
                    "branch": subject.branch,
                    "teacher_name": subject.teacher.name if subject.teacher else None,
                    "created_at": row.created_at.isoformat() + "Z",
                }
            )
    return result


@router.post("/assignments", response_model=StudentSubjectOut, status_code=status.HTTP_201_CREATED)
def assign_subject_to_student(
    payload: AdminAssignmentCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    student = db.get(User, payload.student_id)
    if not student or student.role != "student":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    if student.approval_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only approved students can be assigned subjects.",
        )
    subject = db.get(Subject, payload.subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found.")
    if subject.semester != student.semester:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Subject {subject.code} belongs to Semester {subject.semester}, "
                f"but this student is in Semester {student.semester}."
            ),
        )

    existing = db.scalar(
        select(StudentSubjectAssignment).where(
            StudentSubjectAssignment.student_id == student.id,
            StudentSubjectAssignment.subject_id == subject.id,
        )
    )
    if not existing:
        db.add(
            StudentSubjectAssignment(
                student_id=student.id,
                subject_id=subject.id,
                assigned_by_id=admin.id,
            )
        )
        db.commit()
        log_audit(
            db,
            action="admin.subject_assigned",
            actor=admin,
            target_type="user",
            target_id=student.id,
            details=f"Assigned {subject.code} Sem {subject.semester} ({subject.branch}) to {student.usn or student.email}",
            ip_address=get_client_ip(request),
        )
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


@router.delete("/assignments/{student_id}/{subject_id}")
def remove_student_assignment(
    student_id: int,
    subject_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    assignment = db.scalar(
        select(StudentSubjectAssignment).where(
            StudentSubjectAssignment.student_id == student_id,
            StudentSubjectAssignment.subject_id == subject_id,
        )
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    db.delete(assignment)
    db.commit()
    log_audit(
        db,
        action="admin.subject_assignment_removed",
        actor=admin,
        target_type="user",
        target_id=student_id,
        details=f"Removed subject #{subject_id}",
        ip_address=get_client_ip(request),
    )
    return {"message": "Subject assignment removed."}


@router.get("/audit-logs")
def list_audit_logs(
    limit: int = Query(default=100, ge=10, le=500),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    logs = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": l.id,
            "actor_id": l.actor_id,
            "actor_role": l.actor_role,
            "action": l.action,
            "target_type": l.target_type,
            "target_id": l.target_id,
            "details": l.details,
            "ip_address": l.ip_address,
            "created_at": l.created_at.isoformat() + "Z",
        }
        for l in logs
    ]
