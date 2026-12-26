"""Safe, idempotent schema migration: replaces legacy `section` column with `branch`.

Preserves all existing users, face templates, subjects, attendance sessions, records,
liveness challenges, and audit logs without data loss on both SQLite and PostgreSQL.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.branches import infer_branch_from_legacy

logger = logging.getLogger(__name__)


def _backup_sqlite_file(engine: Engine) -> None:
    db_file = engine.url.database
    if not db_file or db_file == ":memory:":
        return
    src = Path(db_file)
    if not src.exists():
        return
    bak = src.with_suffix(".db.pre_branch_backup")
    if not bak.exists():
        shutil.copy2(src, bak)
        logger.info("Created SQLite backup before branch migration: %s", bak)


def _migrate_sqlite(engine: Engine) -> None:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "subjects" not in tables:
        return

    user_cols = {c["name"] for c in inspector.get_columns("users")}
    subj_cols = {c["name"] for c in inspector.get_columns("subjects")}

    needs_user_migration = ("branch" not in user_cols) or ("section" in user_cols)
    needs_subj_migration = ("branch" not in subj_cols) or ("section" in subj_cols)
    if not needs_user_migration and not needs_subj_migration:
        return

    _backup_sqlite_file(engine)

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF;"))
        conn.execute(text("BEGIN IMMEDIATE;"))
        try:
            # --- 1. Migrate users ---
            if needs_user_migration:
                existing_users = conn.execute(
                    text(
                        "SELECT id, role, name, email, password_hash, usn, semester, "
                        + ("branch" if "branch" in user_cols else "NULL AS branch")
                        + ", department, approval_status, is_active, biometric_consent_at, "
                        "face_enrolled, face_samples_count, created_at, updated_at FROM users"
                    )
                ).mappings().all()

                conn.execute(text("DROP TABLE IF EXISTS users_new;"))
                conn.execute(
                    text(
                        """
                        CREATE TABLE users_new (
                            id INTEGER PRIMARY KEY,
                            role VARCHAR(20) NOT NULL,
                            name VARCHAR(120) NOT NULL,
                            email VARCHAR(160) NOT NULL UNIQUE,
                            password_hash VARCHAR(255) NOT NULL,
                            usn VARCHAR(32) UNIQUE,
                            semester INTEGER,
                            branch VARCHAR(16),
                            department VARCHAR(80),
                            approval_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                            is_active BOOLEAN NOT NULL DEFAULT 1,
                            biometric_consent_at DATETIME,
                            face_enrolled BOOLEAN NOT NULL DEFAULT 0,
                            face_samples_count INTEGER NOT NULL DEFAULT 0,
                            created_at DATETIME NOT NULL,
                            updated_at DATETIME NOT NULL
                        );
                        """
                    )
                )

                for row in existing_users:
                    branch_val = row["branch"]
                    if not branch_val and row["role"] in ("student", "teacher"):
                        branch_val = infer_branch_from_legacy(department=row["department"])
                    conn.execute(
                        text(
                            """
                            INSERT INTO users_new (
                                id, role, name, email, password_hash, usn, semester, branch,
                                department, approval_status, is_active, biometric_consent_at,
                                face_enrolled, face_samples_count, created_at, updated_at
                            ) VALUES (
                                :id, :role, :name, :email, :password_hash, :usn, :semester, :branch,
                                :department, :approval_status, :is_active, :biometric_consent_at,
                                :face_enrolled, :face_samples_count, :created_at, :updated_at
                            )
                            """
                        ),
                        {**dict(row), "branch": branch_val},
                    )

                conn.execute(text("DROP TABLE users;"))
                conn.execute(text("ALTER TABLE users_new RENAME TO users;"))
                for idx_sql in (
                    "CREATE INDEX IF NOT EXISTS ix_users_id ON users (id);",
                    "CREATE INDEX IF NOT EXISTS ix_users_role ON users (role);",
                    "CREATE INDEX IF NOT EXISTS ix_users_email ON users (email);",
                    "CREATE INDEX IF NOT EXISTS ix_users_usn ON users (usn);",
                    "CREATE INDEX IF NOT EXISTS ix_users_semester ON users (semester);",
                    "CREATE INDEX IF NOT EXISTS ix_users_branch ON users (branch);",
                    "CREATE INDEX IF NOT EXISTS ix_users_approval_status ON users (approval_status);",
                ):
                    conn.execute(text(idx_sql))
                logger.info("Migrated `users` table from section -> branch (%d rows preserved).", len(existing_users))

            # --- 2. Migrate subjects ---
            if needs_subj_migration:
                existing_subjects = conn.execute(
                    text(
                        "SELECT id, code, name, semester, "
                        + ("branch" if "branch" in subj_cols else "NULL AS branch")
                        + ", teacher_id, created_at FROM subjects"
                    )
                ).mappings().all()

                # Build teacher branch lookup for smarter inference
                teacher_branches: dict[int, str] = {}
                for t_row in conn.execute(
                    text("SELECT id, branch, department FROM users WHERE role = 'teacher'")
                ).mappings():
                    teacher_branches[int(t_row["id"])] = t_row["branch"] or infer_branch_from_legacy(
                        department=t_row["department"]
                    )

                conn.execute(text("DROP TABLE IF EXISTS subjects_new;"))
                conn.execute(
                    text(
                        """
                        CREATE TABLE subjects_new (
                            id INTEGER PRIMARY KEY,
                            code VARCHAR(32) NOT NULL,
                            name VARCHAR(160) NOT NULL,
                            semester INTEGER NOT NULL,
                            branch VARCHAR(16) NOT NULL,
                            teacher_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                            created_at DATETIME NOT NULL,
                            CONSTRAINT uq_subject_code_sem_branch UNIQUE (code, semester, branch)
                        );
                        """
                    )
                )

                for row in existing_subjects:
                    branch_val = row["branch"]
                    if not branch_val:
                        t_branch = teacher_branches.get(row["teacher_id"]) if row["teacher_id"] else None
                        branch_val = t_branch or infer_branch_from_legacy(code=row["code"])
                    conn.execute(
                        text(
                            """
                            INSERT INTO subjects_new (
                                id, code, name, semester, branch, teacher_id, created_at
                            ) VALUES (
                                :id, :code, :name, :semester, :branch, :teacher_id, :created_at
                            )
                            """
                        ),
                        {**dict(row), "branch": branch_val},
                    )

                conn.execute(text("DROP TABLE subjects;"))
                conn.execute(text("ALTER TABLE subjects_new RENAME TO subjects;"))
                for idx_sql in (
                    "CREATE INDEX IF NOT EXISTS ix_subjects_id ON subjects (id);",
                    "CREATE INDEX IF NOT EXISTS ix_subjects_code ON subjects (code);",
                    "CREATE INDEX IF NOT EXISTS ix_subjects_semester ON subjects (semester);",
                    "CREATE INDEX IF NOT EXISTS ix_subjects_branch ON subjects (branch);",
                    "CREATE INDEX IF NOT EXISTS ix_subjects_teacher_id ON subjects (teacher_id);",
                ):
                    conn.execute(text(idx_sql))
                logger.info("Migrated `subjects` table from section -> branch (%d rows preserved).", len(existing_subjects))

            conn.execute(text("COMMIT;"))
        except Exception:
            conn.execute(text("ROLLBACK;"))
            raise
        finally:
            conn.execute(text("PRAGMA foreign_keys=ON;"))


def _migrate_postgresql(engine: Engine) -> None:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "subjects" not in tables:
        return

    user_cols = {c["name"] for c in inspector.get_columns("users")}
    subj_cols = {c["name"] for c in inspector.get_columns("subjects")}

    with engine.begin() as conn:
        if "branch" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN branch VARCHAR(16);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_branch ON users (branch);"))
            rows = conn.execute(text("SELECT id, role, department FROM users WHERE role IN ('student', 'teacher')")).mappings().all()
            for r in rows:
                b = infer_branch_from_legacy(department=r["department"])
                conn.execute(text("UPDATE users SET branch = :b WHERE id = :id"), {"b": b, "id": r["id"]})
        if "section" in user_cols:
            conn.execute(text("ALTER TABLE users DROP COLUMN IF EXISTS section;"))

        if "branch" not in subj_cols:
            conn.execute(text("ALTER TABLE subjects ADD COLUMN branch VARCHAR(16);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_subjects_branch ON subjects (branch);"))
            rows = conn.execute(text("SELECT id, code FROM subjects")).mappings().all()
            for r in rows:
                b = infer_branch_from_legacy(code=r["code"])
                conn.execute(text("UPDATE subjects SET branch = :b WHERE id = :id"), {"b": b, "id": r["id"]})
            conn.execute(text("ALTER TABLE subjects ALTER COLUMN branch SET NOT NULL;"))
        if "section" in subj_cols:
            conn.execute(text("ALTER TABLE subjects DROP CONSTRAINT IF EXISTS uq_subject_code_sem_sec;"))
            conn.execute(text("ALTER TABLE subjects DROP COLUMN IF EXISTS section;"))
            conn.execute(
                text(
                    "ALTER TABLE subjects ADD CONSTRAINT uq_subject_code_sem_branch "
                    "UNIQUE (code, semester, branch);"
                )
            )


def _migrate_student_teacher_connections(engine: Engine) -> None:
    """Additive, non-destructive migration for teacher connections & subject assignments.

    Adds `users.teacher_id` and a partial unique index ensuring at most one pending
    approval request per student. Existing rows, accounts and records are untouched.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables:
        return

    user_cols = {c["name"] for c in inspector.get_columns("users")}
    with engine.begin() as conn:
        if "teacher_id" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN teacher_id INTEGER REFERENCES users(id) ON DELETE SET NULL;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_teacher_id ON users (teacher_id);"))
            logger.info("Added users.teacher_id column for student-teacher connections.")

        if "student_teacher_requests" in tables:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_student_one_pending_request "
                    "ON student_teacher_requests (student_id) WHERE status = 'pending';"
                )
            )


