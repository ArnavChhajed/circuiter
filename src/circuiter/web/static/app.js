/* Circuiter Studio v2 — Hardware Advisor, Real Schematic & Photorealistic 2D PCB Workspace */

const state = {
  board: null,
  user: null,
  requireAuth: false,
  googleOAuthEnabled: false,
  authMode: "login",
  activeThreadId: null,
  savedChats: [],
  memories: [],
  chatMode: "advisor", // "advisor" | "build"
  advisorHistory: [],
  advisorSelections: {}, // qId -> option value
  canvasMode: "pcb", // "schematic" | "pcb" | "split" | "3d"
  side3d: "top",
  dragPartsMode: false,
  measureMode: false,
  measurePts: [], // [{x, y}] in mm
  draggingComp: null,
  highlightedNet: null,
  selectedCompRef: null,
  zoom: 1.0,
  panX: 0,
  panY: 0,
  schZoom: 1.0,
  schPanX: 0,
  schPanY: 0,
  dragging: false,
  dragTarget: "pcb",
  dragStart: { x: 0, y: 0 },
  busy: false,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatSimpleMarkdown(str) {
  return escapeHtml(str).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const det = data.detail;
    const msg = typeof det === "string"
      ? det
      : (det && typeof det === "object" && det.message)
        ? `${det.message}${det.pricing_url ? ` (${det.pricing_url})` : ""}`
        : `Request failed (${res.status})`;
    const err = new Error(msg);
    err.status = res.status;
    err.detail = det;
    throw err;
  }
  return data;
}

/* ==================== INITIALIZATION ==================== */

async function init() {
  try {
    const h = await apiFetch("/api/health");
    const pill = $("pill-kicad");
    pill.innerHTML = `<span class="dot"></span>${h.kicad_version ? `KiCad ${escapeHtml(h.kicad_version)}` : "KiCad: offline"}`;
    pill.className = `pill ${h.kicad_version ? "pill-ok" : "pill-warn"}`;
  } catch {
    $("pill-kicad").innerHTML = `<span class="dot"></span>API offline`;
  }

  await refreshAuthState();
  if (!state.requireAuth || state.user?.authenticated) {
    await Promise.all([refreshBoardList(), refreshChatList(), refreshMemory()]);
  }
  bindEvents();
  updateChatModeUI();
}

function updateBillingBadge(billing) {
  const el = $("btn-billing");
  if (!el) return;
  if (!billing || !billing.authenticated) {
    el.textContent = "Pricing";
    return;
  }
  const bal = Number(billing.credit_balance_cents || 0);
  if (bal > 0) {
    el.textContent = `Credits: $${(bal / 100).toFixed(2)}`;
  } else {
    el.textContent = `Trial: ${Number(billing.trial_builds_remaining)}b / ${Number(billing.trial_advisor_remaining)}a`;
  }
}

async function refreshAuthState() {
  try {
    const me = await apiFetch("/api/auth/me");
    state.user = me.user;
    state.billing = me.billing || null;
    updateBillingBadge(state.billing);
    state.requireAuth = Boolean(me.require_auth);
    state.googleOAuthEnabled = Boolean(me.google_oauth_enabled);
    const authed = Boolean(me.user?.authenticated);
    const btn = $("btn-account");
    if (btn) {
      btn.textContent = authed ? (me.user.display_name || me.user.email) : "Account";
      btn.classList.toggle("hidden", !authed);
    }
    $("btn-login")?.classList.toggle("hidden", authed);
    $("btn-signup")?.classList.toggle("hidden", authed);
    const analyticsBtn = $("btn-analytics");
    if (analyticsBtn) {
      analyticsBtn.classList.toggle("hidden", !me.user?.is_admin);
    }
    const optSelf = $("opt-self-improve");
    if (optSelf) {
      optSelf.checked = Boolean(me.user?.self_improve_opt_in);
    }
    renderAccountModal();

    // Enforce mandatory login gate in hosted mode until signed in
    const mustGate = state.requireAuth && !authed;
    const params = new URLSearchParams(window.location.search);
    const requestedAuth = params.get("auth");
    if (!authed && (requestedAuth === "login" || requestedAuth === "register")) {
      state.authMode = requestedAuth;
      renderAccountModal();
      $("account-modal")?.classList.remove("hidden");
      params.delete("auth");
      const clean = params.toString();
      window.history.replaceState({}, "", window.location.pathname + (clean ? "?" + clean : ""));
    }
    if (mustGate) {
      $("account-modal")?.classList.remove("hidden");
    }
    $("btn-close-account")?.classList.toggle("hidden", mustGate);
    $("auth-gate-note")?.classList.toggle("hidden", !mustGate);

    const authErr = params.get("auth_error");
    if (authErr && $("auth-error")) {
      $("auth-error").textContent = "Google sign-in was cancelled or failed. Please try again.";
      $("account-modal")?.classList.remove("hidden");
    }
  } catch {}
}

function renderAccountModal() {
  const authForms = $("account-auth-forms");
  const signedIn = $("account-signed-in");
  if (!authForms || !signedIn) return;
  const authed = Boolean(state.user?.authenticated);
  authForms.classList.toggle("hidden", authed);
  signedIn.classList.toggle("hidden", !authed);
  $("btn-google-signin")?.classList.toggle("hidden", !state.googleOAuthEnabled);
  $("google-auth-divider")?.classList.toggle("hidden", !state.googleOAuthEnabled);
  $("google-auth-setup-note")?.classList.toggle("hidden", state.googleOAuthEnabled);
  if (authed) {
    if ($("account-modal-title")) $("account-modal-title").textContent = "Account, Memory & API Keys";
    $("account-display-name").textContent = state.user.display_name || state.user.email;
    $("account-email").textContent =
      (state.user.email || "") + (state.user.auth_provider === "google" ? " (Google)" : "");
    refreshApiKeys();
  } else {
    const isReg = state.authMode === "register";
    if ($("account-modal-title")) {
      $("account-modal-title").textContent = isReg
        ? "Create Your Circuiter Account"
        : "Log In to Circuiter Studio";
    }
    $("tab-auth-login")?.classList.toggle("active", !isReg);
    $("tab-auth-register")?.classList.toggle("active", isReg);
    $("auth-name")?.classList.toggle("hidden", !isReg);
    if ($("btn-auth-submit")) $("btn-auth-submit").textContent = isReg ? "Sign Up" : "Log In";
  }
}

/* ==================== SAVED CHATS, MEMORY & OWNER ANALYTICS ==================== */

async function ensureActiveThread(initialTitle = "New PCB Chat") {
  if (state.activeThreadId) return state.activeThreadId;
  try {
    const created = await apiFetch("/api/chats", {
      method: "POST",
      body: JSON.stringify({
        title: initialTitle.slice(0, 60) || "New PCB Chat",
        mode: state.chatMode,
        board_id: state.board?.board_id || null,
      }),
    });
    state.activeThreadId = created.thread_id;
    await refreshChatList();
    return state.activeThreadId;
  } catch {
    return null;
  }
}

async function refreshChatList() {
  const sel = $("chat-select");
  if (!sel) return;
  try {
    const data = await apiFetch("/api/chats");
    state.savedChats = data.chats || [];
    const cur = state.activeThreadId || "";
    sel.innerHTML = `<option value="">Saved Chats (${state.savedChats.length})</option>` +
      state.savedChats
        .map(
          (c) =>
            `<option value="${escapeHtml(c.thread_id)}" ${c.thread_id === cur ? "selected" : ""}>${escapeHtml(c.title)} (${Number(c.message_count || 0)})</option>`
        )
        .join("");
    if ($("btn-delete-chat")) $("btn-delete-chat").disabled = !state.activeThreadId;
  } catch {}
}

async function loadSavedChat(threadId) {
  if (!threadId) {
    state.activeThreadId = null;
    if ($("btn-delete-chat")) $("btn-delete-chat").disabled = true;
    return;
  }
  try {
    const thread = await apiFetch(`/api/chats/${encodeURIComponent(threadId)}`);
    state.activeThreadId = thread.thread_id;
    if ($("btn-delete-chat")) $("btn-delete-chat").disabled = false;
    const feed = $("chat-feed");
    if (feed) {
      feed.querySelectorAll(".msg").forEach((el) => el.remove());
      $("chat-empty")?.classList.toggle("hidden", (thread.messages || []).length > 0);
    }
    state.advisorHistory = [];
    let lastUserText = "";
    for (const m of thread.messages || []) {
      if (m.role === "assistant" && m.meta?.mode === "advisor") {
        renderAdvisorResponseCard(
          {
            reply: m.content,
            mode: m.meta.advisor_mode || (m.meta.board_id ? "edit" : "design"),
            board_id: m.meta.board_id || null,
            questions: m.meta.questions || [],
            suggested_prompt: m.meta.suggested_prompt || lastUserText,
            ready_to_build: m.meta.ready_to_build !== false,
          },
          lastUserText
        );
      } else {
        const tag = m.meta?.mode === "design" ? "Design" : m.meta?.mode === "edit" ? "Edit" : "Saved Chat";
        appendChatMessage(m.role === "assistant" ? "assistant" : "user", m.content, tag);
        if (m.role === "user") lastUserText = m.content;
      }
      state.advisorHistory.push({ role: m.role, text: m.content });
    }
    if (thread.board_id && thread.board_id !== state.board?.board_id) {
      try {
        const boardPayload = await apiFetch(`/api/boards/${encodeURIComponent(thread.board_id)}`);
        loadBoard(boardPayload, { preserveChat: true });
      } catch {}
    }
  } catch (err) {
    alert(err.message);
  }
}

async function refreshMemory() {
  try {
    const data = await apiFetch("/api/memory");
    state.memories = data.memories || [];
    const badge = $("memory-count");
    if (badge) badge.textContent = String(state.memories.length);
    renderMemoryList();
  } catch {}
}

function renderMemoryList() {
  const list = $("memory-list");
  if (!list) return;
  if (!state.memories.length) {
    list.innerHTML = `<div class="muted" style="padding:12px 4px;">No saved hardware preferences yet. As you chat or design boards, Circuiter will automatically remember your preferred MCUs, power rails, sensors, mounting holes, and JLCPCB part choices — or add one above.</div>`;
    return;
  }
  list.innerHTML = state.memories
    .map(
      (m) => `
      <div class="memory-item">
        <div class="memory-meta">
          <span class="memory-tag">${escapeHtml(m.category)}</span>
          <strong>${escapeHtml(String(m.key).replace(/_/g, " "))}:</strong>
          <span>${escapeHtml(m.value)}</span>
          <span class="memory-source">${escapeHtml(m.source || "auto")}</span>
        </div>
        <button class="btn btn-xs btn-ghost" data-del-mem="${escapeHtml(m.id)}" title="Forget this preference">&times;</button>
      </div>
    `
    )
    .join("");
  list.querySelectorAll("[data-del-mem]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await apiFetch(`/api/memory/${encodeURIComponent(btn.dataset.delMem)}`, { method: "DELETE" });
      await refreshMemory();
    });
  });
}

