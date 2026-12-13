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
  let elapsedHandle = null;
  let modalResolve = null;
  let modalHasInput = false;
  const stageNames = ["Analyse", "Requirements", "Plan", "Validate", "Build", "Execute", "Report"];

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

  async function refreshLibrary(preferredProject) {
    state = await api("/api/library");
    if (!preferredProject) preferredProject = state.selected_project_id;
    selectedProject = projectById(preferredProject) || state.projects[0] || null;
    if (selectedProject && state.selected_project_id !== selectedProject.project_id) {
      await api(`/api/projects/${selectedProject.project_id}/select`, "POST", {});
      state.selected_project_id = selectedProject.project_id;
    }
    if (!selectedProject) selectedChat = null;
    else if (!selectedChat || selectedChat.project_id !== selectedProject.project_id) {
      selectedChat = selectedProject.chats[0] || null;
    }
    renderLibrary();
    renderReports();
    renderApplications();
    renderChatHistory();
    renderProjectHeader();
    updateChatControls();
    if (selectedChat) await selectChat(selectedChat.chat_id);
    else clearConversation();
    const lastRun = selectedProject?.runs?.at(-1);
    if (lastRun) await selectRun(lastRun.session_id, { scroll: false });
    else clearRun();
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
    $("#rename-project").disabled = !selectedProject;
    $("#remove-project").disabled = !selectedProject;
    $("#new-chat").disabled = !selectedProject;
    $("#new-chat-secondary").disabled = !selectedProject;
  }

  function renderApplications() {
    const root = $("#application-cards");
    root.replaceChildren();
    if (!state.projects.length) root.innerHTML = '<div class="panel application-card"><div class="application-card-main"><b>No saved projects</b><span>Add a compatible Qt project to start.</span></div></div>';
    for (const project of state.projects) {
      const card = document.createElement("article");
      card.className = "application-card";
      const compatibility = project.compatibility?.supported ? "Compatible" : "Review limits";
      const last = project.runs.at(-1);
      const counts = last?.counts;
      const summary = counts ? `Latest ${last.status}: ${counts.passed} passed · ${counts.failed} failed · ${counts.blocked} blocked · ${counts.unresolved} unresolved` : "No reconciled run counts";
      card.innerHTML = `<div class="application-card-main"><b>${esc(project.display_name)}</b><span>${esc(project.source_path)}</span><span>${project.runs.length} saved runs · ${project.chats.length} chats</span><span>${esc(summary)}</span></div><span class="compatibility ${project.compatibility?.supported ? "ok" : ""}">${compatibility}</span><button class="quiet-button" data-open-project="${esc(project.project_id)}">Open</button><button class="quiet-button" data-clear-logs="${esc(project.project_id)}">Clear logs</button><button class="quiet-button danger-text" data-remove-project="${esc(project.project_id)}">Remove</button>`;
      root.append(card);
    }
    root.querySelectorAll("[data-open-project]").forEach((button) => button.addEventListener("click", () => selectProject(button.dataset.openProject)));
    root.querySelectorAll("[data-remove-project]").forEach((button) => button.addEventListener("click", () => removeProject(button.dataset.removeProject)));
    root.querySelectorAll("[data-clear-logs]").forEach((button) => button.addEventListener("click", () => clearLogs(button.dataset.clearLogs)));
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
    root.querySelectorAll("[data-open-chat]").forEach((button) => button.addEventListener("click", () => { showView("overview"); selectChat(button.dataset.openChat); }));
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
    const latest = selectedProject && state.reports.filter((report) => report.project_id === selectedProject.project_id).at(-1);
    if (latest) {
      feature.innerHTML = `<div class="report-actions"><a class="button-primary" href="/api/reports/${esc(latest.report_id)}/pdf" download>↓ PDF</a><button class="quiet-button" data-show-reports="1">All reports</button></div>`;
      feature.querySelector("[data-show-reports]").addEventListener("click", () => showView("reports"));
      $("#report-feature-label").textContent = `Retained report for ${latest.session_id}`;
    } else {
      $("#report-feature-label").textContent = "Completed PDF reports are retained separately from chats.";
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
    else clearConversation();
    if (selectedProject.runs.length) await selectRun(selectedProject.runs.at(-1).session_id, { scroll: false });
    else clearRun();
  }

  async function selectChat(chatId, { reload = true } = {}) {
    let chatRuns = [];
    if (reload) {
      const value = await api(`/api/chats/${chatId}`);
      selectedChat = value.chat;
      chatRuns = value.runs || [];
    } else selectedChat = selectedProject?.chats.find((item) => item.chat_id === chatId) || selectedChat;
    if (!selectedChat) return;
    $("#chat-title").textContent = selectedChat.title;
    $("#chat-project-label").textContent = selectedProject?.display_name || "Project unavailable";
    renderLibrary();
    const messages = selectedChat.messages || [];
    const root = $("#conversation");
    root.replaceChildren();
    if (!messages.length) root.innerHTML = '<div class="empty-chat"><img src="/static/dna-logo.svg" alt=""><b>What should DNA test?</b><span>Attach this project’s requirements CSV to begin.</span></div>';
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
    const latestCsv = (selectedChat.attachments || []).filter((item) => item.kind === "requirements_csv").at(-1);
    if (latestCsv) setAttachment(latestCsv.stored_path, latestCsv.attachment_id, "");
    else setAttachment("");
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
    const latestEvent = [...(run.events || [])].reverse().find((item) => item.status === "started");
    const progress = document.createElement("p");
    progress.textContent = latestEvent ? `In progress · ${latestEvent.stage}` : run.prompt || "Saved run";
    card.append(progress);
    const rows = run.requirement_results || [];
    if (rows.length) {
      const outcomes = document.createElement("div");
      outcomes.className = "chat-run-results";
      for (const row of rows) {
        const line = document.createElement("div");
        line.textContent = `${row.requirement_id || "Requirement"} · ${row.status || "UNRESOLVED"} · expected ${display(row.expected)} · observed ${display(row.actual ?? row.actual_observations)}`;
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
    const enabled = Boolean(selectedProject && selectedProject.compatibility?.supported);
    $("#prompt").disabled = !enabled;
    $("#attach-requirements").disabled = !enabled;
    $("#oracle-confirm").disabled = !enabled;
    $("#trust-application").disabled = !enabled;
    updateSendButton();
  }

  function updateSendButton() {
    const canRun = selectedProject?.compatibility?.supported && selectedChat && requirementsFile && $("#prompt").value.trim() && $("#oracle-confirm").checked && $("#trust-application").checked && !pollHandle;
    $("#send-run").disabled = !canRun;
  }

  function setAttachment(path, attachmentId = "", fingerprint = "") {
    requirementsFile = path || "";
    requirementsAttachmentId = path ? attachmentId : "";
    requirementsFingerprint = path ? fingerprint : "";
    $("#chat-attachment").classList.toggle("hidden", !path);
    $("#attachment-name").textContent = path ? path.split(/[\\/]/).at(-1) : "";
    $("#review-attachment").classList.toggle("hidden", !path);
    $("#oracle-confirm").checked = false;
    updateSendButton();
  }

  function clearConversation() {
    selectedChat = null;
    $("#chat-title").textContent = "Start a test run";
    $("#chat-project-label").textContent = selectedProject?.display_name || "Select a Qt project";
    $("#conversation").innerHTML = '<div class="empty-chat"><img src="/static/dna-logo.svg" alt=""><b>What should DNA test?</b><span>Select a compatible project to begin.</span></div>';
    setAttachment("");
  }

  async function attachRequirements() {
    if (!selectedProject) return;
    const result = await api("/api/pick", "POST", { kind: "requirements" });
    if (!result.path) return;
    const preview = await api("/api/requirements/preview", "POST", { path: result.path });
    const approved = await reviewRequirements(preview, result.path);
    if (!approved) return;
    const saved = await api(`/api/chats/${selectedChat.chat_id}/attachments`, "POST", {
      path: result.path,
      fingerprint: preview.fingerprint,
    });
    await selectChat(selectedChat.chat_id);
    setAttachment(saved.stored_path, saved.attachment.attachment_id, saved.fingerprint);
    $("#oracle-confirm").checked = true;
    updateSendButton();
  }

  async function reviewCurrentAttachment() {
    if (!requirementsFile) return;
    const preview = await api("/api/requirements/preview", "POST", { path: requirementsFile });
    if (await reviewRequirements(preview, requirementsFile)) {
      requirementsFingerprint = preview.fingerprint;
      $("#oracle-confirm").checked = true;
      updateSendButton();
    }
  }

  async function reviewRequirements(preview, path) {
    const rows = preview.requirements.map((item) => {
      const expected = item.assertions?.map((assertion) => assertion.expected).filter((value) => value !== undefined);
      return `${item.requirement_id} [${item.status}]\n  Description: ${item.description || "(empty)"}\n  Expected: ${item.expected ?? (expected?.length ? expected.join(", ") : "UNSPECIFIED — remains unresolved")}${item.diagnostics?.length ? `\n  Notes: ${item.diagnostics.join("; ")}` : ""}`;
    });
    const extra = preview.count > preview.requirements.length ? `\n… ${preview.count - preview.requirements.length} additional requirements not shown` : "";
    const issueText = preview.diagnostics.length ? `\nCSV diagnostics: ${preview.diagnostics.join("; ")}` : "";
    return reviewOracle(
      `Review ${preview.count} parsed requirement(s) from ${path}. The CSV remains the expected-value oracle.`,
      `${rows.join("\n\n")}${extra}${issueText}`,
    );
  }

  function reviewOracle(message, preview) {
    $("#modal-title").textContent = "Review requirements oracle";
    $("#modal-message").textContent = message;
    $("#modal-input").classList.add("hidden");
    modalHasInput = false;
    $("#modal-preview").textContent = preview || "The CSV contains no requirement rows.";
    $("#modal-preview").classList.remove("hidden");
    $("#modal-confirm").textContent = "Confirm CSV oracle";
    $("#modal-layer").classList.remove("hidden");
    return new Promise((resolve) => { modalResolve = resolve; });
  }

  async function addProject() {
    const picked = await api("/api/pick", "POST", { kind: "application" });
    if (!picked.path) return;
    try {
      const result = await api("/api/connect", "POST", { application: picked.path });
      await refreshLibrary(result.project?.project_id);
      showView("overview");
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
    const ok = await confirmDialog("Remove project?", `${project.display_name} will leave the active project list. Its retained PDFs will remain. Disposable run logs remain until you clear them explicitly.`);
    if (!ok) return;
    await api(`/api/projects/${projectId}`, "DELETE", { confirm: true });
    selectedProject = null; selectedChat = null; selectedRun = null;
    await refreshLibrary();
  }

  async function deleteChat(chatId) {
    const chat = selectedProject?.chats.find((item) => item.chat_id === chatId);
    if (!chat) return;
    const ok = await confirmDialog("Delete chat and saved data?", `Delete “${chat.title}”, its messages, linked run records and artifacts, saved PDF reports, and DNA-owned CSV copies? Original project and CSV files stay untouched.`);
    if (!ok) return;
    await api(`/api/chats/${chatId}`, "DELETE", { confirm: true });
    selectedChat = null;
    await refreshLibrary(selectedProject.project_id);
  }

  async function clearLogs(projectId) {
    const project = projectById(projectId);
    if (!project) return;
    const ok = await confirmDialog("Delete disposable run logs?", `Remove ${project.runs.length} run journal(s) and generated workspace logs for ${project.display_name}? Retained PDFs will stay available.`);
    if (!ok) return;
    await api(`/api/projects/${projectId}/logs/delete`, "POST", { confirm: true });
    await refreshLibrary(projectId);
    clearRun();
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
    if (!selectedProject || !selectedChat || !requirementsFile) return;
    const prompt = $("#prompt").value.trim();
    try {
      const started = await api("/api/runs", "POST", {
        application: selectedProject.source_path,
        requirements: requirementsFile,
        prompt,
        trusted_application: $("#trust-application").checked,
        requirements_fingerprint: requirementsFingerprint,
        attachment_id: requirementsAttachmentId,
        project_id: selectedProject.project_id,
        chat_id: selectedChat.chat_id,
      });
      $("#prompt").value = "";
      $("#oracle-confirm").checked = false;
      $("#trust-application").checked = false;
      setAttachment("");
      selectedRun = started.session_id;
      $("#system-state").textContent = "RUNNING";
      await refreshLibrary(selectedProject.project_id);
      await selectRun(started.session_id, { scroll: true });
    } catch (error) { showChatError(error.message); }
  }

  async function selectRun(sessionId, { scroll = false } = {}) {
    if (!sessionId) return;
    selectedRun = sessionId;
    clearInterval(pollHandle); pollHandle = null;
    const status = await api(`/api/runs/${sessionId}`);
    await renderRun(status);
    if (["RUNNING", "PENDING", "NOT_RUN"].includes(status.status)) {
      pollHandle = setInterval(async () => {
        try {
          const next = await api(`/api/runs/${sessionId}`);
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
    if (scroll) $("#logs").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function renderRun(status) {
    if (status.session_id && selectedRun && status.session_id !== selectedRun) return;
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
    if (["COMPLETED", "PARTIAL"].includes(status)) return "completed";
    if (["FAILED", "ERROR", "UNKNOWN_OUTCOME", "CANCELLED"].includes(status)) return "failed";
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
      const refs = row.evidence_reference || [];
      const evidence = refs.map((_, index) => `<a class="evidence-link" target="_blank" rel="noopener" href="/api/runs/${encodeURIComponent(selectedRun)}/evidence-${index}">Open XML evidence</a>`).join(" ") || "Not available";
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
    const stages = new Set((events || []).map((event) => String(event.stage || "").toLowerCase()));
    const lastStage = Array.from(stages).at(-1);
    const contents = stageNames.map((name) => {
      const key = name.toLowerCase();
      const present = Array.from(stages).some((stage) => stage.includes(key.slice(0, 4)));
      const cls = present ? "done" : (lastStage && lastStage.includes(key.slice(0, 4)) ? "active" : "");
      return `${name !== stageNames[0] ? '<span class="pipeline-arrow">›</span>' : ""}<span class="pipeline-stage ${cls}"><i>${present ? "✓" : "·"}</i>${name}</span>`;
    }).join("");
    const html = stages.size ? contents : '<span class="empty-note">Pipeline stages will appear from backend run events.</span>';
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
    $("#verify-model").classList.toggle("hidden", state !== "unverified");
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
    $("#run-status").textContent = "NO RUN"; $("#run-status").className = "status-badge neutral";
    $("#result-count").textContent = "No run data";
    $("#run-summary").textContent = "No completed run for this project yet.";
    $("#requirement-list").innerHTML = '<div class="empty-note">Expected and observed values appear after a run.</div>';
    $("#event-list").innerHTML = '<div class="empty-note">Real backend progress and diagnostics will appear here.</div>';
    $("#event-list-copy").innerHTML = '<div class="empty-note">No run selected.</div>';
    $("#unknown-warning").classList.add("hidden");
    renderPipeline([]); renderReportFeature();
  }

  function showChatError(message) { $("#chat-error").textContent = message || ""; }

  function safeAction(action) {
    return (...args) => Promise.resolve(action(...args)).catch((error) => showChatError(error.message));
  }

  async function showView(view) {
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
    $("#prompt").addEventListener("input", updateSendButton);
    $("#oracle-confirm").addEventListener("change", updateSendButton);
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
  refreshLibrary().catch((error) => showChatError(error.message));
})();
