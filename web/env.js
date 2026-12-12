// 环境监控：GLP 温湿度监控。区域定义接受限（温度°C / 湿度%）与最大监测间隔；
// 读数为 append-only、服务器时间戳事件；作废（原因+电子签名）是唯一更正途径。
// 超限读数标红（偏差提醒），超过间隔未记录标「监测超期」。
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

const state = {
  loading: false, loadError: null, message: null,
  items: [], canManage: false, canRecord: false, canAudit: false,
  view: "list",            // list | areaForm
  editingArea: null,
  history: {},             // areaId -> readings
  audit: {},               // areaId -> entries
  busy: false,
};

function orgPrefix() {
  const org = currentOrg();
  return org ? `/api/orgs/${org.id}/env` : null;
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
  } else {
    state.loadError = data.error === "network" ? data.message : (data.error || "加载失败");
  }
}

async function loadHistory(areaId) {
  const data = await api(`${orgPrefix()}/areas/${areaId}/readings`);
  if (data.ok) state.history[areaId] = data.items || [];
  else state.message = { type: "error", text: "历史记录加载失败" };
}

async function loadAudit(areaId) {
  const data = await api(`${orgPrefix()}/areas/${areaId}/audit`);
  if (data.ok) state.audit[areaId] = data.entries || [];
  else state.message = { type: "error", text: "审计记录加载失败" };
}

// ── 渲染 ────────────────────────────────────────────────
export async function renderEnv(root) {
  if (!isLoggedIn() || !currentOrg()) {
    root.innerHTML = `<div class="state"><div class="state-title">环境监控</div>
      <div class="state-desc">登录并选择一个组织后，即可查看和管理温湿度监控区域与记录。</div></div>`;
    return;
  }
  await loadList();
  draw(root);
}

function draw(root) {
  flushMessage();
  if (state.view === "areaForm") drawAreaForm(root);
  else drawList(root);
}

function flushMessage() {
  if (!state.message) return;
  const m = state.message;
  state.message = null;
  toast(m.text, m.type === "error" ? "error" : "ok", m.type === "error" ? 4200 : 2600);
}

function limitsText(a) {
  const t = (a.tempMin != null || a.tempMax != null) ? `温度 ${a.tempMin ?? "—"}~${a.tempMax ?? "—"}°C` : "";
  const h = (a.rhMin != null || a.rhMax != null) ? `湿度 ${a.rhMin ?? "—"}~${a.rhMax ?? "—"}%` : "";
  return [t, h].filter(Boolean).join(" · ") || "未设接受限";
}