async function loadOwnerAnalytics() {
  const box = $("analytics-content");
  if (!box) return;
  box.innerHTML = `<p class="muted">Loading owner analytics...</p>`;
  try {
    const [data, payData, fbData] = await Promise.all([
      apiFetch("/api/admin/analytics?limit=30"),
      apiFetch("/api/admin/billing/payments?limit=30").catch(() => ({ payments: [] })),
      apiFetch("/api/admin/feedback?limit=30").catch(() => ({ messages: [], email_config: {} })),
    ]);
    const s = data.summary || {};
    const si = data.self_improve || {};
    const payments = payData.payments || [];
    const feedbackMsgs = fbData.messages || [];
    const fbRows = feedbackMsgs.length
      ? feedbackMsgs
          .map(
            (m) => `
          <tr>
            <td><strong>${escapeHtml(m.name || "Anonymous")}</strong><div class="muted">${escapeHtml(m.email || "No email")}</div></td>
            <td><span class="memory-tag">${escapeHtml(m.category || "feedback")}</span></td>
            <td class="prompt-cell" title="${escapeHtml(m.message)}">${escapeHtml(m.message)}</td>
            <td>${m.email_sent ? "Emailed" : "DB only"}</td>
            <td><span class="memory-tag">${escapeHtml(m.status || "new")}</span></td>
            <td class="muted">${escapeHtml((m.created_at || "").slice(0, 16).replace("T", " "))}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">No feedback messages yet.</td></tr>`;
    const paymentRows = payments.length
      ? payments
          .map(
            (p) => `
          <tr>
            <td class="mono">${escapeHtml(p.reference_code)}</td>
            <td>${escapeHtml(p.user_email || p.user_id)}</td>
            <td>${escapeHtml((p.method || "").toUpperCase())}</td>
            <td class="mono">$${(Number(p.amount_cents || 0) / 100).toFixed(2)}</td>
            <td>${escapeHtml(p.sender_name || "—")}${p.confirmation_note ? ` · ${escapeHtml(p.confirmation_note)}` : ""}</td>
            <td><span class="memory-tag">${escapeHtml(p.status)}</span></td>
            <td>
              ${
                p.method === "zelle" && (p.status === "pending" || p.status === "submitted")
                  ? `<button class="btn btn-xs btn-primary btn-approve-pay" data-payid="${escapeHtml(p.id)}">Approve</button>
                     <button class="btn btn-xs btn-ghost btn-reject-pay" data-payid="${escapeHtml(p.id)}">Reject</button>`
                  : `<span class="muted">${escapeHtml(p.reviewed_by || (p.method === "stripe" ? "Stripe webhook" : "—"))}</span>`
              }
            </td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="muted">No payment requests yet.</td></tr>`;
    const topicsHtml = (data.top_topics || []).length
      ? (data.top_topics || [])
          .map((t) => `<span class="topic-chip">${escapeHtml(t.topic)} (${Number(t.count)})</span>`)
          .join("")
      : `<span class="muted">No prompts logged yet.</span>`;

    const usersRows = (data.users || []).length
      ? (data.users || [])
          .map(
            (u) => `
          <tr>
            <td><strong>${escapeHtml(u.display_name || "User")}</strong><div class="muted">${escapeHtml(u.email)}</div></td>
            <td>${escapeHtml(u.auth_provider || "password")}${u.is_admin ? " &middot; Admin" : ""}</td>
            <td>${Number(u.prompt_count || 0)}</td>
            <td>${Number(u.board_count || 0)}</td>
            <td>${Number(u.chat_count || 0)}</td>
            <td>${Number(u.memory_count || 0)}</td>
            <td class="muted">${u.last_login_at ? escapeHtml(u.last_login_at.slice(0, 16).replace("T", " ")) : "—"}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="muted">No registered users yet.</td></tr>`;

    const promptRows = (data.recent_prompts || []).length
      ? (data.recent_prompts || [])
          .map(
            (p) => `
          <tr>
            <td>${escapeHtml(p.user_email)}</td>
            <td><span class="memory-tag">${escapeHtml(p.kind)}</span></td>
            <td class="prompt-cell" title="${escapeHtml(p.prompt)}">${escapeHtml(p.prompt)}</td>
            <td>${p.succeeded ? (p.erc_errors === 0 && p.drc_errors === 0 ? "Verified" : "Built") : "Failed"}</td>
            <td class="muted">${escapeHtml((p.tags || []).slice(0, 3).join(", "))}</td>
            <td class="muted">${escapeHtml((p.created_at || "").slice(0, 16).replace("T", " "))}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">No prompts logged yet.</td></tr>`;

    box.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Total Users</div><div class="kpi-value">${Number(s.total_users || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Active (7d)</div><div class="kpi-value">${Number(s.active_users_7d || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Total Prompts</div><div class="kpi-value">${Number(s.total_prompts || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Boards Built</div><div class="kpi-value">${Number(s.total_boards || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Saved Chats</div><div class="kpi-value">${Number(s.total_chats || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Verified Rate</div><div class="kpi-value">${Number(s.verified_build_rate_pct || 0)}%</div></div>
        <div class="kpi-card"><div class="kpi-label">Self-Improve Traces</div><div class="kpi-value">${Number(si.verified_traces || 0)}</div></div>
      </div>

      <div class="analytics-section">
        <h4>Database Exports (CSV)</h4>
        <div class="topic-chips">
          <a class="btn btn-xs btn-ghost" href="/api/admin/export/users?fmt=csv" download>Export Users CSV</a>
          <a class="btn btn-xs btn-ghost" href="/api/admin/export/feedback?fmt=csv" download>Export Feedback CSV</a>
          <a class="btn btn-xs btn-ghost" href="/api/admin/export/boards?fmt=csv" download>Export Boards CSV</a>
          <a class="btn btn-xs btn-ghost" href="/api/admin/export/prompts?fmt=csv" download>Export Prompts CSV</a>
          <a class="btn btn-xs btn-ghost" href="/api/admin/export/payments?fmt=csv" download>Export Payments CSV</a>
        </div>
      </div>

      <div class="analytics-section">
        <h4>Feedback &amp; Contact Inbox (${feedbackMsgs.length})</h4>
        <div class="analytics-table-wrap">
          <table class="analytics-table">
            <thead><tr><th>From</th><th>Topic</th><th>Message</th><th>Email</th><th>Status</th><th>Date</th></tr></thead>
            <tbody>${fbRows}</tbody>
          </table>
        </div>
      </div>

      <div class="analytics-section">
        <h4>Payments &amp; Zelle Verification Queue</h4>
        <div class="analytics-table-wrap">
          <table class="analytics-table">
            <thead>
              <tr><th>Ref Code</th><th>User</th><th>Method</th><th>Amount</th><th>Sender / Note</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody>${paymentRows}</tbody>
          </table>
        </div>
      </div>

      <div class="analytics-section">
        <h4>What Users Are Building (Top Hardware Topics)</h4>
        <div class="topic-chips">${topicsHtml}</div>
      </div>

      <div class="analytics-section">
        <h4>Registered Users (${(data.users || []).length})</h4>
        <table class="analytics-table">
          <thead><tr><th>User</th><th>Provider</th><th>Prompts</th><th>Boards</th><th>Chats</th><th>Memories</th><th>Last Login</th></tr></thead>
          <tbody>${usersRows}</tbody>
        </table>
      </div>

      <div class="analytics-section">
        <h4>Recent Prompts (${(data.recent_prompts || []).length})</h4>
        <table class="analytics-table">
          <thead><tr><th>User</th><th>Mode</th><th>Prompt</th><th>Status</th><th>Topics</th><th>Time (UTC)</th></tr></thead>
          <tbody>${promptRows}</tbody>
        </table>
      </div>
    `;
    box.querySelectorAll(".btn-approve-pay").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.payid;
        btn.disabled = true;
        try {
          await apiFetch(`/api/admin/billing/payments/${encodeURIComponent(pid)}/approve`, { method: "POST" });
          loadOwnerAnalytics();
          refreshAuthState();
        } catch (err) {
          alert(err.message);
          btn.disabled = false;
        }
      });
    });
    box.querySelectorAll(".btn-reject-pay").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.dataset.payid;
        const reason = prompt("Optional rejection reason (e.g. transfer not found):", "");
        if (reason === null) return;
        btn.disabled = true;
        try {
          await apiFetch(`/api/admin/billing/payments/${encodeURIComponent(pid)}/reject`, {
            method: "POST",
            body: JSON.stringify({ reason }),
          });
          loadOwnerAnalytics();
        } catch (err) {
          alert(err.message);
          btn.disabled = false;
        }
      });
    });
  } catch (err) {
    box.innerHTML = `<p class="muted">${escapeHtml(err.message)}</p>`;
  }
}

async function refreshApiKeys() {
  const box = $("apikey-list");
  if (!box || !state.user?.authenticated) return;
  try {
    const data = await apiFetch("/api/auth/api-keys");
    const keys = data.api_keys || [];
    if (!keys.length) {
      box.innerHTML = `<div class="muted">No API keys yet. Create one to authenticate hosted <code>/mcp</code> clients.</div>`;
      return;
    }
    box.innerHTML = keys.map((k) => `
      <div class="part-row" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <div>
          <strong>${escapeHtml(k.name)}</strong> &middot; <code>${escapeHtml(k.key_prefix)}...</code>
          <div class="muted">${k.revoked_at ? "Revoked" : (k.last_used_at ? "Last used " + escapeHtml(k.last_used_at.slice(0, 16)) : "Unused")}</div>
        </div>
        ${k.revoked_at ? "" : `<button class="btn btn-xs" data-revoke-key="${escapeHtml(k.id)}">Revoke</button>`}
      </div>
    `).join("");
    box.querySelectorAll("[data-revoke-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await apiFetch(`/api/auth/api-keys/${encodeURIComponent(btn.dataset.revokeKey)}`, { method: "DELETE" });
        await refreshApiKeys();
      });
    });
  } catch (err) {
    box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
  }
}

/* ==================== SSE JOB RUNNER ==================== */

function setJobProgress(visible, pct = 0, msg = "") {
  const box = $("job-progress");
  if (!box) return;
  box.classList.toggle("hidden", !visible);
  if (visible) {
    $("job-progress-pct").textContent = `${Math.round(pct)}%`;
    $("job-progress-msg").textContent = msg || "Working...";
    $("job-progress-fill").style.width = `${Math.max(0, Math.min(100, pct))}%`;
  }
}

async function runJobWithSSE(submitUrl, bodyObj) {
  setJobProgress(true, 6, "Queued hardware job...");
  const queued = await apiFetch(submitUrl, {
    method: "POST",
    body: JSON.stringify(bodyObj),
  });
  return new Promise((resolve, reject) => {
    const es = new EventSource(queued.events_url);
    let settled = false;
    const finish = (fn, val) => {
      if (settled) return;
      settled = true;
      es.close();
      setJobProgress(false);
      fn(val);
    };
    es.addEventListener("progress", (ev) => {
      try {
        const d = JSON.parse(ev.data);
        setJobProgress(true, d.progress_pct ?? 15, d.message || d.stage || "Building...");
      } catch {}
    });
    es.addEventListener("completed", (ev) => {
      try {
        const d = JSON.parse(ev.data);
        setJobProgress(true, 100, "Done");
        finish(resolve, d.result);
      } catch (err) {
        finish(reject, err);
      }
    });
    es.addEventListener("failed", (ev) => {
      try {
        const d = JSON.parse(ev.data);
        finish(reject, new Error(d.error || "Background job failed."));
      } catch {
        finish(reject, new Error("Background job failed."));
      }
    });
    es.onerror = async () => {
      if (settled) return;
      try {
        const st = await apiFetch(queued.status_url);
        if (st.status === "completed") return finish(resolve, st.result);
        if (st.status === "failed") return finish(reject, new Error(st.error || "Background job failed."));
      } catch (err) {
        return finish(reject, err);
      }
    };
  });
}

async function refreshBoardList() {
  try {
    const data = await apiFetch("/api/boards");
    const sel = $("board-select");
    const cur = state.board?.board_id || "";
    sel.innerHTML = `<option value="">+ New Board</option>`;
    for (const b of data.boards || []) {
      const opt = document.createElement("option");
      opt.value = b.board_id;
      opt.textContent = `${b.project_name || b.board_id} (v${b.version}, ${b.component_count} parts)`;
      if (b.board_id === cur) opt.selected = true;
      sel.appendChild(opt);
    }
  } catch {}
}

function updateChatModeUI() {
  document.querySelectorAll("#chat-mode-switch .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.chatmode === state.chatMode);
  });
  const btn = $("btn-submit");
  const input = $("prompt-input");
  if (!state.busy && btn) {
    if (state.chatMode === "advisor") {
      btn.textContent = "Ask Advisor";
      if (input) input.placeholder = state.board
        ? "Ask about your board, trade-offs, or improvements..."
        : "Describe what you want to build (I'll recommend key choices)...";
    } else {
      btn.textContent = state.board ? "Edit Board" : "Build Board";
      if (input) input.placeholder = state.board
        ? "Describe an edit (e.g. Add a reset button and green LED)..."
        : "Describe your complete PCB to generate immediately...";
    }
  }
}

function setBusy(isBusy) {
  state.busy = isBusy;
  const btn = $("btn-submit");
  if (btn) {
    btn.disabled = isBusy;
    if (isBusy) btn.textContent = "Working...";
    else updateChatModeUI();
  }
  if ($("btn-reroute")) $("btn-reroute").disabled = isBusy || !state.board;
}

/* ==================== BOARD LOADING & INSPECTOR PANELS ==================== */

function loadBoard(payload, { preserveChat = false, preserveThread = false } = {}) {
  const prevBoardId = state.board?.board_id || null;
  state.board = payload;
  if (preserveThread && payload?.board_id && state.activeThreadId) {
    const activeChat = state.savedChats.find((c) => c.thread_id === state.activeThreadId);
    if (activeChat) activeChat.board_id = payload.board_id;
  } else if (!preserveChat && payload?.board_id && payload.board_id !== prevBoardId) {
    const activeChat = state.savedChats.find((c) => c.thread_id === state.activeThreadId);
    if (!activeChat || (activeChat.board_id && activeChat.board_id !== payload.board_id)) {
      const matchingChat = state.savedChats.find((c) => c.board_id === payload.board_id);
      state.activeThreadId = matchingChat ? matchingChat.thread_id : null;
      const sel = $("chat-select");
      if (sel) sel.value = state.activeThreadId || "";
      if ($("btn-delete-chat")) $("btn-delete-chat").disabled = !state.activeThreadId;
    }
  }
  state.highlightedNet = null;
  state.selectedCompRef = null;
  state.measurePts = [];
  state.zoom = 1.0;
  state.panX = 0;
  state.panY = 0;
  state.schZoom = 1.0;
  state.schPanX = 0;
  state.schPanY = 0;

  $("canvas-empty").classList.add("hidden");
  $("quick-edits").classList.remove("hidden");
  $("btn-reroute").disabled = false;
  $("comp-inspector")?.classList.add("hidden");

  renderStatusPills(payload);
  renderExports(payload);
  if (!preserveChat) renderChat(payload);
  renderCanvas();
  renderWhyPanel(payload);
  renderBomPanel(payload);
  renderDiffPanel(payload);
  renderHistoryPanel(payload);
  loadCostAndPrefab(payload.board_id);
  $("builder-code").textContent = payload.builder_code || "# No builder code saved.";
  const glb = $("dl-glb");
  if (glb) {
    glb.href = `/api/boards/${payload.board_id}/model.glb`;
    glb.classList.remove("disabled");
  }
  updateChatModeUI();
  refreshBoardList();
}

function renderStatusPills(b) {
  const erc = b.erc;
  const drc = b.drc;
  const ds = b.datasheet_report;
  const comps = b.ir?.components || [];
  const totalBom = comps.reduce((acc, c) => acc + (c.sourcing?.unit_price_usd || 0), 0);

  const pErc = $("pill-erc");
  if (erc) {
    pErc.innerHTML = `<span class="dot"></span>ERC: ${erc.error_count} err`;
    pErc.className = `pill ${erc.passed ? "pill-ok" : "pill-err"}`;
  } else {
    pErc.innerHTML = `<span class="dot"></span>ERC: —`;
    pErc.className = "pill pill-muted";
  }

  const pDrc = $("pill-drc");
  if (drc) {
    pDrc.innerHTML = `<span class="dot"></span>DRC: ${drc.error_count} err`;
    pDrc.className = `pill ${drc.passed ? "pill-ok" : "pill-warn"}`;
  } else {
    pDrc.innerHTML = `<span class="dot"></span>DRC: —`;
    pDrc.className = "pill pill-muted";
  }

  const pSpec = $("pill-spec");
  if (ds) {
    pSpec.innerHTML = `<span class="dot"></span>Spec: ${ds.error_count} err`;
    pSpec.className = `pill ${ds.passed ? "pill-ok" : "pill-err"}`;
  }

  const pBom = $("pill-bom");
  pBom.textContent = `BOM: ${comps.length} parts · $${totalBom.toFixed(2)}`;
  pBom.className = "pill pill-ok";
}

function renderExports(b) {
  const dl = b.downloads || {};
  const map = [
    ["dl-gerbers", dl.gerbers_zip],
    ["dl-bom", dl.bom_csv],
    ["dl-cpl", dl.cpl_csv],
    ["dl-pcb", dl.kicad_pcb],
    ["dl-sch", dl.kicad_sch],
  ];
  for (const [id, url] of map) {
    const el = $(id);
    if (!el) continue;
    if (url) {
      el.href = url;
      el.classList.remove("disabled");
    } else {
      el.href = "#";
      el.classList.add("disabled");
    }
  }
}

async function loadCostAndPrefab(boardId) {
  const costWrap = $("cost-summary-wrap");
  const prefabWrap = $("prefab-wrap");
  if (!boardId) return;

  if (costWrap) {
    costWrap.innerHTML = `<div class="card"><h4>JLCPCB Total Cost Estimate</h4><p class="muted">Calculating 5-board fab + assembly...</p></div>`;
    try {
      const c = await apiFetch(`/api/boards/${boardId}/cost?qty=5&include_assembly=true`);
      costWrap.innerHTML = `
        <div class="card">
          <h4>JLCPCB Estimate (${c.quantity} Boards &middot; ${c.layers}-Layer)</h4>
          <div class="cost-grid">
            <div class="cost-stat">
              <div class="cost-stat-label">Total (Fab + PCBA)</div>
              <div class="cost-stat-val">$${Number(c.estimated_total_usd || 0).toFixed(2)}</div>
            </div>
            <div class="cost-stat">
              <div class="cost-stat-label">Per Board</div>
              <div class="cost-stat-val">$${Number(c.estimated_per_board_usd || 0).toFixed(2)}</div>
            </div>
          </div>
          <p class="muted" style="margin-top:8px;font-size:11px;">
            PCB Fab: $${Number(c.pcb_fab_usd || 0).toFixed(2)} &middot;
            Parts (${c.quantity}x): $${Number(c.parts_total_usd || 0).toFixed(2)} &middot;
            Assembly + Feeder Fees: $${Number((c.smt_setup_usd || 0) + (c.smt_joints_usd || 0) + (c.extended_feeder_fees_usd || 0)).toFixed(2)}
            (${c.basic_part_types || 0} Basic, ${c.extended_part_types || 0} Extended)
          </p>
        </div>`;
    } catch {
      costWrap.innerHTML = "";
    }
  }

  if (prefabWrap) {
    prefabWrap.innerHTML = `<div class="card"><h4>Pre-Fab Sign-Off Checklist</h4><p class="muted">Running automated checks...</p></div>`;
    try {
      const pf = await apiFetch(`/api/boards/${boardId}/prefab-check`);
      const badgeCls = pf.ready_to_order ? "prefab-pass" : "prefab-fail";
      const badgeTxt = pf.ready_to_order ? "READY TO ORDER" : "NEEDS ATTENTION";
      const rows = (pf.checks || []).map((ch) => {
        const cls = ch.status === "pass" ? "prefab-pass" : ch.status === "warn" ? "prefab-warn" : "prefab-fail";
        return `<div class="prefab-item">
          <span class="prefab-badge ${cls}">${escapeHtml(ch.status)}</span>
          <div>
            <div class="decision-title">${escapeHtml(ch.title)}</div>
            <div class="decision-body">${escapeHtml(ch.detail)}</div>
          </div>
        </div>`;
      }).join("");
      prefabWrap.innerHTML = `
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
            <h4 style="margin:0;">JLCPCB Pre-Fab Sign-Off</h4>
            <span class="prefab-badge ${badgeCls}">${badgeTxt}</span>
          </div>
          <p class="muted" style="font-size:11.5px;margin-bottom:8px;">
            ${pf.passed_count} passed &middot; ${pf.warn_count} warnings &middot; ${pf.fail_count} failed
          </p>
          ${rows}
        </div>`;
    } catch (err) {
      prefabWrap.innerHTML = `<div class="card"><p class="muted">${escapeHtml(err.message)}</p></div>`;
    }
  }
}

/* ==================== CHAT & HARDWARE ADVISOR ==================== */

function appendChatMessage(role, text, metaLabel = "") {
  const feed = $("chat-feed");
  $("chat-empty")?.classList.add("hidden");
  const div = document.createElement("div");
  div.className = `msg msg-${role}`;
  div.innerHTML = `
    <div class="msg-meta">
      <span>${role === "user" ? "You" : "Circuiter Copilot"}</span>
      ${metaLabel ? `<span class="msg-badge">${escapeHtml(metaLabel)}</span>` : ""}
    </div>
    <div>${formatSimpleMarkdown(text)}</div>
  `;
  feed.appendChild(div);
  feed.scrollTop = feed.scrollHeight;
  return div;
}

function renderChat(b) {
  const feed = $("chat-feed");
  feed.innerHTML = "";
  for (const m of b.history || []) {
    appendChatMessage(m.role, m.text, m.mode || "");
  }
  feed.scrollTop = feed.scrollHeight;
}

function buildSynthesizedPrompt(basePrompt, questions, selections) {
  const chosen = [];
  for (const q of questions || []) {
    if (selections[q.id]) chosen.push(selections[q.id]);
  }
  if (!chosen.length) return basePrompt;
  const base = (basePrompt || "").trim();
  const suffix = chosen.join(", ");
  return base ? `${base} — ${suffix}` : suffix;
}

async function runAdvisorChat(message, { newBoard = false } = {}) {
  setBusy(true);
  const threadId = await ensureActiveThread(message);
  appendChatMessage("user", message, "Advisor");
  state.advisorHistory.push({ role: "user", text: message });

  const reviewedBoardId = newBoard ? null : (state.board?.board_id || null);
  try {
    const res = await apiFetch("/api/chat/advise", {
      method: "POST",
      body: JSON.stringify({
        message,
        board_id: reviewedBoardId,
        provider: $("provider-select").value,
        history: state.advisorHistory.slice(-10),
        thread_id: threadId,
      }),
    });
    refreshChatList();
    refreshMemory();

    state.advisorHistory.push({ role: "assistant", text: res.reply });
    renderAdvisorResponseCard({ ...res, board_id: reviewedBoardId }, message);

    $("chat-feed").scrollTop = $("chat-feed").scrollHeight;
  } catch (err) {
    appendChatMessage("assistant", `Advisor error: ${err.message}`, "Error");
  } finally {
    setBusy(false);
  }
}

function renderAdvisorResponseCard(res, message) {
  const msgEl = appendChatMessage("assistant", res.reply, res.mode === "edit" ? "Board Review" : "Hardware Plan");
  const localSelections = {};

  if (res.questions && res.questions.length) {
    const qWrap = document.createElement("div");
    qWrap.className = "advisor-questions";

    for (const q of res.questions) {
      const card = document.createElement("div");
      card.className = "adv-q-card";
      card.innerHTML = `
        <div class="adv-q-topic">${escapeHtml(q.topic)}</div>
        <div class="adv-q-text">${escapeHtml(q.question)}</div>
        ${q.why_it_matters ? `<div class="adv-q-why">${escapeHtml(q.why_it_matters)}</div>` : ""}
        <div class="adv-options"></div>
      `;
      const optWrap = card.querySelector(".adv-options");
      for (const opt of q.options || []) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `adv-opt-btn ${opt.recommended ? "selected" : ""}`;
        if (opt.recommended) localSelections[q.id] = opt.value;
        btn.innerHTML = `
          <div class="adv-opt-top">
            <span>${escapeHtml(opt.label)}</span>
            ${opt.recommended ? '<span class="rec-pill">Recommended</span>' : ""}
          </div>
          ${opt.reason ? `<div class="adv-opt-reason">${escapeHtml(opt.reason)}</div>` : ""}
        `;
        btn.addEventListener("click", () => {
          optWrap.querySelectorAll(".adv-opt-btn").forEach((b) => b.classList.remove("selected"));
          btn.classList.add("selected");
          localSelections[q.id] = opt.value;
          if (!res.ready_to_build) {
            state.advisorHistory = [];
            runAdvisorChat(`Design a safe low-voltage board with ${opt.value}`, { newBoard: true });
            return;
          }
          updatePreview(true);
        });
        optWrap.appendChild(btn);
      }
      qWrap.appendChild(card);
    }
    msgEl.appendChild(qWrap);
  }

  let currentPrompt = res.suggested_prompt || message;
  const baseSpec =
    res.mode === "edit"
      ? message
      : state.advisorHistory
          .filter((m) => m.role === "user")
          .map((m) => m.text.trim())
          .filter(Boolean)
          .join(". ");

  let updatePreview = () => {};
  if (res.ready_to_build) {
    const buildBox = document.createElement("div");
    buildBox.className = "adv-build-box";
    const previewEl = document.createElement("div");
    previewEl.className = "adv-build-preview";
    const actionsEl = document.createElement("div");
    actionsEl.className = "adv-build-actions";

    const ctaBtn = document.createElement("button");
    ctaBtn.type = "button";
    ctaBtn.className = "btn btn-sm btn-emerald";
    ctaBtn.textContent = res.mode === "edit" ? "Apply Recommended Edit" : "Build This Board";

    const editPromptBtn = document.createElement("button");
    editPromptBtn.type = "button";
    editPromptBtn.className = "btn btn-xs btn-ghost";
    editPromptBtn.textContent = "Edit Prompt";

    updatePreview = (userChangedSelection = false) => {
      if (!userChangedSelection && res.suggested_prompt) {
        currentPrompt = res.suggested_prompt;
      } else {
        currentPrompt = buildSynthesizedPrompt(baseSpec || message, res.questions, localSelections) || res.suggested_prompt || message;
      }
      previewEl.innerHTML = `<strong>Ready spec:</strong> ${escapeHtml(currentPrompt)}`;
    };
    updatePreview(false);

    const targetBoardId = res.board_id || (res.mode === "edit" ? state.board?.board_id || null : null);
    ctaBtn.addEventListener("click", async () => {
      if (res.mode === "edit") {
        if (targetBoardId && state.board?.board_id !== targetBoardId) {
          try {
            const targetBoard = await apiFetch(`/api/boards/${encodeURIComponent(targetBoardId)}`);
            loadBoard(targetBoard, { preserveChat: true, preserveThread: true });
          } catch {
            appendChatMessage("assistant", "The board this recommendation reviewed is no longer available.", "Error");
            return;
          }
        }
        if (state.board) {
          runEdit(currentPrompt, { forceStaged: true });
          return;
        }
      }
      runDesign(currentPrompt);
    });
    editPromptBtn.addEventListener("click", () => {
      state.chatMode = "build";
      state.forceNewDesign = res.mode === "design";
      updateChatModeUI();
      $("prompt-input").value = currentPrompt;
      $("prompt-input").focus();
    });

    actionsEl.appendChild(ctaBtn);
    actionsEl.appendChild(editPromptBtn);
    buildBox.appendChild(previewEl);
    buildBox.appendChild(actionsEl);
    msgEl.appendChild(buildBox);
  }
}

/* ==================== INSPECTOR PANELS ==================== */

function renderWhyPanel(b) {
  const ir = b.ir;
  const ds = b.datasheet_report;
  const rs = b.route_stats;
  let html = "";

  html += `<div class="card">
    <h4>${escapeHtml(ir.project_name)} (v${b.version})</h4>
    <p>${escapeHtml(ir.summary_simple)}</p>
    <p class="muted" style="font-size:11.5px;">Board: ${ir.board?.width_mm ?? 50} &times; ${ir.board?.height_mm ?? 35} mm &middot; ${ir.board?.layers ?? 2}-layer FR4` +
    (rs ? ` &middot; ${rs.segments_added} copper traces, ${rs.vias_added} vias` : "") +
    `</p>
  </div>`;

  if (ir.power_rails && ir.power_rails.length) {
    html += `<div class="card"><h4>Power Architecture</h4>`;
    for (const r of ir.power_rails) {
      html += `<div class="decision-item"><div class="decision-title">${escapeHtml(r.net_name)} (${r.voltage_v}V, up to ${r.max_current_ma}mA)</div>` +
        `<div class="decision-body">Source: ${escapeHtml(r.source_ref || "input")}${r.notes ? " — " + escapeHtml(r.notes) : ""}</div></div>`;
    }
    html += `</div>`;
  }

  if (ir.decisions && ir.decisions.length) {
    html += `<div class="card"><h4>Why These Choices Were Made</h4>`;
    for (const d of ir.decisions) {
      html += `<div class="decision-item"><div class="decision-title">${escapeHtml(d.topic)}</div>` +
        `<div class="decision-body"><strong>${escapeHtml(d.choice)}</strong>${d.why_simple ? " — " + escapeHtml(d.why_simple) : ""}` +
        `${d.tradeoffs ? `<div class="muted">Trade-off: ${escapeHtml(d.tradeoffs)}</div>` : ""}` +
        `${d.datasheet_ref ? `<div class="finding-ref">Ref: ${escapeHtml(d.datasheet_ref)}</div>` : ""}</div></div>`;
    }
    html += `</div>`;
  }

  if (ds) {
    html += `<div class="card"><h4>Datasheet &amp; Electrical Checks</h4>`;
    if (!ds.findings || ds.findings.length === 0) {
      html += `<p style="color:#6ee7b7;">All datasheet &amp; electrical rules passed (0 errors, 0 warnings).</p>`;
    } else {
      for (const f of ds.findings) {
        html += `<div class="finding finding-${escapeHtml(f.severity)}">
          <div><strong>[${escapeHtml(f.rule_id)}]</strong> ${escapeHtml(f.title)}</div>
          <div class="decision-body">${escapeHtml(f.message_simple)}</div>
          ${f.datasheet_ref ? `<div class="finding-ref">Ref: ${escapeHtml(f.datasheet_ref)}</div>` : ""}
        </div>`;
      }
    }
    html += `</div>`;
  }

  $("tab-why").innerHTML = html;
}

function renderBomPanel(b) {
  const comps = b.ir?.components || [];
  let rows = "";
  let total = 0;
  for (const c of comps) {
    const src = c.sourcing || {};
    const price = src.unit_price_usd || 0;
    total += price;
    const badge = src.jlcpcb_basic
      ? `<span class="badge-basic">Basic</span>`
      : `<span class="badge-ext">Ext</span>`;
    rows += `<tr class="clickable-row" data-select-comp="${escapeHtml(c.ref)}">
      <td><strong style="font-family:var(--font-mono);">${escapeHtml(c.ref)}</strong></td>
      <td>${escapeHtml(c.value || c.name)}<br/><span class="muted" style="font-size:10.5px;">${escapeHtml(c.footprint)}</span></td>
      <td>${escapeHtml(src.lcsc_part || "—")} ${badge}</td>
      <td style="font-family:var(--font-mono);">$${price.toFixed(3)}</td>
    </tr>`;
  }
  $("bom-table-wrap").innerHTML = `
    <table class="data-table">
      <thead><tr><th>Ref</th><th>Part / Package</th><th>LCSC</th><th>Unit</th></tr></thead>
      <tbody>${rows}</tbody>
      <tfoot><tr><td colspan="3"><strong>1-Board Parts Subtotal</strong></td><td style="font-family:var(--font-mono);"><strong>$${total.toFixed(2)}</strong></td></tr></tfoot>
    </table>
  `;
  $("bom-table-wrap").querySelectorAll("[data-select-comp]").forEach((tr) => {
    tr.addEventListener("click", () => selectComponent(tr.dataset.selectComp));
  });
}

function renderDiffPanel(b) {
  const pending = b.pending_edit;
  const d = pending ? pending.diff : b.diff;
  if (!d) {
    $("tab-diff").innerHTML = `<p class="muted">No edits yet on this board. Use the chat or quick-edit buttons on the left to modify the board and inspect a PR-style Hardware Diff.</p>`;
    return;
  }
  let html = "";
  if (pending) {
    html += `<div class="card" style="border-color:var(--amber);">
      <h4>Pending Staged Edit (Preview v${pending.next_version})</h4>
      <p class="muted">${escapeHtml(pending.instruction || "")}</p>
      <div style="display:flex;gap:8px;margin-top:8px;">
        <button class="btn btn-sm btn-emerald" id="btn-accept-diff">Accept Changes</button>
        <button class="btn btn-sm btn-ghost" id="btn-reject-diff">Reject</button>
      </div>
    </div>`;
  }
  const fromVer = pending ? b.version : b.version - 1;
  const toVer = pending ? pending.next_version : b.version;
  html += `<div class="card">
    <h4>Hardware Diff (v${fromVer} &rarr; v${toVer})</h4>
    <p>BOM Cost Delta: <strong>${d.bom_cost_delta_usd >= 0 ? "+" : ""}$${Number(d.bom_cost_delta_usd || 0).toFixed(3)}</strong>
    ($${Number(d.bom_cost_before_usd || 0).toFixed(2)} &rarr; $${Number(d.bom_cost_after_usd || 0).toFixed(2)})</p>
  </div>`;

  if (d.component_changes && d.component_changes.length) {
    html += `<div class="card"><h4>Component Changes</h4>`;
    for (const c of d.component_changes) {
      const cls = c.change_type === "added" ? "diff-added" : c.change_type === "removed" ? "diff-removed" : "diff-modified";
      const sym = c.change_type === "added" ? "+" : c.change_type === "removed" ? "-" : "~";
      html += `<div class="decision-item ${cls}"><strong>${sym} ${escapeHtml(c.ref)}</strong> ${escapeHtml(c.after_summary || c.before_summary || "")}</div>`;
    }
    html += `</div>`;
  }

  if (d.net_changes && d.net_changes.length) {
    html += `<div class="card"><h4>Net Changes</h4>`;
    for (const n of d.net_changes) {
      const cls = n.change_type === "added" ? "diff-added" : n.change_type === "removed" ? "diff-removed" : "diff-modified";
      html += `<div class="decision-item ${cls}"><strong>${escapeHtml(n.net_name)}</strong> (${escapeHtml(n.change_type)})</div>`;
    }
    html += `</div>`;
  }

  if (d.risk_flags && d.risk_flags.length) {
    html += `<div class="card"><h4>Electrical Risk Flags</h4>`;
    for (const r of d.risk_flags) {
      html += `<div class="finding finding-warning">${escapeHtml(r)}</div>`;
    }
    html += `</div>`;
  }

  $("tab-diff").innerHTML = html;
  $("btn-accept-diff")?.addEventListener("click", acceptPendingDiff);
  $("btn-reject-diff")?.addEventListener("click", rejectPendingDiff);
}

function renderHistoryPanel(b) {
  const wrap = $("tab-history");
  if (!wrap) return;
  const versions = [...(b.versions || [])].reverse();
  if (!versions.length) {
    wrap.innerHTML = `<p class="muted">No version snapshots saved yet.</p>`;
    return;
  }
  wrap.innerHTML = versions.map((v) => {
    const isCurrent = Number(v.version) === Number(b.version);
    return `<div class="card" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
      <div>
        <strong>v${escapeHtml(v.version)}</strong> ${isCurrent ? '<span class="badge-basic">Current</span>' : ""}
        <div class="decision-body">${escapeHtml(v.label || "Snapshot")}</div>
        <div class="muted" style="font-size:11px;">${Number(v.component_count || 0)} parts &middot; ${Number(v.net_count || 0)} nets</div>
      </div>
      ${isCurrent ? "" : `<button class="btn btn-xs" data-restore-ver="${escapeHtml(v.version)}">Restore</button>`}
    </div>`;
  }).join("");
  wrap.querySelectorAll("[data-restore-ver]").forEach((btn) => {
    btn.addEventListener("click", () => restoreVersion(Number(btn.dataset.restoreVer)));
  });
}

/* ==================== COMPONENT CLASSIFIER & ARTWORK HELPERS ==================== */

function classifyComponent(c) {
  const ref = (c.ref || "").toUpperCase();
  const txt = `${c.name || ""} ${c.value || ""} ${c.footprint || ""} ${c.category || ""}`.toLowerCase();
  if (ref.startsWith("R") && !ref.startsWith("REG")) return "resistor";
  if (ref.startsWith("C") && !ref.startsWith("CON")) return "capacitor";
  if (ref.startsWith("D") || txt.includes("led")) return "led";
  if (ref.startsWith("SW") || txt.includes("button") || txt.includes("switch") || txt.includes("tact")) return "switch";
  if (txt.includes("usb") || txt.includes("type-c") || txt.includes("usbc")) return "usbc";
  if (ref.startsWith("J") || txt.includes("header") || txt.includes("qwiic") || txt.includes("jst") || txt.includes("oled")) return "connector";
  if (ref.startsWith("Q") || txt.includes("mosfet")) return "mosfet";
  return "ic";
}

function detectLedColor(c) {
  const txt = `${c.name || ""} ${c.value || ""} ${c.role_simple || ""}`.toLowerCase();
  if (txt.includes("red") || txt.includes("alert") || txt.includes("error")) return { fill: "#ef4444", glow: "#fca5a5" };
  if (txt.includes("blue")) return { fill: "#3b82f6", glow: "#93c5fd" };
  if (txt.includes("amber") || txt.includes("yellow") || txt.includes("orange")) return { fill: "#f59e0b", glow: "#fde047" };
  if (txt.includes("white")) return { fill: "#e2e8f0", glow: "#ffffff" };
  return { fill: "#22c55e", glow: "#86efac" };
}

/* ==================== CROSS-PROBING & FLOATING PINOUT INSPECTOR ==================== */

function selectComponent(ref) {
  if (!state.board) return;
  state.selectedCompRef = state.selectedCompRef === ref ? null : ref;
  renderCanvas();
  renderComponentInspector();
}

function renderComponentInspector() {
  const box = $("comp-inspector");
  if (!box || !state.board || !state.selectedCompRef) {
    box?.classList.add("hidden");
    return;
  }
  const irComp = (state.board.ir?.components || []).find((c) => c.ref === state.selectedCompRef);
  const geomComp = (state.board.pcb_geometry?.components || []).find((c) => c.ref === state.selectedCompRef);
  if (!irComp && !geomComp) {
    box.classList.add("hidden");
    return;
  }

  // Build pin -> net lookup from IR nets
  const pinNet = {};
  for (const n of state.board.ir?.nets || []) {
    for (const ep of n.endpoints || []) {
      if (ep.ref === state.selectedCompRef) pinNet[String(ep.pin)] = n.name;
    }
  }

  const pins = irComp?.pins?.length
    ? irComp.pins.map((p) => ({ num: p.number, name: p.name, net: pinNet[String(p.number)] || "NC" }))
    : (geomComp?.pads || []).map((p) => ({ num: p.number, name: p.pin_name || "", net: p.net || "NC" }));

  const pinRows = pins.slice(0, 20).map((p) => `
    <tr>
      <td><strong>${escapeHtml(p.num)}</strong></td>
      <td>${escapeHtml(p.name || "—")}</td>
      <td><span class="comp-pin-net" data-jump-net="${escapeHtml(p.net)}">${escapeHtml(p.net)}</span></td>
    </tr>
  `).join("");

  const crossTarget = state.canvasMode === "schematic" ? "pcb" : "schematic";
  const crossLabel = state.canvasMode === "schematic" ? "Show on PCB" : "Show in Schematic";

  box.innerHTML = `
    <div class="comp-card-header">
      <div>
        <span class="comp-card-ref">${escapeHtml(state.selectedCompRef)}</span>
        <span class="comp-card-val">${escapeHtml(irComp?.value || geomComp?.value || "")}</span>
      </div>
      <button class="btn btn-xs btn-ghost" id="btn-close-comp-card">&times;</button>
    </div>
    <div class="comp-card-meta">
      ${escapeHtml(irComp?.footprint || geomComp?.footprint || "")}
      ${irComp?.sourcing?.lcsc_part ? ` &middot; <code>${escapeHtml(irComp.sourcing.lcsc_part)}</code>` : ""}
    </div>
    ${irComp?.role_simple ? `<div style="color:var(--text-2);margin-bottom:8px;line-height:1.4;">${escapeHtml(irComp.role_simple)}</div>` : ""}
    ${pins.length ? `
      <table class="comp-pin-table">
        <thead><tr><th>Pin</th><th>Name</th><th>Net</th></tr></thead>
        <tbody>${pinRows}</tbody>
      </table>` : ""}
    <div style="display:flex;gap:6px;flex-wrap:wrap;">
      ${state.canvasMode !== "split" ? `<button class="btn btn-xs btn-primary" id="btn-cross-probe">${crossLabel}</button>` : ""}
      <button class="btn btn-xs btn-ghost" id="btn-open-split">Split View</button>
    </div>
  `;
  box.classList.remove("hidden");

  $("btn-close-comp-card")?.addEventListener("click", () => {
    state.selectedCompRef = null;
    box.classList.add("hidden");
    renderCanvas();
  });
  $("btn-cross-probe")?.addEventListener("click", () => switchCanvasMode(crossTarget));
  $("btn-open-split")?.addEventListener("click", () => switchCanvasMode("split"));
  box.querySelectorAll("[data-jump-net]").forEach((el) => {
    el.addEventListener("click", () => {
      const net = el.dataset.jumpNet;
      if (net && net !== "NC") {
        state.highlightedNet = net;
        renderCanvas();
      }
    });
  });
}

/* ==================== CANVAS ORCHESTRATION ==================== */

function switchCanvasMode(mode) {
  state.canvasMode = mode;
  document.querySelectorAll(".view-tabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.canvas === mode);
  });
  const showPcbTools = mode === "pcb" || mode === "split";
  $("layer-toggles")?.classList.toggle("hidden", !showPcbTools);
  $("controls-3d")?.classList.toggle("hidden", mode !== "3d");
  renderCanvas();
  renderComponentInspector();
}

function renderCanvas() {
  if (!state.board) return;
  const svg = $("pcb-svg");
  const splitStage = $("split-stage");
  const wrap3d = $("preview-3d-wrap");

  svg.classList.toggle("measure-cursor", state.measureMode && state.canvasMode === "pcb");

  if (state.canvasMode === "3d") {
    svg.classList.add("hidden");
    splitStage.classList.add("hidden");
    wrap3d.classList.remove("hidden");
    $("preview-3d-img").src = `/api/boards/${state.board.board_id}/render3d?side=${state.side3d}&v=${state.board.version}&t=${Date.now()}`;
    return;
  }

  wrap3d.classList.add("hidden");

  if (state.canvasMode === "split") {
    svg.classList.add("hidden");
    splitStage.classList.remove("hidden");
    renderSchematicSvg(state.board.ir, $("split-sch-svg"));
    renderPcbSvg(state.board.pcb_geometry, $("split-pcb-svg"));
    updateNetBanner();
    return;
  }

  splitStage.classList.add("hidden");
  svg.classList.remove("hidden");

  if (state.canvasMode === "pcb") {
    renderPcbSvg(state.board.pcb_geometry, svg);
  } else {
    renderSchematicSvg(state.board.ir, svg);
  }
  updateNetBanner();
}

/* ==================== PHOTOREALISTIC 2D PCB RENDERER ==================== */

function renderPcbSvg(geom, svgEl) {
  const svg = svgEl || $("pcb-svg");
  const W = geom.board_width_mm || 50;
  const H = geom.board_height_mm || 35;
  const pad = 7.5;
  const showFcu = $("lyr-fcu").checked;
  const showBcu = $("lyr-bcu").checked;
  const showPads = $("lyr-pads").checked;
  const showPins = $("lyr-pins") ? $("lyr-pins").checked : true;
  const showSilk = $("lyr-silk").checked;
  const hl = state.highlightedNet;
  const sel = state.selectedCompRef;

  const vw = (W + pad * 2) / state.zoom;
  const vh = (H + pad * 2) / state.zoom;
  const vx = -pad + ((W + pad * 2) - vw) / 2 - state.panX;
  const vy = -pad + ((H + pad * 2) - vh) / 2 - state.panY;
  svg.setAttribute("viewBox", `${vx} ${vy} ${vw} ${vh}`);

  let content = `
    <defs>
      <linearGradient id="pcb-mask" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#0f4734" />
        <stop offset="50%" stop-color="#0b3628" />
        <stop offset="100%" stop-color="#07261c" />
      </linearGradient>
      <linearGradient id="ic-body" x1="0%" y1="0%" x2="0%" y2="100%">
        <stop offset="0%" stop-color="#272c38" />
        <stop offset="100%" stop-color="#141821" />
      </linearGradient>
      <linearGradient id="metal-shell" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#cbd5e1" />
        <stop offset="50%" stop-color="#94a3b8" />
        <stop offset="100%" stop-color="#64748b" />
      </linearGradient>
      <pattern id="pour-hatch" width="1.6" height="1.6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2="1.6" stroke="rgba(56,189,248,0.16)" stroke-width="0.25" />
      </pattern>
      <filter id="board-shadow" x="-8%" y="-8%" width="116%" height="116%">
        <feDropShadow dx="0" dy="1.2" stdDeviation="1.4" flood-color="#000" flood-opacity="0.6" />
      </filter>
    </defs>
  `;

  // Board substrate with realistic matte-green FR4 soldermask + Edge.Cuts gold border
  content += `<rect x="0" y="0" width="${W}" height="${H}" rx="1.5" fill="url(#pcb-mask)" stroke="#facc15" stroke-width="0.32" filter="url(#board-shadow)" />`;

  // Subtle 5mm internal coordinate grid on the board
  for (let gx = 5; gx < W; gx += 5) {
    content += `<line x1="${gx}" y1="0" x2="${gx}" y2="${H}" stroke="rgba(255,255,255,0.04)" stroke-width="0.08" pointer-events="none" />`;
  }
  for (let gy = 5; gy < H; gy += 5) {
    content += `<line x1="0" y1="${gy}" x2="${W}" y2="${gy}" stroke="rgba(255,255,255,0.04)" stroke-width="0.08" pointer-events="none" />`;
  }

  // Engineering board dimension callouts (width & height in mm)
  content += `
    <g pointer-events="none" opacity="0.72">
      <line x1="0" y1="${-2.4}" x2="${W}" y2="${-2.4}" stroke="#64748b" stroke-width="0.16" />
      <line x1="0" y1="${-3.2}" x2="0" y2="${-1.5}" stroke="#64748b" stroke-width="0.16" />
      <line x1="${W}" y1="${-3.2}" x2="${W}" y2="${-1.5}" stroke="#64748b" stroke-width="0.16" />
      <text x="${W / 2}" y="${-3.1}" text-anchor="middle" fill="#94a3b8" font-size="1.75" font-family="JetBrains Mono, monospace" font-weight="600">${W.toFixed(1)} mm</text>
      <line x1="${-2.4}" y1="0" x2="${-2.4}" y2="${H}" stroke="#64748b" stroke-width="0.16" />
      <line x1="${-3.2}" y1="0" x2="${-1.5}" y2="0" stroke="#64748b" stroke-width="0.16" />
      <line x1="${-3.2}" y1="${H}" x2="${-1.5}" y2="${H}" stroke="#64748b" stroke-width="0.16" />
      <text x="${-3.3}" y="${H / 2}" text-anchor="middle" fill="#94a3b8" font-size="1.75" font-family="JetBrains Mono, monospace" font-weight="600" transform="rotate(-90 ${-3.3} ${H / 2})">${H.toFixed(1)} mm</text>
    </g>
  `;

  // Copper Pour Zones
  if ((geom.copper_pours || []).length && (showFcu || showBcu)) {
    content += `<rect x="0.8" y="0.8" width="${W - 1.6}" height="${H - 1.6}" rx="1.0" fill="url(#pour-hatch)" stroke="rgba(56,189,248,0.22)" stroke-width="0.12" stroke-dasharray="0.8 0.6" pointer-events="none" />`;
  }

  // Copper traces (B.Cu underneath, F.Cu on top)
  const layers = [];
  if (showBcu) layers.push({ name: "B.Cu", color: "#60a5fa" });
  if (showFcu) layers.push({ name: "F.Cu", color: "#f87171" });

  for (const lyr of layers) {
    for (const s of geom.segments || []) {
      if (s.layer !== lyr.name) continue;
      const isHl = hl && s.net === hl;
      const dim = hl && !isHl;
      const stroke = isHl ? "#fef08a" : lyr.color;
      const w = Math.max(s.width_mm || 0.25, 0.3) * (isHl ? 1.45 : 1);
      content += `<line x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" opacity="${dim ? 0.16 : 0.9}" data-net="${escapeHtml(s.net)}" class="clickable-net" />`;
    }
  }

  // Vias
  for (const v of geom.vias || []) {
    const isHl = hl && v.net === hl;
    const dim = hl && !isHl;
    content += `<g opacity="${dim ? 0.2 : 1}" data-net="${escapeHtml(v.net)}" class="clickable-net">
      <circle cx="${v.x}" cy="${v.y}" r="${v.size_mm / 2}" fill="${isHl ? "#fef08a" : "#e2e8f0"}" stroke="#334155" stroke-width="0.08" />
      <circle cx="${v.x}" cy="${v.y}" r="${v.drill_mm / 2}" fill="#080a0f" />
    </g>`;
  }

  // Mounting Holes (with plated ring + silkscreen crosshairs + M3 badge)
  for (const h of geom.mounting_holes || []) {
    const hx = Number(h.x_mm);
    const hy = Number(h.y_mm);
    const dr = Number(h.hole_diameter_mm || 3.2) / 2;
    const outer = Number(h.pad_diameter_mm || (dr * 2 + 1.6)) / 2;
    content += `<g pointer-events="none">
      <circle cx="${hx}" cy="${hy}" r="${outer}" fill="rgba(250,204,21,0.22)" stroke="#eab308" stroke-width="0.18" />
      <circle cx="${hx}" cy="${hy}" r="${dr}" fill="#080a0f" stroke="#94a3b8" stroke-width="0.12" />
      <line x1="${hx - outer - 0.5}" y1="${hy}" x2="${hx + outer + 0.5}" y2="${hy}" stroke="rgba(241,245,249,0.4)" stroke-width="0.09" />
      <line x1="${hx}" y1="${hy - outer - 0.5}" x2="${hx}" y2="${hy + outer + 0.5}" stroke="rgba(241,245,249,0.4)" stroke-width="0.09" />
    </g>`;
  }

  // Components with realistic artwork, Pin-1 indicators, ENIG pads, and crisp Pin #/Name markings
  for (const c of geom.components || []) {
    const kind = classifyComponent(c);
    const isSel = sel && sel === c.ref;
    let minX = c.x_mm - 1.8, maxX = c.x_mm + 1.8, minY = c.y_mm - 1.2, maxY = c.y_mm + 1.2;
    if (c.pads && c.pads.length) {
      minX = Math.min(...c.pads.map((p) => p.x_mm - p.width_mm / 2)) - 0.45;
      maxX = Math.max(...c.pads.map((p) => p.x_mm + p.width_mm / 2)) + 0.45;
      minY = Math.min(...c.pads.map((p) => p.y_mm - p.height_mm / 2)) - 0.45;
      maxY = Math.max(...c.pads.map((p) => p.y_mm + p.height_mm / 2)) + 0.45;
    }
    const bw = maxX - minX;
    const bh = maxY - minY;
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;

    content += `<g data-comp="${escapeHtml(c.ref)}" class="hover-comp" style="cursor:pointer;">`;

    // Selection glow ring
    if (isSel) {
      content += `<rect x="${minX - 0.6}" y="${minY - 0.6}" width="${bw + 1.2}" height="${bh + 1.2}" rx="0.6" fill="rgba(99,102,241,0.16)" stroke="#818cf8" stroke-width="0.32" stroke-dasharray="0.9 0.45" />`;
    }

    // Realistic Component Body Artwork
    if (showSilk) {
      if (kind === "ic") {
        // Matte black IC package with Pin-1 notch & crisp laser-marked value
        const inset = Math.min(bw, bh) > 4 ? 0.65 : 0.25;
        const ix = minX + inset, iy = minY + inset, iw = Math.max(1.2, bw - inset * 2), ih = Math.max(1.2, bh - inset * 2);
        content += `<rect x="${minX}" y="${minY}" width="${bw}" height="${bh}" rx="0.3" fill="none" stroke="rgba(241,245,249,0.55)" stroke-width="0.14" />`;
        content += `<rect x="${ix}" y="${iy}" width="${iw}" height="${ih}" rx="0.35" fill="url(#ic-body)" stroke="#475569" stroke-width="0.14" />`;
        // Pin-1 white dot
        content += `<circle cx="${ix + Math.min(0.9, iw * 0.2)}" cy="${iy + Math.min(0.9, ih * 0.2)}" r="${Math.min(0.32, iw * 0.08)}" fill="#f8fafc" opacity="0.9" />`;
        // Laser-marked IC part name inside body
        if (iw >= 2.6 && ih >= 2.0) {
          const shortVal = (c.value || c.name || c.ref).slice(0, 12);
          content += `<text x="${cx}" y="${cy + 0.35}" text-anchor="middle" fill="#cbd5e1" font-size="${Math.min(1.25, iw / (shortVal.length * 0.72 + 1))}" font-weight="600" font-family="JetBrains Mono, monospace" pointer-events="none">${escapeHtml(shortVal)}</text>`;
        }
      } else if (kind === "usbc") {
        // Brushed metallic USB-C receptacle shell
        content += `<rect x="${minX}" y="${minY}" width="${bw}" height="${bh}" rx="0.45" fill="url(#metal-shell)" stroke="#f1f5f9" stroke-width="0.18" />`;
        content += `<rect x="${minX + bw * 0.14}" y="${minY + bh * 0.22}" width="${bw * 0.72}" height="${bh * 0.56}" rx="0.3" fill="#1e293b" stroke="#475569" stroke-width="0.1" />`;
        content += `<text x="${cx}" y="${cy + 0.4}" text-anchor="middle" fill="#f8fafc" font-size="1.15" font-weight="700" font-family="Inter, sans-serif" pointer-events="none">USB-C</text>`;
      } else if (kind === "resistor") {
        // SMD Resistor body with silver terminals
        content += `<rect x="${minX + 0.25}" y="${minY + 0.25}" width="${Math.max(0.8, bw - 0.5)}" height="${Math.max(0.6, bh - 0.5)}" rx="0.18" fill="#111827" stroke="#94a3b8" stroke-width="0.14" />`;
        if (bw >= 2.2) {
          content += `<text x="${cx}" y="${cy + 0.28}" text-anchor="middle" fill="#e2e8f0" font-size="0.82" font-weight="700" font-family="JetBrains Mono, monospace" pointer-events="none">${escapeHtml((c.value || "").slice(0, 6))}</text>`;
        }
      } else if (kind === "capacitor") {
        // Warm tan MLCC ceramic body
        content += `<rect x="${minX + 0.25}" y="${minY + 0.25}" width="${Math.max(0.8, bw - 0.5)}" height="${Math.max(0.6, bh - 0.5)}" rx="0.2" fill="#92623a" stroke="#d6b48c" stroke-width="0.14" />`;
      } else if (kind === "led") {
        // Colored LED dome with cathode bar
        const lc = detectLedColor(c);
        content += `<rect x="${minX + 0.2}" y="${minY + 0.2}" width="${Math.max(0.9, bw - 0.4)}" height="${Math.max(0.7, bh - 0.4)}" rx="0.22" fill="#f8fafc" stroke="#94a3b8" stroke-width="0.12" />`;
        content += `<circle cx="${cx}" cy="${cy}" r="${Math.min(bw, bh) * 0.28}" fill="${lc.fill}" stroke="${lc.glow}" stroke-width="0.15" />`;
        content += `<line x1="${maxX - 0.35}" y1="${minY + 0.2}" x2="${maxX - 0.35}" y2="${maxY - 0.2}" stroke="#10b981" stroke-width="0.22" />`;
      } else if (kind === "switch") {
        // Tactile push button with circular actuator
        content += `<rect x="${minX + 0.2}" y="${minY + 0.2}" width="${bw - 0.4}" height="${bh - 0.4}" rx="0.35" fill="#cbd5e1" stroke="#475569" stroke-width="0.16" />`;
        content += `<circle cx="${cx}" cy="${cy}" r="${Math.min(bw, bh) * 0.27}" fill="#1e293b" stroke="#64748b" stroke-width="0.18" />`;
      } else if (kind === "connector") {
        // Dark shrouded pin header housing
        content += `<rect x="${minX}" y="${minY}" width="${bw}" height="${bh}" rx="0.3" fill="#181c26" stroke="#cbd5e1" stroke-width="0.18" />`;
      } else {
        content += `<rect x="${minX}" y="${minY}" width="${bw}" height="${bh}" rx="0.3" fill="rgba(20, 25, 37, 0.85)" stroke="#cbd5e1" stroke-width="0.15" />`;
      }
    }

    // Pads (ENIG Gold + Plated Drill + Pin # / Pin Name Labels)
    if (showPads) {
      for (const p of c.pads || []) {
        const isHl = hl && p.net === hl;
        const dim = hl && !isHl;
        const isPin1 = String(p.number) === "1" || String(p.number).toUpperCase() === "A1";
        const fill = p.type === "np_thru_hole" ? "#080a0f" : isHl ? "#fef08a" : "#facc15";
        const rx = p.shape === "circle" ? p.width_mm / 2 : (isPin1 ? 0.05 : 0.14);
        content += `<rect x="${p.x_mm - p.width_mm / 2}" y="${p.y_mm - p.height_mm / 2}" width="${p.width_mm}" height="${p.height_mm}" rx="${rx}" fill="${fill}" stroke="${isPin1 ? "#ffffff" : "#92400e"}" stroke-width="${isPin1 ? 0.12 : 0.07}" opacity="${dim ? 0.22 : 0.98}" data-net="${escapeHtml(p.net)}" data-comp="${escapeHtml(c.ref)}" class="clickable-net hover-comp" />`;
        if (p.drill_mm) {
          content += `<circle cx="${p.x_mm}" cy="${p.y_mm}" r="${p.drill_mm / 2}" fill="#080a0f" pointer-events="none" />`;
        }
        // Crisp Pin Number / Pin Name markings!
        if (showPins && p.type !== "np_thru_hole") {
          const label = p.pin_name && p.pin_name.length <= 5 ? p.pin_name : p.number;
          const fontSize = Math.max(0.45, Math.min(0.85, Math.min(p.width_mm, p.height_mm) * 0.62));
          if (p.drill_mm) {
            // For through-hole pads, place pin label cleanly just outside pad
            const ly = p.y_mm - p.height_mm / 2 - 0.35;
            content += `<text x="${p.x_mm}" y="${ly}" text-anchor="middle" fill="#67e8f9" font-size="0.82" font-weight="700" font-family="JetBrains Mono, monospace" pointer-events="none">${escapeHtml(label)}</text>`;
          } else {
            content += `<text x="${p.x_mm}" y="${p.y_mm + fontSize * 0.35}" text-anchor="middle" fill="#090b10" font-size="${fontSize}" font-weight="800" font-family="JetBrains Mono, monospace" pointer-events="none">${escapeHtml(p.number)}</text>`;
          }
        }
      }
    }

    // Crisp Silkscreen Reference Designator (compact for passives to prevent overlap)
    if (showSilk) {
      const isPassive = kind === "resistor" || kind === "capacitor" || kind === "led";
      const refY = minY - (isPassive ? 0.42 : 0.62);
      const showVal = c.value && !isPassive && kind !== "ic" && kind !== "usbc" && bw >= 4.0;
      const silkText = showVal ? `${c.ref} (${c.value.slice(0, 8)})` : c.ref;
      const silkSize = isPassive ? 1.02 : 1.38;
      content += `<text x="${cx}" y="${refY}" text-anchor="middle" fill="${isSel ? "#a5b4fc" : "#f8fafc"}" font-size="${silkSize}" font-weight="700" font-family="JetBrains Mono, monospace" stroke="#080a0f" stroke-width="0.28" paint-order="stroke" pointer-events="none">${escapeHtml(silkText)}</text>`;
    }

    content += `</g>`;
  }

  // Board Silkscreen Text Labels
  if (showSilk) {
    for (const s of geom.silkscreen_labels || []) {
      content += `<text x="${s.x_mm}" y="${s.y_mm}" text-anchor="middle" fill="#f1f5f9" font-size="${s.size_mm || 1.4}" font-weight="700" font-family="Inter, sans-serif" pointer-events="none">${escapeHtml(s.text)}</text>`;
    }
  }

  // Ruler Measurement Overlay (mm)
  if (state.measurePts.length > 0) {
    const p1 = state.measurePts[0];
    content += `<circle cx="${p1.x}" cy="${p1.y}" r="0.55" fill="#f59e0b" stroke="#fff" stroke-width="0.15" pointer-events="none" />`;
    if (state.measurePts.length === 2) {
      const p2 = state.measurePts[1];
      const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      const mx = (p1.x + p2.x) / 2;
      const my = (p1.y + p2.y) / 2;
      content += `
        <line x1="${p1.x}" y1="${p1.y}" x2="${p2.x}" y2="${p2.y}" stroke="#f59e0b" stroke-width="0.28" stroke-dasharray="0.8 0.4" pointer-events="none" />
        <circle cx="${p2.x}" cy="${p2.y}" r="0.55" fill="#f59e0b" stroke="#fff" stroke-width="0.15" pointer-events="none" />
        <rect x="${mx - 4.2}" y="${my - 2.3}" width="8.4" height="2.4" rx="0.5" fill="#0e1118" stroke="#f59e0b" stroke-width="0.16" pointer-events="none" />
        <text x="${mx}" y="${my - 0.65}" text-anchor="middle" fill="#fde047" font-size="1.35" font-weight="700" font-family="JetBrains Mono, monospace" pointer-events="none">${dist.toFixed(2)} mm</text>
      `;
    }
  }

  svg.innerHTML = content;
}

/* ==================== REAL IEEE / KICAD-STYLE SCHEMATIC RENDERER ==================== */

function renderSchematicSvg(ir, svgEl) {
  const svg = svgEl || $("pcb-svg");
  const comps = ir.components || [];
  const nets = ir.nets || [];
  const hl = state.highlightedNet;
  const sel = state.selectedCompRef;

  // Build lookup: (ref, pin) -> net
  const pinToNet = {};
  const netIsPower = {};
  for (const n of nets) {
    netIsPower[n.name] = Boolean(n.is_power || /^(gnd|vcc|vdd|vbus|3v3|5v|12v)/i.test(n.name));
    for (const ep of n.endpoints || []) {
      pinToNet[`${ep.ref}::${ep.pin}`] = n.name;
    }
  }

  // Group components cleanly left-to-right by signal flow:
  // Col 0: Power/USB/Regulators -> Col 1: MCUs/ICs -> Col 2: Sensors/Connectors -> Col 3: Passives/LEDs/Switches
  const buckets = [[], [], [], []];
  for (const c of comps) {
    const kind = classifyComponent(c);
    const txt = `${c.name || ""} ${c.value || ""}`.toLowerCase();
    if (kind === "usbc" || txt.includes("1117") || txt.includes("ldo") || txt.includes("reg") || txt.includes("buck")) {
      buckets[0].push(c);
    } else if (kind === "ic" && (c.pins?.length || 0) >= 6) {
      buckets[1].push(c);
    } else if (kind === "connector" || kind === "ic") {
      buckets[2].push(c);
    } else {
      buckets[3].push(c);
    }
  }
  const nonEmptyCols = buckets.filter((b) => b.length > 0);
  const colSpacing = 270;
  const startX = 75;
  const startY = 65;

  // Compute component geometry and exact pin anchor coordinates
  const pinCoords = {}; // "ref::pin" -> {x, y, side, net}
  const placed = [];
  let maxX = 860;
  let maxY = 540;

  nonEmptyCols.forEach((colComps, colIdx) => {
    let curY = startY;
    const colX = startX + colIdx * colSpacing;
    for (const c of colComps) {
      const kind = classifyComponent(c);
      const pins = c.pins || [];
      const isTwoPinPassive = (kind === "resistor" || kind === "capacitor" || kind === "led" || kind === "switch") && pins.length <= 2;

      if (isTwoPinPassive) {
        const w = 130, h = 68;
        const cx = colX + 65, cy = curY + 34;
        placed.push({ c, kind, x: colX, y: curY, w, h, cx, cy, style: "symbol" });
        const p1 = pins[0] || { number: "1", name: "1" };
        const p2 = pins[1] || { number: "2", name: "2" };
        pinCoords[`${c.ref}::${p1.number}`] = { x: cx - 52, y: cy, side: "left", net: pinToNet[`${c.ref}::${p1.number}`] || "" };
        pinCoords[`${c.ref}::${p2.number}`] = { x: cx + 52, y: cy, side: "right", net: pinToNet[`${c.ref}::${p2.number}`] || "" };
        curY += h + 52;
      } else {
        // Multi-pin IC / Connector / Module schematic block with left & right pins
        const leftPins = [];
        const rightPins = [];
        pins.forEach((p, idx) => {
          const pname = (p.name || "").toUpperCase();
          if (pname.includes("VCC") || pname.includes("3V3") || pname.includes("5V") || pname.includes("VBUS") || pname.includes("VIN") || pname.includes("GND") || pname.includes("EN") || pname.includes("IN")) {
            leftPins.push(p);
          } else if (idx < Math.ceil(pins.length / 2) && leftPins.length < Math.ceil(pins.length / 2)) {
            leftPins.push(p);
          } else {
            rightPins.push(p);
          }
        });
        const rowCount = Math.max(leftPins.length, rightPins.length, 2);
        const w = 156;
        const h = Math.max(76, 36 + rowCount * 22);
        placed.push({ c, kind, x: colX, y: curY, w, h, leftPins, rightPins, style: "block" });
        leftPins.forEach((p, i) => {
          const py = curY + 40 + i * 22;
          pinCoords[`${c.ref}::${p.number}`] = { x: colX - 24, y: py, side: "left", net: pinToNet[`${c.ref}::${p.number}`] || "" };
        });
        rightPins.forEach((p, i) => {
          const py = curY + 40 + i * 22;
          pinCoords[`${c.ref}::${p.number}`] = { x: colX + w + 24, y: py, side: "right", net: pinToNet[`${c.ref}::${p.number}`] || "" };
        });
        curY += h + 58;
      }
      maxX = Math.max(maxX, colX + 250);
      maxY = Math.max(maxY, curY + 80);
    }
  });

  const vw = maxX / state.schZoom;
  const vh = maxY / state.schZoom;
  const vx = (maxX - vw) / 2 - state.schPanX;
  const vy = (maxY - vh) / 2 - state.schPanY;
  svg.setAttribute("viewBox", `${vx} ${vy} ${vw} ${vh}`);

  const isDark = (document.documentElement.dataset.theme === "dark");
  const schBg = isDark ? "#0a0e17" : "#fdfbf7";
  const schGridStroke = isDark ? "rgba(148,163,184,0.06)" : "rgba(120,92,62,0.09)";
  const schFrameStroke = isDark ? "rgba(148,163,184,0.22)" : "rgba(120,92,62,0.28)";
  const schBlockFill = isDark ? "#121826" : "#ffffff";
  const schBlockStroke = isDark ? "#38bdf8" : "#8c5c2c";
  const schBlockSelStroke = isDark ? "#818cf8" : "#b45309";
  const schHeadUsbc = isDark ? "#1e3a5f" : "#efe5d7";
  const schHeadDef = isDark ? "#1a2338" : "#f5efe6";
  const schHeadLine = isDark ? "rgba(56,189,248,0.3)" : "rgba(140,92,44,0.25)";
  const schRefColor = isDark ? "#f8fafc" : "#241b13";
  const schValColor = isDark ? "#7dd3fc" : "#7c4f23";
  const schPinLine = isDark ? "#cbd5e1" : "#5c4b3c";
  const schPinNum = isDark ? "#94a3b8" : "#857363";
  const schPinName = isDark ? "#e2e8f0" : "#2b2118";
  const schTbFill = isDark ? "#0e1118" : "#f6f0e6";
  const schTbStroke = isDark ? "rgba(148,163,184,0.35)" : "rgba(120,92,62,0.32)";
  const schHlColor = isDark ? "#fef08a" : "#c2410c";
  const schSelFill = isDark ? "rgba(99,102,241,0.14)" : "rgba(180,83,9,0.10)";
  const schGndColor = isDark ? "#94a3b8" : "#6b5a49";
  const schPwrColor = isDark ? "#f87171" : "#b91c1c";

  let content = `
    <defs>
      <pattern id="sch-grid" width="20" height="20" patternUnits="userSpaceOnUse">
        <path d="M 20 0 L 0 0 0 20" fill="none" stroke="${schGridStroke}" stroke-width="1" />
      </pattern>
    </defs>
    <rect x="${vx - 400}" y="${vy - 400}" width="${vw + 800}" height="${vh + 800}" fill="${schBg}" />
    <rect x="12" y="12" width="${maxX - 24}" height="${maxY - 24}" rx="6" fill="url(#sch-grid)" stroke="${schFrameStroke}" stroke-width="1.5" />
  `;

  // Draw Orthogonal Manhattan Signal Wires (non-power nets)
  const wirePalette = isDark
    ? ["#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#f472b6", "#22d3ee"]
    : ["#1d5ca3", "#7c4f23", "#1f7a53", "#b45309", "#9f2d56", "#0e7490"];
  let wireIdx = 0;
  for (const n of nets) {
    if (netIsPower[n.name]) continue; // Power & GND use crisp rail symbols instead of spaghetti!
    const pts = (n.endpoints || [])
      .map((ep) => pinCoords[`${ep.ref}::${ep.pin}`])
      .filter(Boolean);
    if (pts.length < 2) continue;
    const isHl = hl && hl === n.name;
    const dim = hl && !isHl;
    const color = isHl ? schHlColor : wirePalette[wireIdx % wirePalette.length];
    wireIdx++;

    for (let k = 0; k < pts.length - 1; k++) {
      const a = pts[k], b = pts[k + 1];
      const midX = (a.x + b.x) / 2 + ((wireIdx % 5) - 2) * 8;
      const dPath = `M ${a.x} ${a.y} L ${midX} ${a.y} L ${midX} ${b.y} L ${b.x} ${b.y}`;
      content += `<path d="${dPath}" fill="none" stroke="${color}" stroke-width="${isHl ? 3.0 : 1.8}" opacity="${dim ? 0.16 : 0.88}" data-net="${escapeHtml(n.name)}" class="clickable-net" style="cursor:pointer;" />`;
      // Junction dots
      content += `<circle cx="${a.x}" cy="${a.y}" r="2.6" fill="${color}" opacity="${dim ? 0.2 : 1}" pointer-events="none" />`;
      content += `<circle cx="${b.x}" cy="${b.y}" r="2.6" fill="${color}" opacity="${dim ? 0.2 : 1}" pointer-events="none" />`;
    }
    // Net label pill near midpoint of first segment
    const p0 = pts[0], p1 = pts[1];
    const lx = (p0.x + p1.x) / 2;
    const ly = p0.y - 6;
    content += `<text x="${lx}" y="${ly}" text-anchor="middle" fill="${color}" font-size="10" font-weight="700" font-family="JetBrains Mono, monospace" opacity="${dim ? 0.2 : 0.95}" data-net="${escapeHtml(n.name)}" class="clickable-net" style="cursor:pointer;">${escapeHtml(n.name)}</text>`;
  }

  // Helper to render crisp Power (+3V3/+5V) or GND triangle symbol at any pin anchor
  function renderPowerFlag(x, y, side, netName) {
    if (!netName || !netIsPower[netName]) return "";
    const isGnd = netName.toUpperCase() === "GND";
    const isHl = hl && hl === netName;
    const dim = hl && !isHl;
    const sx = side === "left" ? x - 10 : x + 10;
    const color = isHl ? schHlColor : isGnd ? schGndColor : schPwrColor;
    let g = `<g opacity="${dim ? 0.2 : 1}" data-net="${escapeHtml(netName)}" class="clickable-net" style="cursor:pointer;">`;
    g += `<line x1="${x}" y1="${y}" x2="${sx}" y2="${y}" stroke="${color}" stroke-width="1.6" />`;
    if (isGnd) {
      g += `<line x1="${sx}" y1="${y}" x2="${sx}" y2="${y + 8}" stroke="${color}" stroke-width="1.6" />`;
      g += `<polygon points="${sx - 7},${y + 8} ${sx + 7},${y + 8} ${sx},${y + 15}" fill="none" stroke="${color}" stroke-width="1.5" />`;
      g += `<text x="${sx}" y="${y + 24}" text-anchor="middle" fill="${color}" font-size="8.5" font-weight="700" font-family="JetBrains Mono, monospace">GND</text>`;
    } else {
      g += `<line x1="${sx}" y1="${y}" x2="${sx}" y2="${y - 9}" stroke="${color}" stroke-width="1.6" />`;
      g += `<line x1="${sx - 7}" y1="${y - 9}" x2="${sx + 7}" y2="${y - 9}" stroke="${color}" stroke-width="2.2" />`;
      g += `<text x="${sx}" y="${y - 13}" text-anchor="middle" fill="${color}" font-size="9" font-weight="700" font-family="JetBrains Mono, monospace">+${escapeHtml(netName)}</text>`;
    }
    g += `</g>`;
    return g;
  }

  // Render Components (Real IEEE Symbols & Labeled KiCad IC Blocks)
  for (const item of placed) {
    const { c, kind, x, y, w, h } = item;
    const isSel = sel && sel === c.ref;
    const strokeMain = isSel ? schBlockSelStroke : schBlockStroke;

    content += `<g data-comp="${escapeHtml(c.ref)}" class="hover-comp" style="cursor:pointer;">`;

    if (item.style === "symbol") {
      const { cx, cy } = item;
      const pins = c.pins || [];
      const p1 = pins[0] || { number: "1", name: "1" };
      const p2 = pins[1] || { number: "2", name: "2" };
      const a1 = pinCoords[`${c.ref}::${p1.number}`];
      const a2 = pinCoords[`${c.ref}::${p2.number}`];

      // Selection box
      if (isSel) {
        content += `<rect x="${cx - 56}" y="${cy - 30}" width="112" height="60" rx="8" fill="${schSelFill}" stroke="${schBlockSelStroke}" stroke-width="1.6" stroke-dasharray="4 3" />`;
      }

      // Leads
      content += `<line x1="${cx - 52}" y1="${cy}" x2="${cx - 22}" y2="${cy}" stroke="${schPinLine}" stroke-width="1.8" />`;
      content += `<line x1="${cx + 22}" y1="${cy}" x2="${cx + 52}" y2="${cy}" stroke="${schPinLine}" stroke-width="1.8" />`;

      if (kind === "resistor") {
        // True IEEE zig-zag resistor symbol
        content += `<polyline points="${cx - 22},${cy} ${cx - 17},${cy - 8} ${cx - 10},${cy + 8} ${cx - 3},${cy - 8} ${cx + 4},${cy + 8} ${cx + 11},${cy - 8} ${cx + 17},${cy + 8} ${cx + 22},${cy}" fill="none" stroke="${strokeMain}" stroke-width="2.2" stroke-linejoin="round" />`;
      } else if (kind === "capacitor") {
        // True parallel-plate capacitor symbol
        content += `<line x1="${cx - 22}" y1="${cy}" x2="${cx - 5}" y2="${cy}" stroke="${schPinLine}" stroke-width="1.8" />`;
        content += `<line x1="${cx + 5}" y1="${cy}" x2="${cx + 22}" y2="${cy}" stroke="${schPinLine}" stroke-width="1.8" />`;
        content += `<line x1="${cx - 5}" y1="${cy - 14}" x2="${cx - 5}" y2="${cy + 14}" stroke="${strokeMain}" stroke-width="2.8" />`;
        content += `<line x1="${cx + 5}" y1="${cy - 14}" x2="${cx + 5}" y2="${cy + 14}" stroke="${strokeMain}" stroke-width="2.8" />`;
      } else if (kind === "led") {
        // True LED diode symbol oriented by actual Anode/Cathode pin names (KiCad pin 1 = K, pin 2 = A)
        const lc = detectLedColor(c);
        const p1Name = String(p1.name || "").toUpperCase();
        const p2Name = String(p2.name || "").toUpperCase();
        const p1IsCathode = p1Name === "K" || p1Name.includes("CATH") || p1Name === "-" || p2Name === "A" || p2Name.includes("ANOD");
        if (p1IsCathode) {
          // Anode on right (p2) -> Cathode bar on left (p1)
          content += `<polygon points="${cx + 12},${cy - 11} ${cx + 12},${cy + 11} ${cx - 10},${cy}" fill="${lc.fill}" fill-opacity="0.32" stroke="${lc.glow}" stroke-width="2" />`;
          content += `<line x1="${cx - 10}" y1="${cy - 12}" x2="${cx - 10}" y2="${cy + 12}" stroke="${lc.glow}" stroke-width="2.5" />`;
          content += `<line x1="${cx - 2}" y1="${cy - 13}" x2="${cx - 11}" y2="${cy - 22}" stroke="${lc.glow}" stroke-width="1.5" />`;
          content += `<line x1="${cx - 9}" y1="${cy - 10}" x2="${cx - 18}" y2="${cy - 19}" stroke="${lc.glow}" stroke-width="1.5" />`;
        } else {
          // Anode on left (p1) -> Cathode bar on right (p2)
          content += `<polygon points="${cx - 12},${cy - 11} ${cx - 12},${cy + 11} ${cx + 10},${cy}" fill="${lc.fill}" fill-opacity="0.32" stroke="${lc.glow}" stroke-width="2" />`;
          content += `<line x1="${cx + 10}" y1="${cy - 12}" x2="${cx + 10}" y2="${cy + 12}" stroke="${lc.glow}" stroke-width="2.5" />`;
          content += `<line x1="${cx + 2}" y1="${cy - 13}" x2="${cx + 11}" y2="${cy - 22}" stroke="${lc.glow}" stroke-width="1.5" />`;
          content += `<line x1="${cx + 9}" y1="${cy - 10}" x2="${cx + 18}" y2="${cy - 19}" stroke="${lc.glow}" stroke-width="1.5" />`;
        }
      } else if (kind === "switch") {
        // Tactile push-button switch symbol
        content += `<circle cx="${cx - 16}" cy="${cy}" r="3.2" fill="${schBg}" stroke="${strokeMain}" stroke-width="2" />`;
        content += `<circle cx="${cx + 16}" cy="${cy}" r="3.2" fill="${schBg}" stroke="${strokeMain}" stroke-width="2" />`;
        content += `<line x1="${cx - 13}" y1="${cy - 10}" x2="${cx + 13}" y2="${cy - 10}" stroke="${strokeMain}" stroke-width="2.2" />`;
        content += `<line x1="${cx}" y1="${cy - 10}" x2="${cx}" y2="${cy - 19}" stroke="${strokeMain}" stroke-width="2" />`;
      }

      // Pin numbers & Ref / Value text
      content += `<text x="${cx - 38}" y="${cy - 5}" text-anchor="middle" fill="${schPinNum}" font-size="9.5" font-family="JetBrains Mono, monospace">${escapeHtml(p1.number)}</text>`;
      content += `<text x="${cx + 38}" y="${cy - 5}" text-anchor="middle" fill="${schPinNum}" font-size="9.5" font-family="JetBrains Mono, monospace">${escapeHtml(p2.number)}</text>`;
      content += `<text x="${cx}" y="${cy - 20}" text-anchor="middle" fill="${schRefColor}" font-size="12" font-weight="700" font-family="JetBrains Mono, monospace">${escapeHtml(c.ref)}</text>`;
      content += `<text x="${cx}" y="${cy + 27}" text-anchor="middle" fill="${schValColor}" font-size="10.5" font-weight="600" font-family="Inter, sans-serif">${escapeHtml((c.value || c.name).slice(0, 18))}</text>`;

      if (a1) content += renderPowerFlag(a1.x, a1.y, "left", a1.net);
      if (a2) content += renderPowerFlag(a2.x, a2.y, "right", a2.net);
    } else {
      // Multi-pin KiCad-style IC / Connector Block
      content += `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="6" fill="${schBlockFill}" stroke="${isSel ? schBlockSelStroke : schBlockStroke}" stroke-width="${isSel ? 2.4 : 1.6}" />`;
      content += `<rect x="${x}" y="${y}" width="${w}" height="24" rx="6" fill="${kind === "usbc" ? schHeadUsbc : schHeadDef}" />`;
      content += `<line x1="${x}" y1="${y + 24}" x2="${x + w}" y2="${y + 24}" stroke="${schHeadLine}" stroke-width="1" />`;
      content += `<text x="${x + 8}" y="${y + 16}" fill="${schRefColor}" font-size="11.5" font-weight="700" font-family="JetBrains Mono, monospace">${escapeHtml(c.ref)}</text>`;
      content += `<text x="${x + w - 8}" y="${y + 16}" text-anchor="end" fill="${schValColor}" font-size="10" font-weight="600" font-family="Inter, sans-serif">${escapeHtml((c.value || c.name).slice(0, 14))}</text>`;

      // Left pins
      for (const p of item.leftPins || []) {
        const pt = pinCoords[`${c.ref}::${p.number}`];
        if (!pt) continue;
        content += `<line x1="${pt.x}" y1="${pt.y}" x2="${x}" y2="${pt.y}" stroke="${schPinLine}" stroke-width="1.6" />`;
        content += `<text x="${x - 5}" y="${pt.y - 3}" text-anchor="end" fill="${schPinNum}" font-size="8.5" font-family="JetBrains Mono, monospace">${escapeHtml(p.number)}</text>`;
        content += `<text x="${x + 7}" y="${pt.y + 3.5}" fill="${schPinName}" font-size="9.5" font-weight="600" font-family="JetBrains Mono, monospace">${escapeHtml((p.name || p.number).slice(0, 10))}</text>`;
        content += renderPowerFlag(pt.x, pt.y, "left", pt.net);
      }
      // Right pins
      for (const p of item.rightPins || []) {
        const pt = pinCoords[`${c.ref}::${p.number}`];
        if (!pt) continue;
        content += `<line x1="${x + w}" y1="${pt.y}" x2="${pt.x}" y2="${pt.y}" stroke="${schPinLine}" stroke-width="1.6" />`;
        content += `<text x="${x + w + 5}" y="${pt.y - 3}" text-anchor="start" fill="${schPinNum}" font-size="8.5" font-family="JetBrains Mono, monospace">${escapeHtml(p.number)}</text>`;
        content += `<text x="${x + w - 7}" y="${pt.y + 3.5}" text-anchor="end" fill="${schPinName}" font-size="9.5" font-weight="600" font-family="JetBrains Mono, monospace">${escapeHtml((p.name || p.number).slice(0, 10))}</text>`;
        content += renderPowerFlag(pt.x, pt.y, "right", pt.net);
      }
    }

    content += `</g>`;
  }

  // Professional Schematic Title Block (bottom-right)
  const tbW = 240, tbH = 54;
  const tbX = maxX - tbW - 22, tbY = maxY - tbH - 22;
  content += `
    <g pointer-events="none">
      <rect x="${tbX}" y="${tbY}" width="${tbW}" height="${tbH}" rx="4" fill="${schTbFill}" stroke="${schTbStroke}" stroke-width="1.2" />
      <line x1="${tbX}" y1="${tbY + 26}" x2="${tbX + tbW}" y2="${tbY + 26}" stroke="${schHeadLine}" stroke-width="1" />
      <text x="${tbX + 10}" y="${tbY + 17}" fill="${schRefColor}" font-size="11.5" font-weight="700" font-family="JetBrains Mono, monospace">${escapeHtml((ir.project_name || "Circuiter Board").slice(0, 26))}</text>
      <text x="${tbX + 10}" y="${tbY + 43}" fill="${schPinNum}" font-size="9.5" font-family="Inter, sans-serif">${comps.length} Parts &middot; ${nets.length} Nets &middot; Circuiter Studio</text>
    </g>
  `;

  svg.innerHTML = content;
}

function updateNetBanner() {
  const b = $("net-banner");
  if (!b) return;
  if (state.highlightedNet) {
    $("net-banner-name").textContent = state.highlightedNet;
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

/* ==================== DESIGN / EDIT / HISTORY ACTIONS ==================== */

async function runDesign(prompt) {
  setBusy(true);
  try {
    const threadId = await ensureActiveThread(prompt);
    const payload = await runJobWithSSE("/api/jobs/design", {
      prompt,
      provider: $("provider-select").value,
      auto_route: $("opt-route").checked,
      opt_in_traces: $("opt-traces").checked,
      thread_id: threadId,
    });
    loadBoard(payload, { preserveThread: true });
    refreshChatList();
    refreshMemory();
  } catch (err) {
    appendChatMessage("assistant", `Build failed: ${err.message}`, "Error");
  } finally {
    setBusy(false);
  }
}

async function runEdit(instruction, { forceStaged = false } = {}) {
  if (!state.board) return runDesign(instruction);
  setBusy(true);
  try {
    const threadId = await ensureActiveThread(instruction);
    const payload = await runJobWithSSE(`/api/jobs/boards/${state.board.board_id}/edit`, {
      instruction,
      provider: $("provider-select").value,
      auto_route: $("opt-route").checked,
      opt_in_traces: $("opt-traces").checked,
      staged: forceStaged || ($("opt-stage") ? $("opt-stage").checked : false),
      thread_id: threadId,
    });
    loadBoard(payload, { preserveThread: true });
    refreshChatList();
    refreshMemory();
    switchInspectorTab("diff");
  } catch (err) {
    appendChatMessage("assistant", `Edit failed: ${err.message}`, "Error");
  } finally {
    setBusy(false);
  }
}

async function acceptPendingDiff() {
  if (!state.board || state.busy) return;
  setBusy(true);
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/diff/accept`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false);
  }
}

async function rejectPendingDiff() {
  if (!state.board || state.busy) return;
  setBusy(true);
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/diff/reject`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false);
  }
}

async function restoreVersion(ver) {
  if (!state.board || state.busy) return;
  setBusy(true);
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/history/${ver}/restore`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false);
  }
}

async function uploadKiCadZip(file) {
  if (!file || state.busy) return;
  setBusy(true);
  try {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/boards/upload-zip", { method: "POST", body: form });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Upload failed (${res.status})`);
    loadBoard(data);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false);
  }
}

async function repositionComponent(ref, xMm, yMm) {
  if (!state.board || state.busy) return;
  setBusy(true);
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/reposition`, {
      method: "POST",
      body: JSON.stringify({
        moves: [{ ref, x_mm: Number(xMm.toFixed(2)), y_mm: Number(yMm.toFixed(2)) }],
        auto_route: $("opt-route").checked,
      }),
    });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false);
  }
}

function switchInspectorTab(name) {
  document.querySelectorAll(".inspector-tabs .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === name);
  });
  document.querySelectorAll(".tab-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${name}`);
  });
}

/* ==================== SVG INTERACTION HELPER (WORKS FOR SINGLE + SPLIT VIEW) ==================== */

function clientToSvgPoint(svgEl, clientX, clientY) {
  const pt = svgEl.createSVGPoint();
  pt.x = clientX;
  pt.y = clientY;
  const ctm = svgEl.getScreenCTM();
  if (!ctm) return { x: 0, y: 0 };
  const transformed = pt.matrixTransform(ctm.inverse());
  return { x: transformed.x, y: transformed.y };
}

function bindSvgInteractions(svgEl, isPcbPane) {
  if (!svgEl) return;

  svgEl.addEventListener("wheel", (e) => {
    if (!state.board) return;
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    const isPcb = isPcbPane || state.canvasMode === "pcb";
    if (isPcb) {
      state.zoom = Math.max(0.4, Math.min(5, state.zoom * factor));
    } else {
      state.schZoom = Math.max(0.4, Math.min(4, state.schZoom * factor));
    }
    renderCanvas();
  }, { passive: false });

  svgEl.addEventListener("mousedown", (e) => {
    if (!state.board) return;
    const isPcb = isPcbPane || state.canvasMode === "pcb";

    // Measure tool click
    if (isPcb && state.measureMode) {
      const p = clientToSvgPoint(svgEl, e.clientX, e.clientY);
      if (state.measurePts.length >= 2) state.measurePts = [];
      state.measurePts.push({ x: p.x, y: p.y });
      if (state.measurePts.length === 2) {
        const a = state.measurePts[0], b = state.measurePts[1];
        const dx = Math.abs(b.x - a.x), dy = Math.abs(b.y - a.y), d = Math.hypot(dx, dy);
        $("measure-text").textContent = `Distance: ${d.toFixed(2)} mm (ΔX: ${dx.toFixed(2)}, ΔY: ${dy.toFixed(2)})`;
      } else {
        $("measure-text").textContent = `Start (${p.x.toFixed(1)}, ${p.y.toFixed(1)}) mm — click second point`;
      }
      renderCanvas();
      return;
    }

    if (isPcb && state.dragPartsMode) {
      const compEl = e.target.closest("[data-comp]");
      if (compEl && compEl.dataset.comp) {
        const c = (state.board.pcb_geometry.components || []).find((x) => x.ref === compEl.dataset.comp);
        if (c) {
          state.draggingComp = {
            ref: c.ref,
            startClientX: e.clientX,
            startClientY: e.clientY,
            origX: Number(c.x_mm ?? 0),
            origY: Number(c.y_mm ?? 0),
            curX: Number(c.x_mm ?? 0),
            curY: Number(c.y_mm ?? 0),
          };
          return;
        }
      }
    }

    state.dragging = true;
    state.dragTarget = isPcb ? "pcb" : "sch";
    state.dragStart = { x: e.clientX, y: e.clientY };
  });

  svgEl.addEventListener("click", (e) => {
    if (state.dragPartsMode || state.measureMode) return;
    const netEl = e.target.closest("[data-net]");
    if (netEl && netEl.dataset.net && !e.target.closest("[data-comp]")) {
      state.highlightedNet = state.highlightedNet === netEl.dataset.net ? null : netEl.dataset.net;
      renderCanvas();
      return;
    }
    const compEl = e.target.closest("[data-comp]");
    if (compEl && compEl.dataset.comp) {
      if (netEl && netEl.dataset.net) {
        state.highlightedNet = netEl.dataset.net;
      }
      selectComponent(compEl.dataset.comp);
    }
  });

  svgEl.addEventListener("mousemove", (e) => {
    if (state.draggingComp && state.board) {
      const rect = svgEl.getBoundingClientRect();
      const geom = state.board.pcb_geometry;
      const bw = geom.board_width_mm || 50;
      const bh = geom.board_height_mm || 35;
      const scale = (bw + 15) / (rect.width * state.zoom || 1);
      const dx = (e.clientX - state.draggingComp.startClientX) * scale;
      const dy = (e.clientY - state.draggingComp.startClientY) * scale;
      state.draggingComp.curX = Math.max(2, Math.min(bw - 2, state.draggingComp.origX + dx));
      state.draggingComp.curY = Math.max(2, Math.min(bh - 2, state.draggingComp.origY + dy));
      const tip = $("pcb-tooltip");
      const stageRect = $("canvas-stage").getBoundingClientRect();
      tip.style.left = `${e.clientX - stageRect.left + 12}px`;
      tip.style.top = `${e.clientY - stageRect.top + 12}px`;
      tip.innerHTML = `<strong>Moving ${escapeHtml(state.draggingComp.ref)}</strong><br/>x=${state.draggingComp.curX.toFixed(1)} mm, y=${state.draggingComp.curY.toFixed(1)} mm`;
      tip.classList.remove("hidden");
      return;
    }

    if (state.dragging && state.board) {
      const rect = svgEl.getBoundingClientRect();
      if (state.dragTarget === "pcb") {
        const geom = state.board.pcb_geometry;
        const scale = ((geom.board_width_mm || 50) + 15) / (rect.width * state.zoom || 1);
        state.panX += (e.clientX - state.dragStart.x) * scale;
        state.panY += (e.clientY - state.dragStart.y) * scale;
      } else {
        const scale = 900 / (rect.width * state.schZoom || 1);
        state.schPanX += (e.clientX - state.dragStart.x) * scale;
        state.schPanY += (e.clientY - state.dragStart.y) * scale;
      }
      state.dragStart = { x: e.clientX, y: e.clientY };
      renderCanvas();
      return;
    }

    const tip = $("pcb-tooltip");
    const compEl = e.target.closest("[data-comp]");
    const netEl = e.target.closest("[data-net]");
    if ((compEl || netEl) && state.board) {
      const rect = $("canvas-stage").getBoundingClientRect();
      tip.style.left = `${Math.min(rect.width - 250, e.clientX - rect.left + 14)}px`;
      tip.style.top = `${Math.max(8, e.clientY - rect.top + 14)}px`;
      if (compEl) {
        const ref = compEl.dataset.comp;
        const c = (state.board.ir?.components || []).find((x) => x.ref === ref);
        if (c) {
          tip.innerHTML = `<strong>${escapeHtml(c.ref)}</strong> <span style="color:#7dd3fc;">${escapeHtml(c.value || c.name)}</span>` +
            `${netEl?.dataset.net ? ` &middot; <span style="color:#fde047;">Net ${escapeHtml(netEl.dataset.net)}</span>` : ""}<br/>` +
            `<span class="muted">${escapeHtml(c.footprint)}${c.sourcing?.lcsc_part ? " &middot; " + escapeHtml(c.sourcing.lcsc_part) : ""}</span>` +
            (c.role_simple ? `<br/>${escapeHtml(c.role_simple)}` : "");
          tip.classList.remove("hidden");
          return;
        }
      } else if (netEl?.dataset.net) {
        tip.innerHTML = `<strong>Net: ${escapeHtml(netEl.dataset.net)}</strong><br/><span class="muted">Click to highlight all connected pads &amp; traces</span>`;
        tip.classList.remove("hidden");
        return;
      }
    }
    tip.classList.add("hidden");
  });
}

/* ==================== EVENT BINDINGS ==================== */

function bindEvents() {
  // Chat Mode Switch (Advisor vs Build/Edit)
  document.querySelectorAll("#chat-mode-switch .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.chatMode = btn.dataset.chatmode;
      updateChatModeUI();
    });
  });

  // Enter to send, Shift+Enter for newline
  $("prompt-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("chat-form").requestSubmit();
    }
  });

  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("prompt-input").value.trim();
    if (!text || state.busy) return;
    $("prompt-input").value = "";
    if (state.chatMode === "advisor") {
      state.forceNewDesign = false;
      await runAdvisorChat(text);
    } else if (state.board && !state.forceNewDesign) {
      await runEdit(text);
    } else {
      state.forceNewDesign = false;
      await runDesign(text);
    }
  });

  document.querySelectorAll("[data-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.chatMode === "advisor") {
        runAdvisorChat(btn.dataset.prompt);
      } else {
        runDesign(btn.dataset.prompt);
      }
    });
  });

  document.querySelectorAll("[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => runEdit(btn.dataset.edit));
  });

  $("btn-ask-review")?.addEventListener("click", () => {
    state.chatMode = "advisor";
    updateChatModeUI();
    runAdvisorChat("Review my current board and recommend the best improvements.");
  });

