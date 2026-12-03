# BioPharma Hub

生物医药行业资讯聚合与实验室辅助平台。实时聚合全球生物制药领域新闻（研发、审批、市场、技术），提供 Protocol 模板生成与 AI 智能优化、序列对比、胶图处理与试剂库存管理。

**在线演示**: https://web.aerobeats.xyz

## 功能特性

- **新闻聚合**: 后端每小时抓取 Nature Biotechnology、Nature Medicine、STAT News 等 7 个权威源（`GET /api/news`），英文标题经 DeepSeek 自动翻译为中文；接口不可用时回退静态种子
- **实验室**: 四个子模块，除 AI 优化外全部在浏览器本地运行
  - **Protocol 设计**: 内置 PCR、质粒构建、细胞培养、ELISA 等实验模板，填写参数即可生成结构化文档，支持打印导出；试剂表自动与库存台账模糊匹配，显示过期/临期/低库存状态，一键跳转登记或查看
  - **序列对比**: 双序列全局比对（Needleman-Wunsch），DNA 计分 +2/-1/-2，蛋白 BLOSUM62；支持 FASTA，输出一致性/相似性统计与着色比对
  - **胶图处理**: 电泳胶图亮度/对比度/反相/灰度增强，Marker 标定（含 DL2000 预设），log 线性回归估算条带大小，标注导出 PNG
  - **库存管理**: 试剂/耗材台账（localStorage 持久化，含厂家/生产批次字段），过期/临期/低库存提醒，CSV 导入导出备份；支持批量粘贴导入（逗号/Tab 自动识别，可从 Excel 直接复制，附 CSV 模板下载，兼容旧版 9 列格式）与多选批量管理（改类别/改位置/导出所选/删除所选）
- **AI 智能优化**: 基于 DeepSeek 模型，针对 Protocol 草稿给出专业改进建议，并自动结合库存台账指出过期/低库存/未登记试剂风险（需部署 Cloudflare Worker）
- **小工具**: PDF/Markdown 互转、图片 OCR 文字识别（Tesseract.js 本地内置，支持中英文混合/仅英文/仅中文，图片不上传服务器，结果可复制或下载 .txt）
- **英语学习**: 生物医药术语卡片与阅读练习

## 架构概览

```
BioPharma_Hub/
├── web/                    # 静态前端 (HTML/CSS/JS)
│   ├── index.html          # 单页应用入口
│   ├── app.js              # 路由 + 视图逻辑
│   ├── templates.js        # Protocol 模板定义
│   ├── lab-seq.js          # 实验室 · 序列对比
│   ├── lab-gel.js          # 实验室 · 胶图处理
│   ├── lab-inventory.js    # 实验室 · 库存管理
│   ├── vendor/tesseract/   # OCR 引擎本地内置 (~9MB，离线可用)
│   │   ├── tesseract.min.js          # Tesseract.js v7 引擎
│   │   ├── worker.min.js             # 识别 worker
│   │   ├── tesseract-core-simd-lstm.wasm.js  # WASM 核心 (内嵌)
│   │   ├── chi_sim.traineddata.gz    # 简体中文语言包
│   │   └── eng.traineddata.gz        # 英文语言包
│   └── data/               # 静态数据 (由脚本生成)
│       ├── news.json       # 新闻聚合结果
│       └── translations.json # 翻译缓存
├── scripts/
│   └── fetch_news.py       # 手动重新生成静态种子 news.json（实时新闻已由后端提供）
├── server/
│   └── news_service.py     # 后端新闻聚合：RSS 抓取 + DeepSeek 翻译 + 缓存（GET /api/news）
└── worker/
    └── worker.js           # Cloudflare Worker (AI 后端)
```

**前端**: 纯静态 HTML/CSS/JS，无框架依赖，通过 `import.meta.url` 相对路径加载数据
**OCR**: Tesseract.js 引擎与中英文语言包全部内置于 `web/vendor/tesseract/`（约 9MB），随站点同源分发，不依赖境外 CDN，首次识别后语言包缓存于浏览器 IndexedDB，可离线使用
**新闻管道**: 后端 Python stdlib (`urllib` + `xml.etree`) 抓 RSS → DeepSeek 翻译 → 缓存 JSON，经 `GET /api/news` 提供
**AI 后端**: Cloudflare Workers，调用 DeepSeek Chat Completions API，密钥存于 Workers Secret

## 本地开发

### 前置条件

- Python 3.11+
- Git

### 启动开发服务器

```bash
python dev/server.py 8080
```

访问 http://127.0.0.1:8080

- 新闻 RSS 代理: `/functions/v1/app/news` (实时抓取，带缓存)
- AI 接口: `/functions/v1/app/protocol/enhance` (返回 ai_not_configured，需部署后端)

### 手动生成新闻数据

```bash
python scripts/fetch_news.py
```

输出到 `web/data/news.json` 和 `web/data/translations.json`

