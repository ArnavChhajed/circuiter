/* Circuiter Studio — Interactive Browser PCB & Plain-English Hardware UI */

const state = {
  board: null,
  user: null,
  requireAuth: false,
  authMode: "login",
  canvasMode: "pcb",
  side3d: "top",
  dragPartsMode: false,
  draggingComp: null,
  highlightedNet: null,
  zoom: 1.0,
  panX: 0,
  panY: 0,
  dragging: false,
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

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

async function init() {
  try {
    const h = await apiFetch("/api/health");
    const pill = $("pill-kicad");
    pill.textContent = h.kicad_version ? `KiCad ${h.kicad_version}` : "KiCad: offline";
    pill.className = `pill ${h.kicad_version ? "pill-ok" : "pill-warn"}`;
  } catch {
    $("pill-kicad").textContent = "API offline";
  }

  await refreshAuthState();
  await refreshBoardList();
  bindEvents();
}

async function refreshAuthState() {
  try {
    const me = await apiFetch("/api/auth/me");
    state.user = me.user;
    state.requireAuth = Boolean(me.require_auth);
    const btn = $("btn-account");
    if (btn) {
      btn.textContent = me.user?.authenticated ? (me.user.display_name || me.user.email) : "Account";
    }
    renderAccountModal();
  } catch {
    // ignore
  }
}

function renderAccountModal() {
  const authForms = $("account-auth-forms");
  const signedIn = $("account-signed-in");
  if (!authForms || !signedIn) return;
  const authed = Boolean(state.user?.authenticated);
  authForms.classList.toggle("hidden", authed);
  signedIn.classList.toggle("hidden", !authed);
  if (authed) {
    $("account-display-name").textContent = state.user.display_name || state.user.email;
    $("account-email").textContent = state.user.email || "";
    refreshApiKeys();
  } else {
    const isReg = state.authMode === "register";
    $("tab-auth-login")?.classList.toggle("active", !isReg);
    $("tab-auth-register")?.classList.toggle("active", isReg);
    $("auth-name")?.classList.toggle("hidden", !isReg);
    if ($("btn-auth-submit")) $("btn-auth-submit").textContent = isReg ? "Create Account" : "Sign In";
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
          <strong>${escapeHtml(k.name)}</strong> · <code>${escapeHtml(k.key_prefix)}...</code>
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
  setJobProgress(true, 5, "Queued job...");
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
        setJobProgress(true, d.progress_pct ?? 10, d.message || d.stage || "Running...");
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
    sel.innerHTML = `<option value="">New Board</option>`;
    for (const b of data.boards || []) {
      const opt = document.createElement("option");
      opt.value = b.board_id;
      opt.textContent = `${b.project_name || b.board_id} (v${b.version}, ${b.component_count} parts)`;
      if (b.board_id === cur) opt.selected = true;
      sel.appendChild(opt);
    }
  } catch {
    // ignore
  }
}

function setBusy(isBusy, label = "Build") {
  state.busy = isBusy;
  const btn = $("btn-submit");
  btn.disabled = isBusy;
  btn.textContent = isBusy ? "Working..." : label;
  $("btn-reroute").disabled = isBusy || !state.board;
}

function loadBoard(payload) {
  state.board = payload;
  state.highlightedNet = null;
  state.zoom = 1.0;
  state.panX = 0;
  state.panY = 0;

  $("canvas-empty").classList.add("hidden");
  $("quick-edits").classList.remove("hidden");
  $("btn-submit").textContent = "Edit Board";
  $("btn-reroute").disabled = false;

  renderStatusPills(payload);
  renderExports(payload);
  renderChat(payload);
  renderCanvas();
  renderWhyPanel(payload);
  renderBomPanel(payload);
  renderDiffPanel(payload);
  renderHistoryPanel(payload);
  $("builder-code").textContent = payload.builder_code || "# No builder code saved.";
  const glb = $("dl-glb");
  if (glb) {
    glb.href = `/api/boards/${payload.board_id}/model.glb`;
    glb.classList.remove("disabled");
  }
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
    pErc.textContent = `ERC: ${erc.error_count} err`;
    pErc.className = `pill ${erc.error_count === 0 ? "pill-ok" : "pill-err"}`;
  }

  const pDrc = $("pill-drc");
  if (drc) {
    const layoutErrs = (drc.violations || []).filter(
      (v) => v.severity === "error" && v.type !== "unconnected_items"
    ).length;
    pDrc.textContent = `DRC: ${layoutErrs} layout err`;
    pDrc.className = `pill ${layoutErrs === 0 ? "pill-ok" : "pill-err"}`;
  }

  const pSpec = $("pill-spec");
  if (ds) {
    pSpec.textContent = ds.passed
      ? `Datasheet: PASS${ds.warning_count ? ` (${ds.warning_count} warn)` : ""}`
      : `Datasheet: ${ds.error_count} err`;
    pSpec.className = `pill ${ds.passed ? (ds.warning_count ? "pill-warn" : "pill-ok") : "pill-err"}`;
  }

  const pBom = $("pill-bom");
  pBom.textContent = `${comps.length} parts · $${totalBom.toFixed(2)}`;
  pBom.className = "pill pill-ok";
}

