(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var current = null;

  function byId(id) { return document.getElementById(id); }

  function message(html, type) {
    var target = byId("import-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function diagnostics(items) {
    if (!items || !items.length) return "";
    return '<ul class="diagnostic-list mb-3">' + items.map(function (item) {
      return '<li class="diag-' + ESC(item.severity || "info") + '"><strong>' + ESC(item.severity || "info") + '</strong> · ' + ESC(item.message || item.code || "") + "</li>";
    }).join("") + "</ul>";
  }

  function renderResult(data) {
    current = data;
    window.Studio.savePageState("result", data);
    byId("import-empty").classList.add("d-none");
    byId("import-result").classList.remove("d-none");
    var sourceSelect = byId("import-source-ui");
    if (sourceSelect && data.source_ui && sourceSelect.querySelector('option[value="' + data.source_ui.replace(/"/g, '\\"') + '"]')) {
      sourceSelect.value = data.source_ui;
    }
    byId("import-clean-positive").value = data.clean_positive || data.positive || "";
    byId("import-clean-negative").value = data.clean_negative || data.negative || "";
    byId("import-diagnostics").innerHTML = diagnostics(data.diagnostics);
    byId("import-token-badge").textContent = (data.token_estimate || 0) + " " + T("import.token_estimate", "tokens (approx.)");
    byId("import-segment-badge").textContent = (data.segments || 0) + " " + T("import.segments", "segments");
    var dup = data.duplicates || [];
    byId("import-duplicates").innerHTML = dup.length ? '<div class="alert alert-warning py-2"><strong>' + ESC(T("import.duplicates", "Duplicates removed")) + ":</strong> " + ESC(dup.join(", ")) + "</div>" : "";
    byId("import-settings").textContent = Object.keys(data.settings || {}).length ? JSON.stringify(data.settings, null, 2) : "—";
    byId("import-metadata").textContent = data.metadata ? JSON.stringify(data.metadata, null, 2) : "—";
    window.Studio.bindPromptTools(document);
    loadProjects();
  }

  async function analyze() {
    var text = byId("import-text").value;
    var negative = byId("import-negative").value;
    if (!text.trim()) {
      message(ESC(T("convert.empty_error", "Enter a positive or negative prompt.")), "warning");
      return;
    }
    message("");
    var button = byId("analyze-import");
    button.disabled = true;
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.importParse, {
        text: text,
        negative: negative,
        source_ui: byId("import-source-ui").value,
        text_is_infotext: byId("import-is-infotext").checked
      });
      renderResult(data);
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      button.disabled = false;
    }
  }

  async function readPng() {
    var input = byId("import-png-file");
    if (!input.files || !input.files.length) {
      message(ESC(T("import.png_hint", "Upload an A1111/Forge PNG.")), "warning");
      return;
    }
    var form = new FormData();
    form.append("file", input.files[0]);
    var button = byId("read-png");
    button.disabled = true;
    message("");
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.importPng, form);
      if (data.parameters || data.positive || data.clean_positive) {
        byId("import-text").value = data.positive || data.parameters || "";
        byId("import-negative").value = data.negative || "";
        renderResult(data);
        message(
          ESC(T(
            data.source_ui === "swarmui" ? "import.swarmui_detected" : "import.settings",
            data.source_ui === "swarmui" ? "SwarmUI metadata detected: positive, negative and generation parameters extracted." : "Infotext settings"
          ) + " ✓"),
          data.source_ui === "swarmui" ? "success" : "info"
        );
      } else {
        current = data;
        window.Studio.savePageState("result", data);
        byId("import-empty").classList.add("d-none");
        byId("import-result").classList.remove("d-none");
        byId("import-clean-positive").value = "";
        byId("import-clean-negative").value = "";
        byId("import-diagnostics").innerHTML = diagnostics(data.diagnostics);
        byId("import-metadata").textContent = data.metadata ? JSON.stringify(data.metadata, null, 2) : "—";
        message(ESC(T("import.no_parameters", "The PNG has no A1111/Forge parameters.")), "warning");
        loadProjects();
      }
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      button.disabled = false;
    }
  }

  async function loadProjects() {
    var selects = ["import-target-project", "recipe-import-project"].map(byId).filter(Boolean);
    if (!selects.length) return;
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.projects);
      var projects = data.projects || [];
      selects.forEach(function (select) {
        if (!projects.length) {
          select.innerHTML = '<option value="">' + ESC(T("import.no_projects", "No projects available. Create one first.")) + "</option>";
          return;
        }
        var previous = select.value;
        select.innerHTML = projects.map(function (project) {
          return '<option value="' + ESC(project.id) + '" data-content-mode="' + ESC(project.content_mode) + '">' + ESC(project.title) + " · " + ESC(project.content_mode) + "</option>";
        }).join("");
        if (previous && projects.some(function (project) { return project.id === previous; })) select.value = previous;
      });
    } catch (error) {
      selects.forEach(function (select) {
        select.innerHTML = '<option value="">' + ESC(error.message) + "</option>";
      });
    }
  }

  function recipeMessage(html, type) {
    var target = byId("recipe-import-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  async function applyRecipeImport() {
    var select = byId("recipe-import-project");
    var projectId = select ? select.value : "";
    var text = (byId("recipe-import-text").value || "").trim();
    if (!projectId) {
      recipeMessage(ESC(T("import.no_projects", "No projects available.")), "warning");
      return;
    }
    if (!text) {
      recipeMessage(ESC(T("import.recipe_required", "Paste the recipe JSON first.")), "warning");
      return;
    }
    var option = select.querySelector('option[value="' + projectId + '"]');
    if (option && option.dataset.contentMode === "nsfw" && !window.STUDIO.nsfwAck) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
    }
    var button = byId("apply-recipe-import");
    if (button) button.disabled = true;
    try {
      var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.importRecipe, {
        project_id: projectId,
        recipe: text,
        mode: byId("recipe-import-mode").value
      });
      var warnings = result.warnings || [];
      var html = ESC(T("import.recipe_applied", "Recipe applied.")) + " · " + ESC(result.kind || "");
      if (warnings.length) {
        html += '<ul class="mb-0 mt-1">' + warnings.map(function (warning) { return "<li>" + ESC(warning) + "</li>"; }).join("") + "</ul>";
      }
      recipeMessage(html, "success");
      setTimeout(function () { window.location.href = "/projects/" + encodeURIComponent(projectId) + "/"; }, 1000);
    } catch (error) {
      recipeMessage(ESC(error.message), "danger");
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function apply() {
    if (!current) return;
    var select = byId("import-target-project");
    var projectId = select.value;
    if (!projectId) {
      message(ESC(T("import.no_projects", "No projects available.")), "warning");
      return;
    }
    var option = select.querySelector('option[value="' + projectId + '"]');
    var mode = byId("import-apply-mode").value;
    var button = byId("apply-import");
    if (option && option.dataset.contentMode === "nsfw" && !window.STUDIO.nsfwAck) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
    }
    button.disabled = true;
    try {
      var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.importApply, {
        project_id: projectId,
        positive: byId("import-clean-positive").value,
        negative: byId("import-clean-negative").value,
        mode: mode
      });
      var applied = await Swal.fire({
        icon: "success",
        title: ESC(T("import.applied", "Imported prompt applied.")),
        text: result.project ? result.project.title : "",
        confirmButtonText: "OK"
      });
      window.location.href = "/projects/" + encodeURIComponent(projectId) + "/";
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      button.disabled = false;
    }
  }

  function clearAll() {
    byId("import-text").value = "";
    byId("import-negative").value = "";
    byId("import-is-infotext").checked = false;
    byId("import-png-file").value = "";
    byId("import-empty").classList.remove("d-none");
    byId("import-result").classList.add("d-none");
    message("");
    current = null;
    window.Studio.clearPageState();
    window.Studio.saveFormState();
  }

  document.addEventListener("DOMContentLoaded", function () {
    window.Studio.bindPromptTools(document);
    var analyzeButton = byId("analyze-import");
    if (analyzeButton) analyzeButton.addEventListener("click", analyze);
    var readPngButton = byId("read-png");
    if (readPngButton) readPngButton.addEventListener("click", readPng);
    var clearButton = byId("clear-import");
    if (clearButton) clearButton.addEventListener("click", clearAll);
    var applyButton = byId("apply-import");
    if (applyButton) applyButton.addEventListener("click", apply);
    var recipeButton = byId("apply-recipe-import");
    if (recipeButton) recipeButton.addEventListener("click", applyRecipeImport);
    loadProjects();
    var savedResult = window.Studio.loadPageState("result");
    if (savedResult) {
      renderResult(savedResult);
      window.Studio.restoreFormState();
    }
  });
})();
