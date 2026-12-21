/*
 * MIST BLITZ — Common (Shared) JavaScript Utilities
 * Import functions from this file in page-specific scripts instead of duplicating them.
 */

/**
 * Display a status or error message inside a notice element.
 */
export function showStatus(elementId, message, isError = false) {
  const el = document.getElementById(elementId);
  if (!el) return;
  el.textContent = message;
  el.classList.toggle("error", isError);
  el.hidden = false;
}

/**
 * Attach show/hide password behavior to any button with [data-toggle-password="<input-id>"].
 */
export function bindPasswordToggles() {
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.togglePassword);
      if (!input) return;

      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.setAttribute("aria-pressed", String(!showing));
      btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
    });
  });
}
