(function () {
  "use strict";

  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var apiFetch = function (method, url, body) { return window.Studio.apiFetch(method, url, body); };
  var current = null;

  var CHARACTER_SECTIONS = ["hair", "eyes", "skin", "body", "face", "makeup", "clothing", "accessories", "pose", "expression", "activity", "other"];
  var SCENE_SECTIONS = ["environment", "lighting", "camera", "style", "other"];

  function byId(id) { return document.getElementById(id); }

  function setMessage(html, type) {
    var target = byId("describe-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function setCreateMessage(html, type) {
    var target = byId("describe-create-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function chips(values) {
    if (!values || !values.length) return "";
    return values.map(function (value) {
      return '<span class="badge text-bg-secondary fw-normal me-1 mb-1">' + ESC(value) + "</span>";
    }).join("");
  }

  function tagBlock(labelKey, values) {
    if (!values || !values.length) return "";
    return (
      '<div class="mb-2">' +
      '<div class="small text-body-secondary mb-1">' + ESC(T(labelKey, labelKey)) + "</div>" +
      '<div class="d-flex flex-wrap gap-1">' + chips(values) + "</div>" +
      "</div>"
    );
  }

  function fieldsHtml(fields) {
    var html = "";
    var characters = (fields && fields.characters) || [];
    if (!characters.length) {
      html += '<div class="col-12"><div class="alert alert-secondary py-2 mb-0">' + ESC(T("describe.no_characters", "No characters detected.")) + "</div></div>";
    }
    characters.forEach(function (character, index) {
      var sections = character.sections || {};
      var body = "";
      CHARACTER_SECTIONS.forEach(function (key) {
        body += tagBlock("describe.section_" + key, sections[key]);
      });
      if (!body) body = '<div class="text-body-secondary small">' + ESC(T("describe.no_tags", "No tags.")) + "</div>";
      var gender = character.gender || "other";
      var age = character.age_class || "unknown";
      var nudity = character.nudity || "none";
      var sexual = character.sexual_activity || "none";
      html += (
        '<div class="col-12">' +
        '<div class="border rounded p-2 h-100">' +
        '<div class="d-flex flex-wrap align-items-center gap-2 mb-2">' +
        '<strong>' + ESC(T("describe.character", "Character")) + " " + (index + 1) + (character.name ? " · " + ESC(character.name) : "") + "</strong>" +
        '<span class="badge text-bg-secondary fw-normal">' + ESC(T("describe.gender_" + gender, gender)) + "</span>" +
        '<span class="badge text-bg-secondary fw-normal">' + ESC(T("describe.age_" + age, age)) + "</span>" +
        '<span class="badge text-bg-secondary fw-normal">' + ESC(T("describe.nudity", "Nudity")) + ": " + ESC(T("describe.nudity_" + nudity, nudity)) + "</span>" +
        '<span class="badge text-bg-secondary fw-normal">' + ESC(T("describe.sexual_activity", "Sexual activity")) + ": " + ESC(T("describe.activity_" + sexual, sexual)) + "</span>" +
        "</div>" +
        body +
        "</div></div>"
      );
    });
    var scene = (fields && fields.scene) || {};
    var sceneSections = scene.sections || {};
    var sceneBody = "";
    SCENE_SECTIONS.forEach(function (key) {
      sceneBody += tagBlock("describe.section_" + key, sceneSections[key]);
    });
    if (!sceneBody) sceneBody = '<div class="text-body-secondary small">' + ESC(T("describe.no_tags", "No tags.")) + "</div>";
    html += (
      '<div class="col-12">' +
      '<div class="border rounded p-2 h-100">' +
      '<div class="fw-semibold mb-2">' + ESC(T("describe.scene", "Scene")) + "</div>" +
      sceneBody +
      "</div></div>"
    );
    var negative = (fields && fields.negative) || [];
    html += (
      '<div class="col-12">' +
      '<div class="border rounded p-2 h-100">' +
      '<div class="fw-semibold mb-2">' + ESC(T("describe.negative", "Negative constraints")) + "</div>" +
      (negative.length ? '<div class="d-flex flex-wrap gap-1">' + chips(negative) + "</div>" : '<div class="text-body-secondary small">' + ESC(T("describe.negative_empty", "No negative constraints extracted.")) + "</div>") +
      "</div></div>"
    );
    return html;
  }

  function diagnosticsHtml(items) {
    if (!items || !items.length) return "";
    return '<ul class="mb-0 small ps-3">' + items.map(function (item) {
      return "<li>" + ESC(item.message || item.code || "") + "</li>";
    }).join("") + "</ul>";
  }

  function renderWarnings(data) {
    var warnings = (data.warnings || []).slice();
    (data.compiled.diagnostics || []).forEach(function (item) {
      if (item.severity !== "info") warnings.push(item.message || item.code || "");
    });
    var target = byId("describe-warnings");
    if (!warnings.length) { target.innerHTML = ""; return; }
    target.innerHTML = '<div class="alert alert-warning py-2"><strong>' + ESC(T("describe.warnings", "Warnings")) + '</strong>' + diagnosticsHtml(warnings.map(function (warning) { return { message: warning }; })) + "</div>";
  }

  function renderBlocked(data) {
    var target = byId("describe-blocked");
    if (!data.compiled || !data.compiled.blocked) {
      target.innerHTML = "";
      byId("describe-create-project").disabled = false;
      return;
    }
    var errors = (data.compiled.diagnostics || []).filter(function (item) { return item.severity === "error"; });
    target.innerHTML = '<div class="alert alert-danger py-2"><strong><i class="bi bi-shield-exclamation me-1"></i>' + ESC(T("describe.blocked", "Blocked by safety validation")) + "</strong>" + diagnosticsHtml(errors) + "</div>";
    byId("describe-create-project").disabled = true;
  }

  function renderResult(data) {
    current = data;
    byId("describe-empty").classList.add("d-none");
    byId("describe-result").classList.remove("d-none");
    setCreateMessage("", "info");

    var engineLabel = data.engine === "llm" ? T("describe.engine_llm", "LLM") : T("describe.engine_local", "Local analyzer");
    byId("describe-engine-badge").textContent = engineLabel;
    var modeBadge = byId("describe-mode-badge");
    modeBadge.textContent = String(data.content_mode || "").toUpperCase();
    modeBadge.className = "badge " + (data.content_mode === "nsfw" ? "text-bg-danger" : "text-bg-success");
    var tokens = data.compiled && data.compiled.tokens ? data.compiled.tokens.estimated : 0;
    byId("describe-token-badge").textContent = T("describe.tokens", "Estimated tokens") + ": " + tokens;

    byId("describe-summary").textContent = data.summary || "—";
    byId("describe-fields").innerHTML = fieldsHtml(data.fields || {});
    var notes = (data.fields && data.fields.notes) || [];
    byId("describe-notes").innerHTML = notes.length
      ? '<ul class="mb-0">' + notes.map(function (note) { return "<li>" + ESC(note) + "</li>"; }).join("") + "</ul>"
      : '<span class="text-body-secondary">' + ESC(T("describe.notes_empty", "No notes.")) + "</span>";
    byId("describe-notes-wrap").classList.toggle("d-none", !notes.length);
    var compiled = data.compiled || {};
    byId("describe-positive").value = compiled.positive || "";
    byId("describe-negative").value = compiled.negative || "";
    renderWarnings(data);
    renderBlocked(data);
  }

  function resetResult() {
    current = null;
    byId("describe-empty").classList.remove("d-none");
    byId("describe-result").classList.add("d-none");
    byId("describe-warnings").innerHTML = "";
    byId("describe-blocked").innerHTML = "";
    byId("describe-create-project").disabled = false;
    setCreateMessage("", "info");
    byId("describe-engine-badge").textContent = "";
    byId("describe-mode-badge").textContent = "";
    byId("describe-mode-badge").className = "badge text-bg-secondary";
    byId("describe-token-badge").textContent = "";
  }

  async function generate() {
    var text = byId("describe-text").value.trim();
    if (!text) {
      setMessage(ESC(T("describe.empty_description", "Write a description first.")), "warning");
      byId("describe-text").focus();
      return;
    }
    var mode = byId("describe-content-mode").value;
    var adult = byId("describe-adult-confirm");
    if (mode === "nsfw" && !adult.checked) {
      setMessage(ESC(T("describe.adult_confirm", "I confirm that all characters are adults (required for NSFW)")), "warning");
      adult.focus();
      return;
    }
    var button = byId("describe-generate");
    button.disabled = true;
    var app = byId("describe-app");
    var useLlmNow = byId("describe-use-llm").checked && app && app.dataset.llmConfigured === "true";
    setMessage(
      ESC(useLlmNow ? T("describe.generating", "Generating prompt… a local LLM on CPU may take several minutes.") : T("common.loading", "Loading…")),
      "info"
    );
    try {
      if (mode === "nsfw" || adult.checked) {
        await window.Studio.ensureNsfwGate();
      }
      var data = await apiFetch("POST", window.STUDIO.urls.describe, {
        description: text,
        profile: byId("describe-profile").value,
        interface: byId("describe-interface").value,
        content_mode: mode,
        title: byId("describe-title").value.trim(),
        use_llm: byId("describe-use-llm").checked,
        adult_confirmed: adult.checked
      });
      setMessage("", "info");
      renderResult(data);
      if (window.innerWidth < 1200) {
        var result = byId("describe-result");
        if (result && result.scrollIntoView) result.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } catch (error) {
      setMessage(ESC((error && error.message) || String(error)), "danger");
      resetResult();
    } finally {
      button.disabled = false;
    }
  }

  function clearAll() {
    byId("describe-text").value = "";
    byId("describe-title").value = "";
    setMessage("", "info");
    resetResult();
    byId("describe-text").focus();
  }

  async function createProject() {
    if (!current || !current.project) return;
    var button = byId("describe-create-project");
    if (current.compiled && current.compiled.blocked) {
      setCreateMessage(ESC(T("describe.blocked", "Blocked by safety validation")), "danger");
      return;
    }
    var project = current.project;
    var title = byId("describe-title").value.trim() || project.title || "Proyecto desde descripción";
    button.disabled = true;
    setCreateMessage(ESC(T("describe.creating", "Creating project…")), "info");
    var createdId = "";
    try {
      if (project.content_mode === "nsfw") {
        await window.Studio.ensureNsfwGate();
      }
      var created = await apiFetch("POST", window.STUDIO.urls.projectCreate, {
        title: title,
        profile: project.profile,
        interface: project.interface
      });
      createdId = created.project.id;
      await apiFetch("PUT", window.STUDIO.urls.projects + encodeURIComponent(createdId) + "/", {
        title: title,
        profile: project.profile,
        interface: project.interface,
        content_mode: project.content_mode,
        content_rating: project.content_rating,
        scene: project.scene,
        characters: project.characters,
        raw_positive: project.raw_positive,
        raw_negative: project.raw_negative,
        negative: project.negative,
        artists: project.artists || [],
        core_attributes: project.core_attributes || []
      });
      setCreateMessage(ESC(T("describe.created", "Project created. Opening…")), "success");
      window.location.href = "/projects/" + encodeURIComponent(createdId) + "/";
    } catch (error) {
      if (createdId) {
        try { await apiFetch("DELETE", window.STUDIO.urls.projects + encodeURIComponent(createdId) + "/"); } catch (cleanupError) { /* best effort */ }
      }
      setCreateMessage(ESC((error && error.message) || String(error)), "danger");
      button.disabled = false;
    } finally {
      if (createdId) button.disabled = false;
    }
  }

  function syncAdultCheckbox() {
    var mode = byId("describe-content-mode").value;
    var adult = byId("describe-adult-confirm");
    if (mode === "sfw") {
      adult.checked = false;
      adult.disabled = true;
    } else {
      adult.disabled = false;
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var generateButton = byId("describe-generate");
    if (!generateButton) return;
    generateButton.addEventListener("click", generate);
    byId("describe-clear").addEventListener("click", clearAll);
    byId("describe-create-project").addEventListener("click", createProject);
    byId("describe-content-mode").addEventListener("change", syncAdultCheckbox);
    byId("describe-text").addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        generate();
      }
    });
    syncAdultCheckbox();
  });
})();
