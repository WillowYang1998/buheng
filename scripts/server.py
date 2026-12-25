# -*- coding: utf-8 -*-
"""步衡本地服务（Python 标准库，零依赖）。

启动：python -B server.py  [--port 8766]
页面：http://127.0.0.1:8766/
API：
  GET  /api/status              - LLM 配置状态、数据就绪状态
  GET  /api/plan                - 当前计划
  POST /api/plan/generate       - 生成新计划（备份旧计划）
  POST /api/plan/adjust         - 基于变更重排（可用时长/新数据）
  GET  /api/overview            - 训练总览
  GET  /api/rpe                 - RPE 列表
  POST /api/rpe                 - 新增/更新 RPE
  GET  /api/tracks              - 轨迹列表（含本机自定义轨迹）
  POST /api/tracks/custom       - 生成自定义直线轨迹 GPX（默认 5 分钟、6'00"/km、向东）
  POST /api/tracks/custom/delete - 删除自定义轨迹（仅 custom_ 前缀）
  POST /api/garmin/export       - 把常规/目标计划导出为佳明 FIT 训练课程
  GET  /api/garmin/download     - 下载导出课程的 zip 包
  POST /api/sync/garmin         - 从佳明手表增量同步：新活动/轨迹、训练总览、身体状态（静息心率）
  GET  /api/sync/garmin         - 上次同步状态与凭据是否就绪
  GET  /api/pace                - 配速校准量表与当前生效配速
  POST /api/pace                - 保存/重置自报校准的 easy、tempo 配速
  GET  /api/races               - 已报名比赛列表（比赛日历）
  POST /api/races               - 添加/修改/删除比赛
  POST /api/plan/delete_week    - 删除某周已保存的计划留档（历史计划页「删除本周计划」）
  GET  /api/sample              - 是否处于示例数据模式与三步指引完成状态
  POST /api/sample              - 清空合成示例数据（只删示例清单内文件）
  GET  /api/setup/config        - 读取 AI 模型服务配置状态（不回传密钥）
  POST /api/setup/config        - 保存 AI 模型服务配置到本机 config.json
  POST /api/setup/garmin        - 保存佳明 Personal API Key 到项目内 config/garmin
  GET  /api/history             - 历史计划：月历标记、当周计划、评价/RPE/活动、比赛统计
  GET  /api/map/config          - 天地图 Key 本机配置状态（只回传掩码）
  POST /api/map/config          - 设置/清除天地图 Key（仅存项目内 config\\tianditu-tk（已 gitignore））
  GET  /api/map/tile            - 代理天地图 WMTS 瓦片（Key 不下发前端、瓦片不落盘；内存短时复用 + 上游限并发）
  GET  /api/map/dem             - 代理 AWS Terrain Tiles DEM（terrarium PNG，公开高程数据，本机缓存 data/dem_cache）
  GET  /api/map/track           - 解析 GPX 为 WGS-84 点数组
  GET  /api/map/areas           - 离线 OSM 路网区域列表
  GET  /api/map/area            - 读取离线区域路网
  POST /api/map/area            - 按 bbox 联网获取 OSM 路网并存为离线区域包
  POST /api/map/area/delete     - 删除离线区域包
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_client
import plan_engine as pe
import cycle_engine as ce
import body_engine as be
import fit_export as fe
import pace_engine as pce
import training_methods as tm
import race_engine as racee
import history_engine as he
import week_store as ws
import map_engine as me
import garmin_sync as gsync
import theme as th
import sample_data as sd

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA = ROOT / "data"
BJ = timezone(timedelta(hours=8))


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _review_items(data, key):
    """读取某 key 的评价列表，兼容旧的 {text, updated_at} 单条格式。"""
    v = data.get(key)
    if isinstance(v, dict) and isinstance(v.get("items"), list):
        return v["items"]
    if isinstance(v, dict) and v.get("text"):
        # 旧格式：单条评价。日期取 key 里 YYYY-MM-DD，否则用 updated_at 日期
        d = key.split(":")[-1]
        if len(d) != 10 or d[4] != "-":
            d = (v.get("updated_at") or "")[:10] or datetime.now(BJ).strftime("%Y-%m-%d")
        return [{"date": d, "text": v["text"], "updated_at": v.get("updated_at", "")}]
    return []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # 不打印凭据；只打印方法与路径（不含 query 中的潜在敏感信息）
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        # 浏览器关标签/取消瓦片请求会提前断开连接（WinError 10053/10054），属正常现象：
        # 写响应时的断连静默忽略并关闭连接，避免每个请求线程向 stderr 打印整段回溯
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def handle_one_request(self):
        # 读请求体/写响应中途断连时不向上抛，交由循环关闭该连接
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    @staticmethod
    def _version(path: Path):
        try:
            return path.stat().st_mtime_ns
        except Exception:
            return 0

    def _json(self, code, obj):
        self._send(code, json_bytes(obj))

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        if p == "/api/review":
            key = (parse_qs(u.query).get("key") or [""])[0].strip()
            data = {}
            f = DATA / "reviews.json"
            if f.exists():
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                    data = d if isinstance(d, dict) else {}
                except Exception:
                    pass
            items = _review_items(data, key) if key else []
            self._json(200, {"key": key, "items": items,
                             "text": (items[-1].get("text", "") if items else ""),
                             "updated_at": (items[-1].get("updated_at", "") if items else "")})
            return
        if p in ("/", "/index.html"):
            idx = WEB / "index.html"
            if idx.exists():
                self._send(200, idx.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(200, b"<h1>index.html missing</h1>", "text/html; charset=utf-8")
            return
        if p.startswith("/static/"):
            rel = p[len("/static/"):]
            f = WEB / rel
            if f.exists() and f.is_file() and (WEB.resolve() in f.resolve().parents):
                ctype = {
                    ".css": "text/css; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                    ".png": "image/png",
                    ".gif": "image/gif",
                    ".svg": "image/svg+xml",
                    ".jpg": "image/jpeg",
                    ".ico": "image/x-icon",
                }.get(f.suffix.lower(), "application/octet-stream")
                self._send(200, f.read_bytes(), ctype)
            else:
                self._send(404, b"")
            return
        if p == "/api/status":
            st = ce.today_state()
            self._json(200, {
                "llm_configured": llm_client.configured(),
                "model": llm_client.load_config().get("model", ""),
                "plan_exists": (DATA / "plan.json").exists(),
                "goal_exists": (DATA / "goal_plan.json").exists(),
                "overview_exists": (DATA / "训练总览.md").exists(),
                "gpx_count": len(list((DATA / "gpx").glob("*.gpx"))) if (DATA / "gpx").exists() else 0,
                "today": datetime.now(BJ).date().isoformat(),
                "cycle_phase": st.get("phase_name"),
                "cycle_day": st.get("cycle_day"),
            })
            return
        if p == "/api/plan":
            plan = pe.get_plan()
            info = ws.plan_info(plan) if isinstance(plan, dict) else None
            arch = ws.get_week(info["week_key"]) if info else None
            self._json(200, {
                "plan": plan,
                "week": info,
                "week_saved": ({"week_key": arch.get("week_key"), "saved_at": arch.get("saved_at", "")} if arch else None),
                "version": self._version(pe.PLAN_FILE),
            })
            return
        if p == "/api/plan/weeks":
            today = datetime.now(BJ).date()
            cur_plan = pe.get_plan()
            self._json(200, {
                "today": today.isoformat(),
                "current_week": ws.week_info(today),
                "current_plan_week": ws.plan_info(cur_plan) if isinstance(cur_plan, dict) else None,
                "weeks": ws.list_weeks(),
            })
            return
        if p == "/api/goal":
            q = parse_qs(u.query)
            week_s = (q.get("week") or [""])[0].strip()
            plan = pe.get_goal_plan()
            st = pe.goal_week_state(plan, week_s or None) if isinstance(plan, dict) else None
            self._json(200, {
                "plan": plan,
                "week_state": st,
                "target": pe.goal_target_view(plan),
                "today": datetime.now(BJ).isoformat(timespec="seconds"),
                "body_score": pe.body_state_score(),
                "version": self._version(pe.GOAL_FILE),
            })
            return
        if p == "/api/cycle":
            q = parse_qs(u.query)
            try:
                y = int((q.get("year") or [""])[0])
                m = int((q.get("month") or [""])[0])
            except Exception:
                y = m = None
            today = datetime.now(BJ).date()
            if not (y and m):
                y, m = today.year, today.month
            data = ce.load()
            cs, ps = ce.settings()
            self._json(200, {
                "settings": {"cycle_length": cs, "period_length": ps},
                "stats": ce.stats(),
                "stats_year": ce.stats_recent_year(today),
                "today": ce.today_state(today),
                "ring": ce.ring_segments(),
                "month": ce.month_data(y, m, today),
                "periods": data.get("periods", []),
                "prediction": ce.current_prediction(today),
                "last_period": ce.last_period_summary(),
                "ovulation_windows": data.get("ovulation_windows", []),
                "phase_meta": ce.phase_meta(),
            })
            return
        if p == "/api/themes":
            self._json(200, {"current": th.current_id(), "themes": th.load()["themes"]})
            return
        if p == "/api/sample":
            self._json(200, {
                "sample_mode": sd.is_sample_mode(DATA),
                "llm_configured": llm_client.configured(),
                "tianditu_configured": bool(me.tk_status().get("configured")),
                "garmin_configured": gsync.credentials_configured(),
            })
            return
        if p == "/api/setup/config":
            _c = llm_client.load_config()
            self._json(200, {
                "configured": llm_client.configured(),
                "provider": _c.get("provider", "auto"),
                "provider_detected": llm_client.provider_of(_c),
                "endpoint": _c.get("endpoint", ""),
                "model": _c.get("model", "auto"),
                "publishableKey_set": bool(_c.get("publishableKey")),
                "apiKey_set": bool(_c.get("apiKey")),
            })
            return
        if p == "/api/overview":
            f = DATA / "训练总览.md"
            txt = f.read_text(encoding="utf-8") if f.exists() else "（无数据）"
            self._json(200, {"text": txt})
            return
        if p == "/api/pace":
            _eff = pce.effective()
            self._json(200, {
                "effective": _eff,
                "override": pce.load_override(),
                "scale": pce.scale_view(),
                "methods": tm.methods_view(_eff),
                "suggest": {"easy": _eff.get("easy", "6'00\""), "tempo": _eff.get("tempo", "5'15\""),
                            "vo2": _eff.get("vo2", "—"), "rep": _eff.get("rep", "—"),
                            "speed": _eff.get("speed", "—")},
                "version": self._version(pce.OVERRIDE_FILE),
            })
            return
        if p == "/api/garmin/download":
            from urllib.parse import quote
            if not fe.ZIP_FILE.exists():
                self._json(404, {"ok": False, "error": "尚未导出，请先点「导出佳明课程」"})
                return
            fname = quote("步衡佳明课程.zip")
            self._send(200, fe.ZIP_FILE.read_bytes(), "application/zip", {
                "Content-Disposition": f"attachment; filename=\"buheng_garmin_workouts.zip\"; filename*=UTF-8''{fname}",
            })
            return
        if p == "/api/body":
            self._json(200, {"body": be.load_body(),
                             "zones": be.compute_zones(),
                             "rhr": gsync.rhr_view(),
                             "sleep": gsync.sleep_view(),
                             "battery": gsync.battery_view(),
                             "history": gsync.history_view(),
                             "last_sync": gsync.last_status(),
                             "version": self._version(be.BODY_FILE)})
            return
        if p == "/api/sync/garmin":
            self._json(200, {"configured": gsync.credentials_configured(),
                             "last": gsync.last_status()})
            return
        if p == "/api/shoes":
            d = be.load_shoes()
            self._json(200, {"shoes": d.get("shoes", []),
                             "version": self._version(be.SHOES_FILE)})
            return
        if p == "/api/rpe":
            self._json(200, {"rpe": pe.load_json(pe.RPE_FILE, []),
                             "review_sore": pe.reviews_sore(include_all=True)})
            return
        if p == "/api/races":
            self._json(200, {"races": racee.load()})
            return
        if p == "/api/history":
            q = parse_qs(u.query)
            today = datetime.now(BJ).date()
            week_s = (q.get("week") or [""])[0].strip()
            mon = None
            if week_s:
                try:
                    mon = he.monday_of(datetime.fromisoformat(week_s[:10]).date())
                except Exception:
                    mon = None
            cal_y = cal_m = None
            if mon is None:
                y = m = None
                try:
                    y = int((q.get("year") or [""])[0])
                    m = int((q.get("month") or [""])[0])
                except Exception:
                    pass
                if y and m and 1 <= m <= 12:
                    cal_y, cal_m = y, m
                    if (y, m) == (today.year, today.month):
                        mon = he.monday_of(today)
                    else:
                        mon = he.monday_of(datetime(y, m, 1).date())
                else:
                    mon = he.monday_of(today)
                    cal_y, cal_m = today.year, today.month
            self._json(200, he.view(mon, today, cal_y, cal_m))
            return
        if p == "/api/tracks":
            gpx = DATA / "gpx"
            items = []
            # 活动元数据（用于按爬升拆路跑/越野，并展示日期/距离/爬升/时长）
            meta = {}
            af = DATA / "activities" / "全部活动.json"
            if af.exists():
                try:
                    for a in json.loads(af.read_text(encoding="utf-8")):
                        meta[str(a.get("activityId"))] = a
                except Exception:
                    pass
            try:
                custom_map = me.custom_track_map()
            except Exception:
                custom_map = {}
            if gpx.exists():
                for f in gpx.glob("*.gpx"):
                    aid = f.stem
                    c = custom_map.get(aid)
                    if c:
                        items.append({
                            "id": aid, "gpx": f"/data/gpx/{f.name}", "svg": None,
                            "date": c.get("date") or "", "time": c.get("time") or "",
                            "name": c.get("name") or "自定义轨迹",
                            "place": c.get("place") or "",
                            "distance_km": c.get("distance_km"),
                            "elevation": None, "descent": None,
                            "duration_min": c.get("duration_min"),
                            "pace": c.get("pace"), "avg_hr": None,
                            "group": "road", "garmin_type": "custom",
                            "custom": True,
                            "direction": c.get("direction") or "",
                        })
                        continue
                    a = meta.get(aid) or {}
                    elev = a.get("elevationGain")
                    try:
                        elev = float(elev) if elev is not None else None
                    except Exception:
                        elev = None
                    loss = a.get("elevationLoss")
                    try:
                        loss = float(loss) if loss is not None else None
                    except Exception:
                        loss = None
                    dist = a.get("distance")
                    dur = a.get("duration")
                    pace_txt = None
                    if isinstance(dist, (int, float)) and isinstance(dur, (int, float)) and dist > 0 and dur > 0:
                        psec = int(round(dur / (dist / 1000.0)))
                        pace_txt = f"{psec // 60}'{psec % 60:02d}\"/km"
                    # 双阈值口径：上升和下降都 <75m 记路跑；上升或下降任一 ≥75m 记越野（纯下坡也算越野）
                    g75 = elev if elev is not None else 0.0
                    l75 = loss if loss is not None else 0.0
                    group = "trail" if (g75 >= 75 or l75 >= 75) else "road"
                    items.append({
                        "id": aid, "gpx": f"/data/gpx/{f.name}",
                        "svg": (f"/data/tracks/{aid}.svg") if (DATA / "tracks" / f"{aid}.svg").exists() else None,
                        "date": (a.get("startTimeLocal") or "")[:10],
                        "name": a.get("activityName") or "",
                        "distance_km": round(dist / 1000, 2) if isinstance(dist, (int, float)) else None,
                        "elevation": round(elev, 0) if isinstance(elev, float) else None,
                        "descent": round(loss, 0) if isinstance(loss, float) else None,
                        "duration_min": round(dur / 60, 0) if isinstance(dur, (int, float)) else None,
                        "pace": pace_txt,
                        "avg_hr": round(float(a["averageHR"])) if isinstance(a.get("averageHR"), (int, float)) else None,
                        "group": group,
                        "garmin_type": (a.get("activityType") or {}).get("typeKey") or "",
                    })
                items.sort(key=lambda x: (x.get("date") or "", x.get("id") or ""), reverse=True)
            road = sum(1 for x in items if x["group"] == "road")
            self._json(200, {"tracks": items,
                             "groups": {"road": road, "trail": len(items) - road}})
            return
        # ---------- 轨迹地图（合规口径：天地图在线代理 + OSM 路网离线包） ----------
        if p == "/api/map/config":
            self._json(200, me.tk_status())
            return
        if p == "/api/map/tile":
            q = parse_qs(u.query)
            try:
                layer = (q.get("layer") or ["vec"])[0]
                z, x, y = int((q.get("z") or ["-1"])[0]), int((q.get("x") or ["-1"])[0]), int((q.get("y") or ["-1"])[0])
                raw, ctype = me.fetch_tile(layer, z, x, y)
                self._send(200, raw, ctype, {"Cache-Control": "public, max-age=3600"})
            except me.TileRateLimited as ex:
                self._send(429, json.dumps({"error": str(ex) or "天地图密钥被限流", "code": 302010, "detail": "服务端已按 Key 池切换并限制并发/短时复用瓦片；瞬时限流通常数秒内自动恢复，若全部 Key 持续被限流请稍后重试或添加新 Key"}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", {"Retry-After": "10"})
            except me.TileKeyInvalid as ex:
                self._send(403, json.dumps({"error": str(ex), "detail": "密钥无效或未授权，请检查或添加新 Key"}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
            except ValueError as ex:
                self._json(400, {"error": str(ex)})
            except Exception:
                self._send(502, b"")
            return
        if p == "/api/map/dem":
            q = parse_qs(u.query)
            try:
                z, x, y = int((q.get("z") or ["-1"])[0]), int((q.get("x") or ["-1"])[0]), int((q.get("y") or ["-1"])[0])
                raw = me.fetch_dem_tile(z, x, y)
                self._send(200, raw, "image/png", {"Cache-Control": "public, max-age=86400"})
            except ValueError as ex:
                self._json(400, {"error": str(ex)})
            except FileNotFoundError as ex:
                self._json(404, {"error": str(ex)})
            except Exception:
                self._send(502, b"")
            return
        if p == "/api/map/track":
            tid = (parse_qs(u.query).get("id") or [""])[0]
            try:
                self._json(200, me.track_geojson(tid))
            except (ValueError, FileNotFoundError) as ex:
                self._json(400, {"error": str(ex)})
            return
        if p == "/api/map/areas":
            self._json(200, {"areas": me.area_list(), "attribution": me.ATTRIBUTION_OSM})
            return
        if p == "/api/map/groups":
            self._json(200, {"groups": me.group_list()})
            return
        if p == "/api/map/area":
            aid = (parse_qs(u.query).get("id") or [""])[0]
            try:
                self._json(200, me.area_get(aid))
            except (ValueError, FileNotFoundError) as ex:
                self._json(400, {"error": str(ex)})
            return
        if p.startswith("/data/"):
            rel = p[len("/data/"):]
            if any(seg.startswith(".") for seg in rel.split("/")):
                self._send(404, b"")
                return
            f = DATA / rel
            if f.exists() and f.is_file() and (DATA.resolve() in f.resolve().parents):
                ctype = "application/gpx+xml" if f.suffix == ".gpx" else (
                    "image/svg+xml" if f.suffix == ".svg" else "application/octet-stream")
                raw = f.read_bytes()
                if f.suffix.lower() == ".svg" and rel.startswith("tracks/"):
                    qs = parse_qs(urlparse(self.path).query)
                    tid = (qs.get("theme") or [None])[0]
                    if tid not in th.by_id():
                        tid = th.current_id()
                    raw = th.recolor_svg(raw.decode("utf-8"), tid).encode("utf-8")
                self._send(200, raw, ctype)
            else:
                self._send(404, b"")
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):
        p = urlparse(self.path).path
        body = self._body()
        try:
            if p == "/api/sample":
                if str(body.get("action") or "") == "clear":
                    n = sd.clear_sample(DATA)
                    self._json(200, {"ok": True, "removed": n, "sample_mode": sd.is_sample_mode(DATA)})
                else:
                    self._json(400, {"error": "unknown action"})
                return
            if p == "/api/setup/config":
                provider = str(body.get("provider") or "auto").strip().lower()
                ep = str(body.get("endpoint") or "").strip()
                pk = str(body.get("publishableKey") or "").strip()
                ak = str(body.get("apiKey") or "").strip()
                model = str(body.get("model") or "auto").strip() or "auto"
                if provider not in ("auto", "openai-compatible", "workbuddy-cloud"):
                    self._json(400, {"error": "provider 无效"})
                    return
                if not (ep.startswith("https://") or ep.startswith("http://")):
                    self._json(400, {"error": "endpoint 应以 http:// 或 https:// 开头"})
                    return
                probe = {"provider": provider, "endpoint": ep, "publishableKey": pk}
                if llm_client.provider_of(probe) == "workbuddy-cloud" and not pk:
                    self._json(400, {"error": "WorkBuddy 云服务需要填写 publishableKey"})
                    return
                if "api.deepseek.com" in ep and ak and not ak.startswith("sk-"):
                    self._json(400, {"error": "DeepSeek API Key 应以 sk- 开头；带连字符的 UUID 不是 API Key，请到 platform.deepseek.com/api_keys 创建"})
                    return
                cfg = {"provider": provider, "endpoint": ep, "publishableKey": pk,
                       "apiKey": ak, "model": model, "temperature": 0.6,
                       "_comment": "本机私有配置，已由 .gitignore 排除，请勿提交到任何仓库。"}
                llm_client.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                self._json(200, {"ok": True, "configured": llm_client.configured(),
                                 "provider_detected": llm_client.provider_of(cfg)})
                return
            if p == "/api/setup/garmin":
                key = str(body.get("apiKey") or "").strip()
                if not key:
                    self._json(400, {"error": "请填写佳明 Personal API Key"})
                    return
                import garmin_client as gc
                gc.CFG.mkdir(parents=True, exist_ok=True)
                gc.KEY_FILE.write_text(key + "\n", encoding="utf-8")
                try:
                    gc.TOKEN_CACHE.unlink()
                except FileNotFoundError:
                    pass
                self._json(200, {"ok": True, "configured": gsync.credentials_configured(),
                                 "path": str(gc.KEY_FILE)})
                return
            if p == "/api/theme":
                tid = str(body.get("id") or "")
                if th.set_current(tid):
                    self._json(200, {"ok": True, "id": tid})
                else:
                    self._json(400, {"error": "unknown theme"})
                return
            if p == "/api/tracks/custom":
                rec = me.custom_track_create(body)
                self._json(200, {"ok": True, "track": rec})
                return
            if p == "/api/tracks/custom/delete":
                me.custom_track_delete(str(body.get("id") or ""))
                self._json(200, {"ok": True})
                return
            if p == "/api/map/config":
                if body.get("action") == "clear":
                    me.clear_tk()
                else:
                    me.set_tk(str(body.get("tk") or ""))
                self._json(200, me.tk_status())
                return
            if p == "/api/map/area":
                res = me.area_create(body.get("bbox"), str(body.get("name") or ""))
                self._json(200, res)
                return
            if p == "/api/map/area/import":
                res = me.area_import(body.get("geojson"), str(body.get("name") or "本地路网"), body.get("bbox"))
                self._json(200, res)
                return
            if p == "/api/map/area/delete":
                me.area_delete(str(body.get("id") or ""))
                self._json(200, {"ok": True})
                return
            if p == "/api/map/area/rename":
                res = me.area_rename(str(body.get("id") or ""), str(body.get("name") or ""))
                self._json(200, res)
                return
            if p == "/api/map/groups":
                if str(body.get("action") or "save") == "delete":
                    me.group_delete(str(body.get("id") or ""))
                    self._json(200, {"ok": True})
                    return
                res = me.group_save(str(body.get("id") or "").strip() or None,
                                    str(body.get("name") or ""), body.get("tracks"))
                self._json(200, {"ok": True, "group": res["group"]})
                return
            if p == "/api/review":
                key = str(body.get("key") or "").strip()
                if not key or len(key) > 100:
                    raise ValueError("评价标识无效")
                f = DATA / "reviews.json"
                data = {}
                if f.exists():
                    try:
                        d = json.loads(f.read_text(encoding="utf-8"))
                        data = d if isinstance(d, dict) else {}
                    except Exception:
                        pass
                items = _review_items(data, key)
                action = str(body.get("action") or "add")
                updated = datetime.now(BJ).isoformat(timespec="seconds")
                if action == "add":
                    text = str(body.get("text") or "").strip()[:5000]
                    date = str(body.get("date") or "").strip()[:10]
                    if not text:
                        raise ValueError("评价内容不能为空")
                    if not date:
                        date = datetime.now(BJ).strftime("%Y-%m-%d")
                    items.append({"date": date, "text": text, "updated_at": updated})
                elif action == "delete":
                    idx = body.get("index")
                    if isinstance(idx, int) and 0 <= idx < len(items):
                        items.pop(idx)
                elif action == "update":
                    idx = body.get("index")
                    text = str(body.get("text") or "").strip()[:5000]
                    date = str(body.get("date") or "").strip()[:10]
                    if isinstance(idx, int) and 0 <= idx < len(items):
                        if text:
                            items[idx]["text"] = text
                        if date:
                            items[idx]["date"] = date
                        items[idx]["updated_at"] = updated
                else:
                    raise ValueError("无效的评价操作")
                data[key] = {"items": items}
                f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                self._json(200, {"ok": True, "key": key, "items": items, "updated_at": updated})
                return
            if p == "/api/pace":
                if body.get("action") == "reset":
                    pce.clear_override()
                    self._json(200, {"ok": True, "effective": pce.effective()})
                    return
                easy, tempo = body.get("easy"), body.get("tempo")
                if easy in (None, "") or tempo in (None, ""):
                    raise ValueError("请选择 easy 和 tempo 配速")
                pce.save_override(easy, tempo, body.get("note", ""),
                                  vo2_sec=body.get("vo2"), rep_sec=body.get("rep"), speed_sec=body.get("speed"))
                self._json(200, {"ok": True, "effective": pce.effective()})
                return
            if p == "/api/garmin/export":
                plans = body.get("plans") if isinstance(body.get("plans"), list) else None
                res = fe.export_all(plans)
                self._json(200, res)
                return
            if p == "/api/sync/garmin":
                res = gsync.sync()
                self._json(200, res)
                return
            if p == "/api/plan/generate":
                # 与「按调整重排」共用一套规则：本周天数、备注、跳过星期、固定活动、逐日改动
                plan = self._adjust(body)
                self._json(200, {"ok": True, "plan": plan})
                return
            if p == "/api/plan/save":
                plan = pe.get_plan()
                if not isinstance(plan, dict) or not plan.get("days"):
                    raise RuntimeError("尚无当前计划，无法保存")
                saved_at = datetime.now(BJ).isoformat(timespec="seconds")
                entry, replaced = ws.save_plan(plan, saved_at=saved_at)
                plan["saved_at"] = saved_at
                ws.stamp_plan(plan)
                pe.PLAN_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "replaced": replaced, "saved_at": saved_at,
                                 "week_key": entry["week_key"], "week_year": entry["week_year"],
                                 "week_no": entry["week_no"], "week_start": entry["week_start"],
                                 "week_end": entry["week_end"], "plan": plan})
                return
            if p == "/api/plan/delete_week":
                # 删除某周已保存的计划留档（只删 week_plans.json 条目，不动评价/RPE/活动/当前计划）
                week = str(body.get("week") or body.get("week_key") or "").strip()
                if not week:
                    raise RuntimeError("缺少周次参数 week")
                entry = ws.delete_week(week)
                if entry is None:
                    raise RuntimeError(f"该周没有已保存的计划留档：{week}")
                # 若该留档来自目标计划「保存为当周计划」，同步清掉目标计划缓存里的保存标记
                gk = str(entry.get("goal_week_key") or "")
                if gk:
                    try:
                        raw = pe.load_json(pe.GOAL_FILE, None)
                        ent = (raw.get("weeks") or {}).get(gk) if isinstance(raw, dict) else None
                        if isinstance(ent, dict) and ent.pop("saved_at", None) is not None:
                            pe.GOAL_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
                    except Exception:
                        pass
                self._json(200, {"ok": True, "week_key": entry.get("week_key", week),
                                 "week_year": entry.get("week_year"), "week_no": entry.get("week_no"),
                                 "week_start": entry.get("week_start"), "week_end": entry.get("week_end"),
                                 "origin": entry.get("origin", "regular")})
                return
            if p == "/api/plan/load":
                # 回到计划：week_key="default" 重新生成默认计划；否则加载已保存的某周计划并对齐到本周
                week_key = str(body.get("week_key") or "default").strip()
                if week_key in ("", "default"):
                    plan = pe.generate_plan(4)
                    self._json(200, {"ok": True, "plan": plan, "mode": "default"})
                    return
                entry = ws.get_week(week_key)
                if not entry:
                    raise RuntimeError("未找到该周已保存的计划：" + week_key)
                today = datetime.now(BJ).date()
                target_monday = ws.monday_of(today)
                plan = ws.load_plan_for_week(entry, target_monday)
                pe._mark_past_days(plan.get("days") or [], today)
                try:
                    racee.apply_day_rules(plan.get("days") or [], pce.effective())
                except Exception:
                    pass
                pe._mark_past_days(plan.get("days") or [], today)
                plan["loaded_at"] = datetime.now(BJ).isoformat(timespec="seconds")
                ws.stamp_plan(plan, target_monday)
                pe.PLAN_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "plan": plan, "mode": "saved",
                                 "loaded_from": plan.get("loaded_from"), "week": ws.week_info(target_monday)})
                return
            if p == "/api/goal/clear":
                removed = pe.clear_goal_plan()
                self._json(200, {"ok": True, "removed": removed, "version": self._version(pe.GOAL_FILE)})
                return
            if p == "/api/goal/generate":
                dpw = int(body.get("days_per_week") or 4)
                dpw = max(1, min(7, dpw))
                plan = pe.generate_goal_plan(body.get("goal", ""), body.get("goal_date", ""), dpw,
                                             start_date=body.get("start_date"), cutoff=body.get("cutoff"),
                                             start_cycle=body.get("start_cycle"), start_week=body.get("start_week"),
                                             resume_note=body.get("resume_note") or "")
                self._json(200, {"ok": True, "plan": plan})
                return
            if p == "/api/goal/week/generate":
                # 为长期目标计划的某一周生成详细课表（缓存进 goal_plan.weeks）
                week = body.get("week") or body.get("week_key")
                plan, st = pe.generate_goal_week(week, force=bool(body.get("force")))
                self._json(200, {"ok": True, "plan": plan, "week_state": st})
                return
            if p == "/api/goal/save_week":
                # 把目标计划中当前查看的那一周课表保存为「当周计划」（写入 week_plans.json → 历史计划可查）
                week = body.get("week") or body.get("week_key")
                plan = pe.get_goal_plan()
                if not isinstance(plan, dict):
                    raise RuntimeError("尚未生成目标训练计划")
                st = pe.goal_week_state(plan, week)
                if not st.get("in_range"):
                    raise RuntimeError(f"该周不在目标计划范围内（计划共 {st.get('total_weeks')} 周）")
                if not st.get("days"):
                    raise RuntimeError("该周尚未生成详细课表：请先点「生成本周详细课表」再保存")
                import copy as _copy
                wp = _copy.deepcopy(plan)
                wp["days"] = _copy.deepcopy(st["days"])
                for k in ("weeks", "weekly_plan", "resume", "resume_note", "current_week", "overview"):
                    wp.pop(k, None)
                wp["plan_scope"] = "目标周"
                wp["cycle"] = st["cycle"]
                wp["cycle_phase"] = st["cycle_phase"]
                wp["week_abs"] = st["abs_week"]
                wp["week_in_cycle"] = st["week_in_cycle"]
                wp["cycle_week_total"] = st["cycle_week_total"]
                saved_at = datetime.now(BJ).isoformat(timespec="seconds")
                entry, replaced = ws.save_plan(wp, saved_at=saved_at, extra={
                    "origin": "goal", "review_key": f"goal:{st['week_start']}",
                    "cycle": st["cycle"], "cycle_phase": st["cycle_phase"],
                    "week_abs": st["abs_week"], "week_in_cycle": st["week_in_cycle"],
                    "cycle_week_total": st["cycle_week_total"], "goal_week_key": st["week_key"],
                })
                # 在目标计划缓存里记下该周的保存时间（仅保存标记）
                try:
                    raw = pe.load_json(pe.GOAL_FILE, None)
                    if isinstance(raw, dict):
                        ent = (raw.get("weeks") or {}).get(st["week_key"])
                        if isinstance(ent, dict):
                            ent["saved_at"] = saved_at
                            pe.GOAL_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
                self._json(200, {"ok": True, "replaced": replaced, "saved_at": saved_at,
                                 "week_key": entry["week_key"], "week_year": entry["week_year"],
                                 "week_no": entry["week_no"], "week_start": st["week_start"],
                                 "week_end": st["week_end"]})
                return
            if p == "/api/cycle/settings":
                C = int(body.get("cycle_length") or 31)
                P = int(body.get("period_length") or 7)
                if not (18 <= C <= 60) or not (1 <= P <= 15) or P >= C:
                    raise RuntimeError("周期/经期长度参数不合理")
                data = ce.load()
                data["settings"] = {"cycle_length": C, "period_length": P}
                ce.save(data)
                self._json(200, {"ok": True})
                return
            if p == "/api/cycle/periods":
                action = body.get("action", "add")
                data = ce.load()
                if action == "add":
                    st, en = body.get("start"), body.get("end")
                    date.fromisoformat(st); date.fromisoformat(en)
                    if en < st:
                        raise RuntimeError("结束日期早于开始日期")
                    data.setdefault("periods", []).append({"start": st, "end": en})
                    data["periods"].sort(key=lambda x: x["start"])
                elif action == "delete":
                    st = body.get("start")
                    data["periods"] = [x for x in data.get("periods", []) if x.get("start") != st]
                elif action == "mark_start":
                    res = ce.mark_period_start(str(body.get("start") or "")[:10])
                    self._json(200, res)
                    return
                elif action == "mark_end":
                    res = ce.mark_period_end(str(body.get("end") or "")[:10])
                    self._json(200, res)
                    return
                else:
                    raise RuntimeError("无效的经期操作")
                ce.save(data)
                self._json(200, {"ok": True})
                return
            if p == "/api/plan/restore":
                # 恢复默认=用当前数据重新生成（等价于 generate）
                dpw = int(body.get("days_per_week") or 4)
                plan = pe.generate_plan(max(1, min(7, dpw)))
                self._json(200, {"ok": True, "plan": plan})
                return
            if p == "/api/plan/adjust":
                plan = self._adjust(body)
                self._json(200, {"ok": True, "plan": plan})
                return
            if p == "/api/body":
                cur = be.load_body()
                for k in ("age", "hr_max_method", "hr_max_manual", "note"):
                    if k in body:
                        cur[k] = body[k]
                if "resting_hr" in body:
                    cur["resting_hr"] = float(body["resting_hr"])
                    # 前端保存时带回口径：仅当仍为「近 28 天均值」时保持自动，否则记为手动（同步不再覆盖）
                    if body.get("resting_hr_source") == "garmin_28d_mean":
                        cur["resting_hr_source"] = "garmin_28d_mean"
                    else:
                        cur["resting_hr_source"] = "manual"
                        cur["resting_hr_manual_at"] = datetime.now(BJ).isoformat(timespec="seconds")
                zp = body.get("zone_pct") or {}
                if isinstance(zp, dict):
                    for z, pair in zp.items():
                        if z in cur.get("zone_pct", {}) and isinstance(pair, list) and len(pair) == 2:
                            lo, hi = float(pair[0]), float(pair[1])
                            if 0 < lo < hi <= 1:
                                cur["zone_pct"][z] = [lo, hi]
                be.save_body(cur)
                self._json(200, {"ok": True, "zones": be.compute_zones(cur)})
                return
            if p == "/api/shoes":
                name = (body.get("name") or "").strip()
                if not name:
                    raise RuntimeError("请填写鞋款名称")
                item = be.add_shoe(body.get("category", "road"), name, body.get("note", ""))
                be.generate_shoe_background(item["id"])
                self._json(200, {"ok": True, "shoe": item})
                return
            if p == "/api/shoes/refresh":
                sid = body.get("id")
                be.update_shoe(sid, status="pending", error=None)
                be.generate_shoe_background(sid)
                self._json(200, {"ok": True})
                return
            if p == "/api/shoes/delete":
                be.delete_shoe(body.get("id"))
                self._json(200, {"ok": True})
                return
            if p == "/api/rpe":
                entry = body.get("entry") or body
                rpe = pe.add_rpe(entry, old_date=body.get("old_date"))
                self._json(200, {"ok": True, "rpe": rpe})
                return
            if p == "/api/rpe/delete":
                day = body.get("date")
                if not day:
                    raise RuntimeError("缺少日期")
                rpe = pe.delete_rpe(day)
                self._json(200, {"ok": True, "rpe": rpe})
                return
            if p == "/api/races":
                action = str(body.get("action") or "add")
                if action == "add":
                    races, item = racee.add(body)
                    self._json(200, {"ok": True, "races": races, "item": item})
                elif action == "update":
                    races = racee.update(str(body.get("id") or ""), body)
                    self._json(200, {"ok": True, "races": races})
                elif action == "delete":
                    races = racee.delete(str(body.get("id") or ""))
                    self._json(200, {"ok": True, "races": races})
                else:
                    raise RuntimeError("无效的比赛操作")
                return
            self._json(404, {"error": "not found"})
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _adjust(self, body):
        """按调整申请重排计划：可用时长/跳过某天/跳过星期/固定活动星期/备注。"""
        cur = pe.get_plan() or {}
        changes = body.get("changes") or []
        note = str(body.get("note") or "")[:500]
        dpw = int(body.get("days_per_week") or cur.get("days_per_week") or 4)
        dpw = max(1, min(7, dpw))
        today_date = datetime.now(BJ).date()
        raw_start = pe._parse_start(body.get("start_date")) if body.get("start_date") else None
        if raw_start is None:
            days0 = cur.get("days") or []
            anchor = None
            if days0 and isinstance(days0[0], dict) and days0[0].get("date"):
                anchor = pe._parse_start(days0[0]["date"])
            raw_start = anchor or today_date
        # 常规计划固定按自然周（周一–周日）排期：任何起点都对齐到该周周一；
        # cutoff 默认为今天（RPE 重排传 start_date=明天 时，今天及以前算已过，从明天起排）
        start_obj, cutoff = pe.generation_window(raw_start, body.get("cutoff"))
        start_date = start_obj.isoformat()
        cutoff_iso = cutoff.isoformat()
        wd_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        def _wds(key):
            out = []
            for x in (body.get(key) or []):
                try:
                    v = int(x)
                    if 0 <= v <= 6 and v not in out:
                        out.append(v)
                except Exception:
                    pass
            return sorted(out)
        skip = _wds("skip_weekdays")
        groups = []
        raw_groups = body.get("fixed_activities")
        if isinstance(raw_groups, list):
            for g in raw_groups:
                if not isinstance(g, dict):
                    continue
                wds = []
                for x in (g.get("weekdays") or []):
                    try:
                        v = int(x)
                        if 0 <= v <= 6 and v not in wds:
                            wds.append(v)
                    except Exception:
                        pass
                if not wds:
                    continue
                nm = (str(g.get("name") or "固定活动").strip()[:30] or "固定活动")
                short = nm.replace("队伍", "", 1).replace("（", "，", 1).replace("）", "")
                groups.append({"group": str(g.get("group") or "custom"),
                               "name": nm, "short": short,
                               "weekdays": sorted(wds)})
        else:
            # 单行「队训」勾选：周末(周六/周日)=外训，其余=内训，名称自动标注
            fixed = _wds("fixed_weekdays")
            inner = [w for w in fixed if w < 5]
            outer = [w for w in fixed if w >= 5]
            if inner:
                groups.append({"group": "inner", "name": "队伍内训（跑步能力/室内核心）", "short": "内训，跑步能力/室内核心", "weekdays": inner})
            if outer:
                groups.append({"group": "outer", "name": "队伍外训（定向越野）", "short": "外训，定向越野", "weekdays": outer})
        seen = set()
        for g in groups:
            for wd in g["weekdays"]:
                if wd in seen:
                    raise RuntimeError("同一星期被多个固定活动占用：" + wd_cn[wd])
                seen.add(wd)
        both = set(skip) & seen
        if both:
            raise RuntimeError("同一星期不能既跳过又安排固定活动：" + "、".join(wd_cn[x] for x in sorted(both)))
        # 只有休息日/比赛日从训练池里扣除；队训不占训练次数、也不占用日期，
        # 即除休息日外的其余日期（含队训日）都可安排训练。
        race_dates = racee.dates_in(start_obj, 7)
        blocked_days = 0
        past_blocked = 0
        for i in range(7):
            dd = start_obj + timedelta(days=i)
            if dd < cutoff:
                blocked_days += 1
                past_blocked += 1
            elif dd.weekday() in set(skip) or dd.isoformat() in race_dates:
                blocked_days += 1
        if 7 - blocked_days < dpw:
            parts = []
            if past_blocked:
                parts.append(f"已过日期 {past_blocked} 天")
            if blocked_days - past_blocked:
                parts.append(f"休息日/比赛日 {blocked_days - past_blocked} 天")
            raise RuntimeError(
                f"本周可训练 {dpw} 天，但{'、'.join(parts)}占用了 {blocked_days} 天，剩余 {7 - blocked_days} 天不足，请调整")
        bits = []
        if skip:
            bits.append("【跳过星期（硬约束）】" + "、".join(wd_cn[x] for x in skip) +
                        "：这些日期必须休息（session=null, strength=[]），不安排任何训练。")
        for g in groups:
            short = g.get("short") or g["name"].replace("队伍","",1).replace("（","，",1).replace("）","")
            bits.append(f"【队训标注 · {g['name']}】" + "、".join(wd_cn[x] for x in g["weekdays"]) +
                        "：这些日期照常排训练（session 正常填写、计入本周 N 天训练次数），仅需在 focus 或 rationale 里标注当天有队训"
                        f"。标注格式统一为「周X有队训（{short}）」，不要括号套括号、不要重复队伍二字。"
                        "队训不占额外训练次数、也不锁定日期——除去休息日外，本周 N 天训练就排在这其余日期里（含队训日）。")
        if note:
            bits.append("【学员备注】" + note)
        extra = "\n".join(bits)
        # 重新生成（自然周周一–周日 + cutoff；不再自动写历史备份）
        plan = pe.generate_plan(dpw, start_date=start_date, extra_context=extra, cutoff=cutoff_iso)
        # 逐日可用时长/跳过（对生成结果生效）
        for ch in changes:
            day = ch.get("date")
            for d in plan.get("days", []):
                if d.get("date") != day:
                    continue
                if d.get("race") or d.get("past"):
                    continue  # 比赛日由比赛规则锁定；已过日期不参与改动
                if "available_min" in ch and isinstance(d.get("session"), dict):
                    k = d.get("race_countdown")
                    try:
                        k = int(k) if k is not None else None
                    except Exception:
                        k = None
                    if k is not None and k <= 2:
                        pass  # 赛前 1–2 天保持减量后的短轻松跑，不被可用时长改回长课
                    else:
                        avail = max(0, int(ch["available_min"]))
                        d["session"]["total_min"] = avail
                        segs = d["session"].get("segments", [])
                        if segs and segs[0].get("phase") == "warmup":
                            segs[0]["min"] = min(5, avail)
                        if segs and segs[-1].get("phase") == "cooldown":
                            segs[-1]["min"] = 3 if avail > 8 else 0
                        main = [s for s in segs if s.get("phase") == "main"]
                        if main:
                            main[0]["min"] = max(1, avail - sum(float(s.get("min") or 0) for s in segs if s is not main[0]))
                if ch.get("skip"):
                    d.update({"session": None, "strength": [], "focus": "休息", "track": "无",
                              "external": False, "external_name": ""})
        plan = pe.apply_weekday_rules(plan, skip, groups)
        # 周日规则清空后若训练天数不足（如跳过星期与已生成训练日重叠），按剩余可排日期补足到 N 天
        pe._ensure_training_days(plan, dpw, skip)
        plan["adjust_note"] = note
        plan["adjusted_at"] = datetime.now(BJ).isoformat()
        ws.stamp_plan(plan, start_obj, reset_flags=True)
        pe.PLAN_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        return plan


class QuietHTTPServer(ThreadingHTTPServer):
    """客户端提前断连（ConnectionError 家族）不打印回溯；其余异常照常输出，便于排障。"""
    daemon_threads = True

    def handle_error(self, request, client_address):
        et = sys.exc_info()[0]
        if et is not None and issubclass(et, (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main():
    # pythonw 无控制台窗口启动时 sys.stdout/stderr 为 None，指向空设备避免打印报错
    if sys.stdout is None or sys.stderr is None:
        _null = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = _null
        if sys.stderr is None:
            sys.stderr = _null
    # 首次启动（data/ 为空且未初始化）时写入合成示例数据，避免空白工作台
    try:
        sd.init_if_empty(DATA)
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    args = ap.parse_args()
    srv = QuietHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"步衡本地服务已启动: http://127.0.0.1:{args.port}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已停止")
        srv.shutdown()


if __name__ == "__main__":
    # pythonw 启动时 stderr 可能被丢弃：未捕获异常追加写入 logs/server.err，便于事后排障
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        import time
        import traceback
        try:
            log_dir = Path(__file__).resolve().parent.parent / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with open(log_dir / "server.err", "a", encoding="utf-8") as f:
                f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] 服务进程异常退出\n")
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
