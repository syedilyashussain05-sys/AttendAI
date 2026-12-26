"""Student module routes: face enrollment, live GPS + liveness + AI face verification, history."""

from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import (
    AttendanceRecord,
    AttendanceSession,
    FaceTemplate,
    LivenessChallenge,
    StudentSubjectAssignment,
    StudentTeacherRequest,
    Subject,
    User,
    utc_now,
)
from app.schemas import (
    ApprovalRequestCreate,
    ApprovalRequestOut,
    AttendanceMarkRequest,
    ChallengeRequest,
    ChallengeResponse,
    FaceEnrollRequest,
    GpsPreviewRequest,
    StudentSubjectOut,
    TeacherDirectoryOut,
    TeacherDirectorySubjectOut,
)
from app.security import (
    decrypt_biometric_json,
    encrypt_biometric_json,
    get_client_ip,
    log_audit,
    rate_limiter,
    require_student,
)
from app.semesters import teacher_can_teach_semester, teacher_semester_numbers
from app.services.face_engine import MODEL_NAME, FaceEngineError, face_engine
from app.services.geo import verify_location
from app.services.liveness import pick_random_challenge, verify_liveness_burst

router = APIRouter(prefix="/api/student", tags=["Student"])


def _require_approved_student(student: User) -> None:
    if student.approval_status == "pending":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is pending approval from a teacher or administrator.",
        )
    if student.approval_status == "rejected":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your registration was rejected. Contact your teacher or administrator.",
        )


def _assigned_subject_ids(student: User, db: Session) -> list[int] | None:
    """Return explicit subject assignments, or None for legacy branch/semester fallback."""
    ids = list(
        db.scalars(
            select(StudentSubjectAssignment.subject_id).where(
                StudentSubjectAssignment.student_id == student.id
            )
        ).all()
    )
    return ids or None


def _subject_scope_condition(student: User, db: Session):
    """Scope subjects to explicit assignments when present, else branch + semester."""
    assigned = _assigned_subject_ids(student, db)
    if assigned is not None:
        return Subject.id.in_(assigned)
    return and_(Subject.semester == student.semester, Subject.branch == student.branch)


def _latest_request_summary(student: User, db: Session) -> dict | None:
    req = db.scalar(
        select(StudentTeacherRequest)
        .where(StudentTeacherRequest.student_id == student.id)
        .order_by(StudentTeacherRequest.created_at.desc(), StudentTeacherRequest.id.desc())
        .limit(1)
    )
    if not req:
        return None
    teacher = db.get(User, req.teacher_id)
    return {
        "id": req.id,
        "status": req.status,
        "teacher_id": req.teacher_id,
        "teacher_name": teacher.name if teacher else None,
        "teacher_branch": teacher.branch if teacher else None,
        "message": req.message,
        "created_at": req.created_at.isoformat() + "Z",
        "decided_at": req.decided_at.isoformat() + "Z" if req.decided_at else None,
    }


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


def _get_open_session_for_student(session_id: int, student: User, db: Session) -> AttendanceSession:
    _require_approved_student(student)
    sess = db.get(AttendanceSession, session_id)
    if not sess:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attendance session not found.")
    assigned = _assigned_subject_ids(student, db)
    if assigned is not None:
        if sess.subject_id not in assigned:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This subject is not assigned to you. Ask your teacher to assign it first.",
            )
    elif sess.subject.semester != student.semester or sess.subject.branch != student.branch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This attendance session is not assigned to your branch and semester.",
        )
    now = utc_now()
    if not sess.is_active or sess.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This attendance session has already closed or expired.",
        )
    return sess


