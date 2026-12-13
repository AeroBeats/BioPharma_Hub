// 实验方案：GLP 风格的试验方案与 supervisor 审核。
// 生命周期：草稿 → 提交审核 → 批准（密码电子签名，锁定）/ 退回（带意见，可改后重交）→ 作废。
// 审核人 = SD / 组织管理员，且不能审核自己编写的方案（职责分离）。
// 已批准方案可一键生成报告草稿：目的/系统/材料/方法四节原样带入，保证方法学与批准方案一致。
// 打印视图为 A4 方案版式，浏览器打印即可导出 PDF。
import { isLoggedIn, currentOrg, api } from "./auth.js";
import { toast, promptPassword, promptInput, confirmDialog, renderMarkdown } from "./ui.js";
import { mdEditor, aiSection } from "./md-editor.js";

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
  submitted: { label: "待审核" },
  approved: { label: "已批准" },
  rejected: { label: "已退回" },
  voided: { label: "已作废" },
};
const STUDY_TYPES = ["体外试验", "体内试验", "分析检测", "其他"];
const SECTIONS = [
  ["objective", "一、研究目的"],
  ["test_system", "二、试验系统"],
  ["materials", "三、材料与试剂"],
  ["methods", "四、试验方法"],
  ["schedule", "五、时间安排"],
  ["statistics", "六、检测指标与统计方法"],
];

const state = {
  loading: false, loadError: null, message: null,
  items: [], canWrite: false, canReview: false,
  view: "list",            // list | edit | detail
  current: null,           // 详情 protocol（含 sections）
  signatures: [],
  canVoid: false, canAudit: false, isAuthor: false,
  auditOpen: false, audit: null,
  editingDraft: null,
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/protocols` : null;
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
    state.canReview = !!data.canReview;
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
    state.current = data.protocol;
    state.signatures = data.signatures || [];
    state.canWrite = !!data.canWrite;
    state.canReview = !!data.canReview;
    state.canVoid = !!data.canVoid;
    state.canAudit = !!data.canAudit;
    state.isAuthor = !!data.isAuthor;
    state.auditOpen = false; state.audit = null;
    state.view = "detail";
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : "方案加载失败" };
  }
}

async function toggleAudit() {
  if (state.auditOpen) { state.auditOpen = false; return; }
  const base = orgPrefix();
  const data = await api(`${base}/${state.current.id}/audit`);
  if (data.ok) { state.audit = data.entries || []; state.signatures = data.signatures || state.signatures; state.auditOpen = true; }
  else state.message = { type: "error", text: "审计记录加载失败" };
}

// 供其他页面（如研究追溯）跳转并直接打开某个方案详情
let pendingOpenId = null;
export function requestOpenProtocol(id) {
  pendingOpenId = Number(id);
}

// ── 渲染 ────────────────────────────────────────────────
export async function renderProtocols(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">实验方案</div>
      <div class="state-desc">登录并在右上角「组织管理」中选择一个组织后，即可编写并提交 GLP 风格实验方案。</div></div>`;
    return;
  }
  await loadList();
  if (pendingOpenId) {
    const id = pendingOpenId;
    pendingOpenId = null;
    await openDetail(id);
  }
  draw(root);
}

function draw(root) {
  flushMessage();
  if (state.view === "list") drawList(root);
  else if (state.view === "edit") drawEdit(root);
  else drawDetail(root);
}

