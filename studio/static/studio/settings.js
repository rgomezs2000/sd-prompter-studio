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
    { key: "vision_api_key", label: "Vision / OpenAI-compatible API key", provider: "vision" }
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

  function renderTokenFields(presence) {
    var target = byId("provider-token-fields");
    if (!target) return;
    target.innerHTML = TOKEN_DEFS.map(function (item) {
      var saved = presence && presence[item.provider];
      return '<div class="col-12 col-md-6"><label class="form-label" for="token-' + ESC(item.key) + '">' + ESC(item.label) + '</label>' +
        '<input class="form-control" id="token-' + ESC(item.key) + '" data-token-key="' + ESC(item.key) + '" type="password" autocomplete="off" placeholder="' + (saved ? ESC(T("settings.token_saved", "saved — leave empty to keep")) : ESC(T("settings.token_empty", "not configured"))) + '"></div>';
    }).join("");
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
      renderTokenFields(data.secret_presence || {});
      showGateStatus(data);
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
      auto_segment: byId("settings-auto-segment").checked,
      token_warnings: byId("settings-token-warnings").checked,
      nsfw_gate: byId("settings-nsfw-gate").value,
      show_adult_results: byId("settings-show-adult").checked,
      blur_thumbnails: byId("settings-blur").checked,
      warn_before_open: byId("settings-warn").checked,
      confirm_adult_download: byId("settings-confirm-adult").checked,
      show_content_flags: byId("settings-flags").checked,
      vision_endpoint: byId("settings-vision-endpoint").value,
      vision_model: byId("settings-vision-model").value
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
    } catch (error) {
      if (error.code !== "nsfw_cancelled") alertBox(ESC(error.message), "danger");
    }
  }

  async function exportSettings() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.settings);
      var payload = {
        app: "SD Prompter Studio",
        format: 1,
        exported_at: new Date().toISOString(),
        settings: data.settings || {}
      };
      window.Studio.downloadText("sd-prompter-studio-settings.json", JSON.stringify(payload, null, 2), "application/json;charset=utf-8");
    } catch (error) {
      alertBox(ESC(error.message), "danger");
    }
  }

  async function importSettings(event) {
    var file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      var text = await file.text();
      var data = JSON.parse(text);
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
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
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
      editor.value = JSON.stringify(data.taxonomy || parsed, null, 2);
      showTaxonomyMeta(data.version, data.source);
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
      var editor = byId("taxonomy-editor");
      if (editor) editor.value = JSON.stringify(data.taxonomy || {}, null, 2);
      showTaxonomyMeta(data.version, data.source);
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

  document.addEventListener("DOMContentLoaded", function () {
    loadSettings();
    loadTaxonomy();
    document.querySelectorAll(".save-settings-button").forEach(function (button) {
      button.addEventListener("click", saveAll);
    });
    var view = byId("view-risk-notice");
    if (view) view.addEventListener("click", viewRiskNotice);
    var accept = byId("accept-risk-notice");
    if (accept) accept.addEventListener("click", acceptRisk);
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
    var language = byId("settings-language");
    if (language) language.addEventListener("change", function () {
      // The language selector in the navbar is the immediate switcher; this
      // select saves a pending value with the rest of the settings.
    });
  });
})();