function drawList(root) {
  const org = currentOrg();
  const problems = state.items.filter((a) => (a.outOfRange || []).length || a.readingOverdue).length;
  const cards = state.items.map((a) => {
    const last = a.lastReading;
    const flags = (a.outOfRange || []).map((f) => `<span class="rpt-st rpt-st-overdue">${esc(f)}</span>`).join(" ");
    return `
    <div class="card env-card">
      <div class="inv-head">
        <div>
          <div class="card-title">${esc(a.name)}</div>
          <div class="panel-desc">${esc(limitsText(a))} · 监测间隔 ≤ ${a.intervalHours}h</div>
        </div>
        <div class="inv-head-actions">
          ${state.canRecord ? `<button class="btn btn-sm btn-primary env-record" data-id="${a.id}">记录读数</button>` : ""}
          <button class="btn btn-sm btn-ghost env-hist" data-id="${a.id}">${state.history[a.id] ? "收起历史" : "历史"}</button>
          ${state.canAudit ? `<button class="btn btn-sm btn-ghost env-audit" data-id="${a.id}">${state.audit[a.id] ? "收起审计" : "审计"}</button>` : ""}
          ${state.canManage ? `<button class="btn btn-sm btn-ghost env-edit" data-id="${a.id}">编辑</button>` : ""}
        </div>
      </div>
      ${last ? `
        <div class="env-last">
          <span class="env-val">${last.temp != null ? `${last.temp}°C` : ""} ${last.rh != null ? `${last.rh}%` : ""}</span>
          <span class="hint">${fmtTime(last.recordedAt)} · ${esc(a.lastByName || "—")}${last.note ? ` · ${esc(last.note)}` : ""}</span>
          ${flags ? `<div style="margin-top:4px">${flags}</div>` : ""}
        </div>` : `<div class="hint">尚无有效读数。</div>`}
      ${a.readingOverdue ? `<div class="rpt-msg rpt-msg-err">监测超期：超过 ${a.intervalHours} 小时没有有效读数，请立即补测并排查。</div>` : ""}
      ${state.history[a.id] ? `
        <div class="inv-table-wrap" style="margin-top:8px"><table class="rpt-table">
          <thead><tr><th>时间</th><th>温度</th><th>湿度</th><th>记录人</th><th>备注/偏差</th><th></th></tr></thead>
          <tbody>${state.history[a.id].map((r) => `
            <tr class="${r.voided ? "eq-cal-voided" : ""}">
              <td>${fmtTime(r.recordedAt)}</td>
              <td>${r.temp != null ? r.temp + "°C" : "—"}</td>
              <td>${r.rh != null ? r.rh + "%" : "—"}</td>
              <td>${esc(r.createdByName || "—")}</td>
              <td>${(r.outOfRange || []).length ? (r.outOfRange || []).map(esc).join("；") : esc(r.note || "")}${r.voided ? ` <span class="rpt-st rpt-st-voided">已作废：${esc(r.voidReason)}</span>` : ""}</td>
              <td>${state.canManage && !r.voided ? `<button class="btn btn-sm btn-ghost env-void" data-id="${r.id}">作废</button>` : ""}</td>
            </tr>`).join("")}</tbody>
        </table></div>` : ""}
      ${state.audit[a.id] ? `
        <div class="rpt-audit" style="margin-top:8px">
          <div class="form-section-title">审计时间线（append-only）</div>
          ${state.audit[a.id].map((e) => `<div class="rpt-audit-item"><div><b>${esc(e.action)}</b> · ${esc(e.actorName)} · ${fmtTime(e.createdAt)}${e.reason ? ` · ${esc(e.reason)}` : ""}</div></div>`).join("") || `<div class="hint">暂无记录</div>`}
        </div>` : ""}
    </div>`;
  }).join("");
  root.innerHTML = `
    <div class="rpt-ui">
      <div class="inv-head" style="margin-bottom:10px">
        <div>
          <div class="card-title">环境监控 · ${esc(org.name)}</div>
          <div class="panel-desc">GLP 环境监测：区域接受限 + 定期读数。${problems ? `<b>${problems} 个区域存在超限或超期，请及时处理并记录偏差。</b>` : "当前全部区域正常。"}</div>
        </div>
        <div class="inv-head-actions">
          ${state.canManage ? `<button class="btn btn-primary btn-sm" id="env-new">新增区域</button>` : `<span class="hint">仅 SD / 组织管理员可管理区域</span>`}
        </div>
      </div>
      ${state.loading ? `<div class="hint">加载中…</div>`
        : state.loadError ? `<div class="rpt-msg rpt-msg-err">${esc(state.loadError)}</div>`
        : state.items.length === 0 ? `<div class="hint">尚无监控区域${state.canManage ? "，点击右上角新增。" : "。"}</div>`
        : cards}
    </div>`;

  $("#env-new", root)?.addEventListener("click", () => {
    state.editingArea = { name: "", tempMin: "", tempMax: "", rhMin: "", rhMax: "", intervalHours: 24, note: "" };
    state.view = "areaForm"; draw(root);
  });
  $$(".env-record", root).forEach((b) => b.addEventListener("click", () => recordDialog(Number(b.dataset.id), root)));
  $$(".env-hist", root).forEach((b) => b.addEventListener("click", async () => {
    const id = Number(b.dataset.id);
    if (state.history[id]) delete state.history[id];
    else await loadHistory(id);
    draw(root);
  }));
  $$(".env-audit", root).forEach((b) => b.addEventListener("click", async () => {
    const id = Number(b.dataset.id);
    if (state.audit[id]) delete state.audit[id];
    else await loadAudit(id);
    draw(root);
  }));
  $$(".env-edit", root).forEach((b) => b.addEventListener("click", () => {
    const a = state.items.find((x) => x.id === Number(b.dataset.id));
    if (!a) return;
    state.editingArea = { ...a };
    state.view = "areaForm"; draw(root);
  }));
  $$(".env-void", root).forEach((b) => b.addEventListener("click", async () => {
    const reason = await promptInput({
      title: "作废环境读数",
      message: "作废后该读数不再计入监控与超期判断，原因将记入审计。",
      label: "作废原因（必填）",
      confirmLabel: "下一步",
    });
    if (reason === null) return;
    if (!reason.trim()) { toast("作废必须填写原因", "error"); return; }
    const password = await promptPassword({
      title: "作废环境读数",
      message: "作废需电子签名，请输入你的密码。",
      confirmLabel: "确认作废",
    });
    if (password === null) return;
    const data = await api(`${orgPrefix()}/readings/${b.dataset.id}/void`, { method: "POST", body: { reason, password } });
    if (data.ok) { state.message = { type: "ok", text: "已作废" }; await loadList(); const aid = data.reading?.areaId; if (aid && state.history[aid]) await loadHistory(aid); }
    else state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "作废失败") };
    draw(root);
  }));
}

