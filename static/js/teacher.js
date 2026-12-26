/* Teacher Workspace JavaScript */
(() => {
  const { api, showToast, escapeHtml, formatDateTime, formatRemaining, getDevicePosition, resetPasswordToggles, branchLabel } = window.AttendAI;

  let subjectsCache = [];
  let sessionsCache = [];
  let assignedStudentsCache = [];
  let countdownTimer = null;
  let map = null;
  let mapMarker = null;
  let mapCircle = null;
  let recordsModal = null;
  let teacherStudentModal = null;
  let assignSubjectsModal = null;
  let assigningStudent = null;

  function initMapIfPossible() {
    if (map || typeof window.L === "undefined") return;
    const container = document.getElementById("teacherMap");
    if (!container) return;
    map = L.map("teacherMap").setView([13.0827, 77.5946], 15);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap",
      maxZoom: 19,
    }).addTo(map);
    map.on("click", (e) => {
      const lat = Number(e.latlng.lat.toFixed(7));
      const lng = Number(e.latlng.lng.toFixed(7));
      setClassroomPin(lat, lng, true);
    });
  }

  function setClassroomPin(lat, lng, moveView = false) {
    document.getElementById("sessLat").value = lat;
    document.getElementById("sessLng").value = lng;
    const radius = Number(document.getElementById("sessRadius").value) || 50;
    if (!map) return;
    if (!mapMarker) {
      mapMarker = L.marker([lat, lng]).addTo(map);
      mapCircle = L.circle([lat, lng], { radius, color: "#2563eb", fillOpacity: 0.14 }).addTo(map);
    } else {
      mapMarker.setLatLng([lat, lng]);
      mapCircle.setLatLng([lat, lng]);
      mapCircle.setRadius(radius);
    }
    if (moveView) {
      map.setView([lat, lng], Math.max(map.getZoom(), 17));
    }
  }

  async function loadOverview() {
    const data = await api("/api/teacher/overview");
    const m = data.metrics;
    document.getElementById("tKpiSubjects").textContent = m.subjects;
    document.getElementById("tKpiActive").textContent = m.active_sessions;
    document.getElementById("tKpiPending").textContent = m.pending_students;
    document.getElementById("tKpiRecords").textContent = m.total_records;

    const badge = document.getElementById("pendingNavBadge");
    if (m.pending_students > 0) {
      badge.textContent = m.pending_students;
      badge.classList.remove("d-none");
    } else {
      badge.classList.add("d-none");
    }
  }

  async function loadPendingRequests() {
    const [requests, branchPending] = await Promise.all([
      api("/api/teacher/approval-requests"),
      api("/api/teacher/students?approval_status=pending"),
    ]);
    const container = document.getElementById("pendingRequestsList");
    const badge = document.getElementById("pendingRequestsNavBadge");
    badge.textContent = requests.length;
    if (requests.length) badge.classList.remove("d-none");
    else badge.classList.add("d-none");

    if (!requests.length) {
      container.innerHTML = `<div class="text-center text-muted py-4 small border rounded-3 bg-light"><i class="bi bi-inbox fs-3 d-block mb-2 opacity-50"></i>No pending approval requests from students yet.</div>`;
    } else {
      container.innerHTML = requests
        .map(
          (r) => `
          <div class="border rounded-3 p-3 p-md-4 bg-light">
            <div class="d-flex flex-column flex-md-row justify-content-between align-items-md-center gap-3">
              <div>
                <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                  <span class="badge bg-soft-warning"><i class="bi bi-hourglass-split me-1"></i>Request #${r.id}</span>
                  <span class="font-mono small fw-semibold">${escapeHtml(r.student_usn || "No USN")}</span>
                  <span class="small text-muted">Sem ${r.student_semester || "—"} &middot; ${escapeHtml(r.student_branch || "—")}</span>
                </div>
                <div class="fw-bold">${escapeHtml(r.student_name || "Student")}</div>
                <div class="small text-muted">
                  <i class="bi bi-building me-1"></i>${escapeHtml(r.student_department || branchLabel(r.student_branch))}
                  &middot; <i class="bi bi-clock ms-2 me-1"></i>${escapeHtml(formatDateTime(r.created_at))}
                </div>
                ${r.message ? `<div class="small fst-italic text-dark mt-2">"${escapeHtml(r.message)}"</div>` : ""}
              </div>
              <div class="d-flex gap-2 flex-shrink-0">
                <button class="btn btn-success btn-sm fw-semibold" data-request-decision="${r.id}" data-decision="approved"><i class="bi bi-check-lg me-1"></i>Accept</button>
                <button class="btn btn-outline-danger btn-sm" data-request-decision="${r.id}" data-decision="rejected"><i class="bi bi-x-lg me-1"></i>Reject</button>
              </div>
            </div>
          </div>`
        )
        .join("");
    }

    const requestedIds = new Set(requests.map((r) => r.student_id));
    const unrequested = branchPending.filter((s) => !requestedIds.has(s.id));
    const tbody = document.getElementById("legacyPendingStudentsBody");
    if (!unrequested.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="text-center text-muted py-4">No other pending students in your branch.</td></tr>`;
    } else {
      tbody.innerHTML = unrequested
        .map(
          (s) => `
          <tr>
            <td><div class="fw-semibold">${escapeHtml(s.name)}</div><div class="small text-muted">${escapeHtml(s.email)}</div></td>
            <td class="font-mono small fw-semibold">${escapeHtml(s.usn || "")}</td>
            <td class="small"><span class="badge bg-soft-slate me-1">Sem ${s.semester}</span><span class="badge bg-soft-primary font-mono">${escapeHtml(s.branch || "—")}</span></td>
            <td class="small text-muted">${escapeHtml(s.department || branchLabel(s.branch))}</td>
            <td class="text-end text-nowrap">
              <button class="btn btn-success btn-sm me-1" data-student-decision="${s.id}" data-decision="approved"><i class="bi bi-check-lg me-1"></i>Accept</button>
              <button class="btn btn-outline-danger btn-sm" data-student-decision="${s.id}" data-decision="rejected"><i class="bi bi-x-lg me-1"></i>Reject</button>
            </td>
          </tr>`
        )
        .join("");
    }
  }

  async function loadAssignedStudents() {
    assignedStudentsCache = await api("/api/teacher/assigned-students");
  }

  function assignedSubjectCount(studentId) {
    const entry = assignedStudentsCache.find((s) => s.id === studentId);
    return entry ? (entry.teacher_subject_ids || []).length : 0;
  }

  async function openAssignSubjectsModal(studentId, studentName, semester, branch) {
    assigningStudent = { id: Number(studentId), name: studentName };
    const alertBox = document.getElementById("assignSubjectsAlert");
    alertBox.classList.add("d-none");
    document.getElementById("assignSubjectsSubtitle").textContent = `Choose subjects for ${studentName} (Sem ${semester} · ${branch}). Only your matching subjects can be assigned.`;
    const options = document.getElementById("assignSubjectsOptions");
    options.innerHTML = `<div class="col-12 text-muted small">Loading subjects...</div>`;

    try {
      const currentAssignments = await api(`/api/teacher/students/${studentId}/subjects`);
      const eligible = subjectsCache.filter(
        (s) => (!semester || s.semester === Number(semester)) && (!branch || s.branch === branch)
      );
      const assignedIds = new Set(currentAssignments.map((s) => s.id));

      if (!eligible.length) {
        options.innerHTML = `<div class="col-12 text-muted small">No subjects of yours match this student's semester and branch. Ask an Admin to assign subjects to you first.</div>`;
      } else {
        options.innerHTML = eligible
          .map(
            (s) => `
            <div class="col-md-6">
              <label class="border rounded-3 p-3 d-flex align-items-start gap-2 h-100 bg-light" style="cursor:pointer;">
                <input class="form-check-input mt-1" type="checkbox" value="${s.id}" ${assignedIds.has(s.id) ? "checked" : ""}>
                <span>
                  <span class="fw-semibold small font-mono">${escapeHtml(s.code)}</span>
                  <span class="small text-muted">Sem ${s.semester} &middot; ${escapeHtml(s.branch)}</span>
                  <span class="d-block small">${escapeHtml(s.name)}</span>
                </span>
              </label>
            </div>`
          )
          .join("");
      }
      assignSubjectsModal.show();
    } catch (err) {
      alertBox.textContent = err.message;
      alertBox.classList.remove("d-none");
    }
  }

  async function loadSubjects() {
    subjectsCache = await api("/api/teacher/subjects");
    const cards = document.getElementById("teacherSubjectsCards");
    const sessSelect = document.getElementById("sessSubject");
    const repSelect = document.getElementById("reportSubjectSelect");

    if (!subjectsCache.length) {
      cards.innerHTML = `<div class="col-12 text-muted small">No subjects are assigned to you yet. Ask an Admin to assign subjects.</div>`;
      sessSelect.innerHTML = `<option value="">No assigned subjects</option>`;
      repSelect.innerHTML = `<option value="">No assigned subjects</option>`;
      return;
    }

    cards.innerHTML = subjectsCache
      .map(
        (s) => `
        <div class="col-md-4">
          <div class="p-3 rounded-3 border bg-light h-100">
            <div class="d-flex justify-content-between align-items-start mb-1">
              <span class="badge bg-soft-primary font-mono">${escapeHtml(s.code)}</span>
              <span class="small text-muted">Sem ${s.semester} &middot; ${escapeHtml(s.branch)}</span>
            </div>
            <div class="fw-bold mb-2">${escapeHtml(s.name)}</div>
            <div class="d-flex justify-content-between small text-muted">
              <span><i class="bi bi-people me-1"></i>${s.enrolled_students} students</span>
              <span><i class="bi bi-calendar3 me-1"></i>${s.sessions_count} sessions</span>
            </div>
          </div>
        </div>`
      )
      .join("");

    const optionsHtml = subjectsCache
      .map((s) => `<option value="${s.id}">${escapeHtml(s.code)} — ${escapeHtml(s.name)} (S${s.semester} · ${escapeHtml(s.branch)})</option>`)
      .join("");
    sessSelect.innerHTML = `<option value="">Select assigned subject...</option>` + optionsHtml;
    const prevReportVal = repSelect.value;
    repSelect.innerHTML = `<option value="">Select subject for report...</option>` + optionsHtml;
    if (prevReportVal) repSelect.value = prevReportVal;
  }

  async function loadSessions() {
    sessionsCache = await api("/api/teacher/sessions");
    renderSessions();
    if (countdownTimer) clearInterval(countdownTimer);
    countdownTimer = setInterval(() => {
      let changed = false;
      sessionsCache.forEach((s) => {
        if (s.is_open && s.remaining_seconds > 0) {
          s.remaining_seconds -= 1;
          const el = document.querySelector(`[data-timer="${s.id}"]`);
          if (el) el.textContent = formatRemaining(s.remaining_seconds);
          if (s.remaining_seconds === 0) changed = true;
        }
      });
      if (changed) loadSessions().catch(() => {});
    }, 1000);
  }

  function renderSessions() {
    const list = document.getElementById("sessionsList");
    if (!sessionsCache.length) {
      list.innerHTML = `<div class="text-center text-muted py-5 small border rounded-3 bg-light">No sessions created yet. Use the form on the left to start one.</div>`;
      return;
    }
    list.innerHTML = sessionsCache
      .map(
        (s) => `
        <div class="p-3 rounded-3 border ${s.is_open ? "border-success border-opacity-50 bg-white" : "bg-light"}">
          <div class="d-flex flex-wrap justify-content-between align-items-start gap-2 mb-2">
            <div>
              <div class="d-flex align-items-center gap-2 mb-1">
                ${s.is_open ? '<span class="badge bg-soft-success"><span class="dot-live"></span>LIVE</span>' : '<span class="badge bg-soft-slate">Closed</span>'}
                <span class="font-mono small fw-semibold">${escapeHtml(s.subject_code)} &middot; Sem ${s.semester} &middot; ${escapeHtml(s.branch)}</span>
              </div>
              <div class="fw-bold">${escapeHtml(s.title)}</div>
              <div class="small text-muted">${escapeHtml(s.subject_name)}</div>
            </div>
            <div class="text-end">
              ${s.is_open ? `<div class="font-mono fw-bold text-success" data-timer="${s.id}">${formatRemaining(s.remaining_seconds)}</div>` : `<div class="small text-muted">${formatDateTime(s.started_at)}</div>`}
              <div class="small text-muted mt-1"><i class="bi bi-people-fill me-1"></i><strong>${s.present_count}</strong> / ${s.total_students} present</div>
            </div>
          </div>
          <div class="d-flex flex-wrap justify-content-between align-items-center gap-2 pt-2 border-top small">
            <div class="text-muted font-mono" style="font-size:0.75rem;">
              <i class="bi bi-geo-alt me-1"></i>${s.latitude.toFixed(5)}, ${s.longitude.toFixed(5)} &middot; Radius ${s.radius_meters}m
            </div>
            <div class="d-flex flex-wrap gap-1">
              <button class="btn btn-outline-primary btn-sm" data-view-records="${s.id}"><i class="bi bi-list-check me-1"></i>Records</button>
              <a class="btn btn-outline-success btn-sm" href="/api/teacher/reports/session/${s.id}.csv"><i class="bi bi-download me-1"></i>CSV</a>
              ${s.is_open ? `<button class="btn btn-outline-warning btn-sm" data-close-session="${s.id}">Close</button>` : ""}
              <button class="btn btn-outline-danger btn-sm" data-delete-session="${s.id}"><i class="bi bi-trash"></i></button>
            </div>
          </div>
        </div>`
      )
      .join("");
  }

  async function loadStudents() {
    const status = document.getElementById("stuFilterStatus").value;
    const branch = document.getElementById("stuFilterBranch").value;
    const semester = document.getElementById("stuFilterSemester").value;
    const q = document.getElementById("stuSearch").value.trim();
    const params = new URLSearchParams();
    if (status) params.set("approval_status", status);
    if (branch) params.set("branch", branch);
    if (semester) params.set("semester", semester);
    if (q) params.set("q", q);

    const students = await api(`/api/teacher/students?${params.toString()}`);
    const tbody = document.getElementById("teacherStudentsBody");
    if (!students.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No students match this filter.</td></tr>`;
      return;
    }
    tbody.innerHTML = students
      .map((stu) => {
        const badgeClass =
          stu.approval_status === "approved"
            ? "bg-soft-success"
            : stu.approval_status === "rejected"
            ? "bg-soft-danger"
            : "bg-soft-warning";
        return `
          <tr>
            <td>
              <div class="fw-semibold">${escapeHtml(stu.name)}</div>
              <div class="small text-muted">${escapeHtml(stu.email)}</div>
            </td>
            <td class="font-mono small fw-semibold">${escapeHtml(stu.usn || "")}</td>
            <td class="small"><span class="badge bg-soft-slate me-1">Sem ${stu.semester}</span><span class="badge bg-soft-primary font-mono">${escapeHtml(stu.branch || "—")}</span></td>
            <td>${stu.face_enrolled ? `<span class="badge bg-soft-success"><i class="bi bi-check2"></i> Enrolled</span>` : `<span class="badge bg-soft-slate">Pending Face</span>`}</td>
            <td><span class="badge ${badgeClass} text-capitalize">${escapeHtml(stu.approval_status)}</span></td>
            <td>
              ${
                stu.approval_status === "approved"
                  ? `<button class="btn btn-outline-primary btn-sm" data-assign-subjects="${stu.id}" data-stu-name="${escapeHtml(stu.name)}" data-stu-sem="${stu.semester}" data-stu-branch="${escapeHtml(stu.branch || "")}"><i class="bi bi-journal-check me-1"></i>Subjects (${assignedSubjectCount(stu.id)})</button>`
                  : `<span class="small text-muted">—</span>`
              }
            </td>
            <td class="text-end text-nowrap">
              ${stu.approval_status !== "approved" ? `<button class="btn btn-success btn-sm me-1" data-student-decision="${stu.id}" data-decision="approved"><i class="bi bi-check-lg me-1"></i>Approve</button>` : ""}
              ${stu.approval_status !== "rejected" ? `<button class="btn btn-outline-danger btn-sm" data-student-decision="${stu.id}" data-decision="rejected">Reject</button>` : ""}
            </td>
          </tr>`;
      })
      .join("");
  }

  async function loadSubjectReport(subjectId) {
    const tbody = document.getElementById("subjectPctBody");
    const dlBtn = document.getElementById("downloadSubjectCsvBtn");
    const meta = document.getElementById("reportSubjectMeta");
    if (!subjectId) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">Choose a subject above.</td></tr>`;
      dlBtn.disabled = true;
      meta.textContent = "Select a subject to view student attendance summaries.";
      return;
    }

    const data = await api(`/api/teacher/analytics/percentages?subject_id=${subjectId}`);
    const s = data.subject;
    meta.textContent = `${s.code} — ${s.name} (Sem ${s.semester} · ${s.branch}) • ${s.total_sessions} sessions • Class Avg: ${s.average_percentage}%`;
    dlBtn.disabled = false;
    dlBtn.dataset.subjectId = subjectId;

    if (!data.students.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No approved students found in Sem ${s.semester} (${escapeHtml(s.branch)}).</td></tr>`;
      return;
    }
    tbody.innerHTML = data.students
      .map((st) => {
        const barColor = st.percentage >= 75 ? "bg-success" : st.percentage >= 60 ? "bg-warning" : "bg-danger";
        const badge =
          st.percentage >= 75
            ? `<span class="badge bg-soft-success">Eligible</span>`
            : `<span class="badge bg-soft-danger">Shortage</span>`;
        return `
          <tr>
            <td class="font-mono small fw-semibold">${escapeHtml(st.usn)}</td>
            <td class="fw-medium">${escapeHtml(st.name)}</td>
            <td>${st.face_enrolled ? '<i class="bi bi-check-circle-fill text-success"></i>' : '<i class="bi bi-dash-circle text-muted"></i>'}</td>
            <td>${st.attended}</td>
            <td>${st.total_sessions}</td>
            <td style="min-width:160px;">
              <div class="d-flex align-items-center gap-2">
                <div class="progress flex-grow-1" style="height:8px;">
                  <div class="progress-bar ${barColor}" style="width:${st.percentage}%;"></div>
                </div>
                <span class="small font-mono fw-semibold">${st.percentage.toFixed(1)}%</span>
              </div>
            </td>
            <td>${badge}</td>
          </tr>`;
      })
      .join("");
  }

  async function openSessionRecords(sessionId) {
    const data = await api(`/api/teacher/sessions/${sessionId}/records`);
    const s = data.session;
    document.getElementById("recModalTitle").textContent = `${s.subject_code} — ${s.title}`;
    document.getElementById("recModalSubtitle").textContent = `Sem ${s.semester} · ${s.branch} • Radius ${s.radius_meters}m • ${s.present_count}/${s.total_students} Present`;
    document.getElementById("recModalCsvBtn").href = `/api/teacher/reports/session/${sessionId}.csv`;

    const tbody = document.getElementById("recModalBody");
    if (!data.roster.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No approved students in this class.</td></tr>`;
    } else {
      tbody.innerHTML = data.roster
        .map(
          (r) => `
          <tr>
            <td class="font-mono small fw-semibold">${escapeHtml(r.usn)}</td>
            <td>${escapeHtml(r.name)}</td>
            <td>${r.status === "present" ? '<span class="badge bg-soft-success">Present</span>' : '<span class="badge bg-soft-danger">Absent</span>'}</td>
            <td class="small text-muted">${r.marked_at ? formatDateTime(r.marked_at) : "—"}</td>
            <td class="font-mono small">${r.face_confidence !== null ? r.face_confidence.toFixed(3) : "—"}</td>
            <td class="font-mono small">${r.liveness_score !== null ? `${Math.round(r.liveness_score * 100)}%` : "—"}</td>
            <td class="font-mono small">${r.gps_distance_meters !== null ? `${r.gps_distance_meters.toFixed(1)}m` : "—"}</td>
          </tr>`
        )
        .join("");
    }
    recordsModal.show();
  }

  async function refreshAll() {
    try {
      await Promise.all([
        loadOverview(),
        loadSubjects(),
        loadSessions(),
        loadPendingRequests(),
        loadAssignedStudents(),
        loadStudents(),
      ]);
      const repId = document.getElementById("reportSubjectSelect").value;
      if (repId) await loadSubjectReport(repId);
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    recordsModal = new bootstrap.Modal(document.getElementById("sessionRecordsModal"));
    teacherStudentModal = new bootstrap.Modal(document.getElementById("teacherStudentModal"));
    assignSubjectsModal = new bootstrap.Modal(document.getElementById("assignSubjectsModal"));

    document.getElementById("refreshTeacherRequestsBtn").addEventListener("click", () =>
      Promise.all([loadPendingRequests(), loadOverview()]).catch((e) => showToast(e.message, "danger"))
    );

    document.getElementById("assignSubjectsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!assigningStudent) return;
      const alertBox = document.getElementById("assignSubjectsAlert");
      const saveBtn = document.getElementById("assignSubjectsSaveBtn");
      const subjectIds = Array.from(
        document.querySelectorAll('#assignSubjectsOptions input[type="checkbox"]:checked')
      ).map((el) => Number(el.value));
      alertBox.classList.add("d-none");
      saveBtn.disabled = true;
      saveBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Saving...';
      try {
        await api(`/api/teacher/students/${assigningStudent.id}/subjects`, {
          method: "PUT",
          body: { subject_ids: subjectIds },
        });
        assignSubjectsModal.hide();
        showToast(`Subjects updated for ${assigningStudent.name}.`, "success");
        await refreshAll();
      } catch (err) {
        alertBox.textContent = err.message;
        alertBox.classList.remove("d-none");
      } finally {
        saveBtn.disabled = false;
        saveBtn.innerHTML = '<i class="bi bi-check2-circle me-1"></i>Save Assignments';
      }
    });

    document.getElementById("teacherStudentModal").addEventListener("hidden.bs.modal", () => {
      resetPasswordToggles(document.getElementById("teacherStudentModal"));
      document.getElementById("teacherStuAlert").classList.add("d-none");
    });

    const teacherNewStudentBtn = document.getElementById("teacherNewStudentBtn");
    if (teacherNewStudentBtn) {
      teacherNewStudentBtn.addEventListener("click", () => {
        document.getElementById("teacherStudentForm").reset();
        const branchEl = document.getElementById("teacherStuBranch");
        if (branchEl && branchEl.dataset.assignedBranch) {
          branchEl.value = branchEl.dataset.assignedBranch;
        }
        resetPasswordToggles(document.getElementById("teacherStudentModal"));
        document.getElementById("teacherStuAlert").classList.add("d-none");
      });
    }

    document.getElementById("teacherStudentForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertBox = document.getElementById("teacherStuAlert");
      const saveBtn = document.getElementById("teacherStuSaveBtn");
      alertBox.classList.add("d-none");

      const name = document.getElementById("teacherStuName").value.trim();
      const usn = document.getElementById("teacherStuUsn").value.trim().toUpperCase();
      const semester = Number(document.getElementById("teacherStuSemester").value);
      const branch = document.getElementById("teacherStuBranch").dataset.assignedBranch || document.getElementById("teacherStuBranch").value;
      const email = document.getElementById("teacherStuEmail").value.trim().toLowerCase();
      const password = document.getElementById("teacherStuPassword").value;
      const confirmPwd = document.getElementById("teacherStuConfirm").value;

      const showErr = (msg) => {
        alertBox.textContent = msg;
        alertBox.classList.remove("d-none");
      };

      if (!branch) return showErr("Your teacher account has no assigned branch. Contact an administrator.");
      if (name.length < 2) return showErr("Full name must be at least 2 characters.");
      if (usn.length < 3) return showErr("USN / Student ID must be at least 3 characters.");
      if (!semester || semester < 1 || semester > 8) return showErr("Please select a semester (1–8).");
      if (!email || !email.includes("@")) return showErr("Please enter a valid email address.");
      if (password.length < 8) return showErr("Password must be at least 8 characters long.");
      if (password !== confirmPwd) return showErr("Passwords do not match.");

      saveBtn.disabled = true;
      saveBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Adding...';
      try {
        const created = await api("/api/teacher/students", {
          method: "POST",
          body: { name, usn, semester, branch, email, password },
        });
        teacherStudentModal.hide();
        showToast(`Student ${created.name} (${created.usn}) added to ${created.branch}.`, "success");
        // Show all statuses so the newly added (approved) student is immediately visible
        const statusFilter = document.getElementById("stuFilterStatus");
        if (statusFilter && statusFilter.value === "pending") {
          statusFilter.value = "";
        }
        await refreshAll();
      } catch (err) {
        showErr(err.message);
      } finally {
        saveBtn.disabled = false;
        saveBtn.innerHTML = '<i class="bi bi-person-check me-1"></i>Add Student';
      }
    });

    document.getElementById("stuSearch").addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadStudents().catch((err) => showToast(err.message, "danger"));
    });

    document.getElementById("teacherRefreshBtn").addEventListener("click", refreshAll);

    // Initialize Leaflet map properly when Sessions tab becomes visible
    document.querySelectorAll('[data-bs-target="#tSessions"]').forEach((tabBtn) => {
      tabBtn.addEventListener("shown.bs.tab", () => {
        initMapIfPossible();
        if (map) setTimeout(() => map.invalidateSize(), 120);
      });
    });

    document.getElementById("sessRadius").addEventListener("input", () => {
      if (mapCircle) mapCircle.setRadius(Number(document.getElementById("sessRadius").value) || 50);
    });

    document.getElementById("useMyLocationBtn").addEventListener("click", async () => {
      const btn = document.getElementById("useMyLocationBtn");
      const hint = document.getElementById("gpsPickHint");
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Locating...';
      try {
        const pos = await getDevicePosition();
        initMapIfPossible();
        setClassroomPin(pos.latitude, pos.longitude, true);
        hint.textContent = `GPS locked (±${pos.accuracy_meters}m accuracy).`;
        showToast("Classroom GPS pinned to your current location!", "success");
      } catch (err) {
        showToast(err.message, "warning");
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-crosshair me-1"></i>Use My GPS';
      }
    });

    document.getElementById("createSessionForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = {
        subject_id: Number(document.getElementById("sessSubject").value),
        title: document.getElementById("sessTitle").value.trim(),
        latitude: Number(document.getElementById("sessLat").value),
        longitude: Number(document.getElementById("sessLng").value),
        radius_meters: Number(document.getElementById("sessRadius").value),
        duration_minutes: Number(document.getElementById("sessDuration").value),
      };
      if (!body.subject_id || Number.isNaN(body.latitude) || Number.isNaN(body.longitude)) {
        showToast("Please select a subject and set classroom GPS coordinates.", "warning");
        return;
      }
      const btn = document.getElementById("createSessionBtn");
      btn.disabled = true;
      try {
        await api("/api/teacher/sessions", { method: "POST", body });
        showToast("Live attendance session created!", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("sessionsList").addEventListener("click", async (e) => {
      const recBtn = e.target.closest("[data-view-records]");
      const closeBtn = e.target.closest("[data-close-session]");
      const delBtn = e.target.closest("[data-delete-session]");
      try {
        if (recBtn) {
          await openSessionRecords(recBtn.dataset.viewRecords);
        } else if (closeBtn) {
          await api(`/api/teacher/sessions/${closeBtn.dataset.closeSession}/close`, { method: "POST" });
          showToast("Session closed.", "info");
          await refreshAll();
        } else if (delBtn) {
          if (!confirm("Delete this session and all its attendance marks?")) return;
          await api(`/api/teacher/sessions/${delBtn.dataset.deleteSession}`, { method: "DELETE" });
          showToast("Session deleted.", "success");
          await refreshAll();
        }
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("stuFilterBtn").addEventListener("click", () => loadStudents().catch((e) => showToast(e.message, "danger")));
    document.getElementById("teacherStudentsBody").addEventListener("click", async (e) => {
      const assignBtn = e.target.closest("[data-assign-subjects]");
      if (assignBtn) {
        await openAssignSubjectsModal(
          assignBtn.dataset.assignSubjects,
          assignBtn.dataset.stuName,
          assignBtn.dataset.stuSem,
          assignBtn.dataset.stuBranch
        ).catch((err) => showToast(err.message, "danger"));
        return;
      }
      const btn = e.target.closest("[data-student-decision]");
      if (!btn) return;
      const id = btn.dataset.studentDecision;
      const decision = btn.dataset.decision;
      try {
        await api(`/api/teacher/students/${id}/approval`, { method: "POST", body: { decision } });
        showToast(`Student marked ${decision}.`, decision === "approved" ? "success" : "warning");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    async function handleDecisionClick(e) {
      const btn = e.target.closest("[data-request-decision], [data-student-decision]");
      if (!btn) return;
      try {
        if (btn.dataset.requestDecision) {
          const res = await api(`/api/teacher/approval-requests/${btn.dataset.requestDecision}/decision`, {
            method: "POST",
            body: { decision: btn.dataset.decision },
          });
          showToast(`Student ${res.student_name} ${btn.dataset.decision}.`, btn.dataset.decision === "approved" ? "success" : "warning");
        } else {
          await api(`/api/teacher/students/${btn.dataset.studentDecision}/approval`, {
            method: "POST",
            body: { decision: btn.dataset.decision },
          });
          showToast(`Student marked ${btn.dataset.decision}.`, btn.dataset.decision === "approved" ? "success" : "warning");
        }
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("pendingRequestsList").addEventListener("click", handleDecisionClick);
    document.getElementById("legacyPendingStudentsBody").addEventListener("click", handleDecisionClick);

    document.getElementById("reportSubjectSelect").addEventListener("change", (e) => {
      loadSubjectReport(e.target.value).catch((err) => showToast(err.message, "danger"));
    });
    document.getElementById("downloadSubjectCsvBtn").addEventListener("click", () => {
      const sid = document.getElementById("downloadSubjectCsvBtn").dataset.subjectId;
      if (sid) window.location.href = `/api/teacher/reports/subject/${sid}.csv`;
    });

    refreshAll();
  });
})();