function renderExports(b) {
  const dl = b.downloads || {};
  const map = {
    "dl-gerbers": dl.gerbers_zip,
    "dl-bom": dl.bom_csv,
    "dl-cpl": dl.cpl_csv,
    "dl-pcb": dl.kicad_pcb,
    "dl-sch": dl.kicad_sch,
  };
  for (const [id, href] of Object.entries(map)) {
    const el = $(id);
    if (href) {
      el.href = href;
      el.classList.remove("disabled");
    } else {
      el.href = "#";
      el.classList.add("disabled");
    }
  }
}

function renderChat(b) {
  const feed = $("chat-feed");
  feed.innerHTML = "";
  for (const m of b.history || []) {
    const div = document.createElement("div");
    div.className = `msg msg-${m.role}`;
    div.innerHTML = `<div class="msg-meta">${escapeHtml(m.role)} · ${escapeHtml(m.mode || "")}</div><div>${escapeHtml(m.text)}</div>`;
    feed.appendChild(div);
  }
  feed.scrollTop = feed.scrollHeight;
}

function renderWhyPanel(b) {
  const ir = b.ir;
  const ds = b.datasheet_report;
  const rs = b.route_stats;
  let html = "";

  html += `<div class="card">
    <h4>${escapeHtml(ir.project_name)} (v${b.version})</h4>
    <p>${escapeHtml(ir.summary_simple)}</p>
    <p class="muted">Board: ${ir.board?.width_mm ?? 50} &times; ${ir.board?.height_mm ?? 35} mm · ${ir.board?.layers ?? 2}-layer FR4` +
    (rs ? ` · ${rs.segments_added} copper traces, ${rs.vias_added} vias` : "") +
    `</p>
  </div>`;

  if (ir.power_rails && ir.power_rails.length) {
    html += `<div class="card"><h4>Power Flow</h4>`;
    for (const r of ir.power_rails) {
      html += `<div class="decision-item"><div class="decision-title">${escapeHtml(r.net_name)} (${r.voltage_v}V, up to ${r.max_current_ma}mA)</div>` +
        `<div class="decision-body">Source: ${escapeHtml(r.source_ref || "input")}${r.notes ? " — " + escapeHtml(r.notes) : ""}</div></div>`;
    }
    html += `</div>`;
  }

  if (ir.decisions && ir.decisions.length) {
    html += `<div class="card"><h4>Why These Engineering Choices Were Made</h4>`;
    for (const d of ir.decisions) {
      html += `<div class="decision-item"><div class="decision-title">${escapeHtml(d.topic)}</div>` +
        `<div class="decision-body"><strong>${escapeHtml(d.choice)}</strong>${d.why_simple ? " — " + escapeHtml(d.why_simple) : ""}` +
        `${d.tradeoffs ? `<div class="muted">Trade-off: ${escapeHtml(d.tradeoffs)}</div>` : ""}` +
        `${d.datasheet_ref ? `<div class="finding-ref">Ref: ${escapeHtml(d.datasheet_ref)}</div>` : ""}</div></div>`;
    }
    html += `</div>`;
  }

  if (ds) {
    html += `<div class="card"><h4>Datasheet &amp; Electrical Sanity Checks</h4>`;
    if (!ds.findings || ds.findings.length === 0) {
      html += `<p style="color:#86efac;">All datasheet rules passed (0 errors, 0 warnings).</p>`;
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
    rows += `<tr>
      <td><strong>${escapeHtml(c.ref)}</strong></td>
      <td>${escapeHtml(c.value || c.name)}<br/><span class="muted">${escapeHtml(c.footprint)}</span></td>
      <td>${escapeHtml(src.lcsc_part || "—")} ${badge}</td>
      <td>$${price.toFixed(3)}</td>
    </tr>`;
  }
  $("bom-table-wrap").innerHTML = `
    <table class="data-table">
      <thead><tr><th>Ref</th><th>Part / Package</th><th>LCSC</th><th>Est.</th></tr></thead>
      <tbody>${rows}</tbody>
      <tfoot><tr><td colspan="3"><strong>Total Estimated BOM</strong></td><td><strong>$${total.toFixed(2)}</strong></td></tr></tfoot>
    </table>
  `;
}

function renderDiffPanel(b) {
  const pending = b.pending_edit;
  const d = pending ? pending.diff : b.diff;
  if (!d) {
    $("tab-diff").innerHTML = `<p class="muted">No edits yet on this board. Use the chat box or quick-edit buttons on the left to modify the board and inspect a PR-style hardware diff.</p>`;
    return;
  }
  let html = "";
  if (pending) {
    html += `<div class="card" style="border-color:#f59e0b;">
      <h4>Pending Staged Edit (Preview v${pending.next_version})</h4>
      <p class="muted">${escapeHtml(pending.instruction || "")}</p>
      <div style="display:flex;gap:8px;margin-top:8px;">
        <button class="btn btn-sm btn-primary" id="btn-accept-diff">Accept Changes</button>
        <button class="btn btn-sm" id="btn-reject-diff">Reject</button>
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
  const acceptBtn = $("btn-accept-diff");
  const rejectBtn = $("btn-reject-diff");
  if (acceptBtn) acceptBtn.addEventListener("click", acceptPendingDiff);
  if (rejectBtn) rejectBtn.addEventListener("click", rejectPendingDiff);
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
        <div class="muted">${Number(v.component_count || 0)} parts · ${Number(v.net_count || 0)} nets</div>
      </div>
      ${isCurrent ? "" : `<button class="btn btn-xs" data-restore-ver="${escapeHtml(v.version)}">Restore</button>`}
    </div>`;
  }).join("");
  wrap.querySelectorAll("[data-restore-ver]").forEach((btn) => {
    btn.addEventListener("click", () => restoreVersion(Number(btn.dataset.restoreVer)));
  });
}

