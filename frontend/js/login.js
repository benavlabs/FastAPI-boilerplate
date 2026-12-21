/* Page script for login.html */

import api from "./api.js";

// Shared functions from common.js — reused across multiple pages
import { bindPasswordToggles, showStatus } from "./common.js";

document.addEventListener("DOMContentLoaded", () => {
  // Common helper: toggles password visibility on [data-toggle-password] buttons
  bindPasswordToggles();

  const loginForm = document.getElementById("login-form");
  if (!loginForm) return;

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();

    const formData = new FormData(loginForm);
    const username = formData.get("username");
    const password = formData.get("password");

    try{
      const response = await api.post(
        "/api/v1/auth/login",
        new URLSearchParams({
          username:username,
          password:password,
          remember_me:true,
          grant_type: "password"
        })
      );

      showStatus("form-status", "Login successful! Redirecting...");
      window.location.assign("./workspace.html");
    }
    catch (error) {

        if (error.response) {
            const status = error.response.status;

            if (status === 401) {
                showStatus("form-status", "Invalid username or password.");
            }
            else if (status === 429) {
                showStatus("form-status", "Too many login attempts. Please try again later.");
            }
            else if (status === 422) {
                showStatus("form-status", "Please check your submitted information.");
            }
            else {
                showStatus("form-status", "Login failed. Please try again.");
            }

        } else {
            showStatus("form-status", "Unable to connect to the server. Please try again.");
        }
    }
  });
});
