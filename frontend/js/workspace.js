/* Page script for workspace.html */

// Shared helpers (such as showStatus) live in common.js.
import { showStatus } from "./common.js";
//API helper
import api from "./api.js";


document.addEventListener("DOMContentLoaded", () => {
  const sidebar = document.getElementById("sidebar");
  const openBtn = document.getElementById("sidebar-open-btn");
  const closeBtn = document.getElementById("sidebar-close-btn");

  if (!sidebar || !openBtn || !closeBtn) return;

  closeBtn.addEventListener("click", () => {
    sidebar.hidden = true;
    openBtn.hidden = false;
  });

  openBtn.addEventListener("click", () => {
    sidebar.hidden = false;
    openBtn.hidden = true;
  });

  // calling api for singging out
  const signoutBtn = document.getElementById("signout-btn");

  signoutBtn.addEventListener("click", async (e) => {
    e.preventDefault();
    try{
      const response = await api.post("/api/v1/auth/logout");

      showStatus("user-name", "Logging out...");
      // window.location.assign("./login.html");
    }
    catch(error){
      const status = error.response.status;
      if(401 === status){
        showStatus("user-name", "Not logged in!");
      }
      else if (status === 429) {
        alert("Too many login attempts. Please try again later.");
      }
      else{
        showStatus("user-name", "Something went wrong!");
      }

      // window.location.assign("./login.html"); 
    }
  });

  // Example: use the common showStatus(id, message, isError) helper once tools load from the API
  void showStatus;
});
