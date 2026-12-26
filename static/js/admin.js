/* Admin Control Center JavaScript */
(() => {
  const { api, showToast, escapeHtml, formatDateTime, branchLabel, resetPasswordToggles } = window.AttendAI;

  let teachersCache = [];
  let usersCache = [];
  let subjectsCache = [];
  let semestersCache = [];
  let allStudentsCache = [];
  let teacherModal, subjectModal, editUserModal, adminStudentModal, semesterModal;

  function statusBadge(status) {
    const map = {
      approved: "bg-soft-success",
      pending: "bg-soft-warning",
      rejected: "bg-soft-danger",
    };
    return `<span class="badge ${map[status] || "bg-soft-slate"} text-capitalize">${escapeHtml(status)}</span>`;
  }

  function roleBadge(role) {
    const map = {
      admin: "bg-soft-danger",
      teacher: "bg-soft-primary",
      student: "bg-soft-info",
    };
    return `<span class="badge ${map[role] || "bg-soft-slate"} text-uppercase">${escapeHtml(role)}</span>`;
  }

  function branchBadge(code) {
    if (!code) return '<span class="badge bg-soft-warning">Unassigned</span>';
    return `<span class="badge bg-soft-primary font-mono" title="${escapeHtml(branchLabel(code))}">${escapeHtml(code)}</span>`;
  }

  async function loadOverview() {
    const data = await api("/api/admin/overview");
    const m = data.metrics;
    document.getElementById("kpiTeachers").textContent = m.teachers;
    document.getElementById("kpiStudents").textContent = m.students;
    document.getElementById("kpiPending").textContent = m.pending_students;
    document.getElementById("kpiPendingTeachers").textContent = m.pending_teachers || 0;
    document.getElementById("kpiSubjects").textContent = m.subjects;

    const pendingBadge = document.getElementById("adminPendingBadge");
    const pendingTotal = (m.pending_students || 0) + (m.pending_teachers || 0);
    if (pendingTotal > 0) {
      pendingBadge.textContent = pendingTotal;
      pendingBadge.classList.remove("d-none");
    } else {
      pendingBadge.classList.add("d-none");
    }
    document.getElementById("kpiEnrolled").textContent = m.enrolled_students;
    document.getElementById("kpiActiveSessions").textContent = m.active_sessions;
    document.getElementById("kpiTotalSessions").textContent = m.total_sessions;
    document.getElementById("kpiRecords").textContent = m.total_attendance_records;

    const aiBadge = document.getElementById("aiEngineBadge");
    if (data.ai_engine && data.ai_engine.loaded) {
      aiBadge.className = "badge bg-soft-success px-3 py-2";
      aiBadge.innerHTML = `<i class="bi bi-cpu-fill me-1"></i>AI Ready (${escapeHtml(data.ai_engine.model_name)})`;
    } else {
      aiBadge.className = "badge bg-soft-warning px-3 py-2";
      aiBadge.innerHTML = `<i class="bi bi-exclamation-triangle me-1"></i>AI Models Missing`;
    }

    const tbody = document.getElementById("overviewAuditBody");
    if (!data.recent_audit_logs.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="text-center text-muted py-4">No events yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = data.recent_audit_logs
      .map(
        (l) => `
        <tr>
          <td class="small text-muted text-nowrap">${formatDateTime(l.created_at)}</td>
          <td>${l.actor_role ? roleBadge(l.actor_role) : '<span class="text-muted small">system</span>'}</td>
          <td class="font-mono small">${escapeHtml(l.action)}</td>
          <td class="small text-muted">${escapeHtml(l.details || "—")}</td>
          <td class="font-mono small text-muted">${escapeHtml(l.ip_address || "—")}</td>
        </tr>`
      )
      .join("");
  }

  async function loadTeachers() {
    teachersCache = await api("/api/admin/teachers");
    const tbody = document.getElementById("teachersTableBody");
    const overviewBody = document.getElementById("overviewTeachersBody");
    if (!teachersCache.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-4">No teachers found. Click "Add Teacher" to create one.</td></tr>`;
      if (overviewBody) {
        overviewBody.innerHTML = `<tr><td colspan="4" class="text-center text-muted py-3">No teachers added yet.</td></tr>`;
      }
    } else {
      tbody.innerHTML = teachersCache
        .map(
          (t) => `
          <tr>
            <td class="fw-semibold">${escapeHtml(t.name)}</td>
            <td class="small">${escapeHtml(t.email)}</td>
            <td class="small">${branchBadge(t.branch)}</td>
            <td>${statusBadge(t.approval_status)}${t.is_active ? "" : ' <span class="badge bg-soft-danger">Inactive</span>'}</td>
            <td class="small text-muted">${formatDateTime(t.created_at)}</td>
            <td class="text-end text-nowrap">
              ${t.approval_status === "pending" ? `<button class="btn btn-success btn-sm me-1" title="Approve Teacher Registration" data-teacher-approval="${t.id}" data-decision="approved"><i class="bi bi-check-lg"></i></button><button class="btn btn-outline-danger btn-sm me-1" title="Reject Teacher Registration" data-teacher-approval="${t.id}" data-decision="rejected"><i class="bi bi-x-lg"></i></button>` : ""}
              <button class="btn btn-outline-primary btn-sm me-1" title="Edit Teacher" data-edit-teacher="${t.id}"><i class="bi bi-pencil"></i></button>
              <button class="btn btn-outline-${t.is_active ? "warning" : "success"} btn-sm me-1" title="${t.is_active ? "Deactivate" : "Activate"}" data-toggle-teacher="${t.id}" data-active="${t.is_active}">
                <i class="bi bi-${t.is_active ? "pause-circle" : "play-circle"}"></i>
              </button>
              <button class="btn btn-outline-danger btn-sm" title="Delete Teacher" data-delete-teacher="${t.id}"><i class="bi bi-trash"></i></button>
            </td>
          </tr>`
        )
        .join("");

      if (overviewBody) {
        overviewBody.innerHTML = teachersCache
          .map(
            (t) => `
            <tr>
              <td class="fw-semibold">${escapeHtml(t.name)}</td>
              <td class="small">${escapeHtml(t.email)}</td>
              <td class="small">${branchBadge(t.branch)}</td>
              <td>${statusBadge(t.approval_status)}${t.is_active ? "" : ' <span class="badge bg-soft-danger">Inactive</span>'}</td>
            </tr>`
          )
          .join("");
      }
    }
    populateTeacherDropdown();
  }

  function populateTeacherDropdown(selectedBranch = null, preserveTeacherId = null) {
    const sel = document.getElementById("subjectTeacher");
    if (!sel) return;
    const targetBranch = selectedBranch || document.getElementById("subjectBranch")?.value || "";
    const activeTeachers = teachersCache.filter((t) => t.is_active && t.approval_status === "approved");
    activeTeachers.sort((a, b) => {
      const aMatch = targetBranch && a.branch === targetBranch ? 0 : 1;
      const bMatch = targetBranch && b.branch === targetBranch ? 0 : 1;
      if (aMatch !== bMatch) return aMatch - bMatch;
      return a.name.localeCompare(b.name);
    });

    sel.innerHTML =
      `<option value="">-- Unassigned --</option>` +
      activeTeachers
        .map((t) => {
          const matchTag = targetBranch && t.branch === targetBranch ? " ★" : "";
          const bCode = t.branch || "Unassigned";
          return `<option value="${t.id}">${escapeHtml(t.name)} [${escapeHtml(bCode)}]${matchTag}</option>`;
        })
        .join("");

    if (preserveTeacherId !== null && preserveTeacherId !== undefined) {
      sel.value = String(preserveTeacherId);
    }
  }

  async function loadUsers() {
    const params = new URLSearchParams();
    const role = document.getElementById("userRoleFilter").value;
    const branch = document.getElementById("userBranchFilter").value;
    const semester = document.getElementById("userSemesterFilter").value;
    const approval = document.getElementById("userStatusFilter").value;
    const q = document.getElementById("userSearchInput").value.trim();
    if (role) params.set("role", role);
    if (branch) params.set("branch", branch);
    if (semester) params.set("semester", semester);
    if (approval) params.set("approval_status", approval);
    if (q) params.set("q", q);

    usersCache = await api(`/api/admin/users?${params.toString()}`);
    const tbody = document.getElementById("usersTableBody");
    if (!usersCache.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No matching users.</td></tr>`;
      return;
    }
    tbody.innerHTML = usersCache
      .map((u) => {
        let academic = "";
        if (u.role === "student") {
          academic = `${escapeHtml(u.usn || "")} &middot; S${u.semester ?? "-"} &middot; ${branchBadge(u.branch)}`;
        } else if (u.role === "teacher") {
          academic = branchBadge(u.branch);
        } else {
          academic = `<span class="small text-muted">All Branches</span>`;
        }

        const face =
          u.role === "student"
            ? u.face_enrolled
              ? `<span class="badge bg-soft-success"><i class="bi bi-check2"></i> ${u.face_samples_count} samples</span>`
              : `<span class="badge bg-soft-slate">Not enrolled</span>`
            : `<span class="text-muted small">N/A</span>`;

        const actions = [];
        if (u.role === "student" || u.role === "teacher") {
          actions.push(`<button class="btn btn-outline-primary btn-sm" title="Assign Branch / Edit" data-edit-user="${u.id}"><i class="bi bi-pencil"></i></button>`);
        }
        if ((u.role === "student" || u.role === "teacher") && u.approval_status !== "approved") {
          actions.push(`<button class="btn btn-outline-success btn-sm" title="Approve Registration" data-approve-user="${u.id}"><i class="bi bi-check-lg"></i></button>`);
        }
        if (u.role === "student" && u.face_enrolled) {
          actions.push(`<button class="btn btn-outline-warning btn-sm" title="Reset Face Data" data-reset-face="${u.id}"><i class="bi bi-arrow-counterclockwise"></i></button>`);
        }
        if (u.role !== "admin") {
          actions.push(`<button class="btn btn-outline-${u.is_active ? "secondary" : "primary"} btn-sm" title="${u.is_active ? "Suspend" : "Activate"}" data-toggle-user="${u.id}" data-active="${u.is_active}"><i class="bi bi-${u.is_active ? "slash-circle" : "check-circle"}"></i></button>`);
          actions.push(`<button class="btn btn-outline-danger btn-sm" title="Delete" data-delete-user="${u.id}"><i class="bi bi-trash"></i></button>`);
        }

        return `
          <tr>
            <td>
              <div class="fw-semibold">${escapeHtml(u.name)}</div>
              <div class="small text-muted">${escapeHtml(u.email)}</div>
            </td>
            <td>${roleBadge(u.role)}</td>
            <td class="small font-mono">${academic}</td>
            <td>${statusBadge(u.approval_status)}</td>
            <td>${face}</td>
            <td>${u.is_active ? '<span class="badge bg-soft-success">Active</span>' : '<span class="badge bg-soft-danger">Disabled</span>'}</td>
            <td class="text-end text-nowrap"><div class="d-inline-flex gap-1">${actions.join("")}</div></td>
          </tr>`;
      })
      .join("");
  }

  async function loadSubjects() {
    subjectsCache = await api("/api/admin/subjects");
    const tbody = document.getElementById("subjectsTableBody");
    if (!subjectsCache.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-4">No subjects configured yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = subjectsCache
      .map(
        (s) => `
        <tr>
          <td class="font-mono fw-semibold">${escapeHtml(s.code)}</td>
          <td>${escapeHtml(s.name)}</td>
          <td><span class="badge bg-soft-slate me-1">Sem ${s.semester}</span>${branchBadge(s.branch)}</td>
          <td class="small">${s.teacher_name ? escapeHtml(s.teacher_name) : '<span class="text-warning">Unassigned</span>'}</td>
          <td class="small text-muted">${s.sessions_count}</td>
          <td class="text-end text-nowrap">
            <button class="btn btn-outline-primary btn-sm me-1" data-edit-subject="${s.id}"><i class="bi bi-pencil"></i></button>
            <button class="btn btn-outline-danger btn-sm" data-delete-subject="${s.id}"><i class="bi bi-trash"></i></button>
          </td>
        </tr>`
      )
      .join("");
  }

  async function loadConnections() {
    const [applications, requests, assignments, approvedStudents] = await Promise.all([
      api("/api/admin/teachers"),
      api("/api/admin/approval-requests"),
      api("/api/admin/assignments"),
      api("/api/admin/users?role=student&approval_status=approved"),
    ]);
    allStudentsCache = approvedStudents;

    const pendingTeachers = applications.filter((t) => t.approval_status === "pending");
    const appsEl = document.getElementById("adminTeacherApplications");
    if (!pendingTeachers.length) {
      appsEl.innerHTML = `<div class="text-muted small py-2">No pending teacher applications.</div>`;
    } else {
      appsEl.innerHTML = pendingTeachers
        .map(
          (t) => `
          <div class="d-flex flex-column flex-sm-row justify-content-between align-items-sm-center gap-2 border rounded-3 p-3 bg-light">
            <div>
              <div class="fw-semibold small">${escapeHtml(t.name)} <span class="badge bg-soft-warning text-capitalize ms-1">pending</span></div>
              <div class="text-muted" style="font-size:0.78rem;">${escapeHtml(t.email)} &middot; ${escapeHtml(t.department || branchLabel(t.branch))} &middot; ${escapeHtml(formatDateTime(t.created_at))}</div>
            </div>
            <div class="d-flex gap-2 flex-shrink-0">
              <button class="btn btn-success btn-sm" data-teacher-approval="${t.id}" data-decision="approved"><i class="bi bi-check-lg me-1"></i>Approve</button>
              <button class="btn btn-outline-danger btn-sm" data-teacher-approval="${t.id}" data-decision="rejected"><i class="bi bi-x-lg me-1"></i>Reject</button>
            </div>
          </div>`
        )
        .join("");
    }

    const reqBody = document.getElementById("adminRequestsBody");
    if (!requests.length) {
      reqBody.innerHTML = `<tr><td colspan="5" class="text-center text-muted py-4">No student approval requests yet.</td></tr>`;
    } else {
      reqBody.innerHTML = requests
        .map(
          (r) => `
          <tr>
            <td><div class="fw-semibold small">${escapeHtml(r.student_name || "Student")}</div><div class="small text-muted">${escapeHtml(r.student_email || "")}</div></td>
            <td class="small font-mono">${escapeHtml(r.student_usn || "")} &middot; S${r.student_semester ?? "-"} &middot; ${escapeHtml(r.student_branch || "")}</td>
            <td class="small">${escapeHtml(r.teacher_name || "Teacher")} <span class="text-muted font-mono">(${escapeHtml(r.teacher_branch || "")})</span></td>
            <td>${statusBadge(r.status)}</td>
            <td class="small text-muted">${escapeHtml(formatDateTime(r.created_at))}</td>
          </tr>`
        )
        .join("");
    }

    // Assignment dropdowns
    const stuSel = document.getElementById("assignStudentSelect");
    const subSel = document.getElementById("assignSubjectSelect");
    const prevStu = stuSel.value;
    const prevSub = subSel.value;
    stuSel.innerHTML = approvedStudents.length
      ? approvedStudents
          .map((s) => `<option value="${s.id}">${escapeHtml(s.name)} (${escapeHtml(s.usn || "No USN")} · S${s.semester ?? "-"} ${escapeHtml(s.branch || "")})</option>`)
          .join("")
      : `<option value="">No approved students</option>`;
    if (prevStu && approvedStudents.some((s) => String(s.id) === prevStu)) stuSel.value = prevStu;
    subSel.innerHTML = subjectsCache.length
      ? subjectsCache
          .map((s) => `<option value="${s.id}">${escapeHtml(s.code)} — ${escapeHtml(s.name)} (S${s.semester} ${escapeHtml(s.branch)})</option>`)
          .join("")
      : `<option value="">No subjects</option>`;
    if (prevSub && subjectsCache.some((s) => String(s.id) === prevSub)) subSel.value = prevSub;

    const assignBody = document.getElementById("adminAssignmentsBody");
    if (!assignments.length) {
      assignBody.innerHTML = `<tr><td colspan="5" class="text-center text-muted py-4">No explicit subject assignments yet. Legacy students use branch &amp; semester matching.</td></tr>`;
    } else {
      assignBody.innerHTML = assignments
        .map(
          (a) => `
          <tr>
            <td class="small fw-semibold">${escapeHtml(a.student_name || "Student #" + a.student_id)}</td>
            <td class="small font-mono">${escapeHtml(a.student_usn || "")}</td>
            <td class="small"><span class="badge bg-soft-primary font-mono">${escapeHtml(a.code)}</span> ${escapeHtml(a.name)}</td>
            <td class="small">Sem ${a.semester} &middot; ${escapeHtml(a.branch)}</td>
            <td class="text-end"><button class="btn btn-outline-danger btn-sm" data-remove-assignment="${a.student_id}" data-subject-id="${a.subject_id}" title="Remove assignment"><i class="bi bi-trash"></i></button></td>
          </tr>`
        )
        .join("");
    }
  }

  async function loadFullAudit() {
    const logs = await api("/api/admin/audit-logs?limit=150");
    const tbody = document.getElementById("fullAuditBody");
    if (!logs.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-4">No audit entries found.</td></tr>`;
      return;
    }
    tbody.innerHTML = logs
      .map(
        (l) => `
        <tr>
          <td class="small text-muted text-nowrap">${formatDateTime(l.created_at)}</td>
          <td>${l.actor_role ? roleBadge(l.actor_role) : '<span class="text-muted small">system</span>'}</td>
          <td class="font-mono small">${escapeHtml(l.action)}</td>
          <td class="small text-muted">${escapeHtml(l.target_type || "")} ${l.target_id ? "#" + escapeHtml(l.target_id) : ""}</td>
          <td class="small">${escapeHtml(l.details || "—")}</td>
          <td class="font-mono small text-muted">${escapeHtml(l.ip_address || "—")}</td>
        </tr>`
      )
      .join("");
  }

  function populateSemesterDropdowns() {
    const activeSemesters = semestersCache.filter((s) => s.is_active);
    const list = activeSemesters.length ? activeSemesters : semestersCache;

    const filterSel = document.getElementById("userSemesterFilter");
    if (filterSel) {
      const prev = filterSel.value;
      filterSel.innerHTML = '<option value="">All Semesters</option>' +
        semestersCache.map((s) => `<option value="${s.number}">${escapeHtml(s.name)}</option>`).join("");
      if (prev) filterSel.value = prev;
    }

    ["subjectSemester", "editUserSemester"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = list.map((s) => `<option value="${s.number}">${escapeHtml(s.name)}</option>`).join("");
      if (prev && list.some((s) => String(s.number) === String(prev))) el.value = prev;
    });

    const stuSel = document.getElementById("adminStuSemester");
    if (stuSel) {
      const prev = stuSel.value;
      stuSel.innerHTML = '<option value="">Select semester...</option>' +
        list.map((s) => `<option value="${s.number}">${escapeHtml(s.name)}</option>`).join("");
      if (prev && list.some((s) => String(s.number) === String(prev))) stuSel.value = prev;
    }
  }

  async function loadSemesters() {
    semestersCache = await api("/api/admin/semesters");
    populateSemesterDropdowns();
    const body = document.getElementById("semestersTableBody");
    if (!body) return;
    if (!semestersCache.length) {
      body.innerHTML = '<tr><td colspan="5" class="text-center text-muted py-4">No semesters configured.</td></tr>';
      return;
    }
    body.innerHTML = semestersCache.map((s) => {
      const usage = s.usage || {};
      const totalUsage = Object.values(usage).reduce((acc, v) => acc + Number(v || 0), 0);
      const usageParts = [];
      if (usage.students) usageParts.push(`${usage.students} students`);
      if (usage.subjects) usageParts.push(`${usage.subjects} subjects`);
      if (usage.sessions) usageParts.push(`${usage.sessions} sessions`);
      const usageText = usageParts.length ? usageParts.join(", ") : "Unused";
      const statusHtml = s.is_active
        ? '<span class="badge bg-soft-success">Active</span>'
        : '<span class="badge bg-soft-slate">Inactive</span>';
      const delBtn = totalUsage === 0
        ? `<button class="btn btn-outline-danger btn-sm" data-delete-semester="${s.id}" title="Delete unused semester"><i class="bi bi-trash"></i></button>`
        : `<button class="btn btn-outline-secondary btn-sm" disabled title="In use — deactivate instead"><i class="bi bi-lock"></i></button>`;
      return `
        <tr>
          <td class="fw-semibold font-mono">Sem ${s.number}</td>
          <td class="fw-semibold">${escapeHtml(s.name)}</td>
          <td class="small text-muted">${escapeHtml(usageText)}</td>
          <td>${statusHtml}</td>
          <td class="text-end">
            <div class="btn-group btn-group-sm">
              <button class="btn btn-outline-primary" data-edit-semester="${s.id}">Edit</button>
              <button class="btn btn-outline-secondary" data-toggle-semester="${s.id}" data-active="${s.is_active}">${s.is_active ? "Deactivate" : "Activate"}</button>
              ${delBtn}
            </div>
          </td>
        </tr>
      `;
    }).join("");
  }

  async function refreshAll() {
    try {
      await Promise.all([loadOverview(), loadTeachers(), loadUsers(), loadSubjects(), loadSemesters(), loadFullAudit()]);
      await loadConnections();
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    teacherModal = new bootstrap.Modal(document.getElementById("teacherModal"));
    subjectModal = new bootstrap.Modal(document.getElementById("subjectModal"));
    editUserModal = new bootstrap.Modal(document.getElementById("editUserModal"));
    adminStudentModal = new bootstrap.Modal(document.getElementById("adminStudentModal"));
    semesterModal = new bootstrap.Modal(document.getElementById("semesterModal"));

    document.getElementById("teacherModal").addEventListener("hidden.bs.modal", () => {
      resetPasswordToggles(document.getElementById("teacherModal"));
    });

    document.getElementById("adminStudentModal").addEventListener("hidden.bs.modal", () => {
      resetPasswordToggles(document.getElementById("adminStudentModal"));
      document.getElementById("adminStuAlert").classList.add("d-none");
    });

    document.getElementById("adminRefreshBtn").addEventListener("click", refreshAll);
    const jumpTeachersBtn = document.getElementById("jumpToTeachersBtn");
    if (jumpTeachersBtn) {
      jumpTeachersBtn.addEventListener("click", () => {
        const tabBtn = document.querySelector('[data-bs-target="#tabTeachers"]');
        if (tabBtn) bootstrap.Tab.getOrCreateInstance(tabBtn).show();
      });
    }
    document.getElementById("refreshAuditBtn").addEventListener("click", loadFullAudit);
    document.getElementById("refreshConnectionsBtn").addEventListener("click", () => loadConnections().catch((e) => showToast(e.message, "danger")));

    async function handleTeacherApprovalClick(e) {
      const btn = e.target.closest("[data-teacher-approval]");
      if (!btn) return;
      try {
        const res = await api(`/api/admin/teachers/${btn.dataset.teacherApproval}/approval`, {
          method: "POST",
          body: { approval_status: btn.dataset.decision },
        });
        showToast(`Teacher ${res.name} ${btn.dataset.decision}.`, btn.dataset.decision === "approved" ? "success" : "warning");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    }
    document.getElementById("adminTeacherApplications").addEventListener("click", handleTeacherApprovalClick);
    document.getElementById("teachersTableBody").addEventListener("click", handleTeacherApprovalClick);

    document.getElementById("assignStudentSubjectBtn").addEventListener("click", async () => {
      const studentId = Number(document.getElementById("assignStudentSelect").value);
      const subjectId = Number(document.getElementById("assignSubjectSelect").value);
      if (!studentId || !subjectId) {
        showToast("Select an approved student and a subject.", "warning");
        return;
      }
      try {
        await api("/api/admin/assignments", { method: "POST", body: { student_id: studentId, subject_id: subjectId } });
        showToast("Subject assigned to student.", "success");
        await loadConnections();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("adminAssignmentsBody").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-remove-assignment]");
      if (!btn) return;
      try {
        await api(`/api/admin/assignments/${btn.dataset.removeAssignment}/${btn.dataset.subjectId}`, { method: "DELETE" });
        showToast("Assignment removed.", "warning");
        await loadConnections();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });
    document.getElementById("applyUserFilterBtn").addEventListener("click", () => loadUsers().catch((e) => showToast(e.message, "danger")));
    document.getElementById("userSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadUsers().catch((err) => showToast(err.message, "danger"));
    });
    document.getElementById("subjectBranch").addEventListener("change", (e) => {
      const currentTeacher = document.getElementById("subjectTeacher").value;
      populateTeacherDropdown(e.target.value, currentTeacher);
    });

    // Add Student button reset
    document.getElementById("newStudentBtn").addEventListener("click", () => {
      document.getElementById("adminStudentForm").reset();
      resetPasswordToggles(document.getElementById("adminStudentModal"));
      document.getElementById("adminStuAlert").classList.add("d-none");
      document.getElementById("adminStuApproval").value = "approved";
    });

    document.getElementById("adminStudentForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const alertBox = document.getElementById("adminStuAlert");
      const saveBtn = document.getElementById("adminStuSaveBtn");
      alertBox.classList.add("d-none");

      const name = document.getElementById("adminStuName").value.trim();
      const usn = document.getElementById("adminStuUsn").value.trim().toUpperCase();
      const semester = Number(document.getElementById("adminStuSemester").value);
      const branch = document.getElementById("adminStuBranch").value;
      const email = document.getElementById("adminStuEmail").value.trim().toLowerCase();
      const approval_status = document.getElementById("adminStuApproval").value || "approved";
      const password = document.getElementById("adminStuPassword").value;
      const confirmPwd = document.getElementById("adminStuConfirm").value;

      const showErr = (msg) => {
        alertBox.textContent = msg;
        alertBox.classList.remove("d-none");
      };

      if (name.length < 2) return showErr("Full name must be at least 2 characters.");
      if (usn.length < 3) return showErr("USN / Student ID must be at least 3 characters.");
      if (!semester || semester < 1 || semester > 8) return showErr("Please select a semester (1–8).");
      if (!branch) return showErr("Please select a branch.");
      if (!email || !email.includes("@")) return showErr("Please enter a valid email address.");
      if (password.length < 8) return showErr("Password must be at least 8 characters long.");
      if (password !== confirmPwd) return showErr("Passwords do not match.");

      saveBtn.disabled = true;
      saveBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Registering...';
      try {
        const created = await api("/api/admin/students", {
          method: "POST",
          body: { name, usn, semester, branch, email, password, approval_status },
        });
        adminStudentModal.hide();
        showToast(`Student ${created.name} (${created.usn}) added to ${created.branch}.`, "success");
        await refreshAll();
      } catch (err) {
        showErr(err.message);
      } finally {
        saveBtn.disabled = false;
        saveBtn.innerHTML = '<i class="bi bi-person-check me-1"></i>Register Student';
      }
    });

    // Add Teacher button reset
    document.getElementById("newTeacherBtn").addEventListener("click", () => {
      document.getElementById("teacherForm").reset();
      resetPasswordToggles(document.getElementById("teacherModal"));
      document.getElementById("teacherId").value = "";
      document.getElementById("teacherModalTitle").textContent = "Add Teacher Account";
      document.getElementById("teacherPassLabel").textContent = "Password *";
      document.getElementById("teacherPassword").required = true;
      document.getElementById("teacherPassHelp").classList.add("d-none");
    });

    document.getElementById("teacherForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("teacherId").value;
      const branch = document.getElementById("teacherBranch").value;
      if (!branch) {
        showToast("Please select a branch.", "warning");
        return;
      }
      const body = {
        name: document.getElementById("teacherName").value.trim(),
        email: document.getElementById("teacherEmail").value.trim(),
        branch,
      };
      const pwd = document.getElementById("teacherPassword").value;
      if (id) {
        if (pwd) body.new_password = pwd;
      } else {
        body.password = pwd;
      }

      try {
        if (id) {
          await api(`/api/admin/teachers/${id}`, { method: "PATCH", body });
          showToast("Teacher updated successfully.", "success");
        } else {
          await api("/api/admin/teachers", { method: "POST", body });
          showToast("Teacher account created.", "success");
        }
        teacherModal.hide();
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    // Teacher table delegation
    document.getElementById("teachersTableBody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-edit-teacher]");
      const toggleBtn = e.target.closest("[data-toggle-teacher]");
      const delBtn = e.target.closest("[data-delete-teacher]");

      if (editBtn) {
        const t = teachersCache.find((item) => item.id === Number(editBtn.dataset.editTeacher));
        if (!t) return;
        resetPasswordToggles(document.getElementById("teacherModal"));
        document.getElementById("teacherId").value = t.id;
        document.getElementById("teacherName").value = t.name;
        document.getElementById("teacherEmail").value = t.email;
        document.getElementById("teacherBranch").value = t.branch || "";
        document.getElementById("teacherPassword").value = "";
        document.getElementById("teacherPassword").required = false;
        document.getElementById("teacherPassLabel").textContent = "Reset Password (optional)";
        document.getElementById("teacherPassHelp").classList.remove("d-none");
        document.getElementById("teacherModalTitle").textContent = "Edit Teacher Account";
        teacherModal.show();
      } else if (toggleBtn) {
        const id = toggleBtn.dataset.toggleTeacher;
        const active = toggleBtn.dataset.active === "true";
        try {
          await api(`/api/admin/teachers/${id}`, { method: "PATCH", body: { is_active: !active } });
          showToast(`Teacher ${active ? "deactivated" : "activated"}.`, "success");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "danger");
        }
      } else if (delBtn) {
        if (!confirm("Delete this teacher account? Assigned subjects will become unassigned.")) return;
        try {
          await api(`/api/admin/teachers/${delBtn.dataset.deleteTeacher}`, { method: "DELETE" });
          showToast("Teacher deleted.", "success");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "danger");
        }
      }
    });

    // Edit user / assign branch submit
    document.getElementById("editUserForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("editUserId").value;
      const role = document.getElementById("editUserRole").value;
      const body = {
        name: document.getElementById("editUserName").value.trim(),
        branch: document.getElementById("editUserBranch").value,
      };
      if (role === "student") {
        body.semester = Number(document.getElementById("editUserSemester").value);
      }
      try {
        await api(`/api/admin/users/${id}`, { method: "PATCH", body });
        showToast("User branch updated.", "success");
        editUserModal.hide();
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    // Users table delegation
    document.getElementById("usersTableBody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-edit-user]");
      const approveBtn = e.target.closest("[data-approve-user]");
      const resetFaceBtn = e.target.closest("[data-reset-face]");
      const toggleBtn = e.target.closest("[data-toggle-user]");
      const delBtn = e.target.closest("[data-delete-user]");

      try {
        if (editBtn) {
          const u = usersCache.find((item) => item.id === Number(editBtn.dataset.editUser));
          if (!u) return;
          document.getElementById("editUserId").value = u.id;
          document.getElementById("editUserRole").value = u.role;
          document.getElementById("editUserName").value = u.name;
          document.getElementById("editUserBranch").value = u.branch || "";
          const semWrap = document.getElementById("editUserSemesterWrap");
          if (u.role === "student") {
            semWrap.classList.remove("d-none");
            document.getElementById("editUserSemester").value = u.semester || 1;
          } else {
            semWrap.classList.add("d-none");
          }
          editUserModal.show();
        } else if (approveBtn) {
          await api(`/api/admin/users/${approveBtn.dataset.approveUser}`, {
            method: "PATCH",
            body: { approval_status: "approved" },
          });
          showToast("Registration approved.", "success");
          await refreshAll();
        } else if (resetFaceBtn) {
          if (!confirm("Clear this student's encrypted facial template so they can re-enroll?")) return;
          const res = await api(`/api/admin/users/${resetFaceBtn.dataset.resetFace}/reset-face`, { method: "POST" });
          showToast(res.message, "warning");
          await refreshAll();
        } else if (toggleBtn) {
          const active = toggleBtn.dataset.active === "true";
          await api(`/api/admin/users/${toggleBtn.dataset.toggleUser}`, {
            method: "PATCH",
            body: { is_active: !active },
          });
          showToast(`Account ${active ? "suspended" : "activated"}.`, "success");
          await refreshAll();
        } else if (delBtn) {
          if (!confirm("Permanently delete this user and associated records?")) return;
          await api(`/api/admin/users/${delBtn.dataset.deleteUser}`, { method: "DELETE" });
          showToast("User deleted.", "success");
          await refreshAll();
        }
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    // Add Subject button reset
    document.getElementById("newSubjectBtn").addEventListener("click", () => {
      document.getElementById("subjectForm").reset();
      document.getElementById("subjectId").value = "";
      document.getElementById("subjectModalTitle").textContent = "Add Subject";
      populateTeacherDropdown("");
    });

    document.getElementById("subjectForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("subjectId").value;
      const teacherVal = document.getElementById("subjectTeacher").value;
      const branch = document.getElementById("subjectBranch").value;
      if (!branch) {
        showToast("Please select a branch.", "warning");
        return;
      }
      const body = {
        code: document.getElementById("subjectCode").value.trim().toUpperCase(),
        name: document.getElementById("subjectName").value.trim(),
        semester: Number(document.getElementById("subjectSemester").value),
        branch,
        teacher_id: teacherVal ? Number(teacherVal) : null,
      };
      try {
        if (id) {
          await api(`/api/admin/subjects/${id}`, { method: "PATCH", body });
          showToast("Subject updated.", "success");
        } else {
          await api("/api/admin/subjects", { method: "POST", body });
          showToast("Subject created.", "success");
        }
        subjectModal.hide();
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("subjectsTableBody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-edit-subject]");
      const delBtn = e.target.closest("[data-delete-subject]");
      if (editBtn) {
        const s = subjectsCache.find((item) => item.id === Number(editBtn.dataset.editSubject));
        if (!s) return;
        document.getElementById("subjectId").value = s.id;
        document.getElementById("subjectCode").value = s.code;
        document.getElementById("subjectName").value = s.name;
        document.getElementById("subjectSemester").value = s.semester;
        document.getElementById("subjectBranch").value = s.branch;
        populateTeacherDropdown(s.branch, s.teacher_id || "");
        document.getElementById("subjectModalTitle").textContent = "Edit Subject";
        subjectModal.show();
      } else if (delBtn) {
        if (!confirm("Delete this subject and all its attendance sessions?")) return;
        try {
          await api(`/api/admin/subjects/${delBtn.dataset.deleteSubject}`, { method: "DELETE" });
          showToast("Subject deleted.", "success");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "danger");
        }
      }
    });

    document.getElementById("addSemesterBtn").addEventListener("click", () => {
      document.getElementById("semesterForm").reset();
      document.getElementById("semesterId").value = "";
      document.getElementById("semesterNumber").disabled = false;
      document.getElementById("semesterIsActive").checked = true;
      document.getElementById("semesterModalTitle").textContent = "Add Semester";
      semesterModal.show();
    });

    document.getElementById("semesterForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("semesterId").value;
      const number = Number(document.getElementById("semesterNumber").value);
      const name = document.getElementById("semesterName").value.trim();
      const is_active = document.getElementById("semesterIsActive").checked;
      try {
        if (id) {
          await api(`/api/admin/semesters/${id}`, { method: "PATCH", body: { name, is_active } });
          showToast("Semester updated.", "success");
        } else {
          await api("/api/admin/semesters", { method: "POST", body: { number, name, is_active } });
          showToast("Semester created.", "success");
        }
        semesterModal.hide();
        await refreshAll();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("semestersTableBody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-edit-semester]");
      const toggleBtn = e.target.closest("[data-toggle-semester]");
      const delBtn = e.target.closest("[data-delete-semester]");
      if (editBtn) {
        const s = semestersCache.find((item) => item.id === Number(editBtn.dataset.editSemester));
        if (!s) return;
        document.getElementById("semesterId").value = s.id;
        document.getElementById("semesterNumber").value = s.number;
        document.getElementById("semesterNumber").disabled = true;
        document.getElementById("semesterName").value = s.name;
        document.getElementById("semesterIsActive").checked = Boolean(s.is_active);
        document.getElementById("semesterModalTitle").textContent = `Edit Semester ${s.number}`;
        semesterModal.show();
      } else if (toggleBtn) {
        const id = toggleBtn.dataset.toggleSemester;
        const active = toggleBtn.dataset.active === "true";
        try {
          await api(`/api/admin/semesters/${id}`, { method: "PATCH", body: { is_active: !active } });
          showToast(`Semester ${active ? "deactivated" : "activated"}.`, "info");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "danger");
        }
      } else if (delBtn) {
        if (!confirm("Delete this unused semester?")) return;
        try {
          await api(`/api/admin/semesters/${delBtn.dataset.deleteSemester}`, { method: "DELETE" });
          showToast("Semester deleted.", "success");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "danger");
        }
      }
    });

    refreshAll();
  });
})();
