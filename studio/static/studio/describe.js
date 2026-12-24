(function () {
  "use strict";

  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var apiFetch = function (method, url, body) { return window.Studio.apiFetch(method, url, body); };
  var current = null;
  var selectedFiles = [];
  var attachmentsDirty = false;
  var readingAttachments = false;
  var voiceRecording = false;
  var discardRecording = false;
  var mediaRecorder = null;
  var mediaStream = null;
  var recordingChunks = [];
  var checkpoints = [];

  var CHARACTER_SECTIONS = ["hair", "eyes", "skin", "body", "face", "makeup", "clothing", "accessories", "pose", "expression", "activity", "other"];
  var SCENE_SECTIONS = ["environment", "lighting", "camera", "style", "other"];

  function byId(id) { return document.getElementById(id); }

  function format(template, values) {
    var result = String(template || "");
    Object.keys(values || {}).forEach(function (key) {
      result = result.split("{" + key + "}").join(String(values[key]));
    });
    return result;
  }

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

  function setAttachmentsMessage(html, type) {
    var target = byId("describe-attachments-message");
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

  function renderTarget(data) {
    var target = byId("describe-target");
    if (!target) return;
    var compiled = data.compiled || {};
    var parts = [];
    if (compiled.profile_label) parts.push(String(compiled.profile_label));
    if (compiled.interface_label) parts.push(String(compiled.interface_label));
    var checkpoint = data.project && data.project.recipe ? data.project.recipe.checkpoint : "";
    if (checkpoint) parts.push(T("describe.checkpoint_short", "Checkpoint") + ": " + checkpoint);
    target.textContent = parts.length ? T("describe.target", "Compiled for") + ": " + parts.join(" · ") : "";
  }

  function renderResult(data) {
    current = data;
    window.Studio.savePageState("result", data);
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
    renderTarget(data);
    renderWarnings(data);
    renderBlocked(data);
  }

  function resetResult() {
    current = null;
    byId("describe-empty").classList.remove("d-none");
    byId("describe-result").classList.add("d-none");
    byId("describe-warnings").innerHTML = "";
    byId("describe-blocked").innerHTML = "";
    if (byId("describe-target")) byId("describe-target").textContent = "";
    byId("describe-create-project").disabled = false;
    setCreateMessage("", "info");
    byId("describe-engine-badge").textContent = "";
    byId("describe-mode-badge").textContent = "";
    byId("describe-mode-badge").className = "badge text-bg-secondary";
    byId("describe-token-badge").textContent = "";
  }

  function renderAttachmentFiles(files) {
    var target = byId("describe-attachments-files");
    if (!target) return;
    if (!files || !files.length) { target.innerHTML = ""; return; }
    target.innerHTML = files.map(function (item) {
      var warnings = (item.warnings || []).map(function (warning) {
        return "<li>" + ESC(warning) + "</li>";
      }).join("");
      var method = item.method ? " · " + ESC(item.method) : "";
      var truncated = item.truncated ? " · " + ESC(T("describe.attachments_truncated", "truncated")) : "";
      return (
        '<div class="border rounded p-2 mb-2">' +
        '<div class="fw-semibold">' + ESC(item.name || "") + "</div>" +
        '<div class="text-body-secondary">' + ESC(item.kind || "file") + method + " · " + Number(item.chars || 0) + " chars" + truncated + "</div>" +
        (warnings ? '<ul class="text-warning mb-0 ps-3">' + warnings + "</ul>" : "") +
        "</div>"
      );
    }).join("");
  }

  function setAttachmentText(text) {
    var target = byId("describe-attachments-text");
    if (target) target.value = text || "";
  }

  async function readSelectedFiles(files) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) {
      setAttachmentsMessage(ESC(T("describe.attachments_none", "Select at least one file.")), "warning");
      return false;
    }
    if (readingAttachments) return false;
    readingAttachments = true;
    var button = byId("describe-read-attachments");
    if (button) button.disabled = true;
    setAttachmentsMessage(ESC(T("describe.attachments_reading", "Reading attachments… audio/video can take a while.")), "info");
    try {
      var form = new FormData();
      list.forEach(function (file) { form.append("files", file, file.name || "adjunto"); });
      var data = await apiFetch("POST", window.STUDIO.urls.describeAttachments, form);
      renderAttachmentFiles(data.files || []);
      setAttachmentText(data.text || "");
      var message = format(T("describe.attachments_done", "Attachments read: {count} file(s), {chars} characters extracted."), {
        count: (data.files || []).length,
        chars: data.chars || 0
      });
      var hasText = Boolean(String(data.text || "").trim());
      setAttachmentsMessage(ESC(message), hasText ? "success" : "warning");
      attachmentsDirty = false;
      window.Studio.savePageState("attachments", { files: data.files || [], text: data.text || "" });
      return true;
    } catch (error) {
      setAttachmentsMessage(ESC((error && error.message) || String(error)), "danger");
      return false;
    } finally {
      readingAttachments = false;
      if (button) button.disabled = false;
    }
  }

  function loadCheckpointIndex() {
    var node = byId("describe-checkpoint-data");
    if (!node) return [];
    try {
      var data = JSON.parse(node.textContent || "[]");
      return Array.isArray(data) ? data : [];
    } catch (error) {
      return [];
    }
  }

  function checkpointMatch(value) {
    var needle = String(value || "").trim().toLowerCase();
    if (!needle) return null;
    return checkpoints.filter(function (item) {
      var names = [item.name, item.filename];
      if (item.filename) names.push(String(item.filename).replace(/\.[^.]+$/, ""));
      return names.some(function (name) {
        return String(name || "").trim().toLowerCase() === needle;
      });
    })[0] || null;
  }

  function syncProfileFromCheckpoint() {
    var field = byId("describe-checkpoint");
    var status = byId("describe-checkpoint-status");
    if (!field || !status) return;
    var match = checkpointMatch(field.value);
    if (!match || !match.recommended_profile) {
      status.textContent = "";
      return;
    }
    var profile = byId("describe-profile");
    var exists = profile && Array.prototype.some.call(profile.options, function (option) {
      return option.value === match.recommended_profile;
    });
    if (!exists) {
      status.textContent = "";
      return;
    }
    profile.value = match.recommended_profile;
    status.textContent = format(
      T("describe.checkpoint_applied", "Profile set to the checkpoint recommendation: {profile}."),
      { profile: match.recommended_profile }
    );
  }

  function setVoiceUi(active) {
    var label = byId("describe-record-voice-label");
    var button = byId("describe-record-voice");
    if (label) label.textContent = active ? T("describe.voice_stop", "Stop recording") : T("describe.voice_record", "Record voice");
    if (button) button.classList.toggle("btn-danger", active);
  }

  async function toggleVoiceRecording() {
    if (voiceRecording) {
      if (mediaRecorder) mediaRecorder.stop();
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      setAttachmentsMessage(ESC(T("describe.voice_unsupported", "This browser cannot record voice (requires microphone + MediaRecorder + HTTPS/localhost).")), "warning");
      return;
    }
    var button = byId("describe-record-voice");
    if (button) button.disabled = true;
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordingChunks = [];
      discardRecording = false;
      mediaRecorder = new MediaRecorder(mediaStream);
      mediaRecorder.ondataavailable = function (event) {
        if (event.data && event.data.size) recordingChunks.push(event.data);
      };
      mediaRecorder.onstop = async function () {
        var chunks = recordingChunks;
        var mime = (mediaRecorder && mediaRecorder.mimeType) || (chunks[0] && chunks[0].type) || "audio/webm";
        var stream = mediaStream;
        mediaStream = null;
        mediaRecorder = null;
        voiceRecording = false;
        if (stream) stream.getTracks().forEach(function (track) { track.stop(); });
        setVoiceUi(false);
        if (button) button.disabled = false;
        if (discardRecording) {
          discardRecording = false;
          return;
        }
        var extension = ".webm";
        if (mime.indexOf("mp4") !== -1) extension = mime.indexOf("audio/") === 0 ? ".m4a" : ".mp4";
        else if (mime.indexOf("ogg") !== -1) extension = ".ogg";
        else if (mime.indexOf("webm") !== -1) extension = mime.indexOf("audio/") === 0 ? ".weba" : ".webm";
        var blob = new Blob(chunks, { type: mime });
        var file = new File([blob], "voz-" + Date.now() + extension, { type: mime });
        selectedFiles = selectedFiles.concat([file]);
        attachmentsDirty = true;
        await readSelectedFiles(selectedFiles);
      };
      mediaRecorder.start();
      voiceRecording = true;
      setVoiceUi(true);
      setAttachmentsMessage(ESC(T("describe.voice_recording", "Recording voice… press Stop to transcribe.")), "info");
    } catch (error) {
      if (mediaStream) mediaStream.getTracks().forEach(function (track) { track.stop(); });
      mediaStream = null;
      mediaRecorder = null;
      voiceRecording = false;
      setVoiceUi(false);
      setAttachmentsMessage(ESC(format(T("describe.voice_permission", "Could not access the microphone: {error}"), { error: (error && error.message) || String(error) })), "danger");
    } finally {
      if (button) button.disabled = false;
    }
  }

  function clearAttachments() {
    if (voiceRecording && mediaRecorder) {
      discardRecording = true;
      mediaRecorder.stop();
    }
    selectedFiles = [];
    attachmentsDirty = false;
    var input = byId("describe-files");
    if (input) input.value = "";
    setAttachmentText("");
    renderAttachmentFiles([]);
    setAttachmentsMessage("", "info");
    window.Studio.clearPageState("attachments");
    window.Studio.saveFormState();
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
      if (attachmentsDirty && selectedFiles.length) {
        var readOk = await readSelectedFiles(selectedFiles);
        if (!readOk) throw new Error(T("describe.attachments_failed", "Could not read the attachments."));
      }
      var data = await apiFetch("POST", window.STUDIO.urls.describe, {
        description: text,
        profile: byId("describe-profile").value,
        interface: byId("describe-interface").value,
        content_mode: mode,
        title: byId("describe-title").value.trim(),
        checkpoint: byId("describe-checkpoint").value.trim(),
        attachment_text: byId("describe-attachments-text").value.trim(),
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
    window.Studio.clearPageState();
    window.Studio.saveFormState();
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
        core_attributes: project.core_attributes || [],
        recipe: project.recipe || {}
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
    checkpoints = loadCheckpointIndex();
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
    if (byId("describe-files")) {
      byId("describe-files").addEventListener("change", function () {
        selectedFiles = Array.prototype.slice.call(this.files || []);
        attachmentsDirty = selectedFiles.length > 0;
        if (selectedFiles.length) {
          setAttachmentsMessage(ESC(format(T("describe.attachments_selected", "Files selected: {count}. Press Read attachments or Generate prompt."), { count: selectedFiles.length })), "info");
        } else {
          setAttachmentsMessage("", "info");
        }
      });
    }
    if (byId("describe-read-attachments")) {
      byId("describe-read-attachments").addEventListener("click", function () {
        readSelectedFiles(selectedFiles);
      });
    }
    if (byId("describe-record-voice")) byId("describe-record-voice").addEventListener("click", toggleVoiceRecording);
    if (byId("describe-clear-attachments")) byId("describe-clear-attachments").addEventListener("click", clearAttachments);
    if (byId("describe-checkpoint")) {
      byId("describe-checkpoint").addEventListener("change", syncProfileFromCheckpoint);
      byId("describe-checkpoint").addEventListener("blur", syncProfileFromCheckpoint);
    }
    if (byId("describe-profile")) {
      byId("describe-profile").addEventListener("change", function () {
        var status = byId("describe-checkpoint-status");
        if (status) status.textContent = "";
      });
    }
    syncAdultCheckbox();
    syncProfileFromCheckpoint();
    var savedResult = window.Studio.loadPageState("result");
    if (savedResult) renderResult(savedResult);
    var savedAttachments = window.Studio.loadPageState("attachments");
    if (savedAttachments) {
      renderAttachmentFiles(savedAttachments.files || []);
      if (savedAttachments.text) setAttachmentText(savedAttachments.text);
    }
    if (savedResult || savedAttachments) window.Studio.restoreFormState();
  });
})();
