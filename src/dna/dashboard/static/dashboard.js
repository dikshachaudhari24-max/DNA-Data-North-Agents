(() => {
  const $ = (selector) => document.querySelector(selector);
  const appPath = $("#application-path");
  const requirementsPath = $("#requirements-path");
  const prompt = $("#prompt");
  const connectButton = $("#connect-button");
  const runButton = $("#run-button");
  const errorBox = $("#form-error");
  let connectedApplication = "";
  let activeSession = "";
  let pollTimer = null;
  let startedAt = 0;
  let elapsedTimer = null;

  function updateClock() {
    const element = $("#clock-now");
    if (element) element.textContent = new Date().toLocaleString([], {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
  }

  const safeText = (value) => {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "object") return JSON.stringify(value, null, 2);
    return String(value);
  };

  async function requestJson(url, options = {}) {
    const response = await fetch(url, options);
    const type = response.headers.get("content-type") || "";
    const data = type.includes("application/json") ? await response.json() : {};
    if (!response.ok) {
      const error = new Error(data.error || `Request failed (${response.status})`);
      error.data = data;
      throw error;
    }
    return data;
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.classList.remove("hidden");
  }

  function clearError() {
    errorBox.textContent = "";
    errorBox.classList.add("hidden");
  }

  function setBadge(element, label, kind) {
    element.textContent = label;
    element.className = `badge ${kind}`;
  }

  function updateRunButton() {
    runButton.disabled = !connectedApplication ||
      connectedApplication !== appPath.value.trim() ||
      !requirementsPath.value.trim() ||
      !prompt.value.trim() ||
      !$("#trust-application").checked ||
      Boolean(activeSession && pollTimer);
  }

  function resetRunDisplay() {
    for (const id of ["count-passed", "count-failed", "count-blocked", "count-unresolved"]) {
      $(`#${id}`).textContent = "—";
    }
    $("#elapsed").textContent = "00:00";
    $("#timing-elapsed").textContent = "—";
    $("#model-calls").textContent = "—";
    $("#model-time").textContent = "—";
    $("#timing-note").textContent = "Waiting for backend timing data.";
    $("#result-count").textContent = "RUN INITIALIZING";
    $("#event-list").innerHTML = '<div class="empty-state"><span class="empty-mark">[~]</span><span>Preflight is starting. Waiting for service events.</span></div>';
    $("#requirement-list").innerHTML = '<div class="empty-state"><span class="empty-mark">[~]</span><span>Loading authoritative requirements from the selected CSV.</span></div>';
    $("#unknown-warning").classList.add("hidden");
    $("#pdf-download").classList.add("hidden");
  }

  async function pick(kind) {
    clearError();
    const result = await requestJson("/api/pick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind }),
    });
    if (result.path) {
      (kind === "application" ? appPath : requirementsPath).value = result.path;
      if (kind === "application") {
        connectedApplication = "";
        setBadge($("#connection-badge"), "Not connected", "neutral");
        $("#connection-details").classList.add("hidden");
      }
      updateRunButton();
    }
  }

  function showConnection(data) {
    const badge = $("#connection-badge");
    const details = $("#connection-details");
    if (!data.connected) {
      connectedApplication = "";
      setBadge(badge, "Unsupported", "bad");
    } else {
      connectedApplication = appPath.value.trim();
      setBadge(badge, "Compatible", "good");
    }
    details.replaceChildren();
    const title = document.createElement("strong");
    title.textContent = `${data.classification || "Project"} · ${data.widgets ?? 0} statically discovered widgets`;
    details.append(title, document.createElement("br"));
    const info = document.createElement("span");
    info.textContent = `Build systems: ${(data.build_systems || []).join(", ") || "not identified"} · Adapter: ${(data.adapters || []).join(", ") || "none"} · Modules: ${(data.modules || []).join(", ") || "none"}`;
    details.append(info);
    if (data.limitations?.length) {
      const limitation = document.createElement("div");
      limitation.className = "limitation";
      limitation.textContent = data.limitations.join(" · ");
      details.append(limitation);
    }
    details.classList.remove("hidden");
    updateRunButton();
  }

  async function connect() {
    clearError();
    connectButton.disabled = true;
    setBadge($("#connection-badge"), "Checking…", "running");
    try {
      const data = await requestJson("/api/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ application: appPath.value.trim() }),
      });
      showConnection(data);
    } catch (error) {
      connectedApplication = "";
      if (error.data?.connected === false) showConnection(error.data);
      else setBadge($("#connection-badge"), "Check failed", "bad");
      showError(error.message);
      updateRunButton();
    } finally {
      connectButton.disabled = false;
    }
  }

  async function startRun() {
    clearError();
    runButton.disabled = true;
    resetRunDisplay();
    $("#system-state").textContent = "ACTIVE";
    $("#system-state").style.color = "var(--orange)";
    $("#engine-state").textContent = "INITIALIZING";
    $("#directive-hint").textContent = "DIRECTIVE SUBMITTED";
    try {
      const data = await requestJson("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          application: appPath.value.trim(),
          requirements: requirementsPath.value.trim(),
          prompt: prompt.value.trim(),
          trusted_application: $("#trust-application").checked,
        }),
      });
      activeSession = data.session_id;
      startedAt = performance.now();
      $("#run-panel").classList.remove("hidden");
      $("#requirement-list").innerHTML = '<div class="empty-state">Preparing the selected requirements…</div>';
      setBadge($("#run-status"), "RUNNING", "running");
      $("#stage-label").textContent = "Preflight";
      elapsedTimer = window.setInterval(updateElapsed, 500);
      pollTimer = window.setInterval(() => pollRun(activeSession), 1100);
      await pollRun(activeSession);
    } catch (error) {
      showError(error.message);
      $("#engine-state").textContent = "REQUEST ERROR";
      $("#system-state").textContent = "REVIEW";
      $("#system-state").style.color = "var(--red)";
      $("#directive-hint").textContent = "REQUEST REJECTED";
      updateRunButton();
    }
  }

  function updateElapsed() {
    if (!startedAt) return;
    const seconds = Math.floor((performance.now() - startedAt) / 1000);
    const formatted = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
    $("#elapsed").textContent = formatted;
    $("#timing-elapsed").textContent = `${seconds}s`;
  }

  function stageName(stage) {
    const labels = {
      mcp_startup: "MCP startup",
      mcp_initialize: "MCP connection",
      mcp_tool_discovery: "Tool discovery",
      preflight: "Input validation",
      inspection: "Application inspection",
      planning: "Planning",
      execution: "Requirement execution",
      toolchain_check: "Toolchain check",
      git_probe: "Git version probe",
      build: "Build",
      qt_test: "Qt Test",
      result_parsing: "Result parsing",
      mcp_cleanup: "Cleanup",
      finalize: "Final report",
    };
    return labels[stage] || String(stage || "Run").replaceAll("_", " ");
  }

  function renderEvents(events) {
    const list = $("#event-list");
    list.replaceChildren();
    if (!events?.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "Waiting for run events…";
      list.append(empty);
      return;
    }
    for (const item of events) {
      const row = document.createElement("div");
      row.className = `event-item ${item.status || ""}`;
      const marker = document.createElement("span");
      marker.className = "event-marker";
      const copy = document.createElement("div");
      copy.className = "event-copy";
      const title = document.createElement("strong");
      title.textContent = `${stageName(item.stage)} · ${String(item.status || "completed").replaceAll("_", " ")}`;
      const message = document.createElement("span");
      message.textContent = item.message || item.type || "Stage update";
      copy.append(title, message);
      const time = document.createElement("span");
      time.className = "event-time";
      const parsed = item.timestamp ? new Date(item.timestamp) : null;
      time.textContent = parsed && !Number.isNaN(parsed.valueOf())
        ? parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
        : "";
      row.append(marker, copy, time);
      list.append(row);
    }
    const latest = events.at(-1);
    if (latest) $("#stage-label").textContent = stageName(latest.stage);
    list.scrollTop = list.scrollHeight;
  }

  function resultCategory(status) {
    const value = String(status || "UNRESOLVED").toUpperCase();
    if (value === "PASS") return "pass";
    if (value === "FAIL" || value === "ERROR") return value.toLowerCase();
    if (value === "BLOCKED") return "blocked";
    return "unresolved";
  }

  function renderResults(record) {
    const rows = record.requirement_results || record.functional_report?.requirement_results || [];
    const counts = { PASS: 0, FAIL: 0, BLOCKED: 0, UNRESOLVED: 0 };
    for (const row of rows) {
      const value = String(row.status || "UNRESOLVED").toUpperCase();
      counts[value in counts ? value : "UNRESOLVED"] += 1;
    }
    const accounting = record.roadmap?.requirement_accounting || {};
    const totalRequirements = Math.max(rows.length, Object.keys(accounting).length);
    counts.UNRESOLVED += Math.max(0, totalRequirements - rows.length);
    $("#count-passed").textContent = counts.PASS;
    $("#count-failed").textContent = counts.FAIL;
    $("#count-blocked").textContent = counts.BLOCKED;
    $("#count-unresolved").textContent = counts.UNRESOLVED;
    const denominator = Math.max(1, counts.PASS + counts.FAIL + counts.BLOCKED + counts.UNRESOLVED);
    for (const [name, value] of Object.entries({ passed: counts.PASS, failed: counts.FAIL, blocked: counts.BLOCKED, unresolved: counts.UNRESOLVED })) {
      const track = $(`.metric-card.${name} .metric-track i`);
      if (track) track.style.width = `${Math.round((value / denominator) * 100)}%`;
    }
    $("#result-count").textContent = `${rows.length} requirement${rows.length === 1 ? "" : "s"}`;
    const list = $("#requirement-list");
    list.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No reconciled requirement rows are available.";
      list.append(empty);
    }
    let evidenceIndex = 0;
    for (const row of rows) {
      const details = document.createElement("details");
      details.className = "requirement-item";
      const summary = document.createElement("summary");
      const title = document.createElement("span");
      title.className = "requirement-title";
      title.textContent = row.requirement_id || "Requirement";
      const verdict = document.createElement("span");
      verdict.className = `verdict ${resultCategory(row.status)}`;
      verdict.textContent = String(row.status || "UNRESOLVED").toUpperCase();
      summary.append(title, verdict);
      const body = document.createElement("div");
      body.className = "requirement-body";
      body.append(detailBlock("Expected result", row.expected), detailBlock("Observed result", row.actual_observations || row.actual));
      const evidence = detailBlock("Evidence", row.evidence_reference?.length ? "" : "Unavailable");
      evidence.classList.add("evidence");
      for (const reference of row.evidence_reference || []) {
        const link = document.createElement("a");
        link.href = `/api/runs/${encodeURIComponent(activeSession)}/evidence-${evidenceIndex++}`;
        link.textContent = `Download ${String(reference).split(/[\\/]/).at(-1) || "evidence"}`;
        link.setAttribute("download", "");
        evidence.append(link);
      }
      body.append(evidence);
      if (row.diagnostics?.length) body.append(detailBlock("Diagnostics", row.diagnostics));
      details.append(summary, body);
      list.append(details);
    }
    const unknown = String(record.status).toUpperCase() === "UNKNOWN_OUTCOME";
    $("#unknown-warning").classList.toggle("hidden", !unknown);
  }

  function detailBlock(label, value) {
    const block = document.createElement("div");
    block.className = "detail-block";
    const heading = document.createElement("label");
    heading.textContent = label;
    const text = document.createElement("p");
    text.textContent = safeText(value);
    block.append(heading, text);
    return block;
  }

  function renderTiming(record) {
    const report = record.functional_report || {};
    const inference = report.local_inference || {};
    $("#model-calls").textContent = inference.model_calls === undefined ? "—" : inference.model_calls;
    $("#model-time").textContent = inference.total_inference_ms === undefined
      ? "Not reported"
      : `${(Number(inference.total_inference_ms) / 1000).toFixed(2)} s`;
    $("#timing-note").textContent = inference.model_calls === 0
      ? "No model call was needed for the complete structured requirement plan."
      : inference.model_calls > 0
        ? `Planner: ${inference.planner || "local planner"}. Backend-reported inference time.`
        : "The backend has not reported model timing for this run.";
  }

  async function pollRun(sessionId) {
    if (!sessionId || sessionId !== activeSession) return;
    try {
      const record = await requestJson(`/api/runs/${encodeURIComponent(sessionId)}`);
      const status = String(record.status || "RUNNING").toUpperCase();
      const events = record.events || [];
      renderEvents(events);
      renderResults(record);
      renderTiming(record);
      $("#run-status").textContent = status.replaceAll("_", " ");
      const kind = status === "COMPLETED" || status === "PASS" ? "good"
        : status === "RUNNING" || status === "NOT_RUN" ? "running"
          : status === "UNKNOWN_OUTCOME" || status === "CANCELLED" ? "bad" : "bad";
      $("#run-status").className = `badge ${kind}`;
      const active = status === "RUNNING" || status === "NOT_RUN";
      $("#engine-state").textContent = active ? stageName(events.at(-1)?.stage || "preflight").toUpperCase()
        : status === "COMPLETED" ? "RECONCILED"
          : status.replaceAll("_", " ");
      $("#system-state").textContent = active ? "ACTIVE" : status === "COMPLETED" ? "READY" : "REVIEW";
      $("#system-state").style.color = active ? "var(--orange)" : status === "COMPLETED" ? "var(--green)" : "var(--red)";
      $("#directive-hint").textContent = active ? "TEST RUN IN PROGRESS"
        : status === "COMPLETED" ? "DIRECTIVE RECONCILED" : `RUN ${status.replaceAll("_", " ")}`;
      if (status !== "RUNNING" && status !== "NOT_RUN") {
        if (pollTimer) window.clearInterval(pollTimer);
        if (elapsedTimer) window.clearInterval(elapsedTimer);
        pollTimer = null;
        updateRunButton();
        const report = record.functional_report;
        const pdf = $("#pdf-download");
        if (report && status !== "UNKNOWN_OUTCOME" && status !== "CANCELLED") {
          pdf.href = `/api/runs/${encodeURIComponent(sessionId)}/report.pdf`;
          pdf.classList.remove("hidden");
        } else {
          pdf.classList.add("hidden");
        }
      }
      updateElapsed();
    } catch (error) {
      showError(error.message);
      if (pollTimer) window.clearInterval(pollTimer);
      if (elapsedTimer) window.clearInterval(elapsedTimer);
      pollTimer = null;
      elapsedTimer = null;
      $("#run-status").textContent = "STATUS UNAVAILABLE";
      $("#run-status").className = "badge bad";
      $("#engine-state").textContent = "STATUS UNAVAILABLE";
      $("#system-state").textContent = "REVIEW";
      $("#system-state").style.color = "var(--red)";
      updateRunButton();
    }
  }

  const sidebar = $("#sidebar");
  $("#sidebar-toggle").addEventListener("click", () => {
    const collapsed = sidebar.classList.toggle("collapsed");
    $("#sidebar-toggle").setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
    $("#sidebar-toggle").title = collapsed ? "Expand navigation" : "Collapse navigation";
  });
  const navLinks = [...document.querySelectorAll(".nav-link")];
  for (const link of navLinks) {
    link.addEventListener("click", () => {
      navLinks.forEach((item) => item.classList.toggle("active", item === link));
    });
  }
  updateClock();
  window.setInterval(updateClock, 1000);

  $("#browse-application").addEventListener("click", () => pick("application").catch((error) => showError(error.message)));
  $("#browse-requirements").addEventListener("click", () => pick("requirements").catch((error) => showError(error.message)));
  connectButton.addEventListener("click", connect);
  runButton.addEventListener("click", startRun);
  for (const input of [appPath, requirementsPath, prompt, $("#trust-application")]) {
    input.addEventListener("input", updateRunButton);
    input.addEventListener("change", updateRunButton);
  }
})();
