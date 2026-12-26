/* Student Portal JavaScript: Face Enrollment, Live GPS + Liveness + AI Attendance */
(() => {
  const {
    api,
    showToast,
    escapeHtml,
    formatDateTime,
    formatRemaining,
    getDevicePosition,
    startCamera,
    stopCamera,
    captureFrameDataUrl,
    branchLabel,
  } = window.AttendAI;

  let studentState = null;
  let minEnrollmentSamples = 3;
  let activeSessions = [];
  let countdownTimer = null;
  let approvalRequestsCache = [];

  // Enrollment camera state
  let enrollStream = null;
  let enrollFrames = [];

  // Verification modal state
  let verifyModal = null;
  let verifyStream = null;
  let selectedSession = null;
  let lockedGps = null;
  let currentChallenge = null;

  const canvasEl = () => document.getElementById("captureCanvas");

  async function loadOverview() {
    const data = await api("/api/student/overview");
    studentState = data.student;
    minEnrollmentSamples = data.min_enrollment_samples || 3;

    document.getElementById("sKpiLive").textContent = data.metrics.active_sessions;
    document.getElementById("sKpiAttended").textContent = data.metrics.attended_sessions;
    document.getElementById("sKpiPct").textContent = `${data.metrics.overall_percentage}%`;

    const faceIcon = document.getElementById("sKpiFaceIcon");
    const faceText = document.getElementById("sKpiFaceText");
    const enrollBadge = document.getElementById("enrollStatusBadge");
    const deleteFaceBtn = document.getElementById("deleteFaceBtn");

    if (studentState.face_enrolled) {
      faceIcon.className = "kpi-icon bg-soft-success";
      faceIcon.innerHTML = '<i class="bi bi-person-check-fill"></i>';
      faceText.textContent = "Enrolled";
      enrollBadge.className = "badge bg-soft-success";
      enrollBadge.textContent = `Enrolled (${studentState.face_samples_count} samples)`;
      deleteFaceBtn.classList.remove("d-none");
    } else {
      faceIcon.className = "kpi-icon bg-soft-warning";
      faceIcon.innerHTML = '<i class="bi bi-person-exclamation"></i>';
      faceText.textContent = "Pending";
      enrollBadge.className = "badge bg-soft-warning";
      enrollBadge.textContent = "Not Enrolled";
      deleteFaceBtn.classList.add("d-none");
    }

    const banner = document.getElementById("approvalBanner");
    const cta = `<button class="btn btn-sm btn-warning ms-2" type="button" data-goto-teachers="1"><i class="bi bi-person-plus me-1"></i>Request Teacher Approval</button>`;
    if (studentState.approval_status === "pending") {
      banner.className = "alert alert-warning mb-4";
      banner.innerHTML = `<i class="bi bi-hourglass-split me-2"></i><strong>Approval Pending:</strong> Your registration (${escapeHtml(studentState.usn)}) is awaiting approval from a teacher or administrator. You cannot mark attendance until approved. ${cta}`;
    } else if (studentState.approval_status === "rejected") {
      banner.className = "alert alert-danger mb-4";
      banner.innerHTML = `<i class="bi bi-x-circle-fill me-2"></i><strong>Registration Rejected:</strong> Select an approved teacher in your branch to send a new approval request, or contact an administrator. ${cta}`;
    } else if (!studentState.face_enrolled) {
      banner.className = "alert alert-info mb-4";
      banner.innerHTML = `<i class="bi bi-camera-fill me-2"></i><strong>Next Step:</strong> Your account is approved! Open the <strong>Face Enrollment</strong> tab to register your encrypted biometric profile before marking attendance.`;
    } else {
      banner.className = "alert d-none mb-4";
    }
  }

  async function loadAssignedSubjects() {
    const container = document.getElementById("assignedSubjectsList");
    const countBadge = document.getElementById("assignedSubjectCount");
    if (!container) return;
    if (studentState && studentState.approval_status !== "approved") {
      countBadge.textContent = "Locked until approved";
      container.innerHTML = `<div class="small text-muted"><i class="bi bi-lock me-1"></i>Your subjects will appear here once a teacher approves your account.</div>`;
      return;
    }
    const subjects = await api("/api/student/subjects");
    countBadge.textContent = `${subjects.length} subject${subjects.length === 1 ? "" : "s"}`;
    if (!subjects.length) {
      container.innerHTML = `<div class="small text-muted">No subjects assigned yet. Ask your teacher to assign subjects from the Teacher Workspace.</div>`;
      return;
    }
    container.innerHTML = subjects
      .map(
        (s) => `
        <div class="border rounded-3 px-3 py-2 bg-light d-flex align-items-center gap-2">
          <i class="bi bi-journal-text text-primary"></i>
          <div>
            <div class="fw-semibold small font-mono">${escapeHtml(s.code)} &middot; ${escapeHtml(s.name)}</div>
            <div class="text-muted" style="font-size:0.75rem;">Sem ${s.semester} &middot; ${escapeHtml(s.branch)} &middot; ${escapeHtml(s.teacher_name || "Faculty TBA")}</div>
          </div>
        </div>`
      )
      .join("");
  }

  function initTeacherDirectoryFilters() {
    const branchSelect = document.getElementById("teacherDirectoryBranch");
    if (!branchSelect || branchSelect.options.length > 1) return;
    api("/api/meta/branches")
      .then((branches) => {
        branches.forEach((b) => {
          const opt = document.createElement("option");
          opt.value = b.code;
          opt.textContent = `${b.label} (${b.code})`;
          branchSelect.appendChild(opt);
        });
      })
      .catch(() => {});
  }

  async function loadTeacherDirectory() {
    const container = document.getElementById("teacherDirectoryList");
    if (!container) return;
    const q = document.getElementById("teacherDirectorySearch").value.trim();
    const branch = document.getElementById("teacherDirectoryBranch").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (branch) params.set("branch", branch);
    const teachers = await api(`/api/student/teachers${params.toString() ? "?" + params.toString() : ""}`);
    const pendingRequest = approvalRequestsCache.find((r) => r.status === "pending");
    const alreadyApproved = studentState && studentState.approval_status === "approved";

    if (!teachers.length) {
      container.innerHTML = `<div class="col-12 text-center text-muted py-4 small">No approved teachers found for your search.</div>`;
      return;
    }

    container.innerHTML = teachers
      .map((t) => {
        const myRequest = approvalRequestsCache.find((r) => r.teacher_id === t.id);
        const sameBranch = studentState && studentState.branch === t.branch;
        let action = "";
        if (alreadyApproved) {
          action = `<span class="badge bg-soft-success px-3 py-2"><i class="bi bi-check-circle me-1"></i>Account Approved</span>`;
        } else if (myRequest && myRequest.status === "pending") {
          action = `<span class="badge bg-soft-warning px-3 py-2"><i class="bi bi-hourglass me-1"></i>Request Pending</span>`;
        } else if (myRequest && myRequest.status === "approved") {
          action = `<span class="badge bg-soft-success px-3 py-2">Approved by this teacher</span>`;
        } else if (pendingRequest) {
          action = `<button class="btn btn-outline-secondary btn-sm" disabled title="Cancel your pending request first">Pending with another teacher</button>`;
        } else if (!sameBranch) {
          action = `<button class="btn btn-outline-secondary btn-sm" disabled title="Select a teacher from ${escapeHtml(studentState ? studentState.branch : "your branch")}">Different Branch</button>`;
        } else {
          action = `<button class="btn btn-primary btn-sm fw-semibold" data-request-teacher="${t.id}"><i class="bi bi-person-plus me-1"></i>Request Teacher Approval</button>`;
        }

        const subjectsHtml = t.subjects.length
          ? t.subjects
              .map(
                (s) =>
                  `<span class="badge bg-soft-slate font-mono me-1 mb-1">${escapeHtml(s.code)} &middot; Sem ${s.semester}</span>`
              )
              .join("")
          : `<span class="small text-muted">No subjects assigned yet</span>`;

        return `
          <div class="col-md-6">
            <div class="border rounded-3 p-3 h-100 d-flex flex-column justify-content-between bg-white">
              <div>
                <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                  <div>
                    <div class="fw-bold mb-0">${escapeHtml(t.name)}</div>
                    <div class="small text-muted">${escapeHtml(t.department || "Faculty")}</div>
                  </div>
                  <span class="badge bg-soft-primary font-mono">${escapeHtml(t.branch || "—")}</span>
                </div>
                <div class="small text-muted mb-2"><i class="bi bi-envelope me-1"></i>${escapeHtml(t.email)}</div>
                <div class="mb-3"><div class="small fw-semibold text-dark mb-1">Subjects:</div>${subjectsHtml}</div>
              </div>
              <div>${action}</div>
            </div>
          </div>`;
      })
      .join("");
  }

  async function loadApprovalRequests() {
    const container = document.getElementById("approvalRequestsList");
    if (!container) return;
    approvalRequestsCache = await api("/api/student/approval-requests");
    if (!approvalRequestsCache.length) {
      container.innerHTML = `<div class="text-muted small py-2">You have not sent any approval requests yet. Browse the Teacher Directory above to request approval.</div>`;
      return;
    }
    const badgeClass = {
      pending: "bg-soft-warning",
      approved: "bg-soft-success",
      rejected: "bg-soft-danger",
      cancelled: "bg-soft-slate",
    };
    container.innerHTML = approvalRequestsCache
      .map(
        (r) => `
        <div class="d-flex flex-column flex-sm-row justify-content-between align-items-sm-center gap-2 border rounded-3 p-3 bg-light">
          <div>
            <div class="fw-semibold small">${escapeHtml(r.teacher_name || "Teacher")} <span class="text-muted font-mono">(${escapeHtml(r.teacher_branch || "—")})</span>
              <span class="badge ${badgeClass[r.status] || "bg-soft-slate"} text-capitalize ms-1">${escapeHtml(r.status)}</span>
            </div>
            <div class="text-muted" style="font-size:0.78rem;">Sent ${escapeHtml(formatDateTime(r.created_at))}${r.message ? ` &middot; "${escapeHtml(r.message)}"` : ""}</div>
          </div>
          ${
            r.status === "pending"
              ? `<button class="btn btn-outline-danger btn-sm" data-cancel-request="${r.id}"><i class="bi bi-x-lg me-1"></i>Cancel</button>`
              : ""
          }
        </div>`
      )
      .join("");
  }

  async function requestTeacherApproval(teacherId) {
    try {
      const res = await api("/api/student/approval-requests", {
        method: "POST",
        body: { teacher_id: Number(teacherId) },
      });
      showToast(`Approval request sent to ${res.teacher_name}.`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  async function cancelApprovalRequest(requestId) {
    try {
      const res = await api(`/api/student/approval-requests/${requestId}/cancel`, { method: "POST" });
      showToast(res.message, "warning");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  async function loadActiveSessions() {
    activeSessions = await api("/api/student/sessions/active");
    const container = document.getElementById("activeSessionsList");
    if (!activeSessions.length) {
      container.innerHTML = `
        <div class="text-center py-5 border rounded-3 bg-light text-muted">
          <i class="bi bi-calendar-x fs-2 d-block mb-2 opacity-50"></i>
          <div class="fw-semibold">No live attendance sessions right now</div>
          <div class="small">When your teacher opens a session for your branch &amp; semester, it will appear here.</div>
        </div>`;
      return;
    }

    container.innerHTML = activeSessions
      .map((s) => {
        const disabledReason = s.already_marked
          ? "marked"
          : studentState && studentState.approval_status !== "approved"
          ? "unapproved"
          : studentState && !studentState.face_enrolled
          ? "noface"
          : "";
        let actionHtml = "";
        if (disabledReason === "marked") {
          actionHtml = `<span class="badge bg-soft-success px-3 py-2"><i class="bi bi-check-circle-fill me-1"></i>Attendance Marked</span>`;
        } else if (disabledReason === "unapproved") {
          actionHtml = `<button class="btn btn-secondary btn-sm" disabled>Awaiting Approval</button>`;
        } else if (disabledReason === "noface") {
          actionHtml = `<button class="btn btn-outline-primary btn-sm" data-goto-enroll="1"><i class="bi bi-camera me-1"></i>Enroll Face First</button>`;
        } else {
          actionHtml = `<button class="btn btn-primary fw-semibold px-4" data-start-verify="${s.id}"><i class="bi bi-shield-check me-1"></i>Verify &amp; Mark</button>`;
        }

        return `
          <div class="p-3 p-md-4 rounded-3 border ${s.already_marked ? "border-success border-opacity-50 bg-light" : "border-primary border-opacity-25 bg-white"}">
            <div class="d-flex flex-column flex-md-row justify-content-between align-items-md-center gap-3">
              <div>
                <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                  <span class="badge bg-soft-success"><span class="dot-live"></span>LIVE</span>
                  <span class="font-mono small fw-semibold text-primary">${escapeHtml(s.subject_code)}</span>
                  <span class="small text-muted">&bull; ${escapeHtml(s.teacher_name)}</span>
                </div>
                <h6 class="fw-bold mb-1">${escapeHtml(s.subject_name)} — ${escapeHtml(s.title)}</h6>
                <div class="small text-muted">
                  <i class="bi bi-geo-alt me-1"></i>Geofence radius: <strong>${s.radius_meters}m</strong>
                  &middot; <i class="bi bi-clock ms-2 me-1"></i>Closes in <strong class="font-mono text-danger" data-s-timer="${s.id}">${formatRemaining(s.remaining_seconds)}</strong>
                </div>
              </div>
              <div class="flex-shrink-0">${actionHtml}</div>
            </div>
          </div>`;
      })
      .join("");

    if (countdownTimer) clearInterval(countdownTimer);
    countdownTimer = setInterval(() => {
      let reload = false;
      activeSessions.forEach((s) => {
        if (s.remaining_seconds > 0) {
          s.remaining_seconds -= 1;
          const el = document.querySelector(`[data-s-timer="${s.id}"]`);
          if (el) el.textContent = formatRemaining(s.remaining_seconds);
          if (s.remaining_seconds === 0) reload = true;
        }
      });
      if (reload) loadActiveSessions().catch(() => {});
    }, 1000);
  }

  async function loadHistory() {
    const data = await api("/api/student/history");
    const sumWrap = document.getElementById("studentSubjectSummary");
    if (!data.subjects.length) {
      sumWrap.innerHTML = `<div class="col-12 text-muted small">No subjects registered for your branch &amp; semester yet.</div>`;
    } else {
      sumWrap.innerHTML = data.subjects
        .map((s) => {
          const bar = s.percentage >= 75 ? "bg-success" : s.percentage >= 60 ? "bg-warning" : "bg-danger";
          return `
            <div class="col-md-4">
              <div class="p-3 rounded-3 border bg-light h-100">
                <div class="d-flex justify-content-between align-items-center mb-1">
                  <span class="font-mono small fw-semibold text-primary">${escapeHtml(s.code)}</span>
                  <span class="fw-bold small">${s.percentage.toFixed(1)}%</span>
                </div>
                <div class="fw-semibold small mb-2">${escapeHtml(s.name)}</div>
                <div class="progress mb-2" style="height:8px;">
                  <div class="progress-bar ${bar}" style="width:${s.percentage}%;"></div>
                </div>
                <div class="small text-muted">${s.attended} of ${s.total_sessions} classes attended</div>
              </div>
            </div>`;
        })
        .join("");
    }

    const tbody = document.getElementById("studentHistoryBody");
    if (!data.history.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No attendance sessions recorded yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = data.history
      .map((h) => {
        const stBadge =
          h.status === "present"
            ? '<span class="badge bg-soft-success">Present</span>'
            : h.status === "open"
            ? '<span class="badge bg-soft-primary">Open</span>'
            : '<span class="badge bg-soft-danger">Absent</span>';
        return `
          <tr>
            <td class="small text-muted text-nowrap">${formatDateTime(h.session_date)}</td>
            <td><span class="font-mono small fw-semibold">${escapeHtml(h.subject_code)}</span></td>
            <td class="small">${escapeHtml(h.session_title)}</td>
            <td>${stBadge}</td>
            <td class="font-mono small">${h.face_confidence !== null ? h.face_confidence.toFixed(3) : "—"}</td>
            <td class="font-mono small">${h.liveness_score !== null ? `${Math.round(h.liveness_score * 100)}%` : "—"}</td>
            <td class="font-mono small">${h.gps_distance_meters !== null ? `${h.gps_distance_meters.toFixed(1)}m` : "—"}</td>
          </tr>`;
      })
      .join("");
  }

  // ---------------- Face Enrollment Flow ----------------
  function resetEnrollUI() {
    enrollFrames = [];
    document.getElementById("enrollCount").textContent = "0";
    document.getElementById("enrollSampleStrip").innerHTML = "";
    document.getElementById("submitEnrollBtn").classList.add("d-none");
  }

  function showEnrollMsg(text, variant = "danger") {
    const box = document.getElementById("enrollMessage");
    box.className = `alert alert-${variant} mt-3 mb-0 small py-2`;
    box.textContent = text;
  }

  // ---------------- Live Verification Modal Flow ----------------
  function setStepState(id, state, msgId, msgText) {
    const el = document.getElementById(id);
    el.classList.remove("is-active", "is-done", "is-error");
    if (state) el.classList.add(state);
    if (msgId && msgText !== undefined) {
      document.getElementById(msgId).textContent = msgText;
    }
  }

  function showVerifyResult(text, variant = "danger") {
    const box = document.getElementById("verifyResultAlert");
    box.className = `alert alert-${variant} small py-2 mb-3`;
    box.textContent = text;
  }

  function cleanupVerifyModal() {
    stopCamera(verifyStream, document.getElementById("verifyVideo"));
    verifyStream = null;
    lockedGps = null;
    currentChallenge = null;
    document.getElementById("verifyCameraBox").classList.remove("active-scan", "verified");
    document.getElementById("burstProgressWrap").classList.add("d-none");
    document.getElementById("burstProgressBar").style.width = "0%";
  }

  function openVerifyModal(sessionId) {
    selectedSession = activeSessions.find((s) => s.id === Number(sessionId));
    if (!selectedSession) return;

    cleanupVerifyModal();
    document.getElementById("verifyModalTitle").textContent = `${selectedSession.subject_code} — ${selectedSession.title}`;
    document.getElementById("verifyModalSubtitle").textContent = `${selectedSession.subject_name} • Allowed radius: ${selectedSession.radius_meters}m`;
    document.getElementById("verifyResultAlert").className = "alert d-none small py-2 mb-3";
    document.getElementById("verifyCamStatus").textContent = "Step 1: Verify GPS to activate camera";
    document.getElementById("btnCheckGps").classList.remove("d-none");
    document.getElementById("btnCheckGps").disabled = false;
    document.getElementById("btnRunLiveness").classList.add("d-none");
    document.getElementById("btnRunLiveness").disabled = false;

    setStepState("vStepGps", "is-active", "vGpsMsg", "Click below to verify you are inside the classroom geofence.");
    setStepState("vStepLiveness", "", "vLiveMsg", "Random anti-spoofing prompt appears after GPS lock.");
    setStepState("vStepFace", "", "vFaceMsg", "Compares live face burst against your encrypted template.");

    verifyModal.show();
  }

  async function runGpsAndCameraStep() {
    const btn = document.getElementById("btnCheckGps");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Checking GPS...';
    document.getElementById("verifyResultAlert").classList.add("d-none");

    try {
      const gps = await getDevicePosition();
      const preview = await api("/api/student/gps/preview", {
        method: "POST",
        body: { session_id: selectedSession.id, ...gps },
      });

      if (!preview.within_radius) {
        setStepState("vStepGps", "is-error", "vGpsMsg", preview.message);
        showVerifyResult(preview.message, "danger");
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-geo-alt-fill me-1"></i>Retry GPS Verification';
        return;
      }

      lockedGps = gps;
      setStepState("vStepGps", "is-done", "vGpsMsg", preview.message);

      // Start camera & request signed single-use liveness challenge
      verifyStream = await startCamera(document.getElementById("verifyVideo"));
      currentChallenge = await api("/api/student/attendance/challenge", {
        method: "POST",
        body: { session_id: selectedSession.id },
      });

      setStepState("vStepLiveness", "is-active", "vLiveMsg", currentChallenge.prompt_text);
      document.getElementById("verifyCamStatus").textContent = currentChallenge.prompt_text;
      document.getElementById("verifyCameraBox").classList.add("active-scan");

      btn.classList.add("d-none");
      document.getElementById("btnRunLiveness").classList.remove("d-none");
    } catch (err) {
      setStepState("vStepGps", "is-error", "vGpsMsg", err.message);
      showVerifyResult(err.message, "danger");
      btn.disabled = false;
      btn.innerHTML = '<i class="bi bi-geo-alt-fill me-1"></i>Retry GPS Verification';
    }
  }

  async function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  async function runLivenessAndMarkStep() {
    if (!selectedSession || !lockedGps || !currentChallenge || !verifyStream) return;
    const btn = document.getElementById("btnRunLiveness");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Capturing live burst...';
    document.getElementById("verifyResultAlert").classList.add("d-none");

    const progressWrap = document.getElementById("burstProgressWrap");
    const progressBar = document.getElementById("burstProgressBar");
    progressWrap.classList.remove("d-none");

    const totalFrames = 6;
    const frames = [];
    const videoEl = document.getElementById("verifyVideo");
    const cEl = canvasEl();

    try {
      for (let i = 0; i < totalFrames; i += 1) {
        document.getElementById("verifyCamStatus").textContent = `Hold on… frame ${i + 1}/${totalFrames}: ${currentChallenge.challenge_type.replace("_", " ")}`;
        frames.push(captureFrameDataUrl(videoEl, cEl, 0.82));
        progressBar.style.width = `${Math.round(((i + 1) / totalFrames) * 100)}%`;
        if (i < totalFrames - 1) await sleep(380);
      }

      setStepState("vStepLiveness", "is-done", "vLiveMsg", "Live motion burst captured. Verifying on server...");
      setStepState("vStepFace", "is-active", "vFaceMsg", "Running liveness & SFace deep face matching...");
      document.getElementById("verifyCamStatus").textContent = "Verifying identity on server...";

      const res = await api("/api/student/attendance/mark", {
        method: "POST",
        body: {
          session_id: selectedSession.id,
          challenge_nonce: currentChallenge.nonce,
          latitude: lockedGps.latitude,
          longitude: lockedGps.longitude,
          accuracy_meters: lockedGps.accuracy_meters,
          frames,
        },
      });

      document.getElementById("verifyCameraBox").classList.remove("active-scan");
      document.getElementById("verifyCameraBox").classList.add("verified");
      document.getElementById("verifyCamStatus").textContent = "Verified & Marked Present!";
      setStepState(
        "vStepFace",
        "is-done",
        "vFaceMsg",
        `Match ${res.record.face_confidence.toFixed(3)} • Liveness ${Math.round(res.record.liveness_score * 100)}% • Distance ${res.record.gps_distance_meters.toFixed(1)}m`
      );
      showVerifyResult(res.message, "success");
      showToast("Attendance marked successfully!", "success");
      btn.classList.add("d-none");
      stopCamera(verifyStream, videoEl);
      verifyStream = null;
      await refreshAll();
    } catch (err) {
      setStepState("vStepFace", "is-error", "vFaceMsg", err.message);
      showVerifyResult(err.message, "danger");
      document.getElementById("verifyCamStatus").textContent = "Verification failed — request new challenge";
      // Request a fresh challenge nonce automatically so retry works seamlessly
      try {
        currentChallenge = await api("/api/student/attendance/challenge", {
          method: "POST",
          body: { session_id: selectedSession.id },
        });
        setStepState("vStepLiveness", "is-active", "vLiveMsg", `New prompt: ${currentChallenge.prompt_text}`);
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-arrow-repeat me-1"></i>Retry Liveness Challenge';
      } catch (_ignored) {
        btn.classList.add("d-none");
      }
      progressBar.style.width = "0%";
    }
  }

  async function refreshAll() {
    try {
      await loadOverview();
      await loadApprovalRequests();
      await Promise.all([
        loadActiveSessions(),
        loadHistory(),
        loadAssignedSubjects(),
        loadTeacherDirectory(),
      ]);
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  function gotoTeacherDirectory() {
    const tab = document.querySelector('[data-bs-target="#sTeachers"]');
    if (tab) bootstrap.Tab.getOrCreateInstance(tab).show();
  }

  document.addEventListener("DOMContentLoaded", () => {
    verifyModal = new bootstrap.Modal(document.getElementById("verifyModal"));
    initTeacherDirectoryFilters();

    document.getElementById("studentRefreshBtn").addEventListener("click", refreshAll);
    document.getElementById("refreshActiveSessionsBtn").addEventListener("click", () => loadActiveSessions().catch((e) => showToast(e.message, "danger")));
    document.getElementById("refreshApprovalRequestsBtn").addEventListener("click", () => Promise.all([loadApprovalRequests(), loadTeacherDirectory()]).catch((e) => showToast(e.message, "danger")));

    let searchDebounce = null;
    document.getElementById("teacherDirectorySearch").addEventListener("input", () => {
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(() => loadTeacherDirectory().catch((e) => showToast(e.message, "danger")), 250);
    });
    document.getElementById("teacherDirectoryBranch").addEventListener("change", () => {
      loadTeacherDirectory().catch((e) => showToast(e.message, "danger"));
    });

    document.addEventListener("click", (e) => {
      const gotoTeachers = e.target.closest("[data-goto-teachers]");
      const reqBtn = e.target.closest("[data-request-teacher]");
      const cancelBtn = e.target.closest("[data-cancel-request]");
      if (gotoTeachers) gotoTeacherDirectory();
      else if (reqBtn) requestTeacherApproval(reqBtn.dataset.requestTeacher);
      else if (cancelBtn) cancelApprovalRequest(cancelBtn.dataset.cancelRequest);
    });

    document.getElementById("activeSessionsList").addEventListener("click", (e) => {
      const verifyBtn = e.target.closest("[data-start-verify]");
      const gotoEnroll = e.target.closest("[data-goto-enroll]");
      if (verifyBtn) {
        openVerifyModal(verifyBtn.dataset.startVerify);
      } else if (gotoEnroll) {
        const enrollTab = document.querySelector('[data-bs-target="#sEnroll"]');
        if (enrollTab) bootstrap.Tab.getOrCreateInstance(enrollTab).show();
      }
    });

    // Verification modal controls
    document.getElementById("btnCheckGps").addEventListener("click", runGpsAndCameraStep);
    document.getElementById("btnRunLiveness").addEventListener("click", runLivenessAndMarkStep);
    document.getElementById("verifyModal").addEventListener("hidden.bs.modal", cleanupVerifyModal);

    // Enrollment controls
    document.getElementById("startEnrollCameraBtn").addEventListener("click", async () => {
      if (studentState && studentState.approval_status !== "approved") {
        showEnrollMsg("Wait until a teacher or admin approves your account before enrolling.", "warning");
        return;
      }
      if (!document.getElementById("bioConsentCheck").checked) {
        showEnrollMsg("Please check the biometric consent box before starting enrollment.", "warning");
        return;
      }
      try {
        resetEnrollUI();
        enrollStream = await startCamera(document.getElementById("enrollVideo"));
        document.getElementById("enrollCamStatus").textContent = "Center your face inside the oval";
        document.getElementById("enrollCameraBox").classList.add("active-scan");
        document.getElementById("startEnrollCameraBtn").classList.add("d-none");
        document.getElementById("captureEnrollSampleBtn").classList.remove("d-none");
        document.getElementById("enrollMessage").classList.add("d-none");
      } catch (err) {
        showEnrollMsg(err.message, "danger");
      }
    });

    document.getElementById("captureEnrollSampleBtn").addEventListener("click", () => {
      if (!enrollStream || enrollFrames.length >= 5) return;
      const dataUrl = captureFrameDataUrl(document.getElementById("enrollVideo"), canvasEl(), 0.85);
      enrollFrames.push(dataUrl);
      document.getElementById("enrollCount").textContent = String(enrollFrames.length);

      const img = document.createElement("img");
      img.src = dataUrl;
      img.className = "sample-thumb";
      img.alt = `Sample ${enrollFrames.length}`;
      document.getElementById("enrollSampleStrip").appendChild(img);

      if (enrollFrames.length >= minEnrollmentSamples) {
        document.getElementById("submitEnrollBtn").classList.remove("d-none");
      }
      if (enrollFrames.length >= 5) {
        document.getElementById("captureEnrollSampleBtn").disabled = true;
        document.getElementById("enrollCamStatus").textContent = "5 samples captured — click Save!";
      } else {
        document.getElementById("enrollCamStatus").textContent = `Captured ${enrollFrames.length}/5 — slightly tilt head & capture next`;
      }
    });

    document.getElementById("submitEnrollBtn").addEventListener("click", async () => {
      const btn = document.getElementById("submitEnrollBtn");
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Encrypting template...';
      try {
        const res = await api("/api/student/face/enroll", {
          method: "POST",
          body: {
            consent_accepted: document.getElementById("bioConsentCheck").checked,
            frames: enrollFrames,
          },
        });
        showEnrollMsg(res.message, "success");
        showToast("Face enrolled securely!", "success");
        stopCamera(enrollStream, document.getElementById("enrollVideo"));
        enrollStream = null;
        document.getElementById("enrollCameraBox").classList.remove("active-scan");
        document.getElementById("enrollCameraBox").classList.add("verified");
        document.getElementById("enrollCamStatus").textContent = "Enrollment complete!";
        document.getElementById("captureEnrollSampleBtn").classList.add("d-none");
        document.getElementById("captureEnrollSampleBtn").disabled = false;
        document.getElementById("submitEnrollBtn").classList.add("d-none");
        document.getElementById("startEnrollCameraBtn").classList.remove("d-none");
        document.getElementById("startEnrollCameraBtn").innerHTML = '<i class="bi bi-arrow-repeat me-1"></i>Re-Enroll Face';
        await refreshAll();
      } catch (err) {
        showEnrollMsg(err.message, "danger");
        resetEnrollUI();
        document.getElementById("captureEnrollSampleBtn").disabled = false;
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-cloud-check-fill me-1"></i>Save Encrypted Face Template';
      }
    });

    document.getElementById("deleteFaceBtn").addEventListener("click", async () => {
      if (!confirm("Permanently delete your encrypted facial template? You will need to re-enroll to mark attendance.")) return;
      try {
        const res = await api("/api/student/face/enroll", { method: "DELETE" });
        showToast(res.message, "warning");
        resetEnrollUI();
        document.getElementById("enrollCameraBox").classList.remove("verified");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    // Release enrollment camera when leaving enrollment tab
    document.querySelectorAll('#studentTabs button[data-bs-toggle="pill"]').forEach((tabBtn) => {
      tabBtn.addEventListener("show.bs.tab", (e) => {
        if (e.target.dataset.bsTarget !== "#sEnroll" && enrollStream) {
          stopCamera(enrollStream, document.getElementById("enrollVideo"));
          enrollStream = null;
          document.getElementById("startEnrollCameraBtn").classList.remove("d-none");
          document.getElementById("captureEnrollSampleBtn").classList.add("d-none");
          document.getElementById("enrollCameraBox").classList.remove("active-scan");
          document.getElementById("enrollCamStatus").textContent = "Camera inactive";
        }
      });
    });

    refreshAll();
  });
})();
