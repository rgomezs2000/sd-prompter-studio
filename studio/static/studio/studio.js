/* SD Prompter Studio — shared browser helpers.
 * No frameworks, no build step; Bootstrap 5 + jQuery 3 from CDN.
 */
(function () {
  "use strict";

  function loadTranslations() {
    var node = document.getElementById("studio-i18n");
    if (!node) return {};
    try {
      return JSON.parse(node.textContent || "{}");
    } catch (error) {
      return {};
    }
  }

  var translations = loadTranslations();
  if (window.STUDIO) {
    window.STUDIO.translations = translations;
  }

  function t(key, fallback) {
    if (translations && Object.prototype.hasOwnProperty.call(translations, key)) {
      return translations[key];
    }
    return fallback === undefined ? key : fallback;
  }

  function escapeHtml(value) {
    return String(value === undefined || value === null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function getCookie(name) {
    var value = document.cookie ? document.cookie.split("; ") : [];
    for (var index = 0; index < value.length; index++) {
      var parts = value[index].split("=");
      if (decodeURIComponent(parts[0]) === name) {
        return decodeURIComponent(parts.slice(1).join("="));
      }
    }
    return "";
  }

  function toast(icon, title) {
    if (window.Swal) {
      Swal.fire({ toast: true, position: "top-end", icon: icon || "success", title: title || "", showConfirmButton: false, timer: 2600, timerProgressBar: true });
    }
  }

  function showError(message, title) {
    if (window.Swal) {
      Swal.fire({ icon: "error", title: title || t("common.error", "Error"), html: escapeHtml(message) });
    } else {
      window.alert(message);
    }
  }

  function showResponseError(response, data) {
    var message = (data && data.error) || ("HTTP " + response.status);
    if (data && data.code === "nsfw_gate_required") {
      ensureNsfwGate().then(function () {
        if (window.location) window.location.reload();
      }).catch(function () {});
      return;
    }
    showError(message);
  }

  async function apiFetch(method, url, body, options) {
    options = options || {};
    var headers = { "Accept": "application/json" };
    var init = { method: method || "GET", headers: headers, credentials: "same-origin" };
    if (method !== "GET" && method !== "HEAD") {
      headers["X-CSRFToken"] = getCookie("csrftoken");
    }
    if (body instanceof FormData) {
      init.body = body;
    } else if (body !== undefined && body !== null) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    var response = await fetch(url, init);
    var text = await response.text();
    var data = null;
    var gradioUnavailable = false;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (error) {
        var lowerText = text.toLowerCase();
        if (lowerText.indexOf("no interface is running") !== -1 && lowerText.indexOf("gradio.app/assets/gradio.svg") !== -1) {
          gradioUnavailable = true;
          data = { ok: false, error: t("common.gradio_tunnel_unavailable", "The public Gradio tunnel is no longer connected. Restart the notebook's start cell and open its new link.") };
        } else {
          data = { ok: false, error: text.slice(0, 500) };
        }
      }
    }
    if (gradioUnavailable) {
      var tunnelError = new Error(data.error);
      tunnelError.status = response.status;
      throw tunnelError;
    }
    if (!response.ok) {
      if (data && data.code === "nsfw_gate_required") {
        if (!options.suppressNsfwGate) {
          ensureNsfwGate().then(function () { window.location.reload(); }).catch(function () {});
        }
        throw Object.assign(new Error(data.error || "NSFW gate required"), { code: data.code, status: response.status, data: data, response: response });
      }
      var error = new Error((data && data.error) || ("HTTP " + response.status));
      error.status = response.status;
      error.code = data && data.code;
      error.data = data;
      throw error;
    }
    if (!options.raw) return data || {};
    return { data: data, response: response };
  }

  async function ensureNsfwGate() {
    if (window.STUDIO && window.STUDIO.nsfwAck) return true;
    if (!window.Swal) throw new Error("SweetAlert2 no está cargado.");
    var language = (window.STUDIO && window.STUDIO.language) || "es";
    var payload = await apiFetch("GET", (window.STUDIO.urls.nsfwDisclaimer || "/api/nsfw/disclaimer/") + "?language=" + encodeURIComponent(language));
    payload = payload.payload || payload;
    var risks = (payload.risks || []).map(function (risk) { return "<li>" + escapeHtml(risk) + "</li>"; }).join("");
    var html = (
      "<div class='text-start'>" +
      "<p>" + escapeHtml(payload.hard_rule || "") + "</p>" +
      "<ul class='swal-risk-list'>" + risks + "</ul>" +
      "<p class='small text-body-secondary'>" + escapeHtml(payload.legal || "") + "</p>" +
      "<div class='form-check mb-2'><input class='form-check-input' type='checkbox' id='nsfw-age-confirm'>" +
      "<label class='form-check-label' for='nsfw-age-confirm'>" + escapeHtml(payload.age_confirm || "I am of legal age.") + "</label></div>" +
      "<div class='form-check mb-2'><input class='form-check-input' type='checkbox' id='nsfw-risk-confirm'>" +
      "<label class='form-check-label' for='nsfw-risk-confirm'>" + escapeHtml(payload.risk_confirm || "I understand the risks.") + "</label></div>" +
      "</div>"
    );
    var result = await Swal.fire({
      title: escapeHtml(payload.title || "NSFW access"),
      icon: "warning",
      html: html,
      showCancelButton: true,
      confirmButtonText: escapeHtml(payload.accept || "Confirm and continue"),
      cancelButtonText: escapeHtml(payload.cancel || "Keep protections"),
      width: 720,
      focusConfirm: false,
      allowOutsideClick: false,
      preConfirm: function () {
        var age = document.getElementById("nsfw-age-confirm").checked;
        var risk = document.getElementById("nsfw-risk-confirm").checked;
        if (!age || !risk) {
          Swal.showValidationMessage(payload.age_confirm ? "Debes confirmar ambas declaraciones." : "Confirm both statements.");
          return false;
        }
        return true;
      }
    });
    if (!result.isConfirmed) {
      var cancelled = new Error("Age/risk confirmation cancelled.");
      cancelled.code = "nsfw_cancelled";
      throw cancelled;
    }
    await apiFetch("POST", window.STUDIO.urls.nsfwAck, { age_confirmed: true, risk_confirmed: true });
    window.STUDIO.nsfwAck = true;
    toast("success", payload.saved_ack || "NSFW acknowledgement accepted.");
    return true;
  }

  async function copyText(value) {
    value = String(value || "");
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(value);
      return true;
    }
    var textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (error) { ok = false; }
    document.body.removeChild(textarea);
    return ok;
  }

  async function pasteInto(element) {
    if (!element) return;
    try {
      if (navigator.clipboard && navigator.clipboard.readText) {
        var text = await navigator.clipboard.readText();
        element.value = text;
        element.dispatchEvent(new Event("input", { bubbles: true }));
      } else {
        throw new Error("El navegador no permite leer el portapapeles.");
      }
    } catch (error) {
      showError("No se pudo pegar automáticamente. Usa Ctrl+V sobre el campo. " + (error.message || ""));
    }
  }

  function downloadText(filename, content, mime) {
    var blob = new Blob([content || ""], { type: mime || "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function bindPromptTools(scope) {
    (scope || document).querySelectorAll("[data-clipboard-target]").forEach(function (button) {
      if (button.dataset.bound === "1") return;
      button.dataset.bound = "1";
      button.addEventListener("click", function () {
        var target = document.querySelector(button.dataset.clipboardTarget);
        if (!target) return;
        copyText(target.value).then(function () {
          toast("success", t("common.copy", "Copy"));
        });
      });
    });
    (scope || document).querySelectorAll("[data-select-target]").forEach(function (button) {
      if (button.dataset.bound === "1") return;
      button.dataset.bound = "1";
      button.addEventListener("click", function () {
        var target = document.querySelector(button.dataset.selectTarget);
        if (!target) return;
        target.focus();
        target.select();
      });
    });
    (scope || document).querySelectorAll("[data-paste-target]").forEach(function (button) {
      if (button.dataset.bound === "1") return;
      button.dataset.bound = "1";
      button.addEventListener("click", function () {
        pasteInto(document.querySelector(button.dataset.pasteTarget));
      });
    });
    (scope || document).querySelectorAll("[data-cut-target]").forEach(function (button) {
      if (button.dataset.bound === "1") return;
      button.dataset.bound = "1";
      button.addEventListener("click", function () {
        var target = document.querySelector(button.dataset.cutTarget);
        if (!target) return;
        target.focus();
        target.select();
        copyText(target.value).then(function () {
          target.value = "";
          target.dispatchEvent(new Event("input", { bubbles: true }));
        });
      });
    });
    (scope || document).querySelectorAll("[data-download-target]").forEach(function (button) {
      if (button.dataset.bound === "1") return;
      button.dataset.bound = "1";
      button.addEventListener("click", function () {
        var target = document.querySelector(button.dataset.downloadTarget);
        if (!target) return;
        downloadText(button.dataset.downloadName || "prompt.txt", target.value || "", button.dataset.downloadMime || "text/plain;charset=utf-8");
      });
    });
  }

  function labelDataTables() {
    document.querySelectorAll('select[id^="dt-length-"], .dt-length select, .dataTables_length select').forEach(function (select) {
      if (!select.getAttribute("aria-label")) {
        select.setAttribute("aria-label", t("common.dt_length", "Rows per page"));
      }
    });
    document.querySelectorAll('input[id^="dt-search-"], .dt-search input, .dataTables_filter input').forEach(function (input) {
      if (!input.getAttribute("aria-label")) {
        input.setAttribute("aria-label", t("common.search", "Search"));
      }
    });
  }

  function initDataTable(table, options) {
    if (!window.jQuery || !window.jQuery.fn || !window.jQuery.fn.DataTable) return null;
    var $table = window.jQuery(table);
    var api;
    if (!window.jQuery.fn.DataTable.isDataTable(table)) {
      api = $table.DataTable(Object.assign({
        responsive: false,
        pageLength: 10,
        lengthMenu: [5, 10, 25, 50, 100],
        order: [],
        language: {
          search: t("common.search", "Search") + ":",
          lengthMenu: "_MENU_",
          emptyTable: t("common.dt_empty", "No data available in table"),
          zeroRecords: t("common.dt_zero", "No matching records found"),
          info: t("common.dt_info", "Showing _START_ to _END_ of _TOTAL_ entries"),
          infoEmpty: t("common.dt_info_empty", "Showing 0 to 0 of 0 entries"),
          infoFiltered: t("common.dt_info_filtered", "(filtered from _MAX_ total entries)"),
          loadingRecords: t("common.dt_loading", "Loading…"),
          paginate: { first: "«", last: "»", next: "›", previous: "‹" },
          aria: {
            orderable: t("common.dt_orderable", "Activate to sort column"),
            orderableReverse: t("common.dt_orderable_reverse", "Activate to reverse sorting"),
            orderableRemove: t("common.dt_orderable_remove", "Activate to remove sorting"),
            paginate: {
              first: t("common.dt_first", "First page"),
              previous: t("common.dt_previous", "Previous page"),
              next: t("common.dt_next", "Next page"),
              last: t("common.dt_last", "Last page"),
              number: t("common.dt_page", "Page ")
            }
          }
        }
      }, options || {}));
    } else {
      api = $table.DataTable();
    }
    labelDataTables();
    return api;
  }

  if (window.jQuery) {
    window.jQuery(document).on("draw.dt", labelDataTables);
  }

  function formatBytes(value) {
    var bytes = Number(value || 0);
    if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
    var units = ["B", "KB", "MB", "GB", "TB"];
    var index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return (bytes / Math.pow(1024, index)).toFixed(index === 0 ? 0 : 1) + " " + units[index];
  }

  function formatDate(value) {
    if (!value) return "";
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString((window.STUDIO && window.STUDIO.language === "en") ? "en-US" : undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  function isTypingTarget(target) {
    if (!target) return false;
    var tag = String(target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return true;
    return Boolean(target.isContentEditable);
  }

  var pageStateWarningShown = false;

  function pageStateKey(kind) {
    return "studio:" + kind + ":" + window.location.pathname;
  }

  function warnPageStateStorage(error) {
    console.warn("Could not preserve this page's temporary state.", error);
    if (pageStateWarningShown) return;
    pageStateWarningShown = true;
    if (window.Studio && window.Studio.toast) {
      window.Studio.toast("warning", t("common.session_storage_error", "Temporary work could not be saved in this browser tab."));
    }
  }

  function savePageState(name, value) {
    try {
      window.sessionStorage.setItem(pageStateKey("page") + ":" + name, JSON.stringify(value));
      return true;
    } catch (error) {
      warnPageStateStorage(error);
      return false;
    }
  }

  function loadPageState(name) {
    try {
      var value = window.sessionStorage.getItem(pageStateKey("page") + ":" + name);
      return value === null ? null : JSON.parse(value);
    } catch (error) {
      warnPageStateStorage(error);
      return null;
    }
  }

  function clearPageState(name) {
    try {
      if (name) window.sessionStorage.removeItem(pageStateKey("page") + ":" + name);
      else {
        window.sessionStorage.removeItem(pageStateKey("form"));
        var prefix = pageStateKey("page") + ":";
        for (var index = window.sessionStorage.length - 1; index >= 0; index -= 1) {
          var key = window.sessionStorage.key(index);
          if (key && key.indexOf(prefix) === 0) window.sessionStorage.removeItem(key);
        }
      }
    } catch (error) {
      warnPageStateStorage(error);
    }
  }

  function persistedControls() {
    return Array.prototype.slice.call(document.querySelectorAll(
      "#main-content input[id], #main-content textarea[id], #main-content select[id]"
    )).filter(function (element) {
      var type = String(element.type || "").toLowerCase();
      return type !== "password" && type !== "file" && type !== "hidden" &&
        type !== "button" && type !== "submit" && type !== "reset" &&
        !element.hasAttribute("data-no-persist");
    });
  }

  function saveFormState() {
    var values = {};
    persistedControls().forEach(function (element) {
      var type = String(element.type || "").toLowerCase();
      if (type === "checkbox" || type === "radio") {
        values[element.id] = { type: type, value: element.value, checked: element.checked };
      } else if (element.multiple) {
        values[element.id] = { type: "multiple", value: Array.prototype.map.call(element.selectedOptions, function (option) { return option.value; }) };
      } else {
        values[element.id] = { type: type, value: element.value };
      }
    });
    try {
      window.sessionStorage.setItem(pageStateKey("form"), JSON.stringify(values));
    } catch (error) {
      warnPageStateStorage(error);
    }
  }

  function restoreFormState() {
    var values;
    try {
      values = JSON.parse(window.sessionStorage.getItem(pageStateKey("form")) || "{}");
    } catch (error) {
      warnPageStateStorage(error);
      return;
    }
    if (!values || typeof values !== "object" || Array.isArray(values)) return;
    persistedControls().forEach(function (element) {
      var saved = values[element.id];
      if (!saved || typeof saved !== "object") return;
      if (saved.type === "checkbox" || saved.type === "radio") {
        if (String(element.type).toLowerCase() === saved.type && String(element.value) === String(saved.value)) {
          element.checked = Boolean(saved.checked);
        }
      } else if (saved.type === "multiple" && element.multiple && Array.isArray(saved.value)) {
        Array.prototype.forEach.call(element.options, function (option) { option.selected = saved.value.indexOf(option.value) !== -1; });
      } else if (String(element.type || "").toLowerCase() === saved.type && saved.type !== "file") {
        element.value = saved.value == null ? "" : saved.value;
      }
    });
  }

  function openShortcuts() {
    var modalNode = document.getElementById("shortcuts-modal");
    if (!modalNode) return;
    if (window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(modalNode).show();
      return;
    }
    modalNode.classList.add("show");
    modalNode.style.display = "block";
    modalNode.removeAttribute("aria-hidden");
  }

  function enhanceModals() {
    document.querySelectorAll(".modal").forEach(function (modalNode) {
      modalNode.addEventListener("show.bs.modal", function (event) {
        modalNode._studioFocusReturn = event.relatedTarget || document.activeElement;
      });
      modalNode.addEventListener("shown.bs.modal", function () {
        var target = modalNode.querySelector("[autofocus]") || modalNode.querySelector("input:not([type=hidden]), select, textarea");
        if (target) target.focus();
      });
      modalNode.addEventListener("hidden.bs.modal", function (event) {
        var trigger = event.relatedTarget || modalNode._studioFocusReturn;
        modalNode._studioFocusReturn = null;
        if (trigger && typeof trigger.focus === "function" && document.contains(trigger)) trigger.focus();
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    restoreFormState();
    document.addEventListener("input", saveFormState);
    document.addEventListener("change", saveFormState);
    bindPromptTools(document);
    enhanceModals();
    var languageSelect = document.getElementById("language-select");
    if (languageSelect) {
      languageSelect.addEventListener("change", function () { languageSelect.form.submit(); });
    }
    var shortcutsButton = document.getElementById("open-shortcuts");
    if (shortcutsButton) shortcutsButton.addEventListener("click", openShortcuts);
    document.addEventListener("keydown", function (event) {
      if (event.key === "?" && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingTarget(event.target)) {
        event.preventDefault();
        openShortcuts();
      }
    });
    document.querySelectorAll("[data-open-nsfw-gate]").forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.preventDefault();
        ensureNsfwGate().then(function () {
          if (button.dataset.reload === "1") window.location.reload();
        }).catch(function () {});
      });
    });
  });

  /* PhotoSwipe 5 (CDN) lightbox with a SweetAlert2 fallback when the CDN
   * script is unavailable.  `items` is a list of {src, caption?, width?,
   * height?}; `index` is the zero-based slide to open first. */
  function openGallery(items, index) {
    var slides = (items || []).filter(function (item) { return item && item.src; });
    if (!slides.length) return;
    if (window.PhotoSwipe) {
      var dataSource = slides.map(function (item) {
        return {
          src: item.src,
          width: item.width || 1600,
          height: item.height || 1200,
          alt: item.caption || "",
          title: item.caption || ""
        };
      });
      var gallery = new window.PhotoSwipe({
        dataSource: dataSource,
        index: Math.max(0, Math.min(index || 0, dataSource.length - 1)),
        bgOpacity: 0.92,
        showHideAnimationType: "zoom"
      });
      gallery.init();
      return;
    }
    if (window.Swal) {
      var first = slides[0];
      Swal.fire({
        imageUrl: first.src,
        imageAlt: first.caption || "preview",
        title: slides.length > 1 ? t("gallery.more", "Use the arrows in the gallery view for more images.") : undefined,
        text: first.caption || undefined,
        showConfirmButton: false,
        showCloseButton: true,
        width: 860
      });
    }
  }

  function initPhotoswipe() {
    if (!window.PhotoSwipe || !window.PhotoSwipeLightbox) return false;
    try {
      var lightbox = new window.PhotoSwipeLightbox({
        gallerySelector: "body",
        childSelector: "a[data-pswp-src]",
        pswpModule: window.PhotoSwipe,
        bgOpacity: 0.92,
        showHideAnimationType: "zoom"
      });
      lightbox.init();
      return true;
    } catch (error) {
      return false;
    }
  }

  window.Studio = {
    t: t,
    escapeHtml: escapeHtml,
    apiFetch: apiFetch,
    ensureNsfwGate: ensureNsfwGate,
    showResponseError: showResponseError,
    showError: showError,
    toast: toast,
    copyText: copyText,
    pasteInto: pasteInto,
    downloadText: downloadText,
    bindPromptTools: bindPromptTools,
    initDataTable: initDataTable,
    labelDataTables: labelDataTables,
    formatBytes: formatBytes,
    formatDate: formatDate,
    getCookie: getCookie,
    savePageState: savePageState,
    loadPageState: loadPageState,
    clearPageState: clearPageState,
    saveFormState: saveFormState,
    restoreFormState: restoreFormState,
    openGallery: openGallery,
    photoswipeReady: false
  };

  window.Studio.photoswipeReady = initPhotoswipe();
})();