function renderCanvas() {
  if (!state.board) return;
  const svg = $("pcb-svg");
  const wrap3d = $("preview-3d-wrap");
  if (state.canvasMode === "3d") {
    svg.classList.add("hidden");
    wrap3d.classList.remove("hidden");
    const img = $("preview-3d-img");
    img.src = `/api/boards/${state.board.board_id}/render3d?side=${state.side3d}&v=${state.board.version}&t=${Date.now()}`;
    return;
  }
  svg.classList.remove("hidden");
  wrap3d.classList.add("hidden");
  if (state.canvasMode === "pcb") {
    renderPcbSvg(state.board.pcb_geometry);
  } else {
    renderSchematicSvg(state.board.ir);
  }
}

function renderPcbSvg(geom) {
  const svg = $("pcb-svg");
  const W = geom.board_width_mm || 50;
  const H = geom.board_height_mm || 35;
  const pad = 6;
  const showFcu = $("lyr-fcu").checked;
  const showBcu = $("lyr-bcu").checked;
  const showPads = $("lyr-pads").checked;
  const showSilk = $("lyr-silk").checked;
  const hl = state.highlightedNet;

  const vw = (W + pad * 2) / state.zoom;
  const vh = (H + pad * 2) / state.zoom;
  const vx = -pad + ((W + pad * 2) - vw) / 2 - state.panX;
  const vy = -pad + ((H + pad * 2) - vh) / 2 - state.panY;
  svg.setAttribute("viewBox", `${vx} ${vy} ${vw} ${vh}`);

  let content = "";
  // Board substrate
  content += `<rect x="0" y="0" width="${W}" height="${H}" rx="1.2" fill="#0d3b2e" stroke="#facc15" stroke-width="0.3" />`;

  // Copper traces (B.Cu first, then F.Cu)
  const layers = [];
  if (showBcu) layers.push({ name: "B.Cu", color: "#3b82f6" });
  if (showFcu) layers.push({ name: "F.Cu", color: "#ef4444" });

  for (const lyr of layers) {
    for (const s of geom.segments || []) {
      if (s.layer !== lyr.name) continue;
      const dim = hl && s.net !== hl;
      const stroke = hl && s.net === hl ? "#fef08a" : lyr.color;
      content += `<line x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" stroke="${stroke}" stroke-width="${Math.max(s.width_mm, 0.28)}" stroke-linecap="round" opacity="${dim ? 0.18 : 0.92}" data-net="${escapeHtml(s.net)}" class="clickable-net" />`;
    }
  }

  // Vias
  for (const v of geom.vias || []) {
    const dim = hl && v.net !== hl;
    content += `<g opacity="${dim ? 0.2 : 1}" data-net="${escapeHtml(v.net)}" class="clickable-net">
      <circle cx="${v.x}" cy="${v.y}" r="${v.size_mm / 2}" fill="#cbd5e1" stroke="#0f172a" stroke-width="0.08" />
      <circle cx="${v.x}" cy="${v.y}" r="${v.drill_mm / 2}" fill="#0b0f17" />
    </g>`;
  }

  // Components + Pads + Silkscreen
  for (const c of geom.components || []) {
    let minX = c.x_mm - 1.5, maxX = c.x_mm + 1.5, minY = c.y_mm - 1.0, maxY = c.y_mm + 1.0;
    if (c.pads && c.pads.length) {
      minX = Math.min(...c.pads.map((p) => p.x_mm - p.width_mm / 2)) - 0.35;
      maxX = Math.max(...c.pads.map((p) => p.x_mm + p.width_mm / 2)) + 0.35;
      minY = Math.min(...c.pads.map((p) => p.y_mm - p.height_mm / 2)) - 0.35;
      maxY = Math.max(...c.pads.map((p) => p.y_mm + p.height_mm / 2)) + 0.35;
    }

    if (showSilk) {
      content += `<rect x="${minX}" y="${minY}" width="${maxX - minX}" height="${maxY - minY}" rx="0.25" fill="rgba(15, 23, 42, 0.45)" stroke="#cbd5e1" stroke-width="0.14" data-comp="${escapeHtml(c.ref)}" class="hover-comp" />`;
    }

    if (showPads) {
      for (const p of c.pads || []) {
        const isHl = hl && p.net === hl;
        const dim = hl && p.net !== hl;
        const fill = p.type === "np_thru_hole" ? "#0b0f17" : isHl ? "#fef08a" : "#eab308";
        content += `<rect x="${p.x_mm - p.width_mm / 2}" y="${p.y_mm - p.height_mm / 2}" width="${p.width_mm}" height="${p.height_mm}" rx="${p.shape === "circle" ? p.width_mm / 2 : 0.12}" fill="${fill}" stroke="#713f12" stroke-width="0.06" opacity="${dim ? 0.25 : 0.96}" data-net="${escapeHtml(p.net)}" data-comp="${escapeHtml(c.ref)}" class="clickable-net hover-comp" />`;
        if (p.drill_mm) {
          content += `<circle cx="${p.x_mm}" cy="${p.y_mm}" r="${p.drill_mm / 2}" fill="#0b0f17" pointer-events="none" />`;
        }
      }
    }

    if (showSilk) {
      content += `<text x="${(minX + maxX) / 2}" y="${minY - 0.45}" text-anchor="middle" fill="#f8fafc" font-size="1.45" font-weight="700" font-family="monospace" pointer-events="none">${escapeHtml(c.ref)}</text>`;
    }
  }

  svg.innerHTML = content;
  updateNetBanner();
}

