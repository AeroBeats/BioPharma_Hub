# 科研数据资产盘点与数据处理路线图

- 版本：v1.0
- 日期：2026-12-30
- 范围：`BioPharma_Hub`（生物医药资讯 + GLP 实验室平台）、`QuantitativeAnalysis`（基金量化工作台）
- 方法：只读代码/数据审阅 + 脚本化画像（`docs/data-audit/profile_data_assets.py`，仅标准库、不修改任何文件）
- 复现：

```bash
python3 docs/data-audit/profile_data_assets.py \
  --biopharma /workspace/BioPharma_Hub-dbmshy23 \
  --quant /workspace/QuantitativeAnalysis-xebp9niq
```

**标注约定**：`[事实]` = 已通过读取文件/运行脚本核验，附路径与行号；`[推断]` = 基于代码逻辑的风险判断，未在真实生产数据上验证；`[假设]` = 口径假设，需业务确认。

---

## 0. 结论摘要

1. **两个仓库的"数据资产"形态完全不同**。`BioPharma_Hub` 的科研数据主体是**空表结构 + 运行时写入的关系库**（21 张表），仓库里只有新闻 JSON 种子与翻译缓存；`QuantitativeAnalysis` 的科研数据主体是**本地 CSV 台账 + 外部行情接口 + 冻结锚点 fixture**。`[事实]`
2. **代码质量高、数据治理弱**：两仓都有审计/回溯意识（GLP append-only、`_health` 对账、锚点容差回归），但**都缺"入库前校验层"和"数据字典"**——字段靠约定而非约束。`[事实]`（详见 §3、§4）
3. **已量化的具体缺陷**（非推测）：新闻种子 96 条中 16 条缺发布时间与摘要、36 条无译文；翻译缓存存在语义错译；两处新闻源清单不一致（7 vs 6）；试剂台账 8 个日期字段用自由文本存储、数量/单位不校验；定投 `weekday/monthday` 落盘为浮点字符串；申购费率同仓存在"百分数内扣"与"小数外扣"两种口径。`[事实]`
4. **最紧迫的缺口不是"再写分析"，而是三条链路**：采集失败可观测（逐条而非逐源）、写入前校验与归一化、主数据/唯一键（试剂批次、基金代码）。`[推断]` 这是由现有代码"静默兜底"模式推断出的风险点。

---

## 1. 盘点口径与边界

| 项 | 说明 |
|---|---|
| 计入"数据资产" | 仓库内数据文件、数据库模型（表/字段/约束）、外部数据源定义（接口、字段映射、缓存策略）、测试用 fixture、以及读写这些数据的脚本 |
| 不计入 | 前端渲染逻辑、打包配置、部署脚本（除非直接影响数据落库） |
| 仓库内是否有真实业务数据 | `BioPharma_Hub`：无（`.gitignore` 排除 `*.db`/`*.sqlite3`/`server/data/`）；`QuantitativeAnalysis`：无（`.gitignore` 排除 `my_holdings.csv`/`transactions.csv` 等 7 个真实台账）。**故本盘点无法覆盖生产库中的真实行数、真实重复率** `[事实]` |
| 规模类结论 | 一律基于仓库内可见文件（新闻种子、翻译缓存、样例 CSV、锚点 fixture），不代表线上规模 |

---

## 2. 资产 A：BioPharma_Hub

### 2.1 数据文件与来源

| 资产 | 路径 | 规模（实测） | 来源 | 更新方式 |
|---|---|---|---|---|
| 新闻种子 | `web/data/news.json` | 75,226 B / 96 条 / 7 源 | 7 个海外 RSS（Nature Biotech、Nature Medicine、STAT、Endpoints、BioPharma Dive、GEN、ScienceDaily） | 手动 `python scripts/fetch_news.py`，Cloudflare Pages 随站点分发 `[事实]` |
| 翻译缓存 | `web/data/translations.json` | 219,397 B / 1,430 条 | MyMemory / Google 翻译（静态脚本），线上为 DeepSeek | 与新闻种子一并生成 `[事实]` |
| 线上新闻缓存 | `server/data/news_cache.json`（不入库） | 运行时生成 | `server/news_service.py` 抓取 6 源 + DeepSeek 翻译 | 懒加载 + TTL（默认 3600s）+ 文件锁 `[事实]` |
| GLP 业务库 | PostgreSQL / SQLite，21 张表 | 仓库内无数据 | 组织成员在 Web 端录入 + CSV/粘贴导入 + 本地 localStorage 一次性迁移 | 运行时写入，Alembic 管结构 `[事实]` |
| 原始数据附件 | `Config.RAW_DATA_DIR`（默认 `server/data/raw`） | 无上限文件数，单文件 ≤50 MB | 用户上传（研究原始数据） | append-only，UUID 命名，SHA-256 指纹 `[事实]` |

`server/README.md` 与 `README.md` 亦记录了部署与迁移流程，未发现额外的数据文件。

### 2.2 字段与口径（GLP 库，`server/models.py`）

21 张表：`users, organizations, memberships, invite_codes, inventory_items, audit_log, signatures, study_reports, study_protocols, report_attachments, training_records, equipment, calibration_records, prep_records, env_areas, env_readings, studies, study_links, qa_plans, qa_cases, retention_policies`。`[事实]`