async function recordDialog(areaId, root) {
  const temp = await promptInput({
    title: "记录环境读数",
    message: "读数将带服务器时间戳记入 append-only 审计。超出接受限会即时标红提醒。",
    label: "温度 °C（可留空）",
    placeholder: "如 22.5",
    confirmLabel: "下一步",
  });
  if (temp === null) return;
  const rh = await promptInput({
    title: "记录环境读数",
    label: "相对湿度 %（可留空）",
    placeholder: "如 55",
    confirmLabel: "下一步",
  });
  if (rh === null) return;
  if (!String(temp).trim() && !String(rh).trim()) { toast("温度与湿度至少填一项", "error"); return; }
  const note = await promptInput({
    title: "记录环境读数",
    label: "备注（可留空）",
    confirmLabel: "提交",
  });
  if (note === null) return;
  const data = await api(`${orgPrefix()}/areas/${areaId}/readings`, {
    method: "POST",
    body: { temp: String(temp).trim() || null, rh: String(rh).trim() || null, note },
  });
  if (data.ok) {
    const flags = data.outOfRange || [];
    state.message = flags.length
      ? { type: "error", text: `读数已记录，但超出接受限：${flags.join("；")}。请按偏差流程处理。` }
      : { type: "ok", text: "读数已记录" };
    await loadList();
    if (state.history[areaId]) await loadHistory(areaId);
  } else {
    state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "记录失败") };
  }
  draw(root);
}

function drawAreaForm(root) {
  const a = state.editingArea;
  const isNew = !a.id;
  root.innerHTML = `
    <div class="card rpt-panel">
      <div class="card-title">${isNew ? "新增监控区域" : `编辑区域 · ${esc(a.name)}`}</div>
      <div class="panel-desc">接受限留空表示不监控该项；监测间隔用于「超期未记录」提醒。</div>
      <label class="field"><span class="form-section-title">区域名称 *</span>
        <input class="input" id="env-name" maxlength="120" value="${esc(a.name || "")}" placeholder="如 动物房 / 样品库 / 天平间"></label>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">温度下限 °C</span>
          <input class="input" id="env-tmin" type="number" step="any" value="${a.tempMin ?? ""}"></label>
        <label class="field"><span class="form-section-title">温度上限 °C</span>
          <input class="input" id="env-tmax" type="number" step="any" value="${a.tempMax ?? ""}"></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">湿度下限 %</span>
          <input class="input" id="env-hmin" type="number" step="any" value="${a.rhMin ?? ""}"></label>
        <label class="field"><span class="form-section-title">湿度上限 %</span>
          <input class="input" id="env-hmax" type="number" step="any" value="${a.rhMax ?? ""}"></label>
      </div>
      <div class="tr-grid2">
        <label class="field"><span class="form-section-title">最大监测间隔（小时）</span>
          <input class="input" id="env-interval" type="number" min="1" max="720" value="${a.intervalHours ?? 24}"></label>
        <label class="field"><span class="form-section-title">备注</span>
          <input class="input" id="env-note" value="${esc(a.note || "")}"></label>
      </div>
      <div class="inv-form-actions">
        <button class="btn btn-sm btn-ghost" id="env-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="env-save" ${state.busy ? "disabled" : ""}>保存</button>
      </div>
    </div>`;
  $("#env-cancel", root).addEventListener("click", () => { state.view = "list"; draw(root); });
  $("#env-save", root).addEventListener("click", async () => {
    const num = (id) => { const v = $(id, root).value; return v === "" ? null : Number(v); };
    const body = {
      name: $("#env-name", root).value,
      tempMin: num("#env-tmin"), tempMax: num("#env-tmax"),
      rhMin: num("#env-hmin"), rhMax: num("#env-hmax"),
      intervalHours: Number($("#env-interval", root).value || 24),
      note: $("#env-note", root).value,
    };
    if (!body.name.trim()) { state.message = { type: "error", text: "区域名称不能为空" }; draw(root); return; }
    state.busy = true;
    const base = orgPrefix();
    const data = isNew
      ? await api(`${base}/areas`, { method: "POST", body })
      : await api(`${base}/areas/${a.id}`, { method: "PATCH", body });
    state.busy = false;
    if (data.ok) { state.message = { type: "ok", text: "已保存" }; state.view = "list"; await loadList(); }
    else { state.message = { type: "error", text: data.error === "network" ? data.message : (data.error || "保存失败") }; }
    draw(root);
  });
}
