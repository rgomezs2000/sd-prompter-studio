(function () {
  "use strict";

  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var currentResult = null;
  var previewUrl = null;
  var controls = [];

  function byId(id) { return document.getElementById(id); }

  function notifyError(title, text) {
    if (window.Swal) {
      Swal.fire({ icon: "error", title: title, text: text || "" });
    } else {
      window.alert(title + (text ? "\n" + text : ""));
    }
  }

  function setBusy(button, busy) {
    if (!button) return;
    button.disabled = Boolean(busy);
    if (busy) {
      button.dataset.originalHtml = button.innerHTML;
      button.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>' + ESC(T("reference.analyzing", "Analyzing reference…"));
    } else if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
  }

  function setResultVisible(visible) {
    var empty = byId("reference-empty");
    var result = byId("reference-result");
    if (empty) empty.classList.toggle("d-none", visible);
    if (result) result.classList.toggle("d-none", !visible);
  }

  function sourceBadgeLabel(sources) {
    var labels = [];
    (sources || []).forEach(function (source) {
      var label = source === "external" ? T("reference.source_external_short", "VLM") : T("reference.source_heuristic", "heuristic");
      if (labels.indexOf(label) === -1) labels.push(label);
    });
    return labels.join(" · ");
  }

  function metricChip(text) {
    return '<span class="badge text-bg-secondary">' + ESC(text) + "</span>";
  }

  function renderMetrics(metrics) {
    var target = byId("reference-metrics");
    if (!target) return;
    target.innerHTML = "";
    if (!metrics) return;
    var orientation = T("reference.orientation", "Orientation") + ": " + metrics.orientation;
    target.innerHTML = [
      metricChip(metrics.width + "×" + metrics.height),
      metricChip(orientation),
      metricChip("L " + Number(metrics.luminance || 0).toFixed(0)),
      metricChip("C " + Number(metrics.contrast || 0).toFixed(0)),
      metricChip("S " + Number(metrics.saturation || 0).toFixed(0)),
      metricChip("ΔR-B " + Number(metrics.warmth || 0).toFixed(0))
    ].join("");
  }

  function mergeSuggestions(result) {
    var merged = {};
    function add(item, source) {
      if (!item || !item.option_id) return;
      if (!merged[item.option_id]) {
        merged[item.option_id] = {
          option_id: item.option_id,
          label: item.label || item.option_id,
          category_label: item.category_label || item.category || "",
          confidence: Number(item.confidence || 0),
          reason: item.reason || "",
          sources: [source]
        };
      } else {
        var current = merged[item.option_id];
        if (current.sources.indexOf(source) === -1) current.sources.push(source);
        if (Number(item.confidence || 0) > current.confidence) {
          current.confidence = Number(item.confidence || 0);
          current.reason = item.reason || current.reason;
        }
      }
    }
    (((result || {}).heuristics || {}).suggestions || []).forEach(function (item) { add(item, "heuristic"); });
    (((result || {}).semantic || {}).suggestions || []).forEach(function (item) { add(item, "external"); });
    return Object.keys(merged).map(function (id) { return merged[id]; });
  }

  function renderControls(result) {
    var target = byId("reference-controls");
    var noControls = byId("reference-no-controls");
    controls = mergeSuggestions(result);
    if (!target) return;
    target.innerHTML = controls.map(function (item) {
      var confidence = Math.round(Number(item.confidence || 0) * 100);
      return '<label class="form-check border rounded p-2 mb-0 reference-control">' +
        '<input class="form-check-input" type="checkbox" data-option-id="' + ESC(item.option_id) + '" checked>' +
        '<span class="form-check-label d-block">' +
        '<span class="d-flex flex-wrap align-items-center gap-1">' +
        '<span class="fw-semibold">' + ESC(item.label) + "</span>" +
        '<span class="badge text-bg-secondary">' + ESC(item.category_label) + "</span>" +
        '<span class="badge text-bg-info">' + ESC(sourceBadgeLabel(item.sources)) + "</span>" +
        '<span class="badge text-bg-dark">' + confidence + "% " + ESC(T("reference.confidence", "confidence")) + "</span>" +
        "</span>" +
        '<span class="d-block small text-body-secondary mt-1">' + ESC(item.reason) + "</span>" +
        "</span></label>";
    }).join("");
    if (noControls) noControls.classList.toggle("d-none", controls.length > 0);
    var selectedIds = window.Studio.loadPageState("selected-controls");
    if (Array.isArray(selectedIds)) {
      target.querySelectorAll("input[data-option-id]").forEach(function (input) {
        input.checked = selectedIds.indexOf(input.dataset.optionId) !== -1;
      });
    }
    var toggle = byId("reference-toggle-controls");
    if (toggle) {
      toggle.classList.toggle("d-none", controls.length === 0);
      toggle.textContent = T("reference.select_all", "Select all");
    }
  }

  function renderAnalysis(data, file) {
    if (file && file.name) data.source_filename = file.name;
    currentResult = data;
    window.Studio.savePageState("result", data);
    var semantic = data.semantic || {};
    var heuristics = data.heuristics || {};
    setResultVisible(true);
    var sourceBadge = byId("reference-source-badge");
    if (sourceBadge) {
      sourceBadge.textContent = semantic.requested && !semantic.error
        ? T("reference.source_both", "Local + external")
        : T("reference.source_local", "Local analysis");
    }
    var filename = byId("reference-result-filename");
    if (filename) filename.textContent = file && file.name ? file.name : (data.source_filename || "");
    renderMetrics(heuristics.metrics || {});
    var captionBox = byId("reference-caption-box");
    var caption = byId("reference-caption");
    if (semantic.caption) {
      captionBox.classList.remove("d-none");
      caption.textContent = semantic.caption;
    } else {
      captionBox.classList.add("d-none");
      caption.textContent = "";
    }
    var warning = byId("reference-semantic-warning");
    if (warning) {
      if (semantic.error) {
        warning.textContent = T("reference.semantic_error", "External analysis did not finish:") + " " + semantic.error;
        warning.classList.remove("d-none");
      } else {
        warning.textContent = "";
        warning.classList.add("d-none");
      }
    }
    renderControls(data);
    var tags = byId("reference-tags");
    if (tags) tags.value = (semantic.tags || []).join(", ");
  }

  async function analyze(useExternal) {
    var input = byId("reference-file");
    if (!input || !input.files || !input.files.length) {
      notifyError(T("reference.image_required", "Choose an image first."));
      return;
    }
    var file = input.files[0];
    var localButton = byId("analyze-local");
    var externalButton = byId("analyze-external");
    var busyButton = useExternal ? externalButton : localButton;
    setBusy(busyButton, true);
    if (localButton) localButton.disabled = true;
    if (externalButton) externalButton.disabled = true;
    var sourceBadge = byId("reference-source-badge");
    if (sourceBadge) sourceBadge.textContent = T("reference.analyzing", "Analyzing reference…");
    try {
      var form = new FormData();
      form.append("image", file);
      form.append("use_external", useExternal ? "1" : "0");
      var crop = cropString();
      if (crop) form.append("crop", crop);
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.referenceAnalyze, form);
      renderAnalysis(data, file);
    } catch (error) {
      if (sourceBadge) sourceBadge.textContent = T("reference.no_analysis", "No analysis");
      notifyError(T("reference.analysis_error", "Could not analyze the image."), error.message);
    } finally {
      setBusy(localButton, false);
      setBusy(externalButton, false);
      if (localButton) localButton.disabled = false;
      if (externalButton) externalButton.disabled = !(window.STUDIO && window.STUDIO.visionConfigured);
    }
  }

  function updateToggleLabel() {
    var toggle = byId("reference-toggle-controls");
    if (!toggle) return;
    var inputs = document.querySelectorAll("#reference-controls input[data-option-id]");
    var checkedCount = Array.prototype.filter.call(inputs, function (input) { return input.checked; }).length;
    toggle.textContent = checkedCount === inputs.length ? T("reference.select_none", "Select none") : T("reference.select_all", "Select all");
  }

  function toggleControls() {
    var inputs = document.querySelectorAll("#reference-controls input[data-option-id]");
    var allChecked = inputs.length > 0 && Array.prototype.every.call(inputs, function (input) { return input.checked; });
    Array.prototype.forEach.call(inputs, function (input) { input.checked = !allChecked; });
    updateToggleLabel();
  }

  async function applySuggestions() {
    var projectSelect = byId("reference-project");
    var projectId = projectSelect ? projectSelect.value : "";
    if (!projectId) {
      notifyError(T("reference.project_required", "Choose a project before applying suggestions."));
      return;
    }
    var optionIds = [];
    document.querySelectorAll("#reference-controls input[data-option-id]:checked").forEach(function (input) {
      optionIds.push(input.dataset.optionId);
    });
    var tags = (byId("reference-tags").value || "").split(/[,\n]/).map(function (part) { return part.trim(); }).filter(Boolean);
    if (optionIds.length === 0 && tags.length === 0) {
      notifyError(T("reference.no_changes", "Select a project, a control or a tag first."));
      return;
    }
    var selectedOption = projectSelect.options[projectSelect.selectedIndex];
    if (selectedOption && selectedOption.dataset.contentMode === "nsfw") {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
    }
    var button = byId("apply-reference");
    setBusy(button, true);
    try {
      await window.Studio.apiFetch("POST", window.STUDIO.urls.referenceApply, {
        project_id: projectId,
        option_ids: optionIds,
        raw_tags: tags
      });
      if (window.Swal) {
        var result = await Swal.fire({
          icon: "success",
          title: T("reference.apply_success", "Suggestions applied."),
          text: T("reference.apply_note", "Suggestion acceptance is explicit; nothing is applied automatically."),
          showCancelButton: true,
          confirmButtonText: T("reference.open_project", "Open project"),
          cancelButtonText: T("reference.stay_here", "Stay here")
        });
        if (result.isConfirmed) {
          window.location.href = "/projects/" + encodeURIComponent(projectId) + "/";
        }
      } else {
        window.alert(T("reference.apply_success", "Suggestions applied."));
      }
    } catch (error) {
      notifyError(T("reference.apply_error", "Could not apply the suggestions."), error.message);
    } finally {
      setBusy(button, false);
    }
  }

  function resetResultState() {
    currentResult = null;
    controls = [];
    setResultVisible(false);
    var sourceBadge = byId("reference-source-badge");
    if (sourceBadge) sourceBadge.textContent = T("reference.no_analysis", "No analysis");
    var warning = byId("reference-semantic-warning");
    if (warning) {
      warning.classList.add("d-none");
      warning.textContent = "";
    }
    var tags = byId("reference-tags");
    if (tags) tags.value = "";
    var controlsTarget = byId("reference-controls");
    if (controlsTarget) controlsTarget.innerHTML = "";
    var captionBox = byId("reference-caption-box");
    if (captionBox) captionBox.classList.add("d-none");
    var filename = byId("reference-result-filename");
    if (filename) filename.textContent = "—";
  }

  function clearAnalysis() {
    resetResultState();
    window.Studio.clearPageState();
    window.Studio.saveFormState();
    clearCropRect();
    clearGuideOverlay();
    var input = byId("reference-file");
    if (input) input.value = "";
    var preview = byId("reference-preview-img");
    var wrap = byId("reference-preview-wrap");
    if (previewUrl) {
      window.URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    if (preview) preview.src = "";
    if (wrap) wrap.classList.add("d-none");
  }

  function onFileChange(event) {
    var file = event.target.files && event.target.files[0];
    if (previewUrl) {
      window.URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    resetResultState();
    window.Studio.clearPageState("result");
    window.Studio.clearPageState("selected-controls");
    window.Studio.saveFormState();
    clearCropRect();
    clearGuideOverlay();
    if (!file) {
      var oldPreview = byId("reference-preview-img");
      var oldWrap = byId("reference-preview-wrap");
      if (oldPreview) oldPreview.src = "";
      if (oldWrap) oldWrap.classList.add("d-none");
      return;
    }
    previewUrl = window.URL.createObjectURL(file);
    var preview = byId("reference-preview-img");
    var wrap = byId("reference-preview-wrap");
    if (preview) preview.src = previewUrl;
    if (wrap) wrap.classList.remove("d-none");
  }

  // ---------------------------------------------------------------------
  // Guided crop (create / move / resize) over the reference preview
  // ---------------------------------------------------------------------

  var cropRect = null;
  var cropDrag = null;
  var suppressGalleryClick = false;

  function imageDisplayRect() {
    var img = byId("reference-preview-img");
    if (!img) return null;
    return img.getBoundingClientRect();
  }

  function cropPosition(event) {
    var rect = imageDisplayRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    var clientX = event.clientX;
    var clientY = event.clientY;
    if (event.touches && event.touches.length) {
      clientX = event.touches[0].clientX;
      clientY = event.touches[0].clientY;
    }
    var nx = (clientX - rect.left) / rect.width;
    var ny = (clientY - rect.top) / rect.height;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) return null;
    return { nx: nx, ny: ny };
  }

  function clampCropRect(rect) {
    var result = { x: rect.x, y: rect.y, w: rect.w, h: rect.h };
    result.x = Math.max(0, Math.min(result.x, 0.98));
    result.y = Math.max(0, Math.min(result.y, 0.98));
    result.w = Math.max(0.02, Math.min(result.w, 1 - result.x));
    result.h = Math.max(0.02, Math.min(result.h, 1 - result.y));
    return result;
  }

  function updateCropBox() {
    var box = byId("reference-crop-box");
    var info = byId("reference-crop-info");
    var analyzeCrop = byId("analyze-crop");
    var clearCrop = byId("clear-crop");
    if (!cropRect) {
      if (box) box.classList.add("d-none");
      if (info) info.classList.add("d-none");
      if (analyzeCrop) analyzeCrop.classList.add("d-none");
      if (clearCrop) clearCrop.classList.add("d-none");
      return;
    }
    var rect = imageDisplayRect();
    if (!rect) return;
    var r = cropRect;
    if (box) {
      box.classList.remove("d-none");
      box.style.left = Math.round(r.x * rect.width) + "px";
      box.style.top = Math.round(r.y * rect.height) + "px";
      box.style.width = Math.round(r.w * rect.width) + "px";
      box.style.height = Math.round(r.h * rect.height) + "px";
    }
    if (info) {
      info.classList.remove("d-none");
      info.textContent = Math.round(r.x * 100) + "," + Math.round(r.y * 100) + "% · " + Math.round(r.w * 100) + "×" + Math.round(r.h * 100) + "%";
    }
    if (analyzeCrop) analyzeCrop.classList.remove("d-none");
    if (clearCrop) clearCrop.classList.remove("d-none");
  }

  function clearCropRect() {
    cropRect = null;
    cropDrag = null;
    updateCropBox();
  }

  function cropString() {
    if (!cropRect) return "";
    return [cropRect.x, cropRect.y, cropRect.w, cropRect.h]
      .map(function (value) { return Math.round(value * 10000) / 10000; })
      .join(",");
  }

  function onStagePointerDown(event) {
    var stage = byId("reference-preview-stage");
    if (!stage) return;
    var pos = cropPosition(event);
    if (!pos) return;
    var rect = imageDisplayRect();
    var mode = "create";
    if (cropRect && rect) {
      var px = pos.nx * rect.width;
      var py = pos.ny * rect.height;
      var handleX = (cropRect.x + cropRect.w) * rect.width;
      var handleY = (cropRect.y + cropRect.h) * rect.height;
      if (Math.abs(px - handleX) <= 16 && Math.abs(py - handleY) <= 16) {
        mode = "resize";
      } else if (pos.nx >= cropRect.x && pos.nx <= cropRect.x + cropRect.w && pos.ny >= cropRect.y && pos.ny <= cropRect.y + cropRect.h) {
        mode = "move";
      }
    }
    cropDrag = { mode: mode, startX: pos.nx, startY: pos.ny, rect0: cropRect ? { x: cropRect.x, y: cropRect.y, w: cropRect.w, h: cropRect.h } : null };
    if (stage.setPointerCapture && event.pointerId !== undefined) {
      try { stage.setPointerCapture(event.pointerId); } catch (error) { /* ignored */ }
    }
    suppressGalleryClick = true;
    event.preventDefault();
    event.stopPropagation();
  }

  function onStagePointerMove(event) {
    if (!cropDrag) return;
    var pos = cropPosition(event);
    if (!pos) return;
    if (cropDrag.mode === "create") {
      var x = Math.min(cropDrag.startX, pos.nx);
      var y = Math.min(cropDrag.startY, pos.ny);
      cropRect = clampCropRect({ x: x, y: y, w: Math.abs(pos.nx - cropDrag.startX), h: Math.abs(pos.ny - cropDrag.startY) });
    } else if (cropDrag.mode === "move") {
      cropRect = clampCropRect({
        x: cropDrag.rect0.x + (pos.nx - cropDrag.startX),
        y: cropDrag.rect0.y + (pos.ny - cropDrag.startY),
        w: cropDrag.rect0.w,
        h: cropDrag.rect0.h
      });
    } else {
      cropRect = clampCropRect({ x: cropDrag.rect0.x, y: cropDrag.rect0.y, w: pos.nx - cropDrag.rect0.x, h: pos.ny - cropDrag.rect0.y });
    }
    updateCropBox();
    event.preventDefault();
  }

  function onStagePointerUp(event) {
    if (!cropDrag) return;
    cropDrag = null;
    updateCropBox();
    event.preventDefault();
  }

  // ---------------------------------------------------------------------
  // Guide layers (edge map always available; depth/pose need extras)
  // ---------------------------------------------------------------------

  var guideUrl = null;

  function clearGuideOverlay() {
    if (guideUrl) {
      window.URL.revokeObjectURL(guideUrl);
      guideUrl = null;
    }
    var overlay = byId("reference-guide-overlay");
    if (overlay) {
      overlay.src = "";
      overlay.classList.add("d-none");
    }
    var controls = byId("reference-guide-controls");
    if (controls) controls.classList.add("d-none");
  }

  function applyGuideVisibility() {
    var overlay = byId("reference-guide-overlay");
    var show = byId("reference-guide-show");
    var opacity = byId("reference-guide-opacity");
    if (!overlay || !overlay.src) return;
    overlay.classList.toggle("d-none", !(show && show.checked));
    if (opacity) overlay.style.opacity = String(Number(opacity.value || 60) / 100);
  }

  async function runGuide(kind) {
    var input = byId("reference-file");
    if (!input || !input.files || !input.files.length) {
      notifyError(T("reference.image_required", "Choose an image first."));
      return;
    }
    var button = byId("guide-" + kind);
    setBusy(button, true);
    try {
      var form = new FormData();
      form.append("image", input.files[0]);
      form.append("kind", kind);
      var response = await fetch(window.STUDIO.urls.referenceGuides, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": window.Studio.getCookie("csrftoken") },
        body: form
      });
      if (!response.ok) {
        var data = {};
        try { data = await response.json(); } catch (error) { data = {}; }
        throw new Error(data.error || ("HTTP " + response.status));
      }
      var blob = await response.blob();
      clearGuideOverlay();
      guideUrl = URL.createObjectURL(blob);
      var overlay = byId("reference-guide-overlay");
      if (overlay) {
        overlay.src = guideUrl;
        overlay.classList.remove("d-none");
      }
      var controls = byId("reference-guide-controls");
      if (controls) controls.classList.remove("d-none");
      applyGuideVisibility();
    } catch (error) {
      notifyError(T("reference.guide_error", "Could not generate the guide layer."), error.message);
    } finally {
      setBusy(button, false);
    }
  }

  async function loadGuideAvailability() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.referenceGuidesAvailability);
      var byKind = {};
      (data.guides || []).forEach(function (guide) { byKind[guide.kind] = guide; });
      [["depth", "guide-depth"], ["pose", "guide-pose"]].forEach(function (entry) {
        var button = byId(entry[1]);
        var guide = byKind[entry[0]];
        if (!button || !guide) return;
        button.disabled = !guide.available;
        if (!guide.available) button.title = guide.reason || "";
      });
      var status = byId("reference-guide-availability");
      if (status) {
        status.textContent = T("reference.guide_availability", "Edge map is generated locally; depth and pose require the optional extras (see requirements-extra.txt).");
      }
    } catch (error) {
      // Availability panel simply stays in its default state.
    }
  }

  async function loadTaggerAvailability() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.referenceTaggerAvailability);
      var button = byId("tagger-local");
      var status = byId("reference-tagger-status");
      if (button) {
        button.disabled = !data.available;
        if (!data.available) button.title = data.reason || "";
      }
      if (status) {
        status.textContent = data.available ? "" : (data.reason || T("reference.tagger_availability", "Optional: requires onnxruntime and a tagger model (see requirements-extra.txt)."));
      }
    } catch (error) {
      // Availability stays in its default (disabled) state.
    }
  }

  async function runTagger() {
    var input = byId("reference-file");
    if (!input || !input.files || !input.files.length) {
      notifyError(T("reference.image_required", "Choose an image first."));
      return;
    }
    var button = byId("tagger-local");
    setBusy(button, true);
    try {
      var form = new FormData();
      form.append("image", input.files[0]);
      var projectSelect = byId("reference-project");
      var profile = "";
      if (projectSelect && projectSelect.value) {
        var selectedOption = projectSelect.options[projectSelect.selectedIndex];
        profile = selectedOption ? (selectedOption.getAttribute("data-profile") || "") : "";
        form.append("project", projectSelect.value);
      }
      form.append("profile", profile);
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.referenceTagger, form);
      var tags = data.prompt_tags || data.tags || [];
      var area = byId("reference-tags");
      if (area && tags.length) {
        var existing = (area.value || "").split(/[,\n]/).map(function (part) { return part.trim(); }).filter(Boolean);
        tags.forEach(function (tag) {
          var clean = String(tag).trim();
          if (clean && existing.indexOf(clean) === -1) {
            existing.push(clean);
          }
        });
        area.value = existing.join(", ");
      }
      if (data.profile && !data.profile.tag_bank_compatible) {
        window.Studio.toast(
          "warning",
          T("reference.tagger_nl_warning", "The selected project uses natural language; tagger tags are added as plain phrases.")
        );
      }
      window.Studio.toast("success", T("reference.tagger_tags_added", "Tags added from the local tagger."));
    } catch (error) {
      notifyError(T("reference.tagger_error", "Could not run the local tagger."), error.message);
    } finally {
      setBusy(button, false);
    }
  }

  function setup() {
    var fileInput = byId("reference-file");
    if (fileInput) fileInput.addEventListener("change", onFileChange);
    var local = byId("analyze-local");
    if (local) local.addEventListener("click", function () { analyze(false); });
    var external = byId("analyze-external");
    if (external) external.addEventListener("click", function () { analyze(true); });
    var tagger = byId("tagger-local");
    if (tagger) tagger.addEventListener("click", runTagger);
    loadTaggerAvailability();
    var edges = byId("guide-edges");
    if (edges) edges.addEventListener("click", function () { runGuide("edges"); });
    var depth = byId("guide-depth");
    if (depth) depth.addEventListener("click", function () { runGuide("depth"); });
    var pose = byId("guide-pose");
    if (pose) pose.addEventListener("click", function () { runGuide("pose"); });
    var guideShow = byId("reference-guide-show");
    if (guideShow) guideShow.addEventListener("change", applyGuideVisibility);
    var guideOpacity = byId("reference-guide-opacity");
    if (guideOpacity) guideOpacity.addEventListener("input", applyGuideVisibility);
    loadGuideAvailability();
    var analyzeCrop = byId("analyze-crop");
    if (analyzeCrop) analyzeCrop.addEventListener("click", function () { analyze(false); });
    var clearCrop = byId("clear-crop");
    if (clearCrop) clearCrop.addEventListener("click", clearCropRect);
    var stage = byId("reference-preview-stage");
    if (stage) {
      stage.addEventListener("pointerdown", onStagePointerDown);
      stage.addEventListener("pointermove", onStagePointerMove);
      stage.addEventListener("pointerup", onStagePointerUp);
      stage.addEventListener("pointercancel", onStagePointerUp);
    }
    window.addEventListener("resize", updateCropBox);
    var applyButton = byId("apply-reference");
    if (applyButton) applyButton.addEventListener("click", applySuggestions);
    var clearButton = byId("clear-reference");
    if (clearButton) clearButton.addEventListener("click", clearAnalysis);
    var preview = byId("reference-preview-img");
    if (preview) preview.addEventListener("click", function () {
      if (suppressGalleryClick) {
        suppressGalleryClick = false;
        return;
      }
      if (cropRect) return;
      if (preview.src) window.Studio.openGallery([{ src: preview.src, caption: preview.alt || "" }], 0);
    });
    var toggle = byId("reference-toggle-controls");
    if (toggle) toggle.addEventListener("click", toggleControls);
    var controlsTarget = byId("reference-controls");
    if (controlsTarget) controlsTarget.addEventListener("change", function () {
      updateToggleLabel();
      window.Studio.savePageState("selected-controls", Array.prototype.map.call(
        document.querySelectorAll("#reference-controls input[data-option-id]:checked"),
        function (input) { return input.dataset.optionId; }
      ));
    });
    if (external) external.disabled = !(window.STUDIO && window.STUDIO.visionConfigured);
    var savedResult = window.Studio.loadPageState("result");
    if (savedResult) {
      renderAnalysis(savedResult, null);
      window.Studio.restoreFormState();
    } else {
      setResultVisible(false);
    }
  }

  document.addEventListener("DOMContentLoaded", setup);
})();
