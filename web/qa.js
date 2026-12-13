// QA 审核工作流：审计计划 + 偏差/不符合项/CAPA/审计发现案例。
// 案例生命周期 立案→调查→QA审核→关闭；关闭仅 QA/管理员，需结论+电子签名。
// 全程 append-only 审计；审计发现可挂到审计计划下统计。
import { isLoggedIn, currentOrg, api } from "./auth.js";
import { toast, promptInput, promptPassword } from "./ui.js";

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

const KIND_LABEL = { deviation: "偏差", nonconformance: "不符合项", capa: "CAPA", finding: "审计发现" };
const STATUS_LABEL = { open: "立案", investigating: "调查中", reviewing: "QA审核", closed: "已关闭" };
const SEV_LABEL = { minor: "轻微", major: "重大", critical: "严重" };
const ENTITY_LABEL = { study: "研究", protocol: "方案", report: "报告", equipment: "设备", reagent: "试剂", env: "环境", training: "培训", other: "其他" };
const PLAN_STATUS_LABEL = { planned: "计划中", completed: "已完成" };

const state = {
  loading: false, loadError: null, message: null,
  cases: [], plans: [], canRaise: false, canAdvance: false, canReview: false, canAudit: false,
  kinds: [], statuses: [], severities: [], entityTypes: [],
  view: "list",            // list | caseForm | planForm | detail
  current: null, signatures: [],
  auditOpen: false, audit: null,
  editingDraft: null,
  entityOpts: {},          // entityType -> [{value,label}]
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/qa` : null;
}

async function loadList() {
  const base = orgPrefix();
  if (!base) return;
  state.loading = true; state.loadError = null;
  const data = await api(base);
  state.loading = false;
  if (data.ok) {
    state.cases = data.cases || [];
    state.plans = data.plans || [];
    state.canRaise = !!data.canRaise;
    state.canAdvance = !!data.canAdvance;
    state.canReview = !!data.canReview;
    state.canAudit = !!data.canAudit;
    state.kinds = data.kinds || Object.keys(KIND_LABEL);
    state.statuses = data.statuses || Object.keys(STATUS_LABEL);
    state.severities = data.severities || Object.keys(SEV_LABEL);
    state.entityTypes = data.entityTypes || Object.keys(ENTITY_LABEL);
  } else {
    state.loadError = data.error === "network" ? data.message : (data.error || "加载失败");
  }
}

async function openDetail(id) {
  const data = await api(`${orgPrefix()}/cases/${id}`);
  if (data.ok) {
    state.current = data.case;
    state.signatures = data.signatures || [];
    state.canAdvance = !!data.canAdvance;
    state.canReview = !!data.canReview;
    state.canAudit = !!data.canAudit;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : "案例加载失败" };
  }
}

async function toggleAudit() {
  if (state.auditOpen) { state.auditOpen = false; return; }
  const data = await api(`${orgPrefix()}/cases/${state.current.id}/audit`);
  if (data.ok) { state.audit = data.entries || []; state.auditOpen = true; }
  else state.message = { type: "error", text: "审计记录加载失败" };
}

async function transition(status, opts = {}) {
  const data = await api(`${orgPrefix()}/cases/${state.current.id}/transition`, {
    method: "POST", body: { status, ...opts },
  });
  if (data.ok) {
    state.message = { type: "ok", text: status === "closed" ? "案例已关闭" : "状态已推进" };
    state.current = data.case;
    await openDetail(state.current.id);
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "操作失败") };
  }
}

// ── 渲染 ────────────────────────────────────────────────
export async function renderQA(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">QA 审核</div>
      <div class="state-desc">登录并选择一个组织后，即可管理审计计划与偏差/不符合项/CAPA 案例。</div></div>`;
    return;
  }
  await loadList();
  draw(root);
}

function draw(root) {
  flushMessage();
  if (state.view === "caseForm") drawCaseForm(root);
  else if (state.view === "planForm") drawPlanForm(root);
  else if (state.view === "detail") drawDetail(root);
  else drawList(root);
}

function flushMessage() {
  if (!state.message) return;
  const m = state.message;
  state.message = null;
  toast(m.text, m.type === "error" ? "error" : "ok", m.type === "error" ? 4200 : 2600);
}

function chip(cls, label) {
  return `<span class="rpt-st rpt-st-${esc(cls)}">${esc(label)}</span>`;
}