已确立的**口径约定**（写在文件头部注释，属于设计契约）：

- 服务器时间戳 `utcnow()`，不接受客户端时间（`models.py:21-22`）；
- 软删除 `deleted_at` + `version` 递增 + 全量前后快照写 `AuditLog`（`models.py:88-102, 265-286`）；
- `AuditLog` / `CalibrationRecord` / `PrepRecord` / `EnvReading` / `StudyLink` 为 append-only，纠错只能"作废 + 原因 + 电子签名"；
- 追溯链冻结快照 `StudyLink.snapshot`（`models.py:842-856`），防止源记录改动后追溯失真。

**口径薄弱处（实测）**：

| 问题 | 证据 | 影响 |
|---|---|---|
| 数量/单位/阈值为字符串 | `inventory_items.qty/unit/low: String(40)`，`models.py:220-224` | 无法做数值聚合、无法跨单位比较 |
| 8 个业务日期为自由文本 | `expiry, received, opened, prep_date, expiry_date, start_date, end_date, planned_date` 均 `String(32)`（脚本已自动列出） | 无法按日期排序/过期计算/区间统计 |
| 只有温湿度是数值型 | `env_readings.temp/rh: float`（`models.py:771-773`），`env_areas` 有接受限与监测间隔 | 唯一可直接做时序分析的表 |

### 2.3 已量化的质量问题

**(a) 新闻种子字段缺失（`news.json`，96 条）**

| 字段 | 缺失/空值条数 | 占比 |
|---|---|---|
| `publishedAt` | 16 | 16.7% |
| `summary` | 16 | 16.7% |
| `titleZh` | 36 | 37.5% |

- 重复标题 / 重复链接 / 重复 id：均为 0；日期区间 2026-11-25 ~ 2026-12-02 `[事实]`。
- `titleZh` 恰好缺 36 条，与 `server/news_service.py:45` 的 `MAX_TRANSLATE = 60` 对应（96 条英文 × 前 60 条翻译），属**设计性截断**而非失败。`[事实]`
- 16 条同时缺日期与摘要：`news_service.py:75-86` 的 `parse_date()` 失败返回 `""`，`parse_feed()` 对空摘要不报错；`failedSources` 只在**整源**失败时记录（`news_service.py:315-320`），**逐条字段级失败无任何标记**。`[事实]`
- 影响：下游若按"有日期"过滤会静默丢失 1/6 样本，且无法区分"源未给"与"解析失败"。`[推断]`

**(b) 翻译质量（`translations.json`，1,430 条）**

空译/原样回显 0 条、无中文字符 0 条，但**语义错译可见** `[事实]`：

| 原文 | 译文 | 问题 |
|---|---|---|
| `AstraZeneca does AI deal with insitro; inVIOs' Phase 1 success in solid tumors` | 阿斯利康使用人工智能处理原生肿瘤；inVIOs在实体肿瘤中取得1期成功 | 公司名 `insitro` 丢失；`solid tumors` 误译为"原生肿瘤"（同句后半又正确译为"实体肿瘤"） |
| `Osivax pivots to combo approach after flu jab fails in Phase 2b` | 在2b期流感刺戳失败后，Osivax转向组合方法 | `flu jab` → "流感刺戳"（机翻直译） |
| `San Francisco's pulse on health AI` | 旧金山的人工智能健康脉搏 | 语序/语义漂移 |

未发现质量字段（置信度、模型版本、翻译时间），无法回溯某条译文由哪个引擎/版本产生。`[事实]`

**(c) 源清单漂移（最重要的一致性缺陷）**

| 位置 | 源数量 | 是否含 GEN |
|---|---|---|
| `scripts/fetch_news.py:40-47`（生成静态种子） | 7 | 含 `gen` |
| `server/news_service.py:31-38`（线上接口） | 6 | **不含 GEN** |
| `README.md:9`（文档） | 7 | 含 |

实测 `news.json` 的 `sources` 为 7 个且含 `gen`，`sourceId` 分布含 `gen: 10`。`[事实]` → 线上接口与静态种子**不同源**，同一前端在"接口可用/回退静态"两种状态下数据构成不同，且 `id` 规则为 `{sourceId}-{序号}`（`news_service.py:100`），**位置相关、不稳定**，无法作为去重/翻译缓存/增量比对的稳定主键。`[事实]`

**(d) 试剂台账导入（`web/lab-inventory.js` + `server/routes/inventory.py`）**

| 问题 | 证据 | 后果 |
|---|---|---|
| 去重键忽略批号 | `lab-inventory.js:750-757`：`name + spec + location` 相同即跳过 | 同一试剂**不同批次**放在同一位置时，后导入批次被静默跳过（仅有 `skipped` 计数，无明细） `[事实]` |
| 日期格式只认一种 | `lab-inventory.js:60-65`：`new Date(expiry + "T00:00:00")`，非 `YYYY-MM-DD` 返回 `null` | `2026/12/01`、`2026年12月` 等写法 → 状态显示"正常"，过期告警失效 `[推断]`（逻辑确定，实际数据格式未知） |
| 数量未做数值校验 | `lab-inventory.js:71-72` 用 `Number(item.qty)` 与阈值比较；服务端 `inventory.py:30-39` 仅 `str()+truncate` | `"5 支"` → `NaN` → 比较恒为 false，低库存告警失效 `[推断]` |
| 服务端无去重 | `inventory.py:99-128` `bulk_create` 上限 5000 行，仅跳过无名称行，不做重复判定 | 两个客户端/重复点击导入会产生重复行，且无法区分"重复"与"合法的多批次" `[事实]` |
| 字段长度截断静默 | `_clean_fields` 按 `_MAXLEN` 直接切片 | 超长备注/位置被截断且不报错 `[事实]` |