def _migrate_semesters(engine: Engine) -> None:
    """Additive migration for managed semesters (1..8) and multi-semester teacher assignments.

    Seeds Semester 1..8 as active only when missing. Existing accounts, subjects,
    attendance records, relationships and semester statuses are never altered.
    """
    is_pg = engine.dialect.name == "postgresql"
    id_type = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY"
    bool_type = "BOOLEAN"
    with engine.begin() as conn:
        conn.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS semesters (
                    id {id_type},
                    number INTEGER NOT NULL UNIQUE,
                    name VARCHAR(64) NOT NULL,
                    is_active {bool_type} NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_semesters_number ON semesters (number);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_semesters_is_active ON semesters (is_active);"))
        conn.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS teacher_semesters (
                    id {id_type},
                    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    semester_id INTEGER NOT NULL REFERENCES semesters(id) ON DELETE CASCADE,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT uq_teacher_semester UNIQUE (teacher_id, semester_id)
                );
                """
            )
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_teacher_semesters_teacher_id ON teacher_semesters (teacher_id);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_teacher_semesters_semester_id ON teacher_semesters (semester_id);"))

        existing_numbers = {
            int(row[0]) for row in conn.execute(text("SELECT number FROM semesters")).fetchall()
        }
        for number in range(1, 9):
            if number not in existing_numbers:
                conn.execute(
                    text(
                        "INSERT INTO semesters (number, name, is_active, created_at, updated_at) "
                        "VALUES (:number, :name, TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    ),
                    {"number": number, "name": f"Semester {number}"},
                )
                logger.info("Seeded Semester %d into semesters table.", number)


def run_migrations(engine: Engine) -> None:
    if engine.dialect.name == "sqlite":
        _migrate_sqlite(engine)
    elif engine.dialect.name == "postgresql":
        _migrate_postgresql(engine)
    _migrate_student_teacher_connections(engine)
    _migrate_semesters(engine)