function renderSchematicSvg(ir) {
  const svg = $("pcb-svg");
  const comps = ir.components || [];
  const cols = Math.max(3, Math.ceil(Math.sqrt(comps.length)));
  const cardW = 140, cardH = 66, gapX = 36, gapY = 30;
  const totalW = cols * (cardW + gapX) + 40;
  const rows = Math.ceil(comps.length / cols);
  const totalH = rows * (cardH + gapY) + 60;
  svg.setAttribute("viewBox", `0 0 ${totalW} ${totalH}`);

  const pos = {};
  let content = "";
  comps.forEach((c, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const x = 24 + col * (cardW + gapX);
    const y = 30 + row * (cardH + gapY);
    pos[c.ref] = { cx: x + cardW / 2, cy: y + cardH / 2 };
  });

  // Draw net links
  const palette = ["#38bdf8", "#22c55e", "#f59e0b", "#c084fc", "#f472b6"];
  (ir.nets || []).forEach((n, i) => {
    if (n.name.toUpperCase() === "GND") return;
    const refs = [...new Set((n.endpoints || []).map((e) => e.ref))].filter((r) => pos[r]);
    const color = n.is_power ? "#ef4444" : palette[i % palette.length];
    for (let k = 0; k < refs.length - 1; k++) {
      const a = pos[refs[k]], b = pos[refs[k + 1]];
      content += `<line x1="${a.cx}" y1="${a.cy}" x2="${b.cx}" y2="${b.cy}" stroke="${color}" stroke-width="1.6" opacity="0.55" data-net="${escapeHtml(n.name)}" class="clickable-net" />`;
    }
  });

  // Draw component cards
  comps.forEach((c, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const x = 24 + col * (cardW + gapX);
    const y = 30 + row * (cardH + gapY);
    content += `<g data-comp="${escapeHtml(c.ref)}" class="hover-comp">
      <rect x="${x}" y="${y}" width="${cardW}" height="${cardH}" rx="8" fill="#161f31" stroke="#38bdf8" stroke-width="1.2" />
      <text x="${x + 10}" y="${y + 20}" fill="#f8fafc" font-size="12" font-weight="700" font-family="monospace">${escapeHtml(c.ref)}</text>
      <text x="${x + 10}" y="${y + 37}" fill="#93c5fd" font-size="11">${escapeHtml((c.value || c.name).slice(0, 18))}</text>
      <text x="${x + 10}" y="${y + 53}" fill="#8ea0bc" font-size="9.5">${escapeHtml((c.footprint || "").slice(0, 22))}</text>
    </g>`;
  });

  svg.innerHTML = content;
}

