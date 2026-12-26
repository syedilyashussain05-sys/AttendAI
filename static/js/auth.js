/* Login & Student Registration handlers */
(() => {
  const { api, showToast } = window.AttendAI;

  // Login form
  const loginForm = document.getElementById("loginForm");
  if (loginForm) {
    const alertBox = document.getElementById("loginAlert");
    const submitBtn = document.getElementById("loginSubmit");
    const identLabel = document.getElementById("identifierLabel");
    const identInput = document.getElementById("identifier");
    const footerHint = document.getElementById("loginFooterHint");

    const roleMeta = {
      admin: {
        label: "Admin Email Address",
        placeholder: "e.g. admin@campus.edu",
        btn: "Sign In as Admin",
        footer: '<i class="bi bi-shield-check text-primary me-1"></i>Administrator accounts are provisioned securely on the server.',
      },
      teacher: {
        label: "Teacher Email Address",
        placeholder: "e.g. faculty@campus.edu",
        btn: "Sign In as Teacher",
        footer: '<i class="bi bi-info-circle text-primary me-1"></i>Faculty accounts require Admin approval. <a href="/teacher-register" class="fw-semibold text-decoration-none">Apply as Teacher</a>',
      },
      student: {
        label: "Email Address or Student USN",
        placeholder: "e.g. 1BG22CS001 or student@campus.edu",
        btn: "Sign In as Student",
        footer: 'New student? <a href="/register" class="fw-semibold text-decoration-none">Create your student account</a>',
      },
    };

    function getSelectedRole() {
      const checked = loginForm.querySelector('input[name="role"]:checked');
      return checked ? checked.value : "student";
    }

    function applyRoleUI(role) {
      const meta = roleMeta[role] || roleMeta.student;
      if (identLabel) identLabel.textContent = meta.label;
      if (identInput) identInput.placeholder = meta.placeholder;
      if (submitBtn && !submitBtn.disabled) {
        submitBtn.innerHTML = `<i class="bi bi-box-arrow-in-right me-1"></i>${meta.btn}`;
      }
      if (footerHint) footerHint.innerHTML = meta.footer;
    }

    loginForm.querySelectorAll('input[name="role"]').forEach((radio) => {
      radio.addEventListener("change", () => {
        alertBox.classList.add("d-none");
        applyRoleUI(radio.value);
      });
    });

    document.querySelectorAll(".demo-fill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetRole = btn.dataset.role;
        if (targetRole) {
          const radio = loginForm.querySelector(`input[name="role"][value="${targetRole}"]`);
          if (radio) {
            radio.checked = true;
            applyRoleUI(targetRole);
          }
        }
        document.getElementById("identifier").value = btn.dataset.email || "";
        document.getElementById("password").value = btn.dataset.pass || "";
        alertBox.classList.add("d-none");
      });
    });

    applyRoleUI(getSelectedRole());

    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      alertBox.classList.add("d-none");
      const role = getSelectedRole();
      const identifier = document.getElementById("identifier").value.trim();
      const password = document.getElementById("password").value;
      if (!identifier || !password) {
        alertBox.textContent = "Please enter your email/USN and password.";
        alertBox.classList.remove("d-none");
        return;
      }

      submitBtn.disabled = true;
      submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Signing in...';
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: { identifier, password, role },
        });
        showToast(res.message || "Signed in!", "success");
        window.location.href = res.redirect_url || "/";
      } catch (err) {
        alertBox.textContent = err.message;
        alertBox.classList.remove("d-none");
      } finally {
        submitBtn.disabled = false;
        applyRoleUI(getSelectedRole());
      }
    });
  }

  // Registration form (Students ONLY — teachers are created exclusively by Admin)
  const registerForm = document.getElementById("registerForm");
  if (registerForm) {
    const alertBox = document.getElementById("registerAlert");
    const submitBtn = document.getElementById("registerSubmit");

    registerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      alertBox.classList.add("d-none");

      const branch = document.getElementById("regBranch").value;
      const semester = Number(document.getElementById("regSemester").value);
      const password = document.getElementById("regPassword").value;
      const confirm = document.getElementById("regConfirm").value;

      if (!semester) {
        alertBox.textContent = "Please select your semester (1–8).";
        alertBox.classList.remove("d-none");
        return;
      }
      if (!branch) {
        alertBox.textContent = "Please select your branch.";
        alertBox.classList.remove("d-none");
        return;
      }
      if (password !== confirm) {
        alertBox.textContent = "Passwords do not match.";
        alertBox.classList.remove("d-none");
        return;
      }

      const payload = {
        name: document.getElementById("regName").value.trim(),
        usn: document.getElementById("regUsn").value.trim().toUpperCase(),
        semester,
        branch,
        email: document.getElementById("regEmail").value.trim(),
        password,
      };

      submitBtn.disabled = true;
      submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Submitting...';
      try {
        const res = await api("/api/auth/register", {
          method: "POST",
          body: payload,
        });
        showToast(res.message || "Registered!", "success");
        window.location.href = res.redirect_url || "/student";
      } catch (err) {
        alertBox.textContent = err.message;
        alertBox.classList.remove("d-none");
      } finally {
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<i class="bi bi-person-check me-1"></i>Submit Registration';
      }
    });
  }

  // Teacher application form (always pending until Admin approval)
  const teacherRegisterForm = document.getElementById("teacherRegisterForm");
  if (teacherRegisterForm) {
    const alertBox = document.getElementById("teacherRegisterAlert");
    const submitBtn = document.getElementById("teacherRegisterSubmit");

    teacherRegisterForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      alertBox.classList.add("d-none");
      const branch = document.getElementById("trBranch").value;
      const password = document.getElementById("trPassword").value;
      const confirm = document.getElementById("trConfirm").value;
      if (!branch) {
        alertBox.textContent = "Please select your assigned branch.";
        alertBox.classList.remove("d-none");
        return;
      }
      if (password !== confirm) {
        alertBox.textContent = "Passwords do not match.";
        alertBox.classList.remove("d-none");
        return;
      }
      const payload = {
        name: document.getElementById("trName").value.trim(),
        branch,
        email: document.getElementById("trEmail").value.trim(),
        password,
      };
      submitBtn.disabled = true;
      submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Submitting...';
      try {
        const res = await api("/api/auth/register-teacher", { method: "POST", body: payload });
        showToast(res.message || "Teacher application submitted!", "success");
        window.location.href = res.redirect_url || "/account-status";
      } catch (err) {
        alertBox.textContent = err.message;
        alertBox.classList.remove("d-none");
      } finally {
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<i class="bi bi-send me-1"></i>Submit Teacher Application';
      }
    });
  }
})();
