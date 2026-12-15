(() => {
  const $ = (selector) => document.querySelector(selector);
  const api = (path, method = "GET", body) => request(path, method, body);
  let state = { projects: [], reports: [], selected_project_id: null };
  let selectedProject = null;
  let selectedChat = null;
  let selectedRun = null;
  let requirementsFile = "";
  let requirementsFingerprint = "";
  let requirementsAttachmentId = "";
  let pollHandle = null;
  let submitting = false;
  let inspection = null;
  let reviewId = null;
  let sourceFingerprint = "";
  let chatRequest = 0;
  let elapsedHandle = null;
  let modalResolve = null;
  let modalHasInput = false;
  const stageNames = ["preflight", "inspect", "route_planning", "execute_batch", "finalize", "Report"];

  async function request(path, method = "GET", body) {
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
    const contentType = response.headers.get("content-type") || "";
    const value = contentType.includes("application/json") ? await response.json() : {};
    if (!response.ok) {
      const error = new Error(value.error || `Request failed (${response.status})`);
      error.data = value;
      error.status = response.status;
      throw error;
    }
    return value;
  }

  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const display = (value) => value === null || value === undefined || value === "" ? "—" :
    (typeof value === "object" ? JSON.stringify(value) : String(value));
  const shortDate = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "" : date.toLocaleString();
  };
  const projectById = (id) => state.projects.find((project) => project.project_id === id);

  function confirmDialog(title, message, inputValue) {
    $("#modal-title").textContent = title;
    $("#modal-message").textContent = message;
    $("#modal-preview").classList.add("hidden");
    $("#modal-preview").textContent = "";
    const input = $("#modal-input");
    input.value = inputValue || "";
    modalHasInput = inputValue !== undefined;
    input.classList.toggle("hidden", !modalHasInput);
    $("#modal-confirm").textContent = inputValue === undefined ? "Confirm" : "Save name";
    $("#modal-layer").classList.remove("hidden");
    if (inputValue !== undefined) input.focus();
    return new Promise((resolve) => { modalResolve = resolve; });
  }

  function settleModal(confirmed) {
    $("#modal-layer").classList.add("hidden");
    if (modalResolve) {
      const value = modalHasInput && confirmed
        ? $("#modal-input").value.trim()
        : confirmed;
      modalResolve(value);
    }
    modalResolve = null;
  }

  async function refreshLibrary(preferredProject, preferredChat) {
    state = await api("/api/library");
    selectedProject = projectById(preferredProject) || null;
    if (selectedProject && state.selected_project_id !== selectedProject.project_id) {
      await api(`/api/projects/${selectedProject.project_id}/select`, "POST", {});
      state.selected_project_id = selectedProject.project_id;
    }
    if (!selectedProject) selectedChat = null;
    else if (!selectedChat || selectedChat.project_id !== selectedProject.project_id) {
      selectedChat = selectedProject.chats[0] || null;
    }
    if (preferredChat) selectedChat = selectedProject?.chats.find(c => c.chat_id === preferredChat) || null;
    renderLibrary();
    renderReports();
    renderApplications();
    renderChatHistory();
    renderProjectHeader();
    updateChatControls();
    if (selectedChat) await selectChat(selectedChat.chat_id);
    else { clearConversation(); clearRun(); updateChatControls(); }
  }

  function renderLibrary() {
    const projects = $("#project-list");
    projects.replaceChildren();
    if (!state.projects.length) {
      projects.innerHTML = '<div class="sidebar-empty">No project selected</div>';
    }
    for (const project of state.projects) {
      const row = document.createElement("div");
      row.className = `library-row ${selectedProject?.project_id === project.project_id ? "selected" : ""}`;
      row.innerHTML = `<button class="library-open" data-project="${esc(project.project_id)}"><i class="library-dot ${project.compatibility?.supported ? "ok" : ""}"></i><span>${esc(project.display_name)}</span></button>`;
      projects.append(row);
    }
    projects.querySelectorAll("[data-project]").forEach((button) => button.addEventListener("click", () => selectProject(button.dataset.project)));
    const chats = $("#chat-list");
    chats.replaceChildren();
    const projectChats = selectedProject?.chats || [];
    if (!projectChats.length) chats.innerHTML = '<div class="sidebar-empty">No chats yet</div>';
    for (const chat of projectChats) {
      const row = document.createElement("div");
      row.className = `library-row ${selectedChat?.chat_id === chat.chat_id ? "selected" : ""}`;
      row.innerHTML = `<button class="library-open" data-chat="${esc(chat.chat_id)}"><span class="library-dot"></span><span>${esc(chat.title)}</span></button><button class="row-action" data-rename-chat="${esc(chat.chat_id)}" title="Rename chat">⋯</button>`;
      chats.append(row);
    }
    chats.querySelectorAll("[data-chat]").forEach((button) => button.addEventListener("click", () => selectChat(button.dataset.chat)));
    chats.querySelectorAll("[data-rename-chat]").forEach((button) => button.addEventListener("click", () => renameChat(button.dataset.renameChat)));
  }

  function renderProjectHeader() {
    $("#selected-project-label").textContent = selectedProject?.display_name || "No project selected";
    $("#chat-project-label").textContent = selectedProject?.display_name || "Select a Qt project";
    if (!selectedProject) $("#capabilities").replaceChildren();
    $("#rename-project").disabled = !selectedProject;
    $("#remove-project").disabled = !selectedProject;
    $("#new-chat").disabled = !selectedProject;
    $("#new-chat-secondary").disabled = !selectedProject;
  }

  function renderInspection(facts) {
    inspection = facts;
    const panel = $("#capabilities");
    panel.replaceChildren();
    const element = (tag, text, parent = panel) => {
      const node = document.createElement(tag);
      node.textContent = text;
      parent.append(node);
      return node;
    };
    element("strong", facts.supported ? "PROJECT ANALYSIS / STATIC" : "PROJECT ANALYSIS / BLOCKED");
    element("div", selectedProject.source_path);
    element("div", [facts.classification, "Qt " + facts.qt_version,
      ...(facts.build_systems || []), ...(facts.adapters || [])].join(" / "));
    const tally = element("div", "");
    tally.className = "inspection-tally";
    for (const [label, count] of Object.entries(facts.counts)) {
      element("span", count + " " + (label === "pruned" ? "excluded directories" : label), tally);
    }
    for (const [label, items] of [
      ["Entry points", facts.entry_points], ["Screens", facts.screens], ["Classes", facts.classes], ["Controls", facts.controls],
      ["Signals", facts.signals], ["Slots", facts.slots], ["Control IDs", facts.targets], ["Observed patterns", facts.behavior], ["Dependencies", facts.dependencies],
      ["Possible flows", facts.flow_hints], ["Build risks", facts.build_risks],
      ["Resource hints", facts.resource_hints], ["Candidate actions", facts.actions],
    ]) {
      if (items?.length) element("div", label + " / " + items.join(", "));
    }
    element("p", "Purpose estimate from static patterns / " + facts.purpose + ". No model inference.");
    for (const policy of facts.build_capabilities || []) {
      element("div", policy.build_system + " shadow build / " + policy.shadow_build + " / " + policy.reason + " " + policy.kit);
    }
    if (facts.confidence) element("div", facts.confidence);
    const details = element("details", "");
    element("summary", "File evidence and exclusions", details);
    for (const item of facts.evidence) element("div", item.file + " / " + item.kind + " / " + item.value, details);
    for (const [reason, count] of Object.entries(facts.reasons)) element("div", count + " / " + reason, details);
    element("div", "Source SHA-256 / " + facts.source_fingerprint, details);
    for (const line of [...facts.uncertainty, ...facts.limitations]) element("div", line);
    updateChatControls();
  }

  function renderApplications() {
    const root = $("#application-cards");
    root.replaceChildren();
    if (!state.projects.length) root.innerHTML = '<div class="panel application-card"><div class="application-card-main"><b>No saved projects</b><span>Add a compatible Qt project to start.</span></div></div>';
    for (const project of state.projects) {
      const card = document.createElement("article");
      card.className = "application-card";
      const compatibility = project.compatibility?.supported ? "Runtime check needed" : "Review limits";
      const last = project.runs.at(-1);
      const counts = last?.counts;
      const summary = counts ? `Latest ${last.status}: ${counts.passed} passed · ${counts.failed} failed · ${counts.blocked} blocked · ${counts.unresolved} unresolved` : "No reconciled run counts";
      card.innerHTML = `<div class="application-card-main"><b>${esc(project.display_name)}</b><span>${esc(project.source_path)}</span><span>${project.runs.length} saved runs · ${project.chats.length} chats</span><span>${esc(summary)}</span></div><span class="compatibility ${project.compatibility?.supported ? "ok" : ""}">${compatibility}</span><button class="quiet-button" data-open-project="${esc(project.project_id)}">Open</button><button class="quiet-button danger-text" data-remove-project="${esc(project.project_id)}">Remove</button>`;
      root.append(card);
    }
    root.querySelectorAll("[data-open-project]").forEach((button) => button.addEventListener("click", () => selectProject(button.dataset.openProject)));
    root.querySelectorAll("[data-remove-project]").forEach((button) => button.addEventListener("click", () => removeProject(button.dataset.removeProject)));
  }

  function renderChatHistory() {
    const root = $("#chat-history");
    root.replaceChildren();
    if (!selectedProject) {
      root.innerHTML = '<div class="panel history-card"><div class="history-card-main"><b>Select a project</b><span>Project chats and run history are kept separate.</span></div></div>';
      return;
    }
    for (const chat of selectedProject.chats) {
      const runs = selectedProject.runs.filter((run) => run.chat_id === chat.chat_id);
      const card = document.createElement("article");
      card.className = "panel history-card";
      card.innerHTML = `<div class="history-card-main"><b>${esc(chat.title)}</b><span>${runs.length} run${runs.length === 1 ? "" : "s"} · ${esc(selectedProject.display_name)}</span><div class="run-history-list">${runs.length ? runs.map((run) => { const c = run.counts; const countSummary = c ? `${c.passed} pass · ${c.failed} fail · ${c.blocked} blocked · ${c.unresolved} unresolved` : "Counts unavailable"; return `<div class="run-history-row"><span>${esc(shortDate(run.created_at))}</span><span>${esc(run.prompt)}<br>${esc(countSummary)}</span><span>${esc(run.status)}</span></div>`; }).join("") : '<div class="empty-note">No runs in this chat.</div>'}</div></div><button class="quiet-button" data-open-chat="${esc(chat.chat_id)}">Open</button><button class="quiet-button" data-rename-chat="${esc(chat.chat_id)}">Rename</button><button class="quiet-button danger-text" data-delete-chat="${esc(chat.chat_id)}">Delete chat</button>`;
      root.append(card);
    }
    const detachedRuns = selectedProject.runs.filter((run) => !run.chat_id);
    if (detachedRuns.length) {
      const card = document.createElement("article");
      card.className = "panel history-card";
      card.innerHTML = `<div class="history-card-main"><b>Legacy runs without a conversation</b><span>Imported old run history may not have a chat association.</span><div class="run-history-list">${detachedRuns.map((run) => { const c = run.counts; const summary = c ? `${c.passed} pass · ${c.failed} fail · ${c.blocked} blocked · ${c.unresolved} unresolved` : "Counts unavailable"; return `<div class="run-history-row"><span>${esc(shortDate(run.created_at))}</span><span>${esc(run.prompt)}<br>${esc(summary)}</span><span>${esc(run.status)}</span></div>`; }).join("")}</div></div>`;
      root.append(card);
    }
    root.querySelectorAll("[data-open-chat]").forEach((button) => button.addEventListener("click", () => { showView("chat"); selectChat(button.dataset.openChat); }));
    root.querySelectorAll("[data-rename-chat]").forEach((button) => button.addEventListener("click", () => renameChat(button.dataset.renameChat)));
    root.querySelectorAll("[data-delete-chat]").forEach((button) => button.addEventListener("click", () => deleteChat(button.dataset.deleteChat)));
  }

  function renderReports() {
    const root = $("#report-list");
    root.replaceChildren();
    if (!state.reports.length) root.innerHTML = '<div class="panel report-card"><div class="report-card-main"><b>No retained reports</b><span>A reconciled run report will appear here.</span></div></div>';
    for (const report of state.reports) {
      const card = document.createElement("article");
      card.className = "panel report-card";
      card.innerHTML = `<div class="report-symbol">▤</div><div class="report-card-main"><b>${esc(report.project_name)} · ${esc(report.session_id)}</b><span>${esc(shortDate(report.created_at))} · ${esc(report.source_path)}</span></div><a class="button-primary" href="/api/reports/${esc(report.report_id)}/pdf" download>↓ PDF</a><button class="quiet-button danger-text" data-delete-report="${esc(report.report_id)}">Delete report</button>`;
      root.append(card);
    }
    root.querySelectorAll("[data-delete-report]").forEach((button) => button.addEventListener("click", () => deleteReport(button.dataset.deleteReport)));
    const feature = $("#report-feature-actions");
    feature.replaceChildren();
    const latest = selectedProject && state.reports.filter((report) => report.chat_id === selectedChat?.chat_id && report.session_id === selectedRun).at(-1);
    if (latest) {
      feature.innerHTML = `<div class="report-actions"><a class="button-primary" href="/api/reports/${esc(latest.report_id)}/pdf" download>↓ PDF</a><button class="quiet-button" data-show-reports="1">All reports</button></div>`;
      feature.querySelector("[data-show-reports]").addEventListener("click", () => showView("reports"));
      $("#report-feature-label").textContent = `Retained report for ${latest.session_id}`;
    } else {
      $("#report-feature-label").textContent = "No saved report for this run.";
    }
  }

  async function selectProject(projectId) {
    selectedProject = projectById(projectId);
    if (!selectedProject) return;
    await api(`/api/projects/${projectId}/select`, "POST", {});
    selectedChat = selectedProject.chats[0] || null;
    selectedRun = null;
    renderLibrary(); renderProjectHeader(); renderReports(); renderApplications(); renderChatHistory();
    if (selectedChat) await selectChat(selectedChat.chat_id);
    else { clearConversation(); clearRun(); updateChatControls(); }
    showView("chat");
  }

  async function selectChat(chatId, { reload = true } = {}) {
    clearInterval(pollHandle); pollHandle = null;
    $("#prompt").value = "";
    $("#trust-application").checked = false;
    $("#process-id").value = "";
    $("#process-id").disabled = false;
    $("#runtime-note").textContent = "";
    $("#use-ai").checked = false;
    $("#keep-csv").checked = false;
    clearRun();
    const sequence = ++chatRequest;
    const owner = selectedProject.project_id;
    inspection = null;
    setAttachment("");
    updateChatControls();
    $("#capabilities").textContent = "Analyzing the selected project in place...";
    $("#conversation").replaceChildren();
    showChatError("");
    let chatRuns = [];
    if (reload) {
      const value = await api(`/api/chats/${chatId}`);
      if (sequence !== chatRequest || selectedProject?.project_id !== owner || value.chat.project_id !== owner) return;
      selectedChat = value.chat;
      chatRuns = value.runs || [];
    } else selectedChat = selectedProject?.chats.find((item) => item.chat_id === chatId) || selectedChat;
    if (!selectedChat) return;
    updateChatControls();
    const context = new URLSearchParams({project:owner,chat:chatId});
    history.replaceState(null,"","/?" + context + location.hash);
    $("#chat-title").textContent = selectedChat.title;
    $("#chat-project-label").textContent = selectedProject?.display_name || "Project unavailable";
    renderLibrary();
    const messages = selectedChat.messages || [];
    const root = $("#conversation");
    root.replaceChildren();
    if (!messages.length) root.innerHTML = '<div class="empty-chat"><img src="/static/dna-logo.svg" alt=""><b>What should DNA test?</b><span>Type one requirement per line or attach a document. For an exact check, use click actionID =&gt; outputID = expected text.</span></div>';
    for (const message of messages) {
      const article = document.createElement("div");
      article.className = `message ${message.role === "user" ? "user" : "assistant"}`;
      article.textContent = message.content;
      const detail = message.attachment_detail;
      if (detail) {
        const link = document.createElement("a");
        link.className = "message-attachment";
        link.textContent = `▦ ${detail.original_name}`;
        link.href = detail.kind === "report_pdf"
          ? `/api/reports/${encodeURIComponent(detail.attachment_id)}/pdf`
          : `/api/chats/${encodeURIComponent(chatId)}/attachments/${encodeURIComponent(detail.attachment_id)}`;
        link.download = detail.original_name;
        article.append(link);
        if (detail.kind === "requirements_csv") {
          const use = document.createElement("button");
          use.type = "button";
          use.className = "quiet-button";
          use.textContent = "Review saved file";
          use.addEventListener("click", safeAction(async () => {
            if (chatId !== selectedChat?.chat_id) return;
            setAttachment(detail.stored_path, detail.attachment_id);
            await reviewCurrentAttachment(detail.original_name);
          }));
          article.append(use);
        }
      } else if (message.attachment) {
        const label = document.createElement("div");
        label.className = "message-attachment legacy-attachment";
        label.textContent = `▦ ${String(message.attachment).split(/[\\/]/).at(-1)}`;
        article.append(label);
      }
      root.append(article);
    }
    for (const run of chatRuns) root.append(renderChatRun(run));
    root.scrollTop = root.scrollHeight;
    try {
      const facts = await api("/api/projects/" + owner + "/analysis", "POST", {});
      if (sequence !== chatRequest || owner !== selectedProject?.project_id) return;
      renderInspection(facts);
    } catch (error) {
      if (sequence !== chatRequest || owner !== selectedProject?.project_id) return;
      $("#capabilities").textContent = "Analysis unavailable. " + error.message;
    }
    setAttachment("");
    if (chatRuns.length) await selectRun(chatRuns.at(-1).session_id);
    else clearRun();
  }

  function renderChatRun(run) {
    const card = document.createElement("article");
    card.className = `chat-run-card ${String(run.status || "UNKNOWN_OUTCOME").toLowerCase()}`;
    const heading = document.createElement("div");
    heading.className = "chat-run-heading";
    const title = document.createElement("b");
    title.textContent = `Test run · ${String(run.status || "UNKNOWN_OUTCOME")}`;
    const time = document.createElement("time");
    time.textContent = shortDate(run.created_at);
    heading.append(title, time);
    card.append(heading);
    const latestEvent = run.status === "RUNNING" && (run.events || []).at(-1);
    const progress = document.createElement("p");
    progress.textContent = latestEvent ? `In progress · ${latestEvent.stage}` : run.prompt || "Saved run";
    card.append(progress);
    const integrity = run.integrity || {};
    const details = document.createElement("p");
    details.textContent = [
      ...(run.diagnostics || []),
      run.elapsed_seconds != null ? run.elapsed_seconds + "s" : "",
      integrity.source_before ? (integrity.source_before === integrity.source_after ? "Source unchanged" : "Source check failed") : "",
      integrity.oracle_before ? (integrity.oracle_before === integrity.oracle_after ? "Oracle unchanged" : "Oracle check failed") : "",
    ].filter(Boolean).join(" | ");
    if (details.textContent) card.append(details);
    const rows = run.requirement_results || [];
    if (rows.length) {
      const outcomes = document.createElement("div");
      outcomes.className = "chat-run-results";
      for (const row of rows) {
        const line = document.createElement("div");
        line.textContent = `${row.requirement_id || "Requirement"} · ${row.status || "UNRESOLVED"} · expected ${display(row.expected)} · observed ${display(row.actual ?? row.actual_observations)}${row.resolution ? ` · Initial: ${JSON.stringify(row.initial)}; Change: ${JSON.stringify(row.state_change)}; Stability: ${row.stability || "unavailable"}; Assertions: ${JSON.stringify(row.assertion_results)}; State preparation: ${JSON.stringify(row.state_management)}; Cleanup: ${JSON.stringify(row.cleanup)}; Runtime resolution: ${JSON.stringify(row.resolution)}` : ""}`;
        line.textContent += [row.evidence_reference, ...(row.diagnostics || [])].filter(Boolean).map(value => " | " + value).join("");
        outcomes.append(line);
      }
      card.append(outcomes);
    }
    if (run.report_id) {
      const link = document.createElement("a");
      link.className = "message-attachment";
      link.href = `/api/reports/${encodeURIComponent(run.report_id)}/pdf`;
      link.download = "DNA-testing-report.pdf";
      link.textContent = "▤ Download saved PDF report";
      card.append(link);
    }
    return card;
  }

  function updateChatControls() {
    const enabled = Boolean(selectedProject && selectedChat && inspection);
    $("#chat").classList.toggle("no-project", !selectedProject || !selectedChat);
    $("#process-id").disabled = !enabled;
    $("#find-process").disabled = !enabled;
    $("#use-ai").disabled = !enabled;
    $("#keep-csv").disabled = !enabled;
    $("#prompt").disabled = !enabled;
    $("#review-chat").disabled = !enabled;
    $("#attach-requirements").disabled = !enabled;
    $("#oracle-confirm").disabled = !enabled;
    $("#trust-application").disabled = !enabled;
    updateSendButton();
  }

  function updateSendButton() {
    const canRun = !submitting && inspection?.supported && sourceFingerprint && selectedProject && selectedChat && reviewId && requirementsFingerprint && ($("#process-id").valueAsNumber > 0 && $("#process-id").validity.valid) && $("#prompt").value.trim() && $("#oracle-confirm").checked && $("#trust-application").checked && !pollHandle;
    $("#send-run").disabled = !canRun;
  }

  function setAttachment(path, attachmentId = "", fingerprint = "") {
    reviewId = null;
    sourceFingerprint = fingerprint ? inspection?.source_fingerprint : "";
    $("#trust-application").checked = false;
    requirementsFile = path || "";
    requirementsAttachmentId = path ? attachmentId : "";
    requirementsFingerprint = fingerprint;
    $("#chat-attachment").classList.toggle("hidden", !path && !fingerprint);
    $("#attachment-name").textContent = path ? path.split(/[\\/]/).at(-1) : fingerprint ? "Reviewed chat" : "";
    $("#review-attachment").classList.toggle("hidden", !path);
    $("#oracle-confirm").checked = false;
    updateSendButton();
  }

  function clearConversation() {
    selectedChat = null;
    history.replaceState(null,"","/" + location.hash);
    chatRequest++;
    inspection = null;
    $("#capabilities").replaceChildren();
    $("#chat-title").textContent = "Start a test run";
    $("#chat-project-label").textContent = selectedProject?.display_name || "Select a Qt project";
    const title = selectedProject ? "Start a new chat" : "What should DNA test?";
    const explanation = selectedProject ? "Create a chat to inspect this project." : "Choose a local Qt project or open one from Qt Creator. DNA will inspect it before you attach requirements.";
    $("#conversation").innerHTML = '<div class="empty-chat"><img src="/static/dna-logo.svg" alt=""><b>' + title + '</b><span>' + explanation + '</span></div>';
    const action = document.createElement("button");
    action.className = "button-primary";
    action.type = "button";
    action.textContent = selectedProject ? "New chat" : "Add project";
    action.addEventListener("click", safeAction(selectedProject ? createChat : addProject));
    $("#conversation .empty-chat").append(action);
    setAttachment("");
  }

  async function previewCsv(path) {
    const owner = selectedChat.chat_id;
    const status = $("#stage-label");
    const previous = status.textContent;
    const message = $("#use-ai").checked ? "Analyzing every requirement locally and requesting missing steps..." : "Analyzing requirements with local Qwen...";
    status.textContent = message;
    try {
      return await api("/api/requirements/preview", "POST", {
        path, project_id: selectedProject.project_id,
        process_id: $("#process-id").value ? Number($("#process-id").value) : null,
        use_ai: $("#use-ai").checked, prompt: $("#prompt").value.trim(),
      });
    } finally {
      if (selectedChat?.chat_id === owner && status.textContent === message) status.textContent = previous;
    }
  }

  async function attachRequirements() {
    if (!selectedProject || !selectedChat) return;
    const owner = selectedChat.chat_id;
    const retain = $("#keep-csv").checked;
    $("#keep-csv").checked = false;
    const result = await api("/api/pick", "POST", { kind: "requirements" });
    if (!result.path) return;
    setAttachment("");
    const preview = await previewCsv(result.path);
    if (selectedChat?.chat_id !== owner) return;
    renderInspection(preview.analysis);
    const approved = await reviewRequirements(preview, result.path);
    if (!approved || owner !== selectedChat?.chat_id) return;
    if (!retain) {
      setAttachment(result.path, "", preview.fingerprint);
      reviewId = preview.review_id || null;
      $("#oracle-confirm").checked = true;
      updateSendButton();
      return;
    }
    const saved = await api(`/api/chats/${selectedChat.chat_id}/attachments`, "POST", {
      path: result.path,
      fingerprint: preview.fingerprint,
      retain,
    });
    if (owner !== selectedChat?.chat_id) return;
    const prompt = $("#prompt").value;
    await selectChat(owner);
    if (owner !== selectedChat?.chat_id || inspection?.source_fingerprint !== preview.analysis.source_fingerprint) {
      showChatError("Project changed. Review the saved document again.");
      return;
    }
    $("#prompt").value = prompt;
    setAttachment(saved.stored_path, saved.attachment.attachment_id, saved.fingerprint);
    reviewId = preview.review_id || null;
    $("#oracle-confirm").checked = true;
    updateSendButton();
  }

  async function reviewTyped() {
    const owner = selectedChat?.chat_id;
    const text = $("#prompt").value.trim();
    if (!owner || !text) return showChatError("Enter one requirement per line first.");
    setAttachment("");
    const preview = await previewCsv(null);
    if (owner !== selectedChat?.chat_id || text !== $("#prompt").value.trim()) return;
    renderInspection(preview.analysis);
    if (await reviewRequirements(preview, "Chat") && owner === selectedChat?.chat_id && text === $("#prompt").value.trim()) {
      setAttachment("", "", preview.fingerprint);
      reviewId = preview.review_id;
      $("#oracle-confirm").checked = true;
      updateSendButton();
    }
  }

  async function reviewCurrentAttachment(name) {
    if (!requirementsFile) return;
    const owner = selectedChat?.chat_id;
    const current = requirementsFile;
    const preview = await previewCsv(current);
    if (owner !== selectedChat?.chat_id || current !== requirementsFile) return;
    if (await reviewRequirements(preview, typeof name === "string" ? name : current) && owner === selectedChat?.chat_id && current === requirementsFile) {
      renderInspection(preview.analysis);
      sourceFingerprint = preview.analysis.source_fingerprint;
      $("#trust-application").checked = false;
      requirementsFingerprint = preview.fingerprint;
      reviewId = preview.review_id || null;
      $("#oracle-confirm").checked = true;
      updateSendButton();
    }
  }

  const stateScopes = new Map();
  async function reviewRequirements(preview, path) {
    stateScopes.set(preview.review_id, preview.requirements.filter(r => r.state_policy).map(r => ({requirement: r.requirement_id, policy: r.state_policy, planning: r.state_planning})));
    if (stateScopes.size > 16) stateScopes.delete(stateScopes.keys().next().value);
    const rows = preview.requirements.map((item) => {
      const expected = item.assertions?.map((assertion) => assertion.expected).filter((value) => value != null);
      const q = item.qwen;
      const d = item.interpretation;
      const planning = item.proposal_diagnostics || {};
      const catalog = item.planning_context?.selected_context || [];
      const analysis = q ? `Qwen ${q.analysis_status} | ${q.model_calls ? "batch " + q.batch : "no request"} | ${q.finding?.intent || "no intent"} ${q.diagnostics.join(" ")}` : "Analysis unavailable";
      const interpretation = d ? [
        `Oracle ${d.oracle_validation} | ${d.provenance} | ${item.needs_clarification ? "clarification required" : "no expectation clarification required"}`,
        `Result clause: ${d.source_evidence || "unresolved"}`,
        `Interpreted check: ${d.property || "?"} ${d.operator || "?"} ${JSON.stringify(d.expected)}`,
        `Action hints: ${JSON.stringify(d.actions)}`,
        d.condition && `Condition: ${d.condition}`,
        q?.finding?.actions?.length && `Qwen hints (advisory): ${JSON.stringify(q.finding.actions)}`,
        q?.finding?.ambiguity && `Qwen note (advisory): ${q.finding.ambiguity}`,
        `Missing-step planning: ${item.can_apply_missing_steps ? "compatible" : "unavailable or unnecessary"}`,
        d.reason,
        ...d.diagnostics,
      ].filter(Boolean).join("\n  ") : "";
      return `${item.requirement_id} [${item.status} / ${item.adapter_status}]\n  Planning: ${planning.planning_status || "Not proposed"}; ${planning.runtime_readiness || "Requires live UI"}\n  Controls: ${catalog.map(c => `${c.ref}: ${c.label}`).join(", ")}\n  State policy: ${JSON.stringify(item.state_policy || null)}\n  State planning: ${JSON.stringify(item.state_planning || null)}\n  Reference plan: ${JSON.stringify(planning.parsed_response || null)}\n  ${analysis}\n  ${interpretation}\n  Action (${item.origin}): ${JSON.stringify(item.instructions)}\n  Assertion: ${JSON.stringify(item.assertions)}\n  Description: ${item.description || "(empty)"}\n  Expected: ${item.expected ?? (expected?.length ? expected.join(", ") : d?.oracle_validation === "UNSUPPORTED" ? "See interpreted check above" : "UNSPECIFIED — remains unresolved")}${item.diagnostics?.length ? `\n  Notes: ${item.diagnostics.join("; ")}` : ""}`;
    });
    const extra = preview.count > preview.requirements.length ? `\n… ${preview.count - preview.requirements.length} additional requirements not shown` : "";
    const issueText = preview.diagnostics.length ? `\ndocument diagnostics: ${preview.diagnostics.join("; ")}` : "";
    return reviewOracle(
      `Review ${preview.count} parsed requirement(s) from ${path} (${preview.format}). Confirm only explicit expectations. Analyzed ${preview.analyzed ?? 0} of ${preview.count}. Local model requests: ${preview.model_calls || 0} (${preview.inference_ms || 0} ms).`,
      `${rows.join("\n\n")}${extra}${issueText}\n\n${(preview.warnings || []).join("\n")}\nExtracted input\n${preview.extracted || ""}`,
    );
  }

  function reviewOracle(message, preview) {
    $("#modal-title").textContent = "Review requirements oracle";
    $("#modal-message").textContent = message;
    $("#modal-input").classList.add("hidden");
    modalHasInput = false;
    $("#modal-preview").textContent = preview || "The document contains no requirement rows.";
    $("#modal-preview").classList.remove("hidden");
    $("#modal-confirm").textContent = "Confirm reviewed oracle";
    $("#modal-layer").classList.remove("hidden");
    return new Promise((resolve) => { modalResolve = resolve; });
  }

  async function addProject() {
    const picked = await api("/api/pick", "POST", { kind: "application" });
    if (!picked.path) return;
    try {
      const result = await api("/api/connect", "POST", { application: picked.path });
      await refreshLibrary(result.project?.project_id);
      showView("chat");
      if (!result.connected) showChatError((result.limitations || []).join("; ") || "This project is outside the supported DNA adapter limits.");
    } catch (error) {
      if (error.data?.project) await refreshLibrary(error.data.project.project_id);
      const limitations = error.data?.limitations || [];
      showChatError(limitations.length ? limitations.join("; ") : error.message);
    }
  }

  async function createChat() {
    if (!selectedProject) return;
    const result = await api("/api/chats", "POST", { project_id: selectedProject.project_id, title: "New chat" });
    await refreshLibrary(selectedProject.project_id);
    selectedChat = result.chat;
    await selectChat(selectedChat.chat_id);
  }

  async function renameProject() {
    if (!selectedProject) return;
    const name = await confirmDialog("Rename project", "Change the project’s display name in DNA.", selectedProject.display_name);
    if (!name || typeof name !== "string") return;
    await api(`/api/projects/${selectedProject.project_id}`, "PATCH", { name });
    await refreshLibrary(selectedProject.project_id);
  }

  async function renameChat(chatId) {
    const chat = selectedProject?.chats.find((item) => item.chat_id === chatId);
    if (!chat) return;
    const name = await confirmDialog("Rename chat", "Rename this project chat.", chat.title);
    if (!name || typeof name !== "string") return;
    await api(`/api/chats/${chatId}`, "PATCH", { name });
    await refreshLibrary(selectedProject.project_id);
  }

  async function removeProject(projectId) {
    const project = projectById(projectId);
    if (!project) return;
    const ok = await confirmDialog("Remove project?", `${project.display_name} will leave the active project list. Its retained PDFs will remain.`);
    if (!ok) return;
    await api(`/api/projects/${projectId}`, "DELETE", { confirm: true });
    selectedProject = null; selectedChat = null; selectedRun = null;
    await refreshLibrary();
  }

  async function deleteChat(chatId) {
    const chat = selectedProject?.chats.find((item) => item.chat_id === chatId);
    if (!chat) return;
    const ok = await confirmDialog("Delete chat and saved data?", `Delete “${chat.title}”, its messages, linked run records and artifacts, saved PDF reports, and DNA-owned document copies? Original project and document files stay untouched.`);
    if (!ok) return;
    await api(`/api/chats/${chatId}`, "DELETE", { confirm: true });
    selectedChat = null;
    await refreshLibrary(selectedProject.project_id);
  }

  async function deleteReport(reportId) {
    const report = state.reports.find((item) => item.report_id === reportId);
    if (!report) return;
    const ok = await confirmDialog("Delete retained PDF?", `Permanently delete the report for ${report.project_name} · ${report.session_id}? This action does not delete its source project.`);
    if (!ok) return;
    await api(`/api/reports/${reportId}/delete`, "POST", { confirm: true });
    await refreshLibrary(selectedProject?.project_id);
  }

  async function startRun() {
    showChatError("");
    if (submitting || $("#send-run").disabled || !selectedProject || !selectedChat || !reviewId) return;
    const runChat = selectedChat.chat_id;
    const prompt = $("#prompt").value.trim();
    const scope = prompt.startsWith("/") ? prompt : "All reviewed requirements";
    const message = [selectedProject.source_path, "PID " + $("#process-id").value, scope,
      "Run only the reviewed actions. Expectations come from the reviewed requirements. Use /only to narrow the scope."].join("\n");
    if (!await confirmDialog("Confirm test scope", message) || runChat !== selectedChat?.chat_id || $("#send-run").disabled) return;
    const stateScope = stateScopes.get(reviewId) || [];
    const needsStateApproval = stateScope.some(r => r.policy.strategies?.length || r.policy.cleanup?.length);
    const stateConfirmed = needsStateApproval && await confirmDialog("Authorize setup and cleanup", JSON.stringify(stateScope, null, 2));
    if (needsStateApproval && !stateConfirmed) return;
    submitting = true;
    updateSendButton();
    try {
      const started = await api("/api/runs", "POST", {
        application: selectedProject.source_path,
        requirements: requirementsFile || null,
        prompt,
        trusted_application: $("#trust-application").checked,
        review_id: reviewId,
        requirements_fingerprint: requirementsFingerprint,
        source_fingerprint:sourceFingerprint,
        attachment_id: requirementsAttachmentId || null,
        process_id: $("#process-id").valueAsNumber,
        oracle_confirmed: $("#oracle-confirm").checked,
        state_confirmed: stateConfirmed,
        project_id: selectedProject.project_id,
        chat_id: selectedChat.chat_id,
      });
      if (runChat !== selectedChat?.chat_id) return;
      $("#prompt").value = "";
      $("#oracle-confirm").checked = false;
      $("#trust-application").checked = false;
      setAttachment("");
      selectedRun = started.session_id;
      $("#system-state").textContent = "RUNNING";
      await refreshLibrary(selectedProject.project_id);
      await selectRun(started.session_id, { scroll: true });
    } catch (error) {
      $("#trust-application").checked = false;
      if (!error.status) setAttachment("");
      showChatError(error.status ? error.message : "Outcome unknown. Check history before taking further action.");
    } finally {
      submitting = false;
      updateSendButton();
    }
  }

  async function selectRun(sessionId, { scroll = false } = {}) {
    if (!sessionId) return;
    selectedRun = sessionId;
    clearInterval(pollHandle); pollHandle = null;
    const status = await api(`/api/runs/${sessionId}`);
    if (selectedRun !== sessionId) return;
    await renderRun(status);
    if (["RUNNING", "PENDING", "NOT_RUN"].includes(status.status)) {
      pollHandle = setInterval(async () => {
        try {
          const next = await api(`/api/runs/${sessionId}`);
          if (selectedRun !== sessionId) return;
          await renderRun(next);
          if (!["RUNNING", "PENDING", "NOT_RUN"].includes(next.status)) {
            clearInterval(pollHandle); pollHandle = null;
            await refreshLibrary(selectedProject?.project_id);
            const newest = await api(`/api/runs/${sessionId}`);
            await renderRun(newest);
          }
        } catch (error) { showChatError(error.message); }
      }, 900);
    }
    updateSendButton();
    if (scroll) $("#conversation").scrollTop = $("#conversation").scrollHeight;
  }

  async function renderRun(status) {
    if (status.session_id !== selectedRun) return;
    const running = $("#conversation .chat-run-card.running:last-child p");
    if (running && status.events?.length) running.textContent = status.events.at(-1).message;
    const results = status.requirement_results || status.functional_report?.requirement_results || [];
    const accounting = status.roadmap?.requirement_accounting || {};
    const counts = { PASS: 0, FAIL: 0, BLOCKED: 0, UNRESOLVED: 0 };
    for (const row of results) {
      const verdict = String(row.status || "UNRESOLVED").toUpperCase();
      if (verdict === "PASS") counts.PASS++;
      else if (verdict === "FAIL") counts.FAIL++;
      else if (verdict === "BLOCKED") counts.BLOCKED++;
      else counts.UNRESOLVED++;
    }
    const declared = Object.keys(accounting).length;
    const total = Math.max(declared, results.length);
    counts.UNRESOLVED += Math.max(0, total - Object.values(counts).reduce((sum, count) => sum + count, 0));
    const hasResults = results.length > 0 || declared > 0;
    $("#count-total").textContent = hasResults ? total : "—";
    $("#count-passed").textContent = hasResults ? counts.PASS : "—";
    $("#count-failed").textContent = hasResults ? counts.FAIL : "—";
    $("#count-other").textContent = hasResults ? counts.BLOCKED + counts.UNRESOLVED : "—";
    $("#donut-total").textContent = hasResults ? total : "—";
    $("#legend-passed").textContent = hasResults ? counts.PASS : "—";
    $("#legend-failed").textContent = hasResults ? counts.FAIL : "—";
    $("#legend-blocked").textContent = hasResults ? counts.BLOCKED : "—";
    $("#legend-unresolved").textContent = hasResults ? counts.UNRESOLVED : "—";
    const chart = $("#summary-chart");
    if (total > 0) {
      chart.classList.remove("empty-donut");
      const p1 = 100 * counts.PASS / total;
      const p2 = p1 + 100 * counts.FAIL / total;
      const p3 = p2 + 100 * counts.BLOCKED / total;
      chart.style.background = `conic-gradient(var(--green) 0% ${p1}%,var(--red) ${p1}% ${p2}%,var(--amber) ${p2}% ${p3}%,#777 ${p3}% 100%)`;
    } else { chart.classList.add("empty-donut"); chart.style.removeProperty("background"); }
    $("#run-summary").textContent = status.created_at ? `${status.status} · ${status.session_id}` : "No completed run for this project yet.";
    $("#run-status").textContent = status.status || "UNKNOWN";
    $("#run-status").className = `status-badge ${statusClass(status.status)}`;
    $("#system-state").textContent = ["RUNNING", "PENDING"].includes(status.status) ? "RUNNING" : "READY";
    $("#result-count").textContent = hasResults ? `${total} requirement(s)` : "No run data";
    $("#unknown-warning").classList.toggle("hidden", status.status !== "UNKNOWN_OUTCOME");
    const inference = status.functional_report?.local_inference || {};
    $("#model-calls").textContent = inference.model_calls ?? inference.calls ?? "—";
    const inferenceMs = inference.total_inference_ms ?? inference.inference_ms;
    $("#model-time").textContent = inferenceMs === undefined ? "—" : `${(Number(inferenceMs) / 1000).toFixed(2)}s`;
    $("#timing-detail").textContent = status.diagnostics?.join(" · ") || "Run timings and diagnostics are provided by the service.";
    const created = new Date(status.started_at || status.created_at).getTime();
    const isActive = ["RUNNING", "PENDING", "NOT_RUN"].includes(status.status);
    const updateElapsed = () => {
      if (!Number.isFinite(created)) { $("#elapsed").textContent = "—"; return; }
      const ended = isActive ? Date.now() : new Date(status.created_at).getTime();
      const seconds = Math.max(0, Math.floor(((Number.isFinite(ended) ? ended : Date.now()) - created) / 1000));
      $("#elapsed").textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
    };
    clearInterval(elapsedHandle); updateElapsed();
    if (isActive) elapsedHandle = setInterval(updateElapsed, 1000);
    renderRequirements(results);
    await loadEvents(status.session_id);
    renderPipeline(status.events || []);
    renderReportFeature();
  }

  function statusClass(status) {
    if (["RUNNING", "PENDING"].includes(status)) return "running";
    if (["PASS", "COMPLETED", "PARTIAL"].includes(status)) return "completed";
    if (["FAIL", "FAILED", "ERROR", "UNKNOWN_OUTCOME", "INVALID", "CANCELLED"].includes(status)) return "failed";
    return "neutral";
  }

  function renderRequirements(rows) {
    const root = $("#requirement-list");
    root.replaceChildren();
    if (!rows.length) { root.innerHTML = '<div class="empty-note">Expected and observed values appear after a run.</div>'; return; }
    for (const row of rows) {
      const verdict = String(row.status || "UNRESOLVED").toUpperCase();
      const item = document.createElement("div");
      item.className = "requirement-row";
      const evidence = esc(row.evidence_reference || "Unavailable");
      item.innerHTML = `<div class="req-name">${esc(row.requirement_id || "Requirement")}</div><div class="req-values"><div><b>Expected</b> ${esc(display(row.expected))}</div><div><b>Observed</b> ${esc(display(row.actual_observations || row.actual))}</div><div><b>Evidence</b> ${evidence}</div>${(row.diagnostics || []).map((note) => `<div><b>Diagnostic</b> ${esc(note)}</div>`).join("")}</div><div class="verdict ${verdict.toLowerCase()}">${esc(verdict)}</div>`;
      root.append(item);
    }
  }

  async function loadEvents(sessionId) {
    try {
      const response = await api(`/api/runs/${sessionId}/events`);
      const events = response.events || [];
      const html = events.length ? events.map((event) => {
        const text = `${String(event.stage || "info").toUpperCase()} ${event.message || event.event_type || event.status || ""}`;
        const lower = text.toLowerCase();
        const cls = lower.includes("fail") ? "fail" : (lower.includes("pass") || lower.includes("complete") ? "pass" : (lower.includes("block") || lower.includes("warn") ? "warn" : "info"));
        return `<div class="event-row ${cls}"><span class="tag">[${esc(event.status || "INFO")}]</span> ${esc(text)}</div>`;
      }).join("") : '<div class="empty-note">No run events were recorded.</div>';
      $("#event-list").innerHTML = html;
      $("#event-list-copy").innerHTML = html;
      const latest = events.at(-1);
      $("#stage-label").textContent = latest?.stage || "Run complete";
    } catch { $("#event-list").innerHTML = '<div class="empty-note">Run progress is not available.</div>'; }
  }

  function renderPipeline(events) {
    const stages = new Set((events || []).filter(event => event.status === "completed").map((event) => String(event.stage || "").toLowerCase()));
    const lastStage = events?.at(-1)?.status === "started" ? events.at(-1).stage.toLowerCase() : null;
    const contents = stageNames.map((name) => {
      const key = name.toLowerCase();
      const present = Array.from(stages).some((stage) => stage.includes(key.slice(0, 4)));
      const cls = present ? "done" : (lastStage && lastStage.includes(key.slice(0, 4)) ? "active" : "");
      return `${name !== stageNames[0] ? '<span class="pipeline-arrow">›</span>' : ""}<span class="pipeline-stage ${cls}"><i>${present ? "✓" : "·"}</i>${name}</span>`;
    }).join("");
    const html = stages.size || lastStage ? contents : '<span class="empty-note">Pipeline stages will appear from backend run events.</span>';
    $("#pipeline-stages").innerHTML = html;
    $("#pipeline-stages-copy").innerHTML = html;
  }

  function renderReportFeature() { renderReports(); }

  function formatBytes(value) {
    if (!Number.isFinite(Number(value)) || Number(value) <= 0) return "size estimate unavailable";
    return `about ${(Number(value) / 1_000_000_000).toFixed(1)} GB`;
  }

  function renderModelStatus(status) {
    const setup = status.setup_state || "idle";
    const state = ["setup_in_progress", "verifying"].includes(setup)
      ? "setup_in_progress"
      : status.state || (setup === "setup_failed" ? "setup_failed" : "checking");
    const message = setup === "setup_in_progress" || setup === "verifying"
      ? status.progress || status.message
      : setup === "setup_failed" ? status.message || status.error : status.message;
    $("#model-status").dataset.state = state;
    const titles = {
      checking: "Checking local Ollama…",
      setup_in_progress: "Local setup in progress",
      inference_failed: "Local inference failed",
      unverified: "Local inference unverified",
      ollama_not_found: "Ollama executable unavailable",
      sdk_unavailable: "Ollama SDK unavailable",
      ready: "Local inference verified",
      ollama_unavailable: "Ollama unavailable",
      model_missing: "Configured model not downloaded",
      setup_failed: "Model setup needs attention",
    };
    $("#model-status-title").textContent = setup === "setup_failed"
      ? `${titles[state] || "Local model status"} · setup failed`
      : titles[state] || "Local model status";
    const detail = state === "model_missing"
      ? `${message || ""} Download size estimate: ${formatBytes(status.estimated_download_bytes)}.`
      : state === "ollama_unavailable"
        ? `${message || ""} Structured requirements can still use deterministic planning; AI-dependent requirements remain unresolved.`
        : message || "Checking DNA’s configured local model.";
    $("#model-status-message").textContent = detail;
    $("#model-label").textContent = `${status.configured_model || "Configured model"} · Local`;
    $("#install-ollama").classList.toggle("hidden", !["ollama_unavailable", "ollama_not_found"].includes(state) || !status.installer_available || setup === "setup_in_progress" || setup === "verifying");
    $("#manual-ollama").classList.toggle("hidden", !["ollama_unavailable", "ollama_not_found"].includes(state) || status.installer_available || setup === "setup_in_progress" || setup === "verifying");
    $("#download-qwen").classList.toggle("hidden", state !== "model_missing" || setup === "setup_in_progress" || setup === "verifying");
    $("#verify-model").classList.toggle("hidden", !["unverified","inference_failed"].includes(state));
    $("#model-retry").disabled = setup === "setup_in_progress" || setup === "verifying";
  }

  async function refreshModelStatus() {
    const value = await api("/api/model/status?refresh=1");
    renderModelStatus(value);
    return value;
  }

  async function setupModel(action) {
    const status = await api("/api/model/status");
    const model = status.configured_model || "configured local model";
    const size = formatBytes(status.estimated_download_bytes);
    const description = action === "verify_model" ? `Run one structured local check with ${model}?` : action === "install_ollama"
      ? `DNA will install Ollama from the exact WinGet package Ollama.Ollama. This downloads and installs local software. Continue?`
      : `DNA will download only ${model} (${size}) from the configured Ollama service. No alternate or cloud model will be used. Continue?`;
    if (!await confirmDialog(action === "install_ollama" ? "Set up Ollama?" : action === "verify_model" ? "Verify local inference?" : "Download configured model?", description)) return;
    renderModelStatus({ ...status, setup_state: "setup_in_progress", progress: "Starting confirmed setup…" });
    await api("/api/model/setup", "POST", { action, confirmed: true });
    const poll = setInterval(async () => {
      try {
        const current = await api("/api/model/status");
        renderModelStatus(current);
        if (!["setup_in_progress", "verifying"].includes(current.setup_state)) clearInterval(poll);
      } catch (error) {
        clearInterval(poll);
        showChatError(error.message);
      }
    }, 750);
  }

  function clearRun() {
    selectedRun = null; clearInterval(pollHandle); pollHandle = null; clearInterval(elapsedHandle);
    for (const id of ["count-total", "count-passed", "count-failed", "count-other", "donut-total", "legend-passed", "legend-failed", "legend-blocked", "legend-unresolved", "elapsed", "model-calls", "model-time"]) $("#" + id).textContent = "—";
    $("#summary-chart").classList.add("empty-donut");
    $("#summary-chart").style.removeProperty("background");
    $("#system-state").textContent = selectedProject ? "READY" : "NO PROJECT";
    $("#stage-label").textContent = "Awaiting run";
    $("#run-status").textContent = "NO RUN"; $("#run-status").className = "status-badge neutral";
    $("#result-count").textContent = "No run data";
    $("#run-summary").textContent = "No completed run for this project yet.";
    $("#requirement-list").innerHTML = '<div class="empty-note">Expected and observed values appear after a run.</div>';
    $("#event-list").innerHTML = '<div class="empty-note">Real backend progress and diagnostics will appear here.</div>';
    $("#event-list-copy").innerHTML = '<div class="empty-note">No run selected.</div>';
    $("#unknown-warning").classList.add("hidden");
    updateSendButton();
    renderPipeline([]); renderReportFeature();
  }

  function showChatError(message) { $("#chat-error").textContent = message || ""; }

  function safeAction(action) {
    return (...args) => Promise.resolve(action(...args)).catch((error) => showChatError(error.message));
  }

  const chatPanel = $("#chat");
  const overviewSlot = document.createComment("chat placement");
  chatPanel.before(overviewSlot);
  async function showView(view) {
    if (view === "chat") $("#view-chat").prepend(chatPanel);
    if (view === "overview") overviewSlot.after(chatPanel);
    document.querySelectorAll(".page").forEach((page) => page.classList.add("hidden"));
    const target = $("#view-" + view);
    if (target) target.classList.remove("hidden");
    document.querySelectorAll(".nav-item").forEach((link) => link.classList.toggle("active", link.dataset.view === view));
    $("#view-title").textContent = view.toUpperCase();
    location.hash = view;
  }

  function wire() {
    $("#modal-cancel").addEventListener("click", () => settleModal(false));
    $("#modal-confirm").addEventListener("click", () => settleModal(true));
    $("#modal-layer").addEventListener("click", (event) => { if (event.target === $("#modal-layer")) settleModal(false); });
    $("#add-project").addEventListener("click", safeAction(addProject));
    $("#add-project-secondary").addEventListener("click", safeAction(addProject));
    $("#new-chat").addEventListener("click", safeAction(createChat));
    $("#new-chat-secondary").addEventListener("click", safeAction(createChat));
    $("#rename-project").addEventListener("click", safeAction(renameProject));
    $("#remove-project").addEventListener("click", safeAction(() => selectedProject && removeProject(selectedProject.project_id)));
    $("#attach-requirements").addEventListener("click", safeAction(attachRequirements));
    $("#review-attachment").addEventListener("click", safeAction(reviewCurrentAttachment));
    $("#remove-attachment").addEventListener("click", () => setAttachment(""));
    $("#send-run").addEventListener("click", safeAction(startRun));
    $("#review-chat").addEventListener("click", safeAction(reviewTyped));
    $("#prompt").addEventListener("input", () => {
      if (!requirementsFile && requirementsFingerprint) setAttachment("");
      updateSendButton();
    });
    $("#oracle-confirm").addEventListener("change", updateSendButton);
    $("#find-process").addEventListener("click", safeAction(async () => {
      if (!selectedProject || !selectedChat) return;
      const owner = selectedChat.chat_id;
      $("#runtime-note").textContent = "Checking visible processes...";
      $("#process-id").value = "";
      $("#trust-application").checked = false;
      updateSendButton();
      const { processes } = await api("/api/projects/" + selectedProject.project_id + "/processes", "POST", {});
      if (owner !== selectedChat?.chat_id) return;
      if (processes.length === 1) $("#process-id").value = processes[0].pid;
      $("#runtime-note").textContent = processes.length
        ? processes.map(p => p.name + " / PID " + p.pid).join(", ")
        : "No visible app. Start an existing interactive build before running tests.";
      updateSendButton();
    }));
    $("#process-id").addEventListener("input", () => {
      $("#trust-application").checked = false;
      updateSendButton();
    });
    $("#trust-application").addEventListener("change", updateSendButton);
    $("#prompt").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); if (!$("#send-run").disabled) startRun(); }
    });
    document.querySelectorAll(".nav-item").forEach((link) => link.addEventListener("click", (event) => { event.preventDefault(); showView(link.dataset.view); }));
    $("#verify-model").addEventListener("click", safeAction(() => setupModel("verify_model")));
    $("#model-retry").addEventListener("click", safeAction(refreshModelStatus));
    $("#install-ollama").addEventListener("click", safeAction(() => setupModel("install_ollama")));
    $("#download-qwen").addEventListener("click", safeAction(() => setupModel("download_model")));
    const start = ["overview", "chat", "applications", "pipeline", "logs", "reports", "systems"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "chat";
    showView(start);
  }

  wire();
  api("/api/health").then((health) => {
    if (health.model) $("#model-label").textContent = `${health.model} · Local`;
  }).catch(() => {});
  refreshModelStatus();
  setInterval(() => api("/api/model/status").then(renderModelStatus).catch(() => {}), 3000);
  const context = new URLSearchParams(location.search);
  refreshLibrary(context.get("project"), context.get("chat")).catch((error) => showChatError(error.message));

})();