**(e) 附件与审计**

- `server/routes/reports.py:379-419`：扩展名白名单、50 MB 上限、SHA-256 指纹、`superseded` 版本链 —— 这是仓库内**最完备的数据完整性实现**。`[事实]`
- 未发现内容级查重（相同 SHA-256 可重复上传为两条记录）与附件类型内容校验（仅看扩展名）。`[事实]`

### 2.4 已有清洗/处理脚本

| 脚本 | 作用 | 是否可复现/幂等 |
|---|---|---|
| `scripts/fetch_news.py` | RSS 抓取 + 翻译 → `news.json`/`translations.json` | 覆盖式生成，带 `--no-translate`，**非幂等**（每次结果随源变化） |
| `server/news_service.py` | 线上抓取 + 翻译 + TTL 缓存 + 失败回退 | 懒加载 + 文件锁，幂等（缓存命中直接返回） |
| `server/migrations/versions/aecc0d6d4b43_baseline_schema.py` | Alembic 基线（612 行） | 配套 `server/tests/test_migrations.py` 校验"迁移结果 == models 声明"，**这是仓库内最强的一条数据一致性保障** `[事实]` |
| `server/db.py:22-50` `_migrate()` | 启动时对旧表补列（容错吞异常） | 幂等，但**失败不可见**（`except: pass`）`[事实]` |
| `web/lab-inventory.js` | CSV/粘贴导入解析、导出、本地迁移 | 客户端解析，无单元测试 `[事实]` |

**缺口**：没有独立的"数据质量检查/清洗"脚本（无缺失率、重复率、格式合规率报告）；校验逻辑分散在前端 JS 与服务端路由中，无法离线批量执行。

### 2.5 数据链路缺口（BioPharma）

```
[RSS/API] → 抓取 → 解析 → 翻译 → 缓存 → 接口 → 前端
                        ↑ 无逐条校验、无字段级失败标记、无稳定主键
[Web 表单/CSV/粘贴] → _clean_fields(截断) → 落库 → 审计
                        ↑ 无数值/日期/单位校验、无服务端去重、无批次唯一键
[上传附件] → 扩展名/大小/SHA256 → 落盘
                        ↑ 无内容查重、无类型嗅探
```

1. 无**数据字典**（字段含义、单位、取值范围、枚举仅存在于前端常量与注释中）。
2. 无**导入报告**（成功/跳过/失败行明细），用户无法知道"少了几行、为什么少"。
3. 无**跨表一致性检查**（如：研究追溯链引用的试剂批号是否仍在有效期内、设备校准是否过期——目前只在 UI 上提示，未做数据层校验）。
4. 新闻链路**两套实现、两套源**，缺单一事实源（single source of truth）。

---

## 3. 资产 B：QuantitativeAnalysis

### 3.1 数据文件与来源

| 资产 | 路径 | 规模 | 来源 | 性质 |
|---|---|---|---|---|
| 持仓 | `my_holdings.csv`（样例 `my_holdings.example.csv`） | 样例 4 行 | 手工录入 / Excel 导入 / 截图 OCR | 快照（份额+成本单价+市值） |
| 交易台账 | `transactions.csv`（样例 4 行） | 样例 4 行 | 手工 / OCR / 一次性补录脚本 | 事件流 |
| 分红实收 | `dividends_received.csv` | 样例 2 行 | 手工 | 事件流（现金） |
| 投顾成分 | `portfolio_components.csv` | 样例 4 行 | 截图 OCR / 手工 | 快照 + 基准净值锚点 |
| 目标配置 | `portfolio_targets.csv` | 样例 4 行，权重合计 1.0 | 手工 / 按当前持仓生成 | 配置 |
| 定投计划 | `dca_plans.csv` | 样例 3 行 | 手工 | 规则 |
| 投顾每日收益 | `advisor_daily.csv` | 样例 4 行 | 手工转录 / 推算 / OCR（`source` 三值） | 时间序列 |
| 行情缓存 | `data_cache/**/*.parquet` + `.json` | 运行时 | AKShare / 东财 / 腾讯 / 中证 | 原始数据副本（TTL） |
| 锚点 fixture | `tests/fixtures/anchors_20261210.json` | 275,931 B；47 只代码、46 有净值（**000600 为 null**）、每只 249~250 点、净值 0.3733~15.2193、38 条分红事件 | 2026-12-10 与 App 对账快照 | **冻结基准（金标准）** |
| OCR 样例图 | `tests/fixtures/advisor_daily_20261204.jpg` | 887,982 B | 用户截图 | 测试输入 |

