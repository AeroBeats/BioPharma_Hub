// 设备台账：GLP 仪器/设备台账 + 校准维护计划。
// 生命周期：在用 → 维护中 → 停用（原因+电子签名，记录永久保留，不物理删除）。
// 校准/维护事件为 append-only 记录：登记后自动刷新设备的上次/下次校准日期；
// 作废（原因+电子签名）是唯一更正途径。校准超期的设备在列表标红，提醒不得用于 GLP 原始数据产生。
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
  in_use: { label: "在用" },
  maintenance: { label: "维护中" },
  retired: { label: "已停用" },
};

const state = {
  loading: false, loadError: null, message: null,
  items: [], canManage: false, canAuditList: false,
  statuses: [], calKinds: [], calResults: [],
  view: "list",            // list | edit | detail
  current: null, calibrations: [], signatures: [],
  canRecord: false, canAudit: false,
  auditOpen: false, audit: null,
  editingDraft: null,
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/equipment` : null;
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
    state.canAuditList = !!data.canAudit;
    state.statuses = data.statuses || Object.keys(STATUS);
    state.calKinds = data.calKinds || [];
    state.calResults = data.calResults || [];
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
    state.current = data.equipment;
    state.calibrations = data.calibrations || [];
    state.signatures = data.signatures || [];
    state.canManage = !!data.canManage;
    state.canRecord = !!data.canRecord;
    state.canAudit = !!data.canAudit;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : "设备加载失败" };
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
export async function renderEquipment(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">设备台账</div>
      <div class="state-desc">登录并选择一个组织后，即可查看和管理仪器设备台账与校准维护计划。</div></div>`;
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

function statusChip(e) {
  const st = STATUS[e.status] || { label: e.status };
  let extra = "";
  if (e.calOverdue) extra += `<span class="rpt-st rpt-st-overdue">校准超期</span>`;
  if (e.maintOverdue) extra += `<span class="rpt-st rpt-st-overdue">维护超期</span>`;
  return `<span class="rpt-st rpt-st-${esc(e.status)}">${st.label}</span>${extra}`;
}

function drawList(root) {
  const org = currentOrg();
  const overdue = state.items.filter((e) => e.calOverdue || e.maintOverdue).length;
  const rows = state.items.map((e) => `
    <tr class="rpt-row" data-id="${e.id}">
      <td class="input-mono">${esc(e.equipNo)}</td>
      <td>${esc(e.name)}</td>
      <td>${esc(e.model || "—")}</td>
      <td>${esc(e.location || "—")}</td>
      <td>${statusChip(e)}</td>
      <td>${fmtDate(e.nextCalDate)}</td>
      <td>${fmtDate(e.nextMaintDate)}</td>
      <td>${esc(e.custodian || "—")}</td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="inv-head">
        <div>
          <div class="card-title">设备台账 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 仪器管理：台账 + IQ/OQ/PQ 确认 + 校准/维护计划。${overdue ? `<b>${overdue} 台设备校准或维护已超期，超期设备不得用于产生 GLP 原始数据。</b>` : "当前无超期设备。"}</div>
        </div>
        <div class="inv-head-actions">
          ${state.canManage ? `<button class="btn btn-primary btn-sm" id="eq-new">登记设备</button>` : `<span class="hint">仅 SD / 组织管理员可登记</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无设备${state.canManage ? "，点击右上角登记。" : "。"}</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>编号</th><th>名称</th><th>型号</th><th>位置</th><th>状态</th><th>下次校准</th><th>下次维护</th><th>保管人</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
  $("#eq-new", root)?.addEventListener("click", () => {
    state.editingDraft = { name: "", model: "", manufacturer: "", serialNo: "", location: "", custodian: "", status: "in_use", purchaseDate: "", commissionDate: "", iqDate: "", oqDate: "", pqDate: "", nextCalDate: "", nextMaintDate: "", notes: "" };
    state.view = "edit";
    draw(root);
  });
  $$(".rpt-row", root).forEach((tr) => tr.addEventListener("click", () => openDetail(Number(tr.dataset.id)).then(() => draw(root))));
}

function drawEdit(root) {
  const d = state.editingDraft;
  const isNew = !d.id;
  const statusOpts = ["in_use", "maintenance"].map((s) => `<option value="${s}" ${d.status === s ? "selected" : ""}>${(STATUS[s] || {}).label || s}</option>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "登记设备" : `编辑设备 · ${esc(d.equipNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "登记后进入台账，编号自动生成；校准/维护日期用于超期提醒。" : "已停用的设备不可编辑。"}</div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">设备名称 *</span>
          <input class="input" id="eq-name" maxlength="200" value="${esc(d.name || "")}" placeholder="如：高效液相色谱仪"></label>
        <label class="field"><span class="form-section-title">型号</span>
          <input class="input" id="eq-model" maxlength="120" value="${esc(d.model || "")}"></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">制造商</span>
          <input class="input" id="eq-mfr" maxlength="120" list="eq-mfr-opts" value="${esc(d.manufacturer || "")}"></label>
        <label class="field"><span class="form-section-title">出厂序列号</span>
          <input class="input" id="eq-sn" maxlength="120" value="${esc(d.serialNo || "")}"></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">存放位置</span>
          <input class="input" id="eq-loc" maxlength="120" list="eq-loc-opts" value="${esc(d.location || "")}"></label>
        <label class="field"><span class="form-section-title">保管人</span>
          <span id="eq-cust-wrap"><input class="input" id="eq-cust" maxlength="100" value="${esc(d.custodian || "")}"></span></label>
      </div>
      <label class="field"><span class="form-section-title">状态</span>
        <select class="select" id="eq-status">${statusOpts}</select></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">购置日期</span>
          <input class="input" id="eq-purchase" type="date" value="${d.purchaseDate ? fmtDate(d.purchaseDate) : ""}"></label>
        <label class="field"><span class="form-section-title">启用日期</span>
          <input class="input" id="eq-commission" type="date" value="${d.commissionDate ? fmtDate(d.commissionDate) : ""}"></label>
      </div>
      <div class="form-section-title" style="margin-top:6px">安装/运行/性能确认（IQ/OQ/PQ）</div>
      <div class="tr-grid3">
        <label class="field"><span class="hint">IQ 安装确认</span>
          <input class="input" id="eq-iq" type="date" value="${d.iqDate ? fmtDate(d.iqDate) : ""}"></label>
        <label class="field"><span class="hint">OQ 运行确认</span>
          <input class="input" id="eq-oq" type="date" value="${d.oqDate ? fmtDate(d.oqDate) : ""}"></label>
        <label class="field"><span class="hint">PQ 性能确认</span>
          <input class="input" id="eq-pq" type="date" value="${d.pqDate ? fmtDate(d.pqDate) : ""}"></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">下次校准日期</span>
          <input class="input" id="eq-nextcal" type="date" value="${d.nextCalDate ? fmtDate(d.nextCalDate) : ""}"></label>
        <label class="field"><span class="form-section-title">下次维护日期</span>
          <input class="input" id="eq-nextmaint" type="date" value="${d.nextMaintDate ? fmtDate(d.nextMaintDate) : ""}"></label>
      </div>
      <label class="field"><span class="form-section-title">备注</span>
        <textarea class="input rpt-ta" id="eq-notes" rows="3">${esc(d.notes || "")}</textarea></label>
      <datalist id="eq-mfr-opts">${[...new Set(state.items.map((e) => e.manufacturer).filter(Boolean))].map((v) => `<option value="${esc(v)}">`).join("")}</datalist>
      <datalist id="eq-loc-opts">${[...new Set(state.items.map((e) => e.location).filter(Boolean))].map((v) => `<option value="${esc(v)}">`).join("")}</datalist>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="eq-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="eq-save" ${state.busy ? "disabled" : ""}>${state.busy ? "保存中…" : "保存"}</button>
      </div>
    </div>`;

  (async () => {
    const org = currentOrg();
    const md = await api(`/api/orgs/${org.id}/members`);
    const wrap = $("#eq-cust-wrap", root);
    if (!wrap) return;
    const cur = $("#eq-cust", root)?.value || "";
    const names = (md.members || []).map((m) => m.displayName || m.username);
    const isCustom = !!cur && !names.includes(cur);
    wrap.innerHTML = `<select class="select" id="eq-cust"><option value="">未指定</option>${names.map((n) => `<option value="${esc(n)}" ${!isCustom && cur === n ? "selected" : ""}>${esc(n)}</option>`).join("")}<option value="__custom__" ${isCustom ? "selected" : ""}>外部 / 手动输入…</option></select>
      <input class="input" id="eq-cust-custom" maxlength="100" style="margin-top:6px;${isCustom ? "" : "display:none"}" value="${isCustom ? esc(cur) : ""}" placeholder="外部保管人姓名">`;
    $("#eq-cust", root).addEventListener("change", (e) => {
      const c = $("#eq-cust-custom", root);
      if (c) c.style.display = e.target.value === "__custom__" ? "" : "none";
    });
  })();

  const collect = () => ({
    name: $("#eq-name", root).value,
    model: $("#eq-model", root).value,
    manufacturer: $("#eq-mfr", root).value,
    serial_no: $("#eq-sn", root).value,
    location: $("#eq-loc", root).value,
    custodian: $("#eq-cust", root).value === "__custom__" ? ($("#eq-cust-custom", root)?.value || "") : $("#eq-cust", root).value,
    status: $("#eq-status", root).value,
    purchaseDate: $("#eq-purchase", root).value || "",
    commissionDate: $("#eq-commission", root).value || "",
    iqDate: $("#eq-iq", root).value || "",
    oqDate: $("#eq-oq", root).value || "",
    pqDate: $("#eq-pq", root).value || "",
    nextCalDate: $("#eq-nextcal", root).value || "",
    nextMaintDate: $("#eq-nextmaint", root).value || "",
    notes: $("#eq-notes", root).value,
  });
  $("#eq-cancel", root).addEventListener("click", () => {
    state.view = d.id ? "detail" : "list";
    draw(root);
  });
  $("#eq-save", root).addEventListener("click", async () => {
    const body = collect();
    if (!body.name.trim()) { state.message = { type: "error", text: "设备名称不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = d.id
      ? await api(`${base}/${d.id}`, { method: "PATCH", body })
      : await api(base, { method: "POST", body });
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: d.id ? "已保存" : `已登记：${data.equipment.equipNo}` };
      await openDetail(data.equipment.id);
      await loadList();
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") };
      state.editingDraft = { ...d, ...body };
    }
    draw(root);
  });
}

function drawDetail(root) {
  const e = state.current;
  if (!e) { state.view = "list"; drawList(root); return; }
  const sigs = state.signatures.map((s) => `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  const cals = state.calibrations.map((c) => `
    <tr class="${c.voided ? "eq-cal-voided" : ""}">
      <td>${fmtDate(c.performedDate)}</td>
      <td>${esc(c.kind)}</td>
      <td>${esc(c.result)}${c.voided ? ` <span class="rpt-st rpt-st-voided">已作废</span>` : ""}</td>
      <td class="input-mono">${esc(c.certificateNo || "—")}</td>
      <td>${esc(c.agency || "—")}</td>
      <td>${esc(c.performer || c.createdByName || "—")}</td>
      <td>${fmtDate(c.dueDate)}</td>
      <td>${c.voided ? esc(c.voidReason) : (state.canManage && !c.voided ? `<button class="btn btn-sm btn-ghost eq-cal-void" data-id="${c.id}">作废</button>` : "")}</td>
    </tr>`).join("");
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((a) => `
        <div class="rpt-audit-item">
          <div><b>${esc(a.action)}</b> · ${esc(a.actorName)} · ${fmtTime(a.createdAt)}${a.reason ? ` · ${esc(a.reason)}` : ""}</div>
        </div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";

  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(e.name)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(e.equipNo)}</span> · ${statusChip(e)} · v${e.version}
              ${e.model ? ` · ${esc(e.model)}` : ""}${e.manufacturer ? ` · ${esc(e.manufacturer)}` : ""}${e.serialNo ? ` · SN ${esc(e.serialNo)}` : ""}
            </div>
            <div class="panel-desc">
              位置：${esc(e.location || "—")} · 保管人：${esc(e.custodian || "—")} · 登记：${esc(e.createdByName || "—")}（${fmtTime(e.createdAt)}）
              ${e.purchaseDate ? ` · 购置：${fmtDate(e.purchaseDate)}` : ""}${e.commissionDate ? ` · 启用：${fmtDate(e.commissionDate)}` : ""}
            </div>
            <div class="panel-desc">
              IQ：${fmtDate(e.iqDate)} · OQ：${fmtDate(e.oqDate)} · PQ：${fmtDate(e.pqDate)}
              · 上次校准：${fmtDate(e.lastCalDate)} · 下次校准：${fmtDate(e.nextCalDate)} · 下次维护：${fmtDate(e.nextMaintDate)}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="eq-back">返回列表</button>
            ${state.canAudit ? `<button class="btn btn-sm btn-ghost" id="eq-audit-btn">${state.auditOpen ? "收起审计" : "审计记录"}</button>` : ""}
            ${e.status !== "retired" && state.canManage ? `<button class="btn btn-sm" id="eq-edit">编辑</button>` : ""}
            ${e.status !== "retired" && state.canRecord ? `<button class="btn btn-sm" id="eq-cal">登记校准/维护</button>` : ""}
            ${e.status !== "retired" && state.canManage ? `<button class="btn btn-danger btn-sm" id="eq-retire">停用</button>` : ""}
          </div>
        </div>
        ${e.status === "retired" ? `<div class="rpt-msg rpt-msg-err">本设备已停用（${fmtTime(e.retiredAt)}）。原因：${esc(e.retireReason)}</div>` : ""}
        ${e.calOverdue ? `<div class="rpt-msg rpt-msg-err">校准已超期（下次校准 ${fmtDate(e.nextCalDate)}）。超期设备不得用于产生 GLP 原始数据，请尽快安排校准或停用。</div>` : ""}
        ${e.maintOverdue ? `<div class="rpt-msg rpt-msg-err">维护已超期（下次维护 ${fmtDate(e.nextMaintDate)}）。</div>` : ""}
        ${e.notes ? `<div class="rpt-sec"><h4>备注</h4><div class="rpt-sec-body">${esc(e.notes).replace(/\n/g, "<br>")}</div></div>` : ""}
        <div class="rpt-sec"><h4>校准 / 维护历史</h4>
          ${state.calibrations.length === 0 ? `<div class="hint">暂无记录。</div>` : `
          <div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>执行日期</th><th>类别</th><th>结果</th><th>证书编号</th><th>机构</th><th>执行人</th><th>下次到期</th><th></th></tr></thead>
            <tbody>${cals}</tbody></table></div>`}
        </div>
        ${sigs ? `<div class="rpt-audit"><div class="form-section-title">电子签名</div>
          <table class="rpt-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigs}</tbody></table></div>` : ""}
        ${auditHtml}
      </div>
    </div>`;

  $("#eq-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#eq-audit-btn", root)?.addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#eq-edit", root)?.addEventListener("click", () => {
    state.editingDraft = { ...e };
    state.view = "edit"; draw(root);
  });
  $("#eq-cal", root)?.addEventListener("click", () => openCalDialog(e, root));
  $("#eq-retire", root)?.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "停用设备",
      message: "停用后设备锁定不可再修改或登记校准，原因将永久记入审计。",
      label: "停用原因（必填）",
      confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("停用必须填写原因", "error"); return; }
    const password = await promptPassword({
      title: "停用设备",
      message: `停用「${e.equipNo} ${e.name}」需电子签名，请输入你的密码。`,
      confirmLabel: "确认停用",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${e.id}/retire`, { method: "POST", body: { reason, password } });
    if (data.ok) { state.message = { type: "ok", text: "已停用" }; await openDetail(e.id); await loadList(); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "停用失败") };
    draw(root);
  });
  $$(".eq-cal-void", root).forEach((b) => b.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "作废校准记录",
      message: "作废后该记录不再计入校准计划，原因将记入审计。",
      label: "作废原因（必填）",
      confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("作废必须填写原因", "error"); return; }
    const password = await promptPassword({
      title: "作废校准记录",
      message: "作废需电子签名，请输入你的密码。",
      confirmLabel: "确认作废",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${e.id}/calibrations/${b.dataset.id}/void`, { method: "POST", body: { reason, password } });
    if (data.ok) { state.message = { type: "ok", text: "已作废" }; await openDetail(e.id); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "作废失败") };
    draw(root);
  }));
}

async function openCalDialog(e, root) {
  const kind = await promptInput({
    title: "登记校准 / 维护",
    message: `为「${e.equipNo} ${e.name}」登记一条记录。`,
    label: "类别",
    options: state.calKinds,
    confirmLabel: "下一步",
  });
  if (kind === null) return;
  const kindFinal = kind || "校准";
  const result = await promptInput({
    title: "登记校准 / 维护",
    message: `类别：${kindFinal}。`,
    label: "结果",
    options: state.calResults,
    confirmLabel: "下一步",
  });
  if (result === null) return;
  const resultFinal = result || "合格";
  const performed = await promptInput({
    title: "登记校准 / 维护",
    label: "执行日期（YYYY-MM-DD，留空为今天）",
    type: "date",
    confirmLabel: "下一步",
  });
  if (performed === null) return;
  const due = await promptInput({
    title: "登记校准 / 维护",
    message: "该日期将刷新设备的下次校准/维护计划。",
    label: "下次到期日期（YYYY-MM-DD，可留空）",
    type: "date",
    confirmLabel: "下一步",
  });
  if (due === null) return;
  const cert = await promptInput({
    title: "登记校准 / 维护",
    label: "证书编号（可留空）",
    confirmLabel: "下一步",
  });
  if (cert === null) return;
  const agency = await promptInput({
    title: "登记校准 / 维护",
    label: "执行机构 / 执行人（可留空）",
    confirmLabel: "提交",
  });
  if (agency === null) return;
  const data = await api(`${orgPrefix()}/${e.id}/calibrations`, {
    method: "POST",
    body: { kind: kindFinal, result: resultFinal, performedDate: performed, dueDate: due, certificateNo: cert, agency: agency },
  });
  if (data.ok) { state.message = { type: "ok", text: "已登记，设备校准计划已刷新" }; await openDetail(e.id); await loadList(); }
  else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "登记失败") };
  draw(root);
}