function resetWorkspaceUI() {
  state.board = null;
  state.activeThreadId = null;
  state.highlightedNet = null;
  state.selectedCompRef = null;
  state.advisorHistory = [];
  state.measurePts = [];
  if ($("btn-delete-chat")) $("btn-delete-chat").disabled = true;
  $("canvas-empty")?.classList.remove("hidden");
  $("quick-edits")?.classList.add("hidden");
  $("comp-inspector")?.classList.add("hidden");
  if ($("btn-reroute")) $("btn-reroute").disabled = true;
  if ($("pcb-svg")) $("pcb-svg").innerHTML = "";
  if ($("split-sch-svg")) $("split-sch-svg").innerHTML = "";
  if ($("split-pcb-svg")) $("split-pcb-svg").innerHTML = "";
  if ($("bom-cost-summary")) $("bom-cost-summary").innerHTML = "";
  if ($("prefab-panel")) $("prefab-panel").innerHTML = `<div class="card"><p class="muted">Generate a board to run the automated JLCPCB pre-fab sign-off checklist.</p></div>`;
  const feed = $("chat-feed");
  if (feed) {
    feed.querySelectorAll(".msg").forEach((el) => el.remove());
    $("chat-empty")?.classList.remove("hidden");
  }
  ["dl-gerbers", "dl-bom", "dl-cpl", "dl-pcb", "dl-sch"].forEach((k) => {
    $(k)?.classList.add("disabled");
    if ($(k)) $(k).href = "#";
  });
  updateChatModeUI();
}

  $("board-select").addEventListener("change", async (e) => {
    const id = e.target.value;
    if (!id) {
      resetWorkspaceUI();
      return;
    }
    const payload = await apiFetch(`/api/boards/${id}`);
    loadBoard(payload);
  });

  $("btn-reroute").addEventListener("click", async () => {
    if (!state.board || state.busy) return;
    setBusy(true);
    try {
      const payload = await apiFetch(`/api/boards/${state.board.board_id}/route`, { method: "POST" });
      loadBoard(payload);
    } catch (err) {
      alert(err.message);
    } finally {
      setBusy(false);
    }
  });

  // View Switcher (Schematic / PCB Layout / Split View / 3D)
  document.querySelectorAll(".view-tabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchCanvasMode(btn.dataset.canvas));
  });

  // Layer Presets
  $("layer-preset")?.addEventListener("change", (e) => {
    const v = e.target.value;
    if (v === "all") {
      $("lyr-fcu").checked = true; $("lyr-bcu").checked = true; $("lyr-pads").checked = true; $("lyr-pins").checked = true; $("lyr-silk").checked = true;
    } else if (v === "routing") {
      $("lyr-fcu").checked = true; $("lyr-bcu").checked = true; $("lyr-pads").checked = true; $("lyr-pins").checked = false; $("lyr-silk").checked = false;
    } else if (v === "placement") {
      $("lyr-fcu").checked = false; $("lyr-bcu").checked = false; $("lyr-pads").checked = true; $("lyr-pins").checked = true; $("lyr-silk").checked = true;
    } else if (v === "top") {
      $("lyr-fcu").checked = true; $("lyr-bcu").checked = false; $("lyr-pads").checked = true; $("lyr-pins").checked = true; $("lyr-silk").checked = true;
    } else if (v === "bottom") {
      $("lyr-fcu").checked = false; $("lyr-bcu").checked = true; $("lyr-pads").checked = true; $("lyr-pins").checked = false; $("lyr-silk").checked = false;
    }
    renderCanvas();
  });

  ["lyr-fcu", "lyr-bcu", "lyr-pads", "lyr-pins", "lyr-silk"].forEach((id) => {
    $(id)?.addEventListener("change", renderCanvas);
  });

  // Quick Find (Ctrl+K or typing ref/net)
  $("quick-find")?.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !state.board) return;
    const q = e.target.value.trim().toLowerCase();
    if (!q) {
      state.highlightedNet = null;
      state.selectedCompRef = null;
      renderCanvas();
      renderComponentInspector();
      return;
    }
    const comp = (state.board.ir?.components || []).find(
      (c) => c.ref.toLowerCase() === q || (c.value || "").toLowerCase().includes(q) || (c.name || "").toLowerCase().includes(q)
    );
    if (comp) {
      state.selectedCompRef = comp.ref;
      renderCanvas();
      renderComponentInspector();
      return;
    }
    const net = (state.board.ir?.nets || []).find((n) => n.name.toLowerCase() === q || n.name.toLowerCase().includes(q));
    if (net) {
      state.highlightedNet = net.name;
      renderCanvas();
    }
  });

  window.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      $("quick-find")?.focus();
    }
  });

  // Measure Ruler Tool
  $("btn-measure")?.addEventListener("click", () => {
    state.measureMode = !state.measureMode;
    state.measurePts = [];
    if (state.measureMode) {
      state.dragPartsMode = false;
      $("btn-drag-parts")?.classList.remove("active-tool");
    }
    $("btn-measure").classList.toggle("active-tool", state.measureMode);
    $("measure-banner")?.classList.toggle("hidden", !state.measureMode);
    if ($("measure-text")) $("measure-text").textContent = "Click two points on the PCB to measure distance (mm)";
    renderCanvas();
  });
  $("measure-clear")?.addEventListener("click", () => {
    state.measurePts = [];
    if ($("measure-text")) $("measure-text").textContent = "Click two points on the PCB to measure distance (mm)";
    renderCanvas();
  });

  // Drag Parts Tool
  $("btn-drag-parts")?.addEventListener("click", () => {
    state.dragPartsMode = !state.dragPartsMode;
    if (state.dragPartsMode) {
      state.measureMode = false;
      state.measurePts = [];
      $("btn-measure")?.classList.remove("active-tool");
      $("measure-banner")?.classList.add("hidden");
    }
    $("btn-drag-parts").classList.toggle("active-tool", state.dragPartsMode);
    $("btn-drag-parts").textContent = state.dragPartsMode ? "Drag: ON" : "Drag";
  });

  // Upload KiCad ZIP
  $("btn-upload-zip")?.addEventListener("click", () => $("zip-upload-input")?.click());
  $("zip-upload-input")?.addEventListener("change", (e) => {
    const f = e.target.files && e.target.files[0];
    if (f) uploadKiCadZip(f);
    e.target.value = "";
  });

  // 3D Top / Bottom
  $("btn-3d-top")?.addEventListener("click", () => {
    state.side3d = "top";
    $("btn-3d-top").classList.add("active");
    $("btn-3d-bottom").classList.remove("active");
    renderCanvas();
  });
  $("btn-3d-bottom")?.addEventListener("click", () => {
    state.side3d = "bottom";
    $("btn-3d-bottom").classList.add("active");
    $("btn-3d-top").classList.remove("active");
    renderCanvas();
  });

  // Inspector Tabs
  document.querySelectorAll(".inspector-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchInspectorTab(btn.dataset.tab));
  });

  // Zoom Controls
  $("zoom-in").addEventListener("click", () => {
    if (state.canvasMode === "schematic") state.schZoom = Math.min(4, state.schZoom * 1.25);
    else state.zoom = Math.min(5, state.zoom * 1.25);
    renderCanvas();
  });
  $("zoom-out").addEventListener("click", () => {
    if (state.canvasMode === "schematic") state.schZoom = Math.max(0.4, state.schZoom / 1.25);
    else state.zoom = Math.max(0.4, state.zoom / 1.25);
    renderCanvas();
  });
  $("zoom-fit").addEventListener("click", () => {
    state.zoom = 1.0; state.panX = 0; state.panY = 0;
    state.schZoom = 1.0; state.schPanX = 0; state.schPanY = 0;
    renderCanvas();
  });
  $("net-banner-clear").addEventListener("click", () => { state.highlightedNet = null; renderCanvas(); });

  // Bind SVG interactions for single canvas + split panes
  bindSvgInteractions($("pcb-svg"), false);
  bindSvgInteractions($("split-sch-svg"), false);
  bindSvgInteractions($("split-pcb-svg"), true);

  window.addEventListener("mouseup", () => {
    if (state.draggingComp) {
      const moved = state.draggingComp;
      state.draggingComp = null;
      if (Math.hypot(moved.curX - moved.origX, moved.curY - moved.origY) >= 0.5) {
        repositionComponent(moved.ref, moved.curX, moved.curY);
      }
    }
    state.dragging = false;
  });

  // Saved Chats Bar
  $("chat-select")?.addEventListener("change", async (e) => {
    await loadSavedChat(e.target.value);
  });
  $("btn-new-chat")?.addEventListener("click", () => {
    state.activeThreadId = null;
    state.advisorHistory = [];
    if ($("chat-select")) $("chat-select").value = "";
    if ($("btn-delete-chat")) $("btn-delete-chat").disabled = true;
    const feed = $("chat-feed");
    if (feed) {
      feed.querySelectorAll(".msg").forEach((el) => el.remove());
      $("chat-empty")?.classList.remove("hidden");
    }
    $("prompt-input")?.focus();
  });
  $("btn-delete-chat")?.addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiFetch(`/api/chats/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = null;
    state.advisorHistory = [];
    const feed = $("chat-feed");
    if (feed) {
      feed.querySelectorAll(".msg").forEach((el) => el.remove());
      $("chat-empty")?.classList.remove("hidden");
    }
    await refreshChatList();
  });

  // Hardware Memory Modal
  $("btn-memory")?.addEventListener("click", async () => {
    $("memory-modal")?.classList.remove("hidden");
    await refreshMemory();
  });
  $("btn-close-memory")?.addEventListener("click", () => $("memory-modal")?.classList.add("hidden"));
  $("memory-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const status = $("memory-status");
    try {
      await apiFetch("/api/memory", {
        method: "POST",
        body: JSON.stringify({
          category: $("mem-category").value,
          key: $("mem-key").value.trim(),
          value: $("mem-value").value.trim(),
        }),
      });
      $("mem-key").value = "";
      $("mem-value").value = "";
      if (status) status.textContent = "Saved to your hardware memory.";
      await refreshMemory();
    } catch (err) {
      if (status) status.textContent = err.message;
    }
  });
  $("btn-clear-memory")?.addEventListener("click", async () => {
    await apiFetch("/api/memory", { method: "DELETE" });
    if ($("memory-status")) $("memory-status").textContent = "Cleared all hardware memory.";
    await refreshMemory();
  });

  // Owner Analytics & Self-Improvement Modal
  $("btn-analytics")?.addEventListener("click", async () => {
    $("analytics-modal")?.classList.remove("hidden");
    await loadOwnerAnalytics();
  });
  $("btn-close-analytics")?.addEventListener("click", () => $("analytics-modal")?.classList.add("hidden"));
  $("btn-refresh-analytics")?.addEventListener("click", () => loadOwnerAnalytics());
  $("btn-export-sft")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/self-improve/export-sft", { method: "POST" });
      alert(`Exported ${res.exported} KiCad-verified traces to ${res.sft_file} for LoRA retraining.`);
      await loadOwnerAnalytics();
    } catch (err) {
      alert(err.message);
    }
  });

  // Account, Log In & Sign Up Modal
  const openAuthModal = (mode) => {
    if (mode) state.authMode = mode;
    $("account-modal")?.classList.remove("hidden");
    $("apikey-created")?.classList.add("hidden");
    if ($("auth-error")) $("auth-error").textContent = "";
    renderAccountModal();
  };
  $("btn-login")?.addEventListener("click", () => openAuthModal("login"));
  $("btn-signup")?.addEventListener("click", () => openAuthModal("register"));
  $("btn-account")?.addEventListener("click", () => openAuthModal(null));
  $("btn-close-account")?.addEventListener("click", () => {
    if (state.requireAuth && !state.user?.authenticated) return;
    $("account-modal")?.classList.add("hidden");
  });
  $("opt-self-improve")?.addEventListener("change", async (e) => {
    try {
      await apiFetch("/api/auth/preferences", {
        method: "PATCH",
        body: JSON.stringify({ self_improve_opt_in: e.target.checked }),
      });
    } catch (err) {
      alert(err.message);
    }
  });
  $("tab-auth-login")?.addEventListener("click", () => { state.authMode = "login"; renderAccountModal(); });
  $("tab-auth-register")?.addEventListener("click", () => { state.authMode = "register"; renderAccountModal(); });
  $("auth-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("auth-error");
    if (errEl) errEl.textContent = "";
    const endpoint = state.authMode === "register" ? "/api/auth/register" : "/api/auth/login";
    const body = { email: $("auth-email").value.trim(), password: $("auth-password").value };
    if (state.authMode === "register") body.display_name = $("auth-name").value.trim() || null;
    try {
      await apiFetch(endpoint, { method: "POST", body: JSON.stringify(body) });
      $("auth-password").value = "";
      resetWorkspaceUI();
      await refreshAuthState();
      $("account-modal")?.classList.add("hidden");
      await Promise.all([refreshBoardList(), refreshChatList(), refreshMemory()]);
    } catch (err) {
      if (errEl) errEl.textContent = err.message;
    }
  });
  $("btn-logout")?.addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" });
    resetWorkspaceUI();
    await refreshAuthState();
    if (!state.requireAuth) {
      await Promise.all([refreshBoardList(), refreshChatList(), refreshMemory()]);
    }
  });
  $("apikey-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = ($("apikey-name").value || "default").trim();
    try {
      const created = await apiFetch("/api/auth/api-keys", { method: "POST", body: JSON.stringify({ name }) });
      $("apikey-name").value = "";
      const banner = $("apikey-created");
      if (banner) {
        banner.innerHTML = `<strong>Copy your new API key now (shown once):</strong><br/><code>${escapeHtml(created.api_key)}</code>`;
        banner.classList.remove("hidden");
      }
      await refreshApiKeys();
    } catch (err) {
      alert(err.message);
    }
  });

  // Live JLCPCB / LCSC Part Search
  $("part-search-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("part-search-input").value.trim();
    if (!q) return;
    const box = $("part-search-results");
    box.innerHTML = `<div class="muted">Searching live JLCPCB stock for "${escapeHtml(q)}"...</div>`;
    try {
      const data = await apiFetch(`/api/parts/search?q=${encodeURIComponent(q)}&limit=6`);
      if (!data.parts || !data.parts.length) {
        box.innerHTML = `<div class="muted">No in-stock parts found.</div>`;
        return;
      }
      box.innerHTML = data.parts.map((p) => `
        <div class="part-row">
          <div><strong>${escapeHtml(p.lcsc_part)}</strong> &middot; ${escapeHtml(p.mfr_part || p.description || "")}
            ${p.jlcpcb_basic ? '<span class="badge-basic">Basic</span>' : '<span class="badge-ext">Ext</span>'}
          </div>
          <div class="muted">${escapeHtml(p.package || "")} &middot; Stock: ${Number(p.stock || 0).toLocaleString()} &middot; $${Number(p.unit_price_usd || 0).toFixed(4)}</div>
        </div>
      `).join("");
    } catch (err) {
      box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
    }
  });

  // Pre-fill prompt input when launched from landing page (sessionStorage / URL fragment for custom drafts, ?prompt= for demo cards)
  let pendingPrompt = "";
  try {
    pendingPrompt = sessionStorage.getItem("circuiter_pending_prompt") || "";
    if (pendingPrompt) sessionStorage.removeItem("circuiter_pending_prompt");
  } catch {}
  if (!pendingPrompt && window.location.hash.startsWith("#prompt=")) {
    try {
      pendingPrompt = decodeURIComponent(window.location.hash.slice("#prompt=".length));
      window.history.replaceState({}, "", window.location.pathname + window.location.search);
    } catch {}
  }
  const urlPrompt = pendingPrompt || new URLSearchParams(window.location.search).get("prompt");
  if (urlPrompt && $("prompt-input")) {
    $("prompt-input").value = urlPrompt;
    $("prompt-input").focus();
  }

  initThemeAndSettings();
}

function getActiveTheme() {
  try {
    return localStorage.getItem("circuiter_theme") === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function applyTheme(theme, { persist = true } = {}) {
  const normalized = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = normalized;
  if (persist) {
    try {
      localStorage.setItem("circuiter_theme", normalized);
    } catch {}
  }
  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    const active = btn.dataset.themeChoice === normalized;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  if (state.board) renderCanvas();
}

function initThemeAndSettings() {
  const modal = $("settings-modal");
  const syncFromWorkspace = () => {
    if ($("settings-provider") && $("provider-select")) {
      $("settings-provider").value = $("provider-select").value;
    }
    if ($("settings-opt-route") && $("opt-route")) {
      $("settings-opt-route").checked = $("opt-route").checked;
    }
    if ($("settings-opt-stage") && $("opt-stage")) {
      $("settings-opt-stage").checked = $("opt-stage").checked;
    }
    if ($("settings-opt-traces") && $("opt-traces")) {
      $("settings-opt-traces").checked = $("opt-traces").checked;
    }
    applyTheme(getActiveTheme(), { persist: false });
  };

  const openSettings = () => {
    syncFromWorkspace();
    modal?.classList.remove("hidden");
  };
  const closeSettings = () => modal?.classList.add("hidden");

  $("btn-settings")?.addEventListener("click", openSettings);
  $("btn-chat-settings")?.addEventListener("click", openSettings);
  $("btn-close-settings")?.addEventListener("click", closeSettings);
  modal?.addEventListener("click", (e) => {
    if (e.target === modal) closeSettings();
  });

  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    btn.addEventListener("click", () => applyTheme(btn.dataset.themeChoice, { persist: true }));
  });

  $("settings-provider")?.addEventListener("change", (e) => {
    if ($("provider-select")) $("provider-select").value = e.target.value;
  });
  $("provider-select")?.addEventListener("change", (e) => {
    if ($("settings-provider")) $("settings-provider").value = e.target.value;
  });
  [
    ["settings-opt-route", "opt-route"],
    ["settings-opt-stage", "opt-stage"],
    ["settings-opt-traces", "opt-traces"],
  ].forEach(([sId, wId]) => {
    $(sId)?.addEventListener("change", (e) => {
      if ($(wId)) $(wId).checked = e.target.checked;
    });
    $(wId)?.addEventListener("change", (e) => {
      if ($(sId)) $(sId).checked = e.target.checked;
    });
  });

  applyTheme(getActiveTheme(), { persist: false });

  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.nav-dropdown[open]").forEach((dd) => {
      if (!dd.contains(e.target) || e.target.closest(".dropdown-item")) {
        dd.removeAttribute("open");
      }
    });
  });
}

init();
