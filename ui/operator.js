(function () {
  "use strict";

  const sample = "Paris is home to one of the world’s most recognized landmarks. The Eiffel Tower’s structure was completed in 1889. It opened to the public on March 31, 1889. Visitors increased by 27% in 2025.";
  const source = document.getElementById("operatorSource");
  const fileInput = document.getElementById("operatorFile");
  const fileName = document.getElementById("operatorFileName");
  const claimList = document.getElementById("operatorClaimList");
  const operatorCopy = document.getElementById("operatorCopy");
  const operatorDetail = document.getElementById("operatorDetail");
  const claimCount = document.getElementById("operatorClaimCount");
  const progress = document.getElementById("reviewProgress");
  const pageBook = document.getElementById("pageBook");
  const dropZone = document.getElementById("operatorDropZone");
  const caseSelect = document.getElementById("caseSelect");
  const downloadReport = document.getElementById("downloadReport");
  const runStatus = document.getElementById("runStatus");
  const runReport = document.getElementById("runReport");
  const submittedSourcesPanel = document.getElementById("submittedSourcesPanel");
  const submittedSourcesText = document.getElementById("submittedSourcesText");
  let currentCase = null;
  let extracted = [];
  let activeClaimId = null;
  let isHosted = false;
  let sourceSearchAvailable = false;

  const classNames = {
    "Financial / Economic": "financial",
    "Statistical": "statistical",
    "Historical": "historical",
    "Scientific / Technical": "scientific",
    "Health / Medical": "health",
    "Legal / Regulatory": "legal",
    "Product / Performance": "product",
    "Attribution / Quotation": "attribution",
    "General Factual": "general",
    "Other Verifiable": "other"
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (char) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char];
    });
  }

  async function api(path, options) {
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || result.detail || "DPP-AUDIT request failed.");
    return result;
  }

  function showError(error) {
    runStatus.textContent = error.name === "TypeError"
      ? "Could not reach the local app. Start it with python -m dpp_audit.local_app."
      : (error.message || "Local DPP-AUDIT request failed.");
    runStatus.classList.add("is-error");
  }

  function typeClass(claim) {
    return "type-" + (classNames[claim.type] || "other");
  }

  function renderOriginal(text) {
    operatorCopy.innerHTML = "";
    if (!text) {
      operatorCopy.innerHTML = '<p class="empty-state">Load or paste material, then choose Create local case.</p>';
      return;
    }
    let cursor = 0;
    extracted.forEach(function (claim, index) {
      operatorCopy.appendChild(document.createTextNode(text.slice(cursor, claim.start)));
      const span = document.createElement("span");
      span.className = "claim-mark " + typeClass(claim) + (activeClaimId === claim.id ? " is-selected" : "");
      span.appendChild(document.createTextNode(text.slice(claim.start, claim.end)));
      const flag = document.createElement("button");
      flag.type = "button";
      flag.className = "inline-flag";
      flag.textContent = String(index + 1);
      flag.dataset.claimId = claim.id;
      flag.setAttribute("aria-label", "Open claim " + String(index + 1));
      flag.setAttribute("aria-pressed", activeClaimId === claim.id ? "true" : "false");
      span.appendChild(flag);
      operatorCopy.appendChild(span);
      cursor = claim.end;
    });
    operatorCopy.appendChild(document.createTextNode(text.slice(cursor)));
  }

  function updateProgress() {
    const confirmed = extracted.filter(function (claim) {
      return claim.status === "confirmed" || claim.reviewed;
    }).length;
    progress.textContent = isHosted
      ? confirmed + " / " + extracted.length + " confirmed"
      : confirmed + " / " + extracted.length + " checked";
  }

  function renderList() {
    claimList.innerHTML = "";
    if (!extracted.length) {
      claimList.innerHTML = '<p class="empty-state">No candidate claims found by the local pattern scan. It may miss claims.</p>';
      claimCount.textContent = "0";
      progress.textContent = isHosted ? "0 / 0 confirmed" : "0 / 0 checked";
      return;
    }
    extracted.forEach(function (claim, index) {
      const row = document.createElement("div");
      row.className = "operator-claim-row " + typeClass(claim) + (claim.reviewed ? " is-reviewed" : "") + (activeClaimId === claim.id ? " is-selected" : "");
      const stateControl = isHosted
        ? '<span class="claim-review-state">' + escapeHtml(claim.status || "suggested") + '</span>'
        : '<label aria-label="Mark claim ' + String(index + 1) + ' reviewed"><input class="operator-check" type="checkbox" data-review-id="' + escapeHtml(claim.id) + '"' + (claim.reviewed ? " checked" : "") + '></label>';
      row.innerHTML =
        '<span class="operator-claim-number">' + String(index + 1).padStart(2, "0") + '</span>' +
        '<button class="operator-claim-open" type="button" data-claim-id="' + escapeHtml(claim.id) + '" aria-pressed="' + (activeClaimId === claim.id ? "true" : "false") + '">' +
        '<span class="operator-claim-copy">' + escapeHtml(claim.text) +
        '<span class="operator-claim-type">' + escapeHtml(claim.type) + '</span></span></button>' +
        stateControl;
      claimList.appendChild(row);
    });
    claimCount.textContent = String(extracted.length);
    updateProgress();
  }

  function foundIndex(claim) {
    return extracted.findIndex(function (item) { return item.id === claim.id; });
  }

  function renderDetail(claim) {
    activeClaimId = claim.id;
    const linkedEvidence = currentCase.evidence.filter(function (item) {
      return item.record.claim_id === claim.id;
    });
    const ruleResult = currentCase.run && currentCase.run.record.rule_results.find(function (item) {
      return item.requirement_id === "REQ-" + claim.id;
    });
    const evidenceHtml = linkedEvidence.length
      ? linkedEvidence.map(function (item) {
        return '<article class="local-evidence-card"><strong>' + escapeHtml(item.record.source_name) + '</strong>' +
          '<span>' + escapeHtml(item.assessment.support) + ' · quality ' + escapeHtml(item.record.quality_score) + '</span>' +
          '<p>' + escapeHtml(item.record.passage_or_location) + '</p><small>' + escapeHtml(item.record.source_reference) + '</small></article>';
      }).join("")
      : '<p class="operator-evidence-empty">No manual evidence has been entered for this claim.</p>';
    const sourceSearch = (currentCase.source_searches || []).find(function (item) {
      return item.claim_id === claim.id;
    });
    const sourceCandidates = sourceSearch && sourceSearch.status === "completed"
      ? sourceSearch.results.map(function (item) {
        return '<article class="source-candidate-card"><strong>' + escapeHtml(item.title || "Untitled source") + '</strong>' +
          '<a href="' + escapeHtml(item.url) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(item.url) + '</a>' +
          (item.snippet ? '<p>' + escapeHtml(item.snippet) + '</p>' : '') +
          '<span>Perplexity discovery · unverified candidate</span>' +
          '<button class="operator-quiet-button" type="button" data-use-source="' + escapeHtml(item.id) + '" data-claim-id="' + escapeHtml(claim.id) + '">Use URL in manual review</button></article>';
      }).join("")
      : "";
    const sourceSearchPanel = isHosted && claim.status === "confirmed"
      ? '<section class="source-discovery-panel"><h5>Source discovery · human review required</h5>' +
        (!currentCase.external_provider_consent
          ? '<p class="operator-evidence-empty">Customer did not consent to sending claim text to the external provider.</p>'
          : !sourceSearchAvailable
            ? '<p class="operator-evidence-empty">Perplexity is not configured for this service.</p>'
            : sourceSearch
              ? (sourceSearch.status === "completed"
                ? (sourceCandidates || '<p class="operator-evidence-empty">No source candidates were returned.</p>')
                : sourceSearch.status === "failed"
                  ? '<p class="operator-evidence-empty">Search failed; this claim’s one search attempt has been used.</p>'
                  : '<p class="operator-evidence-empty">Search is in progress.</p>')
              : '<p>Search only uses this confirmed claim. The first search is limited to five results; no candidate is treated as evidence.</p>' +
                '<button class="work-button" type="button" data-search-claim="' + escapeHtml(claim.id) + '">Find source candidates</button>') +
        '</section>'
      : "";
    const reviewActions = isHosted
      ? '<div class="claim-review-actions"><span>Human confirmation: <strong>' + escapeHtml(claim.status || "suggested") + '</strong></span>' +
        '<button class="work-button" type="button" data-review-status="confirmed" data-claim-id="' + escapeHtml(claim.id) + '">Confirm claim</button>' +
        '<button class="operator-quiet-button" type="button" data-review-status="excluded" data-claim-id="' + escapeHtml(claim.id) + '">Exclude claim</button></div>'
      : "";
    const evidenceForm = isHosted && claim.status !== "confirmed"
      ? '<p class="operator-evidence-empty">Confirm this claim before recording evidence.</p>'
      : '<form id="manualEvidenceForm" class="manual-evidence-form" data-claim-id="' + escapeHtml(claim.id) + '">' +
        '<h5>Add manual source assessment</h5>' +
        '<label>Source name<input name="source_name" required maxlength="200"></label>' +
        '<label>Source type<input name="source_type" required maxlength="100" value="official"></label>' +
        '<label>Source reference<input name="source_reference" required maxlength="1000" placeholder="URL or document identifier"></label>' +
        '<label>Retrieved date<input name="retrieved_date" type="date" required value="' + new Date().toISOString().slice(0, 10) + '"></label>' +
        '<label>Quality score (0–100)<input name="quality_score" type="number" min="0" max="100" value="70" required></label>' +
        '<label>Support assessment<select name="support"><option value="direct">Direct</option><option value="partial">Partial</option><option value="unsupported">Unsupported</option><option value="contradicted">Contradicted</option><option value="outdated">Outdated</option><option value="unclear">Unclear</option><option value="expert_review">Expert review</option></select></label>' +
        '<label class="evidence-wide">Exact passage or location<textarea name="passage_or_location" rows="3" required maxlength="5000"></textarea></label>' +
        '<label class="evidence-wide">Assessment rationale<input name="rationale" required maxlength="2000"></label>' +
        '<button class="work-button evidence-wide" type="submit">Save human assessment</button></form>';
    operatorDetail.innerHTML =
      '<div class="operator-detail-heading"><div><span class="operator-detail-id">' + escapeHtml(claim.id) + ' · ' + escapeHtml(claim.type) +
      '</span><h4>Claim ' + String(foundIndex(claim) + 1).padStart(2, "0") + '</h4></div><span class="neutral-status">Not independently verified</span></div>' +
      reviewActions +
      '<div class="operator-detail-grid">' +
      '<div class="operator-detail-block"><h5>What</h5><p>“' + escapeHtml(claim.text) + '”</p></div>' +
      '<div class="operator-detail-block"><h5>Evaluation</h5><p>' + escapeHtml(ruleResult ? ruleResult.status + ": " + ruleResult.reason : "Not run") + '</p></div></div>' +
      sourceSearchPanel +
      '<div class="local-evidence-list"><h5>Manually entered evidence · not fetched or authenticated</h5>' + evidenceHtml + '</div>' +
      evidenceForm;
    operatorDetail.hidden = false;
    document.querySelectorAll(".operator-claim-row").forEach(function (row) {
      row.classList.toggle("is-selected", row.querySelector("[data-claim-id]")?.dataset.claimId === claim.id);
    });
    document.querySelectorAll(".operator-claim-open, .operator-copy [data-claim-id]").forEach(function (item) {
      const selected = item.dataset.claimId === claim.id;
      item.setAttribute("aria-pressed", selected ? "true" : "false");
      const marker = item.closest(".claim-mark");
      if (marker) marker.classList.toggle("is-selected", selected);
    });
  }

  function renderCase(testCase) {
    currentCase = testCase;
    extracted = testCase.claims.map(function (claim) {
      return Object.assign({}, claim, {
        start: claim.start === undefined ? claim.start_offset : claim.start,
        end: claim.end === undefined ? claim.end_offset : claim.end,
        status: claim.status || (claim.reviewed ? "confirmed" : "suggested")
      });
    });
    activeClaimId = null;
    source.value = testCase.source_text;
    submittedSourcesText.textContent = testCase.submitted_sources;
    submittedSourcesPanel.hidden = !testCase.submitted_sources.trim();
    renderOriginal(testCase.source_text);
    renderList();
    operatorDetail.hidden = true;
    downloadReport.hidden = !testCase.run;
    if (testCase.run) {
      downloadReport.href = "/api/audits/" + encodeURIComponent(testCase.id) + "/report.pdf";
    }
    if (testCase.run) {
      const run = testCase.run.record;
      runStatus.textContent = "Run: " + run.overall_status.toUpperCase() + " · rules-based only; no source authentication or truth guarantee.";
      runReport.textContent = testCase.run.report;
      runReport.hidden = false;
    } else {
      runStatus.textContent = "Case loaded. Add manual source assessments, then run DPP-AUDIT.";
      runReport.textContent = "";
      runReport.hidden = true;
    }
    runStatus.classList.remove("is-error");
  }

  async function loadCase(caseId) {
    if (!caseId) return;
    try {
      renderCase(await api("/api/audits/" + encodeURIComponent(caseId)));
    } catch (error) {
      showError(error);
    }
  }

  async function refreshCases(selectedId) {
    try {
      const result = await api("/api/audits");
      caseSelect.innerHTML = "";
      if (!result.audits.length) {
        caseSelect.add(new Option("No cases yet", ""));
        currentCase = null;
        extracted = [];
        renderOriginal("");
        renderList();
        return;
      }
      result.audits.forEach(function (item) {
        const label = item.id + " · " + item.claim_count + " claims · " + new Date(item.created_at).toLocaleString();
        caseSelect.add(new Option(label, item.id));
      });
      const id = selectedId || caseSelect.value || result.audits[0].id;
      caseSelect.value = id;
      await loadCase(id);
    } catch (error) {
      showError(error);
    }
  }

  function showPage(pageId) {
    const current = document.querySelector(".work-page:not([hidden])");
    const next = document.getElementById(pageId);
    if (!current || !next || current === next || pageBook.classList.contains("is-turning")) return;
    pageBook.classList.add("is-turning");
    window.setTimeout(function () {
      current.hidden = true;
      next.hidden = false;
      document.querySelectorAll(".page-tab").forEach(function (tab) {
        const active = tab.dataset.page === pageId;
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-pressed", active ? "true" : "false");
      });
      window.requestAnimationFrame(function () { pageBook.classList.remove("is-turning"); });
    }, 210);
  }

  document.querySelectorAll(".page-tab").forEach(function (tab) {
    tab.addEventListener("click", function () { showPage(tab.dataset.page); });
  });

  document.getElementById("generateTopics").addEventListener("click", function () {
    const topic = document.getElementById("topicInput").value.trim();
    const suggestions = document.getElementById("topicSuggestions");
    suggestions.innerHTML = "";
    if (!topic) {
      suggestions.innerHTML = "<li>Enter a topic first.</li>";
      return;
    }
    [
      "What precise factual statements are being made about " + topic + "?",
      "Which primary or official sources directly address " + topic + "?",
      "Which independent sources could confirm or qualify those statements?"
    ].forEach(function (suggestion) {
      const item = document.createElement("li");
      item.textContent = suggestion;
      suggestions.appendChild(item);
    });
  });

  document.getElementById("loadExample").addEventListener("click", function () {
    source.value = sample;
    fileName.textContent = "Eiffel Tower sample text";
  });

  function readFile(file) {
    fileName.textContent = file.name;
    if (!/\.(txt|md|csv)$/i.test(file.name)) {
      source.value = "";
      fileName.textContent = file.name + " — local test app reads TXT, MD, CSV only";
      return;
    }
    const reader = new FileReader();
    reader.onload = function () { source.value = String(reader.result || ""); };
    reader.onerror = function () { showError(new Error("Could not read the selected text file.")); };
    reader.readAsText(file);
  }

  fileInput.addEventListener("change", function () {
    const file = fileInput.files && fileInput.files[0];
    if (file) readFile(file);
  });

  ["dragenter", "dragover"].forEach(function (eventName) {
    dropZone.addEventListener(eventName, function (event) {
      event.preventDefault();
      dropZone.classList.add("is-dragging");
    });
  });
  ["dragleave", "dragend", "drop"].forEach(function (eventName) {
    dropZone.addEventListener(eventName, function (event) {
      event.preventDefault();
      dropZone.classList.remove("is-dragging");
    });
  });
  dropZone.addEventListener("drop", function (event) {
    const file = event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) readFile(file);
  });

  document.getElementById("extractClaims").addEventListener("click", async function () {
    if (!source.value.trim()) {
      showError(new Error("Enter or load text before creating a local case."));
      return;
    }
    try {
      const testCase = await api("/api/audits", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_text: source.value })
      });
      await refreshCases(testCase.id);
    } catch (error) {
      showError(error);
    }
  });

  document.getElementById("refreshCases").addEventListener("click", function () {
    refreshCases(caseSelect.value);
  });
  caseSelect.addEventListener("change", function () { loadCase(caseSelect.value); });

  document.getElementById("runAudit").addEventListener("click", async function () {
    if (!currentCase) {
      showError(new Error("Select or create a local test case first."));
      return;
    }
    try {
      renderCase(await api("/api/audits/" + encodeURIComponent(currentCase.id) + "/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      }));
    } catch (error) {
      showError(error);
    }
  });

  document.addEventListener("click", function (event) {
    const searchButton = event.target.closest("[data-search-claim]");
    if (searchButton && currentCase) {
      const claimId = searchButton.dataset.searchClaim;
      searchButton.disabled = true;
      api("/api/audits/" + encodeURIComponent(currentCase.id) + "/claims/" +
        encodeURIComponent(claimId) + "/sources/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      }).then(function () {
        return loadCase(currentCase.id);
      }).then(function () {
        const selected = extracted.find(function (item) { return item.id === claimId; });
        if (selected) renderDetail(selected);
      }).catch(showError);
      return;
    }
    const useSourceButton = event.target.closest("[data-use-source]");
    if (useSourceButton && currentCase) {
      const form = document.getElementById("manualEvidenceForm");
      const search = (currentCase.source_searches || []).find(function (item) {
        return item.claim_id === useSourceButton.dataset.claimId;
      });
      const candidate = search && search.results.find(function (item) {
        return item.id === useSourceButton.dataset.useSource;
      });
      if (form && candidate) {
        form.elements.source_name.value = candidate.title || "Web source";
        form.elements.source_type.value = "web";
        form.elements.source_reference.value = candidate.url;
        form.elements.passage_or_location.focus();
      }
      return;
    }
    const reviewButton = event.target.closest("[data-review-status]");
    if (reviewButton && currentCase) {
      const claimId = reviewButton.dataset.claimId;
      const claim = extracted.find(function (item) { return item.id === claimId; });
      if (!claim) return;
      const reviewStatus = reviewButton.dataset.reviewStatus;
      const requestBody = isHosted
        ? { status: reviewStatus }
        : { reviewed: reviewStatus === "confirmed" };
      api("/api/audits/" + encodeURIComponent(currentCase.id) +
        "/claims/" + encodeURIComponent(claimId) + "/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(requestBody)
      }).then(function (updated) {
        renderCase(updated);
        const selected = extracted.find(function (item) { return item.id === claimId; });
        if (selected) renderDetail(selected);
      }).catch(showError);
      return;
    }
    const target = event.target.closest("button[data-claim-id]");
    if (!target || !currentCase) return;
    const claim = extracted.find(function (item) { return item.id === target.dataset.claimId; });
    if (claim) {
      renderDetail(claim);
      renderOriginal(currentCase.source_text);
    }
  });

  document.addEventListener("change", async function (event) {
    const checkbox = event.target.closest("[data-review-id]");
    if (!checkbox || !currentCase) return;
    try {
      const claimId = checkbox.dataset.reviewId;
      const result = await api("/api/audits/" + encodeURIComponent(currentCase.id) +
        "/claims/" + encodeURIComponent(claimId) + "/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reviewed: checkbox.checked })
      });
      renderCase(result);
    } catch (error) {
      checkbox.checked = !checkbox.checked;
      showError(error);
    }
  });

  document.addEventListener("submit", async function (event) {
    const form = event.target.closest("#manualEvidenceForm");
    if (!form || !currentCase) return;
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form).entries());
    data.claim_id = form.dataset.claimId;
    data.quality_score = Number(data.quality_score);
    try {
      const updated = await api("/api/audits/" + encodeURIComponent(currentCase.id) + "/evidence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data)
      });
      renderCase(updated);
      const claim = extracted.find(function (item) { return item.id === data.claim_id; });
      if (claim) renderDetail(claim);
    } catch (error) {
      showError(error);
    }
  });

  api("/api/health").then(function (health) {
    isHosted = health.service === "hosted";
    sourceSearchAvailable = health.source_search_available === "true";
    return refreshCases();
  }).catch(showError);
})();
