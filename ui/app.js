(function () {
  "use strict";

  const sample = "Paris is home to one of the world’s most recognized landmarks. The Eiffel Tower’s structure was completed in 1889. It opened to the public on March 31, 1889. Visitors increased by 27% in 2025.";
  const sourceText = document.getElementById("sourceText");
  const customerSources = document.getElementById("customerSources");
  const contactEmail = document.getElementById("contactEmail");
  const consent = document.getElementById("consent");
  const externalProviderConsent = document.getElementById("externalProviderConsent");
  const fileInput = document.getElementById("fileInput");
  const fileName = document.getElementById("fileName");
  const fileMessage = document.getElementById("fileMessage");
  const inputError = document.getElementById("inputError");
  const preview = document.getElementById("preview");
  const annotatedCopy = document.getElementById("annotatedCopy");
  const claimList = document.getElementById("claimList");
  const claimDetail = document.getElementById("claimDetail");
  const claimCount = document.getElementById("claimCount");
  const panelCount = document.getElementById("panelCount");
  const noClaims = document.getElementById("noClaims");
  const dropZone = document.getElementById("dropZone");
  const localCaseId = document.getElementById("localCaseId");
  let claims = [];

  const classes = {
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

  function typeClass(claim) {
    return "type-" + (classes[claim.type] || "other");
  }

  function renderCopy(text) {
    annotatedCopy.innerHTML = "";
    let cursor = 0;
    claims.forEach(function (claim) {
      annotatedCopy.appendChild(document.createTextNode(text.slice(cursor, claim.start)));
      const span = document.createElement("span");
      span.className = "claim-mark " + typeClass(claim);
      span.appendChild(document.createTextNode(text.slice(claim.start, claim.end)));
      const button = document.createElement("button");
      button.type = "button";
      button.className = "inline-flag";
      button.textContent = claim.id;
      button.setAttribute("aria-label", "Open " + claim.id + ", " + claim.type + " claim");
      button.setAttribute("aria-pressed", "false");
      button.dataset.claimId = claim.id;
      span.appendChild(button);
      annotatedCopy.appendChild(span);
      cursor = claim.end;
    });
    annotatedCopy.appendChild(document.createTextNode(text.slice(cursor)));
    noClaims.hidden = claims.length > 0;
  }

  function renderLedger() {
    claimList.innerHTML = "";
    claims.forEach(function (claim) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "claim-row " + typeClass(claim);
      row.dataset.claimId = claim.id;
      row.setAttribute("aria-pressed", "false");
      row.innerHTML =
        '<span class="row-top"><span class="row-id">' + escapeHtml(claim.id) +
        '</span><span class="type-tag">' + escapeHtml(claim.type) +
        '</span></span><span class="row-claim">' + escapeHtml(claim.text) +
        '</span><span class="row-bottom"><span class="status-text"><i class="status-dot-neutral"></i>' +
        escapeHtml(claim.status) + '</span></span>';
      claimList.appendChild(row);
    });
    claimCount.textContent = String(claims.length);
    panelCount.textContent = String(claims.length);
  }

  function renderDetail(claim) {
    const suggestion = "Before publication, add a reliable source that directly states this detail and have a reviewer check it. If the wording is more specific than the evidence, consider qualifying it or revising it to match the source.";
    claimDetail.innerHTML =
      '<div class="detail-heading"><div><span class="detail-id">' + escapeHtml(claim.id) +
      ' · <span class="' + typeClass(claim) + '"><span class="type-tag">' + escapeHtml(claim.type) +
      '</span></span></span><h3 id="detailTitle">A claim to review</h3></div>' +
      '<span class="neutral-status">Not assessed</span></div>' +
      '<div class="detail-grid">' +
      '<div class="detail-block"><h4>What</h4><p>“' + escapeHtml(claim.text) + '”</p></div>' +
      '<div class="detail-block"><h4>Why</h4><p>This preview identified wording that may be a factual claim. It has not checked a source, so we do not yet know whether the evidence supports, conflicts with, or simply does not address it.</p></div>' +
      '<div class="detail-block"><h4>Suggested next step</h4><p>' + escapeHtml(suggestion) + '</p></div></div>' +
      '<div class="source-note"><span aria-hidden="true">↳</span><span><strong>Evidence checked:</strong> none. This prototype has not searched sources, so this is not a Source Needed finding or a verdict. A real review records the sources searched and whether they support, contest, or do not resolve the wording.</span></div>';
    claimDetail.hidden = false;
    document.querySelectorAll("[data-claim-id]").forEach(function (element) {
      const selected = element.dataset.claimId === claim.id;
      element.setAttribute("aria-pressed", selected ? "true" : "false");
    });
  }

  function selectClaim(id) {
    const claim = claims.find(function (item) { return item.id === id; });
    if (claim) renderDetail(claim);
  }

  document.addEventListener("click", function (event) {
    const target = event.target.closest("[data-claim-id]");
    if (target) selectClaim(target.dataset.claimId);
  });

  function loadFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    fileName.textContent = files.map(function (file) { return file.name; }).join(" · ");
    const textFiles = files.filter(function (file) { return /\.(txt|md|csv)$/i.test(file.name); });
    const unsupported = files.filter(function (file) { return !/\.(txt|md|csv)$/i.test(file.name); });
    if (!textFiles.length) {
      sourceText.value = "";
      fileMessage.textContent = "The page shows your selected files, but this prototype can read only TXT, MD, and CSV. PDF, DOCX, and ZIP need the secure intake service.";
      return;
    }
    Promise.all(textFiles.map(function (file) {
      return new Promise(function (resolve, reject) {
        const reader = new FileReader();
        reader.onload = function () { resolve({ name: file.name, text: String(reader.result || "") }); };
        reader.onerror = reject;
        reader.readAsText(file);
      });
    })).then(function (loaded) {
      sourceText.value = loaded.map(function (item) { return "--- " + item.name + " ---\n" + item.text; }).join("\n\n");
      const extra = unsupported.length ? " Other file types are listed but not opened by this prototype." : "";
      fileMessage.textContent = "Text loaded in this browser. It is sent only to the local test app when you create a case." + extra;
      inputError.hidden = true;
    }).catch(function () {
      fileMessage.textContent = "A text file could not be read. Try pasting the text instead.";
    });
  }

  fileInput.addEventListener("change", function () {
    loadFiles(fileInput.files);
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
    loadFiles(event.dataTransfer.files);
  });

  document.getElementById("previewButton").addEventListener("click", async function () {
    const text = sourceText.value;
    if (!text.trim() || !consent.checked) {
      inputError.hidden = false;
      inputError.textContent = !text.trim()
        ? "Please add some text before continuing."
        : "Please accept the required storage and review consent.";
      if (!text.trim()) sourceText.focus();
      return;
    }
    const button = this;
    button.disabled = true;
    inputError.hidden = true;
    try {
      const response = await fetch("/api/audits", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_text: text,
          submitted_sources: customerSources.value,
          contact_email: contactEmail.value,
          consent: consent.checked,
          external_provider_consent: externalProviderConsent.checked
        })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || result.detail || "Could not submit the material.");
      claims = result.claims.map(function (claim) {
        return Object.assign({}, claim, {
          start: claim.start === undefined ? claim.start_offset : claim.start,
          end: claim.end === undefined ? claim.end_offset : claim.end,
          status: "Suggested · awaiting human confirmation"
        });
      });
      localCaseId.textContent = result.id;
      renderCopy(text);
      renderLedger();
      claimDetail.hidden = true;
      preview.hidden = false;
      preview.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      inputError.textContent = error.name === "TypeError"
        ? "Could not reach the local app. Start it with python -m dpp_audit.local_app."
        : (error.message || "Could not submit the material.");
      inputError.hidden = false;
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById("printPreview").addEventListener("click", function () {
    window.print();
  });
})();