真实台账文件被 `.gitignore` 排除（`my_holdings.csv`、`transactions.csv` 等 7 项），仓库内仅有样例与 fixture。`[事实]`

### 3.2 外部数据源与字段口径

| 源/接口 | 字段映射 | 口径要点 |
|---|---|---|
| 东财 `f10/lsjz`（主） | `FSRQ→date, DWJZ→nav`（`aksource.py:60-96`） | **单位净值**；货币/理财型返回"每万份收益"→主动抛错回退（`aksource.py:78-79`） |
| AKShare `fund_open_fund_info_em`（备） | `净值日期/单位净值`（`aksource.py:191-196`） | 同样单位净值；晚间披露晚于东财（代码注释实测结论） |
| Tushare `fund_nav`（二备） | `nav_date→date, unit_nav→nav`（`tssource.py:23-30`） | 需 token；同样 `unit_nav` |
| 季报持仓 | `占净值比例→weight`（%）+`季度→year/q`（`aksource.py:249-268`） | 权重为**百分数**；港股 5 位/ A 股 6 位分别补位（`_norm_code`） |
| 中证指数成分 | `权重→weight`（%） | 供 ETF 替代口径使用（`overlap.py:54-62`） |
| 腾讯行情 | `总市值/流通市值`（亿元→×1e8 转元，`aksource.py:340-344`） | 仅沪深 A 股；港股/美股返回空 |
| 基金分红 | 文本"每10份分红"正则 `派现金([\d.]+)元` ÷10 → `per_unit`（元/份，`aksource.py:491-493`） | 文本解析型字段，源格式变化即静默丢行（`dropna(subset=["per_unit"])`） |

**关键口径（代码中显式声明，必须继承）**`[事实]`：

1. **净值一律"单位净值、不复权"**；分红在除息日按现金计提（`server.py:255-291`），否则会重复计亏。
2. **红利再投资**不进入 `transactions.csv`，而是从分红备注里正则抓"XX份"补为虚拟份额流入（`server.py:280-291`）——依赖自由文本备注，属脆弱口径。
3. **QDII 按披露日归因**（净值日 → 首个披露日），`tests/test_periods.py::test_qdii_disclosure_attribution` 已固化为断言。
4. **多基金对齐**：`ffill(limit=5)`，起点取各序列首个有效日的最大值，再 `dropna(how="any")`（`provider.py:45-54`）→ 日期集合会被静默裁剪。
5. **缓存容错**：TTL 过期先返回旧值 + 后台增量刷新；增量重叠区"新值覆盖旧值"（`aksource.py:99-132`，`keep="last"`）——承认净值会被修订。
6. **权重单位双层**：内部统一 0~1 小数（`positions.py:115-117`），对外展示 ×100（`server.py:1354-1355`、`server.py:2141`）；披露侧 `weight` 为百分数。校验接口要求 0~1（`server.py:2173`）。
7. **XIRR**：投入为负、回收/期末市值为正；全账户口径排除"转换"（内部转移非外部现金流，`server.py:306-326`）；`TRADING_DAYS = 244`（`metrics.py:6`）。
8. **无风险利率**默认 1.5%（`config.example.toml`、`config.py`）。

### 3.3 已量化的质量问题