@router.get("/overview")
def student_overview(
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    now = utc_now()
    scope = _subject_scope_condition(student, db)
    can_view_sessions = student.approval_status == "approved"
    active_sessions = (
        db.scalar(
            select(func.count(AttendanceSession.id))
            .join(Subject, AttendanceSession.subject_id == Subject.id)
            .where(
                scope,
                AttendanceSession.is_active.is_(True),
                AttendanceSession.expires_at > now,
            )
        )
        or 0
    ) if can_view_sessions else 0

    total_sessions = (
        db.scalar(
            select(func.count(AttendanceSession.id))
            .join(Subject, AttendanceSession.subject_id == Subject.id)
            .where(scope)
        )
        or 0
    )
    attended_sessions = (
        db.scalar(
            select(func.count(AttendanceRecord.id)).where(AttendanceRecord.student_id == student.id)
        )
        or 0
    )
    overall_pct = (
        round((attended_sessions / total_sessions) * 100.0, 1) if total_sessions > 0 else 0.0
    )

    return {
        "student": {
            "id": student.id,
            "name": student.name,
            "usn": student.usn,
            "email": student.email,
            "semester": student.semester,
            "branch": student.branch,
            "department": student.department,
            "approval_status": student.approval_status,
            "teacher_id": student.teacher_id,
            "teacher_name": (
                db.get(User, student.teacher_id).name if student.teacher_id else None
            ),
            "face_enrolled": student.face_enrolled,
            "face_samples_count": student.face_samples_count,
            "biometric_consent_at": (
                student.biometric_consent_at.isoformat() + "Z"
                if student.biometric_consent_at
                else None
            ),
        },
        "metrics": {
            "active_sessions": active_sessions,
            "attended_sessions": attended_sessions,
            "total_sessions": total_sessions,
            "overall_percentage": overall_pct,
        },
        "latest_approval_request": _latest_request_summary(student, db),
        "ai_engine": face_engine.get_status(),
        "min_enrollment_samples": get_settings().min_enrollment_samples,
    }


# ---------------- Teacher Directory & Approval Requests ----------------

@router.get("/teachers", response_model=list[TeacherDirectoryOut])
def list_approved_teachers(
    q: str | None = Query(default=None),
    branch: str | None = Query(default=None),
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    """Directory of registered, admin-approved teachers with their assigned subjects."""
    stmt = select(User).where(
        User.role == "teacher",
        User.approval_status == "approved",
        User.is_active.is_(True),
    )
    if branch:
        stmt = stmt.where(User.branch == branch)
    teachers = db.scalars(stmt.order_by(User.name.asc())).all()

    result: list[TeacherDirectoryOut] = []
    for teacher in teachers:
        subjects = db.scalars(
            select(Subject)
            .where(Subject.teacher_id == teacher.id)
            .order_by(Subject.branch.asc(), Subject.semester.asc(), Subject.code.asc())
        ).all()
        subject_out = [
            TeacherDirectorySubjectOut(
                id=s.id, code=s.code, name=s.name, semester=s.semester, branch=s.branch
            )
            for s in subjects
        ]
        if q:
            needle = q.strip().lower()
            if not any(
                needle in f"{s.code} {s.name} {s.branch}".lower() for s in subject_out
            ) and needle not in f"{teacher.name} {teacher.email} {teacher.department or ''} {teacher.branch or ''}".lower():
                continue
        result.append(
            TeacherDirectoryOut(
                id=teacher.id,
                name=teacher.name,
                email=teacher.email,
                branch=teacher.branch,
                department=teacher.department,
                subjects=subject_out,
            )
        )
    return result


@router.get("/approval-requests", response_model=list[ApprovalRequestOut])
def list_own_approval_requests(
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    requests = db.scalars(
        select(StudentTeacherRequest)
        .where(StudentTeacherRequest.student_id == student.id)
        .order_by(StudentTeacherRequest.created_at.desc(), StudentTeacherRequest.id.desc())
    ).all()
    return [_serialize_request(r, db) for r in requests]


@router.post("/approval-requests", response_model=ApprovalRequestOut, status_code=status.HTTP_201_CREATED)
def create_approval_request(
    payload: ApprovalRequestCreate,
    request: Request,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    """Send an approval request to a selected, admin-approved teacher."""
    ip = get_client_ip(request)
    rate_limiter.check(f"approval_request:{student.id}", max_requests=10, window_seconds=300)

    if student.approval_status == "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your account is already approved. No approval request is needed.",
        )
    if not student.branch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your account has no assigned branch. Contact an administrator first.",
        )

    teacher = db.get(User, payload.teacher_id)
    if not teacher or teacher.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected teacher does not exist.",
        )
    if teacher.approval_status != "approved" or not teacher.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected teacher is not approved by the administrator.",
        )
    if teacher.branch != student.branch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Please select a teacher from your assigned branch ({student.branch}).",
        )

    existing = db.scalar(
        select(StudentTeacherRequest).where(
            StudentTeacherRequest.student_id == student.id,
            StudentTeacherRequest.teacher_id == teacher.id,
        )
    )
    if existing and existing.status == "cancelled":
        db.delete(existing)
        db.flush()
        existing = None
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You have already sent an approval request to {teacher.name} ({existing.status}).",
        )

    pending_any = db.scalar(
        select(StudentTeacherRequest).where(
            StudentTeacherRequest.student_id == student.id,
            StudentTeacherRequest.status == "pending",
        )
    )
    if pending_any:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a pending approval request. Wait for a decision or cancel it first.",
        )

    approval_request = StudentTeacherRequest(
        student_id=student.id,
        teacher_id=teacher.id,
        status="pending",
        message=payload.message,
    )
    db.add(approval_request)
    if student.approval_status == "rejected":
        student.approval_status = "pending"
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate approval request prevented. You already requested this teacher.",
        ) from exc
    db.refresh(approval_request)

    log_audit(
        db,
        action="student.approval_requested",
        actor=student,
        target_type="teacher",
        target_id=teacher.id,
        details=f"USN {student.usn} requested approval from {teacher.name} ({teacher.branch})",
        ip_address=ip,
    )
    return _serialize_request(approval_request, db)


