"""Application configuration loaded from environment variables."""

from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _resolve_path(raw: str, fallback: Path) -> Path:
    path = Path(raw) if raw else fallback
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    return path


def _normalize_database_url(raw_url: str) -> str:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://") and "+psycopg" not in url and "+psycopg2" not in url:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("sqlite:///./"):
        rel_path = url[len("sqlite:///./") :]
        abs_path = (BASE_DIR / rel_path).resolve()
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{abs_path.as_posix()}"
    return url


def _derive_fernet_key(secret: str, explicit_key: str) -> str:
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    # Deterministic dev fallback derived from SECRET_KEY so restarts keep dev templates decryptable.
    # Always set a dedicated BIOMETRIC_ENCRYPTION_KEY in production!
    digest = hashlib.sha256(f"biometric-vault:{secret}".encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")


@dataclass(frozen=True)
class Settings:
    app_env: str
    app_title: str
    database_url: str
    secret_key: str
    biometric_encryption_key: str
    cookie_secure: bool
    access_token_expire_minutes: int
    allowed_origins: list[str]
    model_dir: Path
    auto_download_models: bool
    face_match_threshold: float
    face_detection_score_threshold: float
    min_enrollment_samples: int
    liveness_enabled: bool
    liveness_challenge_ttl_seconds: int
    liveness_min_frames: int
    liveness_min_sharpness: float
    liveness_min_motion_score: float
    max_gps_accuracy_meters: float
    default_session_radius_meters: float
    default_session_duration_minutes: int
    admin_name: str
    admin_email: str
    admin_password: str
    seed_demo_data: bool
    demo_teacher_email: str
    demo_teacher_password: str
    demo_student_email: str
    demo_student_password: str
    demo_student_usn: str
    jwt_algorithm: str = "HS256"
    auth_cookie_name: str = "attendai_session"
    templates_dir: Path = field(default_factory=lambda: BASE_DIR / "templates")
    static_dir: Path = field(default_factory=lambda: BASE_DIR / "static")
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    raw_secret = os.getenv(
        "SECRET_KEY",
        "dev-only-insecure-secret-key-please-set-SECRET_KEY-env-var-32b",
    )
    explicit_bio_key = os.getenv("BIOMETRIC_ENCRYPTION_KEY", "")
    raw_db_url = os.getenv("DATABASE_URL", "sqlite:///./data/attendance.db")
    app_env = os.getenv("APP_ENV", "development").strip().lower()

    data_dir = BASE_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    model_dir = _resolve_path(os.getenv("MODEL_DIR", "./models"), BASE_DIR / "models")
    model_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        app_env=app_env,
        app_title=os.getenv("APP_TITLE", "AI Face Recognition Attendance System"),
        database_url=_normalize_database_url(raw_db_url),
        secret_key=raw_secret,
        biometric_encryption_key=_derive_fernet_key(raw_secret, explicit_bio_key),
        cookie_secure=_parse_bool(os.getenv("COOKIE_SECURE"), default=(app_env == "production")),
        access_token_expire_minutes=int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "720")),
        allowed_origins=_parse_list(os.getenv("ALLOWED_ORIGINS")),
        model_dir=model_dir,
        auto_download_models=_parse_bool(os.getenv("AUTO_DOWNLOAD_MODELS"), default=True),
        face_match_threshold=float(os.getenv("FACE_MATCH_THRESHOLD", "0.38")),
        face_detection_score_threshold=float(os.getenv("FACE_DETECTION_SCORE_THRESHOLD", "0.75")),
        min_enrollment_samples=max(2, min(8, int(os.getenv("MIN_ENROLLMENT_SAMPLES", "3")))),
        liveness_enabled=_parse_bool(os.getenv("LIVENESS_ENABLED"), default=True),
        liveness_challenge_ttl_seconds=int(os.getenv("LIVENESS_CHALLENGE_TTL_SECONDS", "90")),
        liveness_min_frames=max(3, int(os.getenv("LIVENESS_MIN_FRAMES", "4"))),
        liveness_min_sharpness=float(os.getenv("LIVENESS_MIN_SHARPNESS", "28.0")),
        liveness_min_motion_score=float(os.getenv("LIVENESS_MIN_MOTION_SCORE", "0.008")),
        max_gps_accuracy_meters=float(os.getenv("MAX_GPS_ACCURACY_METERS", "150")),
        default_session_radius_meters=float(os.getenv("DEFAULT_SESSION_RADIUS_METERS", "50")),
        default_session_duration_minutes=int(os.getenv("DEFAULT_SESSION_DURATION_MINUTES", "15")),
        admin_name=os.getenv("ADMIN_NAME", "System Administrator").strip(),
        admin_email=os.getenv("ADMIN_EMAIL", "admin@campus.edu").strip().lower(),
        admin_password=os.getenv("ADMIN_PASSWORD", "Admin@ChangeMe123"),
        seed_demo_data=_parse_bool(os.getenv("SEED_DEMO_DATA"), default=(app_env != "production")),
        demo_teacher_email=os.getenv("DEMO_TEACHER_EMAIL", "teacher@campus.edu").strip().lower(),
        demo_teacher_password=os.getenv("DEMO_TEACHER_PASSWORD", "Teacher@123"),
        demo_student_email=os.getenv("DEMO_STUDENT_EMAIL", "student@campus.edu").strip().lower(),
        demo_student_password=os.getenv("DEMO_STUDENT_PASSWORD", "Student@123"),
        demo_student_usn=os.getenv("DEMO_STUDENT_USN", "1BG22CS001").strip().upper(),
    )