| # | 问题 | 证据（文件:行/实测） | 影响 | 已验证? |
|---|---|---|---|---|
| 1 | **QDII 净值滞后导致定投用错 T 日净值**（已发生，需一次性修复） | `scripts/fix_dca_nav_20261215.py` 文档头：4 笔流水（tx 37/60/61/62）净值错误、需按确认净额重算份额 | 历史份额/成本失真，已用脚本回补并保持"本金总额不变" | `[事实]` |
| 2 | **申购费率两种口径并存** | `fix_dca_nav` 用**内扣** `net = amount/(1+rate/100)`，`rate` 为百分数（0.1=0.1%）；`backfill_tx_270023.py` 用**外扣** `confirmed = amount*(1-0.0015)`，`rate` 为小数 | 同一笔钱两种算法差异 ≈ 0.15%×0.15%量级，但对"份额闭合校验"会造成 ~0.2 份残差（脚本自身已注明残差） | `[事实]` |
| 3 | 费率单位与字段未统一 | `dca_plans.fee_rate` 样例值 `0.0`，修复脚本写入 `0.1/0.15`（百分数），而代码里另一处用 `0.0015`（小数） | 极易写错一个数量级 | `[事实]` |
| 4 | **定投计划字段类型失真** | `dca_plans.example.csv` 实测：`weekday='1.0'`、`monthday='15.0'`（浮点字符串）；缺失值为空串；布尔列为 `'True'/'False'` | `int()` 强转依赖 pandas 行为；若用户手工把布尔改成 `0/1`，`astype(bool)` 会把 `"0"` 判为 True | 类型失真`[事实]`；布尔误判`[推断]` |
| 5 | 金额三列冗余、精度不一 | 样例 tx2：`200.00 − 0.30 = 199.70` 确认金额，但 `95.24 × 2.1000 = 200.004` | 份额/金额/净值三者不自洽（四舍五入误差），台账与持仓对账会产生"残差" | `[事实]`（样例已复现） |
| 6 | 舍入位数不统一 | 份额 2 位、成本 4~6 位（`fix_dca_nav`: `round(...,4/6)`）、金额 2 位、权重 6 位（`server.py:2122`） | 多次回补后误差累积 | `[事实]` |
| 7 | 交易去重键为 `(日期, 类型, 金额)` | `backfill_tx_270023.py` 的 `have` 集合；截图导入 `_commit_transactions` 同思路 | 同日同额同类型的两笔（如两次 50 元定投补录）会被误判为重复而漏记 | `[推断]`（逻辑确定，未在真实数据验证） |
| 8 | 持仓代码归一化会丢 5 位代码 | `positions.py:33-39`：`zfill(6)` + `str.extract(r"(\d{6})")`，再 `drop_duplicates("code")` | 港股/部分 ETF 代码可能被补成 6 位或直接丢弃；重复代码静默保留首行 | `[事实]`（代码路径）；实际影响`[推断]` |
| 9 | 分红"再投资份额"依赖自由文本 | `server.py:280-291` 用正则 `([\d.]+)\s*份` 且必须含"再投资" | 备注写法一变，再投资份额就丢失，XIRR/周期收益口径随之改变 | `[事实]` |
| 10 | 投顾每日收益含"推算/OCR"来源 | `backfill_advisor_source.py` 标记 2026-12-07~09 为 `derived`；OCR 路径无置信度过滤 | 与人工转录混在同一列，口径可追溯但精度不同 | `[事实]` |
| 11 | OCR 识别结果带置信度但**不参与校验** | `screenshot.py:40-44` 存了 `score`，`parse_holdings/parse_transactions` 只按坐标规则取文本，未设分数阈值 | 低置信文本会进入预览行（有 `warn` 提示，但不确定量） | `[事实]` |
| 12 | 锚点 fixture 存在 null 净值 | `anchors_20261210.json`：`000600` 为 `null`（`export_anchor_fixture.py` 按"获取失败记 null"） | 回归测试覆盖 46/47 只，1 只长期盲区 | `[事实]` |
| 13 | 多基金对齐会裁剪日期 | `provider.py:52-54` `ffill(limit=5)` + `dropna(how="any")` | 相关性/回测样本期被最短序列裁掉，且无提示 | `[事实]` |
| 14 | 真实台账无审计 | CSV 直接 `to_csv` 覆盖（`records.py:57, 66`）；仅一次性脚本自带 `backup` | 误删/误改无历史，无法回溯 | `[事实]` |

**样例数据自洽性抽查（`my_holdings.example.csv`）**：`000001` 份额 1000 × 成本 1.2345 = 1234.50，而 `amount = 1300.00`（市值），二者不等属**预期**（前者是成本，后者是市值快照），但文件内没有任何字段说明这一点——属"口径未文档化"的典型。`[事实]`

### 3.4 已有的清洗/校验资产（本仓最强项）

| 资产 | 位置 | 作用 |
|---|---|---|
| **数据对账卡** | `server.py:362-511` `_health()` | 6 类检查：投顾成本口径（台账净投入 vs 持仓成本）、成分覆盖率（95~105% 判 ok）、台账完整性（净投入 vs 成本差 >max(1元,1%)）、净值时效（QDII 7 天/其他 4 天）、成本缺失、台账份额一致性（缺份额 / 回推期初为负 / 台账有持仓无）+ 单日 ≥4% 波动提示 + 成分净值不可得 |
| **锚点漂移报告** | `scripts/check_anchor_drift.py` | 用实时净值重算封闭区间，与冻结锚点比容差；退出码 0/1/2；明确要求"超容差先查原因，不许放宽容差凑绿" |
| **口径回归测试** | `tests/test_anchors.py` + fixture | 上周 ±0.5、上月 ±1.0、本年 ±3.0、今日每只 ±0.011 的容差断言 |
| **通道健康与自动切换** | `fundlab/data/health.py` | 7 天滚动成功率、连续 5 次"主源失败备源成功"自动切源、24h 冷却、"每万份收益"型失败不计入 |
| **缓存兜底** | `fundlab/data/cache.py` | TTL + 失败回退旧 parquet + 后台刷新去重 |
| **一次性回补脚本（4 个）** | `scripts/fix_dca_nav_20261215.py`、`backfill_tx_270023.py`、`backfill_component_baseline.py`、`backfill_advisor_source.py` | 均"写前备份 + 幂等判断 + 打印逐行变更"，是事实上的**数据修复作业规范** |
| **测试规模** | 11 个测试文件 / 85 个测试函数（`grep -c "def test_"`） | 覆盖解析、周期、XIRR、健康检查、OCR、组件、定投、净值增量 |

### 3.5 数据链路缺口（QuantitativeAnalysis）

1. **无 schema 校验层**：`pd.read_csv` 后按列补空（`records.py:17-24`、`portfolios.py:29-38`），不校验 dtype、枚举（`action` 仅写入时校验）、日期格式、数值范围、主键唯一。
2. **无写事务**：一张台账一次 `to_csv`，跨文件同步（交易 → 持仓，`records.py:142-209`）无原子性；中途异常可能"台账已写、持仓未写"。`[推断]`
3. **无重复行检测**（除截图导入路径），无"孤儿/悬空引用"检查（如成分基金已清盘）。
4. **无数据版本/快照**：除 fixture 与脚本备份，历史台账不可重建。
5. **无数据字典**（7 张表的列含义、单位、精度只在 docstring 与前端提示里）。
6. **外部源可用性依赖运行时**：`check_data.py` 是联网冒烟，不是离线质量检查；无"采集失败率/字段变更告警"。

