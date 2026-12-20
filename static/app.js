const PAGE_SIZE = 50;
const STATUS_COLORS = { open: "#e5a33c", assigned: "#3b82f6", closed: "#5f6b7c" };
const STATUS_LABELS = { open: "open (待分配)", assigned: "assigned (已分配)", closed: "closed (已关闭)" };
const BUCKET_LABELS = { overdue: "<0 (已逾期)", "0-7": "0-7 天", "8-30": "8-30 天", "31-60": "31-60 天", "60+": ">60 天" };
const VIEW_TAGS = {
  pipeline: "Part 1 · Pipeline Builder",
  ontology: "Part 2 · Ontology Manager",
  workshop: "Part 3 · Workshop",
  actions: "Part 4 · Approvals & Governance",
  lineage: "Lineage · 全链路血缘",
  agent: "Agent Integration · Tools & Governance",
};

const state = {
  view: "workshop",
  metadata: null,
  filters: { statuses: [], items: [], assignee: "", facility_id: "", unassigned_only: false, high_value_only: false, max_days: null },
  sortBy: "days_until_due",
  sortDir: "asc",
  page: 0,
  selectedOrderId: null,
  lastResult: null,
  aipProposals: [],
  agentManifest: null,
  agentContext: {},
  agentBusy: false,
  lineageData: null,
};

const $ = (id) => document.getElementById(id);
let querySeq = 0;
let queryAbort = null;
let sliderTimer = null;

function scheduleRefresh(immediate = false) {
  clearTimeout(sliderTimer);
  if (immediate) refreshAll();
  else sliderTimer = setTimeout(() => refreshAll(), 120);
}

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function renderMarkdownLite(text) {
  const lines = escapeHtml(text).split("\n");
  const out = [];
  let inTable = false;
  const inline = (s) => s
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
  for (const raw of lines) {
    const line = raw.trimEnd();
    if (/^\|.+\|$/.test(line.trim())) {
      const cells = line.trim().slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
      if (!inTable) { out.push('<div class="table-wrap"><table style="margin:8px 0;">'); inTable = true; }
      out.push("<tr>" + cells.map((c) => `<td style="white-space:normal;">${inline(c)}</td>`).join("") + "</tr>");
      continue;
    }
    if (inTable) { out.push("</table></div>"); inTable = false; }
    if (/^#{1,4}\s/.test(line)) out.push(`<div style="font-weight:700;margin:8px 0 4px;color:#8ab4f8;">${inline(line.replace(/^#{1,4}\s/, ""))}</div>`);
    else if (/^[-*]\s/.test(line)) out.push(`<div style="padding-left:12px;">• ${inline(line.slice(2))}</div>`);
    else out.push(`<div>${inline(line) || "&nbsp;"}</div>`);
  }
  if (inTable) out.push("</table></div>");
  return out.join("");
}

function toast(message, type = "success", title = "") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.innerHTML = `<div class="toast-title">${title || (type === "success" ? "执行成功" : "操作被拦截")}</div><div>${escapeHtml(message)}</div>`;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 6000);
}

function statusBadge(status) {
  return `<span class="badge badge-${status}">${status}</span>`;
}

function riskBadge(risk) {
  return `<span class="risk-badge risk-${risk || "none"}">${risk || "none"}</span>`;
}

function getRole() {
  const opt = $("userSelect").selectedOptions[0];
  return opt ? opt.dataset.role : "viewer";
}

function getActor() {
  return $("userSelect").value;
}

async function init() {
  document.body.classList.add("view-workshop");
  state.metadata = await api("/api/metadata");
  renderFilterOptions();
  renderOntologySchema();
  bindEvents();
  await Promise.all([refreshAll(), refreshCounts()]);
}

async function switchView(view) {
  if (view === "objectset") { openObjectSetModal(); return; }
  state.view = view;
  document.body.className = `view-${view}`;
  document.querySelectorAll(".view-section").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  document.querySelectorAll(".flow-node").forEach((n) => n.classList.toggle("active", n.dataset.view === view));
  $("viewTag").textContent = VIEW_TAGS[view] || "";
  window.scrollTo({ top: 0, behavior: "smooth" });
  try {
    if (view === "pipeline") await loadPipelineStatus();
    if (view === "ontology") await loadOntologyStatus();
    if (view === "actions") await Promise.all([loadApprovals(), loadAudit(), refreshCounts()]);
    if (view === "lineage") await loadLineageView();
    if (view === "agent") await loadAgentView();
  } catch (e) {
    toast(e.message, "error", "加载视图失败");
  }
}

async function refreshCounts() {
  const os = await api("/api/ontology/status");
  const ps = await api("/api/pipeline/status");
  $("flowDsCount").textContent = ps.dataset_rows ?? "-";
  $("flowObjCount").textContent = os.object_orders ?? "-";
  $("flowOntVersion").textContent = os.version ?? 1;
  $("flowPendingCount").textContent = os.pending_approvals ?? 0;
  $("flowAuditCount").textContent = os.audit_count ?? 0;
}

function openObjectSetModal() {
  const active = Object.fromEntries(Object.entries(state.filters).filter(([, v]) => v !== null && v !== false && v !== "" && !(Array.isArray(v) && v.length === 0)));
  $("objectSetJson").textContent = JSON.stringify({ object_type: "Order", filters: active, sort: { property: state.sortBy, direction: state.sortDir } }, null, 2);
  $("objectSetCount").textContent = state.lastResult ? state.lastResult.total : "-";
  $("objectSetModal").classList.remove("hidden");
}

