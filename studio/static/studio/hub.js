(function () {
  "use strict";
  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };
  var table = null;
  var assetMap = {};
  var previousQueueStatuses = {};
  var profileAssetId = null;
  var OVERRIDE_FIELDS = [
    { key: "dialect", labelKey: "project.profile_overrides_dialect", kind: "string" },
    { key: "token_limit", labelKey: "project.profile_overrides_token_limit", kind: "int" },
    { key: "quality_tags", labelKey: "project.profile_overrides_quality_tags", kind: "tags" },
    { key: "negative_defaults", labelKey: "project.profile_overrides_negative_defaults", kind: "tags" },
    { key: "nl_quality", labelKey: "project.profile_overrides_nl_quality", kind: "string" },
    { key: "artist_prefix", labelKey: "project.profile_overrides_artist_prefix", kind: "string" },
    { key: "weight_min", labelKey: "project.profile_overrides_weight_min", kind: "float" },
    { key: "weight_max", labelKey: "project.profile_overrides_weight_max", kind: "float" }
  ];

  function byId(id) { return document.getElementById(id); }

  function message(html, type) {
    var target = byId("hub-message");
    if (target) target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function searchMessage(html, type) {
    var target = byId("provider-search-message");
    if (target) target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function renderPreviewCell(data, type, row) {
    var flags = row.content_flags || [];
    var adult = flags.indexOf("nsfw") !== -1 || flags.indexOf("adult") !== -1;
    if (row.preview && (!adult || window.STUDIO.nsfwAck)) {
      return '<img class="asset-preview' + (adult && window.STUDIO.blurThumbnails ? " blurred" : "") + '" src="/api/assets/' + encodeURIComponent(row.id) + '/preview/" alt="">';
    }
    return '<span class="asset-preview"><i class="bi ' + (adult && row.preview ? "bi-lock" : "bi-box") + '"></i></span>';
  }

  function renderNameCell(data, type, row) {
    var flags = row.content_flags || [];
    var adult = flags.indexOf("nsfw") !== -1 || flags.indexOf("adult") !== -1;
    var profileOverrideCount = row.profile_overrides ? Object.keys(row.profile_overrides).length : 0;
    var branchBadge = row.prediction_variant === "vpred"
      ? ' <span class="badge text-bg-warning" title="' + ESC(T("hub.branch_vpred_badge", "NoobAI v-pred")) + '">v-pred</span>'
      : (row.prediction_variant === "epsilon"
        ? ' <span class="badge text-bg-info" title="' + ESC(T("hub.branch_epsilon_badge", "NoobAI epsilon")) + '">ε</span>'
        : "");
    var recommendedBadge = row.recommended_profile
      ? ' <span class="badge text-bg-secondary" title="' + ESC(T("hub.profile_suggested_badge", "Recommended profile")) + '">' + ESC(row.recommended_profile) + "</span>"
      : "";
    return '<div class="asset-name">' + ESC(row.name || row.filename || "") +
      (profileOverrideCount && row.type === "checkpoint" ? ' <span class="badge text-bg-info">' + ESC(T("hub.profile_overrides_badge", "Profile")) + "</span>" : "") +
      branchBadge +
      recommendedBadge +
      "</div>" +
      (adult && window.STUDIO.showContentFlags ? '<span class="badge text-bg-danger">' + ESC(T("hub.adult_badge", "Adult")) + "</span> " : "") +
      '<div class="asset-meta">' + ESC((row.sha256 || "").slice(0, 12)) + "</div>";
  }

  function renderTypeCell(data) {
    return "<code>" + ESC(data || "") + "</code>";
  }

  function renderSizeCell(data) {
    return ESC(window.Studio.formatBytes(data));
  }

  function renderLicenseCell(data) {
    return ESC(data || "—");
  }

  function renderActionsCell(data, type, row) {
    var flags = row.content_flags || [];
    var adult = flags.indexOf("nsfw") !== -1 || flags.indexOf("adult") !== -1;
    return '<div class="text-end text-nowrap">' +
      (row.type === "checkpoint" ? '<button class="btn btn-sm btn-outline-info" type="button" data-profile-asset="' + ESC(row.id) + '" title="' + ESC(T("hub.checkpoint_profile", "Checkpoint profile")) + '"><i class="bi bi-sliders2"></i></button> ' : "") +
      (row.preview ? '<button class="btn btn-sm btn-outline-secondary" type="button" data-preview-asset="' + ESC(row.id) + '" title="' + ESC(row.name || "") + '"><i class="bi ' + (adult && !window.STUDIO.nsfwAck ? "bi-shield-lock" : "bi-eye") + '"></i></button> ' : "") +
      '<button class="btn btn-sm btn-outline-danger" type="button" data-delete-asset="' + ESC(row.id) + '"><i class="bi bi-trash"></i></button>' +
      "</div>";
  }

  function initAssetsTable() {
    var jq = window.jQuery;
    if (!jq || !jq.fn || !jq.fn.DataTable) return;
    if (jq.fn.DataTable.isDataTable("#assets-table")) {
      table.ajax.reload(null, false);
      return;
    }
    table = jq("#assets-table").DataTable({
      serverSide: true,
      processing: true,
      ajax: {
        url: window.STUDIO.urls.assets,
        dataSrc: function (payload) {
          (payload.data || []).forEach(function (asset) { assetMap[asset.id] = asset; });
          var count = payload.recordsTotal;
          var countEl = byId("asset-count");
          if (countEl) countEl.textContent = String(count);
          var empty = byId("assets-empty");
          if (empty) empty.classList.toggle("d-none", count > 0);
          return payload.data || [];
        },
        error: function () {
          var empty = byId("assets-empty");
          if (empty) empty.classList.remove("d-none");
          message(ESC(T("hub.catalog_load_error", "The catalog could not be loaded.")), "danger");
        }
      },
      order: [[1, "asc"]],
      pageLength: 10,
      lengthMenu: [5, 10, 25, 50],
      columns: [
        { data: "id", orderable: false, render: renderPreviewCell },
        { data: "name", render: renderNameCell },
        { data: "type", render: renderTypeCell },
        { data: "size", render: renderSizeCell },
        { data: "provider" },
        { data: "license", render: renderLicenseCell },
        { data: "id", orderable: false, render: renderActionsCell }
      ],
      language: {
        search: T("common.search", "Search") + ":",
        lengthMenu: "_MENU_",
        emptyTable: T("common.dt_empty", "No data available in table"),
        zeroRecords: T("common.dt_zero", "No matching records found"),
        info: T("common.dt_info", "Showing _START_ to _END_ of _TOTAL_ entries"),
        infoEmpty: T("common.dt_info_empty", "Showing 0 to 0 of 0 entries"),
        infoFiltered: T("common.dt_info_filtered", "(filtered from _MAX_ total entries)"),
        loadingRecords: T("common.dt_loading", "Loading…"),
        paginate: { first: "«", last: "»", next: "›", previous: "‹" },
        aria: {
          orderable: T("common.dt_orderable", "Activate to sort column"),
          orderableReverse: T("common.dt_orderable_reverse", "Activate to reverse sorting"),
          orderableRemove: T("common.dt_orderable_remove", "Activate to remove sorting"),
          paginate: {
            first: T("common.dt_first", "First page"),
            previous: T("common.dt_previous", "Previous page"),
            next: T("common.dt_next", "Next page"),
            last: T("common.dt_last", "Last page"),
            number: T("common.dt_page", "Page ")
          }
        }
      }
    });
    if (window.Studio && window.Studio.labelDataTables) window.Studio.labelDataTables();
  }

  function loadAssets() {
    initAssetsTable();
  }

  function setBusy(button, busy) {
    if (!button) return;
    button.disabled = busy;
  }

  async function afterMutation() {
    await loadAssets();
  }

  async function uploadAsset() {
    var fileInput = byId("upload-file");
    if (!fileInput.files || !fileInput.files.length) {
      message(ESC(T("hub.choose_file", "Asset file")), "warning");
      return;
    }
    var adult = byId("upload-adult").checked;
    if (adult) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
    }
    var form = new FormData();
    form.append("file", fileInput.files[0]);
    if (byId("upload-preview").files.length) form.append("preview", byId("upload-preview").files[0]);
    form.append("asset_type", byId("upload-type").value);
    form.append("name", byId("upload-name").value);
    form.append("license", byId("upload-license").value);
    form.append("adult", adult ? "1" : "");
    var button = byId("upload-asset");
    setBusy(button, true);
    message("");
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubUpload, form);
      if (window.Swal) Swal.fire({ toast: true, position: "top-end", icon: "success", title: T("hub.upload_done", "Asset uploaded and registered."), showConfirmButton: false, timer: 2200 });
      byId("upload-file").value = "";
      byId("upload-preview").value = "";
      byId("upload-name").value = "";
      byId("upload-license").value = "";
      byId("upload-adult").checked = false;
      await afterMutation();
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  async function downloadUrl() {
    var url = byId("download-url-input").value.trim();
    if (!url) {
      message(ESC(T("hub.url_label", "URL")), "warning");
      return;
    }
    var adult = byId("download-adult").checked;
    if (adult) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
      if (window.STUDIO.confirmAdultDownload) {
        var confirm = await Swal.fire({
          icon: "warning",
          title: T("hub.confirm_adult_download_title", "Download adult asset?"),
          text: T("hub.confirm_adult_download_text", "This will save adult content on this computer."),
          showCancelButton: true,
          confirmButtonText: T("common.yes", "Yes"),
          cancelButtonText: T("common.cancel", "Cancel")
        });
        if (!confirm.isConfirmed) return;
      }
    }
    var button = byId("download-url");
    setBusy(button, true);
    message("");
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubDownloads, {
        url: url,
        asset_type: byId("download-type").value,
        name: byId("download-name").value,
        license: byId("download-license").value,
        adult: adult
      });
      message(ESC(T("hub.queue_download_started", "Download queued.")) + " · " + ESC(data.job ? (data.job.display_name || data.job.filename || data.job.id) : ""), "success");
      byId("download-url-input").value = "";
      byId("download-name").value = "";
      byId("download-license").value = "";
      byId("download-adult").checked = false;
      var sourceHint = byId("download-url-source");
      if (sourceHint) sourceHint.innerHTML = "";
      await loadQueue();
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  function queueStatusLabel(status) {
    return T("hub.status_" + status, status);
  }

  function queueJobHtml(job) {
    var status = job.status || "queued";
    var badgeClass = {
      done: "text-bg-success",
      error: "text-bg-danger",
      canceled: "text-bg-secondary",
      paused: "text-bg-warning",
      interrupted: "text-bg-warning",
      queued: "text-bg-info",
      downloading: "text-bg-info",
      cancelling: "text-bg-info",
      canceling: "text-bg-info"
    }[status] || "text-bg-secondary";
    var total = Number(job.bytes_total || 0);
    var done = Number(job.bytes_done || 0);
    var progress = job.progress;
    if (progress === null || progress === undefined) {
      progress = total > 0 ? Math.min(100, done * 100 / total) : (status === "done" ? 100 : 0);
    }
    progress = Math.max(0, Math.min(100, Number(progress)));
    var title = job.asset_name || job.display_name || job.filename || job.id;
    var bytes = window.Studio.formatBytes(done) + (total ? " / " + window.Studio.formatBytes(total) : "");
    var actions = "";
    if (job.can_pause) actions += '<button class="btn btn-sm btn-outline-warning" type="button" data-queue-action="pause" data-job-id="' + ESC(job.id) + '" title="' + ESC(T("hub.pause", "Pause")) + '" aria-label="' + ESC(T("hub.pause", "Pause")) + '"><i class="bi bi-pause-fill"></i></button>';
    if (job.can_resume) actions += '<button class="btn btn-sm btn-outline-success" type="button" data-queue-action="resume" data-job-id="' + ESC(job.id) + '" title="' + ESC(T("hub.resume", "Resume")) + '" aria-label="' + ESC(T("hub.resume", "Resume")) + '"><i class="bi bi-play-fill"></i></button>';
    if (job.can_cancel) actions += '<button class="btn btn-sm btn-outline-danger" type="button" data-queue-action="cancel" data-job-id="' + ESC(job.id) + '" title="' + ESC(T("hub.cancel", "Cancel")) + '" aria-label="' + ESC(T("hub.cancel", "Cancel")) + '"><i class="bi bi-x-lg"></i></button>';
    if (job.can_retry) actions += '<button class="btn btn-sm btn-outline-secondary" type="button" data-queue-action="retry" data-job-id="' + ESC(job.id) + '" title="' + ESC(T("hub.retry", "Retry")) + '" aria-label="' + ESC(T("hub.retry", "Retry")) + '"><i class="bi bi-arrow-clockwise"></i></button>';
    var speed = job.speed_bps ? " · " + window.Studio.formatBytes(job.speed_bps) + "/s" : "";
    var engine = job.engine ? ' <span class="badge text-bg-secondary">' + ESC(job.engine) + "</span>" : "";
    return '<div class="border rounded p-2 queue-job" data-queue-job="' + ESC(job.id) + '">' +
      '<div class="d-flex flex-wrap justify-content-between align-items-start gap-2">' +
      '<div class="flex-grow-1"><div class="fw-semibold text-break">' + ESC(title) + '</div><div class="small text-body-secondary">' +
      '<span class="badge ' + badgeClass + ' me-1">' + ESC(queueStatusLabel(status)) + "</span>" + ESC(bytes) + ESC(speed) + engine + "</div></div>" +
      '<div class="d-flex gap-1">' + actions + "</div></div>" +
      '<div class="progress mt-2" role="progressbar" aria-label="' + ESC(title) + '" aria-valuenow="' + progress + '" aria-valuemin="0" aria-valuemax="100" style="height:6px"><div class="progress-bar ' + (status === "error" ? "bg-danger" : status === "paused" ? "bg-warning" : "bg-info") + '" style="width:' + progress + '%"></div></div>' +
      (status === "error" && job.error ? '<div class="small text-danger mt-1">' + ESC(job.error) + "</div>" : "") +
      (job.engine_note ? '<div class="small text-body-secondary mt-1">' + ESC(job.engine_note) + "</div>" : "") +
      "</div>";
  }

  function renderQueue(jobs) {
    var list = byId("download-queue");
    if (!list) return;
    var visible = jobs.slice(0, 100);
    list.innerHTML = visible.map(queueJobHtml).join("");
    byId("queue-count").textContent = String(jobs.length);
    byId("download-queue-empty").classList.toggle("d-none", jobs.length > 0);
  }

  async function loadQueue(showErrors) {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.hubDownloads);
      var jobs = data.jobs || [];
      var completed = false;
      var nextStatuses = {};
      jobs.forEach(function (job) {
        nextStatuses[job.id] = job.status;
        if (job.status === "done" && previousQueueStatuses[job.id] !== "done") completed = true;
      });
      previousQueueStatuses = nextStatuses;
      renderQueue(jobs);
      if (completed) await loadAssets();
    } catch (error) {
      if (showErrors) message(ESC(error.message), "danger");
    }
  }

  async function queueAction(action, jobId) {
    if (!action || !jobId) return;
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubDownloads + encodeURIComponent(jobId) + "/" + action + "/", {});
      await loadQueue(true);
      if (data.job && data.job.status === "done") await loadAssets();
    } catch (error) {
      message(ESC(error.message), "danger");
      await loadQueue(false);
    }
  }

  async function fetchRepository() {
    var provider = byId("repo-provider").value;
    var url = byId("repo-url").value.trim();
    if (!url) {
      message(ESC(T("hub.repository_url", "Repository HTTP(S) URL")), "warning");
      return;
    }
    var button = byId("fetch-repository");
    setBusy(button, true);
    message(ESC(T("hub.repository_fetching", "Cloning/exporting repository…")), "info");
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubRepo, {
        provider: provider,
        url: url,
        revision: byId("repo-revision").value.trim(),
        asset_type: byId("repo-asset-type").value,
        name: byId("repo-name").value.trim(),
        license: byId("repo-license").value.trim()
      });
      var label = T("hub.repository_done", "Repository imported.") +
        " " + (data.created_count || 0) + " " + T("hub.repository_new", "new") +
        ", " + (data.duplicate_count || 0) + " " + T("hub.repository_duplicates", "duplicates") +
        ", " + (data.skipped_non_assets || 0) + " " + T("hub.repository_skipped", "non-asset files skipped") + ".";
      var names = (data.imported || []).slice(0, 8).map(function (item) { return item.name; }).join(", ");
      message(ESC(label) + (names ? "<div class='small text-body-secondary mt-1'>" + ESC(names) + "</div>" : ""), "success");
      byId("repo-url").value = "";
      byId("repo-revision").value = "";
      byId("repo-name").value = "";
      byId("repo-license").value = "";
      await afterMutation();
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  async function registerLocalPath() {
    var path = byId("local-path-input").value.trim();
    if (!path) {
      message(ESC(T("hub.local_path", "Local path")), "warning");
      return;
    }
    var button = byId("register-local-path");
    setBusy(button, true);
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubLocal, {
        path: path,
        asset_type: byId("local-path-type").value,
        name: byId("local-path-name").value
      });
      message(ESC(T("hub.local_path_registered", "Local file registered")) + (data.created ? "" : " · duplicate"), "success");
      byId("local-path-input").value = "";
      byId("local-path-name").value = "";
      await afterMutation();
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  function civitaiVersionSelects(result) {
    var versions = result.versions || [];
    if (!versions.length) return "";
    var versionOptions = versions.map(function (version, index) {
      return '<option value="' + ESC(version.id) + '"' + (index === 0 ? " selected" : "") + ">" + ESC(version.name || version.id) + "</option>";
    }).join("");
    var firstFiles = versions[0].files || [];
    var fileOptions = firstFiles.map(function (file, index) {
      return '<option value="' + index + '"' + (index === 0 ? " selected" : "") + ">" + ESC(file) + "</option>";
    }).join("");
    return '<div class="row g-2 mt-1">' +
      '<div class="col-12 col-md-5"><select class="form-select form-select-sm" data-version-select aria-label="' + ESC(T("hub.version", "Version")) + '">' + versionOptions + "</select></div>" +
      '<div class="col-12 col-md-7"><select class="form-select form-select-sm" data-file-select aria-label="' + ESC(T("hub.file", "File")) + '">' + fileOptions + "</select></div>" +
      "</div>";
  }

  function renderSearchResults(data) {
    var results = data.results || [];
    var target = byId("provider-search-results");
    var html = "";
    if (data.warning) {
      searchMessage(ESC(data.warning), "info");
    }
    if (data.adult_results_hidden) {
      html += '<div class="alert alert-warning d-flex flex-wrap justify-content-between align-items-center gap-2 py-2"><span>' + ESC(T("hub.adult_hidden", "Adult results are hidden until the age gate is confirmed.")) + '</span><button class="btn btn-sm btn-outline-secondary" type="button" id="search-gate-button"><i class="bi bi-shield-check me-1"></i>' + ESC(T("hub.show_adult", "Show adult results")) + "</button></div>";
    }
    if (!results.length) {
      html += '<div class="text-body-secondary">' + ESC(T("hub.no_results", "No results.")) + "</div>";
    } else {
      html += '<div class="small text-body-secondary mb-2">' + ESC(T("hub.provider_download_note", "Download uses the first compatible model file of the result (safetensors, ckpt, pt, bin…). The queue handles progress, pause and resume.")) + "</div>";
      html += '<div class="d-flex flex-column gap-2">' + results.map(function (result) {
        var meta = [result.type, result.creator].filter(Boolean).join(" · ");
        var selects = data.provider === "civitai" ? civitaiVersionSelects(result) : "";
        return '<div class="provider-result" data-versions="' + ESC(JSON.stringify(result.versions || [])) + '">' +
          '<div class="d-flex justify-content-between align-items-start gap-2">' +
          '<div><a class="fw-semibold text-decoration-none" target="_blank" rel="noopener" href="' + ESC(result.url || "#") + '">' + ESC(result.title || "") + "</a>" +
          '<div class="small text-body-secondary">' + ESC(meta) + "</div></div>" +
          '<div class="text-nowrap">' + (result.adult ? '<span class="badge text-bg-danger">18+</span> ' : "") + '<span class="badge text-bg-secondary">' + ESC(result.source || "") + "</span></div></div>" +
          (result.version ? '<div class="small mt-1">' + ESC(result.version) + "</div>" : "") +
          (result.description ? '<div class="small text-body-secondary mt-1">' + ESC(result.description) + "</div>" : "") +
          (result.files && result.files.length && !selects ? '<div class="small text-body-secondary mt-1">' + ESC(result.files.join(", ")) + "</div>" : "") +
          selects +
          '<div class="mt-2"><button class="btn btn-sm btn-accent" type="button" data-provider-download="' + ESC(result.id) + '" data-provider="' + ESC(data.provider) + '" data-title="' + ESC(result.title || "") + '" data-adult="' + (result.adult ? "1" : "0") + '"><i class="bi bi-download me-1"></i>' + ESC(T("hub.download_provider", "Download")) + "</button></div>" +
          "</div>";
      }).join("") + "</div>";
    }
    target.innerHTML = html;
    var gateButton = byId("search-gate-button");
    if (gateButton) {
      gateButton.addEventListener("click", function () {
        window.Studio.ensureNsfwGate().then(function () {
          runProviderSearch();
        }).catch(function () {});
      });
    }
  }

  async function runProviderSearch() {
    var provider = byId("provider-search").value;
    var query = byId("provider-query").value.trim();
    if (!query) {
      searchMessage(ESC(T("hub.query", "Search")), "warning");
      return;
    }
    var button = byId("provider-search-run");
    setBusy(button, true);
    searchMessage(ESC(T("hub.searching", "Searching…")), "info");
    byId("provider-search-results").innerHTML = "";
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.hubSearch + "?provider=" + encodeURIComponent(provider) + "&q=" + encodeURIComponent(query) + "&limit=10");
      if (!data.warning) searchMessage(data.total !== undefined ? (data.total + " · " + T("hub.results", "results")) : "", "info");
      renderSearchResults(data);
    } catch (error) {
      searchMessage(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  async function providerDownloadFromSearch(button) {
    var provider = button.getAttribute("data-provider");
    var reference = button.getAttribute("data-provider-download");
    var adult = button.getAttribute("data-adult") === "1";
    if (adult && !window.STUDIO.nsfwAck) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
    }
    if (adult && window.STUDIO.confirmAdultDownload) {
      var confirm = await Swal.fire({
        icon: "warning",
        title: T("hub.confirm_adult_download_title", "Download adult asset?"),
        text: T("hub.confirm_adult_download_text", "This will save adult content on this computer."),
        showCancelButton: true,
        confirmButtonText: T("common.yes", "Yes"),
        cancelButtonText: T("common.cancel", "Cancel"),
        confirmButtonColor: "#dc3545"
      });
      if (!confirm.isConfirmed) return;
    }
    setBusy(button, true);
    try {
      var payload = { provider: provider, reference: reference };
      var container = button.closest ? button.closest(".provider-result") : null;
      if (container) {
        var versionSelect = container.querySelector("[data-version-select]");
        var fileSelect = container.querySelector("[data-file-select]");
        if (versionSelect) payload.version_id = versionSelect.value;
        if (fileSelect) payload.file_index = Number(fileSelect.value || 0);
      }
      await window.Studio.apiFetch("POST", window.STUDIO.urls.hubProviderDownload, payload);
      if (window.Swal) {
        Swal.fire({ toast: true, position: "top-end", icon: "success", title: T("hub.provider_download_queued", "Provider download queued."), showConfirmButton: false, timer: 2400 });
      }
      loadQueue(true);
    } catch (error) {
      searchMessage(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  // ---------------------------------------------------------------------
  // Provider tokens (password field with embedded reveal toggle)
  // ---------------------------------------------------------------------

  var PROVIDER_TOKEN_KEYS = {
    civitai: "civitai_api_key",
    huggingface: "huggingface_token",
    github: "github_token",
    gitlab: "gitlab_token",
    bitbucket: "bitbucket_token"
  };
  var PROVIDER_TOKEN_LABELS = {
    civitai: "CivitAI API key",
    huggingface: "Hugging Face token",
    github: "GitHub token",
    gitlab: "GitLab token",
    bitbucket: "Bitbucket token"
  };
  var secretPresence = {};

  function currentProviderId() {
    var select = byId("provider-search");
    return select ? select.value : "";
  }

  function resetTokenVisibility() {
    var input = byId("provider-token-input");
    var toggle = byId("provider-token-toggle");
    if (input) input.type = "password";
    if (toggle) toggle.innerHTML = '<i class="bi bi-eye"></i>';
  }

  function refreshProviderTokenRow() {
    var provider = currentProviderId();
    var key = PROVIDER_TOKEN_KEYS[provider];
    var row = byId("provider-token-row");
    var label = byId("provider-token-label");
    var status = byId("provider-token-status");
    var input = byId("provider-token-input");
    if (!key) {
      if (row) row.classList.add("d-none");
      return;
    }
    if (row) row.classList.remove("d-none");
    if (label) label.textContent = PROVIDER_TOKEN_LABELS[provider] || T("hub.provider_token", "Provider token");
    var saved = !!secretPresence[key];
    if (status) status.classList.toggle("d-none", !saved);
    if (input) {
      input.value = "";
      input.placeholder = saved
        ? T("hub.token_saved_placeholder", "saved — paste a new token to replace it")
        : T("hub.token_placeholder", "Paste the token; it is never shown complete");
    }
    resetTokenVisibility();
  }

  async function loadSecretPresence() {
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.settings);
      secretPresence = data.secret_presence || {};
      refreshProviderTokenRow();
    } catch (error) {
      // The token row simply stays in its default (unsaved) state.
    }
  }

  async function saveProviderToken() {
    var provider = currentProviderId();
    var key = PROVIDER_TOKEN_KEYS[provider];
    var input = byId("provider-token-input");
    var value = input ? input.value.trim() : "";
    if (!key) return;
    if (!value) {
      message(ESC(T("hub.token_required", "Paste a token first.")), "warning");
      return;
    }
    var button = byId("provider-token-save");
    setBusy(button, true);
    try {
      var payload = {};
      payload[key] = value;
      var result = await window.Studio.apiFetch("POST", window.STUDIO.urls.providerSecrets, payload);
      secretPresence = result.secret_presence || {};
      input.value = "";
      refreshProviderTokenRow();
      if (window.Swal) {
        Swal.fire({ toast: true, position: "top-end", icon: "success", title: T("hub.token_save_done", "Provider token saved."), showConfirmButton: false, timer: 2200 });
      }
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  async function clearProviderToken() {
    var provider = currentProviderId();
    var key = PROVIDER_TOKEN_KEYS[provider];
    if (!key || !secretPresence[key]) return;
    var result = await Swal.fire({
      icon: "warning",
      title: T("hub.token_clear_title", "Remove provider token?"),
      text: T("hub.token_confirm_clear", "Remove the saved token for this provider?"),
      showCancelButton: true,
      confirmButtonText: T("common.yes", "Yes"),
      cancelButtonText: T("common.cancel", "Cancel"),
      confirmButtonColor: "#dc3545"
    });
    if (!result.isConfirmed) return;
    try {
      var response = await window.Studio.apiFetch("POST", window.STUDIO.urls.providerSecretClear, { provider: provider });
      secretPresence = response.secret_presence || {};
      refreshProviderTokenRow();
      window.Studio.toast("success", T("hub.token_cleared", "Provider token removed."));
    } catch (error) {
      message(ESC(error.message), "danger");
    }
  }

  function bindProviderTokenControls() {
    var select = byId("provider-search");
    if (select) select.addEventListener("change", refreshProviderTokenRow);
    var input = byId("provider-token-input");
    var toggle = byId("provider-token-toggle");
    if (toggle && input) {
      toggle.addEventListener("click", function () {
        if (!input.value) return;
        if (input.type === "password") {
          input.type = "text";
          toggle.innerHTML = '<i class="bi bi-eye-slash"></i>';
          toggle.setAttribute("aria-label", T("hub.token_hide", "Hide token"));
          toggle.setAttribute("title", T("hub.token_hide", "Hide token"));
        } else {
          input.type = "password";
          toggle.innerHTML = '<i class="bi bi-eye"></i>';
          toggle.setAttribute("aria-label", T("hub.token_show", "Show token"));
          toggle.setAttribute("title", T("hub.token_show", "Show token"));
        }
        input.focus({ preventScroll: true });
      });
      input.addEventListener("blur", resetTokenVisibility);
    }
    var save = byId("provider-token-save");
    if (save) save.addEventListener("click", saveProviderToken);
    var clear = byId("provider-token-clear");
    if (clear) clear.addEventListener("click", clearProviderToken);
  }

  async function previewAsset(assetId) {
    if (!assetId) return;
    var asset = assetMap[assetId];
    if (!asset) return;
    var flags = asset.content_flags || [];
    var adult = flags.indexOf("nsfw") !== -1 || flags.indexOf("adult") !== -1;
    if (adult && !window.STUDIO.nsfwAck) {
      try { await window.Studio.ensureNsfwGate(); }
      catch (error) { return; }
      await loadAssets();
    }
    if (adult && window.STUDIO.warnBeforeOpen) {
      var result = await Swal.fire({
        icon: "warning",
        title: T("hub.open_adult_title", "Open adult asset preview?"),
        text: T("hub.open_adult_text", "The preview will be shown without blur."),
        showCancelButton: true,
        confirmButtonText: T("common.open", "Open"),
        cancelButtonText: T("common.cancel", "Cancel")
      });
      if (!result.isConfirmed) return;
    }
    var imageUrl = "/api/assets/" + encodeURIComponent(assetId) + "/preview/";
    var caption = asset.name || "";
    if (asset.license) caption += (caption ? " · " : "") + asset.license;
    window.Studio.openGallery([{ src: imageUrl, caption: caption }], 0);
  }

  function splitOverrideTags(value) {
    var seen = {};
    return String(value || "").split(/[,\n]/).map(function (part) { return part.trim(); }).filter(function (part) {
      if (!part || seen[part]) return false;
      seen[part] = true;
      return true;
    });
  }

  function assetProfileMessage(html, type) {
    var target = byId("asset-profile-message");
    if (!target) return;
    target.innerHTML = html ? '<div class="alert alert-' + ESC(type || "info") + ' py-2 mb-0">' + html + "</div>" : "";
  }

  function assetProfileUrl(assetId) {
    var template = (window.STUDIO.urls && window.STUDIO.urls.assetProfile) || "/api/assets/ASSET_ID/profile/";
    return template.replace("ASSET_ID", encodeURIComponent(assetId));
  }

  function openAssetProfile(assetId) {
    var asset = assetMap[assetId];
    if (!asset) return;
    if (asset.type !== "checkpoint") {
      message(ESC(T("hub.checkpoint_profile_note", "Checkpoint profile overrides")), "warning");
      return;
    }
    var modalEl = byId("asset-profile-modal");
    if (!modalEl || !window.bootstrap) return;
    profileAssetId = assetId;
    var name = byId("asset-profile-name");
    if (name) name.textContent = asset.name || asset.filename || "";
    var overrides = asset.profile_overrides || {};
    OVERRIDE_FIELDS.forEach(function (field) {
      var checkbox = modalEl.querySelector('[data-override-enabled="' + field.key + '"]');
      var input = modalEl.querySelector('[data-override-input="' + field.key + '"]');
      if (!checkbox || !input) return;
      var has = Object.prototype.hasOwnProperty.call(overrides, field.key);
      var value = has ? overrides[field.key] : "";
      if (Array.isArray(value)) value = value.join(", ");
      if (value === null || value === undefined) value = "";
      checkbox.checked = has;
      input.value = String(value);
      input.disabled = !has;
    });
    var variantSelect = byId("asset-prediction-variant");
    if (variantSelect) variantSelect.value = asset.prediction_variant === "epsilon" || asset.prediction_variant === "vpred" ? asset.prediction_variant : "";
    var profileSelect = byId("asset-recommended-profile");
    if (profileSelect) profileSelect.value = asset.recommended_profile || "";
    var defaults = asset.recipe_defaults || {};
    setField("asset-default-sampler", defaults.sampler);
    setField("asset-default-scheduler", defaults.scheduler);
    setField("asset-default-steps", defaults.steps);
    setField("asset-default-cfg", defaults.cfg);
    assetProfileMessage("");
    window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  function setField(id, value) {
    var input = byId(id);
    if (input) input.value = value === undefined || value === null ? "" : String(value);
  }

  function collectAssetDefaults() {
    var result = {};
    var sampler = String(byId("asset-default-sampler") ? byId("asset-default-sampler").value || "" : "").trim();
    var scheduler = String(byId("asset-default-scheduler") ? byId("asset-default-scheduler").value || "" : "").trim();
    var stepsRaw = String(byId("asset-default-steps") ? byId("asset-default-steps").value || "" : "").trim();
    var cfgRaw = String(byId("asset-default-cfg") ? byId("asset-default-cfg").value || "" : "").trim();
    if (sampler) result.sampler = sampler;
    if (scheduler) result.scheduler = scheduler;
    if (stepsRaw) {
      var steps = Number(stepsRaw);
      if (!Number.isFinite(steps) || Math.round(steps) !== steps || steps < 1 || steps > 200) {
        throw new Error(T("hub.checkpoint_profile_invalid", "Enter a valid value for:") + " steps");
      }
      result.steps = Math.round(steps);
    }
    if (cfgRaw) {
      var cfg = Number(cfgRaw);
      if (!Number.isFinite(cfg) || cfg <= 0 || cfg > 50) {
        throw new Error(T("hub.checkpoint_profile_invalid", "Enter a valid value for:") + " CFG");
      }
      result.cfg = Math.round(cfg * 100) / 100;
    }
    var variantSelect = byId("asset-prediction-variant");
    var variant = variantSelect ? variantSelect.value : "";
    if (variant === "vpred") result.prediction = "v_pred";
    else if (variant === "epsilon") result.prediction = "epsilon";
    return result;
  }

  function collectAssetOverrides() {
    var modalEl = byId("asset-profile-modal");
    var result = {};
    OVERRIDE_FIELDS.forEach(function (field) {
      var checkbox = modalEl.querySelector('[data-override-enabled="' + field.key + '"]');
      var input = modalEl.querySelector('[data-override-input="' + field.key + '"]');
      if (!checkbox || !checkbox.checked) return;
      var raw = input ? String(input.value || "").trim() : "";
      if (field.kind === "tags") {
        result[field.key] = splitOverrideTags(raw);
      } else if (field.kind === "int" || field.kind === "float") {
        var number = Number(raw);
        if (raw === "" || !Number.isFinite(number)) {
          throw new Error(T("hub.checkpoint_profile_invalid", "Enter a valid value for:") + " " + T(field.labelKey, field.key));
        }
        if (field.kind === "int" && Math.round(number) !== number) {
          throw new Error(T("hub.checkpoint_profile_invalid", "Enter a valid value for:") + " " + T(field.labelKey, field.key));
        }
        result[field.key] = field.kind === "int" ? Math.round(number) : number;
      } else {
        result[field.key] = raw;
      }
    });
    if (result.weight_min !== undefined && result.weight_max !== undefined && result.weight_min >= result.weight_max) {
      throw new Error(T("hub.checkpoint_profile_weight_error", "Min weight must be lower than max weight."));
    }
    return result;
  }

  async function saveAssetProfile(clear) {
    if (!profileAssetId) return;
    var modalEl = byId("asset-profile-modal");
    var overrides = {};
    var payload = {};
    if (clear) {
      if (window.Swal) {
        var confirm = await Swal.fire({
          icon: "warning",
          title: T("hub.checkpoint_profile_title", "Checkpoint profile overrides"),
          text: T("hub.checkpoint_profile_clear_confirm", "Clear all profile overrides for this checkpoint?"),
          showCancelButton: true,
          confirmButtonText: T("common.yes", "Yes"),
          cancelButtonText: T("common.cancel", "Cancel"),
          confirmButtonColor: "#dc3545"
        });
        if (!confirm.isConfirmed) return;
      }
      payload.profile_overrides = {};
      payload.prediction_variant = "";
      payload.recommended_profile = "";
      payload.recipe_defaults = {};
    } else {
      try {
        overrides = collectAssetOverrides();
        payload.profile_overrides = overrides;
        payload.recipe_defaults = collectAssetDefaults();
        var variantSelect = byId("asset-prediction-variant");
        payload.prediction_variant = variantSelect ? variantSelect.value : "";
        var profileSelect = byId("asset-recommended-profile");
        payload.recommended_profile = profileSelect ? profileSelect.value : "";
      } catch (error) {
        assetProfileMessage(ESC(error.message), "danger");
        return;
      }
    }
    var saveButton = byId("save-asset-profile");
    setBusy(saveButton, true);
    try {
      await window.Studio.apiFetch("PUT", assetProfileUrl(profileAssetId), payload);
      if (modalEl && window.bootstrap) window.bootstrap.Modal.getOrCreateInstance(modalEl).hide();
      await loadAssets();
      profileAssetId = null;
      message(ESC(T(clear ? "hub.checkpoint_profile_cleared" : "hub.checkpoint_profile_saved", "Checkpoint overrides saved.")), "success");
    } catch (error) {
      assetProfileMessage(ESC(error.message), "danger");
    } finally {
      setBusy(saveButton, false);
    }
  }

  async function handleDelete(assetId) {
    var result = await Swal.fire({
      icon: "warning",
      title: ESC(T("hub.delete_asset", "Delete asset entry?")),
      html: ESC(T("hub.delete_asset_text", "Removes the catalog entry. The file stays on disk unless you choose to delete it.")),
      showCancelButton: true,
      confirmButtonText: T("common.delete", "Delete"),
      cancelButtonText: T("common.cancel", "Cancel"),
      confirmButtonColor: "#dc3545"
    });
    if (!result.isConfirmed) return;
    try {
      await window.Studio.apiFetch("DELETE", "/api/assets/" + encodeURIComponent(assetId) + "/");
      await afterMutation();
    } catch (error) {
      message(ESC(error.message), "danger");
    }
  }

  var linkDetectTimer = null;
  var currentLinkDetection = null;

  function localizedValue(value) {
    if (!value) return "";
    if (typeof value === "string") return value;
    var lang = (window.STUDIO && window.STUDIO.language) || "es";
    return value[lang] || value.es || value.en || "";
  }

  function resolveButton() {
    return byId("resolve-link-download");
  }

  function renderLinkDetection(data) {
    var target = byId("download-url-source");
    var button = resolveButton();
    if (!target) return;
    currentLinkDetection = data || null;
    if (button) button.classList.toggle("d-none", !(data && data.api_resolver));
    if (!data || !data.provider) {
      target.innerHTML = "";
      if (button) button.classList.add("d-none");
      return;
    }
    var route = data.route || "authorized_link";
    var badgeClass = { api: "text-bg-success", share_url: "text-bg-info", authorized_link: "text-bg-warning" }[route] || "text-bg-secondary";
    var routeLabel = T("hub.link_route_" + route, route);
    var html = '<span class="badge ' + badgeClass + ' me-1">' + ESC(data.label) + " · " + ESC(routeLabel) + "</span>";
    html += '<span class="text-body-secondary">' + ESC(localizedValue(data.guidance)) + "</span>";
    if (data.resolved_url) {
      html += '<div class="mt-1"><span class="badge text-bg-secondary me-1">' + ESC(T("hub.link_resolved", "Direct URL")) +
        '</span><code class="text-break">' + ESC(data.resolved_url) + "</code></div>";
    }
    if (data.suggest_search) {
      html += '<div class="mt-1 text-body-secondary">' + ESC(T("hub.link_suggest_search", "This provider also has a search tab.")) + "</div>";
    }
    target.innerHTML = html;
  }

  async function detectUrlSource() {
    var input = byId("download-url-input");
    var target = byId("download-url-source");
    if (!input || !target) return;
    var url = input.value.trim();
    if (!/^https?:\/\//i.test(url)) {
      renderLinkDetection(null);
      return;
    }
    try {
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.hubLink + "?url=" + encodeURIComponent(url));
      renderLinkDetection(data);
    } catch (error) {
      renderLinkDetection(null);
    }
  }

  async function resolveLinkDownload() {
    var input = byId("download-url-input");
    var url = input ? input.value.trim() : "";
    if (!url) return;
    var button = byId("resolve-link-download");
    setBusy(button, true);
    message("");
    try {
      var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.hubLinkResolve, {
        url: url,
        asset_type: byId("download-type").value,
        name: byId("download-name").value,
        license: byId("download-license").value
      });
      message(
        ESC(T("hub.resolve_link_started", "Link resolved and download queued.")) + " · " +
        ESC(data.job ? (data.job.display_name || data.job.filename || data.job.id) : ""),
        "success"
      );
      if (input) input.value = "";
      var sourceHint = byId("download-url-source");
      if (sourceHint) sourceHint.innerHTML = "";
      if (button) button.classList.add("d-none");
      currentLinkDetection = null;
      await loadQueue();
    } catch (error) {
      message(ESC(error.message), "danger");
    } finally {
      setBusy(button, false);
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    loadAssets();
    var upload = byId("upload-asset");
    if (upload) upload.addEventListener("click", uploadAsset);
    var download = byId("download-url");
    if (download) download.addEventListener("click", downloadUrl);
    var resolveLink = byId("resolve-link-download");
    if (resolveLink) resolveLink.addEventListener("click", resolveLinkDownload);
    var urlInput = byId("download-url-input");
    if (urlInput) {
      urlInput.addEventListener("input", function () {
        if (linkDetectTimer) clearTimeout(linkDetectTimer);
        linkDetectTimer = setTimeout(detectUrlSource, 400);
      });
      urlInput.addEventListener("blur", detectUrlSource);
    }
    var local = byId("register-local-path");
    if (local) local.addEventListener("click", registerLocalPath);
    var search = byId("provider-search-run");
    if (search) search.addEventListener("click", runProviderSearch);
    bindProviderTokenControls();
    loadSecretPresence();
    var searchResults = byId("provider-search-results");
    if (searchResults) searchResults.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-provider-download]") : null;
      if (button) providerDownloadFromSearch(button);
    });
    if (searchResults) searchResults.addEventListener("change", function (event) {
      var versionSelect = event.target.closest ? event.target.closest("[data-version-select]") : null;
      if (!versionSelect) return;
      var container = versionSelect.closest(".provider-result");
      var fileSelect = container ? container.querySelector("[data-file-select]") : null;
      if (!container || !fileSelect) return;
      var versions = [];
      try {
        versions = JSON.parse(container.getAttribute("data-versions") || "[]");
      } catch (error) {
        versions = [];
      }
      var selected = versions.filter(function (version) { return String(version.id) === String(versionSelect.value); })[0];
      var files = (selected && selected.files) || [];
      fileSelect.innerHTML = files.map(function (file, index) {
        return '<option value="' + index + '"' + (index === 0 ? " selected" : "") + ">" + ESC(file) + "</option>";
      }).join("");
    });
    var repo = byId("fetch-repository");
    if (repo) repo.addEventListener("click", fetchRepository);
    var refresh = byId("refresh-assets");
    if (refresh) refresh.addEventListener("click", loadAssets);
    var refreshQueue = byId("refresh-queue");
    if (refreshQueue) refreshQueue.addEventListener("click", function () { loadQueue(true); });
    var queueList = byId("download-queue");
    if (queueList) queueList.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-queue-action]") : null;
      if (!button) return;
      queueAction(button.getAttribute("data-queue-action"), button.getAttribute("data-job-id"));
    });
    loadQueue(false);
    window.setInterval(function () { loadQueue(false); }, 1500);
    var saveProfile = byId("save-asset-profile");
    if (saveProfile) saveProfile.addEventListener("click", function () { saveAssetProfile(false); });
    var clearProfile = byId("clear-asset-profile");
    if (clearProfile) clearProfile.addEventListener("click", function () { saveAssetProfile(true); });
    var profileModal = byId("asset-profile-modal");
    if (profileModal) profileModal.addEventListener("change", function (event) {
      var checkbox = event.target.closest ? event.target.closest("[data-override-enabled]") : null;
      if (!checkbox) return;
      var key = checkbox.getAttribute("data-override-enabled");
      var input = profileModal.querySelector('[data-override-input="' + key + '"]');
      if (input) input.disabled = !checkbox.checked;
    });
    var tbody = byId("assets-table-body");
    if (tbody) tbody.addEventListener("click", function (event) {
      var profileButton = event.target.closest ? event.target.closest("[data-profile-asset]") : null;
      if (profileButton) {
        openAssetProfile(profileButton.getAttribute("data-profile-asset"));
        return;
      }
      var deleteButton = event.target.closest ? event.target.closest("[data-delete-asset]") : null;
      if (deleteButton) {
        handleDelete(deleteButton.getAttribute("data-delete-asset"));
        return;
      }
      var previewButton = event.target.closest ? event.target.closest("[data-preview-asset]") : null;
      if (previewButton) previewAsset(previewButton.getAttribute("data-preview-asset"));
    });
  });
})();
