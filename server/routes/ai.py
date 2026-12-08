"""Domestic AI protocol-enhancement proxy (DeepSeek, login-gated)."""
from __future__ import annotations

import json
import urllib.request

from flask import Blueprint, jsonify, request

from config import Config
from security import login_required

bp = Blueprint("ai", __name__, url_prefix="/api/ai")

DEEPSEEK_API = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "你是一名资深生物医药实验设计顾问。请针对用户提供的 Protocol 草稿，给出专业、简洁、可执行的优化建议，"
    "包括关键步骤注意事项、常见失败原因和改进方向。如附有实验室库存上下文，请结合它指出过期、低库存或未登记试剂的风险，"
    "并给出替代试剂或补货建议。用中文回答，使用 Markdown 格式。"
)


@bp.post("/protocol/enhance")
@login_required
def enhance():
    payload = request.get_json(silent=True) or {}
    topic = str(payload.get("topic") or "")[:400]
    draft = str(payload.get("draft") or "")[:8000]
    inventory = str(payload.get("inventory") or "")[:2000]
    if not topic and not draft:
        return jsonify(ok=False, error="empty_input"), 400

    key = Config.DEEPSEEK_API_KEY
    if not key:
        return jsonify(ok=True, ai=False, note="服务器未配置 DEEPSEEK_API_KEY，AI 暂不可用。")

    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content":
             "Protocol 主题：" + topic + "\n\n当前草稿：\n" + draft + (("\n\n" + inventory) if inventory else "")},
        ],
        "temperature": 0.7,
        "max_tokens": 2000,
    }).encode("utf-8")
    req = urllib.request.Request(DEEPSEEK_API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    })
    try:
        # stay under the gunicorn worker timeout (60s)
        with urllib.request.urlopen(req, timeout=50) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return jsonify(ok=True, ai=False, note="AI 服务暂时不可用。模板流程仍可正常使用。")
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return jsonify(ok=True, ai=True, text=str(text))
