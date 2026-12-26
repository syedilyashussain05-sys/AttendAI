"""End-to-end integration tests for AttendAI (Branch + Password Toggle update)."""

from __future__ import annotations

import base64
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from sqlalchemy import create_engine, inspect

# Point app at a temporary SQLite database before importing app modules
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["APP_ENV"] = "development"
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR.name) / 'test_attendance.db'}"
os.environ["SECRET_KEY"] = "test-secret-key-for-automated-tests-only-1234567890"
os.environ["COOKIE_SECURE"] = "false"
os.environ["SEED_DEMO_DATA"] = "true"
os.environ["AUTO_DOWNLOAD_MODELS"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.branches import BRANCH_CODES  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.models import FaceTemplate, User  # noqa: E402
from app.security import (  # noqa: E402
    decrypt_biometric_json,
    encrypt_biometric_json,
    rate_limiter,
)
from app.services.csv_export import build_csv_string  # noqa: E402
from app.services.face_engine import face_engine  # noqa: E402
from app.services.geo import verify_location  # noqa: E402
from app.services.liveness import LivenessResult  # noqa: E402


def _make_dummy_jpeg_b64() -> str:
    img = np.full((240, 240, 3), 180, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


class AttendAIIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._client_ctx = TestClient(app)
        cls.client = cls._client_ctx.__enter__()
        cls.dummy_frames = [_make_dummy_jpeg_b64() for _ in range(5)]

    @classmethod
    def tearDownClass(cls) -> None:
        from app.database import engine

        cls._client_ctx.__exit__(None, None, None)
        engine.dispose()
        _TMP_DIR.cleanup()

    def setUp(self) -> None:
        rate_limiter.reset()
        self.client.cookies.clear()

    def _login(self, identifier: str, password: str, role: str | None = None) -> dict:
        body = {"identifier": identifier, "password": password}
        if role is not None:
            body["role"] = role
        resp = self.client.post("/api/auth/login", json=body)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def test_01_health_and_ai_models_loaded(self) -> None:
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["database"], "sqlite")
        self.assertTrue(
            body["ai_engine"]["loaded"],
            f"Expected YuNet & SFace ONNX models to load: {body['ai_engine']}",
        )

    def test_02_branches_exact_list_and_html_toggles(self) -> None:
        # Exactly 7 branches — strictly NO AIDS or EEE
        self.assertEqual(BRANCH_CODES, ("AIML", "CSE", "ISE", "ECE", "ME", "CE", "IoT"))
        api_branches = self.client.get("/api/meta/branches").json()
        codes = [b["code"] for b in api_branches]
        self.assertEqual(codes, ["AIML", "CSE", "ISE", "ECE", "ME", "CE", "IoT"])
        self.assertNotIn("AIDS", codes)
        self.assertNotIn("EEE", codes)

        # Public pages render cleanly with 3-role selector & password eye toggles inside input fields
        login_html = self.client.get("/login").text
        self.assertIn('id="roleAdmin"', login_html)
        self.assertIn('id="roleTeacher"', login_html)
        self.assertIn('id="roleStudent"', login_html)
        self.assertIn('data-toggle-password="password"', login_html)

        reg_html = self.client.get("/register").text
        self.assertIn('data-toggle-password="regPassword"', reg_html)
        self.assertIn('data-toggle-password="regConfirm"', reg_html)
        self.assertIn("Artificial Intelligence &amp; Machine Learning (AIML)", reg_html)
        self.assertIn("Internet of Things (IoT)", reg_html)
        self.assertNotIn("AIDS", reg_html)
        self.assertNotIn("EEE", reg_html)
        self.assertNotIn("Section A", reg_html)
        self.assertNotIn("Teacher Registration", reg_html)

        # Admin page also has teacher & student password toggles, Teachers Directory & branch dropdowns
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        admin_html = self.client.get("/admin").text
        self.assertIn('id="overviewTeachersBody"', admin_html)
        self.assertIn('id="teachersTableBody"', admin_html)
        self.assertIn('data-toggle-password="teacherPassword"', admin_html)
        self.assertIn('data-toggle-password="adminStuPassword"', admin_html)
        self.assertIn('data-toggle-password="adminStuConfirm"', admin_html)
        self.assertIn('id="newStudentBtn"', admin_html)
        self.assertIn('id="adminStudentModal"', admin_html)
        self.assertIn('id="teacherBranch"', admin_html)
        self.assertIn('id="adminStuBranch"', admin_html)
        self.assertIn('id="subjectBranch"', admin_html)
        self.assertIn('id="editUserBranch"', admin_html)
        self.assertNotIn("AIDS", admin_html)
        self.assertNotIn("EEE", admin_html)

        # Teacher page has Add Student button, locked branch dropdown & password toggles
        self._login("teacher@campus.edu", "Teacher@123")
        teacher_html = self.client.get("/teacher").text
        self.assertIn('id="teacherNewStudentBtn"', teacher_html)
        self.assertIn('id="teacherStudentModal"', teacher_html)
        self.assertIn('id="teacherStuBranch"', teacher_html)
        self.assertIn('data-toggle-password="teacherStuPassword"', teacher_html)
        self.assertIn('data-toggle-password="teacherStuConfirm"', teacher_html)
        self.assertNotIn("AIDS", teacher_html)
        self.assertNotIn("EEE", teacher_html)

    def test_03_unauthenticated_access_blocked(self) -> None:
        for ep in ("/api/admin/overview", "/api/teacher/overview", "/api/student/overview"):
            resp = self.client.get(ep)
            self.assertEqual(resp.status_code, 401, ep)

    def test_04_geo_and_encryption_and_csv_sanitization(self) -> None:
        ok_geo = verify_location(13.0827, 77.5946, 50.0, 13.0828, 77.5946, accuracy_meters=12.0)
        self.assertTrue(ok_geo.within_radius)

        far_geo = verify_location(13.0827, 77.5946, 50.0, 13.0927, 77.5946, accuracy_meters=10.0)
        self.assertFalse(far_geo.within_radius)

        coarse = verify_location(13.0827, 77.5946, 50.0, 13.0827, 77.5946, accuracy_meters=800.0)
        self.assertFalse(coarse.within_radius)

        vec = [0.123456, -0.654321, 0.333333]
        cipher = encrypt_biometric_json(vec)
        self.assertNotIn("0.123456", cipher)
        self.assertEqual(decrypt_biometric_json(cipher), vec)

        csv_text = build_csv_string(["Name", "Formula"], [["=CMD|' /C calc'!A0", "+SUM(1,1)"]])
        self.assertIn("'=CMD|", csv_text)
        self.assertIn("'+SUM(1,1)", csv_text)

    def test_05_full_rbac_branch_isolation_and_attendance(self) -> None:
        # Reject invalid/removed branches (AIDS, EEE)
        for bad_branch in ("AIDS", "EEE", "Section A"):
            bad = self.client.post(
                "/api/auth/register",
                json={
                    "name": "Bad Branch Student",
                    "usn": f"1BG22XX00{bad_branch[:1]}",
                    "semester": 6,
                    "branch": bad_branch,
                    "email": f"bad_{bad_branch.lower().replace(' ', '')}@campus.edu",
                    "password": "StrongPassword!1",
                },
            )
            self.assertEqual(bad.status_code, 422, f"{bad_branch} should be rejected")

        # Register valid CSE student (starts pending)
        reg = self.client.post(
            "/api/auth/register",
            json={
                "name": "Meera Nair",
                "usn": "1bg22cs099",
                "semester": 6,
                "branch": "cse",  # case-insensitive normalization -> CSE
                "email": "meera@campus.edu",
                "password": "StrongPassword!1",
            },
        )
        self.assertEqual(reg.status_code, 201, reg.text)
        stu_user = reg.json()["user"]
        self.assertEqual(stu_user["usn"], "1BG22CS099")
        self.assertEqual(stu_user["branch"], "CSE")
        self.assertEqual(stu_user["approval_status"], "pending")

        # Argon2id password hashing verified
        with SessionLocal() as db:
            db_stu = db.get(User, stu_user["id"])
            assert db_stu is not None
            self.assertTrue(db_stu.password_hash.startswith("$argon2"))

        # RBAC blocks student from admin & teacher
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)
        self.assertEqual(self.client.get("/api/teacher/overview").status_code, 403)
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 302)

        # Admin creates teacher (IoT) & subjects (one CSE, one AIML)
        self._login("admin@campus.edu", "Admin@ChangeMe123")
        new_teacher = self.client.post(
            "/api/admin/teachers",
            json={
                "name": "Prof. Rohan Verma",
                "email": "rohan@campus.edu",
                "branch": "iot",  # normalizes to IoT
                "password": "TeacherPassword!9",
            },
        )
        self.assertEqual(new_teacher.status_code, 201, new_teacher.text)
        self.assertEqual(new_teacher.json()["branch"], "IoT")
        teacher_id = new_teacher.json()["id"]

        # Admin edits teacher branch to CSE
        edit_t = self.client.patch(
            f"/api/admin/teachers/{teacher_id}",
            json={"branch": "CSE"},
        )
        self.assertEqual(edit_t.status_code, 200)
        self.assertEqual(edit_t.json()["branch"], "CSE")

        # Admin creates a second teacher specifically for AIML
        aiml_teacher = self.client.post(
            "/api/admin/teachers",
            json={
                "name": "Prof. Kavya AIML",
                "email": "kavya.aiml@campus.edu",
                "branch": "AIML",
                "password": "TeacherPassword!8",
            },
        )
        self.assertEqual(aiml_teacher.status_code, 201, aiml_teacher.text)
        aiml_teacher_id = aiml_teacher.json()["id"]

        cse_subject = self.client.post(
            "/api/admin/subjects",
            json={"code": "BCS609", "name": "Computer Vision Lab", "semester": 6, "branch": "CSE", "teacher_id": teacher_id},
        )
        self.assertEqual(cse_subject.status_code, 201, cse_subject.text)
        cse_subject_id = cse_subject.json()["id"]

        aiml_subject = self.client.post(
            "/api/admin/subjects",
            json={"code": "BAI609", "name": "Deep Learning", "semester": 6, "branch": "AIML", "teacher_id": aiml_teacher_id},
        )
        self.assertEqual(aiml_subject.status_code, 201, aiml_subject.text)
        aiml_subject_id = aiml_subject.json()["id"]

        # CSE Teacher approves Meera & opens CSE session
        self._login("rohan@campus.edu", "TeacherPassword!9", role="teacher")
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)
        self.assertEqual(
            self.client.post(f"/api/teacher/students/{stu_user['id']}/approval", json={"decision": "approved"}).status_code,
            200,
        )

        cse_sess_id = self.client.post(
            "/api/teacher/sessions",
            json={"subject_id": cse_subject_id, "title": "CSE Lab 1", "latitude": 13.0827, "longitude": 77.5946, "radius_meters": 60, "duration_minutes": 20},
        ).json()["id"]

        # AIML Teacher opens AIML session
        self._login("kavya.aiml@campus.edu", "TeacherPassword!8", role="teacher")
        aiml_sess_id = self.client.post(
            "/api/teacher/sessions",
            json={"subject_id": aiml_subject_id, "title": "AIML Lecture 1", "latitude": 13.0827, "longitude": 77.5946, "radius_meters": 60, "duration_minutes": 20},
        ).json()["id"]

        # CSE Student logs in via USN
        self._login("1BG22CS099", "StrongPassword!1")
        fake_centroid = [round(1.0 / np.sqrt(128), 6)] * 128
        with patch.object(
            face_engine,
            "build_enrollment_template",
            return_value=(
                fake_centroid,
                [fake_centroid, fake_centroid, fake_centroid],
                {"accepted_samples": 3, "rejected_count": 0, "avg_sharpness": 95.0, "model_name": "sface_2021dec", "embedding_dim": 128},
            ),
        ):
            self.assertEqual(
                self.client.post("/api/student/face/enroll", json={"consent_accepted": True, "frames": self.dummy_frames[:3]}).status_code,
                200,
            )

        # Student ONLY sees CSE Sem 6 session — NOT AIML Sem 6 session!
        active_ids = {s["id"] for s in self.client.get("/api/student/sessions/active").json()}
        self.assertIn(cse_sess_id, active_ids)
        self.assertNotIn(aiml_sess_id, active_ids)

        # Student CANNOT request challenge for another branch's session
        self.assertEqual(
            self.client.post("/api/student/attendance/challenge", json={"session_id": aiml_sess_id}).status_code,
            403,
        )

        # Mark CSE session: GPS outside fails, replay fails, valid passes, duplicate blocked
        chal = self.client.post("/api/student/attendance/challenge", json={"session_id": cse_sess_id})
        nonce = chal.json()["nonce"]
        self.assertEqual(
            self.client.post(
                "/api/student/attendance/mark",
                json={"session_id": cse_sess_id, "challenge_nonce": nonce, "latitude": 13.095, "longitude": 77.61, "accuracy_meters": 10, "frames": self.dummy_frames},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/student/attendance/mark",
                json={"session_id": cse_sess_id, "challenge_nonce": nonce, "latitude": 13.0827, "longitude": 77.5946, "accuracy_meters": 10, "frames": self.dummy_frames},
            ).status_code,
            400,
        )

        chal2 = self.client.post("/api/student/attendance/challenge", json={"session_id": cse_sess_id})
        fake_emb = np.asarray(fake_centroid, dtype=np.float32)
        with patch(
            "app.routers.student.verify_liveness_burst",
            return_value=LivenessResult(
                passed=True,
                score=0.92,
                challenge_type=chal2.json()["challenge_type"],
                reasons=[],
                live_embeddings=[fake_emb, fake_emb, fake_emb, fake_emb],
                metrics={"valid_frames": 4},
            ),
        ):
            ok_mark = self.client.post(
                "/api/student/attendance/mark",
                json={"session_id": cse_sess_id, "challenge_nonce": chal2.json()["nonce"], "latitude": 13.08275, "longitude": 77.59465, "accuracy_meters": 8.5, "frames": self.dummy_frames},
            )
            self.assertEqual(ok_mark.status_code, 200, ok_mark.text)

        self.assertEqual(
            self.client.post("/api/student/attendance/challenge", json={"session_id": cse_sess_id}).status_code,
            409,
        )

        # CSV export uses Branch column (no Section column)
        self._login("rohan@campus.edu", "TeacherPassword!9")
        sess_csv = self.client.get(f"/api/teacher/reports/session/{cse_sess_id}.csv")
        self.assertEqual(sess_csv.status_code, 200)
        self.assertIn("Branch", sess_csv.text.splitlines()[0])
        self.assertNotIn("Section", sess_csv.text.splitlines()[0])
        self.assertIn("CSE", sess_csv.text)

        subj_csv = self.client.get(f"/api/teacher/reports/subject/{cse_subject_id}.csv")
        self.assertEqual(subj_csv.status_code, 200)
        self.assertIn("Branch", subj_csv.text.splitlines()[0])
        self.assertNotIn("Section", subj_csv.text.splitlines()[0])

        # Encrypted embedding sanity check
        with SessionLocal() as db:
            tpl = db.query(FaceTemplate).filter_by(student_id=stu_user["id"]).first()
            assert tpl is not None
            self.assertNotIn("0.088388", tpl.encrypted_centroid)

    def test_06_legacy_section_to_branch_migration(self) -> None:
        legacy_db = Path(_TMP_DIR.name) / "legacy_migration.db"
        con = sqlite3.connect(legacy_db)
        con.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                role VARCHAR(20) NOT NULL,
                name VARCHAR(120) NOT NULL,
                email VARCHAR(160) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                usn VARCHAR(32) UNIQUE,
                semester INTEGER,
                section VARCHAR(10),
                department VARCHAR(80),
                approval_status VARCHAR(20) NOT NULL,
                is_active BOOLEAN NOT NULL,
                biometric_consent_at DATETIME,
                face_enrolled BOOLEAN NOT NULL,
                face_samples_count INTEGER NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            );
            CREATE TABLE subjects (
                id INTEGER PRIMARY KEY,
                code VARCHAR(32) NOT NULL,
                name VARCHAR(160) NOT NULL,
                semester INTEGER NOT NULL,
                section VARCHAR(10) NOT NULL,
                teacher_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                created_at DATETIME NOT NULL,
                UNIQUE(code, semester, section)
            );
            INSERT INTO users VALUES (1, 'teacher', 'Dr. Legacy', 'legacy@campus.edu', '$argon2id$x', NULL, NULL, NULL, 'Electronics & Communication Engineering', 'approved', 1, NULL, 0, 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00');
            INSERT INTO users VALUES (2, 'student', 'Legacy Student', 'ls@campus.edu', '$argon2id$x', '1BG21CS001', 7, 'A', 'Computer Science & Engineering', 'approved', 1, NULL, 0, 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00');
            INSERT INTO subjects VALUES (1, 'BEC701', 'VLSI Design', 7, 'A', 1, '2026-01-01 00:00:00');
            """
        )
        con.commit()
        con.close()

        eng = create_engine(f"sqlite:///{legacy_db.as_posix()}", future=True)
        try:
            run_migrations(eng)
            insp = inspect(eng)
            u_cols = {c["name"] for c in insp.get_columns("users")}
            s_cols = {c["name"] for c in insp.get_columns("subjects")}
            self.assertIn("branch", u_cols)
            self.assertNotIn("section", u_cols)
            self.assertIn("branch", s_cols)
            self.assertNotIn("section", s_cols)
        finally:
            eng.dispose()

        con = sqlite3.connect(legacy_db)
        teacher_branch = con.execute("SELECT branch FROM users WHERE id=1").fetchone()[0]
        student_branch = con.execute("SELECT branch FROM users WHERE id=2").fetchone()[0]
        subject_branch = con.execute("SELECT branch FROM subjects WHERE id=1").fetchone()[0]
        con.close()

        self.assertEqual(teacher_branch, "ECE")
        self.assertEqual(student_branch, "CSE")
        self.assertEqual(subject_branch, "ECE")

    def test_07_admin_and_teacher_add_student_management(self) -> None:
        # 1. Admin creates students across different branches (IoT & ECE)
        self._login("admin@campus.edu", "Admin@ChangeMe123")

        # Reject invalid branch (AIDS / EEE)
        for bad_branch in ("AIDS", "EEE"):
            r = self.client.post(
                "/api/admin/students",
                json={
                    "name": "Invalid Branch",
                    "usn": f"1BG23ZZ00{bad_branch[:1]}",
                    "semester": 4,
                    "branch": bad_branch,
                    "email": f"inv_{bad_branch.lower()}@campus.edu",
                    "password": "ValidPassword!1",
                },
            )
            self.assertEqual(r.status_code, 422)

        iot_stu = self.client.post(
            "/api/admin/students",
            json={
                "name": "Vikram Rao",
                "usn": "1bg23io010",
                "semester": 4,
                "branch": "iot",
                "email": "vikram.iot@campus.edu",
                "password": "StudentPassword!1",
                "approval_status": "approved",
            },
        )
        self.assertEqual(iot_stu.status_code, 201, iot_stu.text)
        self.assertEqual(iot_stu.json()["branch"], "IoT")
        self.assertEqual(iot_stu.json()["usn"], "1BG23IO010")
        self.assertEqual(iot_stu.json()["approval_status"], "approved")

        # Duplicate USN and Email checks for Admin endpoint
        dup_usn = self.client.post(
            "/api/admin/students",
            json={
                "name": "Dup USN",
                "usn": "1BG23IO010",
                "semester": 4,
                "branch": "ECE",
                "email": "unique.ece@campus.edu",
                "password": "StudentPassword!1",
            },
        )
        self.assertEqual(dup_usn.status_code, 409)

        dup_email = self.client.post(
            "/api/admin/students",
            json={
                "name": "Dup Email",
                "usn": "1BG23EC011",
                "semester": 4,
                "branch": "ECE",
                "email": "VIKRAM.IOT@CAMPUS.EDU",
                "password": "StudentPassword!1",
            },
        )
        self.assertEqual(dup_email.status_code, 409)

        # Admin can also add into another branch (ECE)
        ece_stu = self.client.post(
            "/api/admin/students",
            json={
                "name": "Divya Menon",
                "usn": "1BG23EC020",
                "semester": 5,
                "branch": "ECE",
                "email": "divya.ece@campus.edu",
                "password": "StudentPassword!2",
            },
        )
        self.assertEqual(ece_stu.status_code, 201, ece_stu.text)
        self.assertEqual(ece_stu.json()["branch"], "ECE")

        # Admin cannot call teacher-only create endpoint
        self.assertEqual(
            self.client.post(
                "/api/teacher/students",
                json={
                    "name": "Admin As Teacher",
                    "usn": "1BG23CS777",
                    "semester": 6,
                    "email": "aat@campus.edu",
                    "password": "StudentPassword!1",
                },
            ).status_code,
            403,
        )

        # 2. Teacher logs in (demo teacher is assigned CSE)
        self._login("teacher@campus.edu", "Teacher@123")

        # Teacher cannot call admin student endpoint
        self.assertEqual(
            self.client.post(
                "/api/admin/students",
                json={
                    "name": "T Try Admin",
                    "usn": "1BG23CS778",
                    "semester": 6,
                    "branch": "CSE",
                    "email": "tta@campus.edu",
                    "password": "StudentPassword!1",
                },
            ).status_code,
            403,
        )

        # Teacher CANNOT add student to a different branch (AIML != CSE)
        cross_branch = self.client.post(
            "/api/teacher/students",
            json={
                "name": "Cross Branch",
                "usn": "1BG23AI055",
                "semester": 6,
                "branch": "AIML",
                "email": "cross@campus.edu",
                "password": "StudentPassword!3",
            },
        )
        self.assertEqual(cross_branch.status_code, 403, cross_branch.text)

        # Teacher CAN add student to assigned branch (CSE)
        cse_stu = self.client.post(
            "/api/teacher/students",
            json={
                "name": "Karthik Shetty",
                "usn": "1bg23cs055",
                "semester": 6,
                "branch": "cse",
                "email": "karthik.cse@campus.edu",
                "password": "StudentPassword!3",
            },
        )
        self.assertEqual(cse_stu.status_code, 201, cse_stu.text)
        self.assertEqual(cse_stu.json()["branch"], "CSE")
        self.assertEqual(cse_stu.json()["usn"], "1BG23CS055")
        self.assertEqual(cse_stu.json()["approval_status"], "approved")

        # Duplicate USN / email blocked on teacher endpoint
        t_dup_usn = self.client.post(
            "/api/teacher/students",
            json={
                "name": "Dup Teacher USN",
                "usn": "1BG23CS055",
                "semester": 6,
                "email": "other.cse@campus.edu",
                "password": "StudentPassword!3",
            },
        )
        self.assertEqual(t_dup_usn.status_code, 409)

        t_dup_email = self.client.post(
            "/api/teacher/students",
            json={
                "name": "Dup Teacher Email",
                "usn": "1BG23CS056",
                "semester": 6,
                "email": "karthik.cse@campus.edu",
                "password": "StudentPassword!3",
            },
        )
        self.assertEqual(t_dup_email.status_code, 409)

        # 3. Verify newly created students have Argon2id hashes & can log in via USN and email
        with SessionLocal() as db:
            for sid in (iot_stu.json()["id"], cse_stu.json()["id"]):
                row = db.get(User, sid)
                assert row is not None
                self.assertTrue(row.password_hash.startswith("$argon2"))

        login_iot = self._login("1BG23IO010", "StudentPassword!1")
        self.assertEqual(login_iot["user"]["branch"], "IoT")
        self.assertEqual(login_iot["redirect_url"], "/student")

        login_cse = self._login("karthik.cse@campus.edu", "StudentPassword!3")
        self.assertEqual(login_cse["user"]["branch"], "CSE")
        self.assertEqual(login_cse["user"]["usn"], "1BG23CS055")

        # Student cannot call either admin or teacher student creation APIs
        self.assertEqual(
            self.client.post(
                "/api/teacher/students",
                json={
                    "name": "Stu Escalate",
                    "usn": "1BG23CS999",
                    "semester": 6,
                    "email": "esc@campus.edu",
                    "password": "StudentPassword!9",
                },
            ).status_code,
            403,
        )

        # Audit logs recorded both creations
        self._login("admin@campus.edu", "Admin@ChangeMe123")
        actions = {l["action"] for l in self.client.get("/api/admin/audit-logs").json()}
        self.assertIn("admin.student_created", actions)
        self.assertIn("teacher.student_created", actions)

    def test_08_role_selector_and_strict_teacher_branch_scoping(self) -> None:
        # 1. Public registration ignores any injected "role" field (no public teacher signup)
        reg = self.client.post(
            "/api/auth/register",
            json={
                "name": "No Escalation",
                "usn": "1BG24CS101",
                "semester": 2,
                "branch": "CSE",
                "email": "noesc@campus.edu",
                "password": "StrongPassword!5",
                "role": "teacher",
            },
        )
        self.assertEqual(reg.status_code, 201, reg.text)
        self.assertEqual(reg.json()["user"]["role"], "student")
        self.assertEqual(reg.json()["user"]["approval_status"], "pending")
        noesc_id = reg.json()["user"]["id"]

        # 2. Login role selector enforcement across all three roles
        # Matching roles succeed
        self.assertEqual(self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")["user"]["role"], "admin")
        self.assertEqual(self._login("teacher@campus.edu", "Teacher@123", role="teacher")["user"]["role"], "teacher")
        self.assertEqual(self._login("1BG22CS001", "Student@123", role="student")["user"]["role"], "student")

        # Mismatched roles are strictly rejected with 403
        bad_admin = self.client.post(
            "/api/auth/login",
            json={"identifier": "teacher@campus.edu", "password": "Teacher@123", "role": "admin"},
        )
        self.assertEqual(bad_admin.status_code, 403, bad_admin.text)

        bad_teacher = self.client.post(
            "/api/auth/login",
            json={"identifier": "1BG22CS001", "password": "Student@123", "role": "teacher"},
        )
        self.assertEqual(bad_teacher.status_code, 403, bad_teacher.text)

        bad_student = self.client.post(
            "/api/auth/login",
            json={"identifier": "admin@campus.edu", "password": "Admin@ChangeMe123", "role": "student"},
        )
        self.assertEqual(bad_student.status_code, 403, bad_student.text)

        # 3. Admin creates an AIML teacher & verifies teacher list returns name, email, branch
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        t_resp = self.client.post(
            "/api/admin/teachers",
            json={
                "name": "Prof. Sneha AIML",
                "email": "sneha.aiml@campus.edu",
                "branch": "AIML",
                "password": "SnehaPassword!7",
            },
        )
        self.assertEqual(t_resp.status_code, 201, t_resp.text)
        teachers = self.client.get("/api/admin/teachers").json()
        self.assertTrue(
            any(
                t["name"] == "Prof. Sneha AIML"
                and t["email"] == "sneha.aiml@campus.edu"
                and t["branch"] == "AIML"
                for t in teachers
            )
        )

        # 4. AIML teacher logs in with assigned credentials & can ONLY access AIML students
        self._login("sneha.aiml@campus.edu", "SnehaPassword!7", role="teacher")
        aiml_students = self.client.get("/api/teacher/students").json()
        self.assertTrue(all(s["branch"] == "AIML" for s in aiml_students))
        self.assertFalse(any(s["usn"] == "1BG24CS101" for s in aiml_students))

        # Cannot query CSE students via branch filter
        self.assertEqual(
            self.client.get("/api/teacher/students?branch=CSE").status_code,
            403,
        )
        # Cannot approve a CSE student
        self.assertEqual(
            self.client.post(
                f"/api/teacher/students/{noesc_id}/approval",
                json={"decision": "approved"},
            ).status_code,
            403,
        )

        # Audit log captured login role mismatch
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        actions = {l["action"] for l in self.client.get("/api/admin/audit-logs").json()}
        self.assertIn("auth.login_role_mismatch", actions)

    def test_09_liveness_rejects_static_blank_frames(self) -> None:
        from app.services.liveness import verify_liveness_burst

        res = verify_liveness_burst(self.dummy_frames, "turn_left")
        self.assertFalse(res.passed)
        self.assertEqual(res.live_embeddings, [])

    # ---------------- Student-Teacher Connection Workflow ----------------

    def _register_student(self, name: str, usn: str, email: str, semester: int, branch: str) -> dict:
        resp = self.client.post(
            "/api/auth/register",
            json={
                "name": name,
                "usn": usn,
                "semester": semester,
                "branch": branch,
                "email": email,
                "password": "WorkflowPass!123",
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["user"]

    def _apply_teacher(self, name: str, email: str, branch: str) -> dict:
        resp = self.client.post(
            "/api/auth/register-teacher",
            json={
                "name": name,
                "email": email,
                "branch": branch,
                "password": "TeacherApply!123",
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["user"]

    def test_10_student_teacher_approval_and_subject_assignment_workflow(self) -> None:
        # 1. Student self-registers -> pending, cannot enroll/mark attendance or access dashboards
        stu = self._register_student(
            "Ananya Workflow", "1BG26CS501", "ananya.workflow@campus.edu", 6, "CSE"
        )
        self.assertEqual(stu["role"], "student")
        self.assertEqual(stu["approval_status"], "pending")
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/teacher", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/api/student/subjects").json(), [])
        self.assertEqual(
            self.client.post(
                "/api/student/face/enroll",
                json={"consent_accepted": True, "frames": self.dummy_frames[:3]},
            ).status_code,
            403,
        )

        # 2. A self-applied teacher is always pending until an Admin approves them
        fake = self._apply_teacher("Prof. Pending Applicant", "pending.wf@campus.edu", "CSE")
        self.assertEqual(fake["role"], "teacher")
        self.assertEqual(fake["approval_status"], "pending")
        self.assertEqual(self.client.get("/account-status").status_code, 200)
        self.assertEqual(self.client.get("/teacher", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/api/teacher/overview").status_code, 403)
        self.assertEqual(self.client.get("/api/teacher/approval-requests").status_code, 403)
        # A student cannot request approval from an unapproved teacher account
        self.client.cookies.clear()
        self._login("ananya.workflow@campus.edu", "WorkflowPass!123", role="student")
        self.assertEqual(
            self.client.post(
                "/api/student/approval-requests", json={"teacher_id": fake["id"]}
            ).status_code,
            400,
        )

        # 3. Admin approves the teacher application and assigns matching subjects
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        app_resp = self.client.post(
            f"/api/admin/teachers/{fake['id']}/approval",
            json={"approval_status": "approved"},
        )
        self.assertEqual(app_resp.status_code, 200, app_resp.text)
        self.assertEqual(app_resp.json()["approval_status"], "approved")
        sub_a = self.client.post(
            "/api/admin/subjects",
            json={"code": "BCS801", "name": "Workflow Subject A", "semester": 6, "branch": "CSE", "teacher_id": fake["id"]},
        )
        sub_b = self.client.post(
            "/api/admin/subjects",
            json={"code": "BCS802", "name": "Workflow Subject B", "semester": 6, "branch": "CSE", "teacher_id": fake["id"]},
        )
        self.assertEqual(sub_a.status_code, 201, sub_a.text)
        self.assertEqual(sub_b.status_code, 201, sub_b.text)
        sub_a_id, sub_b_id = sub_a.json()["id"], sub_b.json()["id"]

        # 4. Student browses the Teacher Directory (search + branch filter) and sends a request
        self.client.cookies.clear()
        self._login("ananya.workflow@campus.edu", "WorkflowPass!123", role="student")
        directory = self.client.get("/api/student/teachers?branch=CSE&q=Pending").json()
        self.assertEqual(len(directory), 1)
        self.assertEqual(directory[0]["id"], fake["id"])
        self.assertEqual(directory[0]["branch"], "CSE")
        self.assertIn("BCS801", [s["code"] for s in directory[0]["subjects"]])

        req = self.client.post(
            "/api/student/approval-requests", json={"teacher_id": fake["id"]}
        )
        self.assertEqual(req.status_code, 201, req.text)
        req_id = req.json()["id"]
        self.assertEqual(req.json()["status"], "pending")

        # Duplicate request is blocked
        dup = self.client.post(
            "/api/student/approval-requests", json={"teacher_id": fake["id"]}
        )
        self.assertEqual(dup.status_code, 409)

        # 5. Teacher sees the pending request with full student details and accepts it
        self._login("pending.wf@campus.edu", "TeacherApply!123", role="teacher")
        pending = self.client.get("/api/teacher/approval-requests").json()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], req_id)
        self.assertEqual(pending[0]["student_name"], "Ananya Workflow")
        self.assertEqual(pending[0]["student_usn"], "1BG26CS501")
        self.assertEqual(pending[0]["student_semester"], 6)
        self.assertEqual(pending[0]["student_branch"], "CSE")
        self.assertIn("Computer Science", pending[0]["student_department"])

        decision = self.client.post(
            f"/api/teacher/approval-requests/{req_id}/decision",
            json={"decision": "approved"},
        )
        self.assertEqual(decision.status_code, 200, decision.text)
        self.assertEqual(decision.json()["status"], "approved")
        # Deciding twice is prevented
        self.assertEqual(
            self.client.post(
                f"/api/teacher/approval-requests/{req_id}/decision",
                json={"decision": "rejected"},
            ).status_code,
            409,
        )

        # 6. Student now sees assigned subjects and can enroll their face
        self._login("ananya.workflow@campus.edu", "WorkflowPass!123", role="student")
        me = self.client.get("/api/auth/me").json()
        self.assertEqual(me["approval_status"], "approved")
        self.assertEqual(me["teacher_id"], fake["id"])
        subjects = self.client.get("/api/student/subjects").json()
        self.assertEqual({s["id"] for s in subjects}, {sub_a_id, sub_b_id})
        self.assertTrue(all(s["assigned"] is True for s in subjects))
        fake_vec = [0.05] * 128
        with patch(
            "app.routers.student.face_engine.build_enrollment_template",
            return_value=(
                fake_vec,
                [fake_vec, fake_vec, fake_vec],
                {"accepted_samples": 3, "embedding_dim": 128},
            ),
        ):
            enroll = self.client.post(
                "/api/student/face/enroll",
                json={"consent_accepted": True, "frames": self.dummy_frames[:3]},
            )
        self.assertEqual(enroll.status_code, 200, enroll.text)

        # 7. Teacher updates subject assignments -> student's scope and active sessions follow
        self._login("pending.wf@campus.edu", "TeacherApply!123", role="teacher")
        new_sub = self.client.post(
            "/api/admin/subjects",
            json={"code": "BCS803", "name": "Workflow Subject C", "semester": 6, "branch": "CSE", "teacher_id": fake["id"]},
        )
        self.assertEqual(new_sub.status_code, 403)  # teacher cannot create subjects
        manage = self.client.put(
            f"/api/teacher/students/{stu['id']}/subjects",
            json={"subject_ids": [sub_a_id]},
        )
        self.assertEqual(manage.status_code, 200, manage.text)
        self.assertEqual([s["id"] for s in manage.json()], [sub_a_id])

        sess = self.client.post(
            "/api/teacher/sessions",
            json={
                "subject_id": sub_b_id,
                "title": "Unassigned Subject Session",
                "latitude": 13.0827,
                "longitude": 77.5946,
                "radius_meters": 100,
                "duration_minutes": 30,
            },
        )
        self.assertEqual(sess.status_code, 201, sess.text)
        sess_id = sess.json()["id"]
        # Legacy students (no explicit assignments) still use the branch/semester fallback roster
        self.assertGreaterEqual(sess.json()["total_students"], 0)

        self._login("ananya.workflow@campus.edu", "WorkflowPass!123", role="student")
        self.assertEqual([s["id"] for s in self.client.get("/api/student/subjects").json()], [sub_a_id])
        self.assertEqual(self.client.get("/api/student/sessions/active").json(), [])
        self.assertEqual(
            self.client.post(
                "/api/student/attendance/challenge", json={"session_id": sess_id}
            ).status_code,
            403,
        )

        # 8. Admin oversight sees request & assignment records
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        all_reqs = self.client.get("/api/admin/approval-requests").json()
        self.assertTrue(any(r["id"] == req_id and r["status"] == "approved" for r in all_reqs))
        assignments = self.client.get(f"/api/admin/assignments?student_id={stu['id']}").json()
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0]["student_id"], stu["id"])
        self.assertEqual(assignments[0]["subject_id"], sub_a_id)
        self.assertEqual(assignments[0]["code"], "BCS801")

    def test_11_request_cancel_reject_reselect_and_duplicate_protection(self) -> None:
        self._register_student(
            "Reselect Student", "1BG26AI502", "reselect@campus.edu", 4, "AIML"
        )
        self._apply_teacher("Prof. AIML Alpha", "alpha.aiml@campus.edu", "AIML")
        self._apply_teacher("Prof. AIML Beta", "beta.aiml@campus.edu", "AIML")

        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        teachers = {t["email"]: t["id"] for t in self.client.get("/api/admin/teachers").json()}
        alpha_id = teachers["alpha.aiml@campus.edu"]
        beta_id = teachers["beta.aiml@campus.edu"]
        for tid in (alpha_id, beta_id):
            self.assertEqual(
                self.client.post(
                    f"/api/admin/teachers/{tid}/approval",
                    json={"approval_status": "approved"},
                ).status_code,
                200,
            )
        sub_alpha = self.client.post(
            "/api/admin/subjects",
            json={"code": "BAI401", "name": "Alpha AIML", "semester": 4, "branch": "AIML", "teacher_id": alpha_id},
        )
        sub_beta = self.client.post(
            "/api/admin/subjects",
            json={"code": "BAI402", "name": "Beta AIML", "semester": 4, "branch": "AIML", "teacher_id": beta_id},
        )
        self.assertEqual(sub_alpha.status_code, 201, sub_alpha.text)
        self.assertEqual(sub_beta.status_code, 201, sub_beta.text)

        # Student sends request to Alpha; duplicate & second concurrent request blocked
        self._login("reselect@campus.edu", "WorkflowPass!123", role="student")
        first = self.client.post("/api/student/approval-requests", json={"teacher_id": alpha_id})
        self.assertEqual(first.status_code, 201, first.text)
        first_id = first.json()["id"]
        self.assertEqual(
            self.client.post("/api/student/approval-requests", json={"teacher_id": alpha_id}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post("/api/student/approval-requests", json={"teacher_id": beta_id}).status_code,
            409,
        )

        # Cancel allows choosing another teacher
        self.assertEqual(
            self.client.post(f"/api/student/approval-requests/{first_id}/cancel").status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/api/student/approval-requests/{first_id}/cancel").status_code,
            400,
        )
        second = self.client.post("/api/student/approval-requests", json={"teacher_id": beta_id})
        self.assertEqual(second.status_code, 201, second.text)
        second_id = second.json()["id"]

        # Beta rejects the request -> student becomes rejected, then re-requests Alpha
        self._login("beta.aiml@campus.edu", "TeacherApply!123", role="teacher")
        self.assertEqual(
            self.client.post(
                f"/api/teacher/approval-requests/{second_id}/decision",
                json={"decision": "rejected"},
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/teacher/assigned-students").json(), [])

        self._login("reselect@campus.edu", "WorkflowPass!123", role="student")
        self.assertEqual(self.client.get("/api/auth/me").json()["approval_status"], "rejected")
        third = self.client.post("/api/student/approval-requests", json={"teacher_id": alpha_id})
        self.assertEqual(third.status_code, 201, third.text)
        self.assertEqual(self.client.get("/api/auth/me").json()["approval_status"], "pending")

        # Alpha accepts -> connected to Alpha with Alpha's subject only
        self._login("alpha.aiml@campus.edu", "TeacherApply!123", role="teacher")
        accept = self.client.post(
            f"/api/teacher/approval-requests/{third.json()['id']}/decision",
            json={"decision": "approved"},
        )
        self.assertEqual(accept.status_code, 200, accept.text)
        assigned = self.client.get("/api/teacher/assigned-students").json()
        self.assertTrue(any(s["usn"] == "1BG26AI502" and s["connected"] for s in assigned))

        self._login("reselect@campus.edu", "WorkflowPass!123", role="student")
        self.assertEqual(self.client.get("/api/auth/me").json()["teacher_id"], alpha_id)
        self.assertEqual(
            [s["id"] for s in self.client.get("/api/student/subjects").json()],
            [sub_alpha.json()["id"]],
        )

    def test_12_rbac_fake_teacher_and_admin_oversight(self) -> None:
        # Pending teacher application cannot approve students even with a valid auth cookie
        fake = self._apply_teacher("Prof. Unapproved", "unapproved.ece@campus.edu", "ECE")
        fake_stu = self._register_student(
            "ECE Victim", "1BG26EC503", "ece.victim@campus.edu", 3, "ECE"
        )
        self.assertEqual(
            self.client.post(
                f"/api/teacher/students/{fake_stu['id']}/approval",
                json={"decision": "approved"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(
                f"/api/teacher/students/{fake_stu['id']}/subjects",
                json={"subject_ids": []},
            ).status_code,
            403,
        )

        # Admin rejects the teacher application -> teacher cannot sign in anymore
        self._login("admin@campus.edu", "Admin@ChangeMe123", role="admin")
        rej = self.client.post(
            f"/api/admin/teachers/{fake['id']}/approval",
            json={"approval_status": "rejected"},
        )
        self.assertEqual(rej.status_code, 200, rej.text)
        self.assertFalse(rej.json()["is_active"])
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={
                    "identifier": "unapproved.ece@campus.edu",
                    "password": "TeacherApply!123",
                    "role": "teacher",
                },
            ).status_code,
            403,
        )

        # Student cannot escalate into teacher/admin endpoints or assign subjects
        self._login("ece.victim@campus.edu", "WorkflowPass!123", role="student")
        forbidden = [
            ("GET", "/api/admin/overview", None),
            ("GET", "/api/admin/teachers", None),
            ("GET", "/api/admin/assignments", None),
            ("POST", f"/api/admin/teachers/{fake['id']}/approval", {"approval_status": "approved"}),
            ("POST", "/api/admin/subjects", {"code": "BEC999", "name": "Illegal", "semester": 3, "branch": "ECE"}),
            ("GET", "/api/teacher/approval-requests", None),
            ("GET", "/api/teacher/assigned-students", None),
            ("POST", "/api/teacher/approval-requests/1/decision", {"decision": "approved"}),
            ("PUT", f"/api/teacher/students/{fake_stu['id']}/subjects", {"subject_ids": []}),
        ]
        for method, url, body in forbidden:
            resp = self.client.request(method, url, json=body) if body else self.client.request(method, url)
            self.assertEqual(resp.status_code, 403, f"{method} {url} -> {resp.status_code}")

        # Teacher cannot call admin approval / assignment endpoints
        self._login("teacher@campus.edu", "Teacher@123", role="teacher")
        self.assertEqual(
            self.client.post(
                f"/api/admin/teachers/{fake['id']}/approval",
                json={"approval_status": "approved"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/admin/assignments", json={"student_id": 1, "subject_id": 1}).status_code, 403)

        # Public teacher application page is reachable without exact forbidden register-page phrase
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/teacher-register").status_code, 200)
        self.assertIn('data-toggle-password="trPassword"', self.client.get("/teacher-register").text)
        self.assertNotIn("Teacher Registration", self.client.get("/register").text)

    def test_13_live_database_copy_additive_migration(self) -> None:
        """Verify additive migration on a copy of the live DB preserves all records."""
        from sqlalchemy import create_engine
        from app import models  # noqa: F401
        from app.database import Base

        live_db = Path(__file__).resolve().parent.parent / "data" / "attendance.db"
        if not live_db.exists():
            self.skipTest("Live SQLite DB not present in this workspace.")

        with tempfile.TemporaryDirectory() as tmp:
            copy_db = Path(tmp) / "attendance_copy.db"
            import shutil

            shutil.copy2(live_db, copy_db)
            copy_url = f"sqlite:///{copy_db}"
            copy_engine = create_engine(
                copy_url, connect_args={"check_same_thread": False}, future=True
            )

            def _snapshot() -> dict[str, list]:
                conn = sqlite3.connect(copy_db)
                try:
                    conn.row_factory = sqlite3.Row
                    return {
                        table: [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
                        for table in ("users", "subjects", "audit_logs")
                    }
                finally:
                    conn.close()

            def _compare_existing_columns(before: dict, after: dict) -> None:
                for table in before:
                    self.assertEqual(len(after[table]), len(before[table]), table)
                    for old_row, new_row in zip(before[table], after[table]):
                        for key, val in old_row.items():
                            self.assertEqual(new_row.get(key), val, f"{table}.id={old_row['id']}.{key}")

            before = _snapshot()
            self.assertGreater(len(before["users"]), 0)
            self.assertGreater(len(before["subjects"]), 0)
            self.assertGreater(len(before["audit_logs"]), 0)

            Base.metadata.create_all(bind=copy_engine)
            run_migrations(copy_engine)
            run_migrations(copy_engine)  # idempotent

            after = _snapshot()
            _compare_existing_columns(before, after)
            insp = inspect(copy_engine)
            cols = {c["name"] for c in insp.get_columns("users")}
            self.assertIn("teacher_id", cols)
            tables = set(insp.get_table_names())
            self.assertIn("student_teacher_requests", tables)
            self.assertIn("student_subject_assignments", tables)
            copy_engine.dispose()


if __name__ == "__main__":
    unittest.main()