---

## 4. 跨仓共性问题（治理层）

| # | 共性缺口 | BioPharma_Hub | QuantitativeAnalysis |
|---|---|---|---|
| 1 | 无数据字典文档 | 字段含义在 models 注释与前端常量 | 列含义在 docstring |
| 2 | 无入库前校验 | 仅长度截断 | 仅类型强转 + 少量枚举 |
| 3 | 单位不统一 | 数量为字符串、日期为自由文本 | 权重 %/小数、费率 %/小数、金额精度不一 |
| 4 | 标识符不稳定 | 新闻 `id = 源-序号`（位置相关） | 无稳定交易主键（`id` 自增，删除后可能复用） |
| 5 | 失败静默 | `failedSources` 只到源级；`_migrate()` 吞异常 | 缓存失败回退旧值、`dropna` 静默丢行 |
| 6 | 缺可观测看板 | 无 | `_health` 有，但只在页面展示，无历史留存 |
| 7 | 变更无审计（数据文件侧） | 库内有 AuditLog；JSON 种子无 | 台账无审计日志 |

---

## 5. 数据处理路线图（阶段/优先级/交付物）

排序依据：**先"不产生脏数据"，再"能发现脏数据"，最后才是"分析建模"**。`[推断]` 现阶段两仓的分析层已相对成熟，瓶颈在入口与口径。

### 阶段 0 · 口径冻结（P0，前置条件，1 个迭代内完成）

| 交付物 | 验收标准 |
|---|---|
| 《数据规范 v0.1》（§6 草案） | 两仓 README 引用同一份；评审通过 |
| 数据字典（字段/类型/单位/枚举/必填/精度/时区） | 覆盖 BioPharma 21 表中 8 张高频业务表 + Quant 7 张 CSV |
| 口径决策记录（ADR） | 至少 5 条：净值口径、费率口径、权重单位、QDII 归因、缺失三态 |

### 阶段 1 · 入口校验与归一化（P0）

| 侧 | 工作 | 交付物 |
|---|---|---|
| BioPharma | 服务端字段校验/归一化（数量必须 `数值+单位枚举`；日期统一 ISO）；`bulk_create` 返回逐行结果（成功/跳过原因）；批次唯一键 `(org_id, name, spec, batch, location)` | 校验模块 + 单元测试 + 导入报告 UI |
| BioPharma | 新闻逐条质量标记：`status: ok/partial/failed` + `missingFields`；`id` 改为内容哈希（`sha1(title+link)`） | `news_service.py` 改造 + 静态种子重建 |
| Quant | `fundlab/data/schema.py`：列名/类型/枚举/范围/日期格式校验，读写统一走它；写前校验失败即拒绝并给出可读错误 | 校验层 + 失败用例测试 |
| Quant | 统一精度常量（金额 2 / 份额 2 / 净值 4 / 权重 6 / 费率 4）与统一扣费函数（单一实现，参数显式标注百分数或小数） | `fundlab/data/money.py` + 老数据迁移脚本 |

### 阶段 2 · 可观测与对账（P1）

| 侧 | 工作 | 交付物 |
|---|---|---|
| 两仓 | 统一"数据质量看板"：缺失率/重复率/格式违规率/来源成功率，按日留存历史（不要只显示当下） | 每日质量快照（JSON）+ 页面/报告 |
| Quant | 把 `_health` 从"投顾/持仓专项"扩展为"全表对账"：重复 id、孤儿引用、日期断档、金额三列不自洽、费率越界 | 扩展 `_health` + 报告导出 |
| Quant | 净值修订台账：记录每次"增量覆盖"的旧值→新值，供锚点漂移归因 | 修订日志 + `check_anchor_drift` 联动 |
| BioPharma | 研究追溯链有效性校验（试剂是否过期、设备校准是否超期时禁止关联到新 Study） | 校验规则 + 违规报告 |

### 阶段 3 · 主数据与版本（P1）

- BioPharma：试剂/设备/人员主数据表 + 批号字典；`StudyLink` 已冻结快照，补齐"引用完整性检查"。
- Quant：基金代码主数据（A 股 6 位 / 港股 5 位 / 投顾伪代码 900xxx 三类显式标记，禁止 `zfill` 猜测）；CSV 台账改为 append-only 事件 + 定期快照。

### 阶段 4 · 分析与建模（P2，建立在阶段 1~3 之上）

- BioPharma：环境监控时序分析（超限率、漂移趋势、监测间隔达成率）；设备校准到期预测；库存周转与过期损耗率。当前**只有 `env_readings` 具备数值型时间序列条件**，其余需先在阶段 1 完成类型改造。`[事实]`
- Quant：因子/归因扩展、投顾组合穿透的覆盖率随披露季更新、定投策略的前视偏差审计（已有 `test_momentum_no_lookahead` 可作范式）。

### 优先级总表