可选参数:
- `--out <path>`: 指定输出路径
- `--no-translate`: 跳过翻译（快速测试）

环境变量:
- `MYMEMORY_EMAIL`: 提升 MyMemory API 每日配额（可选）

## 前端部署（Cloudflare Pages）

前端是纯静态站点（`web/`），托管在 **Cloudflare Pages**，自定义域名 **`https://web.aerobeats.xyz`**。
Cloudflare Pages 直连 GitHub 仓库，**每次 push 到 `main` 自动构建部署**，无需 GitHub Actions 部署工作流。

> 早期托管在 GitHub Pages，因其 Actions 部署偶发失败，已迁移到 Cloudflare Pages（同为境外托管，不涉及境内备案）。

### 首次设置

1. **创建 Pages 项目**: Cloudflare 控制台 → Workers & Pages → Create → **Pages** → Connect to Git → 选 `AeroBeats/BioPharma_Hub`
2. **构建设置**: Framework preset = `None`；Build command = 留空；Build output directory = `web`；Root = `/`
3. **绑定自定义域名**: 项目 → Custom domains → 添加 `web.aerobeats.xyz`（橙云代理，Cloudflare 自动签发证书）
   - `*.pages.dev` 默认域名在中国大陆被 DNS 污染，**必须绑自定义域名**才能从境内访问
4. **CORS 白名单**: 前端域名 `https://web.aerobeats.xyz` 必须加入两个后端的 `ALLOWED_ORIGINS`：
   - Cloudflare Worker `biopharma-ai`（AI 后端）的 `ALLOWED_ORIGINS` 变量
   - 阿里云后端 `server/.env` 的 `ALLOWED_ORIGINS`（改后 `sudo systemctl restart biopharma`）
   - 漏配会导致页面能打开、但登录 / AI 调用报 CORS 错

### 新闻数据自动化

- 新闻由**后端**（阿里云 Flask）生成与提供：`server/news_service.py` 抓取 RSS + DeepSeek 翻译，
  缓存到 `server/data/news_cache.json`，经公开接口 `GET /api/news` 返回。
- 刷新为**懒加载 + TTL**（默认 1 小时，可用 `NEWS_TTL_SECONDS` 调整）：缓存过期后的首个请求触发重新抓取；
  抓取失败时返回上一份缓存（旧但可用），页面不会空白。多 worker 时用文件锁保证仅一个进程抓取。
- 前端优先读 `https://hubapi.aerobeats.xyz/api/news`，读不到时回退随站点打包的静态种子 `web/data/news.json`。
- 翻译需在 `server/.env` 配置 `DEEPSEEK_API_KEY`（与 Cloudflare Worker 同一个 key）；不配置则标题保持英文、接口仍可用。
- 原 GitHub Actions 定时任务（update-news.yml）已退役，不再依赖 GitHub cron（其高峰延迟问题随之消失）。

### 常见问题

**Q: 网页内容没更新，但 repo 里 data 已更新**
- 去 Cloudflare Pages 项目看 Deployments，确认最新 commit 是否构建成功；失败可点 Retry deployment

**Q: AI 优化提示 "Unexpected token '<'"**
- 这是静态托管下访问不存在的 `/functions/v1/app/protocol/enhance` 返回 HTML 404
- 需要部署 Cloudflare Worker 后端（见下文）

## Cloudflare Workers AI 后端部署

AI 智能优化功能依赖后端服务，部署到 Cloudflare Workers（免费额度足够个人使用）。

### 部署步骤

> **已部署过的用户**: 库存偶联功能更新了 Worker 代码，需在 Cloudflare dashboard 重新粘贴 [worker/worker.js](worker/worker.js) 最新内容并 Deploy，AI 建议才会包含库存上下文（密钥与域名配置无需改动）。

1. **创建 Worker**
   - 打开 https://dash.cloudflare.com → Workers & Pages → Create → Create Worker
   - 名字填 `biopharma-ai` → Deploy
   - 点击 Edit code，清空默认内容，粘贴 [worker/worker.js](worker/worker.js) 的完整代码 → Deploy

2. **配置密钥**
   - 进入 Worker → Settings → Variables and Secrets
   - 添加 **Secret**: `DEEPSEEK_API_KEY` = 你的 DeepSeek API Key
   - 添加 Variable (Text): `ALLOWED_ORIGINS` = `https://web.aerobeats.xyz` (多个域名用逗号分隔)

3. **绑定自定义域名（必须）**
   - `*.workers.dev` 默认域名在中国大陆被 DNS 污染 + SNI 封锁，无法访问，必须绑定自定义域名
   - 准备一个自己的域名（如阿里云/腾讯云购买），在 Cloudflare 添加该域名（Add domain → Free 计划）
   - 到域名注册商处把 NS（DNS 服务器）改为 Cloudflare 分配的两个 `*.ns.cloudflare.com`，等待状态变为 Active
   - Worker → Settings → Domains & Routes → **Add Custom Domain** → 填 `api.你的域名`（如 `api.aerobeats.xyz`）
   - Cloudflare 自动创建 DNS 记录并签发证书
   - 验证: 浏览器打开 `https://api.你的域名/health`
     应返回 `{"ok":true,"service":"biopharma-hub-ai"}`

