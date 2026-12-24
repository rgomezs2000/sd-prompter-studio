(function () {
  "use strict";

  var T = function (key, fallback) { return window.Studio.t(key, fallback); };
  var ESC = function (value) { return window.Studio.escapeHtml(value); };

  var state = {
    project: null,
    taxonomy: null,
    profiles: [],
    interfaces: [],
    pageLayouts: {},
    optionMap: {},
    categoryMap: {},
    profileMap: {},
    language: (window.STUDIO && window.STUDIO.language) || "es",
    dirty: false,
    activeZone: "head",
    activeLayerId: null,
    layerHistory: [],
    layerHistoryIndex: -1,
    lastCompile: null,
    pageRenders: {}
  };

  var ZONE_CATEGORIES = {
    head: ["hair", "eyes", "anatomy_face", "anatomy_mouth", "makeup", "distinctive", "age_presentation"],
    neck: ["neck", "jewelry", "accessories", "state"],
    torso: ["clothing", "jewelry", "accessories", "anatomy_body", "skin", "distinctive", "state", "body_state", "hosiery"],
    arms: ["jewelry", "accessories", "state", "makeup"],
    legs: ["clothing", "state", "hosiery", "body_state"],
    feet: ["footwear", "hosiery", "clothing"]
  };

  var SILHOUETTE_EXTRA_CATEGORIES = ["pose", "expression", "action_local"];

  var tagBankProfileInfo = null;
  var tagBankOffset = 0;
  var tagBankTotal = 0;
  var tagBankSearchMode = false;
  var coreAttributeCategory = "all";
  var coreAttributeResults = [];
  var coreAttributeRequestSeq = 0;
  var coreAttributeOffset = 0;
  var coreAttributeTotal = 0;

  function tagCoreProfileParams() {
    var params = [
      "profile=" + encodeURIComponent(state.project.profile || ""),
      "project=" + encodeURIComponent(state.project.id || "")
    ];
    var overrides = tagBankOverridesParam();
    if (overrides) params.push(overrides.replace(/^&/, ""));
    return params.join("&");
  }

  function tagBankOverridesParam() {
    var source = state.project.profile_overrides || {};
    var subset = {};
    if (typeof source.dialect === "string" && source.dialect) subset.dialect = source.dialect;
    if (typeof source.artist_prefix === "string") subset.artist_prefix = source.artist_prefix;
    return Object.keys(subset).length
      ? "&profile_overrides=" + encodeURIComponent(JSON.stringify(subset))
      : "";
  }

  function adultOptionsVisible() {
    return Boolean(window.STUDIO && window.STUDIO.nsfwAck) && String(state.project.content_mode || "sfw").toLowerCase() === "nsfw";
  }

  function extremeOptionsVisible() {
    return adultOptionsVisible() && Boolean(window.STUDIO && window.STUDIO.extremeConsent);
  }

  var LAYER_DEFAULTS = {
    hat: { width: 160, height: 86, color: "#c084fc", label: "Hat" },
    sword: { width: 42, height: 190, color: "#d7e1ee", label: "Sword" },
    book: { width: 96, height: 72, color: "#e2b36d", label: "Book" },
    aura: { width: 260, height: 340, color: "#6ea8fe", label: "Aura" },
    custom: { width: 110, height: 76, color: "#f472b6", label: "Custom" }
  };

  function readJson(id, fallback) {
    var node = document.getElementById(id);
    if (!node) return fallback;
    try { return JSON.parse(node.textContent || "null"); } catch (error) { return fallback; }
  }

  function normalizeLayers() {
    if (!state.project.silhouette || typeof state.project.silhouette !== "object") {
      state.project.silhouette = { layers: [] };
    }
    if (!Array.isArray(state.project.silhouette.layers)) state.project.silhouette.layers = [];
  }

  function fold(value) {
    return String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function optionLabel(option) {
    if (!option) return "";
    var labels = option.label || {};
    return labels[state.language] || labels.en || labels.es || option.id || "";
  }

  function categoryLabel(category) {
    if (!category) return "";
    var labels = category.label || {};
    return labels[state.language] || labels.en || labels.es || category.id || "";
  }

  function optionDefaultWeight(option) {
    if (!option || option.weight === undefined || option.weight === null || option.weight === "") return 1;
    var value = Number(option.weight);
    return isFinite(value) && value >= 0 && value <= 4 ? value : 1;
  }

  function optionConfigParts(option) {
    var parts = [];
    if (!option) return parts;
    if (option.color) parts.push(T("project.option_color", "Color") + ": " + option.color);
    if (option.weight !== undefined && option.weight !== null && option.weight !== "") {
      parts.push(T("project.option_weight", "Weight") + ": " + optionDefaultWeight(option));
    }
    if (option.size) parts.push(T("project.option_size", "Size") + ": " + option.size);
    if (option.style) parts.push(T("project.option_style", "Style") + ": " + option.style);
    if (option.shape) parts.push(T("project.option_shape", "Shape") + ": " + option.shape);
    return parts;
  }

  function buildMaps() {
    state.optionMap = {};
    state.categoryMap = {};
    var scope = (state.taxonomy && state.taxonomy.scope) || {};
    ["scene", "character"].forEach(function (scopeName) {
      (scope[scopeName] || []).forEach(function (category) {
        state.categoryMap[category.id] = category;
        (category.options || []).forEach(function (option) {
          state.optionMap[option.id] = Object.assign({}, option, { category: category.id, scope: scopeName });
        });
      });
    });
    state.profileMap = {};
    (state.profiles || []).forEach(function (profile) { state.profileMap[profile.id] = profile; });
  }

  function profileDefaults(profileId) {
    var profile = state.profileMap[profileId] || state.profileMap[state.project.profile] || {};
    return profile.defaults || {};
  }

  function splitTagInput(value) {
    var seen = {};
    return String(value || "").split(/[,\n]/).map(function (part) { return part.trim(); }).filter(function (part) {
      if (!part || seen[part]) return false;
      seen[part] = true;
      return true;
    });
  }

  function profileOverrideChecked() {
    var check = document.getElementById("profile-overrides-enabled");
    return Boolean(check && check.checked);
  }

  function updateProfileOverrideBadge() {
    var badge = document.getElementById("profile-overrides-badge");
    if (!badge) return;
    var active = profileOverrideChecked() && Object.keys(state.project.profile_overrides || {}).length > 0;
    badge.textContent = T(active ? "project.profile_overrides_active" : "project.profile_overrides_inherit", active ? "Override active" : "Inheriting profile");
    badge.className = "badge " + (active ? "text-bg-warning" : "text-bg-secondary");
  }

  function setProfileOverrideFieldsEnabled(enabled) {
    var fieldset = document.getElementById("profile-overrides-fields");
    var reset = document.getElementById("reset-profile-overrides");
    if (fieldset) fieldset.disabled = !enabled;
    if (reset) reset.disabled = !enabled;
  }

  function fillProfileOverrideFields() {
    var base = state.profileMap[state.project.profile] || {};
    var overrides = state.project.profile_overrides || {};
    var effective = Object.assign({}, base, overrides);
    var check = document.getElementById("profile-overrides-enabled");
    if (check) check.checked = Object.keys(overrides).length > 0;
    function setValue(id, value) {
      var input = document.getElementById(id);
      if (input) input.value = value === undefined || value === null ? "" : value;
    }
    setValue("profile-override-dialect", effective.dialect || "tags");
    setValue("profile-override-token-limit", effective.token_limit || 77);
    setValue("profile-override-artist-prefix", effective.artist_prefix || "");
    setValue("profile-override-quality-tags", (effective.quality_tags || []).join(", "));
    setValue("profile-override-negative-defaults", (effective.negative_defaults || []).join(", "));
    setValue("profile-override-nl-quality", effective.nl_quality || "");
    setValue("profile-override-weight-min", effective.weight_min === undefined ? 0.5 : effective.weight_min);
    setValue("profile-override-weight-max", effective.weight_max === undefined ? 1.6 : effective.weight_max);
    setProfileOverrideFieldsEnabled(Boolean(check && check.checked));
    updateProfileOverrideBadge();
  }

  function collectProfileOverrides() {
    var check = document.getElementById("profile-overrides-enabled");
    if (!check || !check.checked) {
      state.project.profile_overrides = {};
      updateProfileOverrideBadge();
      return {};
    }
    var base = state.profileMap[state.project.profile] || {};
    function val(id) {
      var input = document.getElementById(id);
      return input ? input.value : "";
    }
    var tokenLimit = Number(val("profile-override-token-limit"));
    var weightMin = Number(val("profile-override-weight-min"));
    var weightMax = Number(val("profile-override-weight-max"));
    var overrides = {
      dialect: val("profile-override-dialect") || base.dialect || "tags",
      quality_tags: splitTagInput(val("profile-override-quality-tags")),
      negative_defaults: splitTagInput(val("profile-override-negative-defaults")),
      nl_quality: String(val("profile-override-nl-quality") || "").trim(),
      token_limit: Number.isFinite(tokenLimit) && tokenLimit > 0 ? Math.round(tokenLimit) : (base.token_limit || 77),
      weight_min: Number.isFinite(weightMin) ? weightMin : (base.weight_min === undefined ? 0.5 : base.weight_min),
      weight_max: Number.isFinite(weightMax) ? weightMax : (base.weight_max === undefined ? 1.6 : base.weight_max),
      artist_prefix: String(val("profile-override-artist-prefix") || "").trim()
    };
    state.project.profile_overrides = overrides;
    updateProfileOverrideBadge();
    return overrides;
  }

  function onProfileOverrideInput() {
    if (!profileOverrideChecked()) return;
    collectProfileOverrides();
    markDirty();
  }

  function initProfileOverrides() {
    var check = document.getElementById("profile-overrides-enabled");
    if (!check) return;
    check.addEventListener("change", function () {
      if (check.checked) {
        setProfileOverrideFieldsEnabled(true);
        collectProfileOverrides();
      } else {
        state.project.profile_overrides = {};
        fillProfileOverrideFields();
      }
      markDirty();
    });
    var fieldset = document.getElementById("profile-overrides-fields");
    if (fieldset) {
      fieldset.addEventListener("input", onProfileOverrideInput);
      fieldset.addEventListener("change", onProfileOverrideInput);
    }
    var reset = document.getElementById("reset-profile-overrides");
    if (reset) {
      reset.addEventListener("click", function () {
        state.project.profile_overrides = {};
        fillProfileOverrideFields();
        markDirty();
      });
    }
    fillProfileOverrideFields();
  }

  function markDirty() {
    state.dirty = true;
    if (state.project && window.Studio && window.Studio.savePageState) {
      window.Studio.savePageState("project-draft", Object.assign({}, state.project, buildPayload()));
    }
    var badge = document.getElementById("project-save-state");
    if (badge) {
      badge.textContent = T("project.unsaved", "Unsaved changes");
      badge.className = "badge text-bg-warning";
    }
  }

  function markSaved() {
    state.dirty = false;
    if (window.Studio && window.Studio.clearPageState) window.Studio.clearPageState("project-draft");
    var badge = document.getElementById("project-save-state");
    if (badge) {
      badge.textContent = T("common.saved", "Saved");
      badge.className = "badge text-bg-success";
    }
  }

  function setAlerts(type, message) {
    var target = document.getElementById("project-alerts");
    if (!target) return;
    if (!message) { target.innerHTML = ""; return; }
    target.innerHTML = '<div class="alert alert-' + ESC(type) + ' py-2 mb-0" role="alert">' + ESC(message) + "</div>";
  }

  function clearAlerts() { setAlerts("secondary", ""); }

  function setSaveError(message) {
    setAlerts("danger", message);
  }

  function searchText(option) {
    var labels = option.label || {};
    return fold([
      option.id || "",
      labels.es || "",
      labels.en || "",
      option.nl || "",
      (option.tags || []).join(" "),
      option.color || "",
      option.size || "",
      option.style || "",
      option.shape || ""
    ].join(" "));
  }

  function optionChipHtml(option, inputAttributes, checked) {
    var attrs = [];
    Object.keys(inputAttributes || {}).forEach(function (key) {
      attrs.push(key + '="' + ESC(inputAttributes[key]) + '"');
    });
    var color = String(option.color || "");
    var swatch = /^#[0-9a-fA-F]{3,8}$/.test(color)
      ? '<span class="option-swatch" style="background:' + ESC(color) + '" title="' + ESC(color) + '"></span>'
      : "";
    var configTitle = optionConfigParts(option).join(" · ");
    var configAttrs =
      ' data-option-weight="' + ESC(optionDefaultWeight(option)) + '"' +
      (option.color ? ' data-option-color="' + ESC(option.color) + '"' : "") +
      (option.size ? ' data-option-size="' + ESC(option.size) + '"' : "") +
      (option.style ? ' data-option-style="' + ESC(option.style) + '"' : "") +
      (option.shape ? ' data-option-shape="' + ESC(option.shape) + '"' : "");
    return (
      '<label class="option-chip" data-search="' + ESC(searchText(option)) + '" title="' + ESC(configTitle) + '"' + configAttrs + ">" +
      '<input type="checkbox" ' + attrs.join(" ") + ' data-option-id="' + ESC(option.id) + '" value="' + ESC(option.id) + '" ' + (checked ? "checked" : "") + ">" +
      '<span class="chip-dot"></span>' + swatch + '<span>' + ESC(optionLabel(option)) + "</span></label>"
    );
  }

  // ---------------------------------------------------------------------
  // Top-level fields
  // ---------------------------------------------------------------------

  function bindTopControls() {
    var title = document.getElementById("project-title");
    var profile = document.getElementById("project-profile");
    var iface = document.getElementById("project-interface");
    var mode = document.getElementById("project-content-mode");
    var rating = document.getElementById("project-content-rating");
    var rawPositive = document.getElementById("raw-positive");
    var negative = document.getElementById("negative");
    var rawNegative = document.getElementById("raw-negative");
    var useBreak = document.getElementById("use-break");

    title.value = state.project.title || "";
    profile.value = state.project.profile || "sdxl";
    iface.value = state.project.interface || "a1111";
    mode.value = state.project.content_mode || "sfw";
    rating.value = state.project.content_rating || "safe";
    rawPositive.value = state.project.raw_positive || "";
    negative.value = state.project.negative || "";
    rawNegative.value = state.project.raw_negative || "";
    useBreak.checked = Boolean(state.project.use_break);

    title.addEventListener("input", function () {
      state.project.title = title.value;
      document.title = title.value + " · SD Prompter Studio";
      markDirty();
    });
    profile.addEventListener("change", function () {
      state.project.profile = profile.value;
      var badge = document.getElementById("prompt-profile-badge");
      if (badge) badge.textContent = profile.value;
      if (!profileOverrideChecked()) fillProfileOverrideFields();
      updateRecipePlaceholders();
      markDirty();
    });
    iface.addEventListener("change", function () {
      state.project.interface = iface.value;
      markDirty();
    });
    mode.addEventListener("change", function () {
      state.project.content_mode = mode.value;
      markDirty();
      var refreshOptions = function () {
        renderSceneControls();
        renderSceneWeights();
        renderCharacters();
        renderZoneOptions();
        renderBodyShape();
      };
      if (mode.value === "nsfw" && window.Studio && !window.STUDIO.nsfwAck) {
        window.Studio.ensureNsfwGate().then(function () { refreshOptions(); }).catch(function () {});
      } else {
        refreshOptions();
      }
    });
    rating.addEventListener("change", function () {
      state.project.content_rating = rating.value;
      markDirty();
    });
    rawPositive.addEventListener("input", function () {
      state.project.raw_positive = rawPositive.value;
      markDirty();
    });
    negative.addEventListener("input", function () {
      state.project.negative = negative.value;
      markDirty();
    });
    rawNegative.addEventListener("input", function () {
      state.project.raw_negative = rawNegative.value;
      markDirty();
    });
    useBreak.addEventListener("change", function () {
      state.project.use_break = useBreak.checked;
      markDirty();
    });
  }

  // ---------------------------------------------------------------------
  // Scene controls
  // ---------------------------------------------------------------------

  function renderSceneControls() {
    var container = document.getElementById("scene-controls");
    if (!container) return;
    var categories = (state.taxonomy.scope && state.taxonomy.scope.scene) || [];
    var html = "";
    categories.forEach(function (category) {
      html += '<div class="controls-category mb-2" data-scene-category="' + ESC(category.id) + '">';
      html += '<div class="category-title">' + ESC(categoryLabel(category)) + "</div>";
      html += '<div class="studio-chip-grid">';
      (category.options || []).forEach(function (option) {
        if (option.adult && !adultOptionsVisible()) return;
        if (option.extreme && !extremeOptionsVisible()) return;
        html += optionChipHtml(option, { "data-scene-option": "1", "data-category": category.id }, (state.project.scene.options || []).indexOf(option.id) !== -1);
      });
      html += "</div></div>";
    });
    container.innerHTML = html;
    applySceneFilter();
  }

  function renderSceneWeights() {
    var target = document.getElementById("scene-weights");
    if (!target) return;
    var selected = (state.project.scene.options || []).map(function (id) { return state.optionMap[id]; }).filter(function (option) {
      return option && option.category !== "quality" && (!option.adult || adultOptionsVisible()) && (!option.extreme || extremeOptionsVisible());
    });
    if (!selected.length) {
      target.innerHTML = '<span class="text-body-secondary">' + ESC(T("project.no_weights", "Select options to adjust their weights.")) + "</span>";
      return;
    }
    var html = '<div class="d-flex flex-wrap gap-2">';
    selected.forEach(function (option) {
      var key = "scene:" + option.id;
      var weight = (state.project.weights && state.project.weights[key] !== undefined) ? state.project.weights[key] : optionDefaultWeight(option);
      html += '<div class="d-flex align-items-center gap-1 border rounded px-2 py-1">' +
        '<span class="small">' + ESC(optionLabel(option)) + "</span>" +
        '<input class="form-control form-control-sm option-weight" type="number" min="0" max="4" step="0.05" style="width:82px" data-weight-scope="scene" data-option-id="' + ESC(option.id) + '" value="' + ESC(weight) + '">' +
        "</div>";
    });
    html += "</div>";
    target.innerHTML = html;
  }

  function applySceneFilter() {
    var input = document.getElementById("scene-search");
    var container = document.getElementById("scene-controls");
    if (!input || !container) return;
    var query = fold(input.value.trim());
    container.querySelectorAll(".controls-category").forEach(function (category) {
      var visible = 0;
      category.querySelectorAll(".option-chip").forEach(function (chip) {
        var match = !query || (chip.dataset.search || "").indexOf(query) !== -1;
        chip.style.display = match ? "" : "none";
        if (match) visible++;
      });
      category.style.display = visible ? "" : "none";
    });
  }

  // ---------------------------------------------------------------------
  // Characters
  // ---------------------------------------------------------------------

  function newCharacter() {
    var random = "";
    try {
      random = (window.crypto && window.crypto.randomUUID) ? window.crypto.randomUUID() : ("c" + Date.now() + Math.random().toString(16).slice(2, 8));
    } catch (error) {
      random = "c" + Date.now();
    }
    return {
      id: random,
      name: T("project.character_name", "Name") + " " + ((state.project.characters || []).length + 1),
      gender: "female",
      age_class: "unknown",
      identity: "",
      raw_tags: "",
      options: []
    };
  }

  function characterWeightsHtml(character) {
    var selected = (character.options || []).map(function (id) { return state.optionMap[id]; }).filter(function (option) {
      return option && option.scope === "character" && (!option.adult || adultOptionsVisible()) && (!option.extreme || extremeOptionsVisible());
    });
    if (!selected.length) {
      return '<span class="text-body-secondary">' + ESC(T("project.no_weights", "Select options to adjust their weights.")) + "</span>";
    }
    var html = '<div class="d-flex flex-wrap gap-2">';
    selected.forEach(function (option) {
      var key = "char:" + character.id + ":" + option.id;
      var weight = (state.project.weights && state.project.weights[key] !== undefined) ? state.project.weights[key] : optionDefaultWeight(option);
      html += '<div class="d-flex align-items-center gap-1 border rounded px-2 py-1">' +
        '<span class="small">' + ESC(optionLabel(option)) + "</span>" +
        '<input class="form-control form-control-sm option-weight" type="number" min="0" max="4" step="0.05" style="width:82px" data-weight-scope="char" data-char-id="' + ESC(character.id) + '" data-option-id="' + ESC(option.id) + '" value="' + ESC(weight) + '">' +
        "</div>";
    });
    html += "</div>";
    return html;
  }

  function characterOptionChipHtml(character, category, option) {
    return optionChipHtml(option, {
      "data-char-option": "1",
      "data-char-id": character.id,
      "data-category": category.id,
      "data-char-option-input": "1"
    }, (character.options || []).indexOf(option.id) !== -1);
  }

  function renderCharacterCard(character, index) {
    var categories = (state.taxonomy.scope && state.taxonomy.scope.character) || [];
    var html = '<div class="character-card mb-3" data-character-card="' + ESC(character.id) + '">';
    html += '<div class="character-head"><div class="fw-semibold character-title">' + ESC(character.name || (T("project.character_name", "Name") + " " + (index + 1))) + '</div>' +
      '<div class="d-flex flex-wrap gap-2">' +
      '<button type="button" class="btn btn-sm btn-outline-secondary" data-tag-bank-character="' + ESC(character.id) + '"><i class="bi bi-tags me-1"></i>' + ESC(T("project.tag_bank", "Tag bank")) + "</button>" +
      '<button type="button" class="btn btn-sm btn-outline-danger" data-remove-character="' + ESC(character.id) + '"><i class="bi bi-trash me-1"></i>' + ESC(T("project.remove_character", "Remove")) + "</button>" +
      "</div></div>";
    html += '<div class="row g-2 mb-2">' +
      '<div class="col-12 col-md-6"><label class="form-label small text-body-secondary" for="character-name-' + ESC(character.id) + '">' + ESC(T("project.character_name", "Name")) + '</label><input class="form-control form-control-sm character-name" id="character-name-' + ESC(character.id) + '" data-char-field="name" data-char-id="' + ESC(character.id) + '" value="' + ESC(character.name || "") + '"></div>' +
      '<div class="col-6 col-md-3"><label class="form-label small text-body-secondary" for="character-gender-' + ESC(character.id) + '">' + ESC(T("project.character_gender", "Gender")) + '</label><select class="form-select form-select-sm character-gender" id="character-gender-' + ESC(character.id) + '" data-char-field="gender" data-char-id="' + ESC(character.id) + '">' +
      "<option value=\"female\"" + (character.gender === "female" ? " selected" : "") + ">" + ESC(T("project.character_gender_female", "Female")) + "</option>" +
      "<option value=\"male\"" + (character.gender === "male" ? " selected" : "") + ">" + ESC(T("project.character_gender_male", "Male")) + "</option>" +
      "<option value=\"other\"" + (character.gender === "other" || !character.gender ? " selected" : "") + ">" + ESC(T("project.character_gender_other", "Other")) + "</option></select></div>" +
      '<div class="col-6 col-md-3"><label class="form-label small text-body-secondary" for="character-age-' + ESC(character.id) + '">' + ESC(T("project.character_age", "Age class")) + '</label><select class="form-select form-select-sm character-age" id="character-age-' + ESC(character.id) + '" data-char-field="age_class" data-char-id="' + ESC(character.id) + '">' +
      "<option value=\"unknown\"" + (character.age_class === "unknown" || !character.age_class ? " selected" : "") + ">" + ESC(T("project.character_age_unknown", "Unknown")) + "</option>" +
      "<option value=\"minor\"" + (character.age_class === "minor" ? " selected" : "") + ">" + ESC(T("project.character_minor", "Minor")) + "</option>" +
      "<option value=\"adult\"" + (character.age_class === "adult" ? " selected" : "") + ">" + ESC(T("project.character_adult", "Adult")) + "</option></select></div>" +
      "</div>";
    html += '<div class="mb-2"><label class="form-label small text-body-secondary" for="character-identity-' + ESC(character.id) + '">' + ESC(T("project.identity", "Identity tags")) + '</label><input class="form-control form-control-sm character-identity" id="character-identity-' + ESC(character.id) + '" data-char-field="identity" data-char-id="' + ESC(character.id) + '" placeholder="original character, hatsune miku" value="' + ESC(character.identity || "") + '"></div>';
    html += '<div class="mb-2"><label class="form-label small text-body-secondary" for="character-raw-' + ESC(character.id) + '">' + ESC(T("project.extra_tags", "Extra character tags")) + '</label><input class="form-control form-control-sm character-raw" id="character-raw-' + ESC(character.id) + '" data-char-field="raw_tags" data-char-id="' + ESC(character.id) + '" value="' + ESC(character.raw_tags || "") + '"></div>';
    html += '<div class="mb-2"><input class="form-control form-control-sm char-search" type="search" data-char-id="' + ESC(character.id) + '" placeholder="' + ESC(T("project.search_options", "Filter options by words…")) + '"></div>';
    html += '<div class="character-options">';
    categories.forEach(function (category) {
      html += '<div class="controls-category mb-2" data-character-category="' + ESC(category.id) + '"><div class="category-title">' + ESC(categoryLabel(category)) + '</div><div class="studio-chip-grid">';
      (category.options || []).forEach(function (option) {
        if (option.adult && !adultOptionsVisible()) return;
        if (option.extreme && !extremeOptionsVisible()) return;
        html += characterOptionChipHtml(character, category, option);
      });
      html += "</div></div>";
    });
    html += "</div>";
    html += '<div class="mt-2"><div class="studio-section-title">' + ESC(T("project.weights", "Weights")) + '</div><div class="character-weights" data-character-weights="' + ESC(character.id) + '">' + characterWeightsHtml(character) + "</div></div>";
    html += "</div>";
    return html;
  }

  function renderCharacters() {
    var container = document.getElementById("characters");
    if (!container) return;
    var characters = state.project.characters || [];
    if (!characters.length) {
      container.innerHTML = '<div class="text-center text-body-secondary py-4"><i class="bi bi-people display-5 d-block mb-2"></i>' + ESC(T("project.no_characters", "No characters yet.")) + "</div>";
      refreshSilhouetteCharacters();
      return;
    }
    container.innerHTML = characters.map(renderCharacterCard).join("");
    refreshSilhouetteCharacters();
  }

  function findCharacter(id) {
    return (state.project.characters || []).find(function (character) { return character.id === id; }) || null;
  }

  function syncCharacterCheckboxes(characterId) {
    var character = findCharacter(characterId);
    if (!character) return;
    var selected = character.options || [];
    document.querySelectorAll('input[data-char-option][data-char-id="' + characterId.replace(/"/g, '\\"') + '"]').forEach(function (input) {
      input.checked = selected.indexOf(input.dataset.optionId) !== -1;
    });
  }

  function syncSceneCheckboxes() {
    var selected = state.project.scene.options || [];
    document.querySelectorAll("input[data-scene-option]").forEach(function (input) {
      input.checked = selected.indexOf(input.dataset.optionId) !== -1;
    });
  }

  function refreshCharacterWeights(characterId) {
    var character = findCharacter(characterId);
    if (!character) return;
    document.querySelectorAll('[data-character-weights="' + characterId.replace(/"/g, '\\"') + '"]').forEach(function (element) {
      element.innerHTML = characterWeightsHtml(character);
    });
  }

  function handleSceneOptionChange(input) {
    var optionId = input.dataset.optionId;
    var option = state.optionMap[optionId];
    if (!option) return;
    if (!Array.isArray(state.project.scene.options)) state.project.scene.options = [];
    if (input.checked) {
      if (option.category === "quality") {
        state.project.scene.options = state.project.scene.options.filter(function (id) { return (state.optionMap[id] || {}).category !== "quality"; });
      }
      if (state.project.scene.options.indexOf(optionId) === -1) state.project.scene.options.push(optionId);
    } else {
      state.project.scene.options = state.project.scene.options.filter(function (id) { return id !== optionId; });
      var hasQuality = state.project.scene.options.some(function (id) { return (state.optionMap[id] || {}).category === "quality"; });
      if (option.category === "quality" && !hasQuality) state.project.scene.options.push("quality_high");
    }
    syncSceneCheckboxes();
    syncQualityControls();
    renderSceneWeights();
    markDirty();
  }

  function handleCharacterOptionChange(input) {
    var character = findCharacter(input.dataset.charId);
    var optionId = input.dataset.optionId;
    var option = state.optionMap[optionId];
    if (!character || !option) return;
    if (!Array.isArray(character.options)) character.options = [];
    if (input.checked) {
      if (option.category === "age_presentation") {
        character.options = character.options.filter(function (id) { return (state.optionMap[id] || {}).category !== "age_presentation"; });
      }
      if (character.options.indexOf(optionId) === -1) character.options.push(optionId);
    } else {
      character.options = character.options.filter(function (id) { return id !== optionId; });
    }
    syncCharacterCheckboxes(character.id);
    refreshCharacterWeights(character.id);
    markDirty();
  }

  function updateCharacterField(input) {
    var character = findCharacter(input.dataset.charId);
    if (!character) return;
    var field = input.dataset.charField;
    character[field] = input.value;
    if (field === "name") {
      var title = document.querySelector('[data-character-card="' + character.id.replace(/"/g, '\\"') + '"] .character-title');
      if (title) title.textContent = input.value || character.name;
      var select = document.getElementById("silhouette-character");
      if (select) {
        var option = select.querySelector('option[value="' + character.id.replace(/"/g, '\\"') + '"]');
        if (option) option.textContent = input.value || character.id;
      }
    }
    if (field === "raw_tags") {
      var silhouette = selectedSilhouetteCharacter();
      if (silhouette && silhouette.id === character.id) renderSilhouetteRawTags();
    }
    markDirty();
  }

  function filterCharacterChips(card, query) {
    var folded = fold(query.trim());
    card.querySelectorAll("[data-character-category]").forEach(function (category) {
      var visible = 0;
      category.querySelectorAll(".option-chip").forEach(function (chip) {
        var match = !folded || (chip.dataset.search || "").indexOf(folded) !== -1;
        chip.style.display = match ? "" : "none";
        if (match) visible++;
      });
      category.style.display = visible ? "" : "none";
    });
  }

  // ---------------------------------------------------------------------
  // Recipe
  // ---------------------------------------------------------------------

  var RECIPE_FIELDS = [
    ["checkpoint", "recipe-checkpoint", "text"],
    ["vae", "recipe-vae", "text"],
    ["encoder", "recipe-encoder", "text"],
    ["sampler", "recipe-sampler", "text"],
    ["scheduler", "recipe-scheduler", "text"],
    ["steps", "recipe-steps", "number"],
    ["cfg", "recipe-cfg", "number"],
    ["seed", "recipe-seed", "number"],
    ["width", "recipe-width", "number"],
    ["height", "recipe-height", "number"],
    ["upscaler", "recipe-upscaler", "text"],
    ["adetailer", "recipe-adetailer", "text"],
    ["init_image", "recipe-init-image", "text"],
    ["denoise", "recipe-denoise", "number"],
    ["init_mask", "recipe-init-mask", "text"],
    ["mask_grow", "recipe-mask-grow", "number"],
    ["upscale_factor", "recipe-upscale-factor", "number"],
    ["controlnet", "recipe-controlnet", "text"],
    ["prediction", "recipe-prediction", "text"],
    ["workflow_template", "recipe-workflow-template", "text"],
    ["regional_backend", "recipe-regional-backend", "text"]
  ];

  function renderRecipeFields() {
    if (!state.project.recipe) state.project.recipe = {};
    RECIPE_FIELDS.forEach(function (entry) {
      var field = document.getElementById(entry[1]);
      if (!field) return;
      var value = state.project.recipe[entry[0]];
      field.value = value === undefined || value === null ? "" : value;
    });
    renderLoraList();
    renderEmbeddingList();
    updateRecipePlaceholders();
  }

  function updateRecipePlaceholders() {
    var defaults = profileDefaults(state.project.profile);
    RECIPE_FIELDS.forEach(function (entry) {
      var field = document.getElementById(entry[1]);
      if (!field) return;
      var value = defaults[entry[0]];
      field.placeholder = value === undefined || value === null ? "" : String(value);
    });
  }

  function renderLoraList() {
    var container = document.getElementById("lora-list");
    if (!container) return;
    if (!state.project.recipe) state.project.recipe = {};
    if (!Array.isArray(state.project.recipe.loras)) state.project.recipe.loras = [];
    container.innerHTML = state.project.recipe.loras.map(function (item, index) {
      return '<div class="border rounded p-2 mb-2 lora-row" data-lora-index="' + index + '">' +
        '<div class="row g-1 align-items-end">' +
        '<div class="col-12 col-md-5"><label class="form-label small text-body-secondary">' + ESC(T("project.lora_name", "Asset name")) + '</label><input class="form-control form-control-sm" data-lora-field="name" data-lora-index="' + index + '" list="asset-names" value="' + ESC(item.name || "") + '"></div>' +
        '<div class="col-4 col-md-2"><label class="form-label small text-body-secondary">' + ESC(T("project.lora_weight", "Weight")) + '</label><input class="form-control form-control-sm" type="number" step="0.05" data-lora-field="weight" data-lora-index="' + index + '" value="' + ESC(item.weight !== undefined ? item.weight : 1) + '"></div>' +
        '<div class="col-8 col-md-4"><label class="form-label small text-body-secondary">' + ESC(T("project.lora_trigger", "Trigger words")) + '</label><input class="form-control form-control-sm" data-lora-field="trigger" data-lora-index="' + index + '" value="' + ESC(item.trigger || "") + '"></div>' +
        '<div class="col-12 col-md-1 d-grid"><button class="btn btn-sm btn-outline-danger" type="button" data-remove-lora="' + index + '"><i class="bi bi-trash"></i></button></div>' +
        "</div></div>";
    }).join("");
  }

  function renderEmbeddingList() {
    var container = document.getElementById("embedding-list");
    if (!container) return;
    if (!state.project.recipe) state.project.recipe = {};
    if (!Array.isArray(state.project.recipe.embeddings)) state.project.recipe.embeddings = [];
    container.innerHTML = state.project.recipe.embeddings.map(function (item, index) {
      return '<div class="border rounded p-2 mb-2 embedding-row" data-embedding-index="' + index + '">' +
        '<div class="row g-1 align-items-end">' +
        '<div class="col-9"><label class="form-label small text-body-secondary">' + ESC(T("project.embedding_name", "Embedding name")) + '</label><input class="form-control form-control-sm" data-embedding-field="name" data-embedding-index="' + index + '" list="asset-names" value="' + ESC(item.name || "") + '"></div>' +
        '<div class="col-3"><label class="form-label small text-body-secondary">' + ESC(T("project.embedding_weight", "Weight")) + '</label><input class="form-control form-control-sm" type="number" step="0.05" data-embedding-field="weight" data-embedding-index="' + index + '" value="' + ESC(item.weight !== undefined ? item.weight : 1) + '"></div>' +
        "</div><button class=\"btn btn-sm btn-outline-danger mt-1\" type=\"button\" data-remove-embedding=\"" + index + "\"><i class=\"bi bi-trash\"></i></button></div>";
    }).join("");
  }

  function loadAssetNames() {
    if (!window.STUDIO.urls.assets) return;
    window.Studio.apiFetch("GET", window.STUDIO.urls.assets).then(function (data) {
      var datalist = document.getElementById("asset-names");
      if (!datalist) return;
      var seen = {};
      var html = "";
      (data.assets || []).forEach(function (asset) {
        [asset.name, asset.filename].forEach(function (name) {
          if (!name || seen[name]) return;
          seen[name] = true;
          html += '<option value="' + ESC(name) + '"></option>';
        });
      });
      datalist.innerHTML = html;
    }).catch(function () {});
  }

  async function applyCheckpointDefaults() {
    var field = document.getElementById("recipe-checkpoint");
    var value = String((field && field.value) || "").trim();
    if (!value || !window.STUDIO.urls.assets) return;
    var data;
    try {
      data = await window.Studio.apiFetch("GET", window.STUDIO.urls.assets + "?type=checkpoint&q=" + encodeURIComponent(value));
    } catch (error) {
      return;
    }
    var asset = (data.assets || []).find(function (item) {
      return [item.name, item.filename].map(function (name) { return String(name || "").toLowerCase(); }).indexOf(value.toLowerCase()) !== -1;
    });
    if (!asset || !asset.recipe_defaults && !asset.recommended_profile) return;
    var defaults = asset.recipe_defaults || {};
    var filled = [];
    [["sampler", "recipe-sampler"], ["scheduler", "recipe-scheduler"], ["steps", "recipe-steps"], ["cfg", "recipe-cfg"], ["prediction", "recipe-prediction"]].forEach(function (entry) {
      var input = document.getElementById(entry[1]);
      if (!input) return;
      var suggested = defaults[entry[0]];
      if (suggested === undefined || suggested === null || suggested === "") return;
      if (String(input.value || "").trim() === "") {
        input.value = suggested;
        filled.push(entry[0]);
      }
    });
    if (filled.length) {
      window.Studio.toast("info", T("project.checkpoint_defaults_applied", "Checkpoint defaults applied") + ": " + filled.join(", "));
      var hint = document.getElementById("recipe-defaults-hint");
      if (hint) {
        hint.textContent = asset.name + " · " + filled.join(", ");
        hint.classList.remove("d-none");
      }
    }
    var profileHint = document.getElementById("recipe-profile-hint");
    if (profileHint) {
      profileHint.innerHTML = "";
      profileHint.classList.add("d-none");
      if (asset.recommended_profile && asset.recommended_profile !== state.project.profile) {
        profileHint.classList.remove("d-none");
        var span = document.createElement("span");
        span.className = "text-body-secondary";
        span.textContent = T("project.recommended_profile_hint", "This checkpoint recommends the profile") + " ";
        var code = document.createElement("code");
        code.textContent = asset.recommended_profile;
        var button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn-sm btn-outline-accent ms-2";
        button.innerHTML = '<i class="bi bi-arrow-repeat me-1"></i>' + ESC(T("project.apply_recommended_profile", "Apply profile"));
        button.addEventListener("click", function () {
          var select = document.getElementById("project-profile");
          if (!select) return;
          select.value = asset.recommended_profile;
          select.dispatchEvent(new Event("change", { bubbles: true }));
          profileHint.classList.add("d-none");
          window.Studio.toast("success", T("project.profile_applied", "Profile applied."));
        });
        profileHint.appendChild(span);
        profileHint.appendChild(code);
        profileHint.appendChild(button);
      }
    }
  }

  // ---------------------------------------------------------------------
  // Silhouette and layers
  // ---------------------------------------------------------------------

  function refreshSilhouetteCharacters() {
    var select = document.getElementById("silhouette-character");
    if (!select) return;
    var characters = state.project.characters || [];
    var selected = select.value;
    select.innerHTML = characters.map(function (character) {
      return '<option value="' + ESC(character.id) + '">' + ESC(character.name || character.id) + "</option>";
    }).join("");
    if (selected && characters.some(function (character) { return character.id === selected; })) {
      select.value = selected;
    } else if (characters.length) {
      select.value = characters[0].id;
    }
    renderSilhouetteExtraOptions();
    renderSilhouetteRawTags();
    renderZoneOptions();
    renderBodyShape();
  }

  function renderSilhouetteRawTags() {
    var field = document.getElementById("silhouette-character-raw");
    if (!field) return;
    var character = selectedSilhouetteCharacter();
    field.value = character ? String(character.raw_tags || "") : "";
    field.disabled = !character;
  }

  function selectedSilhouetteCharacter() {
    var select = document.getElementById("silhouette-character");
    if (!select || !select.value) return null;
    return findCharacter(select.value);
  }

  function renderSilhouetteExtraOptions() {
    var container = document.getElementById("silhouette-extra-options");
    if (!container) return;
    var character = selectedSilhouetteCharacter();
    if (!character) {
      container.innerHTML = '<span class="text-body-secondary">' + ESC(T("project.no_characters", "No characters yet.")) + "</span>";
      return;
    }
    var html = "";
    SILHOUETTE_EXTRA_CATEGORIES.forEach(function (categoryId) {
      var category = state.categoryMap[categoryId];
      if (!category) return;
      html += '<div class="controls-category mb-2" data-character-category="' + ESC(categoryId) + '"><div class="category-title">' + ESC(categoryLabel(category)) + '</div><div class="studio-chip-grid">';
      (category.options || []).forEach(function (option) {
        if (option.adult && !adultOptionsVisible()) return;
        if (option.extreme && !extremeOptionsVisible()) return;
        html += characterOptionChipHtml(character, category, option);
      });
      html += "</div></div>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("project.no_selected_options", "No options for this zone.")) + "</span>";
    container.innerHTML = html;
  }

  function renderZoneOptions() {
    var container = document.getElementById("zone-options");
    var label = document.getElementById("zone-label");
    if (!container) return;
    if (label) label.textContent = T("zone." + state.activeZone, state.activeZone);
    var character = selectedSilhouetteCharacter();
    if (!character) {
      container.innerHTML = '<span class="text-body-secondary">' + ESC(T("project.no_characters", "No characters yet.")) + "</span>";
      renderSilhouetteExtraOptions();
      return;
    }
    var categories = ZONE_CATEGORIES[state.activeZone] || [];
    var html = "";
    categories.forEach(function (categoryId) {
      var category = state.categoryMap[categoryId];
      if (!category) return;
      html += '<div class="controls-category mb-2" data-character-category="' + ESC(categoryId) + '"><div class="category-title">' + ESC(categoryLabel(category)) + '</div><div class="studio-chip-grid">';
      (category.options || []).forEach(function (option) {
        if (option.adult && !adultOptionsVisible()) return;
        if (option.extreme && !extremeOptionsVisible()) return;
        html += characterOptionChipHtml(character, category, option);
      });
      html += "</div></div>";
    });
    if (!html) html = '<span class="text-body-secondary">' + ESC(T("project.no_selected_options", "No options for this zone.")) + "</span>";
    container.innerHTML = html;
    renderSilhouetteExtraOptions();
  }

  // ---------------------------------------------------------------------
  // Body shape sliders (Fit / Curvy / Thin / Soft) -> taxonomy build options
  // ---------------------------------------------------------------------

  var BODY_SHAPE_AXES = ["fit", "curvy", "thin", "soft"];
  var BODY_SHAPE_LABELS = { fit: "Fit", curvy: "Curvy", thin: "Thin", soft: "Soft" };
  var BODY_SHAPE_DIRECTIONS = { fit: [0, -1], thin: [1, 0], soft: [0, 1], curvy: [-1, 0] };

  function bodyShapeOf(character) {
    if (!character) return null;
    if (!character.body_shape || typeof character.body_shape !== "object") character.body_shape = {};
    BODY_SHAPE_AXES.forEach(function (axis) {
      var value = Number(character.body_shape[axis]);
      character.body_shape[axis] = Number.isFinite(value) ? Math.max(0, Math.min(1, value)) : 0;
    });
    return character.body_shape;
  }

  function bodyShapeSvg(shape) {
    var size = 220;
    var center = 110;
    var radius = 82;
    var html = '<svg class="body-shape-svg" viewBox="0 0 ' + size + " " + size + '" role="img" aria-label="' + ESC(T("project.body_shape", "Body shape")) + '">';
    [0.2, 0.4, 0.6, 0.8, 1].forEach(function (ring) {
      html += '<circle cx="' + center + '" cy="' + center + '" r="' + (radius * ring) + '" class="body-shape-ring"></circle>';
    });
    var points = [];
    BODY_SHAPE_AXES.forEach(function (axis) {
      var dir = BODY_SHAPE_DIRECTIONS[axis];
      var value = shape[axis] || 0;
      html += '<line x1="' + center + '" y1="' + center + '" x2="' + (center + dir[0] * radius) + '" y2="' + (center + dir[1] * radius) + '" class="body-shape-axis"></line>';
      [0.2, 0.4, 0.6, 0.8, 1].forEach(function (ring) {
        var active = value > 0 && Math.abs(value - ring) < 0.051;
        var cx = center + dir[0] * radius * ring;
        var cy = center + dir[1] * radius * ring;
        html += '<circle cx="' + cx + '" cy="' + cy + '" r="' + (active ? 6 : 3.5) + '" class="body-shape-dot' + (active ? " active" : "") + '" data-body-dot="' + axis + ":" + ring + '"></circle>';
      });
      if (value > 0) points.push([center + dir[0] * radius * value, center + dir[1] * radius * value]);
      html += '<text x="' + (center + dir[0] * (radius + 22)) + '" y="' + (center + dir[1] * (radius + 22) + 4) + '" text-anchor="middle" class="body-shape-label">' + ESC(T("project.body_" + axis, BODY_SHAPE_LABELS[axis])) + "</text>";
    });
    if (points.length >= 2) {
      html += '<polygon points="' + points.map(function (point) { return point.join(","); }).join(" ") + '" class="body-shape-poly"></polygon>';
    }
    html += "</svg>";
    return html;
  }

  function renderBodyShape() {
    var container = document.getElementById("body-shape-chart");
    if (!container) return;
    var character = selectedSilhouetteCharacter();
    if (!character) {
      container.innerHTML = '<span class="text-body-secondary small">' + ESC(T("project.no_characters", "No characters yet.")) + "</span>";
      BODY_SHAPE_AXES.forEach(function (axis) {
        var input = document.getElementById("body-" + axis);
        if (input) {
          input.value = "0";
          input.disabled = true;
        }
      });
      return;
    }
    var shape = bodyShapeOf(character);
    BODY_SHAPE_AXES.forEach(function (axis) {
      var input = document.getElementById("body-" + axis);
      if (input) {
        input.disabled = false;
        input.value = String(Math.round(shape[axis] * 100));
      }
    });
    var active = BODY_SHAPE_AXES.filter(function (axis) { return shape[axis] > 0; });
    var readout = active.length
      ? active.map(function (axis) { return T("project.body_" + axis, BODY_SHAPE_LABELS[axis]) + " " + Math.round(shape[axis] * 100) + "%"; }).join(" · ")
      : T("project.body_shape_none", "No body shape emphasis (off)");
    container.innerHTML = bodyShapeSvg(shape) + '<div class="small text-body-secondary text-center mt-1">' + ESC(readout) + "</div>";
  }

  function setBodyShapeAxis(axis, value) {
    var character = selectedSilhouetteCharacter();
    if (!character) return;
    var shape = bodyShapeOf(character);
    shape[axis] = Math.max(0, Math.min(1, Number(value) || 0));
    markDirty();
    renderBodyShape();
  }

  function initBodyShape() {
    var presets = document.getElementById("body-shape-presets");
    if (presets) presets.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-body-preset]") : null;
      if (!button) return;
      var character = selectedSilhouetteCharacter();
      if (!character) return;
      var value = Number(button.getAttribute("data-body-preset") || 0);
      var shape = bodyShapeOf(character);
      BODY_SHAPE_AXES.forEach(function (axis) { shape[axis] = Math.max(0, Math.min(1, value)); });
      markDirty();
      renderBodyShape();
    });
    var chart = document.getElementById("body-shape-chart");
    if (chart) chart.addEventListener("click", function (event) {
      var dot = event.target.closest ? event.target.closest("[data-body-dot]") : null;
      if (!dot) return;
      var parts = String(dot.getAttribute("data-body-dot") || "").split(":");
      var axis = parts[0];
      var ring = Number(parts[1] || 0);
      if (BODY_SHAPE_AXES.indexOf(axis) === -1) return;
      var character = selectedSilhouetteCharacter();
      if (!character) return;
      var current = bodyShapeOf(character)[axis] || 0;
      setBodyShapeAxis(axis, Math.abs(current - ring) < 0.051 ? 0 : ring);
    });
    document.querySelectorAll("[data-body-axis]").forEach(function (input) {
      input.addEventListener("input", function () {
        setBodyShapeAxis(input.getAttribute("data-body-axis"), Number(input.value) / 100);
      });
    });
    renderBodyShape();
  }

  function layerShapeSvg(layer) {
    var width = Number(layer.width) || 100;
    var height = Number(layer.height) || 70;
    var color = /^#[0-9a-fA-F]{3,8}$/.test(String(layer.color || "")) ? layer.color : "#6ea8fe";
    var fillOpacity = 0.72;
    var strokeActive = layer.id === state.activeLayerId ? ' stroke="#ffffff" stroke-width="3" vector-effect="non-scaling-stroke"' : ' stroke="rgba(255,255,255,0.25)" stroke-width="1" vector-effect="non-scaling-stroke"';
    if (layer.type === "hat") {
      return '<path d="M' + (-width / 2) + ' ' + (height * 0.12) + ' Q 0 ' + (-height * 0.8) + ' ' + (width / 2) + ' ' + (height * 0.12) +
        ' L ' + (width * 0.65) + ' ' + (height * 0.35) + ' Q 0 ' + (height * 0.02) + ' ' + (-width * 0.65) + ' ' + (height * 0.35) +
        ' Z" fill="' + ESC(color) + '" fill-opacity="' + fillOpacity + '"' + strokeActive + "></path>";
    }
    if (layer.type === "sword") {
      return '<g fill="' + ESC(color) + '" fill-opacity="' + fillOpacity + '"' + strokeActive + '>' +
        '<rect x="' + (-width * 0.16) + '" y="' + (-height * 0.5) + '" width="' + (width * 0.32) + '" height="' + (height * 0.82) + '" rx="3"></rect>' +
        '<rect x="' + (-width * 0.5) + '" y="' + (height * 0.22) + '" width="' + width + '" height="' + (height * 0.07) + '" rx="3"></rect>' +
        '<rect x="' + (-width * 0.1) + '" y="' + (height * 0.29) + '" width="' + (width * 0.2) + '" height="' + (height * 0.2) + '" rx="3"></rect>' +
        "</g>";
    }
    if (layer.type === "book") {
      return '<rect x="' + (-width / 2) + '" y="' + (-height / 2) + '" width="' + width + '" height="' + height + '" rx="5" fill="' + ESC(color) + '" fill-opacity="' + fillOpacity + '"' + strokeActive + "></rect>" +
        '<line x1="0" y1="' + (-height / 2 + 5) + '" x2="0" y2="' + (height / 2 - 5) + '" stroke="rgba(0,0,0,0.25)" stroke-width="1.5"></line>';
    }
    if (layer.type === "aura") {
      return '<ellipse cx="0" cy="0" rx="' + (width / 2) + '" ry="' + (height / 2) + '" fill="' + ESC(color) + '" fill-opacity="0.16" stroke="' + ESC(color) + '" stroke-width="2" stroke-dasharray="8 6"' + (layer.id === state.activeLayerId ? ' stroke-width="4"' : "") + "></ellipse>";
    }
    return '<rect x="' + (-width / 2) + '" y="' + (-height / 2) + '" width="' + width + '" height="' + height + '" rx="8" fill="' + ESC(color) + '" fill-opacity="' + fillOpacity + '"' + strokeActive + "></rect>";
  }

  function layerShapeElement(layer) {
    var x = Number(layer.x) || 260;
    var y = Number(layer.y) || 300;
    var rotation = Number(layer.rotation) || 0;
    var width = Number(layer.width) || 100;
    var height = Number(layer.height) || 70;
    var scaleX = layer.type === "custom" || layer.type === "book" || layer.type === "aura" ? 1 : (width / (LAYER_DEFAULTS[layer.type] ? LAYER_DEFAULTS[layer.type].width : width || 1));
    var scaleY = layer.type === "custom" || layer.type === "book" || layer.type === "aura" ? 1 : (height / (LAYER_DEFAULTS[layer.type] ? LAYER_DEFAULTS[layer.type].height : height || 1));
    return '<g class="layer-shape" data-layer-id="' + ESC(layer.id) + '" transform="translate(' + x + " " + y + ") rotate(" + rotation + ") scale(" + (Number.isFinite(scaleX) ? scaleX : 1) + " " + (Number.isFinite(scaleY) ? scaleY : 1) + ')">' +
      layerShapeSvg(layer) + "<title>" + ESC(layer.label || layer.type || "layer") + "</title></g>";
  }

  function renderLayers() {
    var svgGroup = document.getElementById("silhouette-layers");
    var list = document.getElementById("layer-list");
    if (!svgGroup) return;
    normalizeLayers();
    var layers = state.project.silhouette.layers;
    if (state.activeLayerId && !layers.some(function (layer) { return layer.id === state.activeLayerId; })) {
      state.activeLayerId = null;
    }
    svgGroup.innerHTML = layers.map(layerShapeElement).join("");
    if (list) {
      list.innerHTML = layers.length ? layers.map(function (layer, index) {
        return '<button type="button" class="layer-item w-100 text-start border-0' + (layer.id === state.activeLayerId ? " active" : "") + '" data-select-layer="' + ESC(layer.id) + '"><span>' + ESC(layer.label || layer.type || "layer") + "</span><span class=\"text-body-secondary\">#" + (index + 1) + "</span></button>";
      }).join("") : '<div class="text-body-secondary small">' + ESC(T("project.no_layers", "No layers yet.")) + "</div>";
    }
    var editor = document.getElementById("layer-editor");
    var active = layers.find(function (layer) { return layer.id === state.activeLayerId; });
    if (editor) {
      editor.classList.toggle("d-none", !active);
      if (active) {
        document.getElementById("layer-width").value = active.width;
        document.getElementById("layer-height").value = active.height;
        document.getElementById("layer-rotation").value = active.rotation || 0;
        document.getElementById("layer-color").value = /^#[0-9a-fA-F]{6}$/.test(active.color || "") ? active.color : "#6ea8fe";
      }
    }
    var undo = document.getElementById("undo-layer");
    var redo = document.getElementById("redo-layer");
    if (undo) undo.disabled = state.layerHistoryIndex <= 0;
    if (redo) redo.disabled = state.layerHistoryIndex >= state.layerHistory.length - 1;
  }

  function snapshotLayers() {
    return JSON.parse(JSON.stringify(state.project.silhouette.layers || []));
  }

  function initializeLayerHistory() {
    state.layerHistory = [snapshotLayers()];
    state.layerHistoryIndex = 0;
  }

  function commitLayers() {
    var snapshot = snapshotLayers();
    state.layerHistory = state.layerHistory.slice(0, state.layerHistoryIndex + 1);
    state.layerHistory.push(snapshot);
    state.layerHistoryIndex = state.layerHistory.length - 1;
    markDirty();
    renderLayers();
  }

  function applyLayerSnapshot(snapshot) {
    state.project.silhouette.layers = JSON.parse(JSON.stringify(snapshot || []));
    if (state.activeLayerId && !state.project.silhouette.layers.some(function (layer) { return layer.id === state.activeLayerId; })) {
      state.activeLayerId = null;
    }
    renderLayers();
    markDirty();
  }

  function selectLayer(id) {
    state.activeLayerId = id || null;
    renderLayers();
  }

  function addLayer() {
    var typeSelect = document.getElementById("layer-type");
    var type = typeSelect ? typeSelect.value : "custom";
    var defaults = LAYER_DEFAULTS[type] || LAYER_DEFAULTS.custom;
    var layers = state.project.silhouette.layers;
    var layer = {
      id: "layer_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
      type: type,
      label: defaults.label + " " + (layers.length + 1),
      x: type === "hat" ? 260 : (type === "sword" ? 360 : (type === "book" ? 160 : 260)),
      y: type === "hat" ? 110 : (type === "sword" ? 330 : (type === "book" ? 330 : 330)),
      width: defaults.width,
      height: defaults.height,
      rotation: 0,
      color: defaults.color
    };
    layers.push(layer);
    state.activeLayerId = layer.id;
    commitLayers();
  }

  function deleteActiveLayer() {
    if (!state.activeLayerId) return;
    state.project.silhouette.layers = state.project.silhouette.layers.filter(function (layer) { return layer.id !== state.activeLayerId; });
    state.activeLayerId = null;
    commitLayers();
  }

  function duplicateActiveLayer() {
    var active = state.project.silhouette.layers.find(function (layer) { return layer.id === state.activeLayerId; });
    if (!active) return;
    var clone = JSON.parse(JSON.stringify(active));
    clone.id = "layer_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    clone.label = (active.label || active.type) + " copy";
    clone.x = (Number(active.x) || 0) + 24;
    clone.y = (Number(active.y) || 0) + 24;
    state.project.silhouette.layers.push(clone);
    state.activeLayerId = clone.id;
    commitLayers();
  }

  function clientToSvg(svg, clientX, clientY) {
    var point = svg.createSVGPoint();
    point.x = clientX;
    point.y = clientY;
    var matrix = svg.getScreenCTM();
    if (!matrix) return { x: clientX, y: clientY };
    var transformed = point.matrixTransform(matrix.inverse());
    return { x: transformed.x, y: transformed.y };
  }

  function bindLayerDrag() {
    var svg = document.getElementById("silhouette-svg");
    if (!svg) return;
    svg.addEventListener("pointerdown", function (event) {
      var shape = event.target.closest ? event.target.closest(".layer-shape") : null;
      if (!shape) return;
      event.preventDefault();
      event.stopPropagation();
      var layerId = shape.getAttribute("data-layer-id");
      var layer = state.project.silhouette.layers.find(function (item) { return item.id === layerId; });
      if (!layer) return;
      selectLayer(layerId);
      var liveShape = svg.querySelector('.layer-shape[data-layer-id="' + layerId + '"]');
      if (!liveShape) return;
      var start = clientToSvg(svg, event.clientX, event.clientY);
      var origin = { x: Number(layer.x) || 0, y: Number(layer.y) || 0 };
      function move(moveEvent) {
        var current = clientToSvg(svg, moveEvent.clientX, moveEvent.clientY);
        layer.x = origin.x + (current.x - start.x);
        layer.y = origin.y + (current.y - start.y);
        liveShape.setAttribute("transform", "translate(" + layer.x + " " + layer.y + ") rotate(" + (Number(layer.rotation) || 0) + ")");
      }
      function end() {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", end);
        commitLayers();
        markDirty();
      }
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", end, { once: true });
    });
  }

  function initSilhouette() {
    var svg = document.getElementById("silhouette-svg");
    if (!svg) return;
    normalizeLayers();
    var select = document.getElementById("silhouette-character");
    if (select) select.addEventListener("change", renderZoneOptions);
    if (select) select.addEventListener("change", renderBodyShape);
    if (select) select.addEventListener("change", renderSilhouetteRawTags);
    var silhouetteRaw = document.getElementById("silhouette-character-raw");
    if (silhouetteRaw) silhouetteRaw.addEventListener("input", function () {
      var character = selectedSilhouetteCharacter();
      if (!character) return;
      character.raw_tags = silhouetteRaw.value;
      var main = document.getElementById("character-raw-" + character.id);
      if (main) main.value = silhouetteRaw.value;
      markDirty();
    });
    svg.querySelectorAll(".silhouette-zone").forEach(function (zone) {
      zone.addEventListener("click", function (event) {
        event.stopPropagation();
        state.activeZone = zone.dataset.zone || "torso";
        svg.querySelectorAll(".silhouette-zone").forEach(function (other) { other.classList.toggle("selected", other === zone); });
        renderZoneOptions();
      });
    });
    var add = document.getElementById("add-layer");
    if (add) add.addEventListener("click", addLayer);
    var del = document.getElementById("delete-layer");
    if (del) del.addEventListener("click", deleteActiveLayer);
    var dup = document.getElementById("duplicate-layer");
    if (dup) dup.addEventListener("click", duplicateActiveLayer);
    var undo = document.getElementById("undo-layer");
    if (undo) undo.addEventListener("click", function () {
      if (state.layerHistoryIndex > 0) {
        state.layerHistoryIndex--;
        applyLayerSnapshot(state.layerHistory[state.layerHistoryIndex]);
      }
    });
    var redo = document.getElementById("redo-layer");
    if (redo) redo.addEventListener("click", function () {
      if (state.layerHistoryIndex < state.layerHistory.length - 1) {
        state.layerHistoryIndex++;
        applyLayerSnapshot(state.layerHistory[state.layerHistoryIndex]);
      }
    });
    var list = document.getElementById("layer-list");
    if (list) list.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-select-layer]") : null;
      if (!button) return;
      selectLayer(button.getAttribute("data-select-layer"));
    });
    bindLayerDrag();
    initializeLayerHistory();
    renderLayers();
    renderZoneOptions();
    initBodyShape();
    initSilhouetteRegions();
  }

  function updateActiveLayerFromEditor() {
    var active = state.project.silhouette.layers.find(function (layer) { return layer.id === state.activeLayerId; });
    if (!active) return;
    var width = Number(document.getElementById("layer-width").value);
    var height = Number(document.getElementById("layer-height").value);
    var rotation = Number(document.getElementById("layer-rotation").value);
    var color = document.getElementById("layer-color").value;
    if (Number.isFinite(width) && width > 0) active.width = width;
    if (Number.isFinite(height) && height > 0) active.height = height;
    if (Number.isFinite(rotation)) active.rotation = rotation;
    if (/^#[0-9a-fA-F]{6}$/.test(color)) active.color = color;
    commitLayers();
  }

  // ---------------------------------------------------------------------
  // Generic option / field events
  // ---------------------------------------------------------------------

  function onDocumentInput(event) {
    var target = event.target;
    if (!target) return;
    if (target.matches && target.matches("[data-char-field]")) {
      updateCharacterField(target);
      return;
    }
    if (target.matches && target.matches(".char-search")) {
      var card = target.closest("[data-character-card]");
      if (card) filterCharacterChips(card, target.value);
      return;
    }
    if (target.matches && target.matches(".recipe-field")) {
      var key = target.dataset.recipeKey;
      var type = target.dataset.recipeType || "text";
      if (!state.project.recipe) state.project.recipe = {};
      if (target.value === "") {
        delete state.project.recipe[key];
      } else if (type === "number") {
        var parsed = Number(target.value);
        state.project.recipe[key] = Number.isFinite(parsed) ? parsed : target.value;
      } else {
        state.project.recipe[key] = target.value;
      }
      markDirty();
      return;
    }
    if (target.matches && target.matches("[data-lora-field]")) {
      var loraIndex = Number(target.dataset.loraIndex);
      var lora = (state.project.recipe && state.project.recipe.loras) ? state.project.recipe.loras[loraIndex] : null;
      if (!lora) return;
      var loraField = target.dataset.loraField;
      if (loraField === "weight") {
        lora.weight = target.value === "" ? 1 : Number(target.value);
      } else {
        lora[loraField] = target.value;
      }
      markDirty();
      return;
    }
    if (target.matches && target.matches("[data-embedding-field]")) {
      var embeddingIndex = Number(target.dataset.embeddingIndex);
      var embedding = (state.project.recipe && state.project.recipe.embeddings) ? state.project.recipe.embeddings[embeddingIndex] : null;
      if (!embedding) return;
      var embeddingField = target.dataset.embeddingField;
      embedding[embeddingField] = embeddingField === "weight" ? (target.value === "" ? 1 : Number(target.value)) : target.value;
      markDirty();
    }
  }

  function onDocumentChange(event) {
    var target = event.target;
    if (!target) return;
    if (target.matches && target.matches("[data-scene-option]")) {
      handleSceneOptionChange(target);
      return;
    }
    if (target.matches && target.matches("[data-char-option]")) {
      handleCharacterOptionChange(target);
      return;
    }
    if (target.matches && target.matches(".option-weight")) {
      var scope = target.dataset.weightScope;
      var optionId = target.dataset.optionId;
      var key = scope === "scene" ? ("scene:" + optionId) : ("char:" + target.dataset.charId + ":" + optionId);
      if (!state.project.weights) state.project.weights = {};
      if (target.value === "") {
        delete state.project.weights[key];
      } else {
        var value = Number(target.value);
        if (!Number.isFinite(value)) value = 1;
        value = Math.max(0, Math.min(4, value));
        target.value = value;
        var fallback = optionDefaultWeight(state.optionMap[optionId]);
        if (Math.abs(value - fallback) < 0.001) delete state.project.weights[key];
        else state.project.weights[key] = value;
      }
      markDirty();
      return;
    }
    if (target.matches && target.matches("[data-char-field]")) {
      updateCharacterField(target);
      return;
    }
    if (target.id && ["layer-width", "layer-height", "layer-rotation", "layer-color"].indexOf(target.id) !== -1) {
      updateActiveLayerFromEditor();
    }
  }

  function onDocumentClick(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var tagBankCharacter = target.closest("[data-tag-bank-character]");
    if (tagBankCharacter) {
      var characterForBank = tagBankCharacter.getAttribute("data-tag-bank-character");
      openTagBank("all", { characterId: characterForBank });
      return;
    }
    var removeCharacter = target.closest("[data-remove-character]");
    if (removeCharacter) {
      var characterId = removeCharacter.getAttribute("data-remove-character");
      var character = findCharacter(characterId);
      if (!character) return;
      Swal.fire({
        icon: "warning",
        title: T("project.remove_character_title", "Remove character?"),
        html: ESC(character.name || characterId),
        showCancelButton: true,
        confirmButtonText: T("common.delete", "Delete"),
        cancelButtonText: T("common.cancel", "Cancel"),
        confirmButtonColor: "#dc3545"
      }).then(function (result) {
        if (!result.isConfirmed) return;
        state.project.characters = state.project.characters.filter(function (item) { return item.id !== characterId; });
        if (state.project.weights) {
          Object.keys(state.project.weights).forEach(function (key) {
            if (key.indexOf("char:" + characterId + ":") === 0) delete state.project.weights[key];
          });
        }
        (state.project.pages || []).forEach(function (page) {
          (page.panels || []).forEach(function (panel) {
            if (Array.isArray(panel.characters)) {
              panel.characters = panel.characters.filter(function (id) { return id !== characterId; });
            }
          });
        });
        (state.project.regions || []).forEach(function (region) {
          if (Array.isArray(region.characters)) {
            region.characters = region.characters.filter(function (id) { return id !== characterId; });
          }
        });
        renderCharacters();
        loadNegativePresets();
        markDirty();
      });
      return;
    }
    var removeLora = target.closest("[data-remove-lora]");
    if (removeLora) {
      var index = Number(removeLora.getAttribute("data-remove-lora"));
      if (state.project.recipe && Array.isArray(state.project.recipe.loras)) {
        state.project.recipe.loras.splice(index, 1);
        renderLoraList();
        markDirty();
      }
      return;
    }
    var removeEmbedding = target.closest("[data-remove-embedding]");
    if (removeEmbedding) {
      var eIndex = Number(removeEmbedding.getAttribute("data-remove-embedding"));
      if (state.project.recipe && Array.isArray(state.project.recipe.embeddings)) {
        state.project.recipe.embeddings.splice(eIndex, 1);
        renderEmbeddingList();
        markDirty();
      }
    }
  }

  // ---------------------------------------------------------------------
  // Page planner
  // ---------------------------------------------------------------------

  function pageUid(prefix) {
    return prefix + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  }

  function pageClamp(value) {
    return Math.max(0, Math.min(1, Number(value) || 0));
  }

  function pageDefaultTitle(index) {
    return T("project.page_default", "Page") + " " + (index + 1);
  }

  function pageCharacterName(character, index) {
    return character.name || (T("project.character_name", "Character") + " " + (index + 1));
  }

  function makePagePanel(box) {
    return {
      id: pageUid("pn"),
      x: pageClamp(box[0]),
      y: pageClamp(box[1]),
      width: pageClamp(box[2]),
      height: pageClamp(box[3]),
      prompt: "",
      negative: "",
      environment: "",
      dialogue: "",
      caption: "",
      characters: []
    };
  }

  function pageCharacterSet(panel) {
    var set = {};
    (panel.characters || []).forEach(function (id) { set[id] = true; });
    return set;
  }

  function pageCharacterOptions(panel, characters) {
    if (!characters.length) {
      return '<div class="small text-body-secondary">' + ESC(T("project.page_no_characters", "No characters defined in the project.")) + "</div>";
    }
    var selected = pageCharacterSet(panel);
    return '<div class="d-flex flex-wrap gap-3">' + characters.map(function (character, index) {
      return '<label class="form-check form-check-inline"><input class="form-check-input" type="checkbox" data-panel-character="' + ESC(character.id) + '" ' + (selected[character.id] ? "checked" : "") + '><span class="form-check-label">' + ESC(pageCharacterName(character, index)) + "</span></label>";
    }).join("") + "</div>";
  }

  function pagePanelEditorHtml(panel, panelIndex, characters) {
    var value = function (key) { return ESC(panel[key] || ""); };
    var coord = function (key) { return Math.round(pageClamp(panel[key]) * 100); };
    return '<details class="page-panel-editor" data-panel-id="' + ESC(panel.id) + '">' +
      '<summary class="small fw-semibold">' + ESC(T("project.page_panel", "Panel")) + " " + (panelIndex + 1) + "</summary>" +
      '<div class="pt-2">' +
      '<div class="row g-2">' +
      '<div class="col-12"><label class="form-label small">' + ESC(T("project.page_prompt", "Panel prompt")) + '</label><textarea class="form-control form-control-sm prompt-box" rows="3" data-panel-field="prompt">' + value("prompt") + "</textarea></div>" +
      '<div class="col-12"><label class="form-label small">' + ESC(T("project.page_negative", "Panel negative")) + '</label><textarea class="form-control form-control-sm prompt-box" rows="2" data-panel-field="negative">' + value("negative") + "</textarea></div>" +
      '<div class="col-12 col-md-6"><label class="form-label small">' + ESC(T("project.page_environment", "Environment / setting")) + '</label><input class="form-control form-control-sm" type="text" data-panel-field="environment" value="' + value("environment") + '"></div>' +
      '<div class="col-12 col-md-6"><label class="form-label small">' + ESC(T("project.page_dialogue", "Dialogue")) + '</label><input class="form-control form-control-sm" type="text" data-panel-field="dialogue" value="' + value("dialogue") + '"></div>' +
      '<div class="col-12 col-md-6"><label class="form-label small">' + ESC(T("project.page_caption", "Narration / caption")) + '</label><input class="form-control form-control-sm" type="text" data-panel-field="caption" value="' + value("caption") + '"></div>' +
      "</div>" +
      '<div class="mt-3"><div class="form-label small">' + ESC(T("project.page_characters", "Characters in this panel")) + "</div>" + pageCharacterOptions(panel, characters) + "</div>" +
      '<div class="mt-3">' +
      '<div class="form-label small">' + ESC(T("project.page_box", "Position and size (%)")) + "</div>" +
      '<div class="row g-2">' +
      ["x", "y", "width", "height"].map(function (key) {
        var labelKey = { x: "project.page_x", y: "project.page_y", width: "project.page_width", height: "project.page_height" }[key];
        var fallback = { x: "X", y: "Y", width: "W", height: "H" }[key];
        return '<div class="col-3"><label class="form-label small">' + ESC(T(labelKey, fallback)) + '</label><input class="form-control form-control-sm" type="number" min="0" max="100" step="1" data-panel-coord="' + key + '" value="' + coord(key) + '"></div>';
      }).join("") +
      "</div></div>" +
      '<div class="d-flex justify-content-end mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-remove-panel><i class="bi bi-trash me-1"></i>' + ESC(T("project.page_remove_panel", "Remove panel")) + "</button></div>" +
      "</div></details>";
  }

  function pageWireframeSvg(page) {
    var width = 300;
    var height = 420;
    var html = '<svg class="page-wireframe-svg" viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="' + ESC(page.title || T("project.page_default", "Page")) + '">';
    html += '<rect class="page-wireframe-bg" x="0" y="0" width="' + width + '" height="' + height + '" rx="3"></rect>';
    (page.panels || []).forEach(function (panel, index) {
      var x = pageClamp(panel.x) * width;
      var y = pageClamp(panel.y) * height;
      var w = pageClamp(panel.width) * width;
      var h = pageClamp(panel.height) * height;
      html += '<g><rect class="page-wireframe-panel" x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="2"></rect>' +
        '<text class="page-wireframe-label" x="' + (x + 9) + '" y="' + (y + 23) + '">' + (index + 1) + "</text></g>";
    });
    html += '<text class="page-wireframe-order" x="8" y="' + (height - 10) + '">' + (page.reading_order === "rtl" ? "←" : "→") + "</text>";
    html += "</svg>";
    return html;
  }

  function pageRenderAvailable() {
    var list = document.getElementById("pages-list");
    return Boolean(list && list.getAttribute("data-page-render-available") === "true");
  }

  function pageRenderBackendLabel() {
    var list = document.getElementById("pages-list");
    return (list && list.getAttribute("data-page-render-label")) || "A1111/Forge";
  }

  function pageRenderResultHtml(pageId) {
    var render = state.pageRenders && state.pageRenders[pageId];
    if (!render || !render.image_url) return "";
    var url = render.image_url;
    var alt = ESC(T("project.page_render_alt", "Rendered page"));
    return '<div class="mt-3" data-page-render-result>' +
      '<img class="img-fluid rounded border" src="' + ESC(url) + '" alt="' + alt + '" loading="lazy">' +
      '<div class="d-flex flex-wrap gap-2 mt-2">' +
      '<a class="btn btn-sm btn-outline-secondary" href="' + ESC(url) + '" target="_blank" rel="noopener"><i class="bi bi-box-arrow-up-right me-1" aria-hidden="true"></i>' + ESC(T("project.page_render_open", "Open PNG")) + "</a>" +
      '<a class="btn btn-sm btn-outline-secondary" href="' + ESC(render.download_url || (url + "?download=1")) + '"><i class="bi bi-download me-1" aria-hidden="true"></i>' + ESC(T("project.page_render_download", "Download PNG")) + "</a>" +
      "</div></div>";
  }

  function pageCardHtml(page, pageIndex, characters) {
    var title = page.title || pageDefaultTitle(pageIndex);
    var panels = page.panels || [];
    var renderAvailable = pageRenderAvailable();
    var renderTitle = renderAvailable
      ? T("project.page_render_hint", "The backend generates each panel; the Studio composes the page.")
      : T("project.page_render_disabled", "Configure an A1111/Forge backend in Settings to render pages.");
    var renderDisabled = renderAvailable ? "" : " disabled";
    return '<div class="page-card studio-card" data-page-id="' + ESC(page.id) + '">' +
      '<div class="card-header d-flex flex-wrap justify-content-between align-items-center gap-2">' +
      '<div class="d-flex flex-wrap align-items-center gap-2 flex-grow-1"><span class="badge text-bg-secondary">' + ESC(pageDefaultTitle(pageIndex)) + '</span><input class="form-control form-control-sm" style="max-width:22rem" type="text" data-page-title value="' + ESC(title) + '" aria-label="' + ESC(T("project.page_title", "Page title")) + '"></div>' +
      '<div class="d-flex flex-wrap align-items-center gap-2">' +
      '<select class="form-select form-select-sm w-auto" data-page-reading-order aria-label="' + ESC(T("project.page_reading_order", "Reading order")) + '">' +
      '<option value="ltr"' + (page.reading_order !== "rtl" ? " selected" : "") + ">" + ESC(T("project.page_ltr", "Left to right")) + "</option>" +
      '<option value="rtl"' + (page.reading_order === "rtl" ? " selected" : "") + ">" + ESC(T("project.page_rtl", "Right to left")) + "</option></select>" +
      '<button class="btn btn-sm btn-outline-danger" type="button" data-remove-page title="' + ESC(T("project.page_remove", "Remove page")) + '"><i class="bi bi-trash"></i></button>' +
      "</div></div>" +
      '<div class="card-body"><div class="row g-3"><div class="col-12 col-lg-4">' +
      '<div class="page-wireframe" data-page-wireframe>' + pageWireframeSvg(page) + "</div>" +
      '<div class="d-flex flex-wrap gap-2 mt-2">' +
      '<button class="btn btn-sm btn-outline-accent" type="button" data-add-panel><i class="bi bi-plus-lg me-1"></i>' + ESC(T("project.page_add_panel", "Add panel")) + "</button>" +
      '<button class="btn btn-sm btn-accent" type="button" data-render-page title="' + ESC(renderTitle) + '"' + renderDisabled + '><i class="bi bi-magic me-1"></i>' + ESC(T("project.page_render", "Render page (A1111/Forge)")) + "</button>" +
      "</div>" +
      '<p class="small text-body-secondary mt-2 mb-0">' + ESC(T("project.page_compiled_hint", "Panel prompts are compiled from the profile, selected panel characters, environment and panel prompt for page rendering and ZIP export.")) + "</p>" +
      pageRenderResultHtml(page.id) +
      '</div><div class="col-12 col-lg-8"><div class="d-flex flex-column gap-2">' +
      panels.map(function (panel, panelIndex) { return pagePanelEditorHtml(panel, panelIndex, characters); }).join("") +
      "</div></div></div></div></div>";
  }

  function renderPages() {
    var list = document.getElementById("pages-list");
    if (!list) return;
    var pages = state.project.pages || [];
    var characters = state.project.characters || [];
    document.getElementById("pages-empty").classList.toggle("d-none", pages.length > 0);
    list.innerHTML = pages.map(function (page, index) { return pageCardHtml(page, index, characters); }).join("");
  }

  function findPage(pageId) {
    return (state.project.pages || []).find(function (page) { return page.id === pageId; }) || null;
  }

  function findPanel(page, panelId) {
    return (page.panels || []).find(function (panel) { return panel.id === panelId; }) || null;
  }

  function refreshPageWireframe(card, page) {
    var target = card ? card.querySelector("[data-page-wireframe]") : null;
    if (target) target.innerHTML = pageWireframeSvg(page);
  }

  function nextPanelBox(page) {
    var candidates = [[0, 0, 0.5, 0.5], [0.5, 0, 0.5, 0.5], [0, 0.5, 0.5, 0.5], [0.5, 0.5, 0.5, 0.5]];
    var best = candidates[0];
    var bestOverlap = Infinity;
    candidates.forEach(function (box) {
      var overlap = 0;
      (page.panels || []).forEach(function (panel) {
        var x1 = Math.max(box[0], panel.x || 0);
        var y1 = Math.max(box[1], panel.y || 0);
        var x2 = Math.min(box[0] + box[2], (panel.x || 0) + (panel.width || 0));
        var y2 = Math.min(box[1] + box[3], (panel.y || 0) + (panel.height || 0));
        if (x2 > x1 && y2 > y1) overlap += (x2 - x1) * (y2 - y1);
      });
      if (overlap < bestOverlap) { bestOverlap = overlap; best = box; }
    });
    return best;
  }

  function addPage() {
    var select = document.getElementById("new-page-layout");
    var layoutKey = select ? select.value : "single";
    var boxes = (state.pageLayouts && state.pageLayouts[layoutKey]) || (state.pageLayouts && state.pageLayouts.single) || [[0, 0, 1, 1]];
    if (!Array.isArray(state.project.pages)) state.project.pages = [];
    var page = {
      id: pageUid("pg"),
      title: pageDefaultTitle(state.project.pages.length),
      reading_order: "ltr",
      layout: layoutKey,
      panels: boxes.map(makePagePanel)
    };
    state.project.pages.push(page);
    markDirty();
    renderPages();
  }

  function handlePagesFieldEvent(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var card = target.closest("[data-page-id]");
    if (!card) return;
    var page = findPage(card.getAttribute("data-page-id"));
    if (!page) return;
    if (target.matches("[data-page-title]")) {
      page.title = target.value;
      markDirty();
      return;
    }
    if (target.matches("[data-page-reading-order]")) {
      page.reading_order = target.value === "rtl" ? "rtl" : "ltr";
      refreshPageWireframe(card, page);
      markDirty();
      return;
    }
    var panelEl = target.closest("[data-panel-id]");
    if (!panelEl) return;
    var panel = findPanel(page, panelEl.getAttribute("data-panel-id"));
    if (!panel) return;
    if (target.matches("[data-panel-field]")) {
      panel[target.getAttribute("data-panel-field")] = target.value;
      markDirty();
      return;
    }
    if (target.matches("[data-panel-coord]")) {
      var key = target.getAttribute("data-panel-coord");
      panel[key] = pageClamp(Number(target.value) / 100);
      refreshPageWireframe(card, page);
      markDirty();
      return;
    }
    if (target.matches("[data-panel-character]")) {
      var characterId = target.getAttribute("data-panel-character");
      if (!Array.isArray(panel.characters)) panel.characters = [];
      var index = panel.characters.indexOf(characterId);
      if (target.checked && index === -1) panel.characters.push(characterId);
      if (!target.checked && index !== -1) panel.characters.splice(index, 1);
      markDirty();
    }
  }

  async function confirmPageRemoval(text) {
    if (window.Swal) {
      var result = await Swal.fire({
        icon: "warning",
        title: text,
        showCancelButton: true,
        confirmButtonText: T("common.yes", "Yes"),
        cancelButtonText: T("common.cancel", "Cancel"),
        confirmButtonColor: "#dc3545"
      });
      return result.isConfirmed;
    }
    return window.confirm(text);
  }

  async function renderPage(pageId, button) {
    if (!pageRenderAvailable()) {
      window.Studio.toast("warning", T("project.page_render_disabled", "Configure an A1111/Forge backend in Settings to render pages."));
      return;
    }
    var page = findPage(pageId);
    if (!page) return;
    var count = (page.panels || []).length;
    var backend = pageRenderBackendLabel();
    var confirmText = T(
      "project.page_render_confirm",
      "Send the {count} panel prompts to {backend} and render this page? It may take several minutes; the image is generated by the external backend."
    ).replace("{count}", String(count)).replace("{backend}", backend);
    if (window.Swal) {
      var confirmation = await Swal.fire({
        icon: "question",
        title: T("project.page_render", "Render page"),
        text: confirmText,
        showCancelButton: true,
        confirmButtonText: T("common.yes", "Yes"),
        cancelButtonText: T("common.cancel", "Cancel")
      });
      if (!confirmation.isConfirmed) return;
    } else if (!window.confirm(confirmText)) {
      return;
    }
    var original = button.innerHTML;
    button.disabled = true;
    button.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>' + ESC(T("project.page_render_progress", "Rendering page…"));
    try {
      if (!(await ensureGateIfNeeded())) {
        button.disabled = false;
        button.innerHTML = original;
        return;
      }
      var url = window.STUDIO.urls.pageRender.replace("PROJECT_ID", encodeURIComponent(state.project.id));
      var data = await window.Studio.apiFetch("POST", url, { page_id: pageId, project: buildPayload() });
      state.pageRenders[pageId] = data.render || data;
      renderPages();
      window.Studio.toast("success", T("project.page_render_done", "Page rendered."));
    } catch (error) {
      button.disabled = false;
      button.innerHTML = original;
      if (error && error.code !== "nsfw_gate_required" && error.code !== "nsfw_cancelled") {
        window.Studio.showError(error.message, T("project.page_render_error", "Could not render the page"));
      }
    }
  }

  async function handlePagesClick(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var renderPageButton = target.closest("[data-render-page]");
    if (renderPageButton) {
      var renderCard = renderPageButton.closest("[data-page-id]");
      if (renderCard) await renderPage(renderCard.getAttribute("data-page-id"), renderPageButton);
      return;
    }
    var addPanel = target.closest("[data-add-panel]");
    if (addPanel) {
      var card = addPanel.closest("[data-page-id]");
      var page = card ? findPage(card.getAttribute("data-page-id")) : null;
      if (page) {
        page.panels = page.panels || [];
        page.panels.push(makePagePanel(nextPanelBox(page)));
        markDirty();
        renderPages();
      }
      return;
    }
    var removePanel = target.closest("[data-remove-panel]");
    if (removePanel) {
      var panelCard = removePanel.closest("[data-page-id]");
      var panelPage = panelCard ? findPage(panelCard.getAttribute("data-page-id")) : null;
      var panelEl = removePanel.closest("[data-panel-id]");
      if (panelPage && panelEl) {
        if ((panelPage.panels || []).length <= 1) {
          window.Studio.toast("warning", T("project.page_keep_one", "A page needs at least one panel."));
          return;
        }
        if (!(await confirmPageRemoval(T("project.page_remove_panel_confirm", "Remove this panel?")))) return;
        panelPage.panels = panelPage.panels.filter(function (panel) { return panel.id !== panelEl.getAttribute("data-panel-id"); });
        markDirty();
        renderPages();
      }
      return;
    }
    var removePage = target.closest("[data-remove-page]");
    if (removePage) {
      var removeCard = removePage.closest("[data-page-id]");
      if (!removeCard) return;
      if (!(await confirmPageRemoval(T("project.page_remove_confirm", "Remove this page and its panels?")))) return;
      var removeId = removeCard.getAttribute("data-page-id");
      state.project.pages = (state.project.pages || []).filter(function (page) { return page.id !== removeId; });
      if (state.pageRenders) delete state.pageRenders[removeId];
      markDirty();
      renderPages();
    }
  }

  async function loadPageRenders() {
    if (!window.STUDIO || !window.STUDIO.urls || !window.STUDIO.urls.pageRenders) return;
    try {
      var url = window.STUDIO.urls.pageRenders.replace("PROJECT_ID", encodeURIComponent(state.project.id));
      var data = await window.Studio.apiFetch("GET", url);
      (data.renders || []).forEach(function (render) {
        if (!render || !render.page_id || !render.image_url) return;
        if (!state.pageRenders[render.page_id]) state.pageRenders[render.page_id] = render;
      });
      renderPages();
    } catch (error) {
      // The page planner still works without render history (backend may be off).
    }
  }

  function initPages() {
    var addButton = document.getElementById("add-page");
    if (addButton) addButton.addEventListener("click", addPage);
    var list = document.getElementById("pages-list");
    if (list) {
      list.addEventListener("input", handlePagesFieldEvent);
      list.addEventListener("change", handlePagesFieldEvent);
      list.addEventListener("click", handlePagesClick);
    }
    document.addEventListener("shown.bs.tab", function (event) {
      if (event.target && event.target.getAttribute("data-bs-target") === "#tab-pages") renderPages();
    });
    renderPages();
    loadPageRenders();
  }

  // ---------------------------------------------------------------------
  // Regional prompting
  // ---------------------------------------------------------------------

  function regionHueAt(index) {
    var pcyc = -1;
    var cval = 0;
    var dlt = 0;
    for (var i = 0; i <= index; i++) {
      var ccyc = Math.ceil(Math.log2(i + 1));
      if (ccyc === 0) {
        cval = 0;
        pcyc = 0;
      } else if (pcyc !== ccyc) {
        dlt = 1 / Math.pow(2, ccyc);
        cval = dlt;
        pcyc = ccyc;
      } else {
        cval += 2 * dlt;
      }
    }
    return cval;
  }

  function regionHsvToRgb(h, s, v) {
    var i = Math.floor(h * 6);
    var f = h * 6 - i;
    var p = v * (1 - s);
    var q = v * (1 - f * s);
    var t = v * (1 - (1 - f) * s);
    var rgb;
    switch (i % 6) {
      case 0: rgb = [v, t, p]; break;
      case 1: rgb = [q, v, p]; break;
      case 2: rgb = [p, v, t]; break;
      case 3: rgb = [p, q, v]; break;
      case 4: rgb = [t, p, v]; break;
      default: rgb = [v, p, q];
    }
    return rgb.map(function (component) { return Math.floor(component * 256); });
  }

  function regionColor(index) {
    var rgb = regionHsvToRgb(regionHueAt(index), 0.5, 0.5);
    return "rgb(" + rgb.join(",") + ")";
  }

  function regionDefaultTitle(index) {
    return T("project.region_default", "Region") + " " + (index + 1);
  }

  function makeRegion(box, index) {
    return {
      id: pageUid("rg"),
      name: regionDefaultTitle(index),
      x: pageClamp(box[0]),
      y: pageClamp(box[1]),
      width: pageClamp(box[2]),
      height: pageClamp(box[3]),
      weight: 1.0,
      prompt: "",
      negative: "",
      characters: []
    };
  }

  function regionWireframeHtml(regions) {
    var width = 300;
    var height = 300;
    var html = '<svg class="region-wireframe-svg" viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="' + ESC(T("project.regions", "Regions")) + '">';
    html += '<rect class="page-wireframe-bg" x="0" y="0" width="' + width + '" height="' + height + '" rx="3"></rect>';
    (regions || []).forEach(function (region, index) {
      var x = pageClamp(region.x) * width;
      var y = pageClamp(region.y) * height;
      var w = pageClamp(region.width) * width;
      var h = pageClamp(region.height) * height;
      html += '<g><rect class="region-box" fill="' + regionColor(index) + '" x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="2"></rect>' +
        '<text class="region-label" x="' + (x + 8) + '" y="' + (y + 21) + '">' + (index + 1) + "</text></g>";
    });
    html += "</svg>";
    return html;
  }

  function regionCharacterOptions(region, characters) {
    if (!characters.length) {
      return '<div class="small text-body-secondary">' + ESC(T("project.page_no_characters", "No characters defined in the project.")) + "</div>";
    }
    var selected = pageCharacterSet(region);
    return '<div class="d-flex flex-wrap gap-3">' + characters.map(function (character, index) {
      return '<label class="form-check form-check-inline"><input class="form-check-input" type="checkbox" data-region-character="' + ESC(character.id) + '" ' + (selected[character.id] ? "checked" : "") + '><span class="form-check-label">' + ESC(pageCharacterName(character, index)) + "</span></label>";
    }).join("") + "</div>";
  }

  function regionCardHtml(region, index, characters) {
    var coord = function (key) { return Math.round(pageClamp(region[key]) * 100); };
    var color = regionColor(index);
    return '<details class="page-panel-editor" data-region-id="' + ESC(region.id) + '">' +
      '<summary class="small fw-semibold"><span class="region-swatch" style="background:' + color + '"></span> ' + ESC(region.name || regionDefaultTitle(index)) + "</summary>" +
      '<div class="pt-2">' +
      '<div class="row g-2">' +
      '<div class="col-12 col-md-8"><label class="form-label small">' + ESC(T("project.region_name", "Region name")) + '</label><input class="form-control form-control-sm" type="text" data-region-field="name" value="' + ESC(region.name || "") + '"></div>' +
      '<div class="col-12 col-md-4"><label class="form-label small">' + ESC(T("project.region_weight", "Prompt weight")) + '</label><input class="form-control form-control-sm" type="number" min="0.1" max="3" step="0.05" data-region-field="weight" value="' + ESC(region.weight || 1) + '"></div>' +
      '<div class="col-12"><label class="form-label small">' + ESC(T("project.region_prompt", "Region prompt")) + '</label><textarea class="form-control form-control-sm prompt-box" rows="2" data-region-field="prompt">' + ESC(region.prompt || "") + "</textarea></div>" +
      '<div class="col-12"><label class="form-label small">' + ESC(T("project.region_negative", "Region negative")) + '</label><textarea class="form-control form-control-sm prompt-box" rows="2" data-region-field="negative">' + ESC(region.negative || "") + "</textarea></div>" +
      "</div>" +
      '<div class="mt-3"><div class="form-label small">' + ESC(T("project.region_characters", "Associated characters")) + "</div>" + regionCharacterOptions(region, characters) +
      '<p class="small text-body-secondary mt-1 mb-0">' + ESC(T("project.region_characters_hint", "Characters are references for planning and safety checks; the region prompt is authored by you.")) + "</p></div>" +
      '<div class="mt-3"><div class="form-label small">' + ESC(T("project.region_box", "Position and size (%)")) + "</div>" +
      '<div class="row g-2">' +
      ["x", "y", "width", "height"].map(function (key) {
        var labelKey = { x: "project.page_x", y: "project.page_y", width: "project.page_width", height: "project.page_height" }[key];
        var fallback = { x: "X", y: "Y", width: "W", height: "H" }[key];
        return '<div class="col-3"><label class="form-label small">' + ESC(T(labelKey, fallback)) + '</label><input class="form-control form-control-sm" type="number" min="0" max="100" step="1" data-region-coord="' + key + '" value="' + coord(key) + '"></div>';
      }).join("") +
      "</div></div>" +
      '<div class="d-flex justify-content-end mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-remove-region><i class="bi bi-trash me-1"></i>' + ESC(T("project.region_remove", "Remove region")) + "</button></div>" +
      "</div></details>";
  }

  function renderRegions() {
    var list = document.getElementById("regions-list");
    var canvas = document.getElementById("region-canvas");
    if (!list || !canvas) return;
    var regions = state.project.regions || [];
    var characters = state.project.characters || [];
    document.getElementById("regions-empty").classList.toggle("d-none", regions.length > 0);
    canvas.innerHTML = regionWireframeHtml(regions);
    list.innerHTML = regions.map(function (region, index) { return regionCardHtml(region, index, characters); }).join("");
    renderSilhouetteRegions();
  }

  // ---------------------------------------------------------------------
  // Regions overlaid on the silhouette (same model as the Regions tab)
  // ---------------------------------------------------------------------

  var SILHOUETTE_WIDTH = 520;
  var SILHOUETTE_HEIGHT = 760;
  var SILHOUETTE_REGION_MIN = 24; // svg units

  function renderSilhouetteRegions() {
    var group = document.getElementById("silhouette-regions");
    if (!group) return;
    var regions = state.project.regions || [];
    group.innerHTML = regions.map(function (region, index) {
      var x = pageClamp(region.x) * SILHOUETTE_WIDTH;
      var y = pageClamp(region.y) * SILHOUETTE_HEIGHT;
      var w = Math.max(pageClamp(region.width) * SILHOUETTE_WIDTH, SILHOUETTE_REGION_MIN);
      var h = Math.max(pageClamp(region.height) * SILHOUETTE_HEIGHT, SILHOUETTE_REGION_MIN);
      var selected = state.activeSilRegion === region.id;
      return '<g class="silhouette-region' + (selected ? " selected" : "") + '" data-sil-region="' + ESC(region.id) + '">' +
        '<rect class="silhouette-region-box" x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="6" fill="' + regionColor(index) + '"></rect>' +
        '<text class="silhouette-region-label" x="' + (x + 12) + '" y="' + (y + 28) + '">' + (index + 1) + "</text>" +
        (selected ? '<rect class="silhouette-region-handle" data-sil-resize="1" x="' + (x + w - 10) + '" y="' + (y + h - 10) + '" width="20" height="20" rx="4"></rect>' : "") +
        "</g>";
    }).join("");
  }

  function regionModeButtonState() {
    var button = document.getElementById("silhouette-region-mode");
    var hint = document.getElementById("silhouette-region-hint");
    if (button) {
      button.classList.toggle("active", Boolean(state.regionDrawMode));
      button.classList.toggle("btn-outline-info", !state.regionDrawMode);
      button.classList.toggle("btn-info", Boolean(state.regionDrawMode));
    }
    if (hint) hint.classList.toggle("d-none", !state.regionDrawMode);
  }

  function silhouetteRegionDrag() {
    var svg = document.getElementById("silhouette-svg");
    if (!svg) return;
    svg.addEventListener("pointerdown", function (event) {
      var resizeHandle = event.target.closest ? event.target.closest("[data-sil-resize]") : null;
      var regionGroup = event.target.closest ? event.target.closest(".silhouette-region") : null;
      if (!resizeHandle && !regionGroup && !state.regionDrawMode) return;
      event.preventDefault();
      event.stopPropagation();
      var start = clientToSvg(svg, event.clientX, event.clientY);
      var regions = state.project.regions || [];

      if (!resizeHandle && !regionGroup && state.regionDrawMode) {
        // Create: drag an empty area while in draw mode.
        var preview = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        preview.setAttribute("class", "silhouette-region-preview");
        preview.setAttribute("rx", "6");
        preview.setAttribute("x", start.x);
        preview.setAttribute("y", start.y);
        svg.appendChild(preview);
        function moveCreate(moveEvent) {
          var current = clientToSvg(svg, moveEvent.clientX, moveEvent.clientY);
          var x = Math.min(start.x, current.x);
          var y = Math.min(start.y, current.y);
          var w = Math.abs(current.x - start.x);
          var h = Math.abs(current.y - start.y);
          preview.setAttribute("x", x);
          preview.setAttribute("y", y);
          preview.setAttribute("width", w);
          preview.setAttribute("height", h);
        }
        function endCreate() {
          window.removeEventListener("pointermove", moveCreate);
          window.removeEventListener("pointerup", endCreate);
          preview.remove();
          var x = Number(preview.getAttribute("x"));
          var y = Number(preview.getAttribute("y"));
          var w = Number(preview.getAttribute("width"));
          var h = Number(preview.getAttribute("height"));
          if (w >= SILHOUETTE_REGION_MIN && h >= SILHOUETTE_REGION_MIN) {
            if (!Array.isArray(state.project.regions)) state.project.regions = [];
            var box = [
              Math.max(0, Math.min(1, x / SILHOUETTE_WIDTH)),
              Math.max(0, Math.min(1, y / SILHOUETTE_HEIGHT)),
              Math.max(0.05, Math.min(1, w / SILHOUETTE_WIDTH)),
              Math.max(0.05, Math.min(1, h / SILHOUETTE_HEIGHT))
            ];
            state.project.regions.push(makeRegion(box, state.project.regions.length));
            state.activeSilRegion = state.project.regions[state.project.regions.length - 1].id;
            markDirty();
            renderRegions();
          }
          state.regionDrawMode = false;
          regionModeButtonState();
        }
        window.addEventListener("pointermove", moveCreate);
        window.addEventListener("pointerup", endCreate, { once: true });
        return;
      }

      var regionId = regionGroup ? regionGroup.getAttribute("data-sil-region") : null;
      var region = regions.find(function (item) { return item.id === regionId; });
      if (!region) return;
      state.activeSilRegion = region.id;
      renderSilhouetteRegions();
      var mode = resizeHandle ? "resize" : "move";
      var origin = { x: Number(region.x) || 0, y: Number(region.y) || 0, width: Number(region.width) || 0.2, height: Number(region.height) || 0.2 };
      function moveRegion(moveEvent) {
        var current = clientToSvg(svg, moveEvent.clientX, moveEvent.clientY);
        var dx = (current.x - start.x) / SILHOUETTE_WIDTH;
        var dy = (current.y - start.y) / SILHOUETTE_HEIGHT;
        if (mode === "move") {
          region.x = Math.max(0, Math.min(1 - origin.width, origin.x + dx));
          region.y = Math.max(0, Math.min(1 - origin.height, origin.y + dy));
        } else {
          region.width = Math.max(0.05, Math.min(1 - origin.x, origin.width + dx));
          region.height = Math.max(0.05, Math.min(1 - origin.y, origin.height + dy));
        }
        renderSilhouetteRegions();
      }
      function endRegion() {
        window.removeEventListener("pointermove", moveRegion);
        window.removeEventListener("pointerup", endRegion);
        markDirty();
        renderRegions();
      }
      window.addEventListener("pointermove", moveRegion);
      window.addEventListener("pointerup", endRegion, { once: true });
    });
  }

  function initSilhouetteRegions() {
    var button = document.getElementById("silhouette-region-mode");
    if (button) button.addEventListener("click", function () {
      state.regionDrawMode = !state.regionDrawMode;
      regionModeButtonState();
    });
    silhouetteRegionDrag();
    renderSilhouetteRegions();
  }

  function findRegion(regionId) {
    return (state.project.regions || []).find(function (region) { return region.id === regionId; }) || null;
  }

  function addRegion() {
    if (!Array.isArray(state.project.regions)) state.project.regions = [];
    var box = nextPanelBox({ panels: state.project.regions });
    state.project.regions.push(makeRegion(box, state.project.regions.length));
    markDirty();
    renderRegions();
  }

  function handleRegionsFieldEvent(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var card = target.closest("[data-region-id]");
    if (!card) return;
    var region = findRegion(card.getAttribute("data-region-id"));
    if (!region) return;
    if (target.matches("[data-region-field]")) {
      var field = target.getAttribute("data-region-field");
      if (field === "weight") {
        var weight = Number(target.value);
        region.weight = Number.isFinite(weight) ? Math.max(0.1, Math.min(3, weight)) : 1;
      } else {
        region[field] = target.value;
      }
      markDirty();
      return;
    }
    if (target.matches("[data-region-coord]")) {
      region[target.getAttribute("data-region-coord")] = pageClamp(Number(target.value) / 100);
      document.getElementById("region-canvas").innerHTML = regionWireframeHtml(state.project.regions || []);
      markDirty();
      return;
    }
    if (target.matches("[data-region-character]")) {
      var characterId = target.getAttribute("data-region-character");
      if (!Array.isArray(region.characters)) region.characters = [];
      var index = region.characters.indexOf(characterId);
      if (target.checked && index === -1) region.characters.push(characterId);
      if (!target.checked && index !== -1) region.characters.splice(index, 1);
      markDirty();
    }
  }

  async function handleRegionsClick(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var removeRegion = target.closest("[data-remove-region]");
    if (!removeRegion) return;
    var card = removeRegion.closest("[data-region-id]");
    if (!card) return;
    if (!(await confirmPageRemoval(T("project.region_remove_confirm", "Remove this region?")))) return;
    var regionId = card.getAttribute("data-region-id");
    state.project.regions = (state.project.regions || []).filter(function (region) { return region.id !== regionId; });
    markDirty();
    renderRegions();
  }

  function initRegions() {
    var addButton = document.getElementById("add-region");
    if (addButton) addButton.addEventListener("click", addRegion);
    var list = document.getElementById("regions-list");
    if (list) {
      list.addEventListener("input", handleRegionsFieldEvent);
      list.addEventListener("change", handleRegionsFieldEvent);
      list.addEventListener("click", handleRegionsClick);
    }
    document.addEventListener("shown.bs.tab", function (event) {
      if (event.target && event.target.getAttribute("data-bs-target") === "#tab-regions") renderRegions();
    });
    renderRegions();
  }

  // ---------------------------------------------------------------------
  // Save / compile / export
  // ---------------------------------------------------------------------

  function needsGate() {
    return (state.project.content_mode === "nsfw") || ["suggestive", "explicit"].indexOf(state.project.content_rating) !== -1;
  }

  function buildPayload() {
    return {
      title: state.project.title,
      profile: state.project.profile,
      interface: state.project.interface,
      content_mode: state.project.content_mode,
      content_rating: state.project.content_rating,
      scene: state.project.scene,
      characters: state.project.characters,
      regions: state.project.regions || [],
      silhouette: state.project.silhouette,
      recipe: state.project.recipe,
      raw_positive: state.project.raw_positive,
      raw_negative: state.project.raw_negative,
      negative: state.project.negative,
      core_attributes: state.project.core_attributes || [],
      weights: state.project.weights,
      profile_overrides: collectProfileOverrides(),
      pages: state.project.pages || [],
      use_break: Boolean(state.project.use_break)
    };
  }

  async function ensureGateIfNeeded() {
    if (!needsGate()) return true;
    try {
      await window.Studio.ensureNsfwGate();
      return true;
    } catch (error) {
      if (error.code !== "nsfw_cancelled") window.Studio.showError(error.message);
      return false;
    }
  }

  function projectApiBase() {
    return "/api/projects/" + encodeURIComponent(state.project.id) + "/";
  }

  async function saveProject() {
    if (!(await ensureGateIfNeeded())) return null;
    clearAlerts();
    try {
      var result = await window.Studio.apiFetch("PUT", projectApiBase(), buildPayload());
      if (result.project) {
        state.project.updated_at = result.project.updated_at;
        state.project.created_at = result.project.created_at;
      }
      markSaved();
      window.Studio.toast("success", T("project.updated", "Project saved"));
      return result.project || state.project;
    } catch (error) {
      setSaveError(error.message);
      return null;
    }
  }

  function diagnosticsHtml(diagnostics) {
    if (!diagnostics || !diagnostics.length) return '<div class="text-body-secondary small mb-2">' + ESC(T("project.diagnostics", "Diagnostics")) + ': —</div>';
    return '<ul class="diagnostic-list mb-2">' + diagnostics.map(function (item) {
      var severity = item.severity || "info";
      return '<li class="diag-' + ESC(severity) + '"><strong>' + ESC(severity) + "</strong> · " + ESC(item.message || item.code || "") + "</li>";
    }).join("") + "</ul>";
  }

  function renderCompile(result) {
    state.lastCompile = result;
    var positive = document.getElementById("compiled-positive");
    var negative = document.getElementById("compiled-negative");
    if (positive) positive.value = result.positive || "";
    if (negative) negative.value = result.negative || "";
    var diagnostics = document.getElementById("compile-diagnostics");
    if (diagnostics) diagnostics.innerHTML = diagnosticsHtml(result.diagnostics);
    var badge = document.getElementById("prompt-profile-badge");
    if (badge) badge.textContent = result.profile || state.project.profile;
    var tokens = result.tokens || {};
    var count = document.getElementById("token-count");
    var meter = document.getElementById("token-meter");
    var estimated = Number(tokens.estimated || 0);
    var limit = Number(tokens.limit || 0);
    if (count) count.textContent = estimated + " / " + limit + " · " + (result.blocked ? "blocked" : "≈");
    if (meter) {
      var bar = meter.querySelector("span");
      if (bar) bar.style.width = Math.min(100, limit ? (estimated / limit) * 100 : 0) + "%";
      meter.classList.toggle("over", Boolean(tokens.over));
    }
    if (result.blocked) {
      setAlerts("danger", (result.diagnostics || []).filter(function (item) { return item.severity === "error"; }).map(function (item) { return item.message; }).join(" "));
    } else {
      clearAlerts();
    }
  }

  async function compileProject(auto) {
    if (!(await ensureGateIfNeeded())) return null;
    var button = document.getElementById("compile-project");
    if (button && !auto) button.disabled = true;
    try {
      var result = await window.Studio.apiFetch("POST", projectApiBase() + "compile/", {
        project: buildPayload(),
        interface: state.project.interface
      });
      renderCompile(result);
      if (result.blocked) setSaveError("Compilación bloqueada por la regla de contenido. Revisa los diagnósticos.");
      return result;
    } catch (error) {
      setSaveError(error.message);
      return null;
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function exportProject() {
    var saved = await saveProject();
    if (!saved) return;
    if (!(await ensureGateIfNeeded())) return;
    var interfaces = "a1111";
    var interfacesSelect = document.getElementById("export-interfaces");
    if (interfacesSelect) interfaces = interfacesSelect.value || "a1111";
    try {
      var response = await fetch(projectApiBase() + "export/?interfaces=" + encodeURIComponent(interfaces), { credentials: "same-origin" });
      if (!response.ok) {
        var data = {};
        try { data = await response.json(); } catch (error) { data = {}; }
        throw new Error(data.error || ("HTTP " + response.status));
      }
      var blob = await response.blob();
      var disposition = response.headers.get("Content-Disposition") || "";
      var match = /filename="?([^";]+)"?/.exec(disposition);
      var filename = match ? match[1] : ("project-" + state.project.id + ".zip");
      var url = URL.createObjectURL(blob);
      var link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      window.Studio.toast("success", T("project.export_package", "Download A1111/Forge package"));
    } catch (error) {
      setSaveError(error.message);
    }
  }

  async function openSwarmUI() {
    var settings;
    try {
      settings = await window.Studio.apiFetch("GET", window.STUDIO.urls.settings);
    } catch (error) {
      window.Studio.toast("warning", T("project.swarmui_no_url", "Set the SwarmUI URL in Settings first."));
      return;
    }
    var url = String((settings.settings || {}).swarmui_url || "").trim();
    if (!url) {
      window.Studio.toast("warning", T("project.swarmui_no_url", "Set the SwarmUI URL in Settings first."));
      return;
    }
    var area = document.getElementById("compiled-positive");
    var positive = area ? String(area.value || "") : "";
    if (positive && navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(positive);
        window.Studio.toast("info", T("project.swarmui_copied", "Positive prompt copied; paste it in SwarmUI (no stable import API)."));
      } catch (error) {
        // Clipboard access is optional; the link still opens.
      }
    }
    window.open(url, "_blank", "noopener");
  }

  async function sendSwarmUIPreset() {
    var button = document.getElementById("send-swarmui");
    if (button) button.disabled = true;
    try {
      var data = await window.Studio.apiFetch("POST", "/api/projects/" + encodeURIComponent(state.project.id) + "/swarmui/", {});
      window.Studio.toast("success", T("project.swarmui_preset_saved", "Preset saved in SwarmUI.") + ": " + String(data.preset_title || ""));
      if (Array.isArray(data.params_skipped) && data.params_skipped.length) {
        window.Studio.toast("info", T("project.swarmui_preset_skipped", "Not mapped in the preset") + ": " + data.params_skipped.join("; "));
      }
    } catch (error) {
      window.Studio.toast("error", error.message);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function bindActionButtons() {
    var save = document.getElementById("save-project");
    if (save) save.addEventListener("click", function () { saveProject(); });
    var compile = document.getElementById("compile-project");
    if (compile) compile.addEventListener("click", function () { compileProject(false); });
    var exportButton = document.getElementById("export-project");
    if (exportButton) exportButton.addEventListener("click", exportProject);
    var swarmButton = document.getElementById("open-swarmui");
    if (swarmButton) swarmButton.addEventListener("click", openSwarmUI);
    var swarmPreset = document.getElementById("send-swarmui");
    if (swarmPreset) swarmPreset.addEventListener("click", sendSwarmUIPreset);
    var addCharacter = document.getElementById("add-character");
    if (addCharacter) addCharacter.addEventListener("click", function () {
      if (!Array.isArray(state.project.characters)) state.project.characters = [];
      var character = newCharacter();
      state.project.characters.push(character);
      renderCharacters();
      loadNegativePresets();
      var select = document.getElementById("silhouette-character");
      if (select) {
        select.value = character.id;
        renderZoneOptions();
      }
      markDirty();
    });
    var addLora = document.getElementById("add-lora");
    if (addLora) addLora.addEventListener("click", function () {
      if (!state.project.recipe) state.project.recipe = {};
      if (!Array.isArray(state.project.recipe.loras)) state.project.recipe.loras = [];
      state.project.recipe.loras.push({ name: "", weight: 1, trigger: "" });
      renderLoraList();
      markDirty();
    });
    var addEmbedding = document.getElementById("add-embedding");
    if (addEmbedding) addEmbedding.addEventListener("click", function () {
      if (!state.project.recipe) state.project.recipe = {};
      if (!Array.isArray(state.project.recipe.embeddings)) state.project.recipe.embeddings = [];
      state.project.recipe.embeddings.push({ name: "", weight: 1 });
      renderEmbeddingList();
      markDirty();
    });
    var sceneSearch = document.getElementById("scene-search");
    if (sceneSearch) sceneSearch.addEventListener("input", applySceneFilter);
    var jsonButton = document.getElementById("download-prompt-json");
    if (jsonButton) jsonButton.addEventListener("click", async function () {
      var result = state.lastCompile || await compileProject(false);
      if (!result) return;
      window.Studio.downloadText("prompt.json", JSON.stringify({
        positive: result.positive,
        negative: result.negative,
        profile: result.profile,
        interface: result.interface,
        recipe: result.recipe,
        segments: result.segments,
        diagnostics: result.diagnostics,
        tokens: result.tokens
      }, null, 2), "application/json;charset=utf-8");
    });
    document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        saveProject();
      }
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        compileProject(false);
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openTagBank("all");
      }
    });
    window.addEventListener("beforeunload", function (event) {
      if (state.dirty) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
  }

  // ---------------------------------------------------------------------
  // Quality, detail, artists and negative assistant
  // ---------------------------------------------------------------------

  var negativePresetData = null;

  function syncQualityControls() {
    var options = state.project.scene.options || [];
    var quality = document.getElementById("quality-mode");
    if (quality) {
      if (options.indexOf("quality_low") !== -1) quality.value = "low";
      else if (options.indexOf("quality_standard") !== -1 && options.indexOf("quality_high") === -1) quality.value = "standard";
      else quality.value = "high";
    }
    var detail = document.getElementById("detail-mode");
    if (detail) {
      if (options.indexOf("detail_minimal") !== -1) detail.value = "minimal";
      else if (options.indexOf("detail_high") !== -1) detail.value = "high";
      else detail.value = "normal";
    }
  }

  function setQualityMode(mode) {
    var map = { high: "quality_high", standard: "quality_standard", low: "quality_low" };
    var options = state.project.scene.options = state.project.scene.options || [];
    var next = options.filter(function (id) { return (state.optionMap[id] || {}).category !== "quality"; });
    next.push(map[mode] || "quality_high");
    state.project.scene.options = next;
    renderSceneControls();
    renderSceneWeights();
    syncQualityControls();
    markDirty();
  }

  function setDetailMode(mode) {
    var map = { minimal: "detail_minimal", normal: "detail_normal", high: "detail_high" };
    var options = state.project.scene.options = state.project.scene.options || [];
    var next = options.filter(function (id) { return (state.optionMap[id] || {}).category !== "detail"; });
    if (map[mode]) next.push(map[mode]);
    state.project.scene.options = next;
    renderSceneControls();
    renderSceneWeights();
    syncQualityControls();
    markDirty();
  }

  function initQualityControls() {
    var quality = document.getElementById("quality-mode");
    if (quality) quality.addEventListener("change", function () { setQualityMode(quality.value); });
    var detail = document.getElementById("detail-mode");
    if (detail) detail.addEventListener("change", function () { setDetailMode(detail.value); });
    syncQualityControls();
  }

  function localizedText(value) {
    if (!value) return "";
    if (typeof value === "string") return value;
    var lang = (window.STUDIO && window.STUDIO.language) || "es";
    return value[lang] || value.es || value.en || "";
  }

  function renderArtists() {
    var container = document.getElementById("artist-list");
    if (!container) return;
    var artists = state.project.artists || [];
    if (!artists.length) {
      container.innerHTML = '<span class="small text-body-secondary">' + ESC(T("project.artists_empty", "No artist styles yet.")) + "</span>";
      return;
    }
    var html = "";
    artists.forEach(function (name) {
      html += '<span class="badge text-bg-secondary d-inline-flex align-items-center gap-1">' + ESC(name) +
        '<button type="button" class="btn-close btn-close-white" style="font-size:0.55rem" aria-label="' + ESC(T("common.delete", "Delete")) + '" data-remove-artist="' + ESC(name) + '"></button></span>';
    });
    container.innerHTML = html;
    container.querySelectorAll("[data-remove-artist]").forEach(function (button) {
      button.addEventListener("click", function () {
        var name = button.getAttribute("data-remove-artist");
        state.project.artists = (state.project.artists || []).filter(function (item) { return item !== name; });
        renderArtists();
        markDirty();
        window.Studio.toast("info", T("project.artist_removed", "Artist removed."));
      });
    });
  }

  function appendArtist(name) {
    name = String(name || "").trim().slice(0, 80);
    if (!name) return false;
    if (!Array.isArray(state.project.artists)) state.project.artists = [];
    if (state.project.artists.indexOf(name) !== -1) return false;
    if (state.project.artists.length >= 20) {
      window.Studio.toast("warning", T("project.artists_limit", "You can add up to 20 artist styles."));
      return false;
    }
    state.project.artists.push(name);
    renderArtists();
    markDirty();
    window.Studio.toast("success", T("project.artist_added", "Artist added."));
    return true;
  }

  function initArtists() {
    var add = document.getElementById("artist-add");
    var input = document.getElementById("artist-input");
    if (add) add.addEventListener("click", function () {
      if (appendArtist(input ? input.value : "") && input) input.value = "";
    });
    if (input) input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        if (appendArtist(input.value)) input.value = "";
      }
    });
    var booru = document.getElementById("artist-booru");
    if (booru) booru.addEventListener("click", function () { openTagBank("artist"); });
    renderArtists();
  }

  function splitNegative(value) {
    return String(value || "").split(",").map(function (part) { return part.trim(); }).filter(Boolean);
  }

  function addNegativeTags(tags) {
    var area = document.getElementById("negative");
    var current = area ? area.value : (state.project.negative || "");
    var list = splitNegative(current);
    var lower = list.map(function (tag) { return tag.toLowerCase(); });
    var changed = false;
    tags.forEach(function (tag) {
      var value = String(tag || "").trim();
      if (value && lower.indexOf(value.toLowerCase()) === -1) {
        list.push(value);
        lower.push(value.toLowerCase());
        changed = true;
      }
    });
    if (!changed) return false;
    var next = list.join(", ");
    state.project.negative = next;
    if (area) area.value = next;
    markDirty();
    return true;
  }

  function removeNegativeTags(tags) {
    var area = document.getElementById("negative");
    var current = area ? area.value : (state.project.negative || "");
    var remove = tags.map(function (tag) { return String(tag || "").trim().toLowerCase(); });
    var list = splitNegative(current).filter(function (tag) { return remove.indexOf(tag.toLowerCase()) === -1; });
    var next = list.join(", ");
    state.project.negative = next;
    if (area) area.value = next;
    markDirty();
  }

  function negativePresetSelectedTags() {
    var tags = [];
    document.querySelectorAll("#negative-presets .negative-preset:checked").forEach(function (input) {
      (input.getAttribute("data-tags") || "").split(",").forEach(function (tag) {
        var value = tag.trim();
        if (value) tags.push(value);
      });
    });
    return tags;
  }

  function renderNegativePresets(data) {
    var container = document.getElementById("negative-presets");
    if (!container) return;
    var html = "";
    (data.groups || []).forEach(function (group) {
      var applies = group.applies !== false;
      html += '<div class="mb-2' + (applies ? "" : " text-body-secondary") + '">';
      html += '<div class="fw-semibold">' + ESC(localizedText(group.label)) +
        (group.requires_multiple ? ' <span class="badge text-bg-secondary">' + ESC(T("project.negative_multi_hint", "Only applies with 2 or more characters.")) + "</span>" : "") +
        "</div>";
      (group.options || []).forEach(function (option) {
        html += '<div class="form-check ms-2"><input class="form-check-input negative-preset" type="checkbox" id="np-' + ESC(option.id) + '" value="' + ESC(option.id) +
          '" data-tags="' + ESC((option.tags || []).join(",")) + '"' + (applies ? "" : " disabled") + ">" +
          '<label class="form-check-label" for="np-' + ESC(option.id) + '">' + ESC(localizedText(option.label)) +
          (option.recommended ? ' <span class="badge text-bg-info">' + ESC(T("project.negative_recommended", "Recommended")) + "</span>" : "") +
          "</label></div>";
      });
      html += "</div>";
    });
    container.innerHTML = html;
  }

  async function loadNegativePresets() {
    var container = document.getElementById("negative-presets");
    if (!container) return;
    try {
      var count = (state.project.characters || []).length;
      var data = await window.Studio.apiFetch("GET", window.STUDIO.urls.negativesPresets + "?characters=" + count);
      negativePresetData = data;
      renderNegativePresets(data);
    } catch (error) {
      container.innerHTML = '<div class="alert alert-danger py-2 mb-0">' + ESC(error.message) + "</div>";
    }
  }

  function initNegativeAssistant() {
    var add = document.getElementById("negative-add-selected");
    if (add) add.addEventListener("click", function () {
      var tags = negativePresetSelectedTags();
      if (!tags.length) {
        window.Studio.toast("warning", T("project.negative_none_selected", "Select at least one option."));
        return;
      }
      if (addNegativeTags(tags)) window.Studio.toast("success", T("project.negative_added", "Negative tags added."));
    });
    var recommended = document.getElementById("negative-add-recommended");
    if (recommended) recommended.addEventListener("click", function () {
      var tags = (negativePresetData && negativePresetData.recommended_tags) || [];
      if (!tags.length) return;
      if (addNegativeTags(tags)) window.Studio.toast("success", T("project.negative_added", "Negative tags added."));
    });
    var remove = document.getElementById("negative-remove-selected");
    if (remove) remove.addEventListener("click", function () {
      var tags = negativePresetSelectedTags();
      if (!tags.length) {
        window.Studio.toast("warning", T("project.negative_none_selected", "Select at least one option."));
        return;
      }
      removeNegativeTags(tags);
    });
    loadNegativePresets();
  }

  // ---------------------------------------------------------------------
  // Booru tag bank
  // ---------------------------------------------------------------------

  function tagBankProfile() {
    var id = state.project.profile;
    var profiles = state.profiles || [];
    for (var i = 0; i < profiles.length; i++) {
      if (profiles[i].id === id) return profiles[i];
    }
    return null;
  }

  function tagBankCompatible() {
    if (tagBankProfileInfo && typeof tagBankProfileInfo.tag_bank_compatible === "boolean") {
      return Boolean(tagBankProfileInfo.tag_bank_compatible);
    }
    var profile = tagBankProfile();
    return Boolean(profile && (profile.dialect === "tags" || profile.dialect === "hybrid"));
  }

  function applyTagBankProfileInfo(info) {
    if (!info) return;
    tagBankProfileInfo = info;
    var warning = document.getElementById("tag-bank-profile-warning");
    if (!warning) return;
    warning.classList.toggle("d-none", Boolean(info.tag_bank_compatible));
    if (!info.tag_bank_compatible) {
      warning.textContent = T("project.tag_bank_nl_warning", "Booru tags are for tag-based profiles.");
    }
  }

  function refreshTagBankCharacters(selectedCharacter) {
    var select = document.getElementById("tag-bank-character");
    if (!select) return;
    var characters = state.project.characters || [];
    var previous = select.value;
    var selectedIndex = -1;
    if (typeof selectedCharacter === "number" && Number.isFinite(selectedCharacter)) {
      selectedIndex = selectedCharacter;
    } else if (typeof selectedCharacter === "string" && selectedCharacter) {
      selectedIndex = characters.findIndex(function (character) { return character.id === selectedCharacter; });
    } else if (previous !== "" && characters[Number(previous)]) {
      selectedIndex = Number(previous);
    }
    var html = "";
    if (!characters.length) {
      html = '<option value="">' + ESC(T("project.no_characters", "No characters yet.")) + "</option>";
    } else {
      characters.forEach(function (character, index) {
        html += '<option value="' + index + '">' + ESC(character.name || (T("project.character_name", "Character") + " " + (index + 1))) + "</option>";
      });
    }
    select.innerHTML = html;
    if (selectedIndex >= 0 && selectedIndex < characters.length) {
      select.value = String(selectedIndex);
    }
  }

  async function showTagBankStatus() {
    var box = document.getElementById("tag-bank-status");
    if (!box) return;
    try {
      var data = await window.Studio.apiFetch(
        "GET",
        window.STUDIO.urls.tagCoreStatus + "?" + tagCoreProfileParams()
      );
      applyTagBankProfileInfo(data.profile);
      var remoteConfigured = Boolean(data.remote && data.remote.configured);
      box.classList.remove("d-none");
      box.className = "alert py-2 small " + (remoteConfigured ? "alert-success" : "alert-secondary");
      box.textContent = T(
        "project.tag_bank_core_summary",
        "Core: {models} local sources · {tags} canonical tags · Danbooru: {danbooru}"
      )
        .replace("{models}", String(data.model_count || 0))
        .replace("{tags}", String(data.unique_tag_count || 0))
        .replace(
          "{danbooru}",
          remoteConfigured
            ? T("project.tag_bank_connected_short", "connected")
            : T("project.tag_bank_offline_short", "not configured")
        );
    } catch (error) {
      box.classList.add("d-none");
    }
  }

  function appendTagToRawPositive(tagText) {
    var area = document.getElementById("raw-positive");
    var current = String(area ? area.value : (state.project.raw_positive || "")).trim();
    var next = current ? current.replace(/,\s*$/, "") + ", " + tagText : tagText;
    state.project.raw_positive = next;
    if (area) area.value = next;
    markDirty();
  }

  function appendTagToCharacter(tagText) {
    var characters = state.project.characters || [];
    if (!characters.length) {
      window.Studio.toast("warning", T("project.tag_bank_no_character", "Create a character first."));
      return false;
    }
    var select = document.getElementById("tag-bank-character");
    var index = select && select.value !== "" ? Number(select.value) : 0;
    var character = characters[index] || characters[0];
    var current = String(character.raw_tags || "").trim();
    var next = current ? current.replace(/,\s*$/, "") + ", " + tagText : tagText;
    character.raw_tags = next;
    var input = document.getElementById("character-raw-" + character.id);
    if (input) input.value = next;
    var silhouette = selectedSilhouetteCharacter();
    if (silhouette && silhouette.id === character.id) renderSilhouetteRawTags();
    markDirty();
    return true;
  }

  function tagBankRowsHtml(tags, categoryId) {
    var artistSearch = String(categoryId || "") === "artist";
    var html = "";
    tags.forEach(function (tag) {
      var showArtist = artistSearch || Number(tag.category) === 1;
      var metaParts = [];
      if (tag.category_name) {
        metaParts.push(T("project.tag_cat_" + tag.category_name, tag.category_label || tag.category_name));
      }
      if (tag.source_summary) metaParts.push(tag.source_summary);
      var meta = metaParts.length ? '<div class="text-body-secondary small">' + ESC(metaParts.join(" · ")) + "</div>" : "";
      var countText = Number(tag.count) > 0 ? String(tag.count) : "—";
      html += "<tr><td><code>" + ESC(tag.name) + "</code>" + '<div class="text-body-secondary">' + ESC(tag.prompt) + "</div>" + meta + "</td><td class=\"text-end\">" + ESC(countText) +
        '</td><td class="text-end"><div class="d-flex gap-1 justify-content-end">' +
        '<button class="btn btn-sm btn-outline-secondary" type="button" data-tag-add="prompt" data-tag-value="' + ESC(tag.prompt) + '">' + ESC(T("project.tag_bank_add_prompt", "+ Prompt")) + "</button>" +
        '<button class="btn btn-sm btn-outline-secondary" type="button" data-tag-add="character" data-tag-value="' + ESC(tag.prompt) + '">' + ESC(T("project.tag_bank_add_character", "+ Character")) + "</button>" +
        (showArtist ? '<button class="btn btn-sm btn-outline-secondary" type="button" data-tag-add="artist" data-tag-value="' + ESC(tag.prompt) + '">' + ESC(T("project.tag_bank_artist", "+ Artist")) + "</button>" : "") +
        "</div></td></tr>";
    });
    return html;
  }

  function renderTagBankResults(tags, categoryId, append) {
    var container = document.getElementById("tag-bank-results");
    if (!container) return;
    if (!tags.length) {
      if (!append) container.innerHTML = '<span class="text-body-secondary">' + ESC(T("project.tag_bank_empty", "No tags found for that search.")) + "</span>";
      return;
    }
    var tbody = container.querySelector("tbody");
    if (append && tbody) {
      tbody.insertAdjacentHTML("beforeend", tagBankRowsHtml(tags, categoryId));
      return;
    }
    var html = '<div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead><tr><th>Tag</th><th class="text-end">' + ESC(T("project.tag_bank_posts", "Posts")) + "</th><th></th></tr></thead><tbody>" +
      tagBankRowsHtml(tags, categoryId) + "</tbody></table></div>";
    container.innerHTML = html;
  }

  function setTagBankLoadMore(visible) {
    var button = document.getElementById("tag-bank-load-more");
    if (button) button.classList.toggle("d-none", !visible);
  }

  async function loadTagBankPage(reset) {
    var input = document.getElementById("tag-bank-query");
    var container = document.getElementById("tag-bank-results");
    var category = document.getElementById("tag-bank-category");
    var summary = document.getElementById("tag-bank-summary");
    if (!input || !container) return;
    var query = String(input.value || "").trim();
    var categoryValue = category ? (category.value || "all") : "all";
    if (query.length === 1) {
      container.innerHTML = '<span class="text-body-secondary">' + ESC(T("project.tag_bank_min_query", "Type at least 2 characters to search; leave empty to browse all tags.")) + "</span>";
      if (summary) summary.textContent = "";
      setTagBankLoadMore(false);
      return;
    }
    var browse = query.length === 0;
    if (reset) {
      tagBankOffset = 0;
      container.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>' + ESC(T("common.loading", "Loading…"));
      if (summary) summary.textContent = "";
      setTagBankLoadMore(false);
    }
    try {
      var url;
      if (browse) {
        url = window.STUDIO.urls.tagCoreBrowse + "?category=" + encodeURIComponent(categoryValue) +
          "&limit=50&offset=" + tagBankOffset + "&" + tagCoreProfileParams();
      } else {
        url = window.STUDIO.urls.tagCoreSearch + "?q=" + encodeURIComponent(query) +
          "&category=" + encodeURIComponent(categoryValue) + "&limit=50&" + tagCoreProfileParams();
      }
      var data = await window.Studio.apiFetch("GET", url);
      applyTagBankProfileInfo(data.profile);
      var tags = data.tags || [];
      if (browse) {
        tagBankOffset += tags.length;
        tagBankTotal = Number(data.local && data.local.category_tag_count) || tagBankOffset;
      } else {
        tagBankOffset = tags.length;
        tagBankTotal = tags.length;
      }
      tagBankSearchMode = !browse;
      renderTagBankResults(tags, categoryValue, !reset);
      if (summary) {
        if (browse) {
          summary.textContent = T("project.tag_bank_summary", "Showing {shown} of {total} local tags.")
            .replace("{shown}", String(tagBankOffset))
            .replace("{total}", Number(tagBankTotal).toLocaleString());
        } else {
          summary.textContent = T("project.tag_bank_search_summary", "{count} results.")
            .replace("{count}", String(tags.length));
        }
      }
      setTagBankLoadMore(browse && tagBankOffset < tagBankTotal);
      if (data.remote && data.remote.error) window.Studio.toast("warning", data.remote.error);
    } catch (error) {
      container.innerHTML = '<div class="alert alert-danger py-2 mb-0">' + ESC(error.message) + "</div>";
      if (summary) summary.textContent = "";
      setTagBankLoadMore(false);
    }
  }

  function searchTagBank() {
    return loadTagBankPage(true);
  }

  function openTagBank(category, options) {
    options = options || {};
    var warning = document.getElementById("tag-bank-profile-warning");
    if (warning) {
      warning.classList.toggle("d-none", tagBankCompatible());
      warning.textContent = T("project.tag_bank_nl_warning", "Booru tags are for tag-based profiles.");
    }
    var categorySelect = document.getElementById("tag-bank-category");
    if (category && categorySelect) categorySelect.value = category;
    var queryInput = document.getElementById("tag-bank-query");
    if (queryInput && options.keepQuery !== true) queryInput.value = "";
    var selectedCharacter = options.characterId !== undefined ? options.characterId : options.characterIndex;
    refreshTagBankCharacters(selectedCharacter);
    showTagBankStatus();
    var modalNode = document.getElementById("tag-bank-modal");
    if (modalNode && window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(modalNode).show();
    }
    loadTagBankPage(true);
    setTimeout(function () {
      var input = document.getElementById("tag-bank-query");
      if (input) input.focus();
    }, 200);
  }

  function initTagBank() {
    var openButton = document.getElementById("tag-bank-open");
    if (openButton) openButton.addEventListener("click", function () { openTagBank("all"); });
    var searchButton = document.getElementById("tag-bank-search");
    if (searchButton) searchButton.addEventListener("click", searchTagBank);
    var input = document.getElementById("tag-bank-query");
    if (input) input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        searchTagBank();
      }
    });
    var category = document.getElementById("tag-bank-category");
    if (category) category.addEventListener("change", function () { loadTagBankPage(true); });
    var results = document.getElementById("tag-bank-results");
    if (results) results.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-tag-add]") : null;
      if (!button) return;
      var value = button.getAttribute("data-tag-value") || "";
      if (!value) return;
      var mode = button.getAttribute("data-tag-add");
      if (mode === "character") {
        if (appendTagToCharacter(value)) window.Studio.toast("success", T("project.tag_bank_added_character", "Tag added."));
      } else if (mode === "artist") {
        appendArtist(value);
      } else {
        appendTagToRawPositive(value);
        window.Studio.toast("success", T("project.tag_bank_added_prompt", "Tag added."));
      }
    });
    var loadMore = document.getElementById("tag-bank-load-more");
    if (loadMore) loadMore.addEventListener("click", function () { loadTagBankPage(false); });
    var sceneButton = document.getElementById("scene-tag-bank");
    if (sceneButton) sceneButton.addEventListener("click", function () { openTagBank("all"); });
    var silhouetteButton = document.getElementById("silhouette-tag-bank");
    if (silhouetteButton) silhouetteButton.addEventListener("click", function () {
      var character = selectedSilhouetteCharacter();
      openTagBank("all", character ? { characterIndex: (state.project.characters || []).indexOf(character) } : {});
    });
  }

  // ---------------------------------------------------------------------
  // Tag Core attributes (editor "Atributos" tab)
  // ---------------------------------------------------------------------

  function coreAttributeLabelFromKey(key) {
    return String(key || "").replace(/_/g, " ");
  }

  function coreAttributeNormalizedText(text) {
    return String(text || "").trim().toLowerCase().replace(/_/g, " ").replace(/\s+/g, " ");
  }

  function coreAttributeFormatCount(value) {
    var number = Number(value) || 0;
    if (number >= 1000000) return (number / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    if (number >= 1000) return (number / 1000).toFixed(1).replace(/\.0$/, "") + "K";
    return String(number);
  }

  function normalizeCoreAttributesState() {
    if (!Array.isArray(state.project.core_attributes)) state.project.core_attributes = [];
    var seen = {};
    var normalized = [];
    state.project.core_attributes.forEach(function (item) {
      if (!item || typeof item !== "object") return;
      var key = String(item.key || "").trim();
      var text = String(item.text || "").trim();
      if (key) {
        var category = String(item.category || item.category_name || "general").trim().toLowerCase() || "general";
        var label = String(item.label || coreAttributeLabelFromKey(key)).trim();
        var identity = "key:" + key;
        if (seen[identity]) return;
        seen[identity] = true;
        normalized.push({ key: key, category: category, label: label });
      } else if (text) {
        text = text.replace(/\s+/g, " ");
        var customId = "text:" + coreAttributeNormalizedText(text);
        if (seen[customId]) return;
        seen[customId] = true;
        normalized.push({ text: text, label: String(item.label || text).trim(), custom: true });
      }
    });
    state.project.core_attributes = normalized;
  }

  function coreAttributeCategoryLabel(category) {
    return T("project.tag_cat_" + category, category || "general");
  }

  function coreAttributeTone(item) {
    return item.key ? "core-attr-tone-" + String(item.category || "general") : "core-attr-tone-custom";
  }

  function coreAttributeLabel(item) {
    if (item.key) return String(item.label || coreAttributeLabelFromKey(item.key));
    return String(item.label || item.text || "");
  }

  function coreAttributeCategoryText(item) {
    return item.key ? coreAttributeCategoryLabel(item.category) : T("project.core_attributes_custom_badge", "Text");
  }

  function renderCoreAttributesSelected() {
    var container = document.getElementById("core-attributes-selected");
    if (!container) return;
    var attributes = state.project.core_attributes || [];
    var countBadge = document.getElementById("core-attributes-count");
    if (countBadge) {
      countBadge.textContent = T("project.core_attributes_count", "{count} attributes")
        .replace("{count}", String(attributes.length));
    }
    var clearButton = document.getElementById("core-attributes-clear");
    if (clearButton) clearButton.disabled = attributes.length === 0;
    if (!attributes.length) {
      container.innerHTML = '<span class="text-body-secondary small">' + ESC(T("project.core_attributes_selected_empty", "No attributes selected yet.")) + "</span>";
      return;
    }
    var moveUp = T("project.core_attributes_move_up", "Move up");
    var moveDown = T("project.core_attributes_move_down", "Move down");
    var removeLabel = T("project.core_attributes_remove", "Remove");
    container.innerHTML = attributes.map(function (item, index) {
      var label = coreAttributeLabel(item);
      var disabledUp = index === 0 ? " disabled" : "";
      var disabledDown = index === attributes.length - 1 ? " disabled" : "";
      return '<div class="core-attribute-chip ' + ESC(coreAttributeTone(item)) + '">' +
        '<span class="core-attribute-chip-dot" aria-hidden="true"></span>' +
        '<span class="core-attribute-chip-label">' + ESC(label) + "</span>" +
        '<span class="core-attribute-chip-category">' + ESC(coreAttributeCategoryText(item)) + "</span>" +
        '<span class="core-attribute-chip-actions">' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-core-attribute-action="up" data-core-attribute-index="' + index + '" aria-label="' + ESC(moveUp + ": " + label) + '" title="' + ESC(moveUp) + '"' + disabledUp + '><i class="bi bi-arrow-up" aria-hidden="true"></i></button>' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-core-attribute-action="down" data-core-attribute-index="' + index + '" aria-label="' + ESC(moveDown + ": " + label) + '" title="' + ESC(moveDown) + '"' + disabledDown + '><i class="bi bi-arrow-down" aria-hidden="true"></i></button>' +
        '<button type="button" class="btn btn-sm btn-outline-danger" data-core-attribute-action="remove" data-core-attribute-index="' + index + '" aria-label="' + ESC(removeLabel + ": " + label) + '" title="' + ESC(removeLabel) + '"><i class="bi bi-x-lg" aria-hidden="true"></i></button>' +
        "</span></div>";
    }).join("");
  }

  function coreAttributeSelectedKeySet() {
    var map = {};
    (state.project.core_attributes || []).forEach(function (item) {
      if (item.key) map[item.key] = true;
    });
    return map;
  }

  function renderCoreAttributeResults(tags) {
    var container = document.getElementById("core-attributes-results");
    if (!container) return;
    if (!tags.length) {
      container.innerHTML = '<div class="text-body-secondary small">' + ESC(T("project.core_attributes_empty", "No local attributes here. Type to search.")) + "</div>";
      return;
    }
    var selected = coreAttributeSelectedKeySet();
    container.innerHTML = tags.map(function (tag, index) {
      var key = String(tag.key || tag.name || "");
      var label = String(tag.display || tag.name || key);
      var category = String(tag.category_name || "general");
      var prompt = String(tag.prompt || "");
      var isSelected = Boolean(selected[key]);
      var metaParts = [coreAttributeCategoryLabel(category)];
      if (tag.source_summary) metaParts.push(String(tag.source_summary));
      if (Number(tag.count) > 0) metaParts.push(coreAttributeFormatCount(tag.count));
      return '<button type="button" class="core-attribute-card ' + ESC(coreAttributeTone({ key: key, category: category })) + (isSelected ? " selected" : "") + '" data-core-attribute-result="' + index + '" aria-pressed="' + (isSelected ? "true" : "false") + '">' +
        '<span class="core-attribute-card-top"><span class="core-attribute-dot" aria-hidden="true"></span><span class="core-attribute-name">' + ESC(label) + '</span><span class="core-attribute-check" aria-hidden="true"><i class="bi bi-check2"></i></span></span>' +
        '<span class="core-attribute-prompt">' + ESC(prompt) + "</span>" +
        '<span class="core-attribute-meta">' + ESC(metaParts.join(" · ")) + "</span>" +
        "</button>";
    }).join("");
  }

  function setCoreAttributeSummary(text) {
    var el = document.getElementById("core-attributes-result-summary");
    if (el) el.textContent = text || "";
  }

  function syncCoreAttributeResultCards() {
    var selected = coreAttributeSelectedKeySet();
    document.querySelectorAll("#core-attributes-results [data-core-attribute-result]").forEach(function (card) {
      var index = Number(card.getAttribute("data-core-attribute-result"));
      var tag = coreAttributeResults[index];
      var isSelected = Boolean(tag && selected[String(tag.key || tag.name || "")]);
      card.classList.toggle("selected", isSelected);
      card.setAttribute("aria-pressed", isSelected ? "true" : "false");
    });
  }

  function focusCoreAttributeAction(index, preferred) {
    var order = preferred === "up" ? ["up", "down", "remove"] : preferred === "down" ? ["down", "up", "remove"] : ["remove", "down", "up"];
    for (var i = 0; i < order.length; i += 1) {
      var button = document.querySelector(
        '#core-attributes-selected [data-core-attribute-action="' + order[i] + '"][data-core-attribute-index="' + index + '"]'
      );
      if (button && !button.disabled) {
        button.focus();
        return;
      }
    }
    var customInput = document.getElementById("core-attributes-custom-input");
    if (customInput) customInput.focus();
  }

  function setCoreAttributeLoadMore(visible) {
    var button = document.getElementById("core-attributes-load-more");
    if (button) button.classList.toggle("d-none", !visible);
  }

  function refreshCoreAttributes(options) {
    options = options || {};
    var append = Boolean(options.append);
    var input = document.getElementById("core-attributes-search");
    var container = document.getElementById("core-attributes-results");
    if (!input || !container) return;
    var query = String(input.value || "").trim();
    var sequence = ++coreAttributeRequestSeq;
    if (query.length === 1) {
      container.innerHTML = '<div class="text-body-secondary small">' + ESC(T("project.core_attributes_min_query", "Type at least 2 characters; leave empty to browse.")) + "</div>";
      setCoreAttributeSummary("");
      setCoreAttributeLoadMore(false);
      return;
    }
    if (!append) {
      coreAttributeOffset = 0;
      coreAttributeTotal = 0;
      container.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>' + ESC(T("common.loading", "Loading…"));
      setCoreAttributeSummary(T("common.loading", "Loading…"));
      setCoreAttributeLoadMore(false);
    }
    var useSearch = query.length >= 2;
    var limit = useSearch ? 50 : 60;
    var url = useSearch
      ? window.STUDIO.urls.tagCoreSearch + "?q=" + encodeURIComponent(query) + "&category=" + encodeURIComponent(coreAttributeCategory) + "&limit=" + limit + "&attribute=1&" + tagCoreProfileParams()
      : window.STUDIO.urls.tagCoreBrowse + "?category=" + encodeURIComponent(coreAttributeCategory) + "&limit=" + limit + "&offset=" + coreAttributeOffset + "&attribute=1&" + tagCoreProfileParams();
    window.Studio.apiFetch("GET", url).then(function (data) {
      if (sequence !== coreAttributeRequestSeq) return;
      var tags = data.tags || [];
      coreAttributeResults = append ? coreAttributeResults.concat(tags) : tags;
      renderCoreAttributeResults(coreAttributeResults);
      if (useSearch) {
        coreAttributeOffset = tags.length;
        coreAttributeTotal = tags.length;
        setCoreAttributeSummary(T("project.core_attributes_search_summary", "{count} results").replace("{count}", String(tags.length)));
        setCoreAttributeLoadMore(false);
      } else {
        coreAttributeOffset += tags.length;
        coreAttributeTotal = data.local && typeof data.local.category_tag_count === "number" ? data.local.category_tag_count : coreAttributeOffset;
        setCoreAttributeSummary(
          T("project.core_attributes_browse_summary", "Showing {shown} of {total} local attributes. Type to search Danbooru too.")
            .replace("{shown}", String(coreAttributeResults.length))
            .replace("{total}", Number(coreAttributeTotal).toLocaleString())
        );
        setCoreAttributeLoadMore(coreAttributeOffset < coreAttributeTotal);
      }
      if (data.remote && data.remote.error) window.Studio.toast("warning", data.remote.error);
    }).catch(function (error) {
      if (sequence !== coreAttributeRequestSeq) return;
      if (!append) coreAttributeResults = [];
      container.innerHTML = '<div class="alert alert-danger py-2 mb-0">' + ESC(error.message) + "</div>";
      setCoreAttributeSummary("");
      setCoreAttributeLoadMore(false);
    });
  }

  function toggleCoreAttributeFromResult(tag) {
    if (!tag) return;
    var key = String(tag.key || tag.name || "").trim();
    if (!key) return;
    if (!Array.isArray(state.project.core_attributes)) state.project.core_attributes = [];
    var attributes = state.project.core_attributes;
    var existing = -1;
    for (var i = 0; i < attributes.length; i += 1) {
      if (attributes[i] && attributes[i].key === key) { existing = i; break; }
    }
    if (existing !== -1) {
      attributes.splice(existing, 1);
      markDirty();
      renderCoreAttributesSelected();
      syncCoreAttributeResultCards();
      return;
    }
    var label = String(tag.display || tag.name || key);
    var normalizedLabel = coreAttributeNormalizedText(label);
    var duplicate = attributes.some(function (item) {
      return coreAttributeNormalizedText(coreAttributeLabel(item)) === normalizedLabel;
    });
    if (duplicate) {
      window.Studio.toast("warning", T("project.core_attributes_duplicate", "That attribute is already selected."));
      return;
    }
    attributes.push({
      key: key,
      category: String(tag.category_name || "general"),
      label: label
    });
    markDirty();
    renderCoreAttributesSelected();
    syncCoreAttributeResultCards();
  }

  function moveCoreAttribute(index, delta) {
    var attributes = state.project.core_attributes || [];
    var target = index + delta;
    if (index < 0 || index >= attributes.length || target < 0 || target >= attributes.length) return;
    var item = attributes.splice(index, 1)[0];
    attributes.splice(target, 0, item);
    markDirty();
    renderCoreAttributesSelected();
  }

  function removeCoreAttribute(index) {
    var attributes = state.project.core_attributes || [];
    if (index < 0 || index >= attributes.length) return;
    attributes.splice(index, 1);
    markDirty();
    renderCoreAttributesSelected();
    syncCoreAttributeResultCards();
  }

  function addCustomCoreAttribute() {
    var input = document.getElementById("core-attributes-custom-input");
    if (!input) return;
    var text = String(input.value || "").trim().replace(/\s+/g, " ");
    if (!text) {
      window.Studio.toast("warning", T("project.core_attributes_custom_empty", "Write a free-text attribute first."));
      input.focus();
      return;
    }
    if (text.length > 240) {
      window.Studio.toast("warning", T("project.core_attributes_text_limit", "Free-text attributes support up to 240 characters."));
      return;
    }
    if (!Array.isArray(state.project.core_attributes)) state.project.core_attributes = [];
    var attributes = state.project.core_attributes;
    var normalized = coreAttributeNormalizedText(text);
    var duplicate = attributes.some(function (item) {
      return coreAttributeNormalizedText(coreAttributeLabel(item)) === normalized;
    });
    if (duplicate) {
      window.Studio.toast("warning", T("project.core_attributes_duplicate", "That attribute is already selected."));
      return;
    }
    attributes.push({ text: text, label: text, custom: true });
    input.value = "";
    markDirty();
    renderCoreAttributesSelected();
    syncCoreAttributeResultCards();
    window.Studio.toast("success", T("project.core_attributes_custom_added", "Free-text attribute added."));
    input.focus();
  }

  function clearCoreAttributes() {
    state.project.core_attributes = [];
    markDirty();
    renderCoreAttributesSelected();
    syncCoreAttributeResultCards();
  }

  function initCoreAttributes() {
    var tab = document.getElementById("tab-attributes");
    if (!tab) return;
    normalizeCoreAttributesState();
    renderCoreAttributesSelected();

    var search = document.getElementById("core-attributes-search");
    var results = document.getElementById("core-attributes-results");
    var selected = document.getElementById("core-attributes-selected");
    var customInput = document.getElementById("core-attributes-custom-input");
    var customAdd = document.getElementById("core-attributes-custom-add");
    var clearButton = document.getElementById("core-attributes-clear");
    var loadMoreButton = document.getElementById("core-attributes-load-more");
    var filters = tab.querySelectorAll(".core-attribute-filter");
    var timer = null;

    filters.forEach(function (button) {
      button.addEventListener("click", function () {
        coreAttributeCategory = button.getAttribute("data-attribute-category") || "all";
        filters.forEach(function (other) {
          var active = other === button;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", active ? "true" : "false");
        });
        refreshCoreAttributes();
      });
    });
    if (search) {
      search.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(refreshCoreAttributes, 250);
      });
      search.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          clearTimeout(timer);
          refreshCoreAttributes();
        }
      });
    }
    if (results) {
      results.addEventListener("click", function (event) {
        var card = event.target.closest("[data-core-attribute-result]");
        if (!card) return;
        var index = Number(card.getAttribute("data-core-attribute-result"));
        toggleCoreAttributeFromResult(coreAttributeResults[index]);
      });
    }
    if (selected) {
      selected.addEventListener("click", function (event) {
        var button = event.target.closest("[data-core-attribute-action]");
        if (!button) return;
        var index = Number(button.getAttribute("data-core-attribute-index"));
        var action = button.getAttribute("data-core-attribute-action");
        if (action === "up") {
          moveCoreAttribute(index, -1);
          focusCoreAttributeAction(index - 1, "up");
        } else if (action === "down") {
          moveCoreAttribute(index, 1);
          focusCoreAttributeAction(index + 1, "down");
        } else if (action === "remove") {
          removeCoreAttribute(index);
          var remaining = (state.project.core_attributes || []).length;
          if (remaining > 0) focusCoreAttributeAction(Math.min(index, remaining - 1), "remove");
          else {
            var input = document.getElementById("core-attributes-custom-input");
            if (input) input.focus();
          }
        }
      });
    }
    if (customAdd) customAdd.addEventListener("click", addCustomCoreAttribute);
    if (loadMoreButton) loadMoreButton.addEventListener("click", function () { refreshCoreAttributes({ append: true }); });
    if (customInput) {
      customInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          addCustomCoreAttribute();
        }
      });
    }
    if (clearButton) {
      clearButton.addEventListener("click", function () {
        if (!(state.project.core_attributes || []).length) return;
        if (window.Swal) {
          window.Swal.fire({
            icon: "warning",
            title: T("project.core_attributes_clear_title", "Remove all attributes?"),
            text: T("project.core_attributes_clear_text", "The selected core and free-text attributes will be removed from this project."),
            showCancelButton: true,
            confirmButtonText: T("project.core_attributes_clear", "Clear"),
            cancelButtonText: T("common.cancel", "Cancel"),
            confirmButtonColor: "#dc3545"
          }).then(function (result) {
            if (result.isConfirmed) clearCoreAttributes();
          });
        } else {
          clearCoreAttributes();
        }
      });
    }
    document.addEventListener("shown.bs.tab", function (event) {
      if (event.target && event.target.getAttribute("data-bs-target") === "#tab-attributes") refreshCoreAttributes();
    });
    refreshCoreAttributes();
  }

  function initPromptReader() {
    var modalNode = document.getElementById("prompt-reader-modal");
    if (!modalNode) return;
    var positiveField = document.getElementById("prompt-reader-positive");
    var negativeField = document.getElementById("prompt-reader-negative");
    var sourceSelect = document.getElementById("prompt-reader-source");
    var resultEl = document.getElementById("prompt-reader-result");
    var applyPanel = document.getElementById("prompt-reader-apply");
    var analyzeButton = document.getElementById("prompt-reader-analyze");
    var current = null;

    function fillSourceSelect() {
      if (!sourceSelect) return;
      var interfaces = state.interfaces && state.interfaces.length
        ? state.interfaces
        : [{ id: "a1111", label: "A1111 / Forge" }, { id: "swarmui", label: "SwarmUI" }, { id: "comfyui", label: "ComfyUI" }];
      sourceSelect.innerHTML = interfaces.map(function (item) {
        return '<option value="' + ESC(item.id) + '">' + ESC(item.label || item.id) + "</option>";
      }).join("");
    }

    function setSourceDefault() {
      if (!sourceSelect) return;
      if (!sourceSelect.value && state.project.interface) sourceSelect.value = state.project.interface;
    }

    function readerBadge(label, value) {
      return '<span class="badge text-bg-light border text-body-secondary me-1 mb-1">' + ESC(label) + ": " + ESC(String(value)) + "</span>";
    }

    function itemChip(item) {
      var kind = item.kind || "tag";
      var cls = "text-bg-secondary";
      var titles = [];
      if (kind === "tag") {
        cls = item.known ? "text-bg-success" : "text-bg-secondary";
        (item.taxonomy || []).forEach(function (match) {
          var title = localizedText(match.category_label) + " · " + localizedText(match.label);
          if (match.option) title += " (" + match.option + ")";
          if (match.adult) title += " · adult";
          if (match.extreme) title += " · extreme";
          var config = optionConfigParts(match);
          if (config.length) title += " · " + config.join(", ");
          titles.push(title);
        });
      } else if (kind === "artist") {
        cls = "text-bg-dark";
      } else if (kind === "embedding") {
        cls = "text-bg-info";
      } else {
        cls = "text-bg-primary";
      }
      var text = kind === "tag" ? item.text : (item.raw || item.text);
      var weight = Number(item.weight);
      if ((kind === "tag" || kind === "artist") && isFinite(weight) && Math.abs(weight - 1) > 0.001) {
        text += " ×" + String(Math.round(weight * 1000) / 1000);
      }
      return '<span class="badge ' + cls + ' me-1 mb-1" title="' + ESC(titles.join("\n")) + '">' + ESC(text) + "</span>";
    }

    function itemsHtml(items) {
      if (!items || !items.length) {
        return '<div class="small text-body-secondary">' + ESC(T("project.prompt_reader_no_items", "No entries detected.")) + "</div>";
      }
      var multipleSegments = items.some(function (item) { return Number(item.segment || 0) > 0; });
      var html = '<div class="d-flex flex-wrap">';
      var segment = -1;
      items.forEach(function (item) {
        var currentSegment = Number(item.segment || 0);
        if (multipleSegments && currentSegment !== segment) {
          segment = currentSegment;
          html += '<span class="badge text-bg-warning me-1 mb-1">BREAK ' + (currentSegment + 1) + "</span>";
        }
        html += itemChip(item);
      });
      return html + "</div>";
    }

    function cleanHtml(channel, labelKey, fallback, text, tokenEstimate) {
      var id = "prompt-reader-clean-" + channel;
      var label = T(labelKey, fallback) + " · " + String(tokenEstimate || 0) + " " + T("project.prompt_reader_token_estimate", "tokens (est.)");
      return (
        '<div class="studio-section-title mt-2">' + ESC(label) + "</div>" +
        '<div class="prompt-toolbar"><button class="btn btn-sm btn-outline-secondary" type="button" data-clipboard-target="#' + id + '"><i class="bi bi-clipboard me-1"></i>' + ESC(T("common.copy", "Copy")) + "</button></div>" +
        '<textarea class="form-control prompt-box" id="' + id + '" readonly>' + ESC(text || "") + "</textarea>"
      );
    }

    function diagnosticsHtml(diagnostics) {
      if (!diagnostics || !diagnostics.length) return "";
      var items = diagnostics.map(function (diagnostic) {
        var cls = diagnostic.severity === "warning" ? "warning" : (diagnostic.severity === "error" ? "danger" : "secondary");
        return '<li><span class="badge text-bg-' + cls + ' me-1">' + ESC(String(diagnostic.severity || "info")) + "</span>" + ESC(diagnostic.message || diagnostic.code || "") + "</li>";
      }).join("");
      return '<div class="alert alert-secondary py-2 small"><strong>' + ESC(T("project.prompt_reader_diagnostics", "Diagnostics")) + '</strong><ul class="mb-0 ps-3 mt-1">' + items + "</ul></div>";
    }

    function settingsHtml(settings) {
      if (!settings || !Object.keys(settings).length) return "";
      return (
        '<details class="small mb-2"><summary>' + ESC(T("project.prompt_reader_settings", "Generation parameters detected (not applied)")) + "</summary>" +
        '<pre class="small mt-2 mb-0">' + ESC(JSON.stringify(settings, null, 2)) + "</pre></details>"
      );
    }

    function renderAnalysis(analysis) {
      var summary = analysis.summary || {};
      var badges = [
        readerBadge(T("project.prompt_reader_badge_positive", "Positive"), summary.positive_entries || 0),
        readerBadge(T("project.prompt_reader_badge_negative", "Negative"), summary.negative_entries || 0),
        readerBadge(T("project.prompt_reader_known", "Taxonomy"), summary.known || 0),
        readerBadge(T("project.prompt_reader_unknown", "Unknown"), summary.unknown || 0),
        readerBadge(T("project.prompt_reader_weighted", "With weight"), summary.weighted || 0)
      ];
      if (summary.loras) badges.push(readerBadge(T("project.prompt_reader_loras", "LoRA"), summary.loras));
      if (summary.embeddings) badges.push(readerBadge(T("project.prompt_reader_embeddings", "Embeddings"), summary.embeddings));
      if (summary.artists) badges.push(readerBadge(T("project.prompt_reader_artists", "Artists"), summary.artists));
      badges.push(readerBadge(T("project.prompt_reader_token_estimate", "tokens (est.)"), (summary.positive_token_estimate || 0) + " / " + (summary.negative_token_estimate || 0)));
      var items = analysis.items || {};
      var html = '<div class="d-flex flex-wrap">' + badges.join("") + "</div>";
      html += diagnosticsHtml(analysis.diagnostics);
      html += settingsHtml(analysis.settings);
      html += '<div class="row g-3">';
      html += '<div class="col-12 col-lg-6">';
      html += '<div class="studio-section-title">' + ESC(T("project.prompt_reader_positive_detected", "Detected positive")) + "</div>";
      html += itemsHtml(items.positive);
      html += cleanHtml("positive", "project.prompt_reader_clean_positive", "Clean positive", analysis.clean_positive, summary.positive_token_estimate);
      html += "</div>";
      html += '<div class="col-12 col-lg-6">';
      html += '<div class="studio-section-title">' + ESC(T("project.prompt_reader_negative_detected", "Detected negative")) + "</div>";
      html += itemsHtml(items.negative);
      html += cleanHtml("negative", "project.prompt_reader_clean_negative", "Clean negative", analysis.clean_negative, summary.negative_token_estimate);
      html += "</div>";
      html += "</div>";
      resultEl.innerHTML = html;
      window.Studio.bindPromptTools(resultEl);
    }

    async function analyzeReader() {
      var positive = positiveField ? positiveField.value.trim() : "";
      var negative = negativeField ? negativeField.value.trim() : "";
      if (!positive && !negative) {
        resultEl.innerHTML = '<div class="alert alert-warning small mb-0">' + ESC(T("project.prompt_reader_empty", "Paste a positive or negative prompt to analyze.")) + "</div>";
        if (applyPanel) applyPanel.classList.add("d-none");
        current = null;
        return;
      }
      if (analyzeButton) analyzeButton.disabled = true;
      resultEl.innerHTML = '<div class="small text-body-secondary">' + ESC(T("project.prompt_reader_working", "Detecting...")) + "</div>";
      try {
        var data = await window.Studio.apiFetch("POST", window.STUDIO.urls.promptAnalyze, {
          positive: positive,
          negative: negative,
          source_ui: sourceSelect ? sourceSelect.value : "a1111"
        });
        current = data.analysis;
        renderAnalysis(current);
        if (applyPanel) {
          applyPanel.classList.remove("d-none");
          var applyPositive = document.getElementById("prompt-reader-apply-positive");
          var applyNegative = document.getElementById("prompt-reader-apply-negative");
          if (applyPositive) applyPositive.checked = Boolean(String(current.clean_positive || "").trim());
          if (applyNegative) applyNegative.checked = Boolean(String(current.clean_negative || "").trim());
        }
      } catch (error) {
        current = null;
        if (applyPanel) applyPanel.classList.add("d-none");
        resultEl.innerHTML = '<div class="alert alert-danger small mb-0">' + ESC(error.message || T("project.prompt_reader_failed", "Could not read the prompt.")) + "</div>";
      } finally {
        if (analyzeButton) analyzeButton.disabled = false;
      }
    }

    function appendOrReplace(target, value, mode) {
      if (!target) return;
      var clean = String(value || "").trim();
      if (!clean) return;
      if (mode === "append" && target.value.trim()) {
        target.value = target.value.trim().replace(/[\s,]+$/, "") + ", " + clean;
      } else {
        target.value = clean;
      }
      target.dispatchEvent(new Event("input", { bubbles: true }));
    }

    function applyReader() {
      if (!current) return;
      var applyPositive = document.getElementById("prompt-reader-apply-positive");
      var applyNegative = document.getElementById("prompt-reader-apply-negative");
      var modeSelect = document.getElementById("prompt-reader-mode");
      var mode = modeSelect ? modeSelect.value : "replace";
      var changed = false;
      if (applyPositive && applyPositive.checked && String(current.clean_positive || "").trim()) {
        appendOrReplace(document.getElementById("raw-positive"), current.clean_positive, mode);
        changed = true;
      }
      if (applyNegative && applyNegative.checked && String(current.clean_negative || "").trim()) {
        appendOrReplace(document.getElementById("raw-negative"), current.clean_negative, mode);
        changed = true;
      }
      if (!changed) {
        window.Studio.toast("warning", T("project.prompt_reader_apply_none", "Select at least one prompt to apply."));
        return;
      }
      window.Studio.toast("success", T("project.prompt_reader_applied", "Prompt applied to the project."));
      compileProject(false);
      if (window.bootstrap && window.bootstrap.Modal) {
        var instance = window.bootstrap.Modal.getInstance(modalNode);
        if (instance) instance.hide();
      }
    }

    async function copyBothPrompts() {
      var positive = (document.getElementById("compiled-positive") || {}).value || "";
      var negative = (document.getElementById("compiled-negative") || {}).value || "";
      var content = T("project.copy_both_positive_label", "Positive prompt:") + "\n" + positive + "\n\n" + T("project.copy_both_negative_label", "Negative prompt:") + "\n" + negative;
      try {
        var ok = await window.Studio.copyText(content);
        if (ok) window.Studio.toast("success", T("project.copy_both_done", "Positive and negative prompts copied."));
      } catch (error) {
        window.Studio.showError(error.message || T("project.copy_both_failed", "Could not copy the prompts."));
      }
    }

    fillSourceSelect();
    var openButton = document.getElementById("prompt-reader-open");
    if (openButton) {
      openButton.addEventListener("click", function () {
        setSourceDefault();
        if (window.bootstrap && window.bootstrap.Modal) {
          window.bootstrap.Modal.getOrCreateInstance(modalNode).show();
        }
        setTimeout(function () {
          if (positiveField && !positiveField.value) positiveField.focus();
        }, 250);
      });
    }
    var copyBoth = document.getElementById("copy-both-prompts");
    if (copyBoth) copyBoth.addEventListener("click", copyBothPrompts);
    if (analyzeButton) analyzeButton.addEventListener("click", analyzeReader);
    [positiveField, negativeField].forEach(function (field) {
      if (!field) return;
      field.addEventListener("keydown", function (event) {
        if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
          event.preventDefault();
          analyzeReader();
        }
      });
    });
    modalNode.addEventListener("click", function (event) {
      var clearButton = event.target && event.target.closest ? event.target.closest("[data-prompt-reader-clear]") : null;
      if (!clearButton) return;
      var target = document.querySelector(clearButton.getAttribute("data-prompt-reader-clear") || "");
      if (target) target.value = "";
      current = null;
      resultEl.innerHTML = "";
      if (applyPanel) applyPanel.classList.add("d-none");
    });
    var applyButton = document.getElementById("prompt-reader-apply-button");
    if (applyButton) applyButton.addEventListener("click", applyReader);
  }

  // ---------------------------------------------------------------------
  // Init
  // ---------------------------------------------------------------------

  function init() {
    state.project = readJson("project-data", null);
    if (!state.project) return;
    var savedDraft = window.Studio.loadPageState("project-draft");
    var hasRestoredDraft = Boolean(savedDraft && savedDraft.id === state.project.id);
    if (hasRestoredDraft) state.project = Object.assign({}, state.project, savedDraft);
    state.taxonomy = readJson("taxonomy-data", { scope: { scene: [], character: [] } }) || { scope: { scene: [], character: [] } };
    state.profiles = readJson("profiles-data", []) || [];
    state.interfaces = readJson("interfaces-data", []) || [];
    state.pageLayouts = readJson("page-layouts-data", {}) || {};
    if (!state.project.scene) state.project.scene = {};
    if (!Array.isArray(state.project.scene.options)) state.project.scene.options = [];
    if (!Array.isArray(state.project.characters)) state.project.characters = [];
    if (!state.project.recipe) state.project.recipe = {};
    if (!state.project.weights) state.project.weights = {};
    if (!state.project.profile_overrides || typeof state.project.profile_overrides !== "object") state.project.profile_overrides = {};
    if (!Array.isArray(state.project.pages)) state.project.pages = [];
    if (!Array.isArray(state.project.regions)) state.project.regions = [];
    if (!Array.isArray(state.project.artists)) state.project.artists = [];
    if (!Array.isArray(state.project.core_attributes)) state.project.core_attributes = [];
    normalizeLayers();
    state.project.characters.forEach(function (character) {
      if (!character.id) character.id = "c" + Math.random().toString(36).slice(2, 10);
      if (!Array.isArray(character.options)) character.options = [];
    });
    buildMaps();
    var hasQuality = state.project.scene.options.some(function (id) { return (state.optionMap[id] || {}).category === "quality"; });
    if (!hasQuality) state.project.scene.options.push("quality_high");
    bindTopControls();
    initProfileOverrides();
    initPages();
    initRegions();
    renderSceneControls();
    renderSceneWeights();
    renderCharacters();
    renderRecipeFields();
    loadAssetNames();
    var checkpointField = document.getElementById("recipe-checkpoint");
    if (checkpointField) checkpointField.addEventListener("change", applyCheckpointDefaults);
    bindActionButtons();
    initTagBank();
    initCoreAttributes();
    initPromptReader();
    initQualityControls();
    initArtists();
    initNegativeAssistant();
    initSilhouette();
    document.addEventListener("input", onDocumentInput);
    document.addEventListener("change", onDocumentChange);
    document.addEventListener("click", onDocumentClick);
    if (hasRestoredDraft) markDirty();
    else markSaved();
    window.Studio.bindPromptTools(document);
    compileProject(true);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
