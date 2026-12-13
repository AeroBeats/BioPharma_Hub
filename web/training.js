// 培训记录：GLP 培训与资质模块。
// 生命周期：指派（SD/组织管理员为成员创建）→ 签收（受训人本人密码电子签名，锁定）→ 作废（原因+签名）。
// 签收记录 = 该成员具备对应 SOP/方案/操作资质的证据；QA 只读+审计（职责分离）。
// 超过复训期限仍未签收的记录在列表中标红提醒。
import { isLoggedIn, currentOrg, api } from "./auth.js";
import { toast, promptPassword, promptInput } from "./ui.js";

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

function fmtDate(iso) {
  if (!iso) return "—";
  return String(iso).slice(0, 10);
}

const STATUS = {
  assigned: { label: "待签收" },
  signed: { label: "已签收" },
  voided: { label: "已作废" },
};

function isOverdue(r) {
  return r.status === "assigned" && r.dueDate && new Date(r.dueDate) < new Date();
}

const state = {
  loading: false, loadError: null, message: null,
  items: [], members: [], protocols: [], materialTypes: [],
  canManage: false, canAuditList: false,
  view: "list",            // list | edit | detail
  current: null,
  signatures: [],
  canSign: false, canAudit: false,
  auditOpen: false, audit: null,
  editingDraft: null,
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/training` : null;
}

async function loadList() {
  const base = orgPrefix();
  if (!base) return;
  state.loading = true; state.loadError = null;
  const data = await api(base);
  state.loading = false;
  if (data.ok) {
    state.items = data.items || [];
    state.members = data.members || [];
    state.protocols = data.protocols || [];
    state.materialTypes = data.materialTypes || [];
    state.canManage = !!data.canManage;
    state.canAuditList = !!data.canAudit;
  } else {
    state.loadError = data.error === "network" ? data.message : (data.error || "加载失败");
  }
}

async function openDetail(id) {
  const base = orgPrefix();
  state.busy = true;
  const data = await api(`${base}/${id}`);
  state.busy = false;
  if (data.ok) {
    state.current = data.record;
    state.signatures = data.signatures || [];
    state.canManage = !!data.canManage;
    state.canSign = !!data.canSign;
    state.canAudit = !!data.canAudit;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : "培训记录加载失败" };
  }
}

async function toggleAudit() {
  if (state.auditOpen) { state.auditOpen = false; return; }
  const base = orgPrefix();
  const data = await api(`${base}/${state.current.id}/audit`);
  if (data.ok) { state.audit = data.entries || []; state.signatures = data.signatures || state.signatures; state.auditOpen = true; }
  else state.message = { type: "error", text: "审计记录加载失败" };
}

// ── 渲染 ────────────────────────────────────────────────
export async function renderTraining(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">培训记录</div>
      <div class="state-desc">登录并选择一个组织后，即可查看和管理 GLP 培训与资质记录。</div></div>`;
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

function statusChip(r) {
  const st = STATUS[r.status] || { label: r.status };
  return `<span class="rpt-st rpt-st-${esc(r.status)}">${st.label}</span>${isOverdue(r) ? `<span class="rpt-st rpt-st-overdue">超期</span>` : ""}`;
}

function drawList(root) {
  const org = currentOrg();
  const pendingMine = state.items.filter((r) => r.canSign).length;
  const rows = state.items.map((r) => `
    <tr class="rpt-row" data-id="${r.id}">
      <td class="input-mono">${esc(r.trainingNo)}</td>
      <td>${esc(r.traineeName || "—")}</td>
      <td>${esc(r.topic)}${r.canSign ? ` <span class="rpt-st rpt-st-assigned">待你签收</span>` : ""}</td>
      <td>${esc(r.materialType || "—")}</td>
      <td>${statusChip(r)}</td>
      <td>${fmtDate(r.trainingDate)}</td>
      <td>${r.dueDate ? fmtDate(r.dueDate) : "—"}</td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="inv-head">
        <div>
          <div class="card-title">培训记录 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 资质管理：SD/管理员指派培训 → 受训人本人密码签收 → 签收记录即资质证据。${pendingMine ? `<b>你有 ${pendingMine} 条培训待签收。</b>` : ""}</div>
        </div>
        <div class="inv-head-actions">
          ${state.canManage ? `<button class="btn btn-primary btn-sm" id="tr-new">指派培训</button>` : `<span class="hint">仅 SD / 组织管理员可指派</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无培训记录${state.canManage ? "，点击右上角指派。" : "。"}</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>编号</th><th>受训人</th><th>主题</th><th>类别</th><th>状态</th><th>培训日期</th><th>复训期限</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
  $("#tr-new", root)?.addEventListener("click", () => {
    state.editingDraft = { topic: "", materialType: state.materialTypes[0] || "其他", trainerName: "", traineeId: "", protocolId: "", trainingDate: "", dueDate: "", content: "" };
    state.view = "edit";
    draw(root);
  });
  $$(".rpt-row", root).forEach((tr) => tr.addEventListener("click", () => openDetail(Number(tr.dataset.id)).then(() => draw(root))));
}

function drawEdit(root) {
  const d = state.editingDraft;
  const isNew = !d.id;
  const typeOpts = state.materialTypes.map((t) => `<option value="${esc(t)}" ${d.materialType === t ? "selected" : ""}>${esc(t)}</option>`).join("");
  const memberOpts = state.members.map((m) => `<option value="${m.userId}" ${String(d.traineeId) === String(m.userId) ? "selected" : ""}>${esc(m.name)}</option>`).join("");
  const protOpts = state.protocols.map((p) => `<option value="${p.id}" ${String(d.protocolId) === String(p.id) ? "selected" : ""}>${esc(p.protocolNo)} · ${esc(p.title)}</option>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "指派培训" : `编辑培训指派 · ${esc(d.trainingNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "指派后受训人将看到「待签收」，由其本人密码签收后锁定为资质记录。" : "仅待签收的记录可编辑；签收后如需更正请作废并重新指派。"}</div>
      <label class="field"><span class="form-section-title">受训人 *</span>
        ${isNew
          ? `<select class="select" id="tr-trainee"><option value="">请选择…</option>${memberOpts}</select>`
          : `<input class="input" value="${esc(d.traineeName || "")}" disabled />`}</label>
      <label class="field"><span class="form-section-title">培训主题 *</span>
        <input class="input" id="tr-topic" maxlength="200" value="${esc(d.topic || "")}" placeholder="如：SOP-001 动物灌胃给药操作"></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">培训类别</span>
          <select class="select" id="tr-type">${typeOpts}</select></label>
        <label class="field"><span class="form-section-title">培训人 / 讲师</span>
          ${(() => {
            const names = state.members.map((m) => m.name);
            const isCustom = !!d.trainerName && !names.includes(d.trainerName);
            return `<select class="select" id="tr-trainer"><option value="">未指定</option>${state.members.map((m) => `<option value="${esc(m.name)}" ${!isCustom && d.trainerName === m.name ? "selected" : ""}>${esc(m.name)}</option>`).join("")}<option value="__custom__" ${isCustom ? "selected" : ""}>外部 / 手动输入…</option></select>
            <input class="input" id="tr-trainer-custom" maxlength="100" style="margin-top:6px;${isCustom ? "" : "display:none"}" value="${isCustom ? esc(d.trainerName) : ""}" placeholder="外部讲师姓名">`;
          })()}</label>
      </div>
      <label class="field"><span class="form-section-title">关联方案（可选）</span>
        <select class="select" id="tr-protocol"><option value="">不关联</option>${protOpts}</select></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">培训日期</span>
          <input class="input" id="tr-date" type="date" value="${d.trainingDate ? fmtDate(d.trainingDate) : ""}"></label>
        <label class="field"><span class="form-section-title">复训期限（到期未签收标红）</span>
          <input class="input" id="tr-due" type="date" value="${d.dueDate ? fmtDate(d.dueDate) : ""}"></label>
      </div>
      <label class="field"><span class="form-section-title">培训内容与要点</span>
        <textarea class="input rpt-ta" id="tr-content" rows="6">${esc(d.content || "")}</textarea></label>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="tr-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="tr-save" ${state.busy ? "disabled" : ""}>${state.busy ? "保存中…" : "保存"}</button>
      </div>
    </div>`;

  const collect = () => ({
    topic: $("#tr-topic", root).value,
    material_type: $("#tr-type", root).value,
    trainer_name: $("#tr-trainer", root).value === "__custom__" ? $("#tr-trainer-custom", root).value : $("#tr-trainer", root).value,
    protocolId: $("#tr-protocol", root).value || "",
    trainingDate: $("#tr-date", root).value || "",
    dueDate: $("#tr-due", root).value || "",
    content: $("#tr-content", root).value,
  });
  $("#tr-trainer", root)?.addEventListener("change", (e) => {
    const c = $("#tr-trainer-custom", root);
    if (c) c.style.display = e.target.value === "__custom__" ? "" : "none";
  });
  $("#tr-cancel", root).addEventListener("click", () => {
    state.view = d.id ? "detail" : "list";
    draw(root);
  });
  $("#tr-save", root).addEventListener("click", async () => {
    const body = collect();
    if (!body.topic.trim()) { state.message = { type: "error", text: "培训主题不能为空" }; draw(root); return; }
    if (isNew) {
      body.traineeId = Number($("#tr-trainee", root).value || 0);
      if (!body.traineeId) { state.message = { type: "error", text: "请选择受训人" }; draw(root); return; }
    }
    state.busy = true;
    const base = orgPrefix();
    const data = d.id
      ? await api(`${base}/${d.id}`, { method: "PATCH", body })
      : await api(base, { method: "POST", body });
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: d.id ? "已保存" : `已指派：${data.record.trainingNo}` };
      await openDetail(data.record.id);
      await loadList();
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") };
      state.editingDraft = { ...d, ...body, traineeId: d.traineeId };
    }
    draw(root);
  });
}

function drawDetail(root) {
  const r = state.current;
  if (!r) { state.view = "list"; drawList(root); return; }
  const sigs = state.signatures.map((s) => `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((e) => `
        <div class="rpt-audit-item">
          <div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · 原因：${esc(e.reason)}` : ""}</div>
        </div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";

  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(r.topic)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(r.trainingNo)}</span> · ${esc(r.materialType || "—")} · ${statusChip(r)} · v${r.version}
              ${r.protocolNo ? ` · 关联方案 <span class="input-mono">${esc(r.protocolNo)}</span>` : ""}
            </div>
            <div class="panel-desc">
              受训人：${esc(r.traineeName || "—")} · 培训人：${esc(r.trainerName || "—")} · 指派：${esc(r.createdByName || "—")}（${fmtTime(r.createdAt)}）
              · 培训日期：${fmtDate(r.trainingDate)}${r.dueDate ? ` · 复训期限：${fmtDate(r.dueDate)}` : ""}
              ${r.signedAt ? ` · 签收时间：${fmtTime(r.signedAt)}` : ""}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="tr-back">返回列表</button>
            ${state.canAudit ? `<button class="btn btn-sm btn-ghost" id="tr-audit-btn">${state.auditOpen ? "收起审计" : "审计记录"}</button>` : ""}
            ${r.status === "assigned" && state.canManage ? `<button class="btn btn-sm" id="tr-edit">编辑</button>` : ""}
            ${state.canSign ? `<button class="btn btn-primary btn-sm" id="tr-sign">签收确认</button>` : ""}
            ${r.status !== "voided" && state.canManage ? `<button class="btn btn-danger btn-sm" id="tr-void">作废</button>` : ""}
          </div>
        </div>
        ${r.status === "voided" ? `<div class="rpt-msg rpt-msg-err">本记录已作废。原因：${esc(r.voidReason)}</div>` : ""}
        ${isOverdue(r) ? `<div class="rpt-msg rpt-msg-err">已超过复训期限（${fmtDate(r.dueDate)}），请尽快完成签收或重新指派。</div>` : ""}
        ${r.status === "assigned" && state.canSign ? `<div class="rpt-msg rpt-msg-ok">这条培训指派给你，请核对内容后点击「签收确认」（需输入本人密码，作为电子签名）。</div>` : ""}
        <div class="rpt-sec"><h4>培训内容与要点</h4>
          <div class="rpt-sec-body">${r.content ? esc(r.content).replace(/\n/g, "<br>") : `<span class="hint">（空）</span>`}</div></div>
        ${sigs ? `<div class="rpt-audit"><div class="form-section-title">电子签名</div>
          <table class="rpt-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigs}</tbody></table></div>` : ""}
        ${auditHtml}
      </div>
    </div>`;

  $("#tr-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#tr-audit-btn", root)?.addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#tr-edit", root)?.addEventListener("click", () => {
    state.editingDraft = { ...r };
    state.view = "edit"; draw(root);
  });
  $("#tr-sign", root)?.addEventListener("click", async () => {
    const password = await promptPassword({
      title: "培训签收",
      message: `确认已完成「${r.topic}」培训并理解其内容。签收将以你的密码作为电子签名，记录不可再修改。`,
      confirmLabel: "确认签收",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${r.id}/sign`, { method: "POST", body: { password } });
    if (data.ok) { state.message = { type: "ok", text: "已签收，资质记录生效" }; await openDetail(r.id); await loadList(); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "签收失败") };
    draw(root);
  });
  $("#tr-void", root)?.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "作废培训记录",
      message: "作废后不可恢复，原因将永久记入审计。",
      label: "作废原因（必填）",
      confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("作废必须填写原因", "error"); return; }
    const password = await promptPassword({
      title: "作废培训记录",
      message: `作废「${r.trainingNo}」需电子签名，请输入你的密码。`,
      confirmLabel: "确认作废",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${r.id}/void`, { method: "POST", body: { reason, password } });
    if (data.ok) { state.message = { type: "ok", text: "已作废" }; await openDetail(r.id); await loadList(); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "作废失败") };
    draw(root);
  });
}