/* ---------- Part 1 · Pipeline ---------- */
async function loadPipelineStatus() {
  const ps = await api("/api/pipeline/status");
  $("flowDsCount").textContent = ps.dataset_rows ?? "-";
  const diffCols = new Set(["orderId", "dueDateTime", "orderPlacementDate"]);
  $("rawSourcesGrid").innerHTML = ps.sources.map((s) => `
    <div class="raw-card">
      <h4>${escapeHtml(s.label)}</h4>
      <div class="muted" style="font-size:11px;"><code>${escapeHtml(s.file)}</code> · ${s.rows} 行</div>
      <div class="muted" style="font-size:11px;margin-top:4px;">${escapeHtml(s.note)}</div>
      <div class="raw-cols">${s.columns.map((c) => `<span class="raw-col ${diffCols.has(c) ? "diff" : ""}">${escapeHtml(c)}</span>`).join("")}</div>
      <div class="raw-sample"><strong>样例首行:</strong><br>${escapeHtml(JSON.stringify(s.sample[0] || {}))}</div>
    </div>`).join("");
  if (ps.logs.length) $("pipelineLogs").textContent = ps.logs.join("\n");
  $("allOrdersMeta").textContent = `(共 ${ps.dataset_rows ?? 0} 行，预览前 ${ps.preview.length} 行)`;
  $("allOrdersHead").innerHTML = ps.unified_columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
  $("allOrdersBody").innerHTML = ps.preview.map((r) => `<tr style="cursor:default">${ps.unified_columns.map((c) => `<td>${escapeHtml(r[c] ?? "")}</td>`).join("")}</tr>`).join("");
}

/* ---------- Part 2 · Ontology Manager & Schema Proposals ---------- */
function renderOntologySchema() {
  const { object_types, link_types, actions } = state.metadata;
  $("objectNetworkGrid").innerHTML = link_types.map((l) => `
    <div class="schema-card">
      <h4>Link: ${escapeHtml(l.name)} (${l.cardinality})</h4>
      <div><strong>${l.source}</strong> .${l.source_key} ── <strong>${l.target}</strong> .${l.target_key}</div>
      <div class="muted" style="margin-top:6px;line-height:1.5;">${escapeHtml(l.description || "")}</div>
      <div class="muted" style="margin-top:4px;font-size:11px;">正向: <code>${l.forward_property}</code> · 反向: <code>${l.reverse_property}</code></div>
    </div>`).join("");

  $("schemaOutput").innerHTML = Object.entries(object_types).map(([name, ot]) => `
    <div class="schema-card">
      <h4>Object Type: ${name}</h4>
      <div class="muted">Backing: <code>${ot.backing_dataset}</code> → <code>${ot.object_table}</code></div>
      <div class="muted">PK: <code>${ot.primary_key}</code> · Title: <code>${ot.title_property}</code></div>
      <ul>${ot.properties.map((p) => `<li><code>${p.name}</code> (${p.type}) ${p.derived ? `<span class="tag">派生: ${escapeHtml(p.expression)}</span>` : ""} ${p.added_via_proposal ? '<span class="tag">提案合并</span>' : ""}</li>`).join("")}</ul>
    </div>`).join("");

  $("actionDefsGrid").innerHTML = Object.entries(actions).map(([k, a]) => `
    <div class="schema-card">
      <h4>${escapeHtml(a.label)} (<code>${k}</code>)</h4>
      <div class="muted">Target: <code>${a.target}</code> · ${escapeHtml(a.description)}</div>
      <ul>${a.guardrails.map((g) => `<li>${escapeHtml(g)}</li>`).join("")}</ul>
    </div>`).join("");
}

async function loadOntologyStatus() {
  state.metadata = await api("/api/metadata");
  renderOntologySchema();
  const os = await api("/api/ontology/status");
  $("flowOntVersion").textContent = os.version;
  $("ontologyVersionTag").textContent = `v${os.version}`;
  $("flowObjCount").textContent = os.object_orders ?? "-";
  const banner = $("ontologySyncBanner");
  if (os.dataset_orders !== os.object_orders) {
    banner.className = "sync-banner warn";
    banner.textContent = `数据集 (${os.dataset_orders} 行) 与 Order 对象 (${os.object_orders} 个) 不一致，请点击“重新索引本体”。`;
  } else {
    banner.className = "sync-banner ok";
    banner.textContent = `本体 v${os.version} 索引正常：${JSON.stringify(os.object_counts)}；待审批 ${os.pending_approvals} 条。`;
  }
  $("ontologyLogs").textContent = os.logs.length ? os.logs.join("\n") : "本体已在启动时完成索引。";
  renderSchemaProposals(state.metadata.schema_proposals || []);
}

function renderSchemaProposals(proposals) {
  $("schemaProposalsBody").innerHTML = proposals.slice().reverse().map((p) => `
    <tr style="cursor:default">
      <td><code>${p.proposal_id.slice(0, 8)}</code></td>
      <td>${escapeHtml(p.object_type)}</td>
      <td><code>${escapeHtml(p.name)}</code> (${escapeHtml(p.label)})</td>
      <td>${escapeHtml(p.type)}</td>
      <td>${escapeHtml(p.author)}</td>
      <td>${p.status === "pending" ? '<span class="badge badge-open">pending</span>' : p.status === "approved" ? '<span class="badge badge-assigned">approved</span>' : '<span class="badge badge-closed">rejected</span>'}</td>
      <td>${escapeHtml(p.reviewer || "-")} ${p.decision_comment ? "· " + escapeHtml(p.decision_comment) : ""}</td>
      <td>${p.status === "pending" ? `<button class="btn btn-sm btn-success" data-proposal="${p.proposal_id}" data-decision="approve">合并</button> <button class="btn btn-sm" data-proposal="${p.proposal_id}" data-decision="reject">驳回</button>` : "-"}</td>
    </tr>`).join("") || `<tr style="cursor:default"><td colspan="8" class="muted" style="text-align:center;padding:16px;">暂无模型变更提案。可在上方提交一个试试（例如 Order 增加 customer_tier）。</td></tr>`;
  $("schemaProposalsBody").querySelectorAll("button[data-proposal]").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        const res = await api("/api/actions/invoke", {
          method: "POST",
          body: JSON.stringify({ action_type: "review_schema_proposal", proposal_id: b.dataset.proposal, decision: b.dataset.decision, actor: getActor(), role: getRole() }),
        });
        toast(res.message, "success", "模型审批完成");
        await loadOntologyStatus();
        await refreshCounts();
      } catch (e) { toast(e.message, "error", "模型审批被拦截"); }
    });
  });
}

