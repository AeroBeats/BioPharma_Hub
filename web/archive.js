// 记录保留与归档：按记录类型声明保留年限；已完成研究可归档（原因+电子签名）。
// 归档后研究对全员仍可读（受控访问），但编辑与追溯链登记被锁定；解除归档同样需要签名并记入审计。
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

const RECORD_LABEL = {
  study: "研究记录", report: "实验报告", protocol: "实验方案", equipment: "设备台账",
  training: "培训记录", env: "环境监控", qa: "QA 记录",
};
const STUDY_STATUS_LABEL = { planned: "计划中", ongoing: "进行中", completed: "已完成" };

const state = {
  loading: false, loadError: null, message: null,
  policies: [], studies: [], recordTypes: [], retentionYears: null, canManage: false,
  view: "list",            // list | policyForm
  editingPolicy: null,
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/retention` : null;
}

async function loadList() {
  const base = orgPrefix();
  if (!base) return;
  state.loading = true; state.loadError = null;
  const data = await api(base);
  state.loading = false;
  if (data.ok) {
    state.policies = data.policies || [];
    state.studies = data.studies || [];
    state.recordTypes = data.recordTypes || Object.keys(RECORD_LABEL);
    state.retentionYears = data.retentionYears ?? null;
    state.canManage = !!data.canManage;
  } else {
    state.loadError = data.error === "network" ? data.message : (data.error || "加载失败");
  }
}

export async function renderArchive(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">记录归档</div>
      <div class="state-desc">登录并选择一个组织后，即可管理记录保留策略与研究归档。</div></div>`;
    return;
  }
  await loadList();
  draw(root);
}

function draw(root) {
  flushMessage();
  if (state.view === "policyForm") drawPolicyForm(root);
  else drawList(root);
}

function flushMessage() {
  if (!state.message) return;
  const m = state.message;
  state.message = null;
  toast(m.text, m.type === "error" ? "error" : "ok", m.type === "error" ? 4200 : 2600);
}

function drawList(root) {
  const org = currentOrg();
  const have = new Set(state.policies.map((p) => p.recordType));
  const policyRows = state.policies.map((p) => `
    <tr>
      <td>${esc(RECORD_LABEL[p.recordType] || p.recordType)}</td>
      <td>${p.retentionYears} 年</td>
      <td>${esc(p.note || "—")}</td>
      <td>${state.canManage ? `<button class="btn btn-sm btn-ghost ar-policy-edit" data-id="${p.id}">编辑</button>` : ""}</td>
    </tr>`).join("");
  const studyRows = state.studies.map((s) => `
    <tr>
      <td class="input-mono">${esc(s.studyNo)}</td>
      <td>${esc(s.title)}</td>
      <td><span class="rpt-st rpt-st-${esc(s.status)}">${STUDY_STATUS_LABEL[s.status] || s.status}</span></td>
      <td>${s.archived
        ? `<span class="rpt-st rpt-st-archived">已归档</span><div class="hint">${fmtTime(s.archivedAt)} · ${esc(s.archiveReason)}</div>`
        : s.archiveDue ? `<span class="hint">已完成，保留 ${state.retentionYears} 年，可归档</span>` : `<span class="hint">—</span>`}</td>
      <td class="rpt-att-ops">
        ${state.canManage && !s.archived && s.status === "completed" ? `<button class="btn btn-sm btn-ghost ar-archive" data-id="${s.id}">归档</button>` : ""}
        ${state.canManage && s.archived ? `<button class="btn btn-sm btn-ghost ar-unarchive" data-id="${s.id}">解除归档</button>` : ""}
      </td>
    </tr>`).join("");
  root.innerHTML = `
    <div class="rpt-ui">
      <div class="card rpt-panel">
        <div class="inv-head">
          <div>
            <div class="card-title">记录归档 · ${esc(org.name)}</div>
            <div class="panel-desc">记录保留策略 + 研究归档。归档需原因与电子签名；归档后全员可读但不可改（受控访问）。</div>
          </div>
          <div class="inv-head-actions">
            ${state.canManage ? `<button class="btn btn-primary btn-sm" id="ar-policy-new">新增保留策略</button>` : `<span class="hint">仅 SD / 组织管理员可管理</span>`}
          </div>
        </div>
        ${state.loading ? `<div class="hint">加载中…</div>` : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>` : `
        <div class="rpt-sec"><h4>保留策略</h4>
          ${state.policies.length === 0 ? `<div class="hint">尚未设置保留策略${state.canManage ? "，点击右上角新增（GLP 通常要求研究记录保留至少 10 年）。" : "。"}</div>`
          : `<div class="inv-table-wrap"><table class="rpt-table">
              <thead><tr><th>记录类型</th><th>保留年限</th><th>备注</th><th></th></tr></thead>
              <tbody>${policyRows}</tbody></table></div>`}
        </div>
        <div class="rpt-sec"><h4>研究归档</h4>
          ${state.studies.length === 0 ? `<div class="hint">尚无研究记录。</div>`
          : `<div class="inv-table-wrap"><table class="rpt-table">
              <thead><tr><th>编号</th><th>标题</th><th>状态</th><th>归档</th><th></th></tr></thead>
              <tbody>${studyRows}</tbody></table></div>`}
        </div>`}
      </div>
    </div>`;

  $("#ar-policy-new", root)?.addEventListener("click", () => {
    const remaining = state.recordTypes.filter((t) => !have.has(t));
    if (!remaining.length) { toast("所有记录类型均已设置策略", "error"); return; }
    state.editingPolicy = { recordType: remaining[0], retentionYears: 10, note: "", remaining };
    state.view = "policyForm"; draw(root);
  });
  $$(".ar-policy-edit", root).forEach((b) => b.addEventListener("click", () => {
    const p = state.policies.find((x) => x.id === Number(b.dataset.id));
    if (!p) return;
    state.editingPolicy = { ...p };
    state.view = "policyForm"; draw(root);
  }));
  const signedAction = async (btn, path, title, meaning) => {
    const reason = await promptInput({
      title, message: `${meaning}需填写原因并电子签名，操作将记入研究审计时间线。`,
      label: "原因（必填）", confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("必须填写原因", "error"); return; }
    const password = await promptPassword({ title, message: `请输入你的密码完成电子签名（${meaning}）。`, confirmLabel: "确认" });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/studies/${btn.dataset.id}/${path}`, { method: "POST", body: { reason, password } });
    if (data.ok) { state.message = { type: "ok", text: meaning + "完成" }; await loadList(); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "操作失败") };
    draw(root);
  };
  $$(".ar-archive", root).forEach((b) => b.addEventListener("click", () => signedAction(b, "archive", "归档研究记录", "归档")));
  $$(".ar-unarchive", root).forEach((b) => b.addEventListener("click", () => signedAction(b, "unarchive", "解除研究归档", "解除归档")));
}

