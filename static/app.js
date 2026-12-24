/* Matdata Khoj — Smart Hindi & English Electoral Roll Finder UI */

const STORAGE_SAVED = "mk_saved_ids_v1";
const STORAGE_RECENT = "mk_recent_queries_v1";
const STORAGE_THEME = "mk_theme_v1";

const state = {
  docs: [],
  maxPdfs: 30,
  ocr: null,
  viewMode: "cards",
  lastResults: [],
  lastBulkPayload: null,
  deletedReasonFilter: "",
  searchReasonFilter: "",
  savedIds: new Set(JSON.parse(localStorage.getItem(STORAGE_SAVED) || "[]")),
  recentQueries: JSON.parse(localStorage.getItem(STORAGE_RECENT) || "[]"),
  currentSlipVoter: null,
  pollTimer: null,
  proof: {
    voterId: null,
    docId: null,
    page: 1,
    maxPage: 1,
    sourcePage: 1,
    mode: "page",
    isBrowseOnly: false,
  },
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function highlightMatch(text, query) {
  const safe = esc(text || "");
  const q = (query || "").trim();
  if (!q || q.length < 2) return safe;
  const tokens = q.split(/\s+/).filter((t) => t.length >= 2);
  let out = safe;
  for (const tok of tokens.slice(0, 4)) {
    const escapedTok = tok.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(new RegExp(`(${escapedTok})`, "gi"), `<mark class="hl">$1</mark>`);
  }
  return out;
}

function showToast(msg, ms = 2800) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => t.classList.add("hidden"), ms);
}

function formatBytes(bytes) {
  if (!bytes) return "0 KB";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

// ---------------- Theme Toggle ----------------
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem(STORAGE_THEME, theme);
}
applyTheme(localStorage.getItem(STORAGE_THEME) || "light");
$("#themeToggleBtn").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  applyTheme(cur === "dark" ? "light" : "dark");
});

// ---------------- Recent Searches & Saved Shortlist ----------------
function pushRecentQuery(q) {
  const clean = (q || "").trim();
  if (clean.length < 2) return;
  state.recentQueries = [clean, ...state.recentQueries.filter((x) => x !== clean)].slice(0, 6);
  localStorage.setItem(STORAGE_RECENT, JSON.stringify(state.recentQueries));
  renderRecentQueries();
}

function renderRecentQueries() {
  const wrap = $("#recentSearchesWrap");
  if (!wrap) return;
  if (!state.recentQueries.length) {
    wrap.innerHTML = "";
    return;
  }
  wrap.innerHTML =
    `<span class="qc-label">Recent:</span>` +
    state.recentQueries
      .map((q) => `<button class="recent-chip" onclick="useRecent('${esc(q).replace(/'/g, "\\'")}')">${esc(q)}</button>`)
      .join("");
}

window.useRecent = (q) => {
  $("#searchQuery").value = q;
  $("#clearQueryBtn").classList.remove("hidden");
  hideSuggest();
  runSearch();
};

function updateSavedBadge() {
  $("#tabSavedCount").textContent = String(state.savedIds.size);
}

window.toggleSaveVoter = (voterId, btnEl) => {
  const id = Number(voterId);
  if (state.savedIds.has(id)) {
    state.savedIds.delete(id);
    if (btnEl) { btnEl.classList.remove("starred"); btnEl.textContent = "☆"; }
    showToast("Removed from Saved shortlist.");
  } else {
    state.savedIds.add(id);
    if (btnEl) { btnEl.classList.add("starred"); btnEl.textContent = "★"; }
    showToast("Added to Saved shortlist!");
  }
  localStorage.setItem(STORAGE_SAVED, JSON.stringify([...state.savedIds]));
  updateSavedBadge();
  if ($("#tab-saved").classList.contains("active")) loadSavedList();
};

// ---------------- Hindi Quick-Type Helper Pad ----------------
const HINDI_ROWS = [
  ["अ","आ","इ","ई","उ","ऊ","ए","ऐ","ओ","औ","ं","ँ","्"],
  ["ा","ि","ी","ु","ू","े","ै","ो","ौ","ृ","़"],
  ["क","ख","ग","घ","च","छ","ज","झ","ट","ठ","ड","ढ","ण"],
  ["त","थ","द","ध","न","प","फ","ब","भ","म","य","र","ल","व","श","ष","स","ह","क्ष","त्र","ज्ञ","श्र"],
];
function initHindiPad() {
  const pad = $("#hindiPad");
  pad.innerHTML = HINDI_ROWS.map((row) =>
    row.map((ch) => `<button type="button" class="hp-key" data-hchar="${ch}">${ch}</button>`).join("") +
    `<span class="hp-sep"></span>`
  ).join("") +
    `<button type="button" class="hp-key" data-hchar=" ">Space</button>` +
    `<button type="button" class="hp-key" id="hpBack">⌫</button>` +
    `<button type="button" class="hp-key" id="hpClose">Done</button>`;

  pad.querySelectorAll("[data-hchar]").forEach((b) => {
    b.addEventListener("click", () => {
      const inp = $("#searchQuery");
      const start = inp.selectionStart ?? inp.value.length;
      const end = inp.selectionEnd ?? inp.value.length;
      inp.value = inp.value.slice(0, start) + b.dataset.hchar + inp.value.slice(end);
      inp.focus();
      inp.setSelectionRange(start + b.dataset.hchar.length, start + b.dataset.hchar.length);
      scheduleSearch();
    });
  });
  $("#hpBack").addEventListener("click", () => {
    const inp = $("#searchQuery");
    inp.value = inp.value.slice(0, -1);
    inp.focus();
    scheduleSearch();
  });
  $("#hpClose").addEventListener("click", () => {
    pad.classList.add("hidden");
    $("#toggleHindiPadBtn").classList.remove("active");
  });
}
$("#toggleHindiPadBtn").addEventListener("click", () => {
  const pad = $("#hindiPad");
  const open = pad.classList.toggle("hidden") === false;
  $("#toggleHindiPadBtn").classList.toggle("active", open);
});

// ---------------- Tabs ----------------
function switchTab(tabName) {
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
  if (tabName === "pdfs") loadDocuments();
  if (tabName === "deleted") loadDeletedList();
  if (tabName === "saved") loadSavedList();
  if (tabName === "analytics") { loadAnalytics(); loadDuplicates(); }
}
$$(".tab").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
$("#quickUploadBtn").addEventListener("click", () => { switchTab("pdfs"); $("#pdfFileInput").click(); });

// ---------------- System & Documents ----------------
async function loadSystem() {
  const res = await fetch("/api/system");
  const data = await res.json();
  state.maxPdfs = data.max_pdfs;
  state.ocr = data.ocr;
  renderOcrBanner();
}

