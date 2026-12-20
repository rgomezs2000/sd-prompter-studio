(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var objectUrl = null;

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
    var target = byId("diagnose-semantic");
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
        '<div class="finding-title"><span class="badge text-bg-secondary me-1">' + ESC(severity) + "</span>" + ESC(item.title || item.code || "") + "</div>" +
        '<div class="finding-detail mt-1">' + ESC(item.detail || "") + "</div></div>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("diagnose.semantic_empty", "No semantic findings.")) + "</span>";
    target.innerHTML = html;
  }

  function renderReport(report) {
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
    renderSemantic(report.semantic || null);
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
    var preview = byId("diagnose-preview");
    if (preview) preview.addEventListener("click", function () {
      var src = preview.getAttribute("data-gallery-src") || preview.src;
      if (src) window.Studio.openGallery([{ src: src, caption: preview.alt || "" }], 0);
    });
  });
})();