| 优先级 | 事项 | 理由 |
|---|---|---|
| P0 | 数据规范 + 数据字典 + ADR | 后续所有校验/改造的判据，缺失会导致返工 |
| P0 | 导入校验与逐行报告 | 直接阻止脏数据入库，且用户可感知 |
| P0 | 新闻稳定主键 + 逐条质量标记 | 当前已存在 16.7% 字段缺失且不可见 |
| P1 | 全表对账 + 每日质量快照 | 把 `_health` 的成功经验产品化 |
| P1 | 费率/精度统一 | 已有两种口径并存的事实缺陷 |
| P1 | 主数据与唯一键 | 批次、代码两类主数据是后续分析的前提 |
| P2 | 建模与可视化扩展 | 依赖上游质量 |

---

## 6. 需要提前确定的数据规范（草案 v0.1）

> 以下为**建议取值**，需业务确认后冻结；括号内为现状与依据。

**6.1 标识符**
- 基金/股票代码：一律存**字符串**，不做数值化；6 位（A 股场外）、5 位（港股）、`900xxx`（投顾伪代码）分别标注 `code_type`。（现状：`zfill(6)` 猜测，见 `positions.py:33-39`）
- 交易主键：`(code, date, action, sequence)` 或 UUID；**不得**用 `(日期,类型,金额)` 作去重键。（现状见 §3.3 #7）
- 试剂唯一键：`(org_id, name, spec, batch_no, location)`；同名不同批次必须并存。（现状：`name+spec+location`，见 `lab-inventory.js:750`）
- 新闻主键：`sha1(title + link)`，禁止位置序号。（现状：`news_service.py:99`）

**6.2 类型与精度**
- 金额 `decimal(18,2)`；份额 `decimal(18,2)`；净值 `decimal(10,4)`；权重 `decimal(9,6)`；费率 `decimal(6,4)`。
- 所有"数量"必须为 `数值(numeric) + 单位(enum)` 两列，或 `数值` + `单位字典外键`；**禁止** `"5 支"` 这类混写。（现状：`String(40)`）

**6.3 单位**
- 体积 µL/mL/L；质量 µg/mg/g；酶活 U；包装 支/盒/瓶/管；温度 ℃；湿度 %RH；浓度 mol/L、g/L、%（须标注 w/v 或 v/v）。
- 权重：内部**小数 0~1**，仅展示层转百分比；接口入参强制 0~1（已有校验，`server.py:2173`）。
- 费率：统一 `rate_type ∈ {percent, fraction}` + `rate_basis ∈ {subscription, redemption, advisory, annual}`，禁止裸数字。（现状：两种混用）

**6.4 时间**
- 存储：UTC（服务器时间戳，已有 `utcnow()`）；展示：本地时区。
- 业务日期：本地日历日，格式 `YYYY-MM-DD`（`DATE` 类型或严格 ISO 字符串），**禁止**自由文本。（现状：8 个字段为 `String(32)`）
- 净值归因：以"披露日"为归属日，QDII 单独放宽阈值（已有实现与测试）。

**6.5 缺失语义（三态）**
- `null` = 未采集；`""` 仅用于"用户明确留空"；新增 `unknown/NA` 显式枚举表示"不适用"。
- 禁止用空字符串同时表达"没填"和"不适用"（现状：`records.py:22`、`portfolios.py:34` 均以 `""` 或 `NaN` 混用）。

**6.6 来源与可追溯**
- 每条记录带 `source ∈ {manual, ocr, derived, api, migrated}` + `source_ref`（截图/脚本/接口）+ `ingested_at`。
- OCR 数据必须带 `confidence`，低于阈值（建议 0.85）不得自动入库，只能进人工确认队列。（现状：`score` 已采集但未使用）
- 一次性修复脚本必须：写前备份、幂等判断、逐行打印变更、修复后跑对账。

**6.7 编码与文件**
- CSV 统一 `UTF-8 with BOM`（现状已是 `utf-8-sig`），分隔符识别已在 `lab-inventory.js:713-716` 实现。
- 大数据集不入 git；fixture 必须脱敏且带 `pin` 日期（现状 `anchors_*.json` 已符合）。

**6.8 保留与分级**
- GLP 原始数据：不可物理删除，保留年限按 `retention_policies`（已有）；附件 SHA-256 + 版本链（已有）。
- 个人资金数据：仅本地（已由 `.gitignore` 保证），不得进入服务端。

---

## 7. 事实 / 推断 对照

**已验证事实（可直接引用）**
1. `news.json` 96 条、7 源、date 区间 2026-11-25~12-02、缺 `publishedAt`/`summary` 各 16 条、缺 `titleZh` 36 条、重复 0（脚本输出）。
2. `translations.json` 1,430 条、平均 29.6 字符、0 条空译/回显、存在语义错译 3 例（人工比对原文）。
3. `server/news_service.py` 6 源 vs `scripts/fetch_news.py` 7 源（含 GEN）；`news.json` 含 `gen:10`。
4. BioPharma 21 张表；`inventory_items` 数量/单位/阈值/日期均为字符串；8 个日期字段 `String(32)`。
5. 试剂导入去重键为 `name+spec+location`；服务端 `bulk_create` 无去重、无逐行报告；`_clean_fields` 静默截断。
6. Quant 7 张 CSV 台账、样例 7 个；`dca_plans` 的 `weekday/monthday` 落盘为 `'1.0'/'15.0'`。
7. 申购费存在内扣（`/(1+rate/100)`）与外扣（`×(1-0.0015)`）两种实现。
8. 锚点 fixture：47 只、46 有净值、000600 为 null、每只 249~250 点、净值 0.3733~15.2193、38 条分红事件、容差 ±0.5/±1.0/±3.0。
9. 真实台账与数据库文件均被 `.gitignore` 排除，仓库内无生产数据。
10. Quant 11 个测试文件 / 85 个测试函数；BioPharma 2 个测试（冒烟 + 迁移基线一致性）。

