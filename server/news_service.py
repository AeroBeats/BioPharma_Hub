"""Server-side news aggregation: fetch overseas RSS, translate via DeepSeek, cache.

Replaces the former GitHub Actions pipeline (scripts/fetch_news.py + update-news.yml).
Exposed as a public endpoint (GET /api/news) from server/app.py.

Standard library only. Translation calls the DeepSeek Chat API (mainland-reachable);
without DEEPSEEK_API_KEY the titles stay in English but the endpoint still works.
Refresh is lazy with a TTL and guarded by a file lock so only one gunicorn worker
fetches at a time; on failure the last good cache is served (stale-but-available).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from config import BASE_DIR, Config

DATA_DIR = BASE_DIR / "data"
CACHE_PATH = DATA_DIR / "news_cache.json"
LOCK_PATH = DATA_DIR / "news.lock"
TCACHE_PATH = DATA_DIR / "translations.json"

FEEDS = [
    {"id": "nature-biotech", "name": "Nature Biotechnology", "lang": "en", "category": "研发", "url": "https://www.nature.com/nbt.rss"},
    {"id": "nature-medicine", "name": "Nature Medicine", "lang": "en", "category": "研发", "url": "https://www.nature.com/nm.rss"},
    {"id": "stat-news", "name": "STAT News", "lang": "en", "category": "研发", "url": "https://www.statnews.com/feed/"},
    {"id": "endpoints", "name": "Endpoints News", "lang": "en", "category": "市场", "url": "https://endpts.com/feed/"},
    {"id": "biopharma-dive", "name": "BioPharma Dive", "lang": "en", "category": "审批", "url": "https://www.biopharmadive.com/feeds/news/"},
    {"id": "gen", "name": "GEN", "lang": "en", "category": "技术", "url": "https://www.genengnews.com/feed/"},
    {"id": "science-daily-health", "name": "ScienceDaily Health", "lang": "en", "category": "技术", "url": "https://www.sciencedaily.com/rss/top/health.xml"},
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
FETCH_TIMEOUT = 15
MAX_ITEMS_PER_FEED = 20
MAX_TOTAL_ITEMS = 120
MAX_TRANSLATE = 60
TRANSLATE_CHUNK = 20
TCACHE_MAX = 3000

DEEPSEEK_API = "https://api.deepseek.com/v1/chat/completions"

CATEGORY_KEYWORDS = [
    ("审批", ["fda", "ema", "nmpa", "approv", "clearance", "clears", "green light",
              "submission", "file", "filing", "nda", "bla", "regulat", "authoris",
              "authorization", "审批", "批准", "获批", "上市许可", "申报"]),
    ("市场", ["market", "funding", "ipo", "merger", "acquisition", "acquire", "deal",
              "revenue", "sales", "invest", "valuation", "partner", "licens", "buyout",
              "市场", "融资", "收购", "并购", "营收", "合作", "投资", "上市"]),
    ("技术", ["crispr", "sequenc", "assay", "platform", "ai ", "machine learning",
              "single-cell", "method", "technique", "tool", "workflow", "engineering",
              "技术", "方法", "平台", "测序", "基因编辑", "工具"]),
    ("研发", ["trial", "phase", "study", "research", "discover", "mechanism", "therapy",
              "drug", "compound", "antibody", "vaccine", "clinical", "preclinical",
              "研发", "研究", "试验", "发现", "机制", "疗法", "药物", "临床"]),
]


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def decode_cdata(s):
    return re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", s or "", flags=re.S)


def parse_date(s):
    if not s:
        return ""
    s = s.strip()
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc).isoformat()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except Exception:
        return ""


def categorize(text, fallback):
    low = (text or "").lower()
    for cat, words in CATEGORY_KEYWORDS:
        for w in words:
            if w in low:
                return cat
    return fallback


def _mkitem(feed, i, title, link, desc, date):
    return {
        "id": f"{feed['id']}-{i}",
        "source": feed["name"],
        "sourceId": feed["id"],
        "lang": feed["lang"],
        "category": categorize(f"{title} {desc}", feed["category"]),
        "title": title,
        "titleZh": "",
        "link": link,
        "summary": desc,
        "publishedAt": date,
    }


def parse_feed(xml_bytes, feed):
    items = []
    text = xml_bytes.decode("utf-8", errors="replace")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        root = None

    if root is not None:
        ns = {"atom": "http://www.w3.org/2005/Atom",
              "content": "http://purl.org/rss/1.0/modules/content/"}
        entries = root.findall(".//item")
        is_atom = False
        if not entries:
            entries = root.findall(".//atom:entry", ns)
            is_atom = True
        for i, entry in enumerate(entries[:MAX_ITEMS_PER_FEED]):
            if is_atom:
                title = strip_tags(decode_cdata(entry.findtext("atom:title", "", ns)))
                link_el = entry.find("atom:link[@rel='alternate']", ns) or entry.find("atom:link", ns)
                link = link_el.get("href", "") if link_el is not None else ""
                desc = strip_tags(decode_cdata(
                    entry.findtext("atom:summary", "", ns) or entry.findtext("atom:content", "", ns)))[:300]
                date = parse_date(entry.findtext("atom:published", "", ns) or entry.findtext("atom:updated", "", ns))
            else:
                title = strip_tags(decode_cdata(entry.findtext("title", "")))
                link = strip_tags(decode_cdata(entry.findtext("link", "")))
                ce = entry.find("content:encoded", ns)
                desc_raw = entry.findtext("description", "") or (ce.text if ce is not None else "")
                desc = strip_tags(decode_cdata(desc_raw))[:300]
                date = parse_date(entry.findtext("pubDate", ""))
            if title and link:
                items.append(_mkitem(feed, i, title, link, desc, date))
        if items:
            return items

    blocks = re.findall(r"<item[\s>].*?</item>", text, re.S | re.I) or \
             re.findall(r"<entry[\s>].*?</entry>", text, re.S | re.I)
    for i, block in enumerate(blocks[:MAX_ITEMS_PER_FEED]):
        tm = re.search(r"<title[^>]*>(.*?)</title>", block, re.S | re.I)
        title = strip_tags(decode_cdata(tm.group(1))) if tm else ""
        lm = re.search(r"<link[^>]*>(.*?)</link>", block, re.S | re.I) or \
             re.search(r'<link[^>]*href=["\']([^"\']+)', block, re.I)
        link = strip_tags(decode_cdata(lm.group(1))) if lm else ""
        dm = re.search(r"<description[^>]*>(.*?)</description>", block, re.S | re.I)
        desc = strip_tags(decode_cdata(dm.group(1)))[:300] if dm else ""
        pm = re.search(r"<pubDate[^>]*>(.*?)</pubDate>", block, re.S | re.I)
        date = parse_date(pm.group(1)) if pm else ""
        if title and link:
            items.append(_mkitem(feed, i, title, link, desc, date))
    return items


def fetch_feed(feed):
    req = urllib.request.Request(feed["url"], headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    })
    try:
        # urlopen follows 301/302 redirects, so moved feeds still resolve.
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            return parse_feed(resp.read(), feed)
    except Exception:
        return []


# ── Translation (DeepSeek) ─────────────────────

def _translate_chunk(titles):
    key = Config.DEEPSEEK_API_KEY
    if not key or not titles:
        return {}
    lines = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "你是专业生物医药翻译，只输出译文行，不要解释。"},
            {"role": "user", "content":
                "把下列英文标题逐条译为简体中文，保持条数与编号一致，每行输出“编号. 译文”。\n" + lines},
        ],
        "temperature": 0.3,
        "max_tokens": 2000,
    }).encode("utf-8")
    req = urllib.request.Request(DEEPSEEK_API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
    out = {}
    for m in re.finditer(r"^\s*(\d+)[.、)]\s*(.+)$", text, re.M):
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(titles):
            out[titles[idx]] = m.group(2).strip()
    return out


def translate_items(items, tcache):
    en = [it for it in items if it["lang"] == "en" and it["title"]][:MAX_TRANSLATE]
    for it in en:
        zh = tcache.get(it["title"])
        if zh:
            it["titleZh"] = zh
    todo = [it["title"] for it in en if it["title"] not in tcache]
    for start in range(0, len(todo), TRANSLATE_CHUNK):
        chunk = todo[start:start + TRANSLATE_CHUNK]
        got = _translate_chunk(chunk)
        for title, zh in got.items():
            if zh:
                tcache[title] = zh
    for it in en:
        zh = tcache.get(it["title"])
        if zh:
            it["titleZh"] = zh
    return {it["title"]: it["titleZh"] for it in en if it["titleZh"]}


# ── Cache / lock ───────────────────────────────

def _read_json(path):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except Exception:
        return None


def _write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_cache():
    return _read_json(CACHE_PATH)


def _read_tcache():
    raw = _read_json(TCACHE_PATH)
    return raw or {}


def _fresh(payload):
    ts = payload.get("_ts", 0)
    return (time.time() - ts) < Config.NEWS_TTL_SECONDS


_lock_fd = None


def _acquire():
    global _lock_fd
    try:
        import fcntl
    except Exception:
        return True  # non-POSIX (local dev): single process, no lock needed
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _lock_fd = fd
    return True


def _release():
    global _lock_fd
    if _lock_fd is None:
        return
    import fcntl
    fcntl.flock(_lock_fd, fcntl.LOCK_UN)
    os.close(_lock_fd)
    _lock_fd = None


def _empty(failed=None):
    return {
        "ok": True,
        "updatedAt": None,
        "count": 0,
        "sources": [{k: f[k] for k in ("id", "name", "lang", "category")} for f in FEEDS],
        "failedSources": failed or [f["name"] for f in FEEDS],
        "translations": {},
        "items": [],
    }


def _public(payload):
    return {k: v for k, v in payload.items() if k != "_ts"}


def _refresh():
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(fetch_feed, FEEDS))
    items, failed = [], []
    for feed, res in zip(FEEDS, results):
        if res:
            items.extend(res)
        else:
            failed.append(feed["name"])
    seen, deduped = set(), []
    for it in items:
        key = it["title"].lower().strip()
        if key and key not in seen:
            seen.add(key)
            deduped.append(it)
    items = deduped
    items.sort(key=lambda x: x.get("publishedAt", ""), reverse=True)
    items = items[:MAX_TOTAL_ITEMS]

    tcache = _read_tcache()
    translations = translate_items(items, tcache)
    while len(tcache) > TCACHE_MAX:
        tcache.pop(next(iter(tcache)))
    _write_json(TCACHE_PATH, tcache)

    return {
        "ok": True,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "count": len(items),
        "sources": [{k: f[k] for k in ("id", "name", "lang", "category")} for f in FEEDS],
        "failedSources": failed,
        "translations": translations,
        "items": items,
        "_ts": time.time(),
    }


def get_news(force=False):
    cached = _read_cache()
    if cached and not force and _fresh(cached):
        return _public(cached)
    if not _acquire():
        return _public(cached) if cached else _empty()
    try:
        cached = _read_cache()
        if cached and not force and _fresh(cached):
            return _public(cached)
        payload = _refresh()
        if payload.get("items"):
            _write_json(CACHE_PATH, payload)
            return _public(payload)
        return _public(cached) if cached else _empty(payload["failedSources"])
    except Exception:
        return _public(cached) if cached else _empty()
    finally:
        _release()