function drawPolicyForm(root) {
  const p = state.editingPolicy;
  const isNew = !p.id;
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新增保留策略" : `编辑保留策略 · ${esc(RECORD_LABEL[p.recordType] || p.recordType)}`}</div>
      <div class="panel-desc">保留年限为该类型记录的最低保存期限；到期前不得销毁，归档记录只读保留。</div>
      ${isNew ? `
      <label class="field"><span class="form-section-title">记录类型</span>
        <select class="select" id="ar-type">${(p.remaining || state.recordTypes).map((t) => `<option value="${t}" ${p.recordType === t ? "selected" : ""}>${RECORD_LABEL[t] || t}</option>`).join("")}</select></label>` : ""}
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">保留年限（年）</span>
          <input class="input" id="ar-years" type="number" min="1" max="100" value="${p.retentionYears ?? 10}"></label>
        <label class="field"><span class="form-section-title">备注</span>
          <input class="input" id="ar-note" maxlength="2000" value="${esc(p.note || "")}" placeholder="如：依据 NMPA GLP 保留至研究结束后 10 年"></label>
      </div>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="ar-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="ar-save" ${state.busy ? "disabled" : ""}>保存</button>
      </div>
    </div>`;
  $("#ar-cancel", root).addEventListener("click", () => { state.view = "list"; draw(root); });
  $("#ar-save", root).addEventListener("click", async () => {
    const body = {
      retentionYears: Number($("#ar-years", root).value || 10),
      note: $("#ar-note", root).value,
    };
    if (isNew) body.recordType = $("#ar-type", root).value;
    state.busy = true;
    const base = orgPrefix();
    const data = isNew ? await api(`${base}/policies`, { method: "POST", body })
      : await api(`${base}/policies/${p.id}`, { method: "PATCH", body });
    state.busy = false;
    if (data.ok) { state.message = { type: "ok", text: "已保存" }; state.view = "list"; await loadList(); }
    else { state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") }; }
    draw(root);
  });
}
