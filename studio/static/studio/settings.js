(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var loaded = null;
  var TOKEN_DEFS = [
    { key: "civitai_api_key", label: "CivitAI API key", provider: "civitai" },
    { key: "huggingface_token", label: "Hugging Face token", provider: "huggingface" },
    { key: "github_token", label: "GitHub token", provider: "github" },
    { key: "gitlab_token", label: "GitLab token", provider: "gitlab" },
    { key: "bitbucket_token", label: "Bitbucket token", provider: "bitbucket" },
    { key: "patreon_token", label: "Patreon token", provider: "patreon" },
    { key: "gumroad_token", label: "Gumroad token", provider: "gumroad" },
    { key: "google_drive_token", label: "Google Drive token", provider: "google_drive" },
    { key: "dropbox_token", label: "Dropbox token", provider: "dropbox" },
    { key: "discord_token", label: "Discord token", provider: "discord" },
    { key: "twitter_token", label: "Twitter / X token", provider: "twitter" },
    { key: "vision_api_key", label: "Vision / OpenAI-compatible API key", provider: "vision" },
    { key: "llm_api_key", label: "Description LLM API key", provider: "llm" },
    { key: "danbooru_user", label: "Danbooru login (booru tag bank)", provider: "danbooru_user" },
    { key: "danbooru_api_key", label: "Danbooru API key (booru tag bank)", provider: "danbooru_api_key" }
  ];

  function byId(id) { return document.getElementById(id); }

  function alertBox(html, type) {
    var target = byId("settings-alert");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2">' + html + "</div>" : "";
  }

  function fill(id, value) {
    var element = byId(id);
    if (!element) return;
    if (element.type === "checkbox") element.checked = Boolean(value);
    else element.value = value === undefined || value === null ? "" : value;
  }

  function localized(value) {
    if (!value) return "";
    if (typeof value === "string") return value;
    var lang = (window.STUDIO && window.STUDIO.language) || "es";
    return value[lang] || value.es || value.en || "";
  }

  function tokenGroupLabel(group) {
    var fallback = { hub: "Hub and downloads", tags: "Booru tag bank", vision: "External vision", llm: "Description LLM" }[group] || group;
    return T("settings.token_group_" + group, fallback);
  }

  var TOKEN_GROUPS = ["hub", "tags", "vision", "llm"];

  function renderTokenFields(presence) {
    var target = byId("provider-token-fields");
    if (!target) return;
    var groups = {};
    TOKEN_DEFS.forEach(function (item) {
      var group = item.group || "hub";
      (groups[group] = groups[group] || []).push(item);
    });
    var order = TOKEN_GROUPS.filter(function (group) { return groups[group]; });
    Object.keys(groups).forEach(function (group) {
      if (order.indexOf(group) === -1) order.push(group);
    });
    var html = "";
    order.forEach(function (groupId) {
      html += '<div class="col-12"><h6 class="mb-1 mt-1">' + ESC(tokenGroupLabel(groupId)) + "</h6></div>";
      (groups[groupId] || []).forEach(function (item) {
        var saved = presence && presence[item.provider];
        html += '<div class="col-12 col-md-6"><div class="d-flex flex-wrap justify-content-between align-items-center gap-2">' +
          '<label class="form-label mb-1" for="token-' + ESC(item.key) + '">' + ESC(localized(item.label)) + "</label>" +
          '<span class="badge ' + (saved ? "text-bg-success" : "text-bg-secondary") + '">' +
          ESC(saved ? T("settings.token_badge_saved", "Saved") : T("settings.token_badge_empty", "Not configured")) + "</span></div>" +
          '<div class="input-group"><input class="form-control" id="token-' + ESC(item.key) + '" data-token-key="' + ESC(item.key) + '" type="password" autocomplete="off" placeholder="' +
          (saved ? ESC(T("settings.token_saved", "saved — leave empty to keep")) : ESC(T("settings.token_empty", "not configured"))) + '">' +
          '<button class="btn btn-outline-secondary provider-token-toggle" type="button" data-token-toggle="' + ESC(item.key) +
          '" aria-label="' + ESC(T("settings.token_reveal", "Show or hide token")) + '"><i class="bi bi-eye"></i></button>' +
          (saved ? '<button class="btn btn-outline-danger" type="button" data-token-clear="' + ESC(item.provider) +
            '" aria-label="' + ESC(T("settings.token_clear", "Delete saved token")) + '" title="' + ESC(T("settings.token_clear", "Delete saved token")) +
            '"><i class="bi bi-trash"></i></button>' : "") +
          '</div><p class="small text-body-secondary mt-1 mb-0">' + ESC(localized(item.usage)) + "</p></div>";
      });
    });
    target.innerHTML = html;
    target.querySelectorAll("[data-token-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        var input = byId("token-" + button.getAttribute("data-token-toggle"));
        if (!input) return;
        input.type = input.type === "password" ? "text" : "password";
        var icon = button.querySelector("i");
        if (icon) icon.className = input.type === "password" ? "bi bi-eye" : "bi bi-eye-slash";
      });
    });
    target.querySelectorAll("[data-token-clear]").forEach(function (button) {
      button.addEventListener("click", async function () {
        var provider = button.getAttribute("data-token-clear");
        button.disabled = true;
        try {
          var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.providerSecretClear, { provider: provider });
          if (loaded) loaded.secret_presence = result.secret_presence || {};
          renderTokenFields((loaded && loaded.secret_presence) || {});
          window.Studio.toast("success", T("settings.token_cleared_one", "Token deleted."));
        } catch (error) {
          button.disabled = false;
          alertBox(ESC(error.message), "danger");
        }
      });
    });
  }

  function updateNsfwBadge(ack) {
    var badge = byId("nsfw-status-badge");
    if (!badge) return;
    badge.textContent = ack ? T("settings.risk_accepted", "Age and risk notice accepted") : T("settings.risk_pending", "Age and risk notice pending");
    badge.className = "badge " + (ack ? "text-bg-success" : "text-bg-warning");
  }

  function showGateStatus(payload) {
    if (!payload) return;
    updateNsfwBadge(payload.nsfw_ack);
    var versionNode = byId("disclaimer-version");
    if (versionNode) versionNode.textContent = payload.disclaimer_version || "—";
    if (window.STUDIO) window.STUDIO.nsfwAck = Boolean(payload.nsfw_ack);
  }

  async function loadSettings() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.settings);
      loaded = data;
      if (Array.isArray(data.token_defs) && data.token_defs.length) TOKEN_DEFS = data.token_defs;
      var prefs = data.settings || {};
      fill("settings-language", prefs.language);
      fill("settings-theme", prefs.theme);
      fill("settings-accent", /^#[0-9a-fA-F]{6}$/.test(prefs.accent || "") ? prefs.accent : "#6ea8fe");
      fill("settings-density", prefs.density);
      fill("settings-font-size", prefs.font_size);
      fill("settings-reduced-motion", prefs.reduced_motion);
      fill("settings-default-profile", prefs.default_profile);
      fill("settings-default-style", prefs.default_style_preset);
      var styling = prefs.styling || {};
      fill("settings-style-quality", styling.quality);
      fill("settings-style-detail", styling.detail);
      fill("settings-style-tone", styling.tone);
      fill("settings-download-timeout", prefs.download_timeout);
      fill("settings-download-concurrency", prefs.download_concurrency);
      fill("settings-low-memory", prefs.low_memory);
      fill("settings-device", prefs.device);
      fill("settings-auto-segment", prefs.auto_segment);
      fill("settings-token-warnings", prefs.token_warnings);
      fill("settings-nsfw-gate", prefs.nsfw_gate);
      fill("settings-show-adult", prefs.show_adult_results);
      fill("settings-blur", prefs.blur_thumbnails);
      fill("settings-warn", prefs.warn_before_open);
      fill("settings-confirm-adult", prefs.confirm_adult_download);
      fill("settings-flags", prefs.show_content_flags);
      fill("settings-vision-endpoint", prefs.vision_endpoint);
      fill("settings-vision-model", prefs.vision_model);
      fill("settings-llm-endpoint", prefs.llm_endpoint);
      fill("settings-llm-model", prefs.llm_model);
      fill("settings-whisper-model", prefs.whisper_model);
      fill("settings-swarmui-url", prefs.swarmui_url);
      fill("settings-page-render-backend", prefs.page_render_backend || "disabled");
      fill("settings-a1111-url", prefs.a1111_url);
      fill("settings-comfyui-url", prefs.comfyui_url);
      fill("settings-max-download-mb", prefs.max_download_mb);
      fill("settings-download-engine", prefs.download_engine || "auto");
      fill("settings-comfy-extensions", prefs.comfy_extensions_enabled);
      renderTokenFields(data.secret_presence || {});
      showGateStatus(data);
      loadExtremeConsent();
      window.Studio.restoreFormState();
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  function collectSettings() {
    return {
      language: byId("settings-language").value,
      theme: byId("settings-theme").value,
      accent: byId("settings-accent").value,
      density: byId("settings-density").value,
      font_size: Number(byId("settings-font-size").value),
      reduced_motion: byId("settings-reduced-motion").checked,
      default_profile: byId("settings-default-profile").value,
      default_style_preset: byId("settings-default-style").value,
      styling: {
        preset: byId("settings-default-style").value,
        quality: byId("settings-style-quality").value,
        detail: byId("settings-style-detail").value,
        tone: byId("settings-style-tone").value
      },
      download_timeout: Number(byId("settings-download-timeout").value),
      download_concurrency: Number(byId("settings-download-concurrency").value),
      low_memory: byId("settings-low-memory").value,
      device: byId("settings-device").value,
      comfy_extensions_enabled: byId("settings-comfy-extensions").checked,
      auto_segment: byId("settings-auto-segment").checked,
      token_warnings: byId("settings-token-warnings").checked,
      nsfw_gate: byId("settings-nsfw-gate").value,
      show_adult_results: byId("settings-show-adult").checked,
      blur_thumbnails: byId("settings-blur").checked,
      warn_before_open: byId("settings-warn").checked,
      confirm_adult_download: byId("settings-confirm-adult").checked,
      show_content_flags: byId("settings-flags").checked,
      vision_endpoint: byId("settings-vision-endpoint").value,
      vision_model: byId("settings-vision-model").value,
      llm_endpoint: byId("settings-llm-endpoint").value,
      llm_model: byId("settings-llm-model").value,
      whisper_model: byId("settings-whisper-model").value,
      swarmui_url: byId("settings-swarmui-url").value,
      page_render_backend: byId("settings-page-render-backend").value,
      a1111_url: byId("settings-a1111-url").value,
      comfyui_url: byId("settings-comfyui-url").value,
      max_download_mb: Number(byId("settings-max-download-mb").value || 0),
      download_engine: byId("settings-download-engine").value
    };
  }

  function collectTokens() {
    var result = {};
    document.querySelectorAll("[data-token-key]").forEach(function (input) {
      if (input.value && input.value.trim()) result[input.dataset.tokenKey] = input.value.trim();
    });
    return result;
  }

  async function putSettings(payload) {
    try {
      return await window.Studio.apiFetch("PUT", window.STUDIO.urls.settings, payload);
    } catch (error) {
      if (error.code === "nsfw_disclaimer_required") {
        await window.Studio.ensureNsfwGate();
        return await window.Studio.apiFetch("PUT", window.STUDIO.urls.settings, payload);
      }
      throw error;
    }
  }

  async function saveAll() {
    alertBox("");
    var buttons = document.querySelectorAll(".save-settings-button");
    buttons.forEach(function (button) { button.disabled = true; });
    try {
      var payload = collectSettings();
      var saved = await putSettings(payload);
      showGateStatus(saved);
      var tokens = collectTokens();
      if (Object.keys(tokens).length) {
        var tokenResult = await window.Studio.apiFetch("POST", window.STUDIO.urls.providerSecrets, tokens);
        loaded.secret_presence = tokenResult.secret_presence || {};
      }
      if (window.Swal) {
        Swal.fire({ icon: "success", title: T("settings.saved", "Settings saved"), showConfirmButton: false, timer: 700, timerProgressBar: true });
      }
      setTimeout(function () { window.location.reload(); }, 760);
    } catch (error) {
      if (error.code !== "nsfw_cancelled") alertBox(ESC(error.message), "danger");
    } finally {
      buttons.forEach(function (button) { button.disabled = false; });
    }
  }

  function showRiskNotice(payload, withCheckboxes) {
    payload = payload || {};
    var risks = (payload.risks || []).map(function (risk) { return "<li>" + ESC(risk) + "</li>"; }).join("");
    var html = "<p>" + ESC(payload.hard_rule || "") + "</p><ul class='swal-risk-list'>" + risks + "</ul><p class='small text-body-secondary'>" + ESC(payload.legal || "") + "</p>";
    return Swal.fire({
      title: ESC(payload.title || T("settings.risk_disclaimer", "Risk acknowledgement")),
      icon: "info",
      html: html,
      showConfirmButton: true,
      confirmButtonText: T("common.close", "Close"),
      width: 720
    });
  }

  async function viewRiskNotice() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.nsfwDisclaimer + "?language=" + encodeURIComponent((window.STUDIO && window.STUDIO.language) || "es"));
      showRiskNotice(data.payload || data, false);
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  async function acceptRisk() {
    try {
      await window.Studio.ensureNsfwGate();
      updateNsfwBadge(true);
      loadExtremeConsent();
    } catch (error) {
      if (error.code !== "nsfw_cancelled") alertBox(ESC(error.message), "danger");
    }
  }

  async function loadExtremeConsent() {
    var checkbox = byId("settings-extreme-consent");
    var versionNode = byId("extreme-disclaimer-version");
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.nsfwExtremeDisclaimer);
      var ack = Boolean(window.STUDIO && window.STUDIO.nsfwAck);
      if (versionNode) versionNode.textContent = (data.payload && data.payload.version) || data.version || "—";
      if (checkbox) {
        checkbox.disabled = !ack;
        checkbox.checked = Boolean(data.enabled) && ack;
      }
      if (window.STUDIO) window.STUDIO.extremeConsent = Boolean(data.enabled) && ack;
    } catch (error) {
      if (checkbox) checkbox.disabled = true;
    }
  }

  async function toggleExtremeConsent() {
    var checkbox = byId("settings-extreme-consent");
    if (!checkbox) return;
    if (checkbox.checked) {
      if (!window.STUDIO.nsfwAck) {
        try { await window.Studio.ensureNsfwGate(); }
        catch (error) { checkbox.checked = false; return; }
        updateNsfwBadge(true);
      }
      try {
        var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.nsfwExtremeDisclaimer);
        var payload = data.payload || {};
        var confirm = await Swal.fire({
          icon: "warning",
          title: payload.title || T("settings.extreme_consent", "Allow extreme content (additional disclaimer)"),
          text: payload.text || "",
          showCancelButton: true,
          confirmButtonText: payload.accept || T("common.yes", "Yes"),
          cancelButtonText: payload.cancel || T("common.cancel", "Cancel"),
          confirmButtonColor: "#dc3545"
        });
        if (!confirm.isConfirmed) { checkbox.checked = false; return; }
        var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.nsfwExtreme, { accept: true });
        if (window.STUDIO) window.STUDIO.extremeConsent = Boolean(result.extreme_consent);
        checkbox.checked = Boolean(result.extreme_consent);
        window.Studio.toast("success", payload.on || T("settings.extreme_consent", "Extreme content enabled."));
      } catch (error) {
        checkbox.checked = false;
        alertBox(ESC(error.message), "danger");
      }
    } else {
      try {
        var result2 = await window.Studio.apiFetch("POST", window.STUDIO.urls.nsfwExtreme, { accept: false });
        if (window.STUDIO) window.STUDIO.extremeConsent = Boolean(result2.extreme_consent);
        checkbox.checked = Boolean(result2.extreme_consent);
        window.Studio.toast("success", T("settings.extreme_consent_off", "Extreme content disabled."));
      } catch (error) {
        alertBox(ESC(error.message), "danger");
      }
    }
  }

  async function exportSettings() {
    try {
      var includeSecrets = Boolean(byId("backup-include-secrets") && byId("backup-include-secrets").checked);
      if (includeSecrets) {
        var consent = await Swal.fire({
          icon: "warning",
          title: T("settings.backup_secret_warning_title", "This backup will contain credentials"),
          text: T("settings.backup_secret_warning", "Anyone with this JSON file can use the included provider credentials. Store it securely."),
          showCancelButton: true,
          confirmButtonText: T("common.yes", "Yes"),
          cancelButtonText: T("common.cancel", "Cancel")
        });
        if (!consent.isConfirmed) return;
      }
      var url = window.STUDIO.urls.backup + (includeSecrets ? "?include_secrets=1" : "");
      var payload;
      try {
        payload = await window.Studio.apiFetch("GET", url, null, { suppressNsfwGate: true });
      } catch (error) {
        if (error.code !== "nsfw_gate_required") throw error;
        await window.Studio.ensureNsfwGate();
        payload = await window.Studio.apiFetch("GET", url, null, { suppressNsfwGate: true });
      }
      window.Studio.downloadText("sd-prompter-studio-backup.json", JSON.stringify(payload, null, 2), "application/json;charset=utf-8");
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  async function postBackup(payload) {
    try {
      return await window.Studio.apiFetch("POST", window.STUDIO.urls.backup, payload, { suppressNsfwGate: true });
    } catch (error) {
      if (error.code === "nsfw_disclaimer_required" || error.code === "nsfw_gate_required") {
        await window.Studio.ensureNsfwGate();
        return await window.Studio.apiFetch("POST", window.STUDIO.urls.backup, payload, { suppressNsfwGate: true });
      }
      throw error;
    }
  }

  async function importSettings(event) {
    var file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      var text = await file.text();
      var data = JSON.parse(text);
      var isSystemBackup = data && typeof data === "object" && !Array.isArray(data) &&
        ("projects" in data || "taxonomy" in data);
      if (isSystemBackup) {
        var warning = T(
          "settings.backup_import_confirm",
          "Import {count} projects, settings and taxonomy? Matching project IDs will be replaced; other projects remain."
        ).replace("{count}", String(Array.isArray(data.projects) ? data.projects.length : 0));
        if (data.secrets && Object.keys(data.secrets).length) {
          warning += " " + T("settings.backup_import_has_secrets", "This file also contains provider credentials, which will replace the saved credentials.");
        }
        var fullConfirm = await Swal.fire({
          icon: "warning",
          title: T("settings.import_settings", "Import system backup"),
          text: warning,
          showCancelButton: true,
          confirmButtonText: T("common.yes", "Yes"),
          cancelButtonText: T("common.cancel", "Cancel")
        });
        if (!fullConfirm.isConfirmed) return;
        await postBackup(data);
        window.Studio.clearPageState();
        await Swal.fire({
          icon: "success",
          title: T("settings.backup_import_success", "System backup imported."),
          showConfirmButton: false,
          timer: 1000
        });
        setTimeout(function () { window.location.reload(); }, 1050);
        return;
      }
      var payload = data && data.settings ? data.settings : data;
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new Error(T("settings.import_error", "The file is not a valid settings backup."));
      var confirm = await Swal.fire({
        icon: "question",
        title: T("settings.import_settings", "Import settings"),
        text: T("settings.import_confirm", "Import this settings backup?"),
        showCancelButton: true,
        confirmButtonText: T("common.yes", "Yes"),
        cancelButtonText: T("common.cancel", "Cancel")
      });
      if (!confirm.isConfirmed) return;
      await putSettings(payload);
      window.Studio.clearPageState();
      await Swal.fire({
        icon: "success",
        title: T("settings.import_success", "Settings backup imported."),
        showConfirmButton: false,
        timer: 800
      });
      setTimeout(function () { window.location.reload(); }, 850);
    } catch (error) {
      alertBox(ESC(error.code === "nsfw_cancelled" ? T("common.cancel", "Cancel") : error.message), "danger");
    }
  }

  async function resetProtections() {
    var result = await Swal.fire({
      icon: "warning",
      title: T("settings.reset", "Reset local protections"),
      html: ESC(T("settings.reset_confirm", "This reactivates blur, warnings, confirmation and the age gate, and clears the current risk acknowledgement.")),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel")
    });
    if (!result.isConfirmed) return;
    try {
      await window.Studio.apiFetch("POST", window.STUDIO.urls.protectionsReset, {});
      window.location.reload();
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  async function forgetTokens() {
    var presence = (loaded && loaded.secret_presence) || {};
    var configured = TOKEN_DEFS.filter(function (item) { return presence[item.provider]; });
    if (!configured.length) {
      alertBox(ESC(T("settings.no_tokens", "No provider tokens are saved.")), "info");
      return;
    }
    var result = await Swal.fire({
      icon: "warning",
      title: T("settings.forget_tokens", "Forget saved provider tokens"),
      html: ESC(T("settings.forget_tokens_confirm", "This clears the locally stored provider tokens. It cannot be undone.")),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel"),
      confirmButtonColor: "#dc3545"
    });
    if (!result.isConfirmed) return;
    try {
      for (var i = 0; i < configured.length; i++) {
        await window.Studio.apiFetch("POST", window.STUDIO.urls.providerSecretClear, { provider: configured[i].provider });
      }
      alertBox(ESC(T("settings.tokens_cleared", "Provider tokens cleared.")), "success");
      if (loaded) loaded.secret_presence = {};
      renderTokenFields({});
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  function taxonomyMessage(html, type) {
    var target = byId("taxonomy-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  var taxonomyData = null;

  function taxonomyVisualMessage(html, type) {
    var target = byId("taxonomy-visual-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function isProtectedOption(optionId) {
    return optionId === "age_child" || optionId === "age_teen";
  }

  function taxonomySourceLabel(source) {
    if (source === "custom") return T("settings.taxonomy_source_custom", "Custom");
    if (source === "invalid") return T("settings.taxonomy_source_invalid", "Invalid custom file — using built-in");
    return T("settings.taxonomy_source_default", "Built-in");
  }

  function showTaxonomyMeta(version, source) {
    var versionBadge = byId("taxonomy-version-badge");
    var sourceBadge = byId("taxonomy-source-badge");
    if (versionBadge) versionBadge.textContent = version || "—";
    if (sourceBadge) sourceBadge.textContent = taxonomySourceLabel(source);
  }

  async function loadTaxonomy() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.taxonomy);
      taxonomyData = data.taxonomy || null;
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      loadTaxonomyHistory();
      window.Studio.restoreFormState();
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
    }
  }

  var TAXONOMY_OPTION_FIELDS = ["id", "label", "tags", "nl", "color", "weight", "size", "style", "shape", "adult", "extreme"];
  var TAXONOMY_CATEGORY_FIELDS = ["id", "label", "options"];

  function taxonomyExtras(source, knownFields) {
    var extras = {};
    Object.keys(source || {}).forEach(function (key) {
      if (knownFields.indexOf(key) === -1) extras[key] = source[key];
    });
    return extras;
  }

  function taxonomySwatchStyle(value) {
    var color = String(value || "").trim();
    return /^#[0-9a-fA-F]{3,8}$/.test(color) ? color : "transparent";
  }

  function taxonomyOptionHtml(option) {
    var protectedId = isProtectedOption(option.id);
    var label = option.label || {};
    var extra = taxonomyExtras(option, TAXONOMY_OPTION_FIELDS);
    var color = String(option.color || "");
    var weight = option.weight !== undefined && option.weight !== null ? String(option.weight) : "";
    return '<div class="taxonomy-option" data-option-id="' + ESC(option.id) + '" data-opt-extra="' + ESC(JSON.stringify(extra)) + '">' +
      '<div class="row g-1 align-items-center">' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="id" value="' + ESC(option.id) + '"' + (protectedId ? " disabled" : "") + '></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="label_es" placeholder="es" value="' + ESC(label.es || "") + '"></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="label_en" placeholder="en" value="' + ESC(label.en || "") + '"></div>' +
      '<div class="col-6 col-md-3"><input class="form-control form-control-sm" data-opt-field="tags" value="' + ESC((option.tags || []).join(", ")) + '"></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="nl" value="' + ESC(option.nl || "") + '"></div>' +
      '<div class="col-6 col-md-1 d-grid"><button class="btn btn-sm btn-outline-danger" type="button" data-remove-option' + (protectedId ? ' disabled title="' + ESC(T("settings.taxonomy_protected", "Protected by the safety rule")) + '"' : "") + '><i class="bi bi-x-lg"></i></button></div>' +
      "</div>" +
      '<div class="row g-1 align-items-center mt-1">' +
      '<div class="col-6 col-md-2"><div class="input-group input-group-sm"><span class="input-group-text p-0"><span class="taxonomy-swatch" data-opt-swatch style="background:' + ESC(taxonomySwatchStyle(color)) + '"></span></span><input class="form-control form-control-sm" data-opt-field="color" value="' + ESC(color) + '" placeholder="#rrggbb" title="' + ESC(T("settings.taxonomy_color", "Color (hex)")) + '"></div></div>' +
      '<div class="col-6 col-md-1"><input class="form-control form-control-sm" data-opt-field="weight" type="number" min="0" max="4" step="0.05" value="' + ESC(weight) + '" placeholder="1" title="' + ESC(T("settings.taxonomy_weight", "Suggested weight")) + '"></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="size" value="' + ESC(option.size || "") + '" placeholder="' + ESC(T("settings.taxonomy_size", "Size")) + '" title="' + ESC(T("settings.taxonomy_size", "Size")) + '"></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="style" value="' + ESC(option.style || "") + '" placeholder="' + ESC(T("settings.taxonomy_style", "Style")) + '" title="' + ESC(T("settings.taxonomy_style", "Style")) + '"></div>' +
      '<div class="col-6 col-md-2"><input class="form-control form-control-sm" data-opt-field="shape" value="' + ESC(option.shape || "") + '" placeholder="' + ESC(T("settings.taxonomy_shape", "Shape")) + '" title="' + ESC(T("settings.taxonomy_shape", "Shape")) + '"></div>' +
      '<div class="col-12 col-md-3">' +
      '<label class="form-check form-check-inline small mb-0"><input class="form-check-input" type="checkbox" data-opt-field="adult"' + (option.adult ? " checked" : "") + "> " + ESC(T("settings.taxonomy_adult", "Adult")) + "</label>" +
      '<label class="form-check form-check-inline small mb-0"><input class="form-check-input" type="checkbox" data-opt-field="extreme"' + (option.extreme ? " checked" : "") + "> " + ESC(T("settings.taxonomy_extreme", "Extreme")) + "</label>" +
      "</div></div></div>";
  }

  function taxonomyCategoryHtml(category, scopeName) {
    var label = category.label || {};
    var extra = taxonomyExtras(category, TAXONOMY_CATEGORY_FIELDS);
    var options = (category.options || []).map(taxonomyOptionHtml).join("");
    return '<details class="taxonomy-category" data-cat-id="' + ESC(category.id) + '" data-scope="' + ESC(scopeName) + '" data-cat-extra="' + ESC(JSON.stringify(extra)) + '">' +
      '<summary><span class="taxonomy-cat-label">' + ESC(label.es || category.id) + "</span> <code>" + ESC(category.id) + '</code> <span class="badge text-bg-secondary">' + (category.options || []).length + "</span></summary>" +
      '<div class="row g-1 mt-2"><div class="col-6"><input class="form-control form-control-sm" data-cat-field="label_es" placeholder="es" value="' + ESC(label.es || "") + '"></div>' +
      '<div class="col-6"><input class="form-control form-control-sm" data-cat-field="label_en" placeholder="en" value="' + ESC(label.en || "") + '"></div></div>' +
      '<div class="taxonomy-options">' + options + "</div>" +
      '<button class="btn btn-sm btn-outline-accent mt-2" type="button" data-add-option><i class="bi bi-plus-lg me-1"></i>' + ESC(T("settings.taxonomy_add_option", "Add option")) + "</button>" +
      "</details>";
  }

  function renderTaxonomyTree() {
    var target = byId("taxonomy-tree");
    if (!target) return;
    if (!taxonomyData) {
      target.innerHTML = "";
      return;
    }
    var scope = taxonomyData.scope || {};
    var html = "";
    [["scene", T("settings.taxonomy_scope_scene", "Scene")], ["character", T("settings.taxonomy_scope_character", "Character")]].forEach(function (entry) {
      var categories = scope[entry[0]] || [];
      html += '<div class="studio-section-title small mt-2">' + ESC(entry[1]) + "</div>";
      html += categories.map(function (category) { return taxonomyCategoryHtml(category, entry[0]); }).join("");
    });
    target.innerHTML = html;
  }

  function collectTaxonomyTree() {
    var scope = { scene: [], character: [] };
    document.querySelectorAll("#taxonomy-tree .taxonomy-category").forEach(function (details) {
      var categoryId = details.getAttribute("data-cat-id");
      var scopeName = details.getAttribute("data-scope");
      var labelEs = (details.querySelector("[data-cat-field='label_es']") || {}).value || "";
      var labelEn = (details.querySelector("[data-cat-field='label_en']") || {}).value || "";
      var catExtra = {};
      try {
        catExtra = JSON.parse(details.getAttribute("data-cat-extra") || "{}") || {};
      } catch (error) {
        catExtra = {};
      }
      var category = {};
      Object.keys(catExtra).forEach(function (key) { category[key] = catExtra[key]; });
      category.id = categoryId;
      category.label = { es: labelEs.trim(), en: labelEn.trim() };
      var options = [];
      details.querySelectorAll(".taxonomy-option").forEach(function (row) {
        var rowExtra = {};
        try {
          rowExtra = JSON.parse(row.getAttribute("data-opt-extra") || "{}") || {};
        } catch (error) {
          rowExtra = {};
        }
        var option = {};
        Object.keys(rowExtra).forEach(function (key) { option[key] = rowExtra[key]; });
        option.id = ((row.querySelector("[data-opt-field='id']") || {}).value || "").trim();
        option.label = {
          es: ((row.querySelector("[data-opt-field='label_es']") || {}).value || "").trim(),
          en: ((row.querySelector("[data-opt-field='label_en']") || {}).value || "").trim()
        };
        option.tags = ((row.querySelector("[data-opt-field='tags']") || {}).value || "").split(",").map(function (part) { return part.trim(); }).filter(Boolean);
        option.nl = ((row.querySelector("[data-opt-field='nl']") || {}).value || "").trim();
        var color = ((row.querySelector("[data-opt-field='color']") || {}).value || "").trim();
        if (color) option.color = color;
        else delete option.color;
        var weight = ((row.querySelector("[data-opt-field='weight']") || {}).value || "").trim();
        if (weight !== "") option.weight = weight;
        else delete option.weight;
        ["size", "style", "shape"].forEach(function (field) {
          var value = ((row.querySelector("[data-opt-field='" + field + "']") || {}).value || "").trim();
          if (value) option[field] = value;
          else delete option[field];
        });
        var adult = row.querySelector("[data-opt-field='adult']");
        var extreme = row.querySelector("[data-opt-field='extreme']");
        if (adult && adult.checked) option.adult = true;
        else delete option.adult;
        if (extreme && extreme.checked) option.extreme = true;
        else delete option.extreme;
        options.push(option);
      });
      category.options = options;
      scope[scopeName].push(category);
    });
    var documentRoot = {};
    Object.keys(taxonomyData || {}).forEach(function (key) {
      if (key !== "scope" && key !== "version") documentRoot[key] = taxonomyData[key];
    });
    documentRoot.scope = scope;
    if (taxonomyData && taxonomyData.version) documentRoot.version = taxonomyData.version;
    return documentRoot;
  }

  async function saveVisualTaxonomy() {
    var confirm = await Swal.fire({
      icon: "question",
      title: T("settings.taxonomy", "Taxonomy"),
      text: T("settings.taxonomy_confirm_save", "Save this taxonomy?"),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel")
    });
    if (!confirm.isConfirmed) return;
    var documentRoot = collectTaxonomyTree();
    try {
      var data = await window.Studio.apiFetch("PUT", window.STUDIO.urls.taxonomy, documentRoot);
      taxonomyData = data.taxonomy;
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      loadTaxonomyHistory();
      taxonomyVisualMessage(ESC(T("settings.taxonomy_visual_saved", "Taxonomy saved from the structured editor.")), "success");
      window.Studio.toast("success", T("settings.taxonomy_saved", "Taxonomy saved."));
    } catch (error) {
      taxonomyVisualMessage(ESC(error.message), "danger");
    }
  }

  function addOptionToCategory(button) {
    var details = button.closest(".taxonomy-category");
    if (!details) return;
    var container = details.querySelector(".taxonomy-options");
    if (!container) return;
    var stamp = Date.now().toString(36);
    var option = { id: "option_" + stamp, label: { es: "", en: "" }, tags: [], nl: "" };
    var holder = document.createElement("div");
    holder.innerHTML = taxonomyOptionHtml(option);
    container.appendChild(holder.firstElementChild);
  }

  async function loadTaxonomyHistory() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.taxonomyHistory);
      renderTaxonomyHistory(data.snapshots || []);
    } catch (error) {
      // History panel simply stays empty.
    }
  }

  function renderTaxonomyHistory(snapshots) {
    var target = byId("taxonomy-history");
    if (!target) return;
    if (!snapshots.length) {
      target.innerHTML = '<div class="text-body-secondary small">' + ESC(T("settings.taxonomy_history_empty", "No snapshots yet; saving the taxonomy creates them.")) + "</div>";
      return;
    }
    target.innerHTML = snapshots.map(function (snapshot) {
      return '<div class="d-flex flex-wrap align-items-center gap-2 border rounded p-2 mb-1">' +
        '<code>' + ESC(snapshot.version || snapshot.id) + "</code>" +
        '<span class="badge text-bg-secondary">' + ESC(snapshot.options) + " " + ESC(T("settings.taxonomy_history_options", "options")) + "</span>" +
        '<span class="small text-body-secondary">' + ESC(snapshot.saved_at) + "</span>" +
        '<button class="btn btn-sm btn-outline-secondary ms-auto" type="button" data-diff-snapshot="' + ESC(snapshot.id) + '"><i class="bi bi-arrow-left-right me-1"></i>' + ESC(T("settings.taxonomy_diff", "Compare with current")) + "</button>" +
        '<button class="btn btn-sm btn-outline-danger" type="button" data-restore-snapshot="' + ESC(snapshot.id) + '"><i class="bi bi-arrow-counterclockwise me-1"></i>' + ESC(T("settings.taxonomy_history_restore", "Restore")) + "</button>" +
        "</div>";
    }).join("");
  }

  function diffSummaryHtml(diff) {
    var hasChanges = (diff.added_options || []).length + (diff.removed_options || []).length + (diff.changed_options || []).length + (diff.added_categories || []).length + (diff.removed_categories || []).length;
    if (!hasChanges) {
      return '<div class="text-body-secondary small">' + ESC(T("settings.taxonomy_diff_none", "No differences with the current taxonomy.")) + "</div>";
    }
    var html = "";
    var section = function (title, items, render) {
      if (!items || !items.length) return "";
      return "<div><strong>" + ESC(title) + ":</strong> " + items.map(render).join(" · ") + "</div>";
    };
    html += section(T("settings.taxonomy_diff_added", "Added options"), diff.added_options, function (item) { return "<code>" + ESC(item.id) + "</code>"; });
    html += section(T("settings.taxonomy_diff_removed", "Removed options"), diff.removed_options, function (item) { return "<code>" + ESC(item.id) + "</code>"; });
    html += section(T("settings.taxonomy_diff_changed", "Changed options"), diff.changed_options, function (item) { return "<code>" + ESC(item.id) + "</code> (" + ESC((item.fields || []).join(", ")) + ")"; });
    html += section(T("settings.taxonomy_diff_added", "Added categories"), diff.added_categories, function (item) { return "<code>" + ESC(item) + "</code>"; });
    html += section(T("settings.taxonomy_diff_removed", "Removed categories"), diff.removed_categories, function (item) { return "<code>" + ESC(item) + "</code>"; });
    return html;
  }

  async function viewSnapshotDiff(snapshotId) {
    var target = byId("taxonomy-history-diff");
    if (!target) return;
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.taxonomySnapshot.replace("SNAPSHOT_ID", encodeURIComponent(snapshotId)));
      target.innerHTML = '<div class="border rounded p-2">' + diffSummaryHtml(data.diff || {}) + "</div>";
    } catch (error) {
      target.innerHTML = '<div class="alert alert-danger py-2">' + ESC(error.message) + "</div>";
    }
  }

  async function importTaxonomyFile(event) {
    var file = event.target.files && event.target.files[0];
    if (!file) return;
    var text = await file.text();
    event.target.value = "";
    var parsed;
    try {
      parsed = JSON.parse(text);
    } catch (error) {
      taxonomyMessage(ESC(T("settings.taxonomy_import_invalid", "The file is not a valid taxonomy JSON.")), "danger");
      return;
    }
    var preview;
    try {
      preview = await window.Studio.apiFetch("POST", window.STUDIO.urls.taxonomyPreview, parsed);
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
      return;
    }
    var diffTarget = byId("taxonomy-history-diff");
    if (diffTarget) {
      diffTarget.innerHTML = '<div class="border rounded p-2">' + diffSummaryHtml(preview.diff || {}) + "</div>";
    }
    var confirm = await Swal.fire({
      icon: "question",
      title: T("settings.taxonomy_import", "Import JSON file"),
      text: T("settings.taxonomy_import_confirm", "Apply this imported taxonomy? The current version is snapshotted first."),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel")
    });
    if (!confirm.isConfirmed) return;
    try {
      var data = await window.Studio.apiFetch("PUT", window.STUDIO.urls.taxonomy, preview.taxonomy || parsed);
      taxonomyData = data.taxonomy;
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      loadTaxonomyHistory();
      taxonomyMessage(ESC(T("settings.taxonomy_import_applied", "Taxonomy imported.")), "success");
      window.Studio.toast("success", T("settings.taxonomy_import_applied", "Taxonomy imported."));
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
    }
  }

  async function restoreSnapshot(snapshotId) {
    var confirm = await Swal.fire({
      icon: "warning",
      title: T("settings.taxonomy_history_restore", "Restore this version?"),
      text: T("settings.taxonomy_history_restore_confirm", "The current version is snapshotted first, so the restore can be undone."),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel"),
      confirmButtonColor: "#dc3545"
    });
    if (!confirm.isConfirmed) return;
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.taxonomyRestore.replace("SNAPSHOT_ID", encodeURIComponent(snapshotId)), {});
      taxonomyData = data.taxonomy;
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      renderTaxonomyHistory(data.snapshots || []);
      var diffTarget = byId("taxonomy-history-diff");
      if (diffTarget) diffTarget.innerHTML = "";
      window.Studio.toast("success", T("settings.taxonomy_history_restored", "Taxonomy version restored."));
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
    }
  }

  async function saveTaxonomy() {
    var editor = byId("taxonomy-editor");
    if (!editor) return;
    var parsed;
    try {
      parsed = JSON.parse(editor.value);
    } catch (error) {
      taxonomyMessage(ESC(T("settings.taxonomy_invalid_json", "The taxonomy editor does not contain valid JSON.")), "danger");
      return;
    }
    var confirm = await Swal.fire({
      icon: "question",
      title: T("settings.taxonomy", "Taxonomy"),
      text: T("settings.taxonomy_confirm_save", "Save this taxonomy?"),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel")
    });
    if (!confirm.isConfirmed) return;
    try {
      var data = await window.Studio.apiFetch("PUT", window.STUDIO.urls.taxonomy, parsed);
      taxonomyData = data.taxonomy;
      editor.value = JSON.stringify(data.taxonomy || parsed, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      loadTaxonomyHistory();
      taxonomyMessage(ESC(T("settings.taxonomy_saved", "Taxonomy saved.")), "success");
      window.Studio.toast("success", T("settings.taxonomy_saved", "Taxonomy saved."));
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
    }
  }

  async function resetTaxonomy() {
    var confirm = await Swal.fire({
      icon: "warning",
      title: T("settings.taxonomy_reset", "Reset taxonomy"),
      text: T("settings.taxonomy_reset_confirm", "Reset the taxonomy to the built-in version?"),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel"),
      confirmButtonColor: "#dc3545"
    });
    if (!confirm.isConfirmed) return;
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.taxonomyReset, {});
      taxonomyData = data.taxonomy;
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
      renderTaxonomyTree();
      loadTaxonomyHistory();
      taxonomyMessage(ESC(T("settings.taxonomy_saved", "Taxonomy saved.")), "success");
    } catch (error) {
      taxonomyMessage(ESC(error.message), "danger");
    }
  }

  function downloadTaxonomy() {
    var editor = byId("taxonomy-editor");
    if (!editor) return;
    window.Studio.downloadText("sd-prompter-taxonomy.json", editor.value || "{}", "application/json;charset=utf-8");
  }

  async function loadHardwareMatrix() {
    var target = byId("hardware-matrix");
    if (!target) return;
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.hardwareMatrix);
      var html = '<div class="table-responsive" tabindex="0" role="region" aria-label="' +
        ESC(T("settings.hardware_matrix", "Release hardware matrix")) +
        '"><table class="table table-sm align-middle mb-2"><thead><tr><th>' +
        ESC(T("settings.matrix_device", "Device")) + "</th><th>OS</th><th>" + ESC(T("settings.matrix_runtime", "Runtime")) +
        "</th><th>" + ESC(T("settings.matrix_status", "Status")) + "</th></tr></thead><tbody>";
      (data.devices || []).forEach(function (device) {
        var badge = device.available
          ? '<span class="badge text-bg-success">' + ESC(T("settings.matrix_available", "Available")) + "</span>"
          : (device.supported_on_this_os
            ? '<span class="badge text-bg-warning">' + ESC(T("settings.matrix_not_detected", "Not detected")) + "</span>"
            : '<span class="badge text-bg-secondary">' + ESC(T("settings.matrix_unsupported", "Not supported")) + "</span>");
        html += "<tr><td>" + ESC(device.label) + '<div class="small text-body-secondary">' + ESC(device.reason || "") + "</div></td><td>" +
          ESC((device.os || []).join(", ")) + "</td><td>" + ESC(device.runtime) + "</td><td>" + badge + "</td></tr>";
      });
      html += "</tbody></table></div>";
      html += '<div class="fw-semibold mb-1">' + ESC(T("settings.matrix_analyzers", "Analyzer memory tiers")) + '</div><ul class="mb-0 ps-3">';
      (data.analyzers || []).forEach(function (item) {
        var ram = item.ram_gb === null || item.ram_gb === undefined ? "" : " · " + item.ram_gb + " GB";
        html += "<li>" + ESC(item.label) + ' <span class="badge text-bg-secondary">' + ESC(item.tier || "") + "</span>" + ESC(ram) +
          (item.note ? " — " + ESC(item.note) : "") + "</li>";
      });
      html += "</ul>";
      target.innerHTML = html;
    } catch (error) {
      target.innerHTML = '<span class="text-danger">' + ESC(error.message) + "</span>";
    }
  }

  function resourceProfileLabel(profile) {
    var labels = {
      auto: T("settings.resources_profile_auto", "Auto (recommended)"),
      eco: T("settings.resources_profile_eco", "Low resource use"),
      balanced: T("settings.resources_profile_balanced", "Balanced"),
      performance: T("settings.resources_profile_performance", "Performance")
    };
    return labels[profile] || profile || "";
  }

  function resourceStateLine(values) {
    return '<span class="text-body-secondary">' +
      ESC(T("settings.resources_low_memory", "Low-memory")) + "=" + ESC(values.low_memory) +
      " · " + ESC(T("settings.resources_device", "Worker device")) + "=" + ESC(values.device) +
      " · " + ESC(T("settings.resources_downloads", "Downloads")) + "=" + ESC(values.download_concurrency) +
      " · " + ESC(T("settings.resources_threads", "Worker threads")) + "=" + ESC(values.worker_threads) +
      "</span>";
  }

  function resourceReportHtml(report) {
    var hw = report.hardware || {};
    var current = report.current || {};
    var recommended = report.recommended || {};
    var accelerators = hw.accelerators || {};
    var gpu = accelerators.gpu || [];
    var gpuText = gpu.length ? gpu.join(", ") : T("settings.resources_none", "none");
    var npuText = accelerators.npu ? T("settings.matrix_available", "Available") : T("settings.resources_none", "none");
    var tpuText = accelerators.tpu ? T("settings.matrix_available", "Available") : T("settings.resources_none", "none");
    var ram = (hw.ram_total_gb === null || hw.ram_total_gb === undefined ? "?" : hw.ram_total_gb) +
      " GB / " + (hw.ram_available_gb === null || hw.ram_available_gb === undefined ? "?" : hw.ram_available_gb) +
      " GB " + T("settings.resources_free", "free");
    var html = '<div><strong>' + ESC(T("settings.resources_profile_resolved", "Resolved profile")) + ":</strong> " +
      ESC(report.profile_requested) + " → " + ESC(resourceProfileLabel(report.profile_resolved)) + "</div>";
    html += "<div><strong>RAM:</strong> " + ESC(ram) + " · <strong>CPU:</strong> " + ESC(hw.cpu_count) + "</div>";
    html += "<div><strong>" + ESC(T("settings.resources_current", "Current")) + ":</strong> " + resourceStateLine(current) + "</div>";
    html += "<div><strong>" + ESC(T("settings.resources_recommended", "Recommended")) + ":</strong> " +
      resourceStateLine(recommended) + "</div>";
    html += "<div><strong>" + ESC(T("settings.resources_accelerators", "Detected accelerators")) + ":</strong> GPU " +
      ESC(gpuText) + " · NPU " + ESC(npuText) + " · TPU " + ESC(tpuText) + "</div>";
    if (report.applied) {
      html += '<div class="text-success mt-1">' + ESC(T("settings.resources_applied", "Resource profile applied.")) + "</div>";
    }
    return html;
  }

  async function loadResourceOptimizer() {
    var target = byId("resource-optimizer-report");
    var select = byId("settings-resource-profile");
    if (!target || !select || !window.STUDIO.urls.resourcesOptimize) return;
    try {
      var data = await window.Studio.apiFetch(
        "GET",
        window.STUDIO.urls.resourcesOptimize + "?profile=" + encodeURIComponent(select.value || "auto")
      );
      target.innerHTML = resourceReportHtml(data);
    } catch (error) {
      target.innerHTML = '<span class="text-danger">' + ESC(error.message) + "</span>";
    }
  }

  async function optimizeResources() {
    var select = byId("settings-resource-profile");
    var button = byId("optimize-resources");
    if (!select || !button) return;
    button.disabled = true;
    try {
      var result = await window.Studio.apiFetch(
        "POST",
        window.STUDIO.urls.resourcesOptimize,
        { profile: select.value || "auto" }
      );
      if (result.settings) {
        fill("settings-low-memory", result.settings.low_memory);
        fill("settings-device", result.settings.device);
        fill("settings-download-concurrency", result.settings.download_concurrency);
        if (loaded) loaded.settings = result.settings;
      }
      var target = byId("resource-optimizer-report");
      if (target) target.innerHTML = resourceReportHtml(result);
      if (window.Studio.toast) window.Studio.toast("success", T("settings.resources_applied", "Resource profile applied."));
    } catch (error) {
      alertBox(ESC(T("settings.resources_failed", "Could not apply resource optimization.") + " " + error.message), "danger");
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    loadSettings();
    loadTaxonomy();
    loadHardwareMatrix();
    loadResourceOptimizer();
    var resourceProfile = byId("settings-resource-profile");
    if (resourceProfile) resourceProfile.addEventListener("change", loadResourceOptimizer);
    var optimizeButton = byId("optimize-resources");
    if (optimizeButton) optimizeButton.addEventListener("click", optimizeResources);
    document.querySelectorAll(".save-settings-button").forEach(function (button) {
      button.addEventListener("click", saveAll);
    });
    var view = byId("view-risk-notice");
    if (view) view.addEventListener("click", viewRiskNotice);
    var accept = byId("accept-risk-notice");
    if (accept) accept.addEventListener("click", acceptRisk);
    var extremeToggle = byId("settings-extreme-consent");
    if (extremeToggle) extremeToggle.addEventListener("change", toggleExtremeConsent);
    var reset = byId("reset-protections");
    if (reset) reset.addEventListener("click", resetProtections);
    var forget = byId("forget-tokens");
    if (forget) forget.addEventListener("click", forgetTokens);
    var exportButton = byId("export-settings");
    if (exportButton) exportButton.addEventListener("click", exportSettings);
    var importFile = byId("settings-import-file");
    if (importFile) importFile.addEventListener("change", importSettings);
    var saveTaxonomyButton = byId("save-taxonomy");
    if (saveTaxonomyButton) saveTaxonomyButton.addEventListener("click", saveTaxonomy);
    var resetTaxonomyButton = byId("reset-taxonomy");
    if (resetTaxonomyButton) resetTaxonomyButton.addEventListener("click", resetTaxonomy);
    var downloadTaxonomyButton = byId("download-taxonomy");
    if (downloadTaxonomyButton) downloadTaxonomyButton.addEventListener("click", downloadTaxonomy);
    var saveVisualButton = byId("save-taxonomy-visual");
    if (saveVisualButton) saveVisualButton.addEventListener("click", saveVisualTaxonomy);
    var taxonomyImport = byId("taxonomy-import-file");
    if (taxonomyImport) taxonomyImport.addEventListener("change", importTaxonomyFile);
    var tree = byId("taxonomy-tree");
    if (tree) tree.addEventListener("click", function (event) {
      var addOption = event.target.closest ? event.target.closest("[data-add-option]") : null;
      if (addOption) {
        addOptionToCategory(addOption);
        return;
      }
      var removeOption = event.target.closest ? event.target.closest("[data-remove-option]") : null;
      if (removeOption) {
        if (removeOption.disabled) return;
        var row = removeOption.closest(".taxonomy-option");
        if (row) row.remove();
      }
    });
    if (tree) tree.addEventListener("input", function (event) {
      var input = event.target.closest ? event.target.closest("[data-opt-field='color']") : null;
      if (!input) return;
      var swatch = input.closest(".taxonomy-option").querySelector("[data-opt-swatch]");
      if (swatch) swatch.style.background = taxonomySwatchStyle(input.value);
    });
    var history = byId("taxonomy-history");
    if (history) history.addEventListener("click", function (event) {
      var diffButton = event.target.closest ? event.target.closest("[data-diff-snapshot]") : null;
      if (diffButton) {
        viewSnapshotDiff(diffButton.getAttribute("data-diff-snapshot"));
        return;
      }
      var restoreButton = event.target.closest ? event.target.closest("[data-restore-snapshot]") : null;
      if (restoreButton) restoreSnapshot(restoreButton.getAttribute("data-restore-snapshot"));
    });
    var language = byId("settings-language");
    if (language) language.addEventListener("change", function () {
      // The language selector in the navbar is the immediate switcher; this
      // select saves a pending value with the rest of the settings.
    });
  });
})();
