/* Page script for forgot-password.html */

// Shared function from common.js — reused across multiple pages
import { showStatus } from "./common.js";

document.addEventListener("DOMContentLoaded", () => {
  const recoveryForm = document.getElementById("forgot-password-form");
  if (!recoveryForm) return;

  recoveryForm.addEventListener("submit", (e) => {
    e.preventDefault();
    // TODO: Send username to backend password recovery API to email a reset link
    // Common helper: displays API response or validation message
    showStatus("form-status", "API handler not connected yet.");
  });
});