/* ---------- Part 3 · Workshop ---------- */
function renderFilterOptions() {
  const { items, assignees, facilities, team } = state.metadata.filter_options;
  const selectedItems = new Set(state.filters.items);
  $("itemFilters").innerHTML = items.map((it) => `<label><input type="checkbox" name="item" value="${escapeHtml(it)}" ${selectedItems.has(it) ? "checked" : ""}> ${escapeHtml(it)}</label>`).join("");
  $("assigneeFilter").innerHTML = `<option value="">全部负责人</option>` + assignees.map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a)}</option>`).join("");
  $("facilityFilter").innerHTML = `<option value="">全部履约中心</option>` + (facilities || []).map((f) => `<option value="${f.facility_id}">${escapeHtml(f.facility_name)} (${f.facility_id})</option>`).join("");
  const prev = $("modalAssigneeSelect").value;
  $("modalAssigneeSelect").innerHTML = team.filter((m) => m.active).map((m) => `<option value="${escapeHtml(m.name)}">${escapeHtml(m.name)} (${m.employee_id} · 在手 ${m.active_orders} 单)</option>`).join("");
  if (prev) $("modalAssigneeSelect").value = prev;
}

async function refreshFilterOptions() {
  const meta = await api("/api/metadata");
  state.metadata = meta;
  const a = $("assigneeFilter").value, f = $("facilityFilter").value;
  renderFilterOptions();
  $("assigneeFilter").value = a;
  $("facilityFilter").value = f;
}

async function refreshAll() {
  const seq = ++querySeq;
  if (queryAbort) queryAbort.abort();
  const controller = new AbortController();
  queryAbort = controller;
  try {
    const result = await api("/api/objectset/query", {
      method: "POST",
      signal: controller.signal,
      body: JSON.stringify({ filters: { ...state.filters }, sort_by: state.sortBy, sort_dir: state.sortDir, limit: PAGE_SIZE, offset: state.page * PAGE_SIZE }),
    });
    if (seq !== querySeq) return;
    state.lastResult = result;
    renderKpis(result.kpis, result.total);
    renderPieChart(result.status_counts, result.total);
    renderBarChart(result.due_buckets);
    renderTable(result);
  } catch (e) {
    if (e.name === "AbortError" || seq !== querySeq) return;
    toast(e.message, "error", "筛选查询失败");
  }
}

function renderKpis(kpis, total) {
  $("flowCount").textContent = total;
  $("kpiTotal").textContent = total;
  $("kpiOpen").textContent = kpis.open_cnt || 0;
  $("kpiUnassigned").textContent = kpis.unassigned_cnt || 0;
  $("kpiRisk").textContent = kpis.at_risk_cnt || 0;
  $("kpiHighValue").textContent = kpis.high_value_cnt || 0;
  $("kpiClosed").textContent = kpis.closed_cnt || 0;
}

function renderTable(result) {
  $("tableCount").textContent = `(共 ${result.total} 个对象)`;
  $("ordersTbody").innerHTML = result.rows.map((r) => `
    <tr data-id="${escapeHtml(r.order_id)}" class="${r.order_id === state.selectedOrderId ? "selected" : ""}">
      <td>${escapeHtml(r.customer_name)}</td>
      <td><strong>${escapeHtml(r.item_name)}</strong></td>
      <td>${statusBadge(r.status)}</td>
      <td>${riskBadge(r.risk_level)}</td>
      <td>${r.assignee ? escapeHtml(r.assignee) : '<span class="muted">未分配</span>'}</td>
      <td><span class="src-tag">${escapeHtml(r.facility_id || "-")}</span></td>
      <td class="num ${r.status !== "closed" && r.days_until_due <= 7 ? "risk-text" : ""}">${r.days_until_due}</td>
      <td class="num">$${(r.total_amount ?? 0).toLocaleString()}</td>
    </tr>`).join("") || `<tr><td colspan="8" class="muted" style="text-align:center;padding:24px;">没有匹配的 Order 对象</td></tr>`;
  $("ordersTbody").querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => selectOrder(tr.dataset.id)));
  const start = result.total === 0 ? 0 : state.page * PAGE_SIZE + 1;
  const end = Math.min((state.page + 1) * PAGE_SIZE, result.total);
  $("pageInfo").textContent = `第 ${start} - ${end} 条 / 共 ${result.total} 条`;
  $("prevPage").disabled = state.page === 0;
  $("nextPage").disabled = end >= result.total;
}

function renderPieChart(counts, total) {
  const entries = ["open", "assigned", "closed"].map((s) => ({ key: s, value: counts[s] || 0 })).filter((e) => e.value > 0);
  if (!total || !entries.length) { $("pieChart").innerHTML = `<div class="muted">暂无数据</div>`; return; }
  const cx = 95, cy = 95, r = 56, circumference = 2 * Math.PI * r;
  let offset = 0;
  const gap = entries.length > 1 ? Math.min(2, circumference * 0.004) : 0;
  const rings = entries.map((e) => {
    const len = Math.max(0, (e.value / total) * circumference - gap);
    const el = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${STATUS_COLORS[e.key]}" stroke-width="28" stroke-dasharray="${len.toFixed(3)} ${(circumference - len).toFixed(3)}" stroke-dashoffset="${(-offset).toFixed(3)}" transform="rotate(-90 ${cx} ${cy})"><title>${STATUS_LABELS[e.key]}: ${e.value}</title></circle>`;
    offset += (e.value / total) * circumference;
    return el;
  }).join("");
  const legend = entries.map((e) => `<div class="legend-item"><span class="legend-dot" style="background:${STATUS_COLORS[e.key]}"></span><span>${STATUS_LABELS[e.key]}: <strong style="color:#fff">${e.value}</strong> (${((e.value / total) * 100).toFixed(1)}%)</span></div>`).join("");
  $("pieChart").innerHTML = `<div class="pie-wrap"><svg width="190" height="190" viewBox="0 0 190 190">${rings}<text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="#fff" font-size="22" font-weight="700">${total}</text><text x="${cx}" y="${cy + 15}" text-anchor="middle" fill="#a7b1bf" font-size="11">Orders</text></svg><div class="chart-legend">${legend}</div></div>`;
}