@router.post("/approval-requests/{request_id}/cancel")
def cancel_approval_request(
    request_id: int,
    request: Request,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    approval_request = db.get(StudentTeacherRequest, request_id)
    if not approval_request or approval_request.student_id != student.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found.")
    if approval_request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only pending requests can be cancelled.",
        )
    approval_request.status = "cancelled"
    approval_request.decided_at = utc_now()
    db.commit()
    log_audit(
        db,
        action="student.approval_request_cancelled",
        actor=student,
        target_type="request",
        target_id=request_id,
        ip_address=get_client_ip(request),
    )
    return {"message": "Approval request cancelled. You may now select another teacher."}


@router.get("/subjects", response_model=list[StudentSubjectOut])
def list_student_subjects(
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    """Assigned subjects visible on the student dashboard."""
    if student.approval_status != "approved":
        return []
    explicit = _assigned_subject_ids(student, db)
    subjects = db.scalars(
        select(Subject).where(_subject_scope_condition(student, db)).order_by(Subject.code.asc())
    ).all()
    return [
        StudentSubjectOut(
            id=s.id,
            code=s.code,
            name=s.name,
            semester=s.semester,
            branch=s.branch,
            teacher_id=s.teacher_id,
            teacher_name=s.teacher.name if s.teacher else None,
            assigned=explicit is not None,
        )
        for s in subjects
    ]


@router.post("/face/enroll")
def enroll_face(
    payload: FaceEnrollRequest,
    request: Request,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    _require_approved_student(student)
    rate_limiter.check(f"enroll:{student.id}", max_requests=12, window_seconds=300)

    if not payload.consent_accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must accept the biometric privacy consent before enrolling your face.",
        )

    settings = get_settings()
    try:
        centroid, samples, stats = face_engine.build_enrollment_template(
            payload.frames, min_samples=settings.min_enrollment_samples
        )
    except FaceEngineError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    encrypted_centroid = encrypt_biometric_json(centroid)
    encrypted_samples = encrypt_biometric_json(samples)

    existing = db.scalar(select(FaceTemplate).where(FaceTemplate.student_id == student.id))
    if existing:
        existing.model_name = MODEL_NAME
        existing.embedding_dim = stats["embedding_dim"]
        existing.encrypted_centroid = encrypted_centroid
        existing.encrypted_samples = encrypted_samples
        existing.sample_count = stats["accepted_samples"]
    else:
        db.add(
            FaceTemplate(
                student_id=student.id,
                model_name=MODEL_NAME,
                embedding_dim=stats["embedding_dim"],
                encrypted_centroid=encrypted_centroid,
                encrypted_samples=encrypted_samples,
                sample_count=stats["accepted_samples"],
            )
        )

    student.face_enrolled = True
    student.face_samples_count = stats["accepted_samples"]
    student.biometric_consent_at = utc_now()
    db.commit()

    log_audit(
        db,
        action="student.face_enrolled",
        actor=student,
        target_type="user",
        target_id=student.id,
        details=f"Enrolled {stats['accepted_samples']} encrypted samples (model={MODEL_NAME})",
        ip_address=get_client_ip(request),
    )

    return {
        "message": (
            f"Face enrolled securely with {stats['accepted_samples']} verified samples. "
            "Raw images were discarded immediately after extracting encrypted embeddings."
        ),
        "stats": stats,
    }


@router.delete("/face/enroll")
def delete_own_face_template(
    request: Request,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    template = db.scalar(select(FaceTemplate).where(FaceTemplate.student_id == student.id))
    if template:
        db.delete(template)
    student.face_enrolled = False
    student.face_samples_count = 0
    student.biometric_consent_at = None
    db.commit()

    log_audit(
        db,
        action="student.face_deleted",
        actor=student,
        target_type="user",
        target_id=student.id,
        details="Student exercised biometric erasure right",
        ip_address=get_client_ip(request),
    )
    return {"message": "Your encrypted facial template has been permanently deleted."}


@router.get("/sessions/active")
def list_active_sessions(
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    if student.approval_status != "approved":
        return []
    now = utc_now()
    sessions = db.scalars(
        select(AttendanceSession)
        .join(Subject, AttendanceSession.subject_id == Subject.id)
        .where(
            _subject_scope_condition(student, db),
            AttendanceSession.is_active.is_(True),
            AttendanceSession.expires_at > now,
        )
        .order_by(AttendanceSession.started_at.desc())
    ).all()

    marked_ids = set(
        db.scalars(
            select(AttendanceRecord.session_id).where(AttendanceRecord.student_id == student.id)
        ).all()
    )

    result = []
    for sess in sessions:
        subj = sess.subject
        remaining = max(0, int((sess.expires_at - now).total_seconds()))
        result.append(
            {
                "id": sess.id,
                "subject_id": subj.id,
                "subject_code": subj.code,
                "subject_name": subj.name,
                "teacher_name": subj.teacher.name if subj.teacher else "Faculty",
                "title": sess.title,
                "radius_meters": sess.radius_meters,
                "duration_minutes": sess.duration_minutes,
                "started_at": sess.started_at.isoformat() + "Z",
                "expires_at": sess.expires_at.isoformat() + "Z",
                "remaining_seconds": remaining,
                "already_marked": sess.id in marked_ids,
            }
        )
    return result


@router.post("/gps/preview")
def preview_gps(
    payload: GpsPreviewRequest,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    _require_approved_student(student)
    sess = _get_open_session_for_student(payload.session_id, student, db)
    geo = verify_location(
        classroom_lat=sess.latitude,
        classroom_lng=sess.longitude,
        permitted_radius_meters=sess.radius_meters,
        student_lat=payload.latitude,
        student_lng=payload.longitude,
        accuracy_meters=payload.accuracy_meters,
    )
    return {
        "within_radius": geo.within_radius,
        "distance_meters": geo.distance_meters,
        "permitted_radius_meters": geo.permitted_radius_meters,
        "accuracy_meters": geo.accuracy_meters,
        "accuracy_acceptable": geo.accuracy_acceptable,
        "message": geo.message,
    }


@router.post("/attendance/challenge", response_model=ChallengeResponse)
def issue_liveness_challenge(
    payload: ChallengeRequest,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    _require_approved_student(student)
    if not student.face_enrolled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enroll your face before marking attendance.",
        )

    sess = _get_open_session_for_student(payload.session_id, student, db)
    duplicate = db.scalar(
        select(AttendanceRecord).where(
            AttendanceRecord.session_id == sess.id,
            AttendanceRecord.student_id == student.id,
        )
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your attendance for this session has already been marked.",
        )

    settings = get_settings()
    challenge_type, prompt_text = pick_random_challenge()
    nonce = secrets.token_urlsafe(32)
    expires_at = utc_now() + timedelta(seconds=settings.liveness_challenge_ttl_seconds)

    challenge = LivenessChallenge(
        nonce=nonce,
        student_id=student.id,
        session_id=sess.id,
        challenge_type=challenge_type,
        prompt_text=prompt_text,
        expires_at=expires_at,
        used=False,
    )
    db.add(challenge)
    db.commit()

    return ChallengeResponse(
        nonce=nonce,
        challenge_type=challenge_type,
        prompt_text=prompt_text,
        expires_at=expires_at,
        ttl_seconds=settings.liveness_challenge_ttl_seconds,
        min_frames=settings.liveness_min_frames,
    )


@router.post("/attendance/mark")
def mark_attendance(
    payload: AttendanceMarkRequest,
    request: Request,
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    rate_limiter.check(f"mark:{student.id}", max_requests=20, window_seconds=300)

    # 1. Approval & biometric enrollment check
    _require_approved_student(student)
    if not student.face_enrolled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Face enrollment is required before marking attendance.",
        )

    template = db.scalar(select(FaceTemplate).where(FaceTemplate.student_id == student.id))
    if not template:
        student.face_enrolled = False
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Stored face template not found. Please re-enroll your face.",
        )

    # 2. Session openness & duplicate check
    sess = _get_open_session_for_student(payload.session_id, student, db)
    existing = db.scalar(
        select(AttendanceRecord).where(
            AttendanceRecord.session_id == sess.id,
            AttendanceRecord.student_id == student.id,
        )
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate prevented: your attendance for this session is already recorded.",
        )

    # 3. Validate & consume single-use liveness challenge nonce
    challenge = db.scalar(
        select(LivenessChallenge).where(
            LivenessChallenge.nonce == payload.challenge_nonce,
            LivenessChallenge.student_id == student.id,
            LivenessChallenge.session_id == sess.id,
        )
    )
    if not challenge:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification challenge. Please restart live verification.",
        )
    if challenge.used:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification challenge already used. Please request a fresh challenge.",
        )
    if challenge.expires_at < utc_now():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification challenge expired. Please restart live verification.",
        )

    # Consume nonce immediately to prevent replay attacks
    challenge.used = True
    db.commit()

    # 4. GPS Geodesic Verification (Geopy)
    geo = verify_location(
        classroom_lat=sess.latitude,
        classroom_lng=sess.longitude,
        permitted_radius_meters=sess.radius_meters,
        student_lat=payload.latitude,
        student_lng=payload.longitude,
        accuracy_meters=payload.accuracy_meters,
    )
    if not geo.within_radius:
        log_audit(
            db,
            action="student.attendance_gps_failed",
            actor=student,
            target_type="session",
            target_id=sess.id,
            details=f"distance={geo.distance_meters}m, limit={geo.permitted_radius_meters}m, acc={geo.accuracy_meters}m",
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=geo.message,
        )

    # 5. Liveness Detection on frame burst
    try:
        liveness = verify_liveness_burst(payload.frames, challenge.challenge_type)
    except FaceEngineError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not liveness.passed:
        log_audit(
            db,
            action="student.attendance_liveness_failed",
            actor=student,
            target_type="session",
            target_id=sess.id,
            details=f"score={liveness.score}, reasons={'; '.join(liveness.reasons[:2])}",
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Liveness check failed: {' '.join(liveness.reasons[:2])}",
        )

    # 6. Decrypt template in memory & verify AI face recognition
    try:
        stored_centroid = decrypt_biometric_json(template.encrypted_centroid)
        stored_samples = decrypt_biometric_json(template.encrypted_samples)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not decrypt stored biometric template. Contact admin to reset enrollment.",
        ) from exc

    matched, confidence, match_details = face_engine.match_embeddings(
        liveness.live_embeddings, stored_centroid, stored_samples
    )
    if not matched:
        log_audit(
            db,
            action="student.attendance_face_mismatch",
            actor=student,
            target_type="session",
            target_id=sess.id,
            details=f"confidence={confidence}, threshold={match_details.get('threshold')}",
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Face verification failed (similarity {confidence:.2f} below required "
                f"{match_details.get('threshold', 0.38):.2f}). Ensure clear lighting and try again."
            ),
        )

    # 7. Atomically insert attendance record (DB unique constraint guarantees zero duplicates)
    record = AttendanceRecord(
        session_id=sess.id,
        student_id=student.id,
        status="present",
        face_confidence=confidence,
        liveness_score=liveness.score,
        liveness_challenge=challenge.challenge_type,
        gps_distance_meters=geo.distance_meters,
        gps_accuracy_meters=geo.accuracy_meters,
        student_latitude=payload.latitude,
        student_longitude=payload.longitude,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate prevented: your attendance has already been marked for this session.",
        ) from exc
    db.refresh(record)

    log_audit(
        db,
        action="student.attendance_marked",
        actor=student,
        target_type="session",
        target_id=sess.id,
        details=f"conf={confidence:.3f}, live={liveness.score:.2f}, dist={geo.distance_meters:.1f}m",
        ip_address=ip,
    )

    return {
        "message": f"Attendance marked successfully for {sess.subject.code} — {sess.subject.name}!",
        "record": {
            "id": record.id,
            "session_id": sess.id,
            "subject_code": sess.subject.code,
            "subject_name": sess.subject.name,
            "session_title": sess.title,
            "status": record.status,
            "marked_at": record.marked_at.isoformat() + "Z",
            "face_confidence": confidence,
            "liveness_score": liveness.score,
            "gps_distance_meters": geo.distance_meters,
            "permitted_radius_meters": geo.permitted_radius_meters,
        },
        "verification": {
            "gps": geo.message,
            "liveness": liveness.metrics,
            "face_match": match_details,
        },
    }


