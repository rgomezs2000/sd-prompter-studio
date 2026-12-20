(function () {
  "use strict";
  document.addEventListener("DOMContentLoaded", function () {
    var table = document.getElementById("projects-table");
    if (table) {
      window.Studio.initDataTable(table, { order: [[4, "desc"]] });
    }

    document.querySelectorAll("[data-delete-project]").forEach(function (button) {
      button.addEventListener("click", async function () {
        var id = button.dataset.deleteProject;
        var title = button.dataset.projectTitle || id;
        var result = await Swal.fire({
          icon: "warning",
          title: window.Studio.t("dashboard.delete_title", "Delete project?"),
          html: window.Studio.escapeHtml(title) + "<br><br>" + window.Studio.escapeHtml(window.Studio.t("dashboard.delete_text", "")),
          showCancelButton: true,
          confirmButtonText: window.Studio.t("common.delete", "Delete"),
          cancelButtonText: window.Studio.t("common.cancel", "Cancel"),
          confirmButtonColor: "#dc3545"
        });
        if (!result.isConfirmed) return;
        try {
          await window.Studio.apiFetch("DELETE", "/api/projects/" + encodeURIComponent(id) + "/");
          window.location.reload();
        } catch (error) {
          window.Studio.showError(error.message);
        }
      });
    });

    var form = document.getElementById("new-project-form");
    if (form) {
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        var title = document.getElementById("new-project-title").value.trim();
        var profile = document.getElementById("new-project-profile").value;
        if (!title) {
          window.Studio.showError(window.Studio.t("dashboard.new_title", "Project title"));
          return;
        }
        try {
          var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.projectCreate, { title: title, profile: profile });
          window.location.href = "/projects/" + encodeURIComponent(result.project.id) + "/";
        } catch (error) {
          window.Studio.showError(error.message);
        }
      });
    }
  });
})();