// 消息统一走右下角 toast 弹窗（页面长时顶部消息条看不到）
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
  const rows = state.items.map((p) => `
    <tr class="rpt-row" data-id="${p.id}">
      <td class="input-mono">${esc(p.protocolNo)}</td>
      <td>${esc(p.title)}</td>
      <td>${esc(p.studyType || "—")}</td>
      <td>${statusChip(p.status)}</td>
      <td>v${p.version}</td>
      <td>${fmtTime(p.updatedAt)}</td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="inv-head">
        <div>
          <div class="card-title">实验方案 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 方案先行：编写 → 提交 SD/管理员审核（不能审自己的）→ 批准后锁定，可一键生成报告草稿。</div>
        </div>
        <div class="inv-head-actions">
          ${state.canWrite ? `<button class="btn btn-primary btn-sm" id="prot-new">新建方案</button>` : `<span class="hint">QA 角色为只读</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无方案${state.canWrite ? "，点击右上角新建。" : "。"}</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>编号</th><th>标题</th><th>类型</th><th>状态</th><th>版本</th><th>更新时间</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
  $("#prot-new", root)?.addEventListener("click", () => {
    state.editingDraft = { title: "", studyType: STUDY_TYPES[0], objective: "", test_system: "", materials: "", methods: "", schedule: "", statistics: "" };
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
    <div class="field">
      <div class="form-section-head"><span class="form-section-title">${label}</span>
        <button type="button" class="btn btn-sm btn-ghost md-ai" data-f="${f}">AI 辅助</button></div>
      <div data-md="${f}"></div>
    </div>`).join("");
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新建方案" : `编辑方案 · ${esc(d.protocolNo || "")}`}</div>
      <div class="panel-desc">${isNew ? "保存后生成方案编号，处于草稿状态；提交审核前可随时修改。" : "保存后版本号 +1，并写入审计记录。被退回的方案修改后可重新提交。"}</div>
      <label class="field"><span class="form-section-title">方案标题 *</span>
        <input class="input" id="prot-title" maxlength="200" value="${esc(d.title || "")}" placeholder="如：XX 化合物 28 天经口给药毒性试验方案"></label>
      <label class="field"><span class="form-section-title">试验类型</span>
        <select class="select" id="prot-type">${typeOpts}</select></label>
      ${sections}
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="prot-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="prot-save" ${state.busy ? "disabled" : ""}>${state.busy ? "保存中…" : "保存草稿"}</button>
      </div>
    </div>`;

  const eds = {};
  SECTIONS.forEach(([f]) => {
    eds[f] = mdEditor({ value: d[f] ?? "", rows: 5, placeholder: "支持 Markdown：| 表格 |、### 标题、- 列表；从 Excel 复制表格粘贴自动转换" });
    root.querySelector(`[data-md="${f}"]`).appendChild(eds[f].node);
  });
  if (isNew) eds[SECTIONS[0][0]].focus();
  $$(".md-ai", root).forEach((b) => b.addEventListener("click", () => aiSection(eds, b.dataset.f, SECTIONS, () => $("#prot-title", root).value)));

  const collect = () => {
    const out = { title: $("#prot-title", root).value, study_type: $("#prot-type", root).value };
    SECTIONS.forEach(([f]) => { out[f] = eds[f].get(); });
    return out;
  };
  $("#prot-cancel", root).addEventListener("click", () => {
    state.view = d.id ? "detail" : "list";
    draw(root);
  });
  $("#prot-save", root).addEventListener("click", async () => {
    const body = collect();
    if (!body.title.trim()) { state.message = { type: "error", text: "方案标题不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = d.id
      ? await api(`${base}/${d.id}`, { method: "PATCH", body })
      : await api(base, { method: "POST", body });
    state.busy = false;
    if (data.ok) {
      state.message = { type: "ok", text: d.id ? "方案已保存" : `方案已创建：${data.protocol.protocolNo}` };
      await openDetail((data.protocol || {}).id ?? d.id);
      await loadList();
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : mapErr(data.error) };
      state.editingDraft = { ...d, ...body, studyType: body.study_type };
    }
    draw(root);
  });
}

function drawDetail(root) {
  const p = state.current;
  if (!p) { state.view = "list"; drawList(root); return; }
  const org = currentOrg();
  const sections = SECTIONS.map(([f, label]) => `
    <div class="rpt-sec"><h4>${label}</h4><div class="rpt-sec-body md-body">${p[f] ? renderMarkdown(p[f]) : `<span class="hint">（空）</span>`}</div></div>`).join("");
  const sigs = state.signatures.map((s) => `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  const editable = state.isAuthor && state.canWrite && (p.status === "draft" || p.status === "rejected");
  const auditHtml = state.auditOpen && state.audit ? `
    <div class="rpt-audit">
      <div class="form-section-title">审计时间线（append-only）</div>
      ${state.audit.map((e) => `
        <div class="rpt-audit-item">
          <div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · ${esc(e.reason)}` : ""}</div>
          ${(e.before || e.after) ? `<details><summary>变更快照</summary><pre class="rpt-pre">${esc(diffView(e.before, e.after))}</pre></details>` : ""}
        </div>`).join("") || `<div class="hint">暂无记录</div>`}
    </div>` : "";

  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(p.title)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(p.protocolNo)}</span> · ${esc(p.studyType || "—")} · ${statusChip(p.status)} · v${p.version}
              · 编制：${esc(p.createdByName || "—")}（${fmtTime(p.createdAt)}）
              ${p.submittedAt ? ` · 提交：${fmtTime(p.submittedAt)}` : ""}
              ${p.reviewedAt ? ` · 审核：${esc(p.reviewedByName || "—")}（${fmtTime(p.reviewedAt)}）` : ""}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="prot-back">返回列表</button>
            <button class="btn btn-sm" id="prot-print">打印 / 导出 PDF</button>
            ${state.canAudit ? `<button class="btn btn-sm btn-ghost" id="prot-audit">${state.auditOpen ? "收起审计" : "审计记录"}</button>` : ""}
            ${editable ? `<button class="btn btn-sm" id="prot-edit">编辑</button>` : ""}
            ${state.canWrite ? `<button class="btn btn-sm btn-ghost" id="prot-dup">复制为新草稿</button>` : ""}
            ${editable ? `<button class="btn btn-primary btn-sm" id="prot-submit">提交审核</button>` : ""}
            ${p.status === "submitted" && state.canReview ? `<button class="btn btn-danger btn-sm" id="prot-reject">退回</button>` : ""}
            ${p.status === "submitted" && state.canReview ? `<button class="btn btn-primary btn-sm" id="prot-approve">批准</button>` : ""}
            ${p.status === "approved" && state.canWrite ? `<button class="btn btn-primary btn-sm" id="prot-toreport">从方案创建报告</button>` : ""}
            ${p.status !== "voided" && state.canVoid ? `<button class="btn btn-danger btn-sm" id="prot-void">作废</button>` : ""}
          </div>
        </div>
        ${p.status === "rejected" ? `<div class="rpt-msg rpt-msg-err">方案被退回。审核意见：${esc(p.reviewComment)}</div>` : ""}
        ${p.status === "voided" ? `<div class="rpt-msg rpt-msg-err">本方案已作废。原因：${esc(p.voidReason)}</div>` : ""}
        ${p.status === "approved" && p.reviewComment ? `<div class="rpt-msg rpt-msg-ok">审核意见：${esc(p.reviewComment)}</div>` : ""}
        ${sections}
        ${sigs ? `<div class="rpt-audit"><div class="form-section-title">电子签名</div>
          <table class="rpt-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigs}</tbody></table></div>` : ""}
        ${auditHtml}
      </div>
    </div>
    ${printDoc(p, org)}`;

  $("#prot-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#prot-audit", root)?.addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#prot-print", root).addEventListener("click", () => {
    document.body.classList.add("rpt-printing");
    const done = () => { document.body.classList.remove("rpt-printing"); window.removeEventListener("afterprint", done); };
    window.addEventListener("afterprint", done);
    window.print();
  });
  $("#prot-edit", root)?.addEventListener("click", () => {
    state.editingDraft = { ...p, id: p.id, studyType: p.studyType };
    state.view = "edit"; draw(root);
  });
  $("#prot-dup", root)?.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "复制为新草稿",
      message: `将基于「${p.protocolNo}」创建新草稿方案：标题加"（副本）"后缀、全部章节复制，原方案不受影响。`,
      confirmLabel: "创建副本",
    });
    if (!ok) return;
    const body = { title: (p.title + "（副本）").slice(0, 200), study_type: p.studyType };
    SECTIONS.forEach(([f]) => { body[f] = p[f] || ""; });
    const data = await api(orgPrefix(), { method: "POST", body });
    if (data.ok) { state.message = { type: "ok", text: `副本已创建：${data.protocol.protocolNo}` }; await openDetail(data.protocol.id); await loadList(); }
    else state.message = { type: "error", text: mapErr(data.error) };
    draw(root);
  });
  $("#prot-submit", root)?.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "提交审核",
      message: `提交后方案「${p.protocolNo}」将锁定，等待 SD / 管理员审核；退回后才能再次修改。`,
      confirmLabel: "确认提交",
    });
    if (!ok) return;
    const data = await api(`${orgPrefix()}/${p.id}/submit`, { method: "POST", body: {} });
    if (data.ok) { state.message = { type: "ok", text: "已提交，等待审核" }; await openDetail(p.id); await loadList(); }
    else state.message = { type: "error", text: mapErr(data.error) };
    draw(root);
  });
  $("#prot-approve", root)?.addEventListener("click", async () => {
    const password = await promptPassword({
      title: "批准方案",
      message: `批准「${p.protocolNo}」后方案锁定，可据此开展试验并生成报告。此操作将以电子签名记录。`,
      confirmLabel: "确认批准",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${p.id}/review`, { method: "POST", body: { decision: "approve", password } });
    if (data.ok) { state.message = { type: "ok", text: "方案已批准并签署" }; await openDetail(p.id); await loadList(); }
    else state.message = { type: "error", text: mapErr(data.error) };
    draw(root);
  });
  $("#prot-reject", root)?.addEventListener("click", async () => {
    const comment = await promptInput({
      title: "退回方案",
      message: "退回后作者可修改并重新提交，意见将记入审计。",
      label: "审核意见（必填）",
      confirmLabel: "确认退回",
    });
    if (comment === null) return;
    if (!comment.trim()) { toast("退回必须填写审核意见", "error"); return; }
    const data = await api(`${orgPrefix()}/${p.id}/review`, { method: "POST", body: { decision: "reject", comment: comment.trim() } });
    if (data.ok) { state.message = { type: "ok", text: "已退回，意见已记录" }; await openDetail(p.id); await loadList(); }
    else state.message = { type: "error", text: mapErr(data.error) };
    draw(root);
  });
  $("#prot-toreport", root)?.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "从方案创建报告",
      message: "将生成报告草稿：研究目的 / 试验系统 / 材料与试剂 / 试验方法四节按批准方案原样带入，只需补写结果、偏离与结论。",
      confirmLabel: "创建报告草稿",
    });
    if (!ok) return;
    const data = await api(`${orgPrefix()}/${p.id}/to-report`, { method: "POST", body: {} });
    if (data.ok) {
      toast(`报告草稿已创建：${data.report.reportNo}`, "ok", 4000);
      location.hash = "#/reports";
    } else {
      state.message = { type: "error", text: mapErr(data.error) };
      draw(root);
    }
  });
  $("#prot-void", root)?.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "作废方案",
      message: "作废后方案不可恢复使用，原因将永久记入审计。",
      label: "作废原因（必填）",
      confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("作废必须填写原因", "error"); return; }
    const password = await promptPassword({
      title: "作废确认",
      message: `确认作废「${p.protocolNo}」？此操作将以电子签名记录。`,
      confirmLabel: "确认作废",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/${p.id}/void`, { method: "POST", body: { reason: reason.trim(), password } });
    if (data.ok) { state.message = { type: "ok", text: "方案已作废，已记入审计" }; await openDetail(p.id); await loadList(); }
    else state.message = { type: "error", text: mapErr(data.error) };
    draw(root);
  });
}

function mapErr(e) {
  const m = {
    "密码不正确，批准取消": "密码不正确，批准已取消",
    "密码不正确，作废取消": "密码不正确，作废已取消",
    "只能修改自己编写的方案": "只能修改自己编写的方案",
    "只能提交自己编写的方案": "只能提交自己编写的方案",
    "已提交/已批准的方案不可修改": "方案已锁定，不可修改",
    "仅 SD / 组织管理员可审核，且不能审核自己编写的方案": "仅 SD / 管理员可审核，且不能审核自己编写的方案",
    "仅已批准的方案可生成报告": "仅已批准的方案可生成报告",
    "试验方法为空，不能提交审核": "「试验方法」为空，不能提交审核",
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
function printDoc(p, org) {
  const sigRows = state.signatures.map((s) =>
    `<tr><td>${esc(s.username)}</td><td>${esc(s.meaning)}</td><td>${fmtTime(s.signedAt)}</td></tr>`).join("");
  return `
  <div class="rpt-doc">
    <div class="rpt-doc-head">
      <div class="rpt-doc-org">${esc(org?.name || "")}</div>
      <h2>实验方案</h2>
      <div class="rpt-doc-no">方案编号：<b>${esc(p.protocolNo)}</b> · 版本：v${p.version} · 状态：${(STATUS[p.status] || {}).label || p.status}</div>
    </div>
    <h3>${esc(p.title)}</h3>
    <div class="rpt-doc-meta">试验类型：${esc(p.studyType || "—")} · 编制人：${esc(p.createdByName || "—")} · 创建时间：${fmtTime(p.createdAt)}
      ${p.reviewedAt ? ` · 审核人：${esc(p.reviewedByName || "—")} · 审核时间：${fmtTime(p.reviewedAt)}` : ""}</div>
    ${p.status === "voided" ? `<div class="rpt-doc-void">本方案已作废。原因：${esc(p.voidReason)}</div>` : ""}
    ${SECTIONS.map(([f, label]) => `<h4>${label}</h4><div class="rpt-doc-sec md-body">${p[f] ? renderMarkdown(p[f]) : "（空）"}</div>`).join("")}
    ${p.reviewComment ? `<h4>审核意见</h4><div class="rpt-doc-sec">${esc(p.reviewComment)}</div>` : ""}
    ${sigRows ? `<h4>电子签名记录</h4><table class="rpt-doc-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigRows}</tbody></table>` : ""}
    <div class="rpt-doc-sign">
      <div>编制人（签字）：＿＿＿＿＿＿＿＿＿＿</div>
      <div>审核人（签字）：＿＿＿＿＿＿＿＿＿＿</div>
      <div>日期：＿＿＿＿＿＿＿＿＿＿</div>
    </div>
    <div class="rpt-doc-foot">本文档由 BioPharma Hub 生成 · 打印时间：${fmtTime(new Date().toISOString())} · ${esc(p.protocolNo)}</div>
  </div>`;
}