function renderBarChart(buckets) {
  const maxTotal = Math.max(1, ...buckets.map((b) => b.total));
  const W = 560, H = 190, padL = 34, padB = 34, padT = 16, plotH = H - padB - padT;
  const groupW = (W - padL - 16) / buckets.length, barW = Math.min(54, groupW * 0.6);
  const grid = [0, 0.5, 1].map((r) => { const y = padT + plotH * (1 - r); return `<line x1="${padL}" y1="${y}" x2="${W - 8}" y2="${y}" stroke="#333c48" stroke-dasharray="3,3"/><text x="${padL - 6}" y="${y + 4}" text-anchor="end" fill="#a7b1bf" font-size="10">${Math.round(maxTotal * r)}</text>`; }).join("");
  const bars = buckets.map((b, i) => {
    const x = padL + i * groupW + (groupW - barW) / 2;
    let y = padT + plotH;
    const segs = ["closed", "assigned", "open"].map((s) => { const h = (b[s] / maxTotal) * plotH; y -= h; return b[s] ? `<rect x="${x}" y="${y}" width="${barW}" height="${h}" fill="${STATUS_COLORS[s]}"><title>${BUCKET_LABELS[b.bucket]} · ${s}: ${b[s]}</title></rect>` : ""; }).join("");
    return `${segs}<text x="${x + barW / 2}" y="${y - 5}" text-anchor="middle" fill="#dce0e6" font-size="11" font-weight="600">${b.total || ""}</text><text x="${x + barW / 2}" y="${H - 14}" text-anchor="middle" fill="${b.bucket === "0-7" || b.bucket === "overdue" ? "#ff8a8e" : "#a7b1bf"}" font-size="11">${BUCKET_LABELS[b.bucket]}</text>`;
  }).join("");
  $("barChart").innerHTML = `<div style="width:100%"><svg width="100%" height="180" viewBox="0 0 ${W} ${H}">${grid}${bars}</svg><div style="display:flex;justify-content:center;gap:18px;"><span class="legend-item"><span class="legend-dot" style="background:${STATUS_COLORS.open}"></span>open</span><span class="legend-item"><span class="legend-dot" style="background:${STATUS_COLORS.assigned}"></span>assigned</span><span class="legend-item"><span class="legend-dot" style="background:${STATUS_COLORS.closed}"></span>closed</span></div></div>`;
}

