"""Domestic AI proxy for protocol assistance (DeepSeek, login-gated)."""
from __future__ import annotations

import json
import urllib.request

from flask import Blueprint, jsonify, request

from config import Config
from security import login_required

bp = Blueprint("ai", __name__, url_prefix="/api/ai")

DEEPSEEK_API = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"

ENHANCE_SYSTEM = (
    "你是一名资深生物医药实验设计顾问。请针对用户提供的 Protocol 草稿，给出专业、简洁、可执行的优化建议，"
    "包括关键步骤注意事项、常见失败原因和改进方向。如附有实验室库存上下文，请结合它指出过期、低库存或未登记试剂的风险，"
    "并给出替代试剂或补货建议。用中文回答，使用 Markdown 格式。"
)
SECTION_SYSTEM = (
    "你是资深生物医药实验设计顾问，为用户的 GLP 风格实验方案/结果报告起草或润色其中一个章节。"
    "只输出该章节的正文内容（Markdown 格式，可含表格），不要输出章节标题本身，不要开场白或解释。"
    "内容应专业、可执行、与所给上下文一致；不得编造具体实验数据、测量数值或结论。"
)


def _chat(messages):
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 2000,
    }).encode("utf-8")
    req = urllib.request.Request(DEEPSEEK_API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {Config.DEEPSEEK_API_KEY}",
    })
    try:
        # stay under the gunicorn worker timeout (60s)
        with urllib.request.urlopen(req, timeout=50) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return "", False
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return str(text), True


def _no_key():
    return jsonify(ok=True, ai=False, note="服务器未配置 DEEPSEEK_API_KEY，AI 暂不可用。")


def _unavailable():
    return jsonify(ok=True, ai=False, note="AI 服务暂时不可用，请稍后重试。")


@bp.post("/protocol/enhance")
@login_required
def enhance():
    payload = request.get_json(silent=True) or {}
    topic = str(payload.get("topic") or "")[:400]
    draft = str(payload.get("draft") or "")[:8000]
    inventory = str(payload.get("inventory") or "")[:2000]
    if not topic and not draft:
        return jsonify(ok=False, error="empty_input"), 400
    if not Config.DEEPSEEK_API_KEY:
        return _no_key()
    text, ok = _chat([
        {"role": "system", "content": ENHANCE_SYSTEM},
        {"role": "user", "content":
         "Protocol 主题：" + topic + "\n\n当前草稿：\n" + draft + (("\n\n" + inventory) if inventory else "")},
    ])
    if not ok:
        return _unavailable()
    return jsonify(ok=True, ai=True, text=text)


@bp.post("/section-draft")
@login_required
def section_draft():
    payload = request.get_json(silent=True) or {}
    section = str(payload.get("section") or "")[:40]
    title = str(payload.get("title") or "")[:200]
    context = str(payload.get("context") or "")[:8000]
    instruction = str(payload.get("instruction") or "")[:400]
    if not section:
        return jsonify(ok=False, error="empty_section"), 400
    if not Config.DEEPSEEK_API_KEY:
        return _no_key()
    text, ok = _chat([
        {"role": "system", "content": SECTION_SYSTEM},
        {"role": "user", "content":
         f"文档标题：{title}\n目标章节：{section}\n已有内容与相关上下文：\n{context}\n附加要求：{instruction or '无'}"},
    ])
    if not ok:
        return _unavailable()
    return jsonify(ok=True, ai=True, text=text)
