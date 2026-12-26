"""Authentication routes: student registration, unified login, logout, current user."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.branches import branch_full_name
from app.database import get_db
from app.models import User
from app.schemas import (
    AuthResponse,
    LoginRequest,
    StudentRegisterRequest,
    TeacherRegisterRequest,
    UserOut,
)
from app.security import (
    clear_auth_cookie,
    create_access_token,
    get_client_ip,
    get_current_user,
    hash_password,
    log_audit,
    rate_limiter,
    role_home_url,
    set_auth_cookie,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register_student(
    payload: StudentRegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    rate_limiter.check(f"register:{ip}", max_requests=15, window_seconds=300)

    existing_email = db.scalar(select(User).where(User.email == payload.email))
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    existing_usn = db.scalar(select(User).where(User.usn == payload.usn))
    if existing_usn:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"USN {payload.usn} is already registered.",
        )

    student = User(
        role="student",
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        usn=payload.usn,
        semester=payload.semester,
        branch=payload.branch,
        department=branch_full_name(payload.branch),
        approval_status="pending",
        is_active=True,
        face_enrolled=False,
        face_samples_count=0,
    )
    db.add(student)
    db.commit()
    db.refresh(student)

    token = create_access_token(student)
    set_auth_cookie(response, token)
    log_audit(
        db,
        action="student.register",
        actor=student,
        target_type="user",
        target_id=student.id,
        details=f"Registered USN {student.usn}, Sem {student.semester} ({student.branch})",
        ip_address=ip,
    )

    return AuthResponse(
        user=UserOut.model_validate(student),
        redirect_url="/student",
        message="Registration submitted! A teacher or admin must approve your account before face enrollment.",
    )


@router.post("/register-teacher", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register_teacher(
    payload: TeacherRegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Teacher applications always start pending and require explicit Admin approval."""
    ip = get_client_ip(request)
    rate_limiter.check(f"register-teacher:{ip}", max_requests=10, window_seconds=300)

    if db.scalar(select(User).where(User.email == payload.email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    teacher = User(
        role="teacher",
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        branch=payload.branch,
        department=branch_full_name(payload.branch),
        approval_status="pending",
        is_active=True,
    )
    db.add(teacher)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email address already exists.",
        )
    db.refresh(teacher)

    token = create_access_token(teacher)
    set_auth_cookie(response, token)
    log_audit(
        db,
        action="teacher.registration_submitted",
        actor=teacher,
        target_type="user",
        target_id=teacher.id,
        details=f"Teacher application for {teacher.email} ({teacher.branch}) awaiting admin approval",
        ip_address=ip,
    )

    return AuthResponse(
        user=UserOut.model_validate(teacher),
        redirect_url="/account-status",
        message="Teacher application submitted! An administrator must approve your account before you can access the teacher workspace.",
    )


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    rate_limiter.check(f"login:{ip}", max_requests=25, window_seconds=300)

    ident = payload.identifier.strip()
    user = db.scalar(
        select(User).where(
            or_(User.email == ident.lower(), User.usn == ident.upper())
        )
    )
    if not user or not verify_password(payload.password, user.password_hash):
        log_audit(
            db,
            action="auth.login_failed",
            target_type="identifier",
            target_id=ident[:64],
            details="Invalid credentials",
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/USN or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated. Please contact the administrator.",
        )

    if payload.role is not None and user.role != payload.role:
        log_audit(
            db,
            action="auth.login_role_mismatch",
            actor=user,
            target_type="user",
            target_id=user.id,
            details=f"Selected role={payload.role}, actual role={user.role}",
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"This account is registered as {user.role.title()}, not {payload.role.title()}. "
                f"Please select the {user.role.title()} role to sign in."
            ),
        )

    token = create_access_token(user)
    set_auth_cookie(response, token)
    log_audit(
        db,
        action="auth.login_success",
        actor=user,
        target_type="user",
        target_id=user.id,
        details=f"Logged in as {user.role}",
        ip_address=ip,
    )

    redirect_url = role_home_url(user.role)
    if user.role == "teacher" and user.approval_status != "approved":
        redirect_url = "/account-status"

    return AuthResponse(
        user=UserOut.model_validate(user),
        redirect_url=redirect_url,
        message=f"Welcome back, {user.name}!",
    )


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    clear_auth_cookie(response)
    log_audit(db, action="auth.logout", ip_address=get_client_ip(request))
    return {"message": "Logged out successfully."}


@router.get("/me", response_model=UserOut)
def get_me(user: User = Depends(get_current_user)):
    return UserOut.model_validate(user)