function updateNetBanner() {
  const b = $("net-banner");
  if (state.highlightedNet) {
    $("net-banner-name").textContent = state.highlightedNet;
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

async function runDesign(prompt) {
  setBusy(true, "Build");
  try {
    const payload = await runJobWithSSE("/api/jobs/design", {
      prompt,
      provider: $("provider-select").value,
      auto_route: $("opt-route").checked,
      opt_in_traces: $("opt-traces").checked,
    });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false, state.board ? "Edit Board" : "Build");
  }
}

async function runEdit(instruction) {
  if (!state.board) return runDesign(instruction);
  setBusy(true, "Edit Board");
  try {
    const payload = await runJobWithSSE(`/api/jobs/boards/${state.board.board_id}/edit`, {
      instruction,
      provider: $("provider-select").value,
      auto_route: $("opt-route").checked,
      opt_in_traces: $("opt-traces").checked,
      staged: $("opt-stage") ? $("opt-stage").checked : false,
    });
    loadBoard(payload);
    // Switch inspector to Diff tab so user sees the PR-style hardware diff immediately
    switchInspectorTab("diff");
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false, "Edit Board");
  }
}

async function acceptPendingDiff() {
  if (!state.board || state.busy) return;
  setBusy(true, "Edit Board");
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/diff/accept`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false, "Edit Board");
  }
}

async function rejectPendingDiff() {
  if (!state.board || state.busy) return;
  setBusy(true, "Edit Board");
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/diff/reject`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false, "Edit Board");
  }
}

