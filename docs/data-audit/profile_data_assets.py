#!/usr/bin/env python3
"""科研数据资产画像（只读、零依赖，仅标准库）。

复现《数据资产盘点与路线图》正文中引用的全部统计数字。不修改任何数据文件。

用法:
    python3 docs/data-audit/profile_data_assets.py \
        --biopharma /workspace/BioPharma_Hub-dbmshy23 \
        --quant /workspace/QuantitativeAnalysis-xebp9niq

两个参数都可省略，默认按仓库相对位置推断。输出按小节打印，便于与文档逐条对照。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import statistics
from collections import Counter
from pathlib import Path

BAR = "=" * 78


def head(title: str) -> None:
    print(f"\n{BAR}\n{title}\n{BAR}")


def _read_csv(path: Path) -> tuple[bool, list[dict]]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    return bom, rows


# ── BioPharma_Hub ─────────────────────────────────────────────

def profile_biopharma(root: Path) -> None:
    news_path = root / "web" / "data" / "news.json"
    tr_path = root / "web" / "data" / "translations.json"
    if not news_path.exists():
        print(f"[skip] 未找到 {news_path}")
        return

    head("BioPharma_Hub · web/data/news.json")
    news = json.loads(news_path.read_text(encoding="utf-8"))
    items = news.get("items") or []
    print(f"文件大小          : {news_path.stat().st_size:,} bytes")
    print(f"顶层字段          : {list(news.keys())}")
    print(f"updatedAt         : {news.get('updatedAt')}")
    print(f"count 字段 / 实际 : {news.get('count')} / {len(items)}")
    print(f"声明 sources      : {len(news.get('sources') or [])} 个 -> "
          f"{[s['id'] for s in news.get('sources') or []]}")
    print(f"failedSources     : {news.get('failedSources')}")

    keys = ["id", "source", "sourceId", "lang", "category", "title", "titleZh",
            "link", "summary", "publishedAt"]
    miss = Counter()
    for it in items:
        for k in keys:
            v = it.get(k)
            if v is None or (isinstance(v, str) and not v.strip()):
                miss[k] += 1
    print(f"字段缺失（空值计）: {dict(miss) or '无'}")
    print(f"sourceId 分布     : {dict(Counter(i['sourceId'] for i in items))}")
    print(f"category 分布     : {dict(Counter(i['category'] for i in items))}")
    print(f"lang 分布         : {dict(Counter(i['lang'] for i in items))}")

    dup_t = [k for k, v in Counter(i["title"].lower().strip() for i in items).items() if v > 1]
    dup_l = [k for k, v in Counter(i["link"] for i in items).items() if v > 1]
    dup_i = [k for k, v in Counter(i["id"] for i in items).items() if v > 1]
    print(f"重复标题 / 链接 / id : {len(dup_t)} / {len(dup_l)} / {len(dup_i)}")

    dates = sorted(i["publishedAt"] for i in items if i.get("publishedAt"))
    print(f"publishedAt 范围  : {dates[0] if dates else None} .. {dates[-1] if dates else None}")
    print(f"无日期条目        : {sum(1 for i in items if not i.get('publishedAt'))}")
    print(f"summary 最长      : {max((len(i.get('summary') or '') for i in items), default=0)} 字符")
    print(f"已译 / 英文条目    : {sum(1 for i in items if i.get('titleZh'))} / "
          f"{sum(1 for i in items if i.get('lang') == 'en')}")

    head("BioPharma_Hub · web/data/translations.json")
    if tr_path.exists():
        tr = json.loads(tr_path.read_text(encoding="utf-8"))
        print(f"文件大小          : {tr_path.stat().st_size:,} bytes")
        print(f"词条数            : {len(tr)}")
        empty = sum(1 for k, v in tr.items() if not v or v.strip() == k.strip())
        nozh = sum(1 for v in tr.values() if not re.search(r"[\u4e00-\u9fff]", v or ""))
        print(f"空译/原样回显     : {empty}")
        print(f"无中文字符        : {nozh}")
        avg = statistics.mean(len(v) for v in tr.values()) if tr else 0
        print(f"译文平均长度      : {avg:.1f} 字符")
        print("样例（原文 -> 译文）:")
        for k, v in list(tr.items())[:3]:
            print(f"  - {k[:70]!r}\n      -> {v[:70]!r}")

    head("BioPharma_Hub · 后端数据模型（静态解析 models.py）")
    models = root / "server" / "models.py"
    if models.exists():
        src = models.read_text(encoding="utf-8")
        tables = re.findall(r'__tablename__\s*=\s*"([^"]+)"', src)
        print(f"表数量            : {len(tables)}")
        print(f"表清单            : {', '.join(tables)}")
        date_str = re.findall(r"^\s+(expiry|received|opened|prep_date|expiry_date|"
                              r"start_date|end_date|planned_date):[^\n]*String\(32\)",
                              src, re.M)
        print(f"以自由文本存日期的字段 : {date_str}")


# ── QuantitativeAnalysis ──────────────────────────────────────

def profile_quant(root: Path) -> None:
    head("QuantitativeAnalysis · 样例 CSV（*.example.csv）")
    for f in sorted(root.glob("*.example.csv")):
        bom, rows = _read_csv(f)
        cols = list(rows[0].keys()) if rows else []
        empties = {c: sum(1 for r in rows if r[c] in ("", None)) for c in cols}
        empties = {k: v for k, v in empties.items() if v}
        print(f"\n{f.name}: {len(rows)} 行, {len(cols)} 列, BOM={bom}, "
              f"{f.stat().st_size} bytes")
        print(f"  列: {cols}")
        if empties:
            print(f"  空值: {empties}")

    plans = root / "dca_plans.example.csv"
    if plans.exists():
        _, rows = _read_csv(plans)
        print("\ndca_plans 类型观察（weekday/monthday 落盘为浮点字符串）:")
        for r in rows:
            print(f"  id={r['id']} freq={r['freq']!r} weekday={r['weekday']!r} "
                  f"monthday={r['monthday']!r} fee_rate={r['fee_rate']!r}")
        print("  布尔列落盘值: " + ", ".join(
            f"enabled={r['enabled']!r}/sync={r['sync']!r}/flex={r['flex']!r}" for r in rows))

    targets = root / "portfolio_targets.example.csv"
    if targets.exists():
        _, rows = _read_csv(targets)
        s = sum(float(r["weight"]) for r in rows)
        print(f"\nportfolio_targets 权重合计 = {s}（小数口径，应为 1.0）")

    head("QuantitativeAnalysis · 台账字段口径（表头）")
    for name, cols in {
        "my_holdings": ["code", "shares", "cost", "amount"],
        "transactions": ["id", "date", "code", "action", "shares", "nav", "amount",
                         "note", "confirm_date", "confirmed", "fee"],
        "dividends_received": ["id", "date", "code", "amount", "note"],
        "portfolio_components": ["portfolio", "code", "amount", "note",
                                 "base_nav", "base_date"],
        "portfolio_targets": ["code", "weight"],
        "dca_plans": ["id", "code", "amount", "freq", "weekday", "monthday", "start",
                      "last_date", "enabled", "sync", "flex", "fee_rate", "note"],
        "advisor_daily": ["date", "pnl", "source"],
    }.items():
        print(f"  {name:22s} -> {', '.join(cols)}")

    head("QuantitativeAnalysis · 锚点 fixture（tests/fixtures/anchors_*.json）")
    fx = sorted(root.glob("tests/fixtures/anchors_*.json"))
    if not fx:
        print("[skip] 未找到 anchors fixture")
        return
    data = json.loads(fx[0].read_text(encoding="utf-8"))
    navs = data.get("navs") or {}
    lens = [len(v) for v in navs.values() if v]
    print(f"文件              : {fx[0].name} ({fx[0].stat().st_size:,} bytes)")
    print(f"pin 口径日        : {data.get('pin')}")
    print(f"净值序列只数      : {len(navs)}（有数据 {len(lens)}，null {len(navs) - len(lens)}）")
    print(f"null 代码         : {[k for k, v in navs.items() if not v]}")
    if lens:
        print(f"每只点位数 min/中位/max : {min(lens)} / {statistics.median(lens)} / {max(lens)}")
    allv = [x for v in navs.values() if v for _, x in v]
    if allv:
        print(f"净值区间          : {min(allv)} .. {max(allv)}")
        print(f"非正净值条数      : {sum(1 for x in allv if x <= 0)}")
    dup_dates = [c for c, v in navs.items() if v
                 and len({d for d, _ in v}) != len(v)]
    print(f"序列内重复日期    : {dup_dates or '无'}")
    divs = data.get("divs") or {}
    print(f"含分红事件代码    : {sum(1 for v in divs.values() if v)} / {len(divs)}；"
          f"事件总数 {sum(len(v) for v in divs.values())}")
    anchors = data.get("anchors") or {}
    for k, v in anchors.items():
        if isinstance(v, dict) and "total" in v:
            print(f"  anchor {k:10s} total={v.get('total')} ±{v.get('total_tol')} "
                  f"(fund ±{v.get('fund_tol')}, adv ±{v.get('adv_tol')})")


def main() -> None:
    here = Path(__file__).resolve()
    default_bp = here.parents[2]
    default_q = default_bp.parent / "QuantitativeAnalysis-xebp9niq"
    ap = argparse.ArgumentParser(description="科研数据资产画像（只读）")
    ap.add_argument("--biopharma", default=str(default_bp))
    ap.add_argument("--quant", default=str(default_q))
    args = ap.parse_args()

    bp, q = Path(args.biopharma), Path(args.quant)
    print(f"BioPharma_Hub        : {bp}")
    print(f"QuantitativeAnalysis : {q}")
    profile_biopharma(bp)
    profile_quant(q)
    print(f"\n{BAR}\n完成（未修改任何文件）\n{BAR}")


if __name__ == "__main__":
    main()
