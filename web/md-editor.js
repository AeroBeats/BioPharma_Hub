// md-editor.js — Markdown 录入组件：工具栏 + textarea + 实时预览 + Excel/Word 表格粘贴转换。
// 存储仍是纯 Markdown 文本（渲染经 ui.js 的 esc() 转义），不引入 HTML 存储与 XSS 面。
import { esc, renderMarkdown, promptInput, toast, confirmDialog } from "./ui.js";
import { api } from "./auth.js";

const ENT = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'", "&nbsp;": " " };
function dec(s) {
  return s.replace(/&(amp|lt|gt|quot|#39|nbsp);/g, (m) => ENT[m]);
}
function cellText(html) {
  return dec(html.replace(/<[^>]+>/g, "")).replace(/\s+/g, " ").trim().replace(/\|/g, "\\|");
}

function rowsToMd(grid) {
  const head = grid[0];
  return ["| " + head.join(" | ") + " |",
    "| " + head.map(() => "---").join(" | ") + " |",
    ...grid.slice(1).map((r) => "| " + r.join(" | ") + " |")].join("\n");
}

// 剪贴板 HTML 中的 <table> → Markdown 表格；无表格返回 null。
export function htmlTablesToMd(html) {
  const tables = [...String(html).matchAll(/<table[\s\S]*?<\/table>/gi)];
  if (!tables.length) return null;
  const out = [];
  for (const t of tables) {
    const grid = [...t[0].matchAll(/<tr[\s\S]*?<\/tr>/gi)]
      .map((r) => [...r[0].matchAll(/<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/gi)].map((c) => cellText(c[1])))
      .filter((r) => r.length >= 2);
    if (grid.length) out.push(rowsToMd(grid));
  }
  return out.length ? out.join("\n\n") : null;
}

// 制表符分隔的纯文本（Excel 复制的默认格式）→ Markdown 表格；不规则返回 null。
export function tsvToMdTable(text) {
  const lines = String(text).replace(/\r/g, "").split("\n").filter((l) => l.trim() !== "");
  if (lines.length < 2) return null;
  const grid = lines.map((l) => l.split("\t").map((c) => c.trim().replace(/\|/g, "\\|")));
  const n = grid[0].length;
  if (n < 2 || grid.some((r) => r.length !== n)) return null;
  return rowsToMd(grid);
}

export function mdEditor({ value = "", rows = 5, placeholder = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "md-ed";
  wrap.innerHTML = `
    <div class="md-ed-bar">
      <button type="button" data-md="table">表格</button>
      <button type="button" data-md="h">标题</button>
      <button type="button" data-md="ul">列表</button>
      <button type="button" data-md="b">加粗</button>
      <button type="button" data-md="code">代码</button>
      <button type="button" data-md="prev">预览：开</button>
    </div>
    <textarea class="input md-ed-ta" rows="${rows}" placeholder="${esc(placeholder)}"></textarea>
    <div class="md-body md-ed-preview"></div>`;
  const ta = wrap.querySelector("textarea");
  const prev = wrap.querySelector(".md-ed-preview");
  ta.value = value;

  const sync = () => {
    prev.innerHTML = ta.value.trim()
      ? renderMarkdown(ta.value)
      : `<span class="hint">预览区：支持 Markdown 表格（| 列 |）、标题（### ）、列表（- ）、**加粗**</span>`;
  };
  sync();
  ta.addEventListener("input", sync);

  const touch = () => ta.dispatchEvent(new Event("input"));
  const insert = (text) => { ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end"); touch(); };
  const wrapSel = (mark) => {
    const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd) || "文字";
    ta.setRangeText(mark + sel + mark, ta.selectionStart, ta.selectionEnd, "end");
    touch();
  };
  const prefixLines = (p) => {
    const s = ta.selectionStart, e = ta.selectionEnd;
    const start = ta.value.lastIndexOf("\n", s - 1) + 1;
    const seg = ta.value.slice(start, e) || "内容";
    ta.setRangeText(seg.split("\n").map((l) => p + l).join("\n"), start, e, "end");
    touch();
  };

  wrap.querySelector(".md-ed-bar").addEventListener("click", async (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    const kind = b.dataset.md;
    if (kind === "table") {
      const spec = await promptInput({
        title: "插入表格", message: "例如 4x3 表示 4 行 3 列（不含表头分隔行）。",
        label: "行数 x 列数", placeholder: "4x3", confirmLabel: "插入",
      });
      if (!spec) return;
      const m = String(spec).toLowerCase().match(/(\d+)\s*[x×,]\s*(\d+)/);
      const rn = Math.min(Math.max(parseInt(m ? m[1] : "4", 10) || 4, 1), 50);
      const cn = Math.min(Math.max(parseInt(m ? m[2] : "3", 10) || 3, 1), 12);
      const head = Array.from({ length: cn }, (_, i) => `列${i + 1}`);
      const lines = ["| " + head.join(" | ") + " |", "| " + head.map(() => "---").join(" | ") + " |",
        ...Array.from({ length: rn }, () => "| " + head.map(() => " ").join(" | ") + " |")];
      insert((ta.selectionStart > 0 ? "\n" : "") + lines.join("\n") + "\n");
    } else if (kind === "h") prefixLines("### ");
    else if (kind === "ul") prefixLines("- ");
    else if (kind === "b") wrapSel("**");
    else if (kind === "code") wrapSel("`");
    else if (kind === "prev") {
      const hidden = prev.toggleAttribute("hidden");
      b.textContent = hidden ? "预览：关" : "预览：开";
    }
  });

  ta.addEventListener("paste", (ev) => {
    const cd = ev.clipboardData;
    if (!cd) return;
    let md = htmlTablesToMd(cd.getData("text/html"));
    if (!md) {
      const text = cd.getData("text/plain");
      if (text && text.includes("\t")) md = tsvToMdTable(text);
    }
    if (!md) return;
    ev.preventDefault();
    insert((ta.selectionStart > 0 ? "\n" : "") + md + "\n");
    toast("粘贴内容已转换为 Markdown 表格", "ok");
  });

  return {
    node: wrap,
    get: () => ta.value,
    set: (v) => { ta.value = v; sync(); },
    focus: () => ta.focus(),
  };
}

// 分节 AI 草稿：结合标题 + 其他已填章节为上下文；后端登录把关、消耗 DeepSeek 额度。
export async function aiSection(eds, f, sections, getTitle) {
  const label = (sections.find(([k]) => k === f) || [])[1] || f;
  const instruction = await promptInput({
    title: `AI 辅助 · ${label}`,
    message: "将结合标题与已填写的其他章节生成或润色本节；已有内容会作为上下文一并提供。",
    label: "附加要求（可选）",
    placeholder: "如：包含分组与剂量设计、给出取材时间表",
    confirmLabel: "生成",
  });
  if (instruction === null) return;
  const others = sections.filter(([k]) => k !== f)
    .map(([k, l]) => { const v = eds[k].get().trim(); return v ? `【${l}】\n${v}` : ""; })
    .filter(Boolean).join("\n\n");
  const cur = eds[f].get().trim();
  const context = (cur ? `【本节现有内容】\n${cur}\n\n` : "") + others;
  const data = await api("/api/ai/section-draft", {
    method: "POST",
    body: { section: label, title: getTitle() || "", context, instruction: instruction.trim() },
  });
  if (!data.ok) { toast(data.message || data.error || "请求失败", "error"); return; }
  if (data.ai === false) { toast(data.note || "AI 暂不可用", "error", 3200); return; }
  const text = String(data.text || "").trim();
  if (!text) { toast("AI 未返回内容", "error"); return; }
  if (cur) {
    const ok = await confirmDialog({
      title: "插入 AI 草稿",
      message: "本节已有内容：确认将用 AI 版本覆盖；取消则不插入。",
      confirmLabel: "覆盖",
    });
    if (!ok) return;
  }
  eds[f].set(text);
  toast("AI 草稿已插入，请人工核对后保存", "ok", 3200);
}