async function restoreVersion(ver) {
  if (!state.board || state.busy) return;
  setBusy(true, "Edit Board");
  try {
    const payload = await apiFetch(`/api/boards/${state.board.board_id}/history/${ver}/restore`, { method: "POST" });
    loadBoard(payload);
  } catch (err) {
    alert(err.message);
  } finally {
    setBusy(false, "Edit Board");
  }
}

async function uploadKiCadZip(file) {
  if (!file || state.busy) return;
  setBusy(true, state.board ? "Edit Board" : "Build");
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
    setBusy(false, state.board ? "Edit Board" : "Build");
  }
}

async function repositionComponent(ref, xMm, yMm) {
  if (!state.board || state.busy) return;
  setBusy(true, "Edit Board");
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
    setBusy(false, "Edit Board");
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

function bindEvents() {
  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("prompt-input").value.trim();
    if (!text || state.busy) return;
    $("prompt-input").value = "";
    if (state.board) {
      await runEdit(text);
    } else {
      await runDesign(text);
    }
  });

  document.querySelectorAll("[data-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => runDesign(btn.dataset.prompt));
  });

  document.querySelectorAll("[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => runEdit(btn.dataset.edit));
  });

  $("board-select").addEventListener("change", async (e) => {
    const id = e.target.value;
    if (!id) {
      state.board = null;
      state.highlightedNet = null;
      $("canvas-empty").classList.remove("hidden");
      $("quick-edits").classList.add("hidden");
      $("btn-submit").textContent = "Build";
      $("btn-reroute").disabled = true;
      $("pcb-svg").innerHTML = "";
      $("dl-gerbers").classList.add("disabled");
      $("dl-gerbers").href = "#";
      $("dl-bom").classList.add("disabled");
      $("dl-bom").href = "#";
      $("dl-cpl").classList.add("disabled");
      $("dl-cpl").href = "#";
      $("dl-pcb").classList.add("disabled");
      $("dl-pcb").href = "#";
      $("dl-sch").classList.add("disabled");
      $("dl-sch").href = "#";
      return;
    }
    const payload = await apiFetch(`/api/boards/${id}`);
    loadBoard(payload);
  });

  $("btn-reroute").addEventListener("click", async () => {
    if (!state.board || state.busy) return;
    setBusy(true, "Edit Board");
    try {
      const payload = await apiFetch(`/api/boards/${state.board.board_id}/route`, { method: "POST" });
      loadBoard(payload);
    } catch (err) {
      alert(err.message);
    } finally {
      setBusy(false, "Edit Board");
    }
  });

  document.querySelectorAll(".view-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".view-tabs .tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.canvasMode = btn.dataset.canvas;
      $("layer-toggles").classList.toggle("hidden", state.canvasMode !== "pcb");
      if ($("controls-3d")) $("controls-3d").classList.toggle("hidden", state.canvasMode !== "3d");
      renderCanvas();
    });
  });

  if ($("btn-upload-zip") && $("zip-upload-input")) {
    $("btn-upload-zip").addEventListener("click", () => $("zip-upload-input").click());
    $("zip-upload-input").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) uploadKiCadZip(f);
      e.target.value = "";
    });
  }

  if ($("btn-3d-top") && $("btn-3d-bottom")) {
    $("btn-3d-top").addEventListener("click", () => {
      state.side3d = "top";
      $("btn-3d-top").classList.add("active");
      $("btn-3d-bottom").classList.remove("active");
      renderCanvas();
    });
    $("btn-3d-bottom").addEventListener("click", () => {
      state.side3d = "bottom";
      $("btn-3d-bottom").classList.add("active");
      $("btn-3d-top").classList.remove("active");
      renderCanvas();
    });
  }

  if ($("btn-drag-parts")) {
    $("btn-drag-parts").addEventListener("click", () => {
      state.dragPartsMode = !state.dragPartsMode;
      $("btn-drag-parts").textContent = state.dragPartsMode ? "Drag Parts: ON" : "Drag Parts: OFF";
      $("btn-drag-parts").classList.toggle("btn-primary", state.dragPartsMode);
    });
  }

  document.querySelectorAll(".inspector-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchInspectorTab(btn.dataset.tab));
  });

  ["lyr-fcu", "lyr-bcu", "lyr-pads", "lyr-silk"].forEach((id) => {
    $(id).addEventListener("change", renderCanvas);
  });

  $("zoom-in").addEventListener("click", () => { state.zoom = Math.min(4, state.zoom * 1.25); renderCanvas(); });
  $("zoom-out").addEventListener("click", () => { state.zoom = Math.max(0.4, state.zoom / 1.25); renderCanvas(); });
  $("zoom-fit").addEventListener("click", () => { state.zoom = 1.0; state.panX = 0; state.panY = 0; renderCanvas(); });
  $("net-banner-clear").addEventListener("click", () => { state.highlightedNet = null; renderCanvas(); });

  const svg = $("pcb-svg");
  svg.addEventListener("mousedown", (e) => {
    if (state.canvasMode !== "pcb" || !state.board) return;
    if (state.dragPartsMode) {
      const compEl = e.target.closest("[data-comp]");
      if (compEl && compEl.dataset.comp) {
        const c = (state.board.pcb_geometry.components || []).find((x) => x.ref === compEl.dataset.comp);
        if (c) {
          state.draggingComp = {
            ref: c.ref,
            startClientX: e.clientX,
            startClientY: e.clientY,
            origX: Number(c.x_mm ?? c.x ?? 0),
            origY: Number(c.y_mm ?? c.y ?? 0),
            curX: Number(c.x_mm ?? c.x ?? 0),
            curY: Number(c.y_mm ?? c.y ?? 0),
          };
          return;
        }
      }
    }
    state.dragging = true;
    state.dragStart = { x: e.clientX, y: e.clientY };
  });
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
  svg.addEventListener("click", (e) => {
    if (state.dragPartsMode) return;
    const netEl = e.target.closest("[data-net]");
    if (netEl && netEl.dataset.net) {
      state.highlightedNet = state.highlightedNet === netEl.dataset.net ? null : netEl.dataset.net;
      renderCanvas();
    }
  });

  svg.addEventListener("mousemove", (e) => {
    if (state.draggingComp && state.canvasMode === "pcb" && state.board) {
      const rect = svg.getBoundingClientRect();
      const geom = state.board.pcb_geometry;
      const bw = geom.board_width_mm || geom.width_mm || 50;
      const bh = geom.board_height_mm || geom.height_mm || 40;
      const scale = (bw + 12) / (rect.width * state.zoom || 1);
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
    if (state.dragging && state.canvasMode === "pcb" && state.board) {
      const rect = svg.getBoundingClientRect();
      const geom = state.board.pcb_geometry;
      const scale = ((geom.board_width_mm || 50) + 12) / (rect.width * state.zoom || 1);
      state.panX += (e.clientX - state.dragStart.x) * scale;
      state.panY += (e.clientY - state.dragStart.y) * scale;
      state.dragStart = { x: e.clientX, y: e.clientY };
      renderCanvas();
      return;
    }
    const tip = $("pcb-tooltip");
    const compEl = e.target.closest("[data-comp]");
    if (compEl && state.board) {
      const ref = compEl.dataset.comp;
      const c = (state.board.ir?.components || []).find((x) => x.ref === ref);
      if (c) {
        const rect = $("canvas-stage").getBoundingClientRect();
        tip.style.left = `${e.clientX - rect.left + 12}px`;
        tip.style.top = `${e.clientY - rect.top + 12}px`;
        tip.innerHTML = `<strong>${escapeHtml(c.ref)}</strong> (${escapeHtml(c.value || c.name)})<br/>` +
          `${escapeHtml(c.footprint)}${c.sourcing?.lcsc_part ? " · " + escapeHtml(c.sourcing.lcsc_part) : ""}<br/>` +
          `<span class="muted">${escapeHtml(c.role_simple || "")}</span>`;
        tip.classList.remove("hidden");
        return;
      }
    }
    tip.classList.add("hidden");
  });

  // Day 11: Account & API Keys Modal
  $("btn-account")?.addEventListener("click", () => {
    $("account-modal")?.classList.remove("hidden");
    $("apikey-created")?.classList.add("hidden");
    if ($("auth-error")) $("auth-error").textContent = "";
    renderAccountModal();
  });
  $("btn-close-account")?.addEventListener("click", () => {
    $("account-modal")?.classList.add("hidden");
  });
  $("tab-auth-login")?.addEventListener("click", () => {
    state.authMode = "login";
    renderAccountModal();
  });
  $("tab-auth-register")?.addEventListener("click", () => {
    state.authMode = "register";
    renderAccountModal();
  });
  $("auth-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("auth-error");
    if (errEl) errEl.textContent = "";
    const endpoint = state.authMode === "register" ? "/api/auth/register" : "/api/auth/login";
    const body = {
      email: $("auth-email").value.trim(),
      password: $("auth-password").value,
    };
    if (state.authMode === "register") body.display_name = $("auth-name").value.trim() || null;
    try {
      await apiFetch(endpoint, { method: "POST", body: JSON.stringify(body) });
      $("auth-password").value = "";
      // Reset any board loaded from a previous workspace so prompts don't target a 404 board_id
      state.board = null;
      state.highlightedNet = null;
      $("canvas-empty")?.classList.remove("hidden");
      $("quick-edits")?.classList.add("hidden");
      if ($("btn-submit")) $("btn-submit").textContent = "Build";
      if ($("btn-reroute")) $("btn-reroute").disabled = true;
      if ($("pcb-svg")) $("pcb-svg").innerHTML = "";
      await refreshAuthState();
      await refreshBoardList();
    } catch (err) {
      if (errEl) errEl.textContent = err.message;
    }
  });
  $("btn-logout")?.addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" });
    state.board = null;
    await refreshAuthState();
    await refreshBoardList();
  });
  $("apikey-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = ($("apikey-name").value || "default").trim();
    try {
      const created = await apiFetch("/api/auth/api-keys", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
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
          <div><strong>${escapeHtml(p.lcsc_part)}</strong> · ${escapeHtml(p.mfr_part || p.description || "")}
            ${p.jlcpcb_basic ? '<span class="badge-basic">Basic</span>' : '<span class="badge-ext">Ext</span>'}
          </div>
          <div class="muted">${escapeHtml(p.package || "")} · Stock: ${Number(p.stock || 0).toLocaleString()} · $${Number(p.unit_price_usd || 0).toFixed(4)}</div>
        </div>
      `).join("");
    } catch (err) {
      box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
    }
  });
  // Pre-fill prompt input when launched from a landing-page demo card (/studio?prompt=...)
  const urlPrompt = new URLSearchParams(window.location.search).get("prompt");
  if (urlPrompt && $("prompt-input")) {
    $("prompt-input").value = urlPrompt;
    $("prompt-input").focus();
  }
}

init();
