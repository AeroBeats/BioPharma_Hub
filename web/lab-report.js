// 实验报告：GLP 风格的结果报告模块。
// 生命周期：草稿 → 定稿（密码重认证 + 电子签名，锁定不可改）→ 作废（必填原因）。
// 所有变更写入 append-only 审计（后端 AuditLog），详情页可查看时间线。
// QA 角色只读（GLP 职责分离）；定稿/作废仅 SD 与组织管理员可操作。
// 打印视图为 A4 报告版式，浏览器打印即可导出 PDF。
import { isLoggedIn, currentOrg, api } from "./auth.js";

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
  draft: { label: "草稿" },
  finalized: { label: "已定稿" },
  voided: { label: "已作废" },
};
const STUDY_TYPES = ["体外试验", "体内试验", "分析检测", "其他"];
const SECTIONS = [
  ["objective", "一、研究目的"],
  ["test_system", "二、试验系统"],
  ["materials", "三、材料与试剂"],
  ["methods", "四、试验方法"],
  ["results", "五、试验结果"],
  ["deviations", "六、偏离说明"],
  ["conclusion", "七、结论"],
];

const state = {
  loading: false, loadError: null, message: null,
  items: [], canWrite: false, canSign: false,
  view: "list",            // list | edit | detail
  current: null,           // 详情 report（含 sections）
  signatures: [], sectionLabels: [],
  auditOpen: false, audit: null,
  editingDraft: null,      // 编辑中的表单数据
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/reports` : null;
}

async function loadList() {
  const base = orgPrefix();
  if (!base) return;
  state.loading = true; state.loadError = null;
  const data = await api(base);
  state.loading = false;
  if (data.ok) {
    state.items = data.items || [];
    state.canWrite = !!data.canWrite;
    state.canSign = !!data.canSign;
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
    state.current = data.report;
    state.signatures = data.signatures || [];
    state.canWrite = !!data.canWrite;
    state.canSign = !!data.canSign;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : "报告加载失败" };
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
export async function renderReports(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">实验报告</div>
      <div class="state-desc">登录并在「组织」中选择一个组织后，即可管理 GLP 风格实验报告。</div></div>`;
    return;
  }
  await loadList();
  draw(root);
}

function draw(root) {
  if (state.view === "list") drawList(root);
  else if (state.view === "edit") drawEdit(root);
  else drawDetail(root);
}

function messageBar() {
  if (!state.message) return "";
  const m = state.message;
  state.message = null;
  return `<div class="rpt-msg ${m.type === "error" ? "rpt-msg-err" : "rpt-msg-ok"}">${esc(m.text)}</div>`;
}

function statusChip(s) {
  const st = STATUS[s] || { label: s };
  return `<span class="rpt-st rpt-st-${esc(s)}">${st.label}</span>`;
}

function drawList(root) {
  const org = currentOrg();
  const rows = state.items.map((r) => `
    <tr class="rpt-row" data-id="${r.id}">
      <td class="input-mono">${esc(r.reportNo)}</td>
      <td>${esc(r.title)}</td>
      <td>${esc(r.studyType || "—")}</td>
      <td>${statusChip(r.status)}</td>
      <td>v${r.version}</td>
      <td>${fmtTime(r.updatedAt)}</td>
    </tr>`).join("");
  root.innerHTML = `
    ${messageBar()}
    <div class="card rpt-panel">
      <div class="inv-head">
        <div>
          <div class="card-title">实验报告 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 风格结果报告：草稿可编辑，定稿需 SD/管理员密码签署，全程留痕、不可删除。</div>
        </div>
        <div class="inv-head-actions">
          ${state.canWrite ? `<button class="btn btn-primary btn-sm" id="rpt-new">新建报告</button>` : `<span class="hint">QA 角色为只读</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无报告${state.canWrite ? "，点击右上角新建。" : "。"}</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>编号</th><th>标题</th><th>类型</th><th>状态</th><th>版本</th><th>更新时间</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
  $("#rpt-new", root)?.addEventListener("click", () => {
    state.editingDraft = { title: "", studyType: STUDY_TYPES[0], objective: "", test_system: "", materials: "", methods: "", results: "", deviations: "", conclusion: "" };
    state.view = "edit";
    draw(root);
  });
  $$(".rpt-row", root).forEach((tr) => tr.addEventListener("click", () => openDetail(Number(tr.dataset.id)).then(() => draw(root))));
}

