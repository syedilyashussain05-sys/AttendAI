# AttendAI — AI-Based Face Recognition Attendance System with GPS Verification

A complete, production-ready, deployable web application where **Admins**, **Teachers**, and **Students** access **one unified website URL** from their own phones, tablets, or laptops.

Attendance is committed only after **all** server-side checks pass:
1. **Role-Based Authentication** (Argon2id + HttpOnly signed JWT session cookie)
2. **Account Approval & Enrollment Status** (approved by teacher/admin + face enrolled)
3. **Active Session & Class Scope** (matches student semester & section, not expired)
4. **Duplicate Prevention** (application check + PostgreSQL/SQLite unique constraint)
5. **GPS Geofence Verification** (HTML5 Geolocation API + Geopy geodesic distance)
6. **Multi-Frame Liveness Detection** (randomized single-use nonce challenge, pose/motion delta, anti-glare & sharpness heuristics)
7. **AI Face Recognition** (OpenCV **YuNet** detector + pretrained **SFace** 128-D deep recognition model matched against Fernet-encrypted embeddings)

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | HTML5, CSS3, Vanilla JavaScript, Bootstrap 5, Bootstrap Icons, Leaflet Map |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, Pydantic |
| **Face Detection** | OpenCV Zoo **YuNet** (`face_detection_yunet_2023mar.onnx`, 5 facial landmarks) |
| **AI Face Recognition** | OpenCV Zoo **SFace** (`face_recognition_sface_2021dec.onnx`, 128-D cosine similarity) |
| **GPS Verification** | HTML5 Geolocation API (`enableHighAccuracy: true`) + **Geopy** geodesic distance |
| **Database** | **SQLite** (local development) & **PostgreSQL** (production) via SQLAlchemy 2.x |
| **Security** | Argon2id password hashing, HttpOnly SameSite JWT cookies, Fernet AES-128-CBC + HMAC biometric encryption, audit logging, CSV formula-injection neutralization |

---

## Three Role-Based Modules

### 1. Admin (`/admin`)
- Create, edit, activate/deactivate, reset password, and delete **teacher accounts**.
- View, filter, approve/reject, suspend, delete **users**, and reset student **biometric templates**.
- Create, edit, delete **subjects** by code, semester, section, and assigned teacher.
- Monitor KPIs, AI engine status, and the full **security audit log**.

### 2. Teacher (`/teacher`)
- Approve or reject pending **student registrations**.
- Create **subject-wise attendance sessions** with classroom GPS pin (one-click "Use My GPS" or interactive map), permitted radius (meters), and duration (minutes).
- View live session countdown timers, close or delete sessions.
- Inspect present/absent rosters with face similarity, liveness score, and GPS distance.
- View subject-wise **attendance percentages** and download **CSV reports** (per session & subject summary).

### 3. Student (`/student`)
- Register with **Name, USN, Semester, Section**, Department, Email, and Password.
- Sign in using **Email or USN** from any smartphone or computer.
- Complete **biometric face enrollment** with explicit privacy consent (3–5 frames; raw photos discarded immediately).
- Complete live **GPS + Liveness Challenge + AI Face Verification** to mark attendance.
- View personal subject-wise percentages and chronological attendance history.
- Right to erasure: delete your own encrypted facial template anytime.

---

## Quick Start (Local Development)

### 1. Create & activate a virtual environment
```bash
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables
```bash
copy .env.example .env   # Windows
# cp .env.example .env   # macOS / Linux
```

### 4. Download pretrained OpenCV YuNet & SFace models
```bash
python scripts/download_models.py
```
*(Models are stored in `./models/`. The app also auto-downloads them on startup if `AUTO_DOWNLOAD_MODELS=true`.)*

### 5. Run the application
```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Open: **http://localhost:8000**

---

## Default Demo Accounts (when `SEED_DEMO_DATA=true`)

| Role | Login Identifier | Password |
|---|---|---|
| **Admin** | `admin@campus.edu` | `Admin@ChangeMe123` |
| **Teacher** | `teacher@campus.edu` | `Teacher@123` |
| **Student** | `1BG22CS001` (or `student@campus.edu`) | `Student@123` |

> **Important:** Set `SEED_DEMO_DATA=false` and configure strong `ADMIN_PASSWORD`, `SECRET_KEY`, and `BIOMETRIC_ENCRYPTION_KEY` values before deploying to production!

---

## Running Automated Tests

```bash
python -m unittest discover -s tests -v
```

---

## Production Deployment

> **Crucial Browser Requirement (Mobile Camera & GPS):**  
> Modern browsers (Chrome, Safari, Edge) **require HTTPS** for `navigator.mediaDevices.getUserMedia` (camera) and `navigator.geolocation` (GPS) on any domain other than `localhost`. Deploy behind HTTPS (Render, Railway, Fly.io, or Nginx + Let's Encrypt) so students and teachers on smartphones can grant camera and GPS access seamlessly!

### Option A: Render (Recommended — One-Click Blueprint)
1. Push this repository to GitHub/GitLab.
2. In Render Dashboard, click **New + → Blueprint** and select this repo (uses `render.yaml`).
3. Set your `ADMIN_PASSWORD` and generate a `BIOMETRIC_ENCRYPTION_KEY`:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
4. Render builds the Dockerfile (with YuNet & SFace ONNX models baked in), provisions PostgreSQL, sets HTTPS automatically, and connects `DATABASE_URL`.

### Option B: Docker Compose (VPS / Campus Server with PostgreSQL)
```bash
# Generate keys and put them in .env:
#   SECRET_KEY=<random 48+ chars>
#   BIOMETRIC_ENCRYPTION_KEY=<fernet key>
#   POSTGRES_PASSWORD=<strong db password>
docker compose up --build -d
```
Put a reverse proxy (Caddy / Nginx + Certbot) in front of port `8000` for HTTPS, then set `COOKIE_SECURE=true`.

### Option C: Railway / Heroku / Fly.io
- Both `Dockerfile` and `Procfile` are included.
- Attach a managed PostgreSQL database (`DATABASE_URL` is auto-normalized for `postgres://` and `postgresql://`).
- Set `APP_ENV=production`, `COOKIE_SECURE=true`, `SEED_DEMO_DATA=false`, `SECRET_KEY`, `BIOMETRIC_ENCRYPTION_KEY`, `ADMIN_EMAIL`, and `ADMIN_PASSWORD`.

---

## Security & Privacy Highlights

- **Password Security**: Argon2id hashing (`argon2-cffi`).
- **Biometric Protection**: Raw camera frames are processed exclusively in memory and never saved to disk. Extracted 128-D embeddings are encrypted at rest using **Fernet (AES-128-CBC + HMAC-SHA256)**.
- **RBAC Enforcement**: Every API endpoint verifies JWT identity and exact role (`admin`, `teacher`, `student`) server-side. Cross-role access returns HTTP `403`.
- **Anti-Proxy Controls**: Geopy geodesic geofence, accuracy threshold check, single-use 90-second liveness challenge nonces (prevents replay attacks), multi-frame motion/glare/sharpness checks, and DB unique constraint `(session_id, student_id)`.
- **CSV Safety**: Spreadsheet formula-injection prefixes (`=`, `+`, `-`, `@`) are neutralized on export.