@router.get("/history")
def student_attendance_history(
    student: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    subjects = db.scalars(
        select(Subject)
        .where(_subject_scope_condition(student, db))
        .order_by(Subject.code.asc())
    ).all()

    student_records = db.scalars(
        select(AttendanceRecord)
        .where(AttendanceRecord.student_id == student.id)
        .order_by(AttendanceRecord.marked_at.desc())
    ).all()
    rec_by_session = {r.session_id: r for r in student_records}

    subject_summary = []
    timeline = []
    for subj in subjects:
        sessions = db.scalars(
            select(AttendanceSession)
            .where(AttendanceSession.subject_id == subj.id)
            .order_by(AttendanceSession.started_at.desc())
        ).all()
        total = len(sessions)
        attended = sum(1 for s in sessions if s.id in rec_by_session)
        pct = round((attended / total) * 100.0, 1) if total > 0 else 0.0
        subject_summary.append(
            {
                "subject_id": subj.id,
                "code": subj.code,
                "name": subj.name,
                "teacher_name": subj.teacher.name if subj.teacher else "Faculty",
                "attended": attended,
                "total_sessions": total,
                "percentage": pct,
                "status": "good" if pct >= 75.0 else ("warning" if pct >= 60.0 else "critical"),
            }
        )

        now = utc_now()
        for sess in sessions:
            rec = rec_by_session.get(sess.id)
            if rec:
                status_str = "present"
            elif sess.is_active and sess.expires_at > now:
                status_str = "open"
            else:
                status_str = "absent"
            timeline.append(
                {
                    "session_id": sess.id,
                    "subject_code": subj.code,
                    "subject_name": subj.name,
                    "session_title": sess.title,
                    "session_date": sess.started_at.isoformat() + "Z",
                    "status": status_str,
                    "marked_at": rec.marked_at.isoformat() + "Z" if rec else None,
                    "face_confidence": round(rec.face_confidence, 3) if rec else None,
                    "liveness_score": round(rec.liveness_score, 2) if rec else None,
                    "gps_distance_meters": round(rec.gps_distance_meters, 1) if rec else None,
                }
            )

    timeline.sort(key=lambda item: item["session_date"], reverse=True)
    return {
        "subjects": subject_summary,
        "history": timeline,
    }