function drawEdit(root) {
  const d = state.editingDraft;
  const isNew = !d.id;
  const typeOpts = STUDY_TYPES.map((t) => `<option value="${t}" ${d.studyType === t ? "selected" : ""}>${t}</option>`).join("");
  const sections = SECTIONS.map(([f, label]) => `
    <label class="field"><span class="form-section-title">${label}</span>
      <textarea class="input rpt-ta" data-f="${f}" rows="4" ${isNew && f === "objective" ? "autofocus" : ""}>${esc(d[f] ?? "")}</textarea>
    </label>`).join("");
  root.innerHTML = `
    ${messageBar()}
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新建报告" : `编辑草稿 · ${esc(d.reportNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "保存后生成报告编号，处于草稿状态，可随时修改。" : "草稿保存后版本号 +1，并写入审计记录。"}</div>
      <label class="field"><span class="form-section-title">报告标题 *</span>
        <input class="input" id="rpt-title" maxlength="200" value="${esc(d.title || "")}" placeholder="如：XX 化合物 28 天经口给药毒性试验结果报告"></label>
      <label class="field"><span class="form-section-title">试验类型</span>
        <select class="select" id="rpt-type">${typeOpts}</select></label>
      ${sections}
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="rpt-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="rpt-save" ${state.busy ? "disabled" : ""}>${state.busy ? "保存中…" : "保存草稿"}</button>
      </div>
    </div>`;

  const collect = () => {
    const out = { title: $("#rpt-title", root).value, study_type: $("#rpt-type", root).value };
    $$(".rpt-ta", root).forEach((ta) => { out[ta.dataset.f] = ta.value; });
    return out;
  };
  $("#rpt-cancel", root).addEventListener("click", () => {
    state.view = d.id ? "detail" : "list";
    draw(root);
  });
  $("#rpt-save", root).addEventListener("click", async () => {
    const body = collect();
    if (!body.title.trim()) { state.message = { type: "error", text: "报告标题不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = d.id
      ? await api(`${base}/${d.id}`, { method: "PATCH", body })
      : await api(base, { method: "POST", body });
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: d.id ? "草稿已保存" : `报告已创建：${data.report.reportNo}` };
      await openDetail((data.report || {}).id ?? d.id);
      await loadList();
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") };
      state.editingDraft = { ...d, ...body, studyType: body.study_type };
    }
    draw(root);
  });
}

function drawDetail(root) {
  const r = state.current;
  if (!r) { state.view = "list"; drawList(root); return; }
  const org = currentOrg();
  const sections = SECTIONS.map(([f, label]) => `
    <div class="rpt-sec"><h4>${label}</h4><div class="rpt-sec-body">${r[f] ? esc(r[f]).replace(/\n/g, "<br>") : `<span class="hint">（空）</span>`}</div></div>`).join("");
  const sigs = state.signatures.map((s) => `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((e) => `
        <div class="rpt-audit-item">
          <div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · 原因：${esc(e.reason)}` : ""}</div>
          ${(e.before || e.after) ? `<details><summary>变更快照</summary><pre class="rpt-pre">${esc(diffView(e.before, e.after))}</pre></details>` : ""}
        </div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";

  root.innerHTML = `
    ${messageBar()}
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(r.title)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(r.reportNo)}</span> · ${esc(r.studyType || "—")} · ${statusChip(r.status)} · v${r.version}
              · 创建：${esc(r.createdByName || "—")}（${fmtTime(r.createdAt)}）
              ${r.status !== "draft" ? ` · ${r.status === "finalized" ? "定稿" : "作废"}：${esc(r.finalizedByName || "—")}（${fmtTime(r.finalizedAt)}）` : ""}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="rpt-back">返回列表</button>
            <button class="btn btn-sm" id="rpt-print">打印 / 导出 PDF</button>
            <button class="btn btn-sm btn-ghost" id="rpt-audit">${state.auditOpen ? "收起审计" : "审计记录"}</button>
            ${r.status === "draft" && state.canWrite ? `<button class="btn btn-sm" id="rpt-edit">编辑</button>` : ""}
            ${r.status === "draft" && state.canSign ? `<button class="btn btn-primary btn-sm" id="rpt-finalize">定稿签署</button>` : ""}
            ${r.status !== "voided" && state.canSign ? `<button class="btn btn-danger btn-sm" id="rpt-void">作废</button>` : ""}
          </div>
        </div>
        ${r.status === "voided" ? `<div class="rpt-msg rpt-msg-err">本报告已作废。原因：${esc(r.voidReason)}</div>` : ""}
        ${sections}
        ${sigs ? `<div class="rpt-audit"><div class="form-section-title">电子签名</div>
          <table class="rpt-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigs}</tbody></table></div>` : ""}
        ${auditHtml}
        <div id="rpt-signbox"></div>
      </div>
    </div>
    ${printDoc(r, org)}`;

  $("#rpt-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#rpt-audit", root).addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#rpt-edit", root)?.addEventListener("click", () => {
    state.editingDraft = { ...r, id: r.id, studyType: r.studyType };
    state.view = "edit"; draw(root);
  });
  $("#rpt-print", root).addEventListener("click", () => {
    document.body.classList.add("rpt-printing");
    const done = () => { document.body.classList.remove("rpt-printing"); window.removeEventListener("afterprint", done); };
    window.addEventListener("afterprint", done);
    window.print();
  });
  $("#rpt-finalize", root)?.addEventListener("click", () => signBox(root, "finalize"));
  $("#rpt-void", root)?.addEventListener("click", () => signBox(root, "void"));
}

// 定稿/作废的密码重认证小面板（Part 11：签署需重新认证）
function signBox(root, mode) {
  const box = $("#rpt-signbox", root);
  const isVoid = mode === "void";
  box.innerHTML = `
    <div class="rpt-signbox">
      <div class="form-section-title">${isVoid ? "作废报告" : "定稿签署"}（电子签名，需重新输入密码确认）</div>
      ${isVoid ? `<label class="field"><span class="hint">作废原因（必填，将永久记入审计）</span>
        <textarea class="input" id="rpt-void-reason" rows="2"></textarea></label>` : ""}
      <label class="field"><span class="hint">当前账号密码</span>
        <input class="input" type="password" id="rpt-sign-pw" autocomplete="current-password"></label>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="rpt-sign-cancel">取消</button>
        <button class="btn ${isVoid ? "btn-danger" : "btn-primary"} btn-sm" id="rpt-sign-ok">${isVoid ? "确认作废" : "确认签署（定稿后不可修改）"}</button>
      </div>
    </div>`;
  $("#rpt-sign-cancel", box).addEventListener("click", () => { box.innerHTML = ""; });
  $("#rpt-sign-ok", box).addEventListener("click", async () => {
    const password = $("#rpt-sign-pw", box).value;
    const body = { password };
    if (isVoid) {
      body.reason = $("#rpt-void-reason", box).value.trim();
      if (!body.reason) { state.message = { type: "error", text: "作废必须填写原因" }; draw(root); return; }
    }
    const base = orgPrefix();
    const data = await api(`${base}/${state.current.id}/${isVoid ? "void" : "finalize"}`, { method: "POST", body });
    if (data.ok) {
      state.message = { type: "ok", text: isVoid ? "报告已作废，已记入审计" : "报告已定稿并签署" };
      await openDetail(state.current.id);
    } else {
      state.message = { type: "error", text: mapErr(data.error) };
    }
    draw(root);
  });
}

function mapErr(e) {
  const m = {
    "密码不正确，定稿取消": "密码不正确，签署已取消",
    "密码不正确，作废取消": "密码不正确，作废已取消",
    "试验结果为空，不能定稿": "「试验结果」为空，不能定稿",
    "已定稿/作废的报告不可修改": "该报告已锁定，不可修改",
    "仅研究负责人（SD）或组织管理员可执行此操作": "仅 SD / 组织管理员可定稿或作废",
    network: "无法连接服务器",
  };
  return m[e] || e || "操作失败";
}

function diffView(before, after) {
  try {
    const b = before ? JSON.parse(before) : null;
    const a = after ? JSON.parse(after) : null;
    if (!b || !a) return after || before || "";
    const lines = [];
    for (const k of Object.keys(a)) {
      if (String(b[k] ?? "") !== String(a[k] ?? "")) lines.push(`${k}: ${JSON.stringify(b[k] ?? "")} → ${JSON.stringify(a[k] ?? "")}`);
    }
    return lines.join("\n") || "（无字段变化）";
  } catch { return after || before || ""; }
}

// A4 打印文档（屏幕隐藏，@media print 时显示）
function printDoc(r, org) {
  const sigRows = state.signatures.map((s) =>
    `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  return `
  <div class="rpt-doc">
    <div class="rpt-doc-head">
      <div class="rpt-doc-org">${esc(org?.name || "")}</div>
      <h2>实验结果报告</h2>
      <div class="rpt-doc-no">报告编号：<b>${esc(r.reportNo)}</b> · 版本：v${r.version} · 状态：${(STATUS[r.status] || {}).label || r.status}</div>
    </div>
    <h3>${esc(r.title)}</h3>
    <div class="rpt-doc-meta">试验类型：${esc(r.studyType || "—")} · 编制人：${esc(r.createdByName || "—")} · 创建时间：${fmtTime(r.createdAt)}
      ${r.finalizedAt ? ` · 定稿人：${esc(r.finalizedByName || "—")} · 定稿时间：${fmtTime(r.finalizedAt)}` : ""}</div>
    ${r.status === "voided" ? `<div class="rpt-doc-void">本报告已作废。原因：${esc(r.voidReason)}</div>` : ""}
    ${SECTIONS.map(([f, label]) => `<h4>${label}</h4><div class="rpt-doc-sec">${r[f] ? esc(r[f]).replace(/\n/g, "<br>") : "（空）"}</div>`).join("")}
    ${sigRows ? `<h4>电子签名记录</h4><table class="rpt-doc-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigRows}</tbody></table>` : ""}
    <div class="rpt-doc-sign">
      <div>研究负责人（签字）：＿＿＿＿＿＿＿＿＿＿</div>
      <div>日期：＿＿＿＿＿＿＿＿＿＿</div>
    </div>
    <div class="rpt-doc-foot">本报告由 BioPharma Hub 生成 · 打印时间：${fmtTime(new Date().toISOString())} · ${esc(r.reportNo)}</div>
  </div>`;
}
