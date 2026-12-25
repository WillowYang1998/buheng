# -*- coding: utf-8 -*-
"""多 Provider 大模型客户端（仅标准库）。

支持两类协议，按 config.json 的 provider 自动识别：
  - workbuddy-cloud   : WorkBuddy 云服务（/.cloud/llm/chat/completions + x-wb-webapp-access-key）
  - openai-compatible : OpenAI 兼容端点（DeepSeek 官方 API、本地 Ollama / LM Studio 等）

配置从本机 config.json 读取；凭证仅留本机，绝不打印、不写日志。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"

# 默认配置模板：不含任何真实凭据。
# provider=auto 时按 endpoint / publishableKey 自动判断协议类型。
TEMPLATE = {
    "provider": "auto",
    "endpoint": "",
    "publishableKey": "",
    "apiKey": "",
    "model": "auto",
    "temperature": 0.6,
    "_comment": (
        "本机私有配置，已由 .gitignore 排除，请勿提交或发给他人。"
        "provider 可选 auto / openai-compatible / workbuddy-cloud。"
        "OpenAI 兼容示例：DeepSeek 官方 API endpoint=https://api.deepseek.com/v1、apiKey=sk-...、model=deepseek-flash；"
        "本地 Ollama endpoint=http://127.0.0.1:11434/v1、apiKey 留空、model=本地模型名。"
        "WorkBuddy 云服务示例：endpoint=https://<your-app>.app.workbuddy.host、publishableKey=wbpk_...、model=auto。"
    ),
}

PK_HEADER = "x-wb-webapp-access-key"


def load_config() -> dict:
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(TEMPLATE, ensure_ascii=False, indent=2), encoding="utf-8")
        return dict(TEMPLATE)
    c = json.loads(CONFIG.read_text(encoding="utf-8"))
    # 兼容旧配置：补全新增字段但不覆盖已有值
    for k, v in TEMPLATE.items():
        c.setdefault(k, v)
    return c


def provider_of(cfg: dict | None = None) -> str:
    """返回 'workbuddy-cloud' 或 'openai-compatible'。"""
    c = cfg if cfg is not None else load_config()
    p = str(c.get("provider") or "auto").strip().lower()
    if p in ("workbuddy-cloud", "openai-compatible"):
        return p
    ep = str(c.get("endpoint") or "")
    pk = str(c.get("publishableKey") or "")
    if "app.workbuddy.host" in ep or pk.startswith("wbpk_"):
        return "workbuddy-cloud"
    return "openai-compatible"


def configured() -> bool:
    c = load_config()
    if not (c.get("endpoint") and c.get("model")):
        return False
    if provider_of(c) == "workbuddy-cloud":
        return bool(c.get("publishableKey"))
    return True  # 本地 Ollama / LM Studio 等无需 apiKey


def chat_url(c: dict, provider: str) -> str:
    ep = str(c["endpoint"]).rstrip("/")
    if provider == "workbuddy-cloud":
        return ep + "/.cloud/llm/chat/completions"
    if ep.endswith("/chat/completions"):
        return ep
    if ep.endswith("/v1"):
        return ep + "/chat/completions"
    return ep + "/v1/chat/completions"


def available_models() -> list[str]:
    """WorkBuddy 平台基线可用模型（静态清单）；OpenAI 兼容端点以各自服务为准。"""
    return [
        "auto", "hy4free", "hy4flash-free", "hy4std", "fast-model", "balanced-model",
        "hy3", "hy3-x", "hy4-preview-x", "default", "glm-5.3-flash",
        "deepseek-v4.1-flash", "deepseek-v4-pro", "minimax-m3.1-flash",
        "hunyuan-chat", "deepseek-v4-flash", "hy4-preview", "mimo-v2.6-pro", "space-bunny",
    ]


def _headers_and_payload(c: dict, provider: str, system: str, user: str, json_mode: bool) -> tuple[dict, dict]:
    headers = {"Content-Type": "application/json"}
    if provider == "workbuddy-cloud":
        headers[PK_HEADER] = str(c.get("publishableKey") or "")
    else:
        key = str(c.get("apiKey") or "").strip()
        if key:
            headers["Authorization"] = "Bearer " + key
    payload = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": True,
        "temperature": c.get("temperature", 0.6),
        "stream_options": {"include_usage": True},
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return headers, payload


def _open(url: str, data: bytes, headers: dict, timeout: int):
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)


def _parse_body(raw_body: bytes, content: str, last_model) -> str:
    text = raw_body.decode("utf-8", "replace")
    if not content and text.lstrip().startswith("{"):
        try:
            obj = json.loads(text)
            if obj.get("model"):
                last_model = obj["model"]
            for ch in obj.get("choices", []) or []:
                piece = (ch.get("message") or {}).get("content") or (ch.get("delta") or {}).get("content")
                if piece:
                    content += piece
        except Exception:
            pass
    return content


def chat(system: str, user: str, json_mode: bool = True, timeout: int = 180) -> str:
    """返回模型文本输出（拼接 SSE content，丢弃 reasoning_content）。出错抛异常（消息不含凭据）。"""
    c = load_config()
    if not configured():
        raise RuntimeError("LLM 未配置：config.json 缺少 endpoint/model 或对应凭据")
    provider = provider_of(c)
    url = chat_url(c, provider)
    headers, payload = _headers_and_payload(c, provider, system, user, json_mode)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    content = ""
    last_model = None
    try:
        with _open(url, data, headers, timeout) as r:
            raw = r.read()
        for line in raw.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            frag = line[5:].strip()
            if frag == "[DONE]":
                break
            try:
                obj = json.loads(frag)
            except Exception:
                continue
            if obj.get("model"):
                last_model = obj["model"]
            for ch in obj.get("choices", []) or []:
                delta = ch.get("delta") or {}
                piece = delta.get("content")
                if piece:
                    content += piece
        content = _parse_body(raw, content, last_model)
        if not content.strip():
            raise RuntimeError("LLM 返回空内容（模型=" + str(last_model) + "）")
        return content
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        # 部分本地模型不支持 response_format=json_object，去掉后重试一次
        if e.code == 400 and json_mode and "response_format" in body.lower():
            payload.pop("response_format", None)
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                with _open(url, data, headers, timeout) as r:
                    raw2 = r.read()
                content2 = ""
                for line in raw2.decode("utf-8", "replace").splitlines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    frag = line[5:].strip()
                    if frag == "[DONE]":
                        break
                    try:
                        obj = json.loads(frag)
                    except Exception:
                        continue
                    for ch in obj.get("choices", []) or []:
                        piece = (ch.get("delta") or {}).get("content")
                        if piece:
                            content2 += piece
                content2 = _parse_body(raw2, content2, None)
                if content2.strip():
                    return content2
            except Exception:
                pass
        raise RuntimeError(f"LLM HTTP {e.code}: {body}")
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"LLM 调用失败: {type(e).__name__}")


def chat_json(system: str, user: str, timeout: int = 180) -> dict:
    txt = chat(system, user, json_mode=True, timeout=timeout).strip()
    if txt.startswith("```"):
        txt = txt.split("```", 2)[1]
        if txt.lstrip().lower().startswith("json"):
            txt = txt.lstrip()[4:]
    obj = json.loads(txt)
    if isinstance(obj, str):  # 偶发：模型把 JSON 再包一层字符串
        obj = json.loads(obj)
    return obj


def last_model_id() -> str:
    """返回配置里声明的模型 id。"""
    return load_config().get("model", "?")
