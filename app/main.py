"""FastAPI entrypoint serving REST APIs and role-guarded web pages on one unified URL."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.branches import BRANCH_OPTIONS, branch_label
from app.config import get_settings
from app.database import SessionLocal, get_db, init_db
from app.models import User
from app.routers import admin, auth, student, teacher
from app.security import get_optional_user, role_home_url
from app.seed import seed_database
from app.services.face_engine import face_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    logger.info("Starting %s (env=%s, sqlite=%s)", settings.app_title, settings.app_env, settings.is_sqlite)
    init_db()
    with SessionLocal() as db:
        seed_database(db)
    # Preload OpenCV YuNet + SFace models on startup (falls back gracefully if offline)
    loaded = face_engine.load_models()
    if loaded:
        logger.info("AI Face Recognition engine ready (YuNet + SFace).")
    else:
        logger.warning("AI Face Recognition models not loaded yet: %s", face_engine.get_status()["error"])
    yield
    logger.info("Shutting down %s", settings.app_title)


settings = get_settings()
app = FastAPI(
    title=settings.app_title,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if not settings.is_production else None,
    redoc_url=None,
)

if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), geolocation=(self)"
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")
templates = Jinja2Templates(directory=str(settings.templates_dir))

# Register API routers
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(teacher.router)
app.include_router(student.router)


@app.get("/api/health", tags=["System"])
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "environment": settings.app_env,
        "database": "sqlite" if settings.is_sqlite else "postgresql",
        "ai_engine": face_engine.get_status(),
    }


@app.get("/api/meta/branches", tags=["System"])
def list_branches():
    return BRANCH_OPTIONS


# ---------------- Unified Frontend HTML Pages ----------------

def _template_ctx(request: Request, user: User | None = None, **extra):
    return {
        "request": request,
        "app_title": settings.app_title,
        "user": user,
        "user_branch_label": branch_label(user.branch) if user and user.branch else None,
        "branches": BRANCH_OPTIONS,
        "demo_mode": settings.seed_demo_data,
        "default_radius": int(settings.default_session_radius_meters),
        "default_duration": settings.default_session_duration_minutes,
        "min_enrollment_samples": settings.min_enrollment_samples,
        "face_threshold": settings.face_match_threshold,
        **extra,
    }


@app.get("/", response_class=HTMLResponse)
def landing_page(request: Request, user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "index.html", _template_ctx(request, user))


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(url=role_home_url(user.role), status_code=302)
    return templates.TemplateResponse(request, "login.html", _template_ctx(request, user))


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(url=role_home_url(user.role), status_code=302)
    return templates.TemplateResponse(request, "register.html", _template_ctx(request, user))


@app.get("/teacher-register", response_class=HTMLResponse)
def teacher_register_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(url=role_home_url(user.role), status_code=302)
    return templates.TemplateResponse(request, "teacher_register.html", _template_ctx(request, user))


@app.get("/account-status", response_class=HTMLResponse)
def account_status_page(request: Request, user: User | None = Depends(get_optional_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == "teacher" and user.approval_status == "approved":
        return RedirectResponse(url="/teacher", status_code=302)
    if user.role == "admin":
        return RedirectResponse(url="/admin", status_code=302)
    return templates.TemplateResponse(request, "account_status.html", _template_ctx(request, user))


@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard_page(request: Request, user: User | None = Depends(get_optional_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if user.role != "admin" or user.approval_status != "approved":
        return RedirectResponse(url="/account-status", status_code=302)
    return templates.TemplateResponse(request, "admin.html", _template_ctx(request, user))


@app.get("/teacher", response_class=HTMLResponse)
def teacher_dashboard_page(request: Request, user: User | None = Depends(get_optional_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == "teacher" and user.approval_status != "approved":
        return RedirectResponse(url="/account-status", status_code=302)
    if user.role != "teacher":
        return RedirectResponse(url=role_home_url(user.role), status_code=302)
    return templates.TemplateResponse(request, "teacher.html", _template_ctx(request, user))


@app.get("/student", response_class=HTMLResponse)
def student_dashboard_page(request: Request, user: User | None = Depends(get_optional_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if user.role != "student":
        return RedirectResponse(url=role_home_url(user.role), status_code=302)
    return templates.TemplateResponse(request, "student.html", _template_ctx(request, user))