**推断（需在生产数据上验证后才可作为结论）**
1. 试剂台账中存在"同试剂多批次被导入去重丢弃"的实际行（逻辑确定，实际发生率未知）。
2. 存在非 `YYYY-MM-DD` 的过期日期写法，导致过期告警失效。
3. 存在 `"5 支"` 类数量写法，导致低库存判断失效。
4. 同日同额同类型的多笔交易被误判重复而漏记。
5. 5 位代码（港股/部分 ETF）在持仓导入中被补位或丢弃。
6. 跨文件同步（交易→持仓）可能产生半完成状态。
7. 布尔列被手工改为 `0/1` 后 `astype(bool)` 误判。
8. 生产库存在重复试剂行（因服务端无唯一约束）。

---

## 8. 附录：证据索引

| 主题 | 路径:行 |
|---|---|
| 新闻源清单（6） | `server/news_service.py:31-38` |
| 新闻源清单（7） | `scripts/fetch_news.py:40-47` |
| 翻译截断上限 | `server/news_service.py:45`（`MAX_TRANSLATE = 60`） |
| 新闻 id 规则 | `server/news_service.py:100` |
| 日期解析失败静默 | `server/news_service.py:75-86` |
| 逐源失败标记 | `server/news_service.py:315-320` |
| GLP 表结构 | `server/models.py:104-1017`（21 表） |
| 试剂字段类型 | `server/models.py:210-238` |
| 服务端清洗/截断 | `server/routes/inventory.py:30-39` |
| 批量导入无去重 | `server/routes/inventory.py:99-128` |
| 附件 SHA-256/白名单/上限 | `server/routes/reports.py:379-419` |
| 启动补列吞异常 | `server/db.py:22-50` |
| 前端 CSV 头（14 列） | `web/lab-inventory.js:20-21` |
| 前端去重键 | `web/lab-inventory.js:750-757` |
| 过期日解析 | `web/lab-inventory.js:60-65` |
| 低库存比较 | `web/lab-inventory.js:71-72` |
| 净值主源与回退 | `fundlab/data/aksource.py:152-230` |
| 增量覆盖（净值修订） | `fundlab/data/aksource.py:99-132` |
| 货币基金识别 | `fundlab/data/aksource.py:78-79` |
| 分红文本解析 | `fundlab/data/aksource.py:479-494` |
| 权重为百分数 | `fundlab/data/aksource.py:249-268` |
| 多基金对齐裁剪 | `fundlab/data/provider.py:45-54` |
| 持仓归一化 | `fundlab/analysis/positions.py:22-42` |
| 权重内部小数 | `fundlab/analysis/positions.py:115-117` |
| 分红计提/再投资 | `server.py:255-291` |
| XIRR 现金流口径 | `server.py:306-359` |
| 数据对账卡 | `server.py:362-511` |
| 目标权重 0~1 校验 | `server.py:2161-2180` |
| 定投计划读写 | `fundlab/data/dca.py:16-51` |
| 台账读写与同步 | `fundlab/data/records.py:17-209` |
| OCR 置信度未过滤 | `fundlab/data/screenshot.py:40-52` |
| 通道健康/自动切源 | `fundlab/data/health.py:107-155` |
| 锚点漂移报告 | `scripts/check_anchor_drift.py` |
| 锚点导出 | `scripts/export_anchor_fixture.py` |
| 定投净值修复 | `scripts/fix_dca_nav_20261215.py` |
| 台账补录与费率口径 | `scripts/backfill_tx_270023.py` |
| 组件基准回填 | `scripts/backfill_component_baseline.py` |
| 收益来源回填 | `scripts/backfill_advisor_source.py` |
| 迁移一致性测试 | `server/tests/test_migrations.py` |
| QDII 归因测试 | `tests/test_periods.py:375-426` |

---

## 9. 口径假设清单（本文档用到的）

1. "科研数据资产"按 §1 定义，不含纯展示配置。
2. 仓库快照即"当前状态"，未访问生产库/生产数据目录，故不推断真实行数与真实脏数据比例。
3. `news.json` 的 `updatedAt = 2026-12-02`，视为静态种子快照时间，不代表线上实时数据。
4. `anchors_20261210.json` 视为"与用户 App 对账后"的金标准；其中 `000600 = null` 视为采集失败而非净值缺失。
5. 费率"百分数/小数"的判定依据调用点算式而非字段名（字段名 `fee_rate` 无单位标注）。
6. 本文所有"影响"类判断（如告警失效、误判重复）默认指**逻辑上成立**，实际发生率需生产数据验证。
