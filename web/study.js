// 研究追溯：GLP Study 实体 + 全链路追溯。
// 研究关联已批准方案与研究负责人；通过 append-only 追溯链记录
// 方案版本 → 试剂批号 → 仪器 → 操作人（含培训资质核对）→ 报告与原始数据附件。
// 每条链在登记时冻结快照（批号/版本/编号/姓名），源记录后续修改不影响链的真实性。
import { isLoggedIn, currentOrg, api } from "./auth.js";
import { toast } from "./ui.js";
import { requestOpenProtocol } from "./lab-protocol.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ESC_MAP[c]);
}

function fmtTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

const STATUS = {
  planned: { label: "计划中" },
  ongoing: { label: "进行中" },
  completed: { label: "已完成" },
};
const LINK_LABEL = {
  protocol: "方案", reagent: "试剂/批号", equipment: "仪器", operator: "操作人", report: "报告/原始数据",
};

const state = {
  loading: false, loadError: null, message: null,
  items: [], canManage: false, canRecord: false, canAudit: false,
  statuses: [], linkTypes: [],
  view: "list",            // list | edit | detail
  current: null, links: [], trace: null,
  auditOpen: false, audit: null,
  editingDraft: null,
  linkOpts: {},            // linkType -> [{value,label}]
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/studies` : null;
}

async function loadList() {
  const base = orgPrefix();
  if (!base) return;
  state.loading = true; state.loadError = null;
  const data = await api(base);
  state.loading = false;
  if (data.ok) {
    state.items = data.items || [];
    state.canManage = !!data.canManage;
    state.canRecord = !!data.canRecord;
    state.canAudit = !!data.canAudit;
    state.statuses = data.statuses || Object.keys(STATUS);
    state.linkTypes = data.linkTypes || Object.keys(LINK_LABEL);
  } else {
    state.loadError = data.error === "network" ? data.message : (data.error || "加载失败");
  }
}

async function openDetail(id) {
  const base = orgPrefix();
  state.busy = true;
  const [d, t] = await Promise.all([api(`${base}/${id}`), api(`${base}/${id}/trace`)]);
  state.busy = false;
  if (d.ok) {
    state.current = d.study;
    state.links = d.links || [];
    state.trace = t.ok ? t : null;
    state.canManage = !!d.canManage;
    state.canRecord = !!d.canRecord;
    state.canAudit = !!d.canAudit;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: d.error === "network" ? d.message : "研究加载失败" };
  }
}

async function toggleAudit() {
  if (state.auditOpen) { state.auditOpen = false; return; }
  const data = await api(`${orgPrefix()}/${state.current.id}/audit`);
  if (data.ok) { state.audit = data.entries || []; state.auditOpen = true; }
  else state.message = { type: "error", text: "审计记录加载失败" };
}

async function loadLinkOpts(type) {
  if (state.linkOpts[type]) return state.linkOpts[type];
  const org = currentOrg();
  let opts = [];
  if (type === "protocol") {
    const d = await api(`/api/orgs/${org.id}/protocols`);
    opts = (d.items || []).map((p) => ({ value: p.id, label: `${p.protocolNo} · ${p.title}（${p.status}）` }));
  } else if (type === "reagent") {
    const d = await api(`/api/orgs/${org.id}/inventory`);
    opts = (d.items || []).map((i) => ({ value: i.id, label: `${i.name}｜批号 ${i.batch || "无"}` }));
  } else if (type === "equipment") {
    const d = await api(`/api/orgs/${org.id}/equipment`);
    opts = (d.items || []).map((e) => ({ value: e.id, label: `${e.equipNo} ${e.name}（${e.status}）` }));
  } else if (type === "operator") {
    const d = await api(`/api/orgs/${org.id}/members`);
    opts = (d.members || []).map((m) => ({ value: m.userId, label: `${m.displayName || m.username}（${m.role}）` }));
  } else if (type === "report") {
    const d = await api(`/api/orgs/${org.id}/reports`);
    opts = (d.items || []).map((r) => ({ value: r.id, label: `${r.reportNo} · ${r.title}（${r.status}）` }));
  }
  state.linkOpts[type] = opts;
  return opts;
}

// ── 渲染 ────────────────────────────────────────────────
export async function renderStudies(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">研究追溯</div>
      <div class="state-desc">登录并选择一个组织后，即可管理 GLP 研究及其全链路追溯（方案→批号→仪器→操作人→原始数据）。</div></div>`;
    return;
  }
  await loadList();
  draw(root);
}

