(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var lastResult = null;

  function byId(id) { return document.getElementById(id); }

  function showAlert(message, type) {
    var target = byId("convert-alert");
    if (!target) return;
    if (!message) { target.innerHTML = ""; return; }
    target.innerHTML = '<div class="alert alert-' + ESC(type || "danger") + ' py-2 mb-0">' + ESC(message) + "</div>";
  }

  function diagnosticList(items) {
    if (!items || !items.length) return '<div class="text-body-secondary small">—</div>';
    return '<ul class="diagnostic-list">' + items.map(function (item) {
      return '<li class="diag-' + ESC(item.severity || "info") + '"><strong>' + ESC(item.severity || "info") + '</strong> · ' + ESC(item.message || item.code || "") + "</li>";
    }).join("") + "</ul>";
  }

  function listBlock(title, items, emptyLabel) {
    if (!items || !items.length) return "";
    var formatted = items.map(function (item) {
      if (typeof item === "string") return '<span class="badge text-bg-secondary me-1 mb-1">' + ESC(item) + "</span>";
      if (item && item.text !== undefined) {
        return '<span class="badge text-bg-secondary me-1 mb-1">' + ESC(item.text) + (item.requested !== undefined ? " (" + ESC(item.requested) + " → " + ESC(item.effective) + ")" : "") + "</span>";
      }
      return "";
    }).join("");
    return '<div class="mb-2"><div class="studio-section-title">' + ESC(title) + '</div><div>' + (formatted || '<span class="text-body-secondary">' + ESC(emptyLabel || "—") + "</span>") + "</div></div>";
  }

  function renderDiff(result) {
    var target = byId("convert-diff");
    if (!target) return;
    var diff = result.diff || {};
    var html = '<div class="studio-section-title">' + ESC(T("convert.diff_title", "Changes")) + "</div>";
    html += listBlock(T("convert.removed", "Removed from source"), diff.removed);
    html += listBlock(T("convert.added", "Added from target"), diff.added);
    html += listBlock(T("convert.weights_adjusted", "Adjusted weights"), diff.weights_adjusted);
    html += listBlock(T("convert.weight_conflicts", "Duplicate weight conflicts"), diff.weight_conflicts);
    html += listBlock(T("convert.preserved_custom", "Custom tags preserved"), diff.preserved_custom);
    html += listBlock(T("convert.asset_references", "Asset references"), diff.asset_references);
    if (diff.segments_merged) {
      html += '<div class="alert alert-warning py-2">' + ESC(T("convert.segments_merged_text", "The target did not support the source segmentation; segments were merged.")) + "</div>";
    }
    if (!diff.negative_emitted && result.negative === "") {
      html += '<div class="alert alert-info py-2">' + ESC(T("convert.negative_omitted", "The target does not support a negative prompt, or no negative was emitted.")) + "</div>";
    }
    target.innerHTML = html;
  }

  function renderResult(result) {
    lastResult = result;
    window.Studio.savePageState("result", result);
    byId("convert-empty").classList.add("d-none");
    byId("convert-result").classList.remove("d-none");
    byId("convert-positive-result").value = result.positive || "";
    byId("convert-negative-result").value = result.negative || "";
    byId("convert-diagnostics").innerHTML = diagnosticList(result.diagnostics);
    renderDiff(result);
    var target = result.target || {};
    var source = result.source || {};
    byId("convert-target-label").textContent = (source.profile_label || source.profile || "") + " → " + (target.profile_label || target.profile || "");
    var tokens = result.tokens || {};
    byId("convert-token-badge").textContent = (tokens.positive || 0) + " / " + (tokens.limit || 0) + " " + T("convert.tokens_approx", "tokens (approx.)");
    byId("convert-segment-badge").textContent = (result.positive_segments || []).length + " " + T("convert.segments", "segments");
    window.Studio.bindPromptTools(document);
  }

  async function runConversion() {
    var positive = byId("convert-positive").value;
    var negative = byId("convert-negative").value;
    if (!positive.trim() && !negative.trim()) {
      showAlert(T("convert.empty_error", "Enter a positive or negative prompt."));
      return;
    }
    showAlert("");
    var button = byId("run-conversion");
    button.disabled = true;
    try {
      var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.convert, {
        source_profile: byId("convert-source-profile").value,
        target_profile: byId("convert-target-profile").value,
        source_ui: byId("convert-source-ui").value,
        target_ui: byId("convert-target-ui").value,
        positive: positive,
        negative: negative
      });
      renderResult(result);
    } catch (error) {
      showAlert(error.message);
    } finally {
      button.disabled = false;
    }
  }

  function clearAll() {
    byId("convert-positive").value = "";
    byId("convert-negative").value = "";
    byId("convert-empty").classList.remove("d-none");
    byId("convert-result").classList.add("d-none");
    showAlert("");
    lastResult = null;
    window.Studio.clearPageState();
    window.Studio.saveFormState();
  }

  function swap() {
    function swapSelect(a, b) {
      var oldA = byId(a).value;
      byId(a).value = byId(b).value;
      byId(b).value = oldA;
    }
    swapSelect("convert-source-profile", "convert-target-profile");
    swapSelect("convert-source-ui", "convert-target-ui");
    if (lastResult) {
      byId("convert-positive").value = lastResult.positive || "";
      byId("convert-negative").value = lastResult.negative || "";
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var run = byId("run-conversion");
    if (run) run.addEventListener("click", runConversion);
    var clear = byId("clear-conversion");
    if (clear) clear.addEventListener("click", clearAll);
    var swapButton = byId("swap-conversion");
    if (swapButton) swapButton.addEventListener("click", swap);
    window.Studio.bindPromptTools(document);
    var savedResult = window.Studio.loadPageState("result");
    if (savedResult) renderResult(savedResult);
  });
})();