function drawList(root) {
  const org = currentOrg();
  const openCases = state.cases.filter((c) => c.status !== "closed").length;
  const planRows = state.plans.map((p) => `
    <tr>
      <td class="input-mono">${esc(p.planNo)}</td>
      <td>${esc(p.title)}</td>
      <td>${esc(p.plannedDate || "—")}</td>
      <td>${esc(p.auditorName || "—")}</td>
      <td>${chip(p.status, PLAN_STATUS_LABEL[p.status] || p.status)}</td>
      <td>${p.findingCount}</td>
      <td>${state.canReview ? `<button class="btn btn-sm btn-ghost qa-plan-edit" data-id="${p.id}">编辑</button>` : ""}</td>
    </tr>`).join("");
  const caseRows = state.cases.map((c) => `
    <tr class="rpt-row qa-case-row" data-id="${c.id}">
      <td class="input-mono">${esc(c.caseNo)}</td>
      <td>${chip(c.kind, KIND_LABEL[c.kind] || c.kind)}</td>
      <td>${esc(c.title)}</td>
      <td>${chip(c.severity, SEV_LABEL[c.severity] || c.severity)}</td>
      <td>${chip(c.status, STATUS_LABEL[c.status] || c.status)}</td>
      <td>${esc(c.raisedByName || "—")}</td>
      <td>${fmtTime(c.createdAt)}</td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">QA 审核 · ${esc(org.name)}</div>
            <div class="panel-desc">偏差 / 不符合项 / CAPA / 审计发现：立案 → 调查 → QA 审核 → 关闭（结论+电子签名）。${openCases ? `<b>当前 ${openCases} 个案例未关闭。</b>` : "当前无未关闭案例。"}</div>
          </div>
          <div class="inv-head-actions">
            ${state.canReview ? `<button class="btn btn-sm" id="qa-plan-new">新建审计计划</button>` : ""}
            ${state.canRaise ? `<button class="btn btn-primary btn-sm" id="qa-case-new">提出案例</button>` : `<span class="hint">成员均可提出偏差</span>`}
          </div>
        </div>
        <div class="rpt-sec"><h4>审计计划</h4>
          ${state.loading ? `<div class="hint">加载中…</div>`
          : state.plans.length === 0 ? `<div class="hint">尚无审计计划${state.canReview ? "，点击右上角新建。" : "。"}</div>`
          : `<div class="inv-table-wrap"><table class="rpt-table">
              <thead><tr><th>编号</th><th>标题</th><th>计划日期</th><th>审计人</th><th>状态</th><th>发现数</th><th></th></tr></thead>
              <tbody>${planRows}</tbody></table></div>`}
        </div>
        <div class="rpt-sec"><h4>QA 案例</h4>
          ${state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
          : state.cases.length === 0 ? `<div class="hint">尚无案例${state.canRaise ? "，发现偏差或不符合项时点击右上角提出。" : "。"}</div>`
          : `<div class="inv-table-wrap"><table class="rpt-table">
              <thead><tr><th>编号</th><th>类型</th><th>标题</th><th>严重程度</th><th>状态</th><th>提出人</th><th>时间</th></tr></thead>
              <tbody>${caseRows}</tbody></table></div>`}
        </div>
      </div>
    </div>`;
  $("#qa-plan-new", root)?.addEventListener("click", () => {
    state.editingDraft = { title: "", scope: "", plannedDate: "", auditorId: "" };
    state.view = "planForm"; draw(root);
  });
  $("#qa-case-new", root)?.addEventListener("click", () => {
    state.editingDraft = { kind: "deviation", severity: "minor", title: "", description: "", entityType: "", entityRef: "", planId: "" };
    state.view = "caseForm"; draw(root);
  });
  $$(".qa-plan-edit", root).forEach((b) => b.addEventListener("click", () => {
    const p = state.plans.find((x) => x.id === Number(b.dataset.id));
    if (!p) return;
    state.editingDraft = { ...p };
    state.view = "planForm"; draw(root);
  }));
  $$(".qa-case-row", root).forEach((tr) => tr.addEventListener("click", () => openDetail(Number(tr.dataset.id)).then(() => draw(root))));
}

// 关联对象按类型从对应模块加载，值为快照文本（后端 entity_ref 存字符串）
const ENTITY_SOURCES = {
  study: { path: "studies", fmt: (x) => `${x.studyNo} · ${x.title}` },
  protocol: { path: "protocols", fmt: (x) => `${x.protocolNo} · ${x.title}` },
  report: { path: "reports", fmt: (x) => `${x.reportNo} · ${x.title}` },
  equipment: { path: "equipment", fmt: (x) => `${x.equipNo} ${x.name}` },
  reagent: { path: "inventory", fmt: (x) => `${x.name}｜批号 ${x.batch || "无"}` },
  env: { path: "env", fmt: (x) => x.name },
  training: { path: "training", fmt: (x) => `${x.trainingNo} · ${x.topic}` },
};

async function loadEntityOpts(type) {
  if (state.entityOpts[type]) return state.entityOpts[type];
  const src = ENTITY_SOURCES[type];
  if (!src) return [];
  const org = currentOrg();
  const d = await api(`/api/orgs/${org.id}/${src.path}`);
  const opts = (d.items || []).map((x) => ({ value: String(src.fmt(x)).slice(0, 300), label: src.fmt(x) }));
  state.entityOpts[type] = opts;
  return opts;
}

async function loadMembers() {
  const org = currentOrg();
  const d = await api(`/api/orgs/${org.id}/members`);
  return (d.members || []).map((m) => ({ value: m.userId, label: `${m.displayName || m.username}（${m.role}）` }));
}

function drawPlanForm(root) {
  const p = state.editingDraft;
  const isNew = !p.id;
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新建审计计划" : `编辑审计计划 · ${esc(p.planNo || "")}`}</div>
      <div class="panel-desc">审计发现以案例形式挂到计划下，发现数自动统计。</div>
      <label class="field"><span class="form-section-title">计划标题 *</span>
        <input class="input" id="qa-p-title" maxlength="200" value="${esc(p.title || "")}" placeholder="如：2026 年度 GLP 内部审计"></label>
      <label class="field"><span class="form-section-title">审计范围</span>
        <textarea class="input rpt-ta" id="qa-p-scope" rows="3">${esc(p.scope || "")}</textarea></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">计划日期</span>
          <input class="input" id="qa-p-date" type="date" value="${esc((p.plannedDate || "").slice(0, 10))}"></label>
        <label class="field"><span class="form-section-title">审计人</span>
          <select class="select" id="qa-p-auditor"><option value="">未指定</option></select></label>
      </div>
      ${isNew ? "" : `
      <label class="field"><span class="form-section-title">状态</span>
        <select class="select" id="qa-p-status">${Object.keys(PLAN_STATUS_LABEL).map((s) => `<option value="${s}" ${p.status === s ? "selected" : ""}>${PLAN_STATUS_LABEL[s]}</option>`).join("")}</select></label>`}
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="qa-p-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="qa-p-save" ${state.busy ? "disabled" : ""}>保存</button>
      </div>
    </div>`;
  loadMembers().then((ms) => {
    const sel = $("#qa-p-auditor", root);
    if (sel) sel.innerHTML = `<option value="">未指定</option>` + ms.map((m) => `<option value="${m.value}" ${String(p.auditorId) === String(m.value) ? "selected" : ""}>${esc(m.label)}</option>`).join("");
  });
  $("#qa-p-cancel", root).addEventListener("click", () => { state.view = "list"; draw(root); });
  $("#qa-p-save", root).addEventListener("click", async () => {
    const body = {
      title: $("#qa-p-title", root).value,
      scope: $("#qa-p-scope", root).value,
      plannedDate: $("#qa-p-date", root).value || "",
      auditorId: $("#qa-p-auditor", root).value || "",
    };
    if (!isNew) body.status = $("#qa-p-status", root).value;
    if (!body.title.trim()) { state.message = { type: "error", text: "计划标题不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = isNew ? await api(`${base}/plans`, { method: "POST", body })
      : await api(`${base}/plans/${p.id}`, { method: "PATCH", body });
    state.busy = false;
    if (data.ok) { state.message = { type: "ok", text: "已保存" }; state.view = "list"; await loadList(); }
    else { state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") }; state.editingDraft = { ...p, ...body }; }
    draw(root);
  });
}

function drawCaseForm(root) {
  const c = state.editingDraft;
  const isNew = !c.id;
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "提出 QA 案例" : `编辑案例 · ${esc(c.caseNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "任何成员都可提出偏差/不符合项；立案后将进入 调查 → QA 审核 → 关闭 流程。" : "已关闭案例不可修改。"}</div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">类型</span>
          <select class="select" id="qa-c-kind" ${isNew ? "" : "disabled"}>${state.kinds.map((k) => `<option value="${k}" ${c.kind === k ? "selected" : ""}>${KIND_LABEL[k] || k}</option>`).join("")}</select></label>
        <label class="field"><span class="form-section-title">严重程度</span>
          <select class="select" id="qa-c-sev">${state.severities.map((s) => `<option value="${s}" ${c.severity === s ? "selected" : ""}>${SEV_LABEL[s] || s}</option>`).join("")}</select></label>
      </div>
      <label class="field"><span class="form-section-title">标题 *</span>
        <input class="input" id="qa-c-title" maxlength="200" value="${esc(c.title || "")}" placeholder="如：动物房温度超限偏差"></label>
      <label class="field"><span class="form-section-title">详细描述</span>
        <textarea class="input rpt-ta" id="qa-c-desc" rows="5" placeholder="发生了什么、何时发现、涉及哪些记录/设备/研究">${esc(c.description || "")}</textarea></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">关联对象类型</span>
          <select class="select" id="qa-c-etype"><option value="">不关联</option>${state.entityTypes.map((t) => `<option value="${t}" ${c.entityType === t ? "selected" : ""}>${ENTITY_LABEL[t] || t}</option>`).join("")}</select></label>
        <label class="field"><span class="form-section-title">关联对象</span>
          <span id="qa-c-eref-wrap"><input class="input" id="qa-c-eref" maxlength="300" value="${esc(c.entityRef || "")}" placeholder="先选择关联对象类型"></span></label>
      </div>
      ${isNew ? `
      <label class="field"><span class="form-section-title">挂到审计计划（发现）</span>
        <select class="select" id="qa-c-plan"><option value="">不挂计划</option>${state.plans.map((p) => `<option value="${p.id}" ${String(c.planId) === String(p.id) ? "selected" : ""}>${esc(p.planNo)} · ${esc(p.title)}</option>`).join("")}</select></label>` : `
      <label class="field"><span class="form-section-title">调查记录</span>
        <textarea class="input rpt-ta" id="qa-c-inv" rows="3">${esc(c.investigation || "")}</textarea></label>
      <label class="field"><span class="form-section-title">纠正/预防措施（CAPA）</span>
        <textarea class="input rpt-ta" id="qa-c-capa" rows="3">${esc(c.correctiveAction || "")}</textarea></label>`}
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="qa-c-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="qa-c-save" ${state.busy ? "disabled" : ""}>保存</button>
      </div>
    </div>`;
  const etypeSel = $("#qa-c-etype", root);
  const fillEntityRef = async () => {
    const type = etypeSel.value;
    const wrap = $("#qa-c-eref-wrap", root);
    const cur = $("#qa-c-eref", root)?.value || "";
    if (!type) {
      wrap.innerHTML = `<select class="select" id="qa-c-eref" disabled><option value="">先选择关联对象类型</option></select>`;
      return;
    }
    if (!ENTITY_SOURCES[type]) {
      wrap.innerHTML = `<input class="input" id="qa-c-eref" maxlength="300" value="${esc(cur)}" placeholder="自由描述（如 其他系统 / 设施）">`;
      return;
    }
    const opts = await loadEntityOpts(type);
    const labels = opts.map((o) => o.value);
    const extra = cur && !labels.includes(cur) ? [{ value: cur, label: `${cur}（原值）` }] : [];
    const all = [...extra, ...opts];
    wrap.innerHTML = all.length
      ? `<select class="select" id="qa-c-eref"><option value="">不指定具体对象</option>${all.map((o) => `<option value="${esc(o.value)}" ${o.value === cur ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`
      : `<select class="select" id="qa-c-eref"><option value="">（该类型下暂无可选记录）</option></select>`;
  };
  etypeSel.addEventListener("change", () => {
    const el = $("#qa-c-eref", root);
    if (el) el.value = "";
    fillEntityRef();
  });
  fillEntityRef();
  $("#qa-c-cancel", root).addEventListener("click", () => { state.view = c.id ? "detail" : "list"; draw(root); });
  $("#qa-c-save", root).addEventListener("click", async () => {
    const body = {
      title: $("#qa-c-title", root).value,
      description: $("#qa-c-desc", root).value,
      severity: $("#qa-c-sev", root).value,
      entityType: $("#qa-c-etype", root).value || "",
      entityRef: $("#qa-c-eref", root).value,
    };
    if (!body.title.trim()) { state.message = { type: "error", text: "标题不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    let data;
    if (isNew) {
      body.kind = $("#qa-c-kind", root).value;
      body.planId = $("#qa-c-plan", root)?.value || "";
      data = await api(`${base}/cases`, { method: "POST", body });
    } else {
      body.investigation = $("#qa-c-inv", root).value;
      body.correctiveAction = $("#qa-c-capa", root).value;
      data = await api(`${base}/cases/${c.id}`, { method: "PATCH", body });
    }
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: isNew ? `已立案：${data.case.caseNo}` : "已保存" };
      if (isNew) { await openDetail(data.case.id); await loadList(); }
      else { await openDetail(c.id); }
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") };
      state.editingDraft = { ...c, ...body };
    }
    draw(root);
  });
}

function drawDetail(root) {
  const c = state.current;
  if (!c) { state.view = "list"; drawList(root); return; }
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((e) => `<div class="rpt-audit-item"><div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · ${esc(e.reason)}` : ""}</div></div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";
  const sigHtml = state.signatures.length ? `
    <div class="rpt-sec"><h4>电子签名</h4>
      <div class="inv-table-wrap"><table class="rpt-table">
        <thead><tr><th>签名人</th><th>含义</th><th>时间</th></tr></thead>
        <tbody>${state.signatures.map((s) => `<tr><td>${esc(s.signedByName || s.userName || s.username || "—")}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("")}</tbody>
      </table></div>
    </div>` : "";
  const nextBtn = c.status === "open" && state.canAdvance ? `<button class="btn btn-sm btn-primary" id="qa-t-invest">开始调查</button>`
    : c.status === "investigating" && state.canAdvance ? `<button class="btn btn-sm btn-primary" id="qa-t-review">提交 QA 审核</button>`
    : c.status === "reviewing" && state.canReview ? `<button class="btn btn-sm btn-primary" id="qa-t-close">关闭案例</button>` : "";

  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(c.title)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(c.caseNo)}</span> · ${chip(c.kind, KIND_LABEL[c.kind] || c.kind)}
              · ${chip(c.severity, SEV_LABEL[c.severity] || c.severity)} · ${chip(c.status, STATUS_LABEL[c.status] || c.status)} · v${c.version}
              ${c.planNo ? ` · 审计计划 <span class="input-mono">${esc(c.planNo)}</span>` : ""}
              · 提出人：${esc(c.raisedByName || "—")} · ${fmtTime(c.createdAt)}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="qa-back">返回列表</button>
            ${state.canAudit ? `<button class="btn btn-sm btn-ghost" id="qa-audit-btn">${state.auditOpen ? "收起审计" : "审计记录"}</button>` : ""}
            ${c.status !== "closed" ? `<button class="btn btn-sm" id="qa-edit">编辑</button>` : ""}
            ${nextBtn}
          </div>
        </div>
        ${c.entityType ? `<div class="rpt-sec"><h4>关联对象</h4><div class="rpt-sec-body">${esc(ENTITY_LABEL[c.entityType] || c.entityType)}：${esc(c.entityRef || "—")}</div></div>` : ""}
        <div class="rpt-sec"><h4>描述</h4><div class="rpt-sec-body">${esc(c.description || "—").replace(/\n/g, "<br>")}</div></div>
        <div class="rpt-sec"><h4>调查记录</h4><div class="rpt-sec-body">${esc(c.investigation || "（尚未填写）").replace(/\n/g, "<br>")}</div></div>
        <div class="rpt-sec"><h4>纠正/预防措施（CAPA）</h4><div class="rpt-sec-body">${esc(c.correctiveAction || "（尚未填写）").replace(/\n/g, "<br>")}</div></div>
        ${c.status === "closed" ? `<div class="rpt-sec"><h4>关闭结论</h4><div class="rpt-sec-body">${esc(c.closeReason)}<div class="hint">${fmtTime(c.closedAt)}</div></div></div>` : ""}
        ${sigHtml}
        ${auditHtml}
      </div>
    </div>`;

  $("#qa-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#qa-audit-btn", root)?.addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#qa-edit", root)?.addEventListener("click", () => { state.editingDraft = { ...c }; state.view = "caseForm"; draw(root); });
  $("#qa-t-invest", root)?.addEventListener("click", async () => {
    const note = await promptInput({
      title: "开始调查", message: "可先写初步调查说明（可留空，后续在编辑中补充）。",
      label: "初步调查", confirmLabel: "开始调查",
    });
    if (note === null) return;
    await transition("investigating", { note });
    draw(root);
  });
  $("#qa-t-review", root)?.addEventListener("click", async () => {
    const note = await promptInput({
      title: "提交 QA 审核", message: "可填写纠正/预防措施（CAPA）摘要（可留空，后续在编辑中补充）。",
      label: "CAPA 摘要", confirmLabel: "提交审核",
    });
    if (note === null) return;
    await transition("reviewing", { note });
    draw(root);
  });
  $("#qa-t-close", root)?.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "关闭案例", message: "关闭需填写结论并电子签名，结论将记入审计。",
      label: "关闭结论（必填）", confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("关闭必须填写结论", "error"); return; }
    const password = await promptPassword({
      title: "关闭案例", message: "关闭需电子签名，请输入你的密码。", confirmLabel: "确认关闭",
    });
    if (password === null) return;
    await transition("closed", { reason, password });
    draw(root);
  });
}