function draw(root) {
  flushMessage();
  if (state.view === "list") drawList(root);
  else if (state.view === "edit") drawEdit(root);
  else drawDetail(root);
}

function flushMessage() {
  if (!state.message) return;
  const m = state.message;
  state.message = null;
  toast(m.text, m.type === "error" ? "error" : "ok", m.type === "error" ? 4200 : 2600);
}

function statusChip(s) {
  const st = STATUS[s] || { label: s };
  return `<span class="rpt-st rpt-st-${esc(s)}">${st.label}</span>`;
}

function drawList(root) {
  const org = currentOrg();
  const rows = state.items.map((s) => `
    <tr class="rpt-row" data-id="${s.id}">
      <td class="input-mono">${esc(s.studyNo)}</td>
      <td>${esc(s.title)}</td>
      <td class="input-mono">${esc(s.protocolNo || "—")}</td>
      <td>${esc(s.sdName || "—")}</td>
      <td>${statusChip(s.status)}</td>
      <td>${esc(s.startDate || "—")} ~ ${esc(s.endDate || "—")}</td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="inv-head">
        <div>
          <div class="card-title">研究追溯 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 全链路追溯：研究 → 方案版本 → 试剂批号 → 仪器 → 操作人（培训资质核对）→ 报告与原始数据。</div>
        </div>
        <div class="inv-head-actions">
          ${state.canManage ? `<button class="btn btn-primary btn-sm" id="st-new">新建研究</button>` : `<span class="hint">仅 SD / 组织管理员可创建</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无研究${state.canManage ? "，点击右上角新建。" : "。"}</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>编号</th><th>标题</th><th>方案</th><th>负责人</th><th>状态</th><th>起止</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
  $("#st-new", root)?.addEventListener("click", async () => {
    const prots = await loadLinkOpts("protocol");
    const ops = await loadLinkOpts("operator");
    state.editingDraft = { title: "", protocolId: "", sdId: "", startDate: "", endDate: "", summary: "", prots, ops };
    state.view = "edit";
    draw(root);
  });
  $$(".rpt-row", root).forEach((tr) => tr.addEventListener("click", () => openDetail(Number(tr.dataset.id)).then(() => draw(root))));
}

function drawEdit(root) {
  const d = state.editingDraft;
  const isNew = !d.id;
  const protOpts = (d.prots || []).map((p) => `<option value="${p.value}" ${String(d.protocolId) === String(p.value) ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  const sdOpts = (d.ops || []).map((o) => `<option value="${o.value}" ${String(d.sdId) === String(o.value) ? "selected" : ""}>${esc(o.label)}</option>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新建研究" : `编辑研究 · ${esc(d.studyNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "选择已编写方案后，创建时会自动写入第一条追溯链（方案版本快照）。" : "标题/状态/起止/摘要可修改；追溯链只增不改。"}</div>
      <label class="field"><span class="form-section-title">研究标题 *</span>
        <input class="input" id="st-title" maxlength="200" value="${esc(d.title || "")}" placeholder="如：BPH-2026 28 天经口毒性试验"></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">关联方案</span>
          <select class="select" id="st-protocol"><option value="">不关联</option>${protOpts}</select></label>
        <label class="field"><span class="form-section-title">研究负责人（SD）</span>
          <select class="select" id="st-sd"><option value="">未指定</option>${sdOpts}</select></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">开始日期</span>
          <input class="input" id="st-start" type="date" value="${esc(d.startDate || "")}"></label>
        <label class="field"><span class="form-section-title">结束日期</span>
          <input class="input" id="st-end" type="date" value="${esc(d.endDate || "")}"></label>
      </div>
      ${isNew ? "" : `
      <label class="field"><span class="form-section-title">状态</span>
        <select class="select" id="st-status">${state.statuses.map((s) => `<option value="${s}" ${d.status === s ? "selected" : ""}>${(STATUS[s] || {}).label || s}</option>`).join("")}</select></label>`}
      <label class="field"><span class="form-section-title">摘要</span>
        <textarea class="input rpt-ta" id="st-summary" rows="4">${esc(d.summary || "")}</textarea></label>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="st-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="st-save" ${state.busy ? "disabled" : ""}>保存</button>
      </div>
    </div>`;
  $("#st-cancel", root).addEventListener("click", () => { state.view = d.id ? "detail" : "list"; draw(root); });
  $("#st-save", root).addEventListener("click", async () => {
    const body = {
      title: $("#st-title", root).value,
      protocolId: $("#st-protocol", root).value || "",
      sdId: $("#st-sd", root).value || "",
      startDate: $("#st-start", root).value || "",
      endDate: $("#st-end", root).value || "",
      summary: $("#st-summary", root).value,
    };
    if (!isNew) body.status = $("#st-status", root).value;
    if (!body.title.trim()) { state.message = { type: "error", text: "研究标题不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = isNew ? await api(base, { method: "POST", body })
      : await api(`${base}/${d.id}`, { method: "PATCH", body });
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: isNew ? `已创建：${data.study.studyNo}` : "已保存" };
      await openDetail(data.study.id);
      await loadList();
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") };
      state.editingDraft = { ...d, ...body };
    }
    draw(root);
  });
}

function linkRows(type) {
  return state.links.filter((l) => l.linkType === type).map((l) => `
    <tr>
      <td>${type === "protocol" && l.refId
        ? `<a class="prot-link" href="#/protocols" data-prot="${l.refId}">${esc(l.snapshot)}</a>`
        : esc(l.snapshot)}</td>
      <td>${esc(l.note || "")}</td>
      <td>${esc(l.createdByName || "—")}</td>
      <td>${fmtTime(l.createdAt)}</td>
    </tr>`).join("");
}

function drawDetail(root) {
  const s = state.current;
  if (!s) { state.view = "list"; drawList(root); return; }
  const tr = state.trace;
  const opRows = (tr?.operators || []).map((o) => `
    <tr>
      <td>${esc(o.snapshot)}</td>
      <td>${o.qualifiedForProtocol
        ? `<span class="rpt-st rpt-st-signed">已培训签收 ${esc(o.trainingNo)}</span>`
        : `<span class="rpt-st rpt-st-overdue">未见本方案培训签收</span>`}</td>
    </tr>`).join("");
  const repBlocks = (tr?.reports || []).map((r) => `
    <div class="rpt-sec"><h4>${esc(r.snapshot)}</h4>
      ${r.attachments.length ? `<div class="inv-table-wrap"><table class="rpt-table">
        <thead><tr><th>原始数据附件</th><th>SHA-256</th></tr></thead>
        <tbody>${r.attachments.map((a) => `<tr><td>${esc(a.name)}</td><td class="input-mono">${esc(a.sha256.slice(0, 16))}…</td></tr>`).join("")}</tbody>
      </table></div>` : `<div class="hint">该报告暂无原始数据附件。</div>`}
    </div>`).join("");
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((e) => `<div class="rpt-audit-item"><div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · ${esc(e.reason)}` : ""}</div></div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";

  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(s.title)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(s.studyNo)}</span> · ${statusChip(s.status)}${s.archived ? ` · <span class="rpt-st rpt-st-archived">已归档</span>` : ""} · v${s.version}
              ${s.protocolNo ? ` · 方案 <a class="prot-link input-mono" href="#/protocols" data-prot="${s.protocolId}">${esc(s.protocolNo)}</a>（${esc(s.protocolStatus)}）` : ""}
              · SD：${esc(s.sdName || "—")} · ${esc(s.startDate || "—")} ~ ${esc(s.endDate || "—")}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="st-back">返回列表</button>
            ${state.canAudit ? `<button class="btn btn-sm btn-ghost" id="st-audit-btn">${state.auditOpen ? "收起审计" : "审计记录"}</button>` : ""}
            ${state.canManage && !s.archived ? `<button class="btn btn-sm" id="st-edit">编辑</button>` : ""}
          </div>
        </div>
        ${s.summary ? `<div class="rpt-sec"><h4>摘要</h4><div class="rpt-sec-body">${esc(s.summary).replace(/\n/g, "<br>")}</div></div>` : ""}

        <div class="rpt-sec"><h4>追溯链 · 方案</h4>
          ${state.links.some((l) => l.linkType === "protocol") ? `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>方案版本快照</th><th>备注</th><th>登记人</th><th>时间</th></tr></thead><tbody>${linkRows("protocol")}</tbody></table></div>`
          : `<div class="hint">未关联方案。</div>`}
        </div>
        <div class="rpt-sec"><h4>追溯链 · 试剂 / 批号</h4>
          ${state.links.some((l) => l.linkType === "reagent") ? `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>批号快照</th><th>备注</th><th>登记人</th><th>时间</th></tr></thead><tbody>${linkRows("reagent")}</tbody></table></div>`
          : `<div class="hint">未登记试剂批号。</div>`}
        </div>
        <div class="rpt-sec"><h4>追溯链 · 仪器</h4>
          ${state.links.some((l) => l.linkType === "equipment") ? `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>设备快照</th><th>备注</th><th>登记人</th><th>时间</th></tr></thead><tbody>${linkRows("equipment")}</tbody></table></div>`
          : `<div class="hint">未登记仪器。</div>`}
        </div>
        <div class="rpt-sec"><h4>追溯链 · 操作人（培训资质核对）</h4>
          ${opRows ? `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>操作人</th><th>本方案培训资质</th></tr></thead><tbody>${opRows}</tbody></table></div>`
          : `<div class="hint">未登记操作人。</div>`}
        </div>
        <div class="rpt-sec"><h4>追溯链 · 报告与原始数据</h4>
          ${repBlocks || `<div class="hint">未关联报告。</div>`}
        </div>

        ${s.archived ? `<div class="rpt-msg">该研究已归档（${esc(s.archiveReason)}），为只读记录；如需修改请在「记录归档」页解除归档。</div>` : ""}
        ${state.canRecord && !s.archived ? `
        <div class="rpt-sec"><h4>登记追溯链</h4>
          <div class="tr-grid3">
            <label class="field"><span class="hint">类型</span>
              <select class="select" id="st-link-type">${state.linkTypes.map((t) => `<option value="${t}">${LINK_LABEL[t] || t}</option>`).join("")}</select></label>
            <label class="field"><span class="hint">记录</span>
              <select class="select" id="st-link-ref"></select></label>
            <label class="field"><span class="hint">备注（如用途/用量）</span>
              <input class="input" id="st-link-note" maxlength="500"></label>
          </div>
          <button class="btn btn-sm btn-primary" id="st-link-add">加入追溯链</button>
        </div>` : ""}
        ${auditHtml}
      </div>
    </div>`;

  $$(".prot-link", root).forEach((a) => a.addEventListener("click", () => {
    if (a.dataset.prot) requestOpenProtocol(Number(a.dataset.prot));
  }));
  $("#st-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#st-audit-btn", root)?.addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#st-edit", root)?.addEventListener("click", async () => {
    const prots = await loadLinkOpts("protocol");
    const ops = await loadLinkOpts("operator");
    state.editingDraft = { ...s, prots, ops };
    state.view = "edit"; draw(root);
  });

  const refSel = $("#st-link-ref", root);
  const typeSel = $("#st-link-type", root);
  const fillRefs = async () => {
    const opts = await loadLinkOpts(typeSel.value);
    refSel.innerHTML = opts.length
      ? opts.map((o) => `<option value="${o.value}">${esc(o.label)}</option>`).join("")
      : `<option value="">（无可选项）</option>`;
  };
  if (typeSel) {
    typeSel.addEventListener("change", fillRefs);
    fillRefs();
  }
  $("#st-link-add", root)?.addEventListener("click", async () => {
    const refId = Number(refSel.value || 0);
    if (!refId) { toast("该类型下暂无可关联的记录", "error"); return; }
    const data = await api(`${orgPrefix()}/${s.id}/links`, {
      method: "POST",
      body: { linkType: typeSel.value, refId, note: $("#st-link-note", root).value },
    });
    if (data.ok) { state.message = { type: "ok", text: "已加入追溯链" }; await openDetail(s.id); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "登记失败") };
    draw(root);
  });
}
