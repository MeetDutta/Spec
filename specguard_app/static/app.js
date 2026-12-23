/* SpecGuard v2 local offline UI interactions (zero external calls, zero inline script). */
"use strict";

(function () {
  var SUPPORTED = ["pdf", "docx", "xlsx", "csv", "txt", "md", "json"];
  var MAX_BYTES = 50 * 1024 * 1024;

  // 1. Upload Workspace: drag-drop, validation, remove-before-analysis, progress bar
  var uploadForm = document.getElementById("uploadForm");
  var dropZone = document.getElementById("dropZone");
  var fileInput = document.getElementById("fileInput");
  var browseBtn = document.getElementById("browseBtn");
  var filePreview = document.getElementById("filePreview");
  var previewName = document.getElementById("previewName");
  var previewMeta = document.getElementById("previewMeta");
  var removeFileBtn = document.getElementById("removeFileBtn");
  var uploadError = document.getElementById("uploadError");
  var progressWrap = document.getElementById("uploadProgressWrap");
  var progressFill = document.getElementById("uploadProgressFill");
  var progressLabel = document.getElementById("uploadProgressLabel");

  function showUploadError(msg) {
    if (!uploadError) return;
    uploadError.textContent = msg;
    uploadError.hidden = !msg;
  }

  function updateFilePreview(file) {
    if (!file || !filePreview) return;
    var parts = file.name.split(".");
    var ext = parts.length > 1 ? parts.pop().toLowerCase() : "";
    if (SUPPORTED.indexOf(ext) === -1) {
      showUploadError("Unsupported format '." + (ext || "none") + "'. Supported: " + SUPPORTED.join(", ").toUpperCase());
      fileInput.value = "";
      filePreview.hidden = true;
      return;
    }
    if (file.size === 0) {
      showUploadError("Selected file is empty.");
      fileInput.value = "";
      filePreview.hidden = true;
      return;
    }
    if (file.size > MAX_BYTES) {
      showUploadError("File exceeds 50 MB limit.");
      fileInput.value = "";
      filePreview.hidden = true;
      return;
    }
    showUploadError("");
    previewName.textContent = file.name;
    previewMeta.textContent = " · " + ext.toUpperCase() + " · " + (file.size < 1024 ? file.size + " B" : (file.size / 1024).toFixed(1) + " KB");
    filePreview.hidden = false;
  }

  if (browseBtn && fileInput) {
    browseBtn.addEventListener("click", function () { fileInput.click(); });
  }
  if (fileInput) {
    fileInput.addEventListener("change", function () {
      if (fileInput.files && fileInput.files[0]) updateFilePreview(fileInput.files[0]);
    });
  }
  if (removeFileBtn && fileInput) {
    removeFileBtn.addEventListener("click", function () {
      fileInput.value = "";
      filePreview.hidden = true;
      showUploadError("");
    });
  }
  if (dropZone && fileInput) {
    ["dragenter", "dragover"].forEach(function (ev) {
      dropZone.addEventListener(ev, function (e) {
        e.preventDefault();
        dropZone.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach(function (ev) {
      dropZone.addEventListener(ev, function (e) {
        e.preventDefault();
        dropZone.classList.remove("drag-over");
      });
    });
    dropZone.addEventListener("drop", function (e) {
      var files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length > 0) {
        try {
          var dt = new DataTransfer();
          dt.items.add(files[0]);
          fileInput.files = dt.files;
        } catch (err) { /* fallback */ }
        updateFilePreview(files[0]);
      }
    });
  }

  if (uploadForm) {
    uploadForm.addEventListener("submit", function (e) {
      if (!fileInput || !fileInput.files || !fileInput.files.length) {
        e.preventDefault();
        showUploadError("Please select a supported document before uploading.");
        return;
      }
      e.preventDefault();
      var fd = new FormData(uploadForm);
      var xhr = new XMLHttpRequest();
      xhr.open("POST", uploadForm.action, true);
      xhr.setRequestHeader("Accept", "application/json");
      if (progressWrap) progressWrap.hidden = false;
      xhr.upload.addEventListener("progress", function (ev) {
        if (ev.lengthComputable && progressFill && progressLabel) {
          var pct = Math.round((ev.loaded / ev.total) * 100);
          progressFill.style.width = pct + "%";
          progressLabel.textContent = "Uploading… " + pct + "%";
        }
      });
      xhr.addEventListener("load", function () {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            var data = JSON.parse(xhr.responseText);
            window.location.href = data.redirect || (data.session_id ? "/sessions/" + data.session_id : "/documents/" + data.document.id);
          } catch (err) {
            window.location.href = "/history";
          }
        } else {
          var detail = "Upload failed (HTTP " + xhr.status + ").";
          try { detail = JSON.parse(xhr.responseText).detail || detail; } catch (err) {}
          showUploadError(detail);
          if (progressWrap) progressWrap.hidden = true;
        }
      });
      xhr.addEventListener("error", function () {
        showUploadError("Network error communicating with local server.");
        if (progressWrap) progressWrap.hidden = true;
      });
      xhr.send(fd);
    });
  }

  // 2. Live Analysis Progress Polling
  var progressPanel = document.getElementById("progressPanel");
  if (progressPanel) {
    var sessionId = progressPanel.getAttribute("data-session-id");
    var fill = document.getElementById("analysisProgressFill");
    var label = document.getElementById("analysisStageLabel");
    var pill = document.getElementById("liveStatusPill");
    if (fill && fill.getAttribute("data-pct")) {
      fill.style.width = fill.getAttribute("data-pct") + "%";
    }
    var poll = function () {
      fetch("/api/sessions/" + encodeURIComponent(sessionId) + "/status", { headers: { Accept: "application/json" } })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (fill) fill.style.width = (data.progress_pct || 0) + "%";
          if (label) label.textContent = (data.current_stage || "Running") + " (" + (data.progress_pct || 0) + "%)";
          if (pill) pill.textContent = data.completeness || "RUNNING";
          if (data.done) {
            window.location.href = "/sessions/" + encodeURIComponent(sessionId);
          } else {
            window.setTimeout(poll, 700);
          }
        })
        .catch(function () { window.setTimeout(poll, 1200); });
    };
    window.setTimeout(poll, 500);
  }

  // 3. Paper Inspector: individual finding selection & element highlighting
  var items = Array.prototype.slice.call(document.querySelectorAll(".finding-item"));
  var cards = Array.prototype.slice.call(document.querySelectorAll(".detail-card"));
  var currentIndex = items.findIndex(function (el) { return el.classList.contains("active"); });
  if (currentIndex < 0) currentIndex = 0;

  function selectFinding(findingId, shouldScroll) {
    var targetItem = items.find(function (el) { return el.getAttribute("data-finding-id") === findingId; });
    if (!targetItem) return;
    items.forEach(function (el) { el.classList.toggle("active", el === targetItem); });
    cards.forEach(function (c) { c.hidden = (c.getAttribute("data-detail-for") !== findingId); });
    currentIndex = items.indexOf(targetItem);

    Array.prototype.slice.call(document.querySelectorAll(".doc-element.highlighted")).forEach(function (el) {
      el.classList.remove("highlighted");
    });
    var blockId = targetItem.getAttribute("data-block-id");
    if (blockId) {
      var blk = document.getElementById("block-" + blockId);
      if (blk) {
        blk.classList.add("highlighted");
        if (shouldScroll) blk.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }
  }

  items.forEach(function (btn) {
    btn.addEventListener("click", function () {
      selectFinding(btn.getAttribute("data-finding-id"), true);
    });
  });

  Array.prototype.slice.call(document.querySelectorAll("[data-select-finding]")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      selectFinding(btn.getAttribute("data-select-finding"), true);
    });
  });

  Array.prototype.slice.call(document.querySelectorAll("[data-target-finding]")).forEach(function (cell) {
    cell.style.cursor = "pointer";
    cell.addEventListener("click", function () {
      Array.prototype.slice.call(document.querySelectorAll(".xlsx-cell.active-cell")).forEach(function (c) {
        c.classList.remove("active-cell");
      });
      cell.classList.add("active-cell");
      selectFinding(cell.getAttribute("data-target-finding"), false);
    });
  });

  // 4. PDF Page Switcher, Overlay Click Sync & Graceful Image Fallback
  var pdfFrames = Array.prototype.slice.call(document.querySelectorAll(".pdf-page-frame"));
  var pdfIdx = 0;
  var pdfIndicator = document.getElementById("pdfPageIndicator");
  function showPdfPage(i) {
    if (!pdfFrames.length) return;
    pdfIdx = Math.max(0, Math.min(pdfFrames.length - 1, i));
    pdfFrames.forEach(function (fr, idx) { fr.hidden = (idx !== pdfIdx); });
    if (pdfIndicator) pdfIndicator.textContent = "Page " + (pdfIdx + 1) + " of " + pdfFrames.length;
  }
  var prevPdfBtn = document.getElementById("prevPdfPage");
  var nextPdfBtn = document.getElementById("nextPdfPage");
  if (prevPdfBtn) prevPdfBtn.addEventListener("click", function () { showPdfPage(pdfIdx - 1); });
  if (nextPdfBtn) nextPdfBtn.addEventListener("click", function () { showPdfPage(pdfIdx + 1); });
  Array.prototype.slice.call(document.querySelectorAll(".pdf-page-img")).forEach(function (img) {
    img.addEventListener("error", function () {
      var frame = img.closest(".pdf-page-frame");
      var wrap = img.closest(".pdf-canvas-wrap");
      if (wrap) wrap.hidden = true;
      var fb = frame && frame.querySelector(".pdf-img-fallback");
      if (fb) fb.hidden = false;
    });
  });
  Array.prototype.slice.call(document.querySelectorAll("[data-overlay-finding]")).forEach(function (rect) {
    var handler = function () {
      Array.prototype.slice.call(document.querySelectorAll(".ov-rect.active-overlay")).forEach(function (r) {
        r.classList.remove("active-overlay");
      });
      rect.classList.add("active-overlay");
      selectFinding(rect.getAttribute("data-overlay-finding"), false);
    };
    rect.addEventListener("click", handler);
    rect.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); handler(); }
    });
  });

  // 5. XLSX Worksheet Tabs
  var sheetTabs = Array.prototype.slice.call(document.querySelectorAll(".sheet-tab"));
  var sheetPanels = Array.prototype.slice.call(document.querySelectorAll("[data-sheet-panel]"));
  sheetTabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      var targetId = tab.getAttribute("data-sheet-target");
      sheetTabs.forEach(function (t) { t.classList.toggle("active", t === tab); });
      sheetPanels.forEach(function (p) { p.hidden = (p.id !== targetId); });
    });
  });

  var prevBtn = document.getElementById("prevFindingBtn");
  var nextBtn = document.getElementById("nextFindingBtn");
  if (prevBtn) {
    prevBtn.addEventListener("click", function () {
      if (!items.length) return;
      var idx = (currentIndex - 1 + items.length) % items.length;
      selectFinding(items[idx].getAttribute("data-finding-id"), true);
    });
  }
  if (nextBtn) {
    nextBtn.addEventListener("click", function () {
      if (!items.length) return;
      var idx = (currentIndex + 1) % items.length;
      selectFinding(items[idx].getAttribute("data-finding-id"), true);
    });
  }

  if (window.location.hash && window.location.hash.indexOf("#finding-") === 0) {
    selectFinding(decodeURIComponent(window.location.hash.slice(9)), true);
  } else if (items.length > 0) {
    selectFinding(items[0].getAttribute("data-finding-id"), false);
  }
})();
