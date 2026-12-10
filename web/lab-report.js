// 实验报告：GLP 风格的结果报告模块。
// 生命周期：草稿 → 定稿（密码重认证 + 电子签名，锁定不可改）→ 作废（必填原因）。
// 所有变更写入 append-only 审计（后端 AuditLog），详情页可查看时间线。
// QA 角色只读（GLP 职责分离）；定稿/作废仅 SD 与组织管理员可操作。
// 打印视图为 A4 报告版式，浏览器打印即可导出 PDF。
import { isLoggedIn, currentOrg, api, apiBase, getToken } from "./auth.js";
import { toast, promptPassword, promptInput, renderMarkdown, confirmDialog } from "./ui.js";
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

function fmtSize(n) {
  if (n == null) return "—";
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(2) + " MB";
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
  attachments: [],         // 原始数据附件（含已被替换的历史版本）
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
    state.attachments = data.attachments || [];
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
    <div class="field">
      <div class="form-section-head"><span class="form-section-title">${label}</span>
        <button type="button" class="btn btn-sm btn-ghost md-ai" data-f="${f}">AI 辅助</button></div>
      <div data-md="${f}"></div>
    </div>`).join("");
  root.innerHTML = `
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

  const eds = {};
  SECTIONS.forEach(([f]) => {
    eds[f] = mdEditor({ value: d[f] ?? "", rows: 4, placeholder: "支持 Markdown：| 表格 |、### 标题、- 列表；从 Excel 复制表格粘贴自动转换" });
    root.querySelector(`[data-md="${f}"]`).appendChild(eds[f].node);
  });
  if (isNew) eds.objective.focus();
  $$(".md-ai", root).forEach((b) => b.addEventListener("click", () =>
    aiSection(eds, b.dataset.f, SECTIONS, () => $("#rpt-title", root).value)));

  const collect = () => {
    const out = { title: $("#rpt-title", root).value, study_type: $("#rpt-type", root).value };
    SECTIONS.forEach(([f]) => { out[f] = eds[f].get(); });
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
    <div class="rpt-sec"><h4>${label}</h4><div class="rpt-sec-body md-body">${r[f] ? renderMarkdown(r[f]) : `<span class="hint">（空）</span>`}</div></div>`).join("");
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
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">${esc(r.title)}</div>
            <div class="panel-desc">
              <span class="input-mono">${esc(r.reportNo)}</span> · ${esc(r.studyType || "—")} · ${statusChip(r.status)} · v${r.version}
              ${r.protocolNo ? ` · 基于方案 <span class="input-mono">${esc(r.protocolNo)}</span>` : ""}
              · 创建：${esc(r.createdByName || "—")}（${fmtTime(r.createdAt)}）
              ${r.status !== "draft" ? ` · ${r.status === "finalized" ? "定稿" : "作废"}：${esc(r.finalizedByName || "—")}（${fmtTime(r.finalizedAt)}）` : ""}
            </div>
          </div>
          <div class="inv-head-actions">
            <button class="btn btn-sm btn-ghost" id="rpt-back">返回列表</button>
            <button class="btn btn-sm" id="rpt-print">打印 / 导出 PDF</button>
            <button class="btn btn-sm btn-ghost" id="rpt-audit">${state.auditOpen ? "收起审计" : "审计记录"}</button>
            ${r.status === "draft" && state.canWrite ? `<button class="btn btn-sm" id="rpt-edit">编辑</button>` : ""}
            ${state.canWrite ? `<button class="btn btn-sm btn-ghost" id="rpt-dup">复制为新草稿</button>` : ""}
            ${r.status === "draft" && state.canSign ? `<button class="btn btn-primary btn-sm" id="rpt-finalize">定稿签署</button>` : ""}
            ${r.status !== "voided" && state.canSign ? `<button class="btn btn-danger btn-sm" id="rpt-void">作废</button>` : ""}
          </div>
        </div>
        ${r.status === "voided" ? `<div class="rpt-msg rpt-msg-err">本报告已作废。原因：${esc(r.voidReason)}</div>` : ""}
        ${sections}
        ${attachmentPanel(r)}
        ${sigs ? `<div class="rpt-audit"><div class="form-section-title">电子签名</div>
          <table class="rpt-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigs}</tbody></table></div>` : ""}
        ${auditHtml}
      </div>
    </div>
    ${printDoc(r, org)}`;

  $("#rpt-back", root).addEventListener("click", () => { state.view = "list"; loadList().then(() => draw(root)); });
  $("#rpt-audit", root).addEventListener("click", () => toggleAudit().then(() => draw(root)));
  $("#rpt-edit", root)?.addEventListener("click", () => {
    state.editingDraft = { ...r, id: r.id, studyType: r.studyType };
    state.view = "edit"; draw(root);
  });
  $("#rpt-dup", root)?.addEventListener("click", async () => {
    const ok = await confirmDialog({ title: "复制为新草稿", message: `将以「${r.title}」的内容创建一份新草稿，原报告不受影响。`, confirmLabel: "复制" });
    if (!ok) return;
    const body = { title: (r.title + "（副本）").slice(0, 200), study_type: r.studyType || "" };
    SECTIONS.forEach(([f]) => { body[f] = r[f] ?? ""; });
    const data = await api(orgPrefix(), { method: "POST", body });
    if (data.ok && data.report) {
      state.message = { type: "ok", text: `已创建副本：${data.report.reportNo}` };
      await openDetail(data.report.id);
      await loadList();
      draw(root);
    } else {
      state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "复制失败") };
      draw(root);
    }
  });
  $("#rpt-print", root).addEventListener("click", () => {
    document.body.classList.add("rpt-printing");
    const done = () => { document.body.classList.remove("rpt-printing"); window.removeEventListener("afterprint", done); };
    window.addEventListener("afterprint", done);
    window.print();
  });
  $("#rpt-finalize", root)?.addEventListener("click", () => signFlow(root, "finalize"));
  $("#rpt-void", root)?.addEventListener("click", () => signFlow(root, "void"));

  // 原始数据附件交互
  $("#rpt-att-add", root)?.addEventListener("click", async () => {
    const f = $("#rpt-att-file", root)?.files?.[0];
    if (!f) { state.message = { type: "error", text: "请先选择文件" }; draw(root); return; }
    await uploadAtt(f, null, root);
  });
  $$("[data-dl]", root).forEach((b) => b.addEventListener("click", () => downloadAtt(Number(b.dataset.dl), root)));
  $$("[data-rep]", root).forEach((b) => b.addEventListener("click", () => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.onchange = async () => { if (inp.files[0]) await uploadAtt(inp.files[0], Number(b.dataset.rep), root); };
    inp.click();
  }));
  $$("[data-del]", root).forEach((b) => b.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "移除附件",
      message: "文件按 GLP 要求保留在服务器，此操作仅从列表移除并记入审计。",
      label: "移除原因（必填）",
      confirmLabel: "确认移除",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("移除附件必须填写原因", "error"); return; }
    const data = await api(`${orgPrefix()}/${state.current.id}/attachments/${b.dataset.del}`, { method: "DELETE", body: { reason: reason.trim() } });
    if (data.ok) {
      state.message = { type: "ok", text: "附件已移除并记入审计" };
      await openDetail(state.current.id);
    } else {
      state.message = { type: "error", text: mapErr(data.error) };
    }
    draw(root);
  }));
}

// 原始数据附件面板：只增不改，替换保留旧版，SHA-256 为防篡改指纹
function attachmentPanel(r) {
  const editable = state.canWrite && r.status === "draft";
  const rows = state.attachments.map((a) => `
    <tr>
      <td>${esc(a.originalName)}${a.superseded ? ` <span class="rpt-st rpt-st-superseded">已被替换</span>` : ""}</td>
      <td>${fmtSize(a.sizeBytes)}</td>
      <td class="input-mono" title="${esc(a.sha256)}">${esc(a.sha256.slice(0, 16))}…</td>
      <td>${esc(a.uploadedByName || "—")}<br><span class="hint">${fmtTime(a.createdAt)}</span></td>
      <td class="rpt-att-ops">
        <button class="btn btn-sm btn-ghost" data-dl="${a.id}">下载</button>
        ${editable && !a.superseded ? `<button class="btn btn-sm btn-ghost" data-rep="${a.id}">替换</button>` : ""}
        ${editable ? `<button class="btn btn-sm btn-ghost" data-del="${a.id}">移除</button>` : ""}
      </td>
    </tr>`).join("");
  return `
    <div class="rpt-sec">
      <h4>原始数据附件${editable ? `
        <span class="rpt-att-up">
          <input type="file" id="rpt-att-file" class="rpt-att-input">
          <button class="btn btn-sm" id="rpt-att-add">上传</button>
        </span>` : ""}</h4>
      <div class="panel-desc">只增不改：「替换」会保留旧版本并标记；SHA-256 为防篡改指纹，定稿时清单与哈希一并锁入审计。</div>
      ${state.attachments.length === 0 ? `<div class="hint">暂无附件（仪器导出数据、图谱、照片等原始记录可在此归档）</div>`
        : `<div class="inv-table-wrap"><table class="rpt-table">
            <thead><tr><th>文件名</th><th>大小</th><th>SHA-256</th><th>上传</th><th>操作</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`}
    </div>`;
}

async function uploadAtt(file, replaces, root) {
  const fd = new FormData();
  fd.append("file", file);
  if (replaces) fd.append("replaces", String(replaces));
  state.busy = true;
  let data;
  try {
    const res = await fetch(`${apiBase()}${orgPrefix()}/${state.current.id}/attachments`, {
      method: "POST",
      headers: { Authorization: "Bearer " + getToken() },
      body: fd,
    });
    data = await res.json().catch(() => ({ ok: false, error: res.status === 413 ? "文件超过大小上限" : "bad_response" }));
  } catch {
    data = { ok: false, error: "network", message: "无法连接服务器" };
  }
  state.busy = false;
  if (data.ok) {
    state.message = { type: "ok", text: replaces ? "已上传新版本，旧版本已标记为「已被替换」" : "原始数据已上传" };
    await openDetail(state.current.id);
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : mapErr(data.error) };
  }
  draw(root);
}

async function downloadAtt(id, root) {
  const a = state.attachments.find((x) => x.id === id);
  try {
    const res = await fetch(`${apiBase()}${orgPrefix()}/${state.current.id}/attachments/${id}/download`, {
      headers: { Authorization: "Bearer " + getToken() },
    });
    if (!res.ok) throw new Error("download failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const el = document.createElement("a");
    el.href = url;
    el.download = a?.originalName || "attachment";
    document.body.appendChild(el);
    el.click();
    el.remove();
    URL.revokeObjectURL(url);
  } catch {
    state.message = { type: "error", text: "下载失败" };
    draw(root);
  }
}

// 定稿/作废：居中弹窗输入（作废先填原因），密码重认证（Part 11：签署需重新认证）
async function signFlow(root, mode) {
  const isVoid = mode === "void";
  const r = state.current;
  let reason = "";
  if (isVoid) {
    const input = await promptInput({
      title: "作废报告",
      message: "作废后报告不可恢复，原因将永久记入审计。",
      label: "作废原因（必填）",
      confirmLabel: "下一步",
    });
    if (input === null) return;
    reason = input.trim();
    if (!reason) { toast("作废必须填写原因", "error"); return; }
  }
  const password = await promptPassword({
    title: isVoid ? "作废确认" : "定稿签署",
    message: isVoid
      ? `确认作废「${r.reportNo}」？此操作将以电子签名记录。`
      : `定稿后「${r.reportNo}」将被锁定，不可再修改。此操作将以电子签名记录。`,
    confirmLabel: isVoid ? "确认作废" : "确认签署（定稿后不可修改）",
  });
  if (password === null) return;
  const body = { password };
  if (isVoid) body.reason = reason;
  const data = await api(`${orgPrefix()}/${r.id}/${isVoid ? "void" : "finalize"}`, { method: "POST", body });
  if (data.ok) {
    state.message = { type: "ok", text: isVoid ? "报告已作废，已记入审计" : "报告已定稿并签署" };
    await openDetail(r.id);
  } else {
    state.message = { type: "error", text: mapErr(data.error) };
  }
  draw(root);
}

function mapErr(e) {
  const m = {
    "密码不正确，定稿取消": "密码不正确，签署已取消",
    "密码不正确，作废取消": "密码不正确，作废已取消",
    "试验结果为空，不能定稿": "「试验结果」为空，不能定稿",
    "已定稿/作废的报告不可修改": "该报告已锁定，不可修改",
    "已定稿/作废的报告不可修改附件": "报告已锁定，附件不可修改",
    "移除附件必须填写原因": "移除附件必须填写原因",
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
  const attRows = state.attachments.filter((a) => !a.superseded).map((a) =>
    `<tr><td>${esc(a.originalName)}</td><td>${fmtSize(a.sizeBytes)}</td><td class="rpt-doc-hash">${esc(a.sha256)}</td><td>${esc(a.uploadedByName || "—")}</td><td>${fmtTime(a.createdAt)}</td></tr>`).join("");
  return `
  <div class="rpt-doc">
    <div class="rpt-doc-head">
      <div class="rpt-doc-org">${esc(org?.name || "")}</div>
      <h2>实验结果报告</h2>
      <div class="rpt-doc-no">报告编号：<b>${esc(r.reportNo)}</b> · 版本：v${r.version} · 状态：${(STATUS[r.status] || {}).label || r.status}</div>
    </div>
    <h3>${esc(r.title)}</h3>
    <div class="rpt-doc-meta">试验类型：${esc(r.studyType || "—")} · 编制人：${esc(r.createdByName || "—")} · 创建时间：${fmtTime(r.createdAt)}
      ${r.protocolNo ? ` · 依据方案：${esc(r.protocolNo)}` : ""}
      ${r.finalizedAt ? ` · 定稿人：${esc(r.finalizedByName || "—")} · 定稿时间：${fmtTime(r.finalizedAt)}` : ""}</div>
    ${r.status === "voided" ? `<div class="rpt-doc-void">本报告已作废。原因：${esc(r.voidReason)}</div>` : ""}
    ${SECTIONS.map(([f, label]) => `<h4>${label}</h4><div class="rpt-doc-sec md-body">${r[f] ? renderMarkdown(r[f]) : "（空）"}</div>`).join("")}
    ${attRows ? `<h4>原始数据附件清单</h4><table class="rpt-doc-table"><thead><tr><th>文件名</th><th>大小</th><th>SHA-256</th><th>上传人</th><th>上传时间</th></tr></thead><tbody>${attRows}</tbody></table>` : ""}
    ${sigRows ? `<h4>电子签名记录</h4><table class="rpt-doc-table"><thead><tr><th>签署人</th><th>含义</th><th>时间</th></tr></thead><tbody>${sigRows}</tbody></table>` : ""}
    <div class="rpt-doc-sign">
      <div>研究负责人（签字）：＿＿＿＿＿＿＿＿＿＿</div>
      <div>日期：＿＿＿＿＿＿＿＿＿＿</div>
    </div>
    <div class="rpt-doc-foot">本报告由 BioPharma Hub 生成 · 打印时间：${fmtTime(new Date().toISOString())} · ${esc(r.reportNo)}</div>
  </div>`;
}