function renderOcrBanner() {
  const banner = $("#ocrBanner");
  const text = $("#ocrBannerText");
  const needsOcrDocs = state.docs.filter((d) => (d.pages_ocr_needed || 0) > 0);
  if (needsOcrDocs.length > 0 && state.ocr && !state.ocr.available) {
    const names = needsOcrDocs.map((d) => esc(d.original_filename)).join(", ");
    text.innerHTML = `<strong>Scanned PDF detected:</strong> ${names} contains image-only pages that need Hindi OCR. Run <code>powershell -ExecutionPolicy Bypass -File .\\setup_ocr.ps1</code> and restart.`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

async function loadDocuments() {
  const res = await fetch("/api/documents");
  const data = await res.json();
  state.docs = data.documents || [];
  state.maxPdfs = data.max_pdfs || 30;

  const count = state.docs.length;
  $("#pdfQuotaText").textContent = `${count} / ${state.maxPdfs} PDFs`;
  $("#tabPdfCount").textContent = `${count}/${state.maxPdfs}`;
  $("#quotaBarFill").style.width = `${Math.min(100, (count / state.maxPdfs) * 100)}%`;
  $("#quotaBarLabel").textContent = `${count} of ${state.maxPdfs} PDF slots used (${Math.max(0, state.maxPdfs - count)} remaining)`;

  const totalVoters = state.docs.reduce((a, d) => a + (d.total_voters || 0), 0);
  const deletedVoters = state.docs.reduce((a, d) => a + (d.deleted_voters || 0), 0);
  $("#totalVotersText").textContent = `${totalVoters.toLocaleString()} Voters`;
  $("#deletedVotersText").textContent = `${deletedVoters.toLocaleString()} Deleted`;
  $("#tabDeletedCount").textContent = deletedVoters.toLocaleString();

  ["#filterDoc", "#deletedDocFilter"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = `<option value="all">All Uploaded PDFs (${count})</option>` +
      state.docs
        .map((d) => `<option value="${d.id}">${esc(d.original_filename)}${d.part_no ? ` [Part ${esc(d.part_no)}]` : ""}</option>`)
        .join("");
    if ([...el.options].some((o) => o.value === prev)) el.value = prev;
  });

  renderDocumentsList();
  renderOcrBanner();

  const processing = state.docs.some((d) => d.status === "processing");
  clearTimeout(state.pollTimer);
  if (processing) {
    state.pollTimer = setTimeout(async () => {
      await loadDocuments();
      if ($("#tab-search").classList.contains("active")) runSearch();
    }, 1500);
  }
}

function renderDocumentsList() {
  const wrap = $("#documentsList");
  if (!state.docs.length) {
    wrap.innerHTML = `<div class="empty-state"><h3>No electoral roll PDFs uploaded yet</h3><p>Drag &amp; drop up to ${state.maxPdfs} Hindi or English draft/final roll PDFs above.</p></div>`;
    return;
  }

  wrap.innerHTML = state.docs.map((d) => {
    const pct = d.progress_total > 0 ? Math.round((d.progress_current / d.progress_total) * 100) : (d.status === "ready" ? 100 : 0);
    const engines = [];
    if (d.pages_native) engines.push(`Unicode: ${d.pages_native}p`);
    if (d.pages_krutidev) engines.push(`KrutiDev: ${d.pages_krutidev}p`);
    if (d.pages_ocr) engines.push(`OCR: ${d.pages_ocr}p`);
    if (d.pages_ocr_needed) engines.push(`Needs OCR: ${d.pages_ocr_needed}p`);

    const statusChip = d.status === "ready"
      ? `<span class="status-badge status-active">Indexed</span>`
      : d.status === "error"
        ? `<span class="status-badge status-deleted">Error</span>`
        : d.progress_total > 0
          ? `<span class="status-badge status-modified">Scanning ${pct}%</span>`
          : `<span class="doc-chip">Queued</span>`;

    return `
      <div class="doc-card">
        <div class="doc-head">
          <div>
            <div class="doc-title">${esc(d.original_filename)}</div>
            <div class="doc-meta">
              ${d.constituency ? `AC: ${esc(d.constituency)} • ` : ""}
              ${d.part_no ? `Part ${esc(d.part_no)} • ` : ""}
              ${d.roll_year ? `${esc(d.roll_year)} ` : ""}${d.is_draft ? "(Draft) " : ""}
              • ${d.page_count || 0} pages • ${formatBytes(d.file_size)}
            </div>
          </div>
          ${statusChip}
        </div>
        ${d.status === "processing" ? `
          <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
          <div class="doc-meta">${esc(d.progress_msg)} (${pct}%)</div>
        ` : d.status === "error" ? `
          <div class="doc-warn">${esc(d.error_msg)}</div>
        ` : `
          <div class="doc-stats-row">
            <span class="doc-chip">Total: ${d.total_voters}</span>
            <span class="doc-chip act">Active: ${d.active_voters}</span>
            <span class="doc-chip del">Deleted: ${d.deleted_voters}</span>
            ${d.modified_voters ? `<span class="doc-chip">Modified: ${d.modified_voters}</span>` : ""}
          </div>
          <div class="doc-meta">${engines.join(" • ") || "Ready"}</div>
        `}
        ${(d.warnings || []).map((w) => `<div class="doc-warn">${esc(w)}</div>`).join("")}
        <div class="doc-actions">
          ${d.status === "ready" ? `<button class="btn btn-sm" onclick="jumpToPdf(${d.id})">Search This PDF</button>` : ""}
          ${d.page_count > 0 ? `<button class="btn btn-sm" onclick="openDocPreview(${d.id}, ${d.page_count}, '${esc(d.original_filename).replace(/'/g, "\\'")}')">Pages</button>` : ""}
          <a class="btn btn-sm" href="/api/documents/${d.id}/download" target="_blank">PDF</a>
          <button class="btn btn-sm btn-danger-outline" onclick="removeDoc(${d.id})">Remove</button>
        </div>
      </div>`;
  }).join("");
}

window.jumpToPdf = (docId) => {
  switchTab("search");
  $("#filterDoc").value = String(docId);
  runSearch();
};

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
  if (!files.length) return showToast("Please select PDF files (.pdf).");
  const fb = $("#uploadFeedback");
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  try {
    const res = await fetch("/api/upload", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      fb.className = "notice-banner";
      fb.innerHTML = `<div class="notice-body"><strong>Upload stopped:</strong> ${esc(data.detail || "Error uploading PDFs")}</div>`;
      return showToast(data.detail || "Upload failed");
    }
    const msgs = [];
    if (data.accepted?.length) msgs.push(`Queued <strong>${data.accepted.length}</strong> PDF(s) for fast Hindi OCR indexing.`);
    if (data.skipped?.length) msgs.push(`Skipped ${data.skipped.length}: ` + data.skipped.map((s) => `${esc(s.filename)} (${esc(s.reason)})`).join(", "));
    fb.className = "notice-banner";
    fb.style.background = data.accepted?.length ? "var(--active-bg)" : "";
    fb.style.borderColor = data.accepted?.length ? "var(--active-border)" : "";
    fb.style.color = data.accepted?.length ? "var(--active-fg)" : "";
    fb.innerHTML = `<div class="notice-body">${msgs.join(" ")}</div>`;
    await loadDocuments();
    if (data.accepted?.length) showToast(`Uploading & indexing ${data.accepted.length} PDF(s)...`);
  } catch {
    showToast("Network error while uploading PDFs.");
  }
}

window.removeDoc = async (docId) => {
  if (!confirm("Remove this PDF and all its indexed voters?")) return;
  await fetch(`/api/documents/${docId}`, { method: "DELETE" });
  showToast("PDF removed.");
  await loadDocuments();
  runSearch();
};

$("#clearAllDocsBtn").addEventListener("click", async () => {
  if (!state.docs.length) return;
  if (!confirm(`Remove all ${state.docs.length} uploaded PDFs and clear the index?`)) return;
  await fetch("/api/documents", { method: "DELETE" });
  showToast("All PDFs cleared.");
  await loadDocuments();
  runSearch();
});

$("#refreshDocsBtn").addEventListener("click", loadDocuments);
$("#redetectDelBtn").addEventListener("click", async () => {
  showToast("Checking all indexed PDFs for B&W diagonal DELETED watermarks...");
  const res = await fetch("/api/documents/redetect-deleted", { method: "POST" });
  const data = await res.json();
  showToast(`Done! Caught ${data.newly_flagged_deleted} additional DELETED entries across ${data.docs_scanned} PDFs.`);
  await loadDocuments();
  if ($("#tab-search").classList.contains("active")) runSearch();
});
$("#rescanOcrBtn").addEventListener("click", async () => {
  const res = await fetch("/api/documents/rescan?only_empty=true", { method: "POST" });
  const data = await res.json();
  showToast(data.queued ? `Re-scanning ${data.queued} PDF(s) with Hindi OCR...` : "No empty/scanned PDFs need re-scanning.");
  await loadDocuments();
});

const uploadZone = $("#uploadZone");
const pdfInput = $("#pdfFileInput");
$("#browsePdfBtn").addEventListener("click", (e) => { e.stopPropagation(); pdfInput.click(); });
uploadZone.addEventListener("click", () => pdfInput.click());
pdfInput.addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });
["dragenter", "dragover"].forEach((evt) => uploadZone.addEventListener(evt, (e) => { e.preventDefault(); uploadZone.classList.add("dragover"); }));
["dragleave", "drop"].forEach((evt) => uploadZone.addEventListener(evt, (e) => { e.preventDefault(); uploadZone.classList.remove("dragover"); }));
uploadZone.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

// ---------------- Live Autocomplete Suggestions ----------------
let suggestTimer = null;
function hideSuggest() { $("#suggestDropdown").classList.add("hidden"); }

async function loadSuggestions(q) {
  if (!state.docs.length || q.trim().length < 2) return hideSuggest();
  try {
    const res = await fetch(`/api/suggest?q=${encodeURIComponent(q.trim())}&limit=7`);
    const data = await res.json();
    const list = data.suggestions || [];
    const dd = $("#suggestDropdown");
    if (!list.length) return hideSuggest();
    dd.innerHTML = list.map((s) => `
      <div class="suggest-item" data-sname="${esc(s.name || s.epic_no)}">
        <div class="suggest-main">
          <strong>${esc(s.name || "—")} ${s.latin ? `<span class="muted" style="font-weight:400">(${esc(s.latin)})</span>` : ""}</strong>
          <span class="suggest-sub">${s.relative ? `${esc(s.relative)} • ` : ""}${s.epic_no ? `${esc(s.epic_no)} • ` : ""}${esc(s.filename)} P.${s.page_number}</span>
        </div>
        ${s.status === "deleted"
          ? `<span class="status-badge status-deleted">DELETED</span>`
          : `<span class="status-badge status-active">ACTIVE</span>`}
      </div>`).join("");
    dd.querySelectorAll(".suggest-item").forEach((el) => {
      el.addEventListener("mousedown", (e) => {
        e.preventDefault();
        $("#searchQuery").value = el.dataset.sname;
        $("#clearQueryBtn").classList.remove("hidden");
        hideSuggest();
        runSearch();
      });
    });
    dd.classList.remove("hidden");
  } catch { hideSuggest(); }
}

$("#searchQuery").addEventListener("blur", () => setTimeout(hideSuggest, 140));

// ---------------- Search & Quick Chips ----------------
$$("[data-quick]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const k = btn.dataset.quick;
    $("#searchQuery").value = "";
    $("#relativeQuery").value = "";
    $("#ageMin").value = "";
    $("#ageMax").value = "";
    $("#filterStatus").value = "all";
    state.searchReasonFilter = "";
    if (k === "deleted") $("#filterStatus").value = "deleted";
    if (k === "watermark") { $("#filterStatus").value = "deleted"; state.searchReasonFilter = "Diagonal Watermark"; }
    if (k === "modified") $("#filterStatus").value = "modified";
    if (k === "senior") $("#ageMin").value = "60";
    if (k === "youth") { $("#ageMin").value = "18"; $("#ageMax").value = "21"; }
    runSearch();
  });
});

function buildSearchPayload() {
  const docVal = $("#filterDoc").value;
  const ageMinVal = $("#ageMin").value.trim();
  const ageMaxVal = $("#ageMax").value.trim();
  return {
    query: $("#searchQuery").value.trim(),
    relative_query: $("#relativeQuery").value.trim(),
    mode: $("#searchMode").value,
    doc_ids: docVal && docVal !== "all" ? [Number(docVal)] : null,
    status: $("#filterStatus").value,
    reason_filter: state.searchReasonFilter || "",
    gender: $("#filterGender").value,
    age_min: ageMinVal ? Number(ageMinVal) : null,
    age_max: ageMaxVal ? Number(ageMaxVal) : null,
    fuzzy_level: $("#filterFuzzy").value,
    sort_by: $("#sortBy").value,
    limit: 300,
  };
}

let searchDebounce = null;
function scheduleSearch() {
  const q = $("#searchQuery").value;
  $("#clearQueryBtn").classList.toggle("hidden", !q);
  clearTimeout(searchDebounce);
  clearTimeout(suggestTimer);
  searchDebounce = setTimeout(runSearch, 190);
  suggestTimer = setTimeout(() => loadSuggestions(q), 220);
}

async function runSearch(saveHistory = false) {
  if (!state.docs.length) {
    $("#resultsSummary").textContent = "Upload up to 30 electoral roll PDFs to start searching.";
    $("#resultsContainer").innerHTML = `<div class="empty-state"><h3>Ready to search Hindi &amp; English electoral rolls</h3><p>Upload up to 30 draft or final roll PDFs. Deleted entries are flagged with 6 independent signals.</p><button class="btn btn-primary" onclick="switchTab('pdfs')">Upload PDFs</button></div>`;
    return;
  }
  const payload = buildSearchPayload();
  if (saveHistory && payload.query) pushRecentQuery(payload.query);

  const res = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  state.lastResults = data.results || [];

  const hint = $("#translitHint");
  if (data.transliterated_query) {
    hint.textContent = `Auto-transliterated for smart Hindi/English matching: "${data.transliterated_query}"`;
    hint.classList.remove("hidden");
  } else {
    hint.classList.add("hidden");
  }

  $("#resultsSummary").innerHTML = `
    <strong>${data.total_matches.toLocaleString()}</strong> match${data.total_matches === 1 ? "" : "es"}
    <span class="muted">(${data.took_ms} ms • ${esc(data.detected_mode)}${state.searchReasonFilter ? ` • ${esc(state.searchReasonFilter)}` : ""})</span>
    <span class="sum-badge sum-active">${data.active_matches} Active</span>
    <span class="sum-badge sum-deleted">${data.deleted_matches} Deleted</span>
    ${data.modified_matches ? `<span class="sum-badge sum-mod">${data.modified_matches} Modified</span>` : ""}
    ${data.total_matches > data.returned ? `<span class="muted">Showing top ${data.returned}</span>` : ""}
  `;

  renderVoterCollection($("#resultsContainer"), state.lastResults, state.viewMode, payload.query);
}

function renderVoterCardHtml(v, queryText = "") {
  const isDel = v.status === "deleted";
  const isMod = v.status === "modified";
  const starred = state.savedIds.has(Number(v.id));
  const cls = isDel ? "is-deleted" : isMod ? "is-modified" : "";
  const statusBadge = isDel
    ? `<span class="status-badge status-deleted">DELETED • विलोपित</span>`
    : isMod
      ? `<span class="status-badge status-modified">MODIFIED • संशोधित (#)</span>`
      : `<span class="status-badge status-active">ACTIVE • सक्रिय</span>`;

  return `
    <article class="voter-card ${cls}">
      <div class="vc-head">
        <div class="vc-badges">
          ${statusBadge}
          ${v.match_type && v.match_type !== "Filter" ? `<span class="score-pill">${esc(v.match_type)} • ${Math.round(v.score || 0)}%</span>` : ""}
        </div>
        <div class="vc-head-right">
          ${v.serial_no ? `<span class="mono muted" title="Serial No">#${esc(v.serial_no)}</span>` : ""}
          <button class="star-btn ${starred ? "starred" : ""}" onclick="toggleSaveVoter(${v.id}, this)" title="Save to shortlist">${starred ? "★" : "☆"}</button>
        </div>
      </div>

      <div>
        <h3 class="vc-name">${highlightMatch(v.voter_name || "— (Name not extracted)", queryText)}</h3>
        ${v.name_latin ? `<div class="vc-sub">${highlightMatch(v.name_latin, queryText)}</div>` : ""}
      </div>

      ${isDel ? `
        <div class="vc-del-reason">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
          <span>In list, marked DELETED: ${esc(v.deletion_reason || "विलोपित")}</span>
        </div>` : ""}

      <div class="vc-grid">
        <div class="vc-field">
          <span class="vc-label">${esc(v.relation_type || "Relative")} / संबंध</span>
          <span class="vc-val">${highlightMatch(v.relative_name || "—", queryText)}</span>
        </div>
        <div class="vc-field">
          <span class="vc-label">EPIC No / पहचान पत्र</span>
          ${v.epic_no
            ? `<button class="copy-epic" onclick="copyText('${esc(v.epic_no)}')" title="Click to copy">${esc(v.epic_no)}</button>`
            : `<span class="vc-val">—</span>`}
        </div>
        <div class="vc-field">
          <span class="vc-label">House No / मकान सं.</span>
          <span class="vc-val">${esc(v.house_no || "—")}</span>
        </div>
        <div class="vc-field">
          <span class="vc-label">Age &amp; Gender / आयु व लिंग</span>
          <span class="vc-val">${v.age ?? "—"} yrs • ${esc(v.gender || "—")}</span>
        </div>
      </div>

      <div class="vc-source">
        <span title="${esc(v.original_filename)}">${esc(v.original_filename)}${v.part_no ? ` • Part ${esc(v.part_no)}` : ""}</span>
        <strong>Page ${v.page_number}</strong>
      </div>

      <div class="vc-actions">
        <button class="btn btn-sm" onclick="openProofModal(${v.id}, 'crop')">Zoom Card</button>
        <button class="btn btn-sm" onclick="openProofModal(${v.id}, 'page')">Page</button>
        <button class="btn btn-sm" onclick="openFamilyModal(${v.id})">Family</button>
        <button class="btn btn-sm" onclick="openSlipModal(${v.id})">Slip</button>
      </div>
    </article>`;
}

function renderVoterCollection(container, rows, viewMode, queryText = "") {
  if (!rows.length) {
    container.className = "results-grid";
    container.innerHTML = `<div class="empty-state"><h3>No matching voters found</h3><p>Try switching Spelling to <strong>Broad</strong>, searching by father's name, or removing filters.</p></div>`;
    return;
  }

  if (viewMode === "table") {
    container.className = "";
    container.innerHTML = `
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>★</th><th>Status</th><th>Voter Name (निर्वाचक)</th><th>Relative (पिता/पति)</th><th>EPIC No</th><th>House</th><th>Age/Gender</th><th>PDF &amp; Page</th><th>Actions</th></tr></thead>
          <tbody>
            ${rows.map((v) => {
              const starred = state.savedIds.has(Number(v.id));
              const cls = v.status === "deleted" ? "row-deleted" : "row-active";
              const badge = v.status === "deleted"
                ? `<span class="status-badge status-deleted">DELETED</span><div class="muted" style="font-size:11px">${esc(v.deletion_reason)}</div>`
                : v.status === "modified"
                  ? `<span class="status-badge status-modified">MODIFIED</span>`
                  : `<span class="status-badge status-active">ACTIVE</span>`;
              return `
                <tr class="${cls}">
                  <td><button class="star-btn ${starred ? "starred" : ""}" onclick="toggleSaveVoter(${v.id}, this)">${starred ? "★" : "☆"}</button></td>
                  <td>${badge}</td>
                  <td><strong>${highlightMatch(v.voter_name || "—", queryText)}</strong>${v.name_latin ? `<div class="muted" style="font-size:11px">${esc(v.name_latin)}</div>` : ""}</td>
                  <td>${esc(v.relation_type || "")} ${highlightMatch(v.relative_name || "—", queryText)}</td>
                  <td class="mono">${esc(v.epic_no || "—")}</td>
                  <td>${esc(v.house_no || "—")}</td>
                  <td>${v.age ?? "—"} / ${esc(v.gender || "—")}</td>
                  <td><div>${esc(v.original_filename)}</div><div class="muted" style="font-size:11px">Page ${v.page_number}${v.serial_no ? ` • #${esc(v.serial_no)}` : ""}</div></td>
                  <td>
                    <button class="btn btn-sm" onclick="openProofModal(${v.id}, 'crop')">Proof</button>
                    <button class="btn btn-sm" onclick="openSlipModal(${v.id})">Slip</button>
                  </td>
                </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>`;
  } else {
    container.className = "results-grid";
    container.innerHTML = rows.map((v) => renderVoterCardHtml(v, queryText)).join("");
  }
}

window.copyText = (txt) => navigator.clipboard?.writeText(txt).then(() => showToast(`Copied ${txt}`));

$("#searchQuery").addEventListener("input", scheduleSearch);
$("#relativeQuery").addEventListener("input", scheduleSearch);
$("#searchQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") { hideSuggest(); runSearch(true); } });
$("#relativeQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(true); });
$("#runSearchBtn").addEventListener("click", () => { hideSuggest(); runSearch(true); });
$("#clearQueryBtn").addEventListener("click", () => {
  $("#searchQuery").value = "";
  $("#clearQueryBtn").classList.add("hidden");
  hideSuggest();
  runSearch();
  $("#searchQuery").focus();
});

["#searchMode", "#filterStatus", "#filterGender", "#filterFuzzy", "#filterDoc", "#sortBy", "#ageMin", "#ageMax"].forEach((sel) => {
  $(sel).addEventListener("change", () => runSearch());
});

$("#resetFiltersBtn").addEventListener("click", () => {
  $("#searchQuery").value = "";
  $("#relativeQuery").value = "";
  $("#searchMode").value = "smart";
  $("#filterStatus").value = "all";
  $("#filterGender").value = "all";
  $("#filterFuzzy").value = "balanced";
  $("#filterDoc").value = "all";
  $("#ageMin").value = "";
  $("#ageMax").value = "";
  $("#sortBy").value = "relevance";
  state.searchReasonFilter = "";
  $("#clearQueryBtn").classList.add("hidden");
  runSearch();
});

$$("[data-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("[data-view]").forEach((b) => b.classList.toggle("active", b === btn));
    state.viewMode = btn.dataset.view;
    renderVoterCollection($("#resultsContainer"), state.lastResults, state.viewMode, $("#searchQuery").value.trim());
  });
});

async function downloadExport(url, body, filename) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) return showToast("Export failed.");
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
  showToast(`Downloaded ${filename}`);
}

$("#exportXlsxBtn").addEventListener("click", () => downloadExport("/api/export/xlsx", buildSearchPayload(), "electoral_results.xlsx"));
$("#exportCsvBtn").addEventListener("click", () => downloadExport("/api/export/csv", buildSearchPayload(), "electoral_results.csv"));
$("#exportJsonBtn").addEventListener("click", () => downloadExport("/api/export/json", buildSearchPayload(), "electoral_results.json"));

// ---------------- Bulk Match ----------------
$("#runBulkBtn").addEventListener("click", async () => {
  const raw = $("#bulkTextarea").value.trim();
  if (!raw) return showToast("Please paste at least one name or EPIC number.");
  const payload = { raw_text: raw, fuzzy_level: $("#bulkFuzzy").value };
  state.lastBulkPayload = payload;
  const res = await fetch("/api/bulk-search", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  renderBulkResults(await res.json());
});

$("#bulkUploadBtn").addEventListener("click", () => $("#bulkFileInput").click());
$("#bulkFileInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("fuzzy_level", $("#bulkFuzzy").value);
  const res = await fetch("/api/bulk-search/file", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) return showToast(data.detail || "Could not read uploaded list.");
  $("#bulkTextarea").value = (data.items || []).map((it) => (it.relative ? `${it.query}, ${it.relative}` : it.query)).join("\n");
  state.lastBulkPayload = { raw_text: $("#bulkTextarea").value, fuzzy_level: $("#bulkFuzzy").value };
  renderBulkResults(data);
  e.target.value = "";
});
$("#exportBulkBtn").addEventListener("click", () => state.lastBulkPayload && downloadExport("/api/bulk-search/export", state.lastBulkPayload, "bulk_electoral_report.xlsx"));

function renderBulkResults(data) {
  const s = data.summary || {};
  $("#bulkTiming").textContent = `Checked ${s.total || 0} entries in ${data.took_ms || 0} ms`;
  $("#exportBulkBtn").disabled = !(data.items || []).length;
  const kpi = $("#bulkSummaryRow");
  kpi.classList.remove("hidden");
  kpi.innerHTML = `
    <div class="kpi"><div class="kpi-label">Total Checked</div><div class="kpi-val">${s.total || 0}</div></div>
    <div class="kpi kpi-active"><div class="kpi-label">Found Active</div><div class="kpi-val">${s.found_active || 0}</div></div>
    <div class="kpi kpi-danger"><div class="kpi-label">Found DELETED</div><div class="kpi-val">${s.found_deleted || 0}</div></div>
    <div class="kpi kpi-warn"><div class="kpi-label">Active + Deleted</div><div class="kpi-val">${s.found_both || 0}</div></div>
    <div class="kpi"><div class="kpi-label">Not Found</div><div class="kpi-val">${s.not_found || 0}</div></div>`;
  const wrap = $("#bulkResultsWrap");
  wrap.classList.remove("hidden");
  wrap.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Query</th><th>Outcome</th><th>Matches</th><th>Top Match Name</th><th>Relative</th><th>EPIC No</th><th>PDF &amp; Page</th><th>Actions</th></tr></thead>
      <tbody>
        ${(data.items || []).map((it) => {
          const top = (it.top_matches || [])[0];
          const rCls = it.outcome === "FOUND_DELETED" ? "row-deleted" : it.outcome === "FOUND_BOTH" ? "row-both" : it.outcome === "FOUND_ACTIVE" ? "row-active" : "";
          const badge = it.outcome === "FOUND_DELETED"
            ? `<span class="status-badge status-deleted">DELETED</span>`
            : it.outcome === "FOUND_BOTH"
              ? `<span class="status-badge status-modified">ACTIVE + DELETED</span>`
              : it.outcome === "FOUND_ACTIVE"
                ? `<span class="status-badge status-active">ACTIVE</span>`
                : `<span class="doc-chip">NOT FOUND</span>`;
          return `
            <tr class="${rCls}">
              <td><strong>${esc(it.query)}</strong>${it.relative ? `<div class="muted" style="font-size:11px">Rel: ${esc(it.relative)}</div>` : ""}</td>
              <td>${badge}${top?.deletion_reason ? `<div class="muted" style="font-size:11px">${esc(top.deletion_reason)}</div>` : ""}</td>
              <td>${it.match_count}${it.deleted_count ? ` <span style="color:var(--danger);font-weight:600">(${it.deleted_count} del)</span>` : ""}</td>
              <td>${top ? esc(top.voter_name || "—") : "—"}</td>
              <td>${top ? esc(top.relative_name || "—") : "—"}</td>
              <td class="mono">${top ? esc(top.epic_no || "—") : "—"}</td>
              <td>${top ? `${esc(top.original_filename)} (P.${top.page_number})` : "—"}</td>
              <td>${top ? `<button class="btn btn-sm" onclick="openProofModal(${top.id}, 'crop')">Proof</button> <button class="btn btn-sm" onclick="openSlipModal(${top.id})">Slip</button>` : ""}</td>
            </tr>`;
        }).join("")}
      </tbody>
    </table>`;
}

// ---------------- Deleted List Tab ----------------
let delDebounce = null;
$$("[data-dreason]").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("[data-dreason]").forEach((b) => b.classList.toggle("active", b === btn));
    state.deletedReasonFilter = btn.dataset.dreason;
    loadDeletedList();
  });
});