async function selectOrder(orderId) {
  state.selectedOrderId = orderId;
  document.querySelectorAll("#ordersTbody tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.id === orderId));
  const d = await api(`/api/objects/Order/${encodeURIComponent(orderId)}`);
  const o = d.order;
  $("detailEmpty").classList.add("hidden");
  $("detailContent").classList.remove("hidden");
  $("detailItem").textContent = o.item_name;
  $("detailStatus").innerHTML = `${statusBadge(o.status)} ${riskBadge(o.risk_level)}`;
  $("detailId").textContent = o.order_id;

  const hints = [];
  if (o.status === "closed") hints.push("订单已关闭，不可再修改");
  else {
    if (!o.assignee) hints.push("无负责人：需先 Reassign 才能关闭");
    if (o.total_amount >= 3000) hints.push(`高价值订单 ($${o.total_amount.toLocaleString()})：直接 Close 会被拦截，需提交审批`);
  }
  $("actionGuardHint").textContent = hints.join("；");

  const fields = [
    ["Status / Risk", `${o.status} / ${o.risk_level}`],
    ["Total Amount (派生)", `$${(o.total_amount ?? 0).toLocaleString()} (${o.quantity} × $${o.unit_price})`],
    ["Days Until Due", `${o.days_until_due} 天 (${o.order_due_date})`],
    ["Assignee / Emp ID", `${o.assignee || "未分配"} / ${o.assignee_employee_id || "-"}`],
    ["Facility / Source", `${o.facility_id} / ${o.source_system}`],
    ["Customer ID", o.consolidated_customer_id],
  ];
  $("propList").innerHTML = fields.map(([k, v]) => `<div class="prop-item"><div class="prop-key">${k}</div><div class="prop-val">${escapeHtml(v)}</div></div>`).join("");

  $("linkedCustomer").innerHTML = d.customer ? `<div class="cust-card"><strong>Customer:</strong> ${escapeHtml(d.customer.customer_name)} <span class="muted">(未关闭 ${d.customer_active_orders} 单)</span></div>` : "";
  $("linkedEmployee").innerHTML = d.employee ? `<div class="cust-card"><strong>Employee:</strong> ${escapeHtml(d.employee.name)} (${d.employee.employee_id} · ${d.employee.active ? "在职" : "离职"})</div>` : "";
  $("linkedFacility").innerHTML = d.facility ? `<div class="cust-card"><strong>Facility:</strong> ${escapeHtml(d.facility.facility_name)} (${d.facility.facility_id} · ${escapeHtml(d.facility.region)})</div>` : "";
  $("linkedApprovals").innerHTML = (d.approvals || []).length
    ? `<div class="cust-card"><strong>Approvals:</strong>${d.approvals.map((a) => `<div style="margin-top:4px;"><code>${a.approval_id.slice(0, 8)}</code> ${statusBadge(a.status === "pending" ? "open" : a.status === "approved" ? "assigned" : "closed")} ${escapeHtml(a.status)} · ${escapeHtml(a.requester)}</div>`).join("")}</div>`
    : "";
}

async function runAction(actionType, extra = {}) {
  if (!state.selectedOrderId) return;
  try {
    const res = await api("/api/actions/invoke", {
      method: "POST",
      body: JSON.stringify({ action_type: actionType, order_id: state.selectedOrderId, actor: getActor(), role: getRole(), ...extra }),
    });
    toast(res.message, "success", `${actionType} 成功`);
    await refreshAll();
    await refreshFilterOptions();
    await selectOrder(state.selectedOrderId);
    await refreshCounts();
  } catch (e) {
    toast(e.message, "error", `${actionType} 被拒绝`);
  }
}

async function openInstanceLineage() {
  if (!state.selectedOrderId) return;
  const d = await api(`/api/lineage/instance/Order/${encodeURIComponent(state.selectedOrderId)}`);
  const steps = d.steps.map((s) => `<div class="timeline-item"><strong>${escapeHtml(s.stage)}</strong><div class="muted">${escapeHtml(s.detail)}</div></div>`).join("");
  const events = [...d.approvals.map((a) => ({ ts: a.created_at, html: `<strong>审批单 ${a.approval_id.slice(0, 8)}</strong> · ${escapeHtml(a.title)} · 状态 ${a.status} · 申请人 ${escapeHtml(a.requester)} → 审批人 ${escapeHtml(a.approver || "待处理")}` })),
    ...d.audits.map((a) => ({ ts: a.timestamp, cls: a.outcome === "SUCCESS" ? "success" : "rejected", html: `<strong>${escapeHtml(a.action_type)}</strong> (${a.outcome}) · ${escapeHtml(a.actor)} [${escapeHtml(a.role)}]<div>${escapeHtml(a.message)}</div>${a.before_value || a.after_value ? `<div class="diff-box">before: ${escapeHtml(a.before_value || "-")}<br>after: ${escapeHtml(a.after_value || "-")}</div>` : ""}` }))]
    .sort((a, b) => a.ts.localeCompare(b.ts));
  $("instanceLineageContent").innerHTML = `
    <h4 style="margin:0 0 8px;">${escapeHtml(d.title)} <code>${escapeHtml(d.object_id)}</code></h4>
    <div class="timeline">${steps}</div>
    <h4>治理与变更时间线 (${events.length})</h4>
    <div class="timeline">${events.map((e) => `<div class="timeline-item ${e.cls || ""}">${e.html}</div>`).join("") || '<span class="muted">暂无变更记录</span>'}</div>`;
  $("instanceLineageModal").classList.remove("hidden");
}

/* ---------- Part 4 · Approvals & Audit ---------- */
async function loadApprovals() {
  const status = $("approvalStatusFilter").value;
  const { requests } = await api(`/api/approvals${status ? `?status=${status}` : ""}`);
  $("approvalsTbody").innerHTML = requests.map((r) => `
    <tr style="cursor:default">
      <td><code>${r.approval_id.slice(0, 8)}</code></td>
      <td>${escapeHtml(r.title)}</td>
      <td><code style="font-size:10px;">${escapeHtml(r.target_order_id.slice(0, 14))}…</code></td>
      <td>${escapeHtml(r.requester)}<div class="muted" style="font-size:10px;">${escapeHtml(r.requester_role)}</div></td>
      <td style="white-space:normal;max-width:180px;">${escapeHtml(r.reason)}</td>
      <td>${r.status === "pending" ? '<span class="badge badge-open">pending</span>' : r.status === "approved" ? '<span class="badge badge-assigned">approved</span>' : '<span class="badge badge-closed">rejected</span>'}</td>
      <td>${escapeHtml(r.approver || "-")}<div class="muted" style="font-size:10px;">${escapeHtml(r.decision_comment || "")}</div></td>
      <td>${r.status === "pending" ? `<button class="btn btn-sm btn-success" data-appr="${r.approval_id}" data-act="approve_request">批准</button> <button class="btn btn-sm" data-appr="${r.approval_id}" data-act="reject_request">驳回</button>` : "-"}</td>
    </tr>`).join("") || `<tr style="cursor:default"><td colspan="8" class="muted" style="text-align:center;padding:20px;">当前状态下暂无审批单。去 Part 3 选一笔高价值订单（≥$3,000）点击“申请关闭审批”试试！</td></tr>`;
  $("approvalsTbody").querySelectorAll("button[data-appr]").forEach((b) => {
    b.addEventListener("click", async () => {
      const comment = prompt(b.dataset.act === "approve_request" ? "审批意见（可选）:" : "驳回原因（可选）:", b.dataset.act === "approve_request" ? "核验无误，同意关闭" : "");
      if (comment === null) return;
      try {
        const res = await api("/api/actions/invoke", {
          method: "POST",
          body: JSON.stringify({ action_type: b.dataset.act, approval_id: b.dataset.appr, decision_comment: comment, actor: getActor(), role: getRole() }),
        });
        toast(res.message, "success", "审批完成");
        await Promise.all([loadApprovals(), loadAudit(), refreshAll(), refreshCounts()]);
      } catch (e) { toast(e.message, "error", "审批被拦截"); }
    });
  });
}

async function loadAudit() {
  const { logs } = await api("/api/audit");
  $("flowAuditCount").textContent = logs.length;
  $("auditTbody").innerHTML = logs.map((l) => {
    const ok = l.outcome === "SUCCESS";
    const diff = (l.before_value || l.after_value) ? `<div class="diff-box">- ${escapeHtml(l.before_value || "")}<br>+ ${escapeHtml(l.after_value || "")}</div>` : '<span class="muted">-</span>';
    return `<tr style="cursor:default">
      <td class="muted">${new Date(l.timestamp).toLocaleString("zh-CN", { hour12: false })}</td>
      <td><code>${escapeHtml(l.actor)}</code></td>
      <td>${escapeHtml(l.role)}</td>
      <td><code>${escapeHtml(l.action_type)}</code></td>
      <td class="muted" style="max-width:110px;overflow:hidden;text-overflow:ellipsis;" title="${escapeHtml(l.object_id)}">${escapeHtml(l.object_id.slice(0, 12))}…</td>
      <td>${l.approval_id ? `<code>${l.approval_id.slice(0, 8)}</code>` : "-"}</td>
      <td>${ok ? '<span class="badge badge-assigned">SUCCESS</span>' : '<span class="badge badge-open" style="background:rgba(205,66,70,0.2);color:#ff8a8e;">REJECTED</span>'}</td>
      <td style="white-space:normal;min-width:200px;">${escapeHtml(l.message)}</td>
      <td style="white-space:normal;min-width:180px;">${diff}</td>
    </tr>`;
  }).join("") || `<tr style="cursor:default"><td colspan="9" class="muted" style="text-align:center;padding:20px;">暂无审计记录。</td></tr>`;
}

async function loadAipInsights() {
  $("aipOutput").innerHTML = `<div class="muted">AIP 正在读取 Order Object Set...</div>`;
  const data = await api("/api/aip/insights");
  $("aipExecuteBtn").disabled = !data.proposals.length;
  $("aipOutput").innerHTML = `<div class="aip-summary"><strong>AIP 结论：</strong>${escapeHtml(data.summary)}</div><div class="proposal-list">${data.proposals.map((p) => `<div class="proposal-card"><strong>${escapeHtml(p.item_name)}</strong> <span class="risk-text">${p.days_until_due} 天</span><div class="muted">${escapeHtml(p.customer_name)}</div><div style="margin-top:6px;">建议: <strong style="color:#8ab4f8">${escapeHtml(p.suggested_assignee)}</strong></div><div class="proposal-reason">${escapeHtml(p.reason)}</div></div>`).join("") || '<div class="muted">暂无待转派高危订单。</div>'}</div>`;
}

/* ---------- Lineage View ---------- */
async function loadLineageView() {
  const g = await api("/api/lineage");
  state.lineageData = g;
  $("lineageStats").innerHTML = [
    ["数据源 (Sources)", g.stats.sources], ["数据集 (Datasets)", g.stats.datasets],
    ["对象类型 (Object Types)", g.stats.object_types], ["动作 (Actions)", g.stats.actions],
  ].map(([l, v]) => `<div class="kpi-card"><div class="kpi-label">${l}</div><div class="kpi-value">${v}</div><div class="kpi-sub">本体版本 v${g.version}</div></div>`).join("");

  const layers = [
    ["source", "1. Sources"], ["transform", "2. Transforms"], ["dataset", "3. Datasets"],
    ["object_type", "4. Object Types"], ["consumer", "5. Consumers & Actions"],
  ];
  $("lineageGraph").innerHTML = layers.map(([type, title]) => {
    const nodes = g.nodes.filter((n) => n.type === type || (type === "consumer" && n.type === "action"));
    return `<div class="lineage-col"><div class="lineage-col-title">${title}</div>${nodes.map((n) => `<div class="lineage-node type-${n.type}" data-node="${escapeHtml(n.id)}"><strong>${escapeHtml(n.label)}</strong><small>${escapeHtml(n.description).slice(0, 90)}</small></div>`).join("")}</div>`;
  }).join("");

  $("fieldLineageBody").innerHTML = Object.entries(g.field_lineage).map(([k, v]) => `
    <tr style="cursor:default"><td><code>${escapeHtml(k)}</code></td><td>${v.upstream.map((u) => `<code>${escapeHtml(u)}</code>`).join("<br>")}</td><td>${escapeHtml(v.rule)}</td></tr>`).join("");

  $("lineageGraph").querySelectorAll(".lineage-node").forEach((el) => {
    el.addEventListener("click", () => {
      $("lineageGraph").querySelectorAll(".lineage-node").forEach((n) => n.classList.remove("selected"));
      el.classList.add("selected");
      const node = g.nodes.find((n) => n.id === el.dataset.node);
      const upstream = g.edges.filter((e) => e.target === node.id).map((e) => e.source);
      const downstream = g.edges.filter((e) => e.source === node.id).map((e) => e.target);
      $("lineageNodeDetail").innerHTML = `<strong>${escapeHtml(node.label)}</strong> (<code>${escapeHtml(node.id)}</code>)<br>${escapeHtml(node.description)}<br><span class="muted">上游: ${upstream.map(escapeHtml).join(", ") || "无"}<br>下游: ${downstream.map(escapeHtml).join(", ") || "无"}</span>`;
    });
  });
}

/* ---------- Agent Console ---------- */
async function loadAgentView() {
  const manifest = await api("/api/agent/manifest");
  state.agentManifest = manifest;
  const rt = manifest.runtime;
  $("agentModeBadge").textContent = rt.llm_configured ? `LLM · ${rt.provider || "API"} · ${rt.model}` : "离线规划器 · 无需 API Key";
  $("agentToolsGrid").innerHTML = manifest.tools.map((t) => `<div class="schema-card"><h4><code>${escapeHtml(t.name)}</code></h4><div class="muted" style="line-height:1.5;">${escapeHtml(t.description)}</div><details style="margin-top:8px;"><summary class="muted" style="cursor:pointer;">参数 JSON Schema</summary><pre class="trace-args">${escapeHtml(JSON.stringify(t.parameters, null, 2))}</pre></details></div>`).join("");
  const origin = window.location.origin;
  $("agentCurlExample").textContent = `curl ${origin}/api/agent/manifest\ncurl -X POST ${origin}/api/agent/tools/invoke -H "Content-Type: application/json" -d '{"tool":"approvals_query","arguments":{"status":"pending"},"actor":"my-agent","role":"viewer"}'`;
  await loadAgentToolLogs();
}

async function loadAgentToolLogs() {
  const { logs } = await api("/api/agent/tool-logs");
  $("agentToolLogsBody").innerHTML = logs.slice(0, 30).map((l) => `<tr style="cursor:default"><td class="muted">${new Date(l.timestamp).toLocaleString("zh-CN", { hour12: false })}</td><td><code>${escapeHtml(l.actor)}</code></td><td>${escapeHtml(l.role)}</td><td><code>${escapeHtml(l.tool_name)}</code></td><td class="num">${l.duration_ms} ms</td><td>${l.outcome === "SUCCESS" ? '<span class="badge badge-assigned">SUCCESS</span>' : '<span class="badge badge-open">REJECTED</span>'}</td><td style="white-space:normal;" title="${escapeHtml(l.arguments)}">${escapeHtml(l.message)}</td></tr>`).join("") || `<tr style="cursor:default"><td colspan="7" class="muted" style="text-align:center;padding:20px;">暂无工具调用。</td></tr>`;
}

function appendAgentMessage(kind, text, isMarkdown = false) {
  const el = document.createElement("div");
  el.className = `agent-msg ${kind}`;
  if (isMarkdown) el.innerHTML = renderMarkdownLite(text);
  else el.textContent = text;
  $("agentMessages").appendChild(el);
  $("agentMessages").scrollTop = $("agentMessages").scrollHeight;
}

function renderAgentTrace(trace) {
  $("agentTrace").innerHTML = trace.map((t, i) => {
    const ok = t.outcome === "SUCCESS";
    let s = JSON.stringify(ok ? { arguments: t.arguments, result: t.result } : { arguments: t.arguments, code: t.code, error: t.error }, null, 2);
    if (s.length > 2600) s = s.slice(0, 2600) + "\n... (已截断)";
    return `<div class="trace-item"><div class="trace-head"><strong>${i + 1}. <code>${escapeHtml(t.tool)}</code></strong><span>${ok ? '<span class="badge badge-assigned">SUCCESS</span>' : '<span class="badge badge-open">REJECTED</span>'} <span class="muted">${t.duration_ms} ms</span></span></div><pre class="trace-args">${escapeHtml(s)}</pre></div>`;
  }).join("") || `<div class="empty-state small">本次未调用工具。</div>`;
}

async function sendAgentMessage(message) {
  const text = (message || "").trim();
  if (!text || state.agentBusy) return;
  state.agentBusy = true;
  $("agentSendBtn").disabled = true;
  $("agentInput").value = "";
  appendAgentMessage("user", text);
  const context = { ...state.agentContext };
  if (state.selectedOrderId) context.selected_order_id = state.selectedOrderId;
  try {
    const res = await api("/api/agent/chat", { method: "POST", body: JSON.stringify({ message: text, role: getRole(), actor: getActor(), context }) });
    state.agentContext = res.context || context;
    if (res.warning) appendAgentMessage("warning", `⚠ ${res.warning}`);
    appendAgentMessage("assistant", res.answer, true);
    renderAgentTrace(res.trace || []);
    if ((res.trace || []).some((t) => t.tool === "actions_invoke")) {
      await Promise.all([refreshAll(), refreshFilterOptions(), refreshCounts()]);
    }
  } catch (e) {
    appendAgentMessage("error", `调用失败：${e.message}`);
  } finally {
    state.agentBusy = false;
    $("agentSendBtn").disabled = false;
    await Promise.all([loadAgentToolLogs(), refreshCounts()]);
  }
}

async function ensureAgentOrderId() {
  if (state.selectedOrderId) return state.selectedOrderId;
  const res = await api("/api/agent/tools/invoke", { method: "POST", body: JSON.stringify({ tool: "objects_query", arguments: { object_type: "Order", filters: [{ property: "status", op: "eq", value: "open" }], limit: 1 }, actor: getActor(), role: getRole() }) });
  return res.result.rows[0]?.order_id || null;
}

async function useAgentSample(kind) {
  if (state.agentBusy) return;
  try {
    if (kind === "unassigned") return await sendAgentMessage("帮我查询一下未指派的订单");
    if (kind === "risk") return await sendAgentMessage("7天内到期且无人认领的高危订单有哪些？");
    if (kind === "approvals") return await sendAgentMessage("当前有哪些待审批申请？");
    if (kind === "lineage") return await sendAgentMessage(state.selectedOrderId ? "当前订单的血缘是什么？" : "介绍一下全局血缘");
    const oid = await ensureAgentOrderId();
    if (!oid) return toast("没有可用订单", "error");
    if (kind === "customer") await sendAgentMessage(`订单 ${oid} 属于哪个客户？`);
    else if (kind === "customerOrders") {
      if (!state.agentContext.last_customer_id) await sendAgentMessage(`订单 ${oid} 属于哪个客户？`);
      await sendAgentMessage("这个客户有多少订单？");
    } else if (kind === "reassign") await sendAgentMessage(`把订单 ${oid} 转派给 Alex Rivera`);
    else if (kind === "close") await sendAgentMessage(`关闭订单 ${oid}`);
  } catch (e) { toast(e.message, "error"); }
}

/* ---------- Events ---------- */
function bindEvents() {
  $("statusFilters").addEventListener("change", () => { state.filters.statuses = Array.from($("statusFilters").querySelectorAll("input:checked")).map((i) => i.value); state.page = 0; scheduleRefresh(true); });
  $("itemFilters").addEventListener("change", () => { state.filters.items = Array.from($("itemFilters").querySelectorAll("input:checked")).map((i) => i.value); state.page = 0; scheduleRefresh(true); });
  $("assigneeFilter").addEventListener("change", (e) => { state.filters.assignee = e.target.value; state.page = 0; scheduleRefresh(true); });
  $("facilityFilter").addEventListener("change", (e) => { state.filters.facility_id = e.target.value; state.page = 0; scheduleRefresh(true); });
  $("unassignedOnly").addEventListener("change", (e) => { state.filters.unassigned_only = e.target.checked; state.page = 0; scheduleRefresh(true); });
  $("highValueOnly").addEventListener("change", (e) => { state.filters.high_value_only = e.target.checked; state.page = 0; scheduleRefresh(true); });
  const onSlider = (imm) => (e) => { const v = Number(e.target.value); $("maxDaysVal").textContent = v >= 90 ? "不限" : `${v} 天`; state.filters.max_days = v >= 90 ? null : v; state.page = 0; scheduleRefresh(imm); };
  $("maxDaysFilter").addEventListener("input", onSlider(false));
  $("maxDaysFilter").addEventListener("change", onSlider(true));

  document.querySelectorAll("[data-saved-set]").forEach((b) => b.addEventListener("click", () => {
    state.filters = { statuses: [], items: [], assignee: "", facility_id: "", unassigned_only: false, high_value_only: false, max_days: null };
    document.querySelectorAll(".sidebar input[type=checkbox]").forEach((c) => (c.checked = false));
    if (b.dataset.savedSet === "high_risk_unassigned") { state.filters.unassigned_only = true; state.filters.max_days = 7; state.filters.statuses = ["open", "assigned"]; $("unassignedOnly").checked = true; $("maxDaysFilter").value = 7; $("maxDaysVal").textContent = "7 天"; }
    if (b.dataset.savedSet === "high_value_active") { state.filters.high_value_only = true; $("highValueOnly").checked = true; }
    state.page = 0; scheduleRefresh(true);
  }));

  $("clearFiltersBtn").addEventListener("click", () => {
    state.filters = { statuses: [], items: [], assignee: "", facility_id: "", unassigned_only: false, high_value_only: false, max_days: null };
    document.querySelectorAll(".sidebar input[type=checkbox]").forEach((c) => (c.checked = false));
    $("assigneeFilter").value = ""; $("facilityFilter").value = ""; $("maxDaysFilter").value = 90; $("maxDaysVal").textContent = "不限";
    state.page = 0; scheduleRefresh(true);
  });
  $("sortBy").addEventListener("change", (e) => { state.sortBy = e.target.value; state.page = 0; scheduleRefresh(true); });
  $("sortDirBtn").addEventListener("click", () => { state.sortDir = state.sortDir === "asc" ? "desc" : "asc"; $("sortDirBtn").textContent = state.sortDir === "asc" ? "升序 ↑" : "降序 ↓"; state.page = 0; scheduleRefresh(true); });
  $("prevPage").addEventListener("click", () => { if (state.page > 0) { state.page--; scheduleRefresh(true); } });
  $("nextPage").addEventListener("click", () => { if ((state.page + 1) * PAGE_SIZE < (state.lastResult?.total || 0)) { state.page++; scheduleRefresh(true); } });

  $("reassignBtn").addEventListener("click", () => { if (state.selectedOrderId) { $("modalOrderId").textContent = state.selectedOrderId; $("reassignModal").classList.remove("hidden"); } });
  $("confirmReassignBtn").addEventListener("click", async () => { const a = $("modalAssigneeSelect").value; $("reassignModal").classList.add("hidden"); await runAction("reassign_order", { new_assignee: a }); });
  $("closeBtn").addEventListener("click", () => runAction("close_order"));
  $("requestCloseBtn").addEventListener("click", () => { if (state.selectedOrderId) { $("requestOrderId").textContent = state.selectedOrderId; $("requestCloseModal").classList.remove("hidden"); } });
  $("confirmRequestCloseBtn").addEventListener("click", async () => { const r = $("requestReason").value; $("requestCloseModal").classList.add("hidden"); await runAction("request_close_order", { reason: r }); });
  $("viewInstanceLineageBtn").addEventListener("click", openInstanceLineage);
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => $(b.dataset.close).classList.add("hidden")));

  $("resetBtn").addEventListener("click", async () => {
    if (!confirm("确定重置演示数据吗？将清空对象修改、审批单、模型提案与审计日志。")) return;
    await api("/api/reset", { method: "POST", body: "{}" });
    state.selectedOrderId = null; state.agentContext = {};
    $("detailEmpty").classList.remove("hidden"); $("detailContent").classList.add("hidden");
    toast("已恢复初始状态", "success", "重置完成");
    await Promise.all([refreshAll(), refreshFilterOptions(), refreshCounts()]);
    if (state.view === "actions") await Promise.all([loadApprovals(), loadAudit()]);
    if (state.view === "ontology") await loadOntologyStatus();
    if (state.view === "agent") await loadAgentToolLogs();
  });

  document.querySelectorAll(".flow-node").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  $("gotoWorkshopBtn").addEventListener("click", () => { $("objectSetModal").classList.add("hidden"); switchView("workshop"); });
  $("runPipelineBtn").addEventListener("click", async () => { $("runPipelineBtn").disabled = true; try { const r = await api("/api/pipeline/run", { method: "POST", body: "{}" }); toast(r.message, "success"); await loadPipelineStatus(); } catch (e) { toast(e.message, "error"); } finally { $("runPipelineBtn").disabled = false; } });
  $("reindexBtn").addEventListener("click", async () => { $("reindexBtn").disabled = true; try { const r = await api("/api/ontology/reindex", { method: "POST", body: "{}" }); toast(r.message, "success"); await loadOntologyStatus(); await refreshAll(); await refreshCounts(); } catch (e) { toast(e.message, "error"); } finally { $("reindexBtn").disabled = false; } });
  $("proposePropBtn").addEventListener("click", async () => {
    try {
      const r = await api("/api/actions/invoke", { method: "POST", body: JSON.stringify({ action_type: "propose_property", object_type: $("propObjectType").value, property_name: $("propName").value.trim(), label: $("propLabel").value.trim(), property_type: $("propType").value, description: $("propDesc").value.trim(), actor: getActor(), role: getRole() }) });
      toast(r.message, "success", "提案已提交");
      $("propName").value = ""; $("propLabel").value = ""; $("propDesc").value = "";
      await loadOntologyStatus();
    } catch (e) { toast(e.message, "error", "提交失败"); }
  });
  $("approvalStatusFilter").addEventListener("change", loadApprovals);
  $("aipAnalyzeBtn").addEventListener("click", loadAipInsights);
  $("aipExecuteBtn").addEventListener("click", async () => { if (!confirm("AIP 将执行前 20 条转派建议，是否继续？")) return; try { const r = await api("/api/aip/auto-assign", { method: "POST", body: "{}" }); toast(`成功转派 ${r.succeeded}/${r.executed} 笔`, "success"); await Promise.all([refreshAll(), refreshFilterOptions(), refreshCounts()]); await loadAipInsights(); } catch (e) { toast(e.message, "error"); } });

  $("agentSendBtn").addEventListener("click", () => sendAgentMessage($("agentInput").value));
  $("agentInput").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendAgentMessage($("agentInput").value); } });
  document.querySelectorAll("[data-agent-sample]").forEach((b) => b.addEventListener("click", () => useAgentSample(b.dataset.agentSample)));
}

init().catch((e) => toast(e.message, "error", "初始化失败"));
