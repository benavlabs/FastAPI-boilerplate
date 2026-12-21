/* Page script for signup.html */

// Shared function from common.js — reused across multiple pages
import { showStatus } from "./common.js";

document.addEventListener("DOMContentLoaded", () => {
  const signupForm = document.getElementById("signup-form");
  if (!signupForm) return;

  signupForm.addEventListener("submit", (e) => {
    e.preventDefault();
    // TODO: Validate matching passwords and call backend signup API
    // Common helper: displays API response or validation message
    showStatus("form-status", "API handler not connected yet.");
  });
});