4. **前端配置**
   - 修改 [web/app.js](web/app.js) 顶部的 `AI_ENDPOINT`:
     ```js
     const AI_ENDPOINT = "https://api.你的域名";
     ```
   - 提交并推送:
     ```bash
     git add web/app.js
     git commit -m "feat: configure AI backend endpoint"
     git push
     ```

### 安全说明

- **DEEPSEEK_API_KEY 必须存为 Secret**，不会出现在代码或前端
- Worker 只允许白名单域名发起请求（CORS 校验）
- 如需轮换 API Key，直接在 Cloudflare 控制台修改 Secret，无需重新部署代码
- DeepSeek API 按 token 计费，建议设置月度预算上限（DeepSeek 控制台 → Billing）

## 路线图：用户/组织管理 + GLP 合规

平台正从「纯静态单浏览器工具」演进为「多用户、按组织共享、数据完整性对齐 GLP」的实验室协作系统。

### 用户与组织管理（实现中）

- **三级角色**：超级管理员（全局）、组织管理员（本组织）、普通用户（成员）
- **组织注册**：超级管理员生成邀请码 → 用户凭「邀请码 + 组织名」创建组织，自动成为该组织管理员，系统生成组织码
- **个人加入**：组织管理员分发组织码 → 成员凭组织码加入组织
- **数据归属**：库存等实验数据按组织共享（同一组织成员共用一套台账），现有浏览器本地库存提供一次性迁移导入
- **技术栈**：Python Flask + PostgreSQL（自有服务器）+ JWT 登录 + bcrypt 密码哈希；前端仍为静态 SPA。后端部署在**境内阿里云（Debian）**，子域名 `hubapi.aerobeats.xyz` 经 Cloudflare **灰云（仅解析）**直连服务器，HTTPS 用 **Let's Encrypt**（备案通过后由 certbot 签发）
- **后端代码与部署**：见 [`server/`](server/)，完整部署步骤（venv / PostgreSQL / `.env` / 超管初始化 / gunicorn+systemd / nginx / Cloudflare / 防火墙 / 备案分支 / API 概览）见 [`server/README.md`](server/README.md)

### GLP 合规路线

GLP（良好实验室规范，NMPA / FDA 21 CFR Part 58 / OECD GLP）是设施级质量体系，软件本身不能赋予认证，但可做到**数据完整性对齐（ALCOA+）与电子记录合规（21 CFR Part 11 思路）**。

**阶段一 · 数据完整性骨架**（随后端首版一起落地）：

- 审计追踪 `audit_log`：追加式、不可改删，记录 谁/何时/改了什么/旧值→新值/原因
- 软删除 + 全记录版本化：不物理删除，每次变更保留版本
- 服务端时间戳：以服务器时间记录，杜绝客户端改时间（Contemporaneous）
- 角色扩展：新增 QA/QAU（独立质量审核，只读+审计，不可改数据）与研究负责人(SD)，实现职责分离
- 电子签名脚手架：关键操作/审批需重新认证 + 签名含义 + 时间戳，绑定到记录

**阶段二 · GLP 业务模块**（后续按需补充）：

- SOP/Protocol 版本控制与审批流（起草→审核→批准、生效日期、修订历史、现行/废止）
- 培训与资质记录（按 SOP 培训签收，未培训不可执行）
- 仪器/设备台账 + 校准维护计划（状态、到期提醒、IQ/OQ/PQ）
- 试剂/溶液合规升级（接收记录、配制记录、开瓶启用日期、储存条件、批号→实验追溯链）
- 环境监控（温湿度记录）
- 试验(Study)实体 + 全链路追溯（study → SOP版本 → 试剂批号 → 仪器 → 操作人 → 原始数据）
- QA 审核工作流（偏差/不符合项/CAPA、审计计划与发现）
- 记录保留与归档（保留期限、受控访问）

### 备案说明

- 前端站点（Cloudflare Pages，`web.aerobeats.xyz`）与 Cloudflare Worker（`api.aerobeats.xyz`）均在境外，**无需 ICP 备案**
- 用户/组织后端部署在**境内阿里云**，公网域名 `hubapi.aerobeats.xyz`。`aerobeats.xyz` 的非经营性 ICP 备案**已完成**（备案号 `苏ICP备2026096272号-1`）；依规定还须在网站开通 30 日内到「全国互联网安全管理服务平台」(`beian.mps.gov.cn`) 做**公安联网备案**。两个备案号均须展示在网站底部（ICP 号已加入前端页脚并链接 `beian.miit.gov.cn`，公安号取得后补上）。具体步骤见 [`server/README.md`](server/README.md) 第 4 节

## 许可证

MIT

## 作者

AeroBeats (中国药科大学生物技术专业)
