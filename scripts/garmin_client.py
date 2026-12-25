# -*- coding: utf-8 -*-
"""佳明中国区 Personal API 共享客户端（只读）。

约束：
- 仅向 https://personal.connectapi.garmin.cn 认证与取数；
- API Key / Bearer Token 只从项目目录内 config/garmin 读取（已被 .gitignore 排除），
  不读用户目录、不打印、不写日志、不入回复；
- 令牌本地缓存、自动刷新、401/5xx 重试。
"""
from __future__ import annotations

import base64
import http.client
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://personal.connectapi.garmin.cn"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / "config" / "garmin"
KEY_FILE = CFG / "connect-personal-api-key"
TOKEN_CACHE = CFG / "connect-personal-api-bearer-token.json"

_token = None


# 佳明接口固定走 IPv4：部分网络 IPv6 路由不通时，默认解析会先连 IPv6 并卡到超时（约 60 秒才回退）。
def _ipv4_create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *, all_errors=False):
    host, port = address
    last = None
    for af, st, proto, _cn, sa in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        sock = None
        try:
            sock = socket.socket(af, st, proto)
            if timeout is not None and timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            return sock
        except OSError as e:
            last = e
            if sock is not None:
                sock.close()
    raise last or OSError("getaddrinfo returns an empty list")


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _ipv4_create_connection


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_IPv4HTTPSConnection, req, context=self._context)


_OPENER = urllib.request.build_opener(_IPv4HTTPSHandler())


def token_get(force: bool = False) -> str:
    global _token
    if _token and not force:
        return _token
    if not force and TOKEN_CACHE.exists():
        try:
            c = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            if c.get("expires_at", 0) > time.time() + 300:
                _token = c["token"]
                return _token
        except Exception:
            pass
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    req = urllib.request.Request(
        BASE + TOKEN_PATH, method="POST",
        headers={"Authorization": "ApiKey " + key},
    )
    with _OPENER.open(req, timeout=30) as r:
        tok = r.read().decode("utf-8").strip()
    p = tok.split(".")[1]
    p += "=" * (-len(p) % 4)
    exp = json.loads(base64.urlsafe_b64decode(p))["exp"]
    TOKEN_CACHE.write_text(json.dumps({"token": tok, "expires_at": exp}), encoding="utf-8")
    _token = tok
    return tok


def call(path: str, params=None, accept: str = "application/json", raw: bool = False, timeout: float = 60):
    """返回 (status, obj_or_bytes, 简短错误)。错误文本不含任何凭据。"""
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + token_get(),
            "Accept": accept,
            "Accept-Encoding": "identity",
        })
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                data = r.read()
                if raw:
                    return r.status, data, ""
                if not data:
                    return r.status, None, "空响应"
                try:
                    return r.status, json.loads(data), ""
                except Exception:
                    return r.status, None, "响应非 JSON"
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt < 2:
                token_get(force=True)
                time.sleep(0.3)
                continue
            if e.code >= 500 and attempt < 2:
                time.sleep(0.6)
                continue
            return e.code, None, f"HTTP {e.code}"
        except Exception as e:
            if attempt < 2:
                time.sleep(0.6)
                continue
            return -1, None, "网络错误"
    return -1, None, "重试耗尽"


def all_activities(max_items: int = 1000) -> list:
    """分页拉取全部活动，返回按时间倒序的列表。"""
    out = []
    start = 0
    while start < max_items:
        st, data, err = call("/activitylist-service/activities/search/activities",
                             {"start": start, "limit": 100}, timeout=25)
        if st != 200 or not isinstance(data, list):
            break
        if not data:
            break
        out.extend(data)
        if len(data) < 100:
            break
        start += 100
    return out


def daily_summaries(start_date: str, end_date: str) -> list:
    st, data, err = call("/usersummary-service/v2/dailysummaries",
                         {"startDate": start_date, "endDate": end_date}, timeout=25)
    if st == 200 and isinstance(data, dict):
        return data.get("data", [])
    return []


def download_activity_zip(activity_id: int) -> bytes | None:
    st, data, err = call(f"/download-service/files/activity/{activity_id}",
                         accept="*/*", raw=True)
    if st == 200 and data and data[:2] == b"PK":
        return data
    return None

def sleep_summaries(start_date: str, end_date: str) -> list:
    """夜间睡眠汇总（总时长 + 深/浅/REM/清醒时长 + 入睡/醒来本地时间戳）；单次最多约 30 天。"""
    st, data, err = call("/sleep-service/sleep/dailySleepSummariesByDate",
                         {"startDate": start_date, "endDate": end_date}, timeout=25)
    return data if st == 200 and isinstance(data, list) else []
