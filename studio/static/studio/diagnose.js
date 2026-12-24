(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var objectUrl = null;
  var latestCorrectionPlan = null;

  function byId(id) { return document.getElementById(id); }

  function message(html, type) {
    var target = byId("diagnose-message");
    if (target) target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function renderFindings(report) {
    var findings = report.findings || [];
    var target = byId("diagnose-findings");
    target.innerHTML = findings.map(function (item) {
      var severity = item.severity || "info";
      return '<div class="finding severity-' + ESC(severity) + '">' +
        '<div class="finding-title"><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" + ESC(item.title || item.code || "") + "</div>" +
        '<div class="finding-detail mt-1"><strong>' + ESC(T("diagnose.cause", "Cause")) + ":</strong> " + ESC(item.cause || "—") + "</div>" +
        '<div class="finding-detail"><strong>' + ESC(T("diagnose.recommendation", "Recommendation")) + ":</strong> " + ESC(item.recommendation || "—") + "</div>" +
        '<div class="finding-detail">' + ESC(T("diagnose.confidence", "Confidence")) + ": " + ESC(item.confidence || "—") + "</div>" +
        "</div>";
    }).join("");
  }

  function renderSemantic(semantic) {
    var wrap = byId("diagnose-semantic-wrap");
    var target = byId("diagnose-semantic-result");
    if (!wrap || !target) return;
    if (!semantic) {
      wrap.classList.add("d-none");
      target.innerHTML = "";
      return;
    }
    wrap.classList.remove("d-none");
    var html = "";
    if (semantic.error) {
      html += '<div class="alert alert-warning py-2 mb-2">' + ESC(semantic.error) + "</div>";
    }
    if (semantic.summary) {
      html += '<p class="small mb-2">' + ESC(semantic.summary) + "</p>";
    }
    (semantic.findings || []).forEach(function (item) {
      var severity = item.severity || "info";
      html += '<div class="finding severity-' + ESC(severity) + '">' +
        '<div class="finding-title"><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" +
        (item.area_label ? '<span class="badge text-bg-info me-1">' + ESC(item.area_label) + "</span>" : "") +
        ESC(item.title || item.code || "") + "</div>" +
        '<div class="finding-detail mt-1">' + ESC(item.detail || "") + "</div></div>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("diagnose.semantic_empty", "No semantic findings.")) + "</span>";
    target.innerHTML = html;
  }

  function renderHands(hands) {
    var wrap = byId("diagnose-hands-wrap");
    var target = byId("diagnose-hands-result");
    if (!wrap || !target) return;
    if (!hands) {
      wrap.classList.add("d-none");
      target.innerHTML = "";
      return;
    }
    wrap.classList.remove("d-none");
    var html = "";
    if (hands.available === false) {
      html += '<div class="alert alert-warning py-2 mb-2">' + ESC(hands.reason || T("diagnose.hands_unavailable", "Local hand analyzer unavailable.")) + "</div>";
    }
    if (hands.error) {
      html += '<div class="alert alert-warning py-2 mb-2">' + ESC(hands.error) + "</div>";
    }
    if (hands.available) {
      html += '<div class="d-flex flex-wrap gap-2 mb-2">';
      html += '<span class="badge text-bg-secondary">' + ESC(T("diagnose.hands_count", "Hands detected")) + ": " + ESC(hands.count || 0) + "</span>";
      if (hands.confidence !== undefined) {
        html += '<span class="badge text-bg-secondary">' + ESC(T("diagnose.hands_confidence", "Average confidence")) + ": " + ESC(Number(hands.confidence || 0).toFixed(2)) + "</span>";
      }
      html += "</div>";
      (hands.findings || []).forEach(function (item) {
        var severity = item.severity || "info";
        html += '<div class="finding severity-' + ESC(severity) + '">' +
          '<div class="finding-title"><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" + ESC(item.title || item.code || "") + "</div>" +
          '<div class="finding-detail mt-1">' + ESC(item.detail || "") + "</div></div>";
      });
      (hands.hands || []).forEach(function (hand, index) {
        html += '<details class="mb-2"><summary>' +
          ESC(T("diagnose.hands_hand", "Hand")) + " " + (index + 1) + " — " +
          ESC(hand.handedness || "?") + " · " + ESC(Number(hand.score || 0).toFixed(2)) + "</summary>" +
          '<div class="small text-body-secondary mt-1">' + ESC(T("diagnose.hands_landmarks", "21 landmarks (x, y, z normalized)")) + ": " +
          ESC((hand.landmarks || []).length) + "</div>" +
          '<pre class="result-panel small mt-1">' + ESC(JSON.stringify(hand.landmarks || [])) + "</pre></details>";
      });
    }
    (hands.notes || []).forEach(function (note) {
      html += '<p class="small text-body-secondary mt-2 mb-0">' + ESC(note) + "</p>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("diagnose.hands_empty", "No hand result.")) + "</span>";
    target.innerHTML = html;
  }

  function renderAnatomy(anatomy) {
    var wrap = byId("diagnose-anatomy-wrap");
    var target = byId("diagnose-anatomy-result");
    if (!wrap || !target) return;
    if (!anatomy) {
      wrap.classList.add("d-none");
      target.innerHTML = "";
      return;
    }
    wrap.classList.remove("d-none");
    var html = "";
    if (anatomy.available === false) {
      html += '<div class="alert alert-warning py-2 mb-2">' + ESC(anatomy.reason || T("diagnose.anatomy_empty", "No anatomy anomaly result.")) + "</div>";
    }
    if (anatomy.error) {
      html += '<div class="alert alert-warning py-2 mb-2">' + ESC(anatomy.error) + "</div>";
    }
    if (anatomy.available) {
      var tags = anatomy.tags || [];
      html += '<div class="d-flex flex-wrap gap-2 mb-2">';
      html += '<span class="badge text-bg-secondary">' + ESC(T("diagnose.anatomy_tags", "Anomaly tags fired")) + ": " + ESC(tags.length) + "</span>";
      if (anatomy.labels) html += '<span class="badge text-bg-secondary">' + ESC(T("diagnose.anatomy_labels", "Labels")) + ": " + ESC(anatomy.labels) + "</span>";
      html += "</div>";
      (anatomy.findings || []).forEach(function (item) {
        var severity = item.severity || "info";
        html += '<div class="finding severity-' + ESC(severity) + '">' +
          '<div class="finding-title"><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" +
          (item.area_label ? '<span class="badge text-bg-info me-1">' + ESC(item.area_label) + "</span>" : "") +
          ESC(item.title || item.code || "") + "</div>" +
          '<div class="finding-detail mt-1">' + ESC(item.detail || "") + "</div></div>";
      });
      if (!(anatomy.findings || []).length) {
        html += '<div class="small text-body-secondary">' + ESC(T("diagnose.anatomy_none", "No anomaly tag exceeded its threshold.")) + "</div>";
      }
      if ((anatomy.scores || []).length) {
        html += '<details class="small mt-2"><summary>' + ESC(T("diagnose.anatomy_scores", "Documented tag scores")) + '</summary><div class="table-responsive" tabindex="0" role="region" aria-label="' + ESC(T("diagnose.anatomy_scores", "Documented tag scores")) + '"><table class="table table-sm small mt-2 mb-0"><thead><tr><th>' + ESC(T("diagnose.anatomy_tag", "Tag")) + "</th><th>" + ESC(T("diagnose.anatomy_score", "Score")) + "</th><th>" + ESC(T("diagnose.anatomy_threshold", "Threshold")) + "</th></tr></thead><tbody>";
        anatomy.scores.forEach(function (item) {
          html += "<tr><td>" + ESC(item.tag || "") + "</td><td>" + ESC(Number(item.score || 0).toFixed(2)) + "</td><td>" + ESC(Number(item.threshold || 0).toFixed(2)) + "</td></tr>";
        });
        html += "</tbody></table></div></details>";
      }
    }
    (anatomy.notes || []).forEach(function (note) {
      html += '<p class="small text-body-secondary mt-2 mb-0">' + ESC(note) + "</p>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("diagnose.anatomy_empty", "No anatomy anomaly result.")) + "</span>";
    target.innerHTML = html;
  }

  function correctionTagChips(tags) {
    return (tags || []).map(function (tag) {
      return '<span class="badge text-bg-secondary fw-normal text-wrap text-start me-1 mb-1">' + ESC(tag) + "</span>";
    }).join("");
  }

  function selectedDiagnosisProject() {
    var select = byId("diagnose-project");
    if (!select || !select.value) return null;
    return select.options[select.selectedIndex] || null;
  }

  function updateCorrectionApplyState() {
    var button = document.querySelector('#diagnose-correction-result [data-correction-action="apply-negative"]');
    if (!button) return;
    var option = selectedDiagnosisProject();
    var hasTags = Boolean(latestCorrectionPlan && (latestCorrectionPlan.negative_tags || []).length);
    button.disabled = !(option && hasTags);
    button.title = !option
      ? T("diagnose.correction_no_project", "Select a destination project first.")
      : !hasTags
        ? T("diagnose.correction_no_negative", "There are no negative tags to apply.")
        : "";
  }

  function renderCorrectionPlan(plan) {
    var wrap = byId("diagnose-correction-wrap");
    var target = byId("diagnose-correction-result");
    if (!wrap || !target) return;
    if (!plan) {
      latestCorrectionPlan = null;
      wrap.classList.add("d-none");
      target.innerHTML = "";
      return;
    }
    latestCorrectionPlan = plan;
    wrap.classList.remove("d-none");
    var items = plan.items || [];
    var available = plan.available_areas || [];
    var html = "";
    html += '<div class="alert alert-secondary py-2 small mb-2">' + ESC(T(
      "diagnose.correction_hint",
      "These corrections guide the next generation or an inpaint; the Studio does not regenerate or edit the image. Local detection is a hint and extended labels may have false positives."
    )) + "</div>";
    if (available.length) {
      html += '<details class="small mb-2"><summary>' + ESC(T("diagnose.coverage", "Areas covered by the diagnosis")) + " (" + available.length + ")" + '</summary><div class="d-flex flex-wrap gap-1 mt-2">' +
        available.map(function (area) {
          return '<span class="badge text-bg-secondary fw-normal" title="' + ESC((area.engines || []).join(", ")) + '">' + ESC(area.label || area.id) + "</span>";
        }).join("") + "</div></details>";
    }
    if (!items.length) {
      html += '<div class="small text-body-secondary">' + ESC(T("diagnose.correction_none", "No defect requires a correction suggestion in this report.")) + "</div>";
      target.innerHTML = html;
      return;
    }
    if ((plan.areas || []).length) {
      html += '<div class="d-flex flex-wrap gap-1 align-items-center mb-2"><span class="small text-body-secondary">' +
        ESC(T("diagnose.correction_areas", "Detected areas")) + ":</span>" +
        plan.areas.map(function (area) {
          return '<span class="badge text-bg-info me-1">' + ESC(area.label || area.id) + (Number(area.count) > 1 ? " ×" + ESC(area.count) : "") + "</span>";
        }).join("") + "</div>";
    }
    var negativeTags = plan.negative_tags || [];
    if (negativeTags.length) {
      html += '<div class="mb-2"><div class="fw-semibold small mb-1">' + ESC(T("diagnose.correction_negative", "Suggested negative tags")) + "</div>" +
        '<div class="mb-2">' + correctionTagChips(negativeTags) + "</div>" +
        '<div class="d-flex flex-wrap gap-2">' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-correction-action="copy-negative"><i class="bi bi-clipboard me-1" aria-hidden="true"></i>' + ESC(T("diagnose.correction_copy_negative", "Copy negative tags")) + "</button>" +
        '<button type="button" class="btn btn-sm btn-accent" data-correction-action="apply-negative"><i class="bi bi-box-arrow-in-down me-1" aria-hidden="true"></i>' + ESC(T("diagnose.correction_apply", "Apply negatives to project")) + "</button>" +
        "</div>" +
        '<div class="small text-body-secondary mt-1">' + ESC(T("diagnose.correction_apply_note", "Applies the negative tags to the selected project's Negative field; it does not regenerate the image.")) + "</div></div>";
    }
    var positiveTags = plan.positive_tags || [];
    if (positiveTags.length) {
      html += '<div class="mb-2 d-flex flex-wrap align-items-center gap-2"><span class="fw-semibold small">' + ESC(T("diagnose.correction_positive", "Positive reinforcement tags")) + ":</span>" +
        correctionTagChips(positiveTags) +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-correction-action="copy-positive"><i class="bi bi-clipboard me-1" aria-hidden="true"></i>' + ESC(T("diagnose.correction_copy_positive", "Copy positive tags")) + "</button></div>";
    }
    html += '<details class="small mt-2"' + (items.length <= 4 ? " open" : "") + '><summary>' + ESC(T("diagnose.correction_items", "Corrections by area")) + " (" + items.length + ")</summary><div class=\"mt-2\">";
    items.forEach(function (item) {
      var severity = item.severity || "info";
      html += '<div class="finding severity-' + ESC(severity) + '">' +
        '<div class="finding-title"><span class="badge text-bg-info me-1">' + ESC(item.area_label || item.area || "") + '</span><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" + ESC(item.title || item.code || "") + "</div>";
      if (item.detail) html += '<div class="finding-detail mt-1">' + ESC(item.detail) + "</div>";
      if ((item.negative_tags || []).length) {
        html += '<div class="finding-detail mt-1"><strong>' + ESC(T("diagnose.correction_negative", "Suggested negative tags")) + ":</strong> " + correctionTagChips(item.negative_tags) + "</div>";
      }
      (item.actions || []).forEach(function (action) {
        if (action) html += '<div class="finding-detail mt-1"><strong>' + ESC(T("diagnose.recommendation", "Recommendation")) + ":</strong> " + ESC(action) + "</div>";
      });
      html += "</div>";
    });
    html += "</div></details>";
    target.innerHTML = html;
    updateCorrectionApplyState();
  }

  async function copyCorrectionTags(tags, successMessage) {
    if (!(tags || []).length) return;
    var copied = await window.Studio.copyText((tags || []).join(", "));
    if (copied) window.Studio.toast("success", successMessage);
    else window.Studio.toast("warning", T("diagnose.correction_copy_failed", "Could not copy to the clipboard."));
  }

  async function applyCorrectionNegatives(button) {
    if (!latestCorrectionPlan || !(latestCorrectionPlan.negative_tags || []).length) {
      window.Studio.toast("warning", T("diagnose.correction_no_negative", "There are no negative tags to apply."));
      return;
    }
    var option = selectedDiagnosisProject();
    if (!option) {
      window.Studio.toast("warning", T("diagnose.correction_no_project", "Select a destination project first."));
      return;
    }
    if (option.getAttribute("data-requires-gate") === "true") {
      try {
        await window.Studio.ensureNsfwGate();
      } catch (error) {
        if (error && error.code !== "nsfw_cancelled") message(ESC(error.message), "danger");
        return;
      }
    }
    button.disabled = true;
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.diagnoseApply, {
        project_id: option.value,
        negative_tags: latestCorrectionPlan.negative_tags || []
      });
      var applied = Number(data.applied || 0);
      window.Studio.toast(
        "success",
        applied > 0
          ? T("diagnose.correction_applied", "Negative tags added to the project: {count}.")
              .replace("{count}", String(applied))
          : T("diagnose.correction_already_present", "The project already contained those negative tags.")
      );
    } catch (error) {
      if (error && error.code !== "nsfw_gate_required") message(ESC(error.message), "danger");
    } finally {
      updateCorrectionApplyState();
    }
  }

  function renderReport(report) {
    window.Studio.savePageState("result", report);
    byId("diagnose-empty").classList.add("d-none");
    byId("diagnose-result").classList.remove("d-none");
    var preview = byId("diagnose-preview");
    if (preview && report.image_url) {
      preview.src = report.image_url;
      preview.setAttribute("data-gallery-src", report.image_url);
    }
    var summary = report.summary || {};
    var technical = report.technical || {};
    var badges = [];
    badges.push('<span class="badge text-bg-danger">' + ESC(T("diagnose.errors", "Errors")) + ": " + ESC(summary.errors || 0) + "</span>");
    badges.push('<span class="badge text-bg-warning">' + ESC(T("diagnose.warnings", "Warnings")) + ": " + ESC(summary.warnings || 0) + "</span>");
    badges.push('<span class="badge text-bg-info">' + ESC(T("diagnose.info", "Info")) + ": " + ESC(summary.info || 0) + "</span>");
    if (technical.format) badges.push('<span class="badge text-bg-secondary">' + ESC(technical.format) + "</span>");
    if (technical.width && technical.height) badges.push('<span class="badge text-bg-secondary">' + ESC(technical.width) + "×" + ESC(technical.height) + "</span>");
    if (report.file_size) badges.push('<span class="badge text-bg-secondary">' + ESC(window.Studio.formatBytes(report.file_size)) + "</span>");
    byId("diagnose-badges").innerHTML = badges.join("");
    renderFindings(report);
    renderHands(report.hands || null);
    renderAnatomy(report.anatomy || null);
    renderSemantic(report.semantic || null);
    renderCorrectionPlan(report.correction_plan || null);
    byId("diagnose-technical-pre").textContent = JSON.stringify(technical, null, 2);
    var settings = Object.assign({}, technical.a1111_settings || {}, technical.hint_settings || {});
    byId("diagnose-settings-pre").textContent = Object.keys(settings).length ? JSON.stringify(settings, null, 2) : "—";
  }

  function attachPreview() {
    var file = byId("diagnose-file").files[0];
    var wrap = byId("diagnose-preview-wrap");
    var preview = byId("diagnose-preview");
    if (!file) {
      wrap.classList.add("d-none");
      return;
    }
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = URL.createObjectURL(file);
    preview.src = objectUrl;
    preview.setAttribute("data-gallery-src", objectUrl);
    wrap.classList.remove("d-none");
    byId("diagnose-empty").classList.remove("d-none");
    byId("diagnose-result").classList.add("d-none");
    renderCorrectionPlan(null);
    window.Studio.clearPageState("result");
    message("");
  }

  async function run() {
    var fileInput = byId("diagnose-file");
    if (!fileInput.files || !fileInput.files.length) {
      message(ESC(T("diagnose.choose_image", "Choose an image first.")), "warning");
      return;
    }
    var form = new FormData();
    form.append("image", fileInput.files[0]);
    form.append("recipe", byId("diagnose-recipe").value || "");
    var semantic = byId("diagnose-semantic");
    if (semantic && semantic.checked) form.append("semantic", "1");
    var hands = byId("diagnose-hands");
    if (hands && hands.checked) form.append("hands", "1");
    var anatomy = byId("diagnose-anatomy");
    if (anatomy && anatomy.checked) form.append("anatomy", "1");
    var button = byId("run-diagnosis");
    button.disabled = true;
    message("");
    if (window.Swal) {
      Swal.fire({ title: ESC(T("diagnose.processing", "Analyzing image…")), allowOutsideClick: false, didOpen: function () { Swal.showLoading(); } });
    }
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.diagnose, form);
      renderReport(data.diagnosis || {});
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      if (window.Swal) Swal.close();
      button.disabled = false;
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var input = byId("diagnose-file");
    if (input) input.addEventListener("change", attachPreview);
    var button = byId("run-diagnosis");
    if (button) button.addEventListener("click", run);
    var projectSelect = byId("diagnose-project");
    if (projectSelect) projectSelect.addEventListener("change", updateCorrectionApplyState);
    var correctionResult = byId("diagnose-correction-result");
    if (correctionResult) {
      correctionResult.addEventListener("click", function (event) {
        var target = event.target.closest("[data-correction-action]");
        if (!target) return;
        var action = target.getAttribute("data-correction-action");
        if (action === "copy-negative") {
          copyCorrectionTags(
            (latestCorrectionPlan && latestCorrectionPlan.negative_tags) || [],
            T("diagnose.correction_copy_done", "Copied.")
          );
        } else if (action === "copy-positive") {
          copyCorrectionTags(
            (latestCorrectionPlan && latestCorrectionPlan.positive_tags) || [],
            T("diagnose.correction_copy_done", "Copied.")
          );
        } else if (action === "apply-negative") {
          applyCorrectionNegatives(target);
        }
      });
    }
    var preview = byId("diagnose-preview");
    if (preview) preview.addEventListener("click", function () {
      var src = preview.getAttribute("data-gallery-src") || preview.src;
      if (src) window.Studio.openGallery([{ src: src, caption: preview.alt || "" }], 0);
    });
    var savedReport = window.Studio.loadPageState("result");
    if (savedReport) renderReport(savedReport);
  });
})();
