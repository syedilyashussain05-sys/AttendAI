/* Shared utilities for AttendAI frontend */
window.AttendAI = (() => {
  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, variant = "primary") {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const id = `toast-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
    const iconMap = {
      success: "bi-check-circle-fill",
      danger: "bi-exclamation-triangle-fill",
      warning: "bi-exclamation-circle-fill",
      primary: "bi-info-circle-fill",
      info: "bi-info-circle-fill",
    };
    const icon = iconMap[variant] || iconMap.primary;
    const el = document.createElement("div");
    el.id = id;
    el.className = `toast align-items-center text-bg-${variant} border-0 shadow`;
    el.setAttribute("role", "alert");
    el.innerHTML = `
      <div class="d-flex">
        <div class="toast-body d-flex align-items-center gap-2 small">
          <i class="bi ${icon}"></i>
          <span>${escapeHtml(message)}</span>
        </div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
      </div>`;
    container.appendChild(el);
    const toast = new bootstrap.Toast(el, { delay: 4200 });
    toast.show();
    el.addEventListener("hidden.bs.toast", () => el.remove());
  }

  async function api(url, options = {}) {
    const opts = {
      credentials: "same-origin",
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
      ...options,
    };
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, opts);
    let data = null;
    const contentType = resp.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      data = await resp.json();
    } else {
      const txt = await resp.text();
      data = { detail: txt };
    }
    if (!resp.ok) {
      if (resp.status === 401 && !window.location.pathname.includes("/login")) {
        window.location.href = "/login";
      }
      const errMsg =
        (data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) ||
        `Request failed (${resp.status})`;
      const err = new Error(errMsg);
      err.status = resp.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function formatDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString([], {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatRemaining(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    const hrs = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const secs = s % 60;
    if (hrs > 0) return `${hrs}h ${String(mins).padStart(2, "0")}m ${String(secs).padStart(2, "0")}s`;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function getDevicePosition() {
    return new Promise((resolve, reject) => {
      if (!navigator.geolocation) {
        reject(new Error("Geolocation is not supported by this browser."));
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          resolve({
            latitude: Number(pos.coords.latitude.toFixed(7)),
            longitude: Number(pos.coords.longitude.toFixed(7)),
            accuracy_meters: Number((pos.coords.accuracy || 0).toFixed(1)),
          });
        },
        (err) => {
          let msg = "Unable to retrieve GPS location.";
          if (err.code === 1) {
            msg = "Location permission denied. Please allow location access in your browser settings.";
          } else if (err.code === 2) {
            msg = "GPS signal unavailable. Move near a window or enable device location services.";
          } else if (err.code === 3) {
            msg = "GPS request timed out. Please try again.";
          }
          reject(new Error(msg));
        },
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
      );
    });
  }

  async function startCamera(videoEl) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(
        "Camera API unavailable. Ensure you are on HTTPS or localhost and using a modern browser."
      );
    }
    const stream = await navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: "user",
        width: { ideal: 640 },
        height: { ideal: 480 },
      },
      audio: false,
    });
    videoEl.srcObject = stream;
    await videoEl.play();
    return stream;
  }

  function stopCamera(stream, videoEl) {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
    }
    if (videoEl) {
      videoEl.srcObject = null;
    }
  }

  function captureFrameDataUrl(videoEl, canvasEl, quality = 0.82) {
    const vw = videoEl.videoWidth || 640;
    const vh = videoEl.videoHeight || 480;
    const maxW = 640;
    const scale = vw > maxW ? maxW / vw : 1;
    canvasEl.width = Math.round(vw * scale);
    canvasEl.height = Math.round(vh * scale);
    const ctx = canvasEl.getContext("2d");
    ctx.drawImage(videoEl, 0, 0, canvasEl.width, canvasEl.height);
    return canvasEl.toDataURL("image/jpeg", quality);
  }

  const BRANCH_LABELS = {
    AIML: "Artificial Intelligence & Machine Learning (AIML)",
    CSE: "Computer Science & Engineering (CSE)",
    ISE: "Information Science & Engineering (ISE)",
    ECE: "Electronics & Communication Engineering (ECE)",
    ME: "Mechanical Engineering (ME)",
    CE: "Civil Engineering (CE)",
    IoT: "Internet of Things (IoT)",
  };

  function branchLabel(code) {
    return BRANCH_LABELS[code] || code || "Unassigned";
  }

  function resetPasswordToggles(root = document) {
    root.querySelectorAll("[data-toggle-password]").forEach((btn) => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = targetId ? document.getElementById(targetId) : null;
      if (input) input.type = "password";
      btn.setAttribute("aria-pressed", "false");
      btn.setAttribute("aria-label", "Show password");
      btn.setAttribute("title", "Show password");
      btn.innerHTML = '<i class="bi bi-eye"></i>';
    });
  }

  function bindPasswordToggles() {
    document.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-toggle-password]");
      if (!btn) return;
      const targetId = btn.getAttribute("data-toggle-password");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      const willShow = input.type === "password";
      input.type = willShow ? "text" : "password";
      btn.setAttribute("aria-pressed", willShow ? "true" : "false");
      btn.setAttribute("aria-label", willShow ? "Hide password" : "Show password");
      btn.setAttribute("title", willShow ? "Hide password" : "Show password");
      btn.innerHTML = willShow ? '<i class="bi bi-eye-slash"></i>' : '<i class="bi bi-eye"></i>';
    });
  }

  function bindLogoutButton() {
    const btn = document.getElementById("logoutBtn");
    if (!btn) return;
    btn.addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch (_e) {
        // Proceed to login even if cookie already cleared
      }
      window.location.href = "/login";
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindLogoutButton();
    bindPasswordToggles();
  });

  return {
    escapeHtml,
    showToast,
    api,
    formatDateTime,
    formatRemaining,
    getDevicePosition,
    startCamera,
    stopCamera,
    captureFrameDataUrl,
    branchLabel,
    resetPasswordToggles,
  };
})();