async function loadDeletedList() {
  const docVal = $("#deletedDocFilter").value;
  const q = $("#deletedFilterInput").value.trim();
  const payload = {
    query: q,
    status: "deleted",
    reason_filter: state.deletedReasonFilter,
    doc_ids: docVal && docVal !== "all" ? [Number(docVal)] : null,
    limit: 500,
    sort_by: "page",
  };
  const res = await fetch("/api/search", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  const data = await res.json();
  $("#deletedSummary").innerHTML = `<span class="sum-badge sum-deleted">${data.total_matches.toLocaleString()} Deleted Entries</span> <span class="muted">(${data.took_ms} ms${state.deletedReasonFilter ? ` • ${esc(state.deletedReasonFilter)}` : ""})</span>`;
  renderVoterCollection($("#deletedContainer"), data.results || [], "cards", q);
}

$("#deletedFilterInput").addEventListener("input", () => { clearTimeout(delDebounce); delDebounce = setTimeout(loadDeletedList, 200); });
$("#deletedDocFilter").addEventListener("change", loadDeletedList);
$("#exportDeletedXlsxBtn").addEventListener("click", () => downloadExport("/api/export/xlsx", { query: $("#deletedFilterInput").value.trim(), status: "deleted", reason_filter: state.deletedReasonFilter, doc_ids: $("#deletedDocFilter").value !== "all" ? [Number($("#deletedDocFilter").value)] : null, limit: 20000 }, "deleted_voters.xlsx"));
$("#exportDeletedCsvBtn").addEventListener("click", () => downloadExport("/api/export/csv", { query: $("#deletedFilterInput").value.trim(), status: "deleted", reason_filter: state.deletedReasonFilter, doc_ids: $("#deletedDocFilter").value !== "all" ? [Number($("#deletedDocFilter").value)] : null, limit: 20000 }, "deleted_voters.csv"));

// ---------------- Saved Shortlist Tab ----------------
async function loadSavedList() {
  const ids = [...state.savedIds];
  if (!ids.length) {
    $("#savedContainer").innerHTML = `<div class="empty-state"><h3>Your shortlist is empty</h3><p>Click the star (☆) on any voter card to bookmark them for printing, WhatsApp sharing, or Excel export.</p></div>`;
    return;
  }
  const res = await fetch("/api/voters/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }) });
  const data = await res.json();
  renderVoterCollection($("#savedContainer"), data.voters || [], "cards");
}
$("#exportSavedXlsxBtn").addEventListener("click", () => state.savedIds.size && downloadExport("/api/voters/batch/export/xlsx", { ids: [...state.savedIds] }, "saved_voters.xlsx"));
$("#exportSavedCsvBtn").addEventListener("click", () => state.savedIds.size && downloadExport("/api/voters/batch/export/csv", { ids: [...state.savedIds] }, "saved_voters.csv"));
$("#clearSavedBtn").addEventListener("click", () => {
  if (!state.savedIds.size || !confirm("Clear all starred voters from your shortlist?")) return;
  state.savedIds.clear();
  localStorage.setItem(STORAGE_SAVED, "[]");
  updateSavedBadge();
  loadSavedList();
});
$("#copySavedWhatsappBtn").addEventListener("click", async () => {
  if (!state.savedIds.size) return showToast("Shortlist is empty.");
  const res = await fetch("/api/voters/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: [...state.savedIds] }) });
  const data = await res.json();
  const text = (data.voters || []).map((v, i) => formatWhatsappSlip(v, `${i + 1}. `)).join("\n\n");
  navigator.clipboard?.writeText(text).then(() => showToast(`Copied ${data.count} voter(s) for WhatsApp!`));
});

// ---------------- Analytics & Per-PDF Table ----------------
async function loadAnalytics() {
  const res = await fetch("/api/analytics");
  const a = await res.json();
  $("#analyticsKpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">Indexed PDFs</div><div class="kpi-val">${a.ready_pdfs} / ${state.maxPdfs}</div></div>
    <div class="kpi"><div class="kpi-label">Total Voters</div><div class="kpi-val">${a.total_voters.toLocaleString()}</div></div>
    <div class="kpi kpi-active"><div class="kpi-label">Active (सक्रिय)</div><div class="kpi-val">${a.active_voters.toLocaleString()}</div></div>
    <div class="kpi kpi-danger"><div class="kpi-label">Deleted (विलोपित)</div><div class="kpi-val">${a.deleted_voters.toLocaleString()} <span style="font-size:13px;font-weight:600">(${a.deleted_percent}%)</span></div></div>
    <div class="kpi"><div class="kpi-label">Male / Female</div><div class="kpi-val" style="font-size:19px">${a.male_voters.toLocaleString()} / ${a.female_voters.toLocaleString()}</div></div>
    <div class="kpi kpi-warn"><div class="kpi-label">Duplicate Groups</div><div class="kpi-val">${a.duplicate_epic_groups + a.duplicate_name_groups}</div></div>`;

  const rWrap = $("#deletionReasonsChart");
  if (!a.deletion_reasons?.length) rWrap.innerHTML = `<p class="muted">No deleted entries detected yet.</p>`;
  else {
    const maxR = Math.max(...a.deletion_reasons.map((r) => r.cnt));
    rWrap.innerHTML = a.deletion_reasons.map((r) => `
      <div class="bar-item">
        <div class="bar-top"><span>${esc(r.deletion_reason)}</span><strong>${r.cnt}</strong></div>
        <div class="bar-track"><div class="bar-fill danger" style="width:${Math.round((r.cnt / maxR) * 100)}%"></div></div>
      </div>`).join("");
  }

  const ages = Object.entries(a.age_distribution || {});
  const maxA = Math.max(1, ...ages.map(([, v]) => v));
  $("#ageChart").innerHTML = ages.map(([k, v]) => `
    <div class="bar-item">
      <div class="bar-top"><span>${k} years</span><strong>${v.toLocaleString()}</strong></div>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.round((v / maxA) * 100)}%"></div></div>
    </div>`).join("");

  const pp = a.per_pdf || [];
  $("#perPdfTableWrap").innerHTML = !pp.length ? `<p class="muted" style="padding:12px">No indexed PDFs yet.</p>` : `
    <table class="data-table">
      <thead><tr><th>PDF File</th><th>Part</th><th>Pages</th><th>Total</th><th>Active</th><th>Deleted</th><th>% Deleted</th><th>M / F</th></tr></thead>
      <tbody>
        ${pp.map((p) => `
          <tr class="clickable-row" onclick="jumpToPdf(${p.id})">
            <td><strong>${esc(p.filename)}</strong></td>
            <td>${esc(p.part_no || "—")}</td>
            <td>${p.page_count}</td>
            <td>${p.total_voters}</td>
            <td style="color:var(--active-fg);font-weight:600">${p.active_voters}</td>
            <td style="color:var(--danger);font-weight:700">${p.deleted_voters}</td>
            <td><span class="heat-bar"><span class="heat-fill" style="width:${Math.min(100, p.deleted_percent * 4)}%"></span></span>${p.deleted_percent}%</td>
            <td>${p.male_voters} / ${p.female_voters}</td>
          </tr>`).join("")}
      </tbody>
    </table>`;
}

async function loadDuplicates() {
  const kind = $("#dupKindFilter").value;
  const res = await fetch(`/api/duplicates?kind=${encodeURIComponent(kind)}&limit=100`);
  const data = await res.json();
  const wrap = $("#duplicatesContainer");
  if (!data.groups?.length) {
    wrap.innerHTML = `<p class="muted" style="margin-top:8px">No probable duplicate entries detected across uploaded PDFs.</p>`;
    return;
  }
  wrap.innerHTML = data.groups.map((g) => `
    <div class="dup-group">
      <div class="dup-group-head">
        <span>${esc(g.type)}: <span class="mono">${esc(g.key)}</span></span>
        <span class="sum-badge sum-mod">${g.count} entries</span>
      </div>
      ${g.records.map((r) => `
        <div class="family-item ${r.status === "deleted" ? "is-deleted" : ""}" style="margin-top:6px">
          <div>
            <strong>${esc(r.voter_name || "—")}</strong>
            <span class="muted"> • ${esc(r.relation_type || "")} ${esc(r.relative_name || "")} • EPIC: <span class="mono">${esc(r.epic_no || "—")}</span></span>
            <div class="muted" style="font-size:11.5px">${esc(r.original_filename)} • Page ${r.page_number} • House ${esc(r.house_no || "—")}</div>
          </div>
          <div style="display:flex;gap:6px;align-items:center">
            ${r.status === "deleted" ? `<span class="status-badge status-deleted">DELETED</span>` : `<span class="status-badge status-active">ACTIVE</span>`}
            <button class="btn btn-sm" onclick="openProofModal(${r.id}, 'crop')">Proof</button>
          </div>
        </div>`).join("")}
    </div>`).join("");
}
$("#dupKindFilter").addEventListener("change", loadDuplicates);
$("#refreshDupBtn").addEventListener("click", loadDuplicates);

// ---------------- Printable Voter Slip & WhatsApp Formatter ----------------
function formatWhatsappSlip(v, prefix = "") {
  const statusLine = v.status === "deleted"
    ? `⚠️ *STATUS: DELETED (विलोपित)* — ${v.deletion_reason || "विलोपित"}`
    : v.status === "modified"
      ? `✏️ *STATUS: MODIFIED (संशोधित #)*`
      : `✅ *STATUS: ACTIVE (सक्रिय)*`;
  return [
    `${prefix}*मतदाता विवरण / Voter Record*`,
    statusLine,
    `नाम / Name: ${v.voter_name || "—"}`,
    `${v.relation_type || "Relative"}: ${v.relative_name || "—"}`,
    v.epic_no ? `EPIC No: ${v.epic_no}` : null,
    `मकान सं. / House: ${v.house_no || "—"} | आयु / Age: ${v.age ?? "—"} | लिंग: ${v.gender || "—"}`,
    `PDF: ${v.original_filename} | Page: ${v.page_number}${v.serial_no ? ` | Serial #${v.serial_no}` : ""}`,
  ].filter(Boolean).join("\n");
}

window.openSlipModal = async (voterId) => {
  let voter = state.lastResults.find((x) => x.id === voterId) || null;
  if (!voter) {
    const r = await fetch(`/api/voters/${voterId}`);
    if (r.ok) voter = await r.json();
  }
  if (!voter) return;
  state.currentSlipVoter = voter;
  const isDel = voter.status === "deleted";
  $("#slipContent").className = `voter-slip ${isDel ? "is-deleted" : ""}`;
  $("#slipContent").innerHTML = `
    <div class="slip-banner">
      <div>
        <div class="slip-title">Matdata Khoj • मतदाता सत्यापन पर्ची</div>
        <div class="slip-sub">${esc(voter.constituency || voter.original_filename)} ${voter.part_no ? `• Part ${esc(voter.part_no)}` : ""}</div>
      </div>
      ${isDel
        ? `<span class="status-badge status-deleted">DELETED • विलोपित</span>`
        : voter.status === "modified"
          ? `<span class="status-badge status-modified">MODIFIED (#)</span>`
          : `<span class="status-badge status-active">ACTIVE • सक्रिय</span>`}
    </div>
    ${isDel ? `<div class="vc-del-reason" style="margin-bottom:10px">Deletion Mark: ${esc(voter.deletion_reason || "विलोपित")}</div>` : ""}
    <div class="slip-grid">
      <div><span class="vc-label">Voter Name / निर्वाचक का नाम</span><div class="vc-val">${esc(voter.voter_name || "—")}</div></div>
      <div><span class="vc-label">${esc(voter.relation_type || "Relative")} / संबंध</span><div class="vc-val">${esc(voter.relative_name || "—")}</div></div>
      <div><span class="vc-label">EPIC Number</span><div class="vc-val mono">${esc(voter.epic_no || "—")}</div></div>
      <div><span class="vc-label">House No / मकान सं.</span><div class="vc-val">${esc(voter.house_no || "—")}</div></div>
      <div><span class="vc-label">Age &amp; Gender</span><div class="vc-val">${voter.age ?? "—"} yrs • ${esc(voter.gender || "—")}</div></div>
      <div><span class="vc-label">Roll Source</span><div class="vc-val">${esc(voter.original_filename)} (P.${voter.page_number}${voter.serial_no ? ` #${esc(voter.serial_no)}` : ""})</div></div>
    </div>
    <div style="font-size:11.5px;color:#526478;font-weight:600">Original Electoral Roll Card Proof:</div>
    <img class="slip-proof-img" src="/api/voters/${voter.id}/image?crop=true&dpi=200" alt="Original Hindi card proof" />
  `;
  $("#slipModal").classList.remove("hidden");
};
$("#slipCopyWhatsappBtn").addEventListener("click", () => {
  if (!state.currentSlipVoter) return;
  navigator.clipboard?.writeText(formatWhatsappSlip(state.currentSlipVoter)).then(() => showToast("Copied bilingual WhatsApp summary!"));
});

// ---------------- Proof Modal ----------------
window.openProofModal = async (voterId, mode = "page") => {
  let voter = state.lastResults.find((x) => x.id === voterId) || null;
  if (!voter) {
    try { const r = await fetch(`/api/voters/${voterId}`); if (r.ok) voter = await r.json(); } catch {}
  }
  state.proof.voterId = voterId;
  state.proof.mode = mode;
  state.proof.isBrowseOnly = false;
  state.proof.sourcePage = voter ? voter.page_number : 1;

  if (voter) {
    const doc = state.docs.find((d) => d.id === voter.doc_id);
    state.proof.docId = voter.doc_id;
    state.proof.page = voter.page_number;
    state.proof.maxPage = doc ? doc.page_count : voter.page_number;
    $("#proofTitle").textContent = `${voter.voter_name || "Voter"} ${voter.status === "deleted" ? "— DELETED (विलोपित)" : ""}`;
    $("#proofSubtitle").textContent = `${voter.original_filename} • Page ${voter.page_number}${voter.serial_no ? ` • Serial #${voter.serial_no}` : ""}`;
    $("#proofMeta").innerHTML = `
      ${voter.status === "deleted"
        ? `<span class="status-badge status-deleted">DELETED: ${esc(voter.deletion_reason || "विलोपित")}</span>`
        : voter.status === "modified"
          ? `<span class="status-badge status-modified">MODIFIED: ${esc(voter.deletion_reason || "संशोधित")}</span>`
          : `<span class="status-badge status-active">ACTIVE</span>`}
      ${voter.epic_no ? `<span class="doc-chip mono">${esc(voter.epic_no)}</span>` : ""}
      ${voter.relative_name ? `<span class="doc-chip">${esc(voter.relation_type)}: ${esc(voter.relative_name)}</span>` : ""}
      ${voter.house_no ? `<span class="doc-chip">House: ${esc(voter.house_no)}</span>` : ""}
    `;
    const sigTxt = (voter.deletion_signals || []).length ? `Signals: ${voter.deletion_signals.join(", ")}\n\n` : "";
    $("#proofRawText").textContent = `${sigTxt}Method: ${voter.extraction_method}\n${voter.raw_text || ""}`;
  }
  updateProofModalImage();
  $("#proofModal").classList.remove("hidden");
};

window.openDocPreview = (docId, maxPage, filename) => {
  state.proof.voterId = null;
  state.proof.docId = docId;
  state.proof.page = 1;
  state.proof.maxPage = maxPage;
  state.proof.mode = "page";
  state.proof.isBrowseOnly = true;
  $("#proofTitle").textContent = filename;
  $("#proofSubtitle").textContent = `Browsing original PDF (${maxPage} pages)`;
  $("#proofMeta").innerHTML = "";
  $("#proofRawText").textContent = "";
  updateProofModalImage();
  $("#proofModal").classList.remove("hidden");
};

function updateProofModalImage() {
  const isCrop = state.proof.mode === "crop" && !state.proof.isBrowseOnly;
  $("#proofModeBoth").classList.toggle("active", !isCrop);
  $("#proofModeCrop").classList.toggle("active", isCrop);
  $("#proofModeCrop").disabled = state.proof.isBrowseOnly;
  $("#proofPageLabel").textContent = `Page ${state.proof.page} / ${state.proof.maxPage}`;
  $("#proofPrevPage").disabled = state.proof.page <= 1;
  $("#proofNextPage").disabled = state.proof.page >= state.proof.maxPage;
  let src;
  if (!state.proof.isBrowseOnly && state.proof.voterId && isCrop) {
    src = `/api/voters/${state.proof.voterId}/image?crop=true&dpi=200`;
  } else if (!state.proof.isBrowseOnly && state.proof.voterId && state.proof.page === state.proof.sourcePage) {
    src = `/api/voters/${state.proof.voterId}/image?crop=false&dpi=150`;
  } else {
    src = `/api/documents/${state.proof.docId}/page/${state.proof.page}/image?dpi=140`;
  }
  $("#proofImg").src = src;
}
$("#proofModeBoth").addEventListener("click", () => { state.proof.mode = "page"; updateProofModalImage(); });
$("#proofModeCrop").addEventListener("click", () => { state.proof.mode = "crop"; updateProofModalImage(); });
$("#proofPrevPage").addEventListener("click", () => { if (state.proof.page > 1) { state.proof.page--; state.proof.mode = "page"; updateProofModalImage(); } });
$("#proofNextPage").addEventListener("click", () => { if (state.proof.page < state.proof.maxPage) { state.proof.page++; state.proof.mode = "page"; updateProofModalImage(); } });

// ---------------- Family Modal ----------------
window.openFamilyModal = async (voterId) => {
  const res = await fetch(`/api/voters/${voterId}/family`);
  if (!res.ok) return;
  const data = await res.json();
  const a = data.anchor;
  $("#familyTitle").textContent = `House No ${data.house_no || "—"} (${data.count} members)`;
  $("#familySubtitle").textContent = `${a.original_filename}${a.part_no ? ` • Part ${a.part_no}` : ""} • ${data.deleted_count} deleted`;
  $("#familyList").innerHTML = (data.members || []).map((m) => `
    <div class="family-item ${m.status === "deleted" ? "is-deleted" : ""}">
      <div>
        <strong>${esc(m.voter_name || "—")}</strong>
        <span class="muted"> • ${esc(m.relation_type || "")} ${esc(m.relative_name || "—")}</span>
        <div class="muted" style="font-size:12px">EPIC: <span class="mono">${esc(m.epic_no || "—")}</span> • Age ${m.age ?? "—"} • ${esc(m.gender || "—")} • Page ${m.page_number}</div>
        ${m.status === "deleted" ? `<div style="color:var(--danger);font-size:12px;font-weight:600">DELETED: ${esc(m.deletion_reason)}</div>` : ""}
      </div>
      <div style="display:flex;gap:6px;align-items:center">
        ${m.status === "deleted" ? `<span class="status-badge status-deleted">DELETED</span>` : `<span class="status-badge status-active">ACTIVE</span>`}
        <button class="btn btn-sm" onclick="document.getElementById('familyModal').classList.add('hidden'); openProofModal(${m.id}, 'crop');">Proof</button>
      </div>
    </div>`).join("");
  $("#familyModal").classList.remove("hidden");
};

$$("[data-close-modal]").forEach((el) => {
  el.addEventListener("click", () => {
    $("#proofModal").classList.add("hidden");
    $("#familyModal").classList.add("hidden");
    $("#slipModal").classList.add("hidden");
  });
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    $("#proofModal").classList.add("hidden");
    $("#familyModal").classList.add("hidden");
    $("#slipModal").classList.add("hidden");
    hideSuggest();
  } else if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    switchTab("search");
    $("#searchQuery").focus();
  }
});

// ---------------- Boot ----------------
(async function init() {
  initHindiPad();
  renderRecentQueries();
  updateSavedBadge();
  await loadSystem();
  await loadDocuments();
  await runSearch();
})();
