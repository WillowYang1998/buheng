# -*- coding: utf-8 -*-
"""佳明手表 → 本机增量同步：活动 / 轨迹 / 训练总览 / 身体状态（静息心率）。

由 server.py 的 POST /api/sync/garmin 调用，也可命令行单独运行：
  python -B garmin_sync.py

流程：
  1. 拉取全部活动，与本机 data/activities/全部活动.json 比对，找出新增活动；
  2. 对新增且符合轨迹条件的活动（仅跑步/路跑/越野跑，距离 >500m、近一年）：
     下载 FIT（已有则复用）→ 解析 → 写 data/gpx/<id>.gpx 与 data/tracks/<id>.svg；
  3. 合并活动列表后调用 fetch_overview.main(acts=...) 重算 训练总览.md / 配速基准.json；
  4. 拉取近 90 天佳明日汇总与近 30 天睡眠汇总，合并进 data/body_daily.json；
     首次（或跨年后）自动回填「去年 1 月 1 日 → 今天」的日汇总与睡眠汇总，供月度回溯与年度总览；
     若 body.json 的静息心率不是手动口径，则更新为近 28 天均值。
一张活动都拿不到时视为失败（凭据失效或网络异常），不覆盖本机数据。
凭据只从项目目录内 config/garmin 读取（已被 .gitignore 排除），绝不打印、不写日志。
"""
from __future__ import annotations

import io
import json
import sys
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import body_engine as be
import export_tracks as et
import fetch_overview as fo
import garmin_client as gc

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ACT_FILE = DATA / "activities" / "全部活动.json"
DAILY_FILE = DATA / "body_daily.json"
STATUS_FILE = DATA / "sync_status.json"
LOG_FILE = ROOT / "logs" / "sync.log"
BJ = timezone(timedelta(hours=8))
_LOCK = threading.Lock()
RHR_WINDOW_DAYS = 28
DAILY_FETCH_DAYS = 90
SLEEP_FETCH_DAYS = 30      # 睡眠汇总接口单次最多约 30 天
SLEEP_FETCH_CHUNK = 30     # 历史回填：睡眠按 30 天一段
DAILY_BACKFILL_CHUNK = 365


def credentials_configured() -> bool:
    return bool(gc.KEY_FILE.exists())


def _log(msg: str):
    """同步排障日志（只记步骤与耗时/错误，绝不记凭据）。"""
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _load_activities() -> list:
    d = _read_json(ACT_FILE, [])
    return d if isinstance(d, list) else []


def _norm_day(s: dict) -> tuple[str, dict] | None:
    """把佳明 dailysummaries 的一条记录压成身体趋势用的精简结构。"""
    date = str(s.get("calendarDate") or "")[:10]
    if len(date) != 10:
        return None
    hr = s.get("heartRate") or {}
    stress = s.get("stress") or {}
    bb = s.get("bodyBattery") or {}
    rec = {
        "resting_hr": hr.get("restingValue"),
        "hr_min": hr.get("minValue"),
        "hr_max": hr.get("maxValue"),
        "stress_avg": stress.get("avgLevel"),
        "body_battery_min": bb.get("minValue"),
        "body_battery_max": bb.get("maxValue"),
        "body_battery_latest": bb.get("latestValue"),
    }
    rec = {k: v for k, v in rec.items() if isinstance(v, (int, float))}
    return (date, rec) if rec else None


def _rhr_series(days: dict, today) -> tuple[list, list, str]:
    """返回（窗口内序列 [(date, rhr)], 近 28 天数值, 窗口起始日）。"""
    start = today - timedelta(days=RHR_WINDOW_DAYS - 1)
    series = []
    for k in sorted(days):
        if k < start.isoformat() or k > today.isoformat():
            continue
        v = (days.get(k) or {}).get("resting_hr")
        if isinstance(v, (int, float)):
            series.append((k, v))
    return series, [v for _, v in series], start.isoformat()


def _norm_sleep(s: dict) -> tuple[str, dict] | None:
    """把佳明睡眠汇总压成精简结构：总时长与分期（分钟）+ 入睡/醒来的本地墙钟分钟数。

    注意 sleep*TimestampLocal 是「本地墙钟按 UTC 编码」的毫秒值，必须按 UTC 解码；
    直接按本地时区解码会多加 8 小时。
    """
    date = str(s.get("calendarDate") or "")[:10]
    if len(date) != 10:
        return None
    def mins(key):
        v = s.get(key)
        return int(round(float(v) / 60.0)) if isinstance(v, (int, float)) else None
    total = mins("sleepTimeSeconds")
    if not total or total <= 0:
        return None
    sm, em = s.get("sleepStartTimestampLocal"), s.get("sleepEndTimestampLocal")
    if not (isinstance(sm, (int, float)) and isinstance(em, (int, float)) and sm > 0 and em > 0):
        return None
    st = datetime.fromtimestamp(sm / 1000.0, timezone.utc)
    et = datetime.fromtimestamp(em / 1000.0, timezone.utc)
    rec = {
        "sleep_total_min": total,
        "sleep_deep_min": mins("deepSleepSeconds") or 0,
        "sleep_light_min": mins("lightSleepSeconds") or 0,
        "sleep_rem_min": mins("remSleepSeconds") or 0,
        "sleep_awake_min": mins("awakeSleepSeconds") or 0,
        "sleep_start_min": st.hour * 60 + st.minute,
        "sleep_end_min": et.hour * 60 + et.minute,
    }
    if rec["sleep_end_min"] <= rec["sleep_start_min"]:
        # 跨零点（如 23:30 → 07:00）：醒来记为次日，超过 1440
        rec["sleep_end_min"] += 1440
    return date, rec


def _sleep_series(days: dict, today) -> list:
    start = today - timedelta(days=RHR_WINDOW_DAYS - 1)
    out = []
    for k in sorted(days):
        if k < start.isoformat() or k > today.isoformat():
            continue
        d = days.get(k) or {}
        if not isinstance(d.get("sleep_total_min"), (int, float)):
            continue
        if not isinstance(d.get("sleep_start_min"), (int, float)) or not isinstance(d.get("sleep_end_min"), (int, float)):
            continue
        out.append({
            "date": k,
            "total_min": d["sleep_total_min"],
            "deep_min": d.get("sleep_deep_min") or 0,
            "light_min": d.get("sleep_light_min") or 0,
            "rem_min": d.get("sleep_rem_min") or 0,
            "awake_min": d.get("sleep_awake_min") or 0,
            "start_min": d["sleep_start_min"],
            "end_min": d["sleep_end_min"],
        })
    return out


def sleep_view() -> dict:
    """给前端画近 28 天睡眠时长/分期用的视图。"""
    state = _read_json(DAILY_FILE, {})
    days = state.get("days") if isinstance(state, dict) else {}
    days = days if isinstance(days, dict) else {}
    today = datetime.now(BJ).date()
    tr = _sleep_series(days, today)
    return {
        "trend": tr,
        "count": len(tr),
        "from": (today - timedelta(days=RHR_WINDOW_DAYS - 1)).isoformat(),
        "to": today.isoformat(),
    }


def battery_view() -> dict:
    """醒后身体电量峰值（佳明日汇总 bodyBattery highest/max）：近 28 天视图。"""
    state = _read_json(DAILY_FILE, {})
    days = state.get("days") if isinstance(state, dict) else {}
    days = days if isinstance(days, dict) else {}
    today = datetime.now(BJ).date()
    start = today - timedelta(days=RHR_WINDOW_DAYS - 1)
    tr = []
    for k in sorted(days):
        if k < start.isoformat() or k > today.isoformat():
            continue
        v = (days.get(k) or {}).get("body_battery_max")
        if isinstance(v, (int, float)):
            tr.append({"date": k, "value": v})
    vals = [x["value"] for x in tr]
    return {
        "trend": tr,
        "mean": round(sum(vals) / len(vals), 1) if vals else None,
        "count": len(vals),
        "from": start.isoformat(),
        "to": today.isoformat(),
    }


def rhr_view() -> dict:
    """给前端画近 28 天静息心率趋势用的视图。"""
    state = _read_json(DAILY_FILE, {})
    days = state.get("days") if isinstance(state, dict) else {}
    days = days if isinstance(days, dict) else {}
    today = datetime.now(BJ).date()
    series, vals, start = _rhr_series(days, today)
    return {
        "trend": [{"date": k, "resting_hr": v} for k, v in series],
        "mean": round(sum(vals) / len(vals), 1) if vals else None,
        "count": len(vals),
        "from": start,
        "to": today.isoformat(),
        "synced_at": state.get("updated_at") if isinstance(state, dict) else None,
    }


def _history_start(today):
    """历史数据保留/回填起点：去年 1 月 1 日（覆盖上一个完整自然年 + 今年）。"""
    return today.replace(year=today.year - 1, month=1, day=1)


def _fetch_history(start, today):
    """回填 [start, today] 的日汇总与睡眠汇总。

    返回 (daily_list, sleep_list, ok)。HTTP 200 但空列表视为「该段确实没有记录」，不算失败；
    只有请求失败（状态非 200/异常）才记失败，失败时下次同步会重试整段回填。
    """
    daily, sleep = [], []
    ok = True
    cur = start
    while cur <= today:
        end = min(cur + timedelta(days=DAILY_BACKFILL_CHUNK - 1), today)
        st, data, err = gc.call("/usersummary-service/v2/dailysummaries",
                                {"startDate": cur.isoformat(), "endDate": end.isoformat()}, timeout=30)
        if st == 200 and isinstance(data, dict):
            daily.extend(data.get("data") or [])
        else:
            ok = False
        cur = end + timedelta(days=1)
    cur = start
    while cur <= today:
        end = min(cur + timedelta(days=SLEEP_FETCH_CHUNK - 1), today)
        st, data, err = gc.call("/sleep-service/sleep/dailySleepSummariesByDate",
                                {"startDate": cur.isoformat(), "endDate": end.isoformat()}, timeout=25)
        if st == 200 and isinstance(data, list):
            sleep.extend(data)
        else:
            ok = False
        cur = end + timedelta(days=1)
    return daily, sleep, ok


def history_view() -> dict:
    """整段历史（去年 1 月 1 日以来）按日精简序列，供前端做月度回溯与年度总览。

    每项：d=日期，rhr=静息心率，bat=醒后身体电量峰值，sl=睡眠（t 总时长/dp 深/lt 浅/rm 快速眼动/aw 清醒/s 入睡分钟/e 醒来分钟）。
    """
    state = _read_json(DAILY_FILE, {})
    days = state.get("days") if isinstance(state, dict) else {}
    days = days if isinstance(days, dict) else {}
    today = datetime.now(BJ).date()
    out = []
    for k in sorted(days):
        if k > today.isoformat():
            continue
        rec = days.get(k) or {}
        item = {"d": k}
        if isinstance(rec.get("resting_hr"), (int, float)):
            item["rhr"] = rec["resting_hr"]
        if isinstance(rec.get("body_battery_max"), (int, float)):
            item["bat"] = rec["body_battery_max"]
        need = ("sleep_total_min", "sleep_deep_min", "sleep_light_min", "sleep_rem_min",
                "sleep_awake_min", "sleep_start_min", "sleep_end_min")
        if all(isinstance(rec.get(f), (int, float)) for f in need):
            item["sl"] = {
                "t": rec["sleep_total_min"], "dp": rec["sleep_deep_min"], "lt": rec["sleep_light_min"],
                "rm": rec["sleep_rem_min"], "aw": rec["sleep_awake_min"],
                "s": rec["sleep_start_min"], "e": rec["sleep_end_min"],
            }
        if len(item) > 1:
            out.append(item)
    return {
        "from": out[0]["d"] if out else None,
        "to": today.isoformat(),
        "days": out,
        "synced_at": state.get("updated_at") if isinstance(state, dict) else None,
    }


def last_status() -> dict:
    d = _read_json(STATUS_FILE, {})
    return d if isinstance(d, dict) else {}


def _do_sync(started: datetime) -> dict:
    t0 = time.time()
    today = started.date()
    if not credentials_configured():
        raise RuntimeError("未配置佳明凭据：缺少 config/garmin/connect-personal-api-key")
    _log("同步开始")

    # 1) 活动：远端与本地合并（远端为准，本地已有但远端暂时缺的也保留，避免误删）
    remote = gc.all_activities()
    if not remote:
        raise RuntimeError("未能从佳明取得活动列表（凭据可能失效或网络异常）")
    _log(f"活动列表 {len(remote)} 条（{time.time() - t0:.1f}s）")
    existing = _load_activities()
    existing_ids = {str(a.get("activityId")) for a in existing if a.get("activityId") is not None}
    by_id = {str(a.get("activityId")): a for a in existing if a.get("activityId") is not None}
    new_acts = []
    for a in remote:
        aid = a.get("activityId")
        if aid is None:
            continue
        if str(aid) not in existing_ids:
            new_acts.append(a)
        by_id[str(aid)] = a
    merged = sorted(by_id.values(),
                    key=lambda a: ((a.get("startTimeLocal") or ""), a.get("activityId") or 0),
                    reverse=True)

    # 2) 新增活动的 FIT → GPX + SVG（与 export_tracks 默认口径一致）
    year_ago = (today - timedelta(days=365)).isoformat()
    track_new = [a for a in new_acts
                 if (a.get("startTimeLocal") or "")[:10] >= year_ago
                 and et.typ_ok(a) and (a.get("distance") or 0) > 500]
    for d in (et.FIT_DIR, et.GPX_DIR, et.TRACK_DIR):
        d.mkdir(parents=True, exist_ok=True)
    exported = 0
    failed = []
    for a in track_new:
        aid = a["activityId"]
        name = a.get("activityName") or f"活动{aid}"
        try:
            fit_path = et.FIT_DIR / f"{aid}.fit"
            if fit_path.exists():
                fit_bytes = fit_path.read_bytes()
            else:
                blob = gc.download_activity_zip(aid)
                if not blob:
                    failed.append({"id": aid, "name": name, "reason": "FIT 下载失败"})
                    continue
                z = zipfile.ZipFile(io.BytesIO(blob))
                fn = next((i.filename for i in z.infolist() if i.filename.lower().endswith(".fit")), None)
                if not fn:
                    failed.append({"id": aid, "name": name, "reason": "压缩包内无 FIT"})
                    continue
                fit_bytes = z.read(fn)
                fit_path.write_bytes(fit_bytes)
            pts = et.parse_fit(fit_bytes)
            if not pts:
                failed.append({"id": aid, "name": name, "reason": "无 GPS 点"})
                continue
            et.to_gpx(pts, name, et.GPX_DIR / f"{aid}.gpx")
            et.to_svg(pts, f"{a.get('startTimeLocal', '')[:10]} {name}", et.TRACK_DIR / f"{aid}.svg")
            exported += 1
        except Exception as e:  # 单个轨迹失败不拖垮整次同步
            failed.append({"id": aid, "name": name, "reason": str(e)[:120]})

    _log(f"新增活动 {len(new_acts)} 条；轨迹候选 {len(track_new)} 条 → 成功 {exported} 失败 {len(failed)}（{time.time() - t0:.1f}s）")

    # 3) 日汇总只拉一次（近 90 天）：近 28 天子集给总览复用，全量并入 body_daily.json
    summaries = gc.daily_summaries((today - timedelta(days=DAILY_FETCH_DAYS)).isoformat(),
                                   today.isoformat())
    summaries28 = [s for s in summaries if isinstance(s, dict)
                   and str(s.get("calendarDate") or "") >= (today - timedelta(days=27)).isoformat()]
    # 重算总览与配速基准（同时把合并后的活动写回 全部活动.json）
    fo.main(acts=merged, today=today, summaries=summaries28)
    _log(f"总览已更新（日汇总 {len(summaries)} 天）（{time.time() - t0:.1f}s）")

    # 4) 身体状态：日汇总 + 睡眠汇总 → body_daily.json；近 28 天均值 → body.json（非手动口径时）
    warnings = []
    sleep_list = []
    try:
        sleep_list = gc.sleep_summaries((today - timedelta(days=SLEEP_FETCH_DAYS - 1)).isoformat(),
                                        today.isoformat())
    except Exception:
        sleep_list = []
    if not sleep_list:
        warnings.append("未取得睡眠汇总，睡眠时长暂未更新")
    sleep_by_day = {}
    for s in sleep_list:
        if isinstance(s, dict):
            ns = _norm_sleep(s)
            if ns:
                sleep_by_day[ns[0]] = ns[1]

    state = _read_json(DAILY_FILE, {})
    days = state.get("days") if isinstance(state, dict) else {}
    days = dict(days) if isinstance(days, dict) else {}
    hist_start = _history_start(today)
    need_backfill = not (isinstance(state, dict) and state.get("history_from") == hist_start.isoformat())
    backfilled = False
    if need_backfill and (summaries or sleep_by_day):
        t_b = time.time()
        b_daily, b_sleep, b_ok = _fetch_history(hist_start, today)
        for s in b_daily:
            if not isinstance(s, dict):
                continue
            nd = _norm_day(s)
            if nd:
                rec = dict(days.get(nd[0]) or {})
                rec.update(nd[1])
                days[nd[0]] = rec
        b_sleep_days = 0
        for s in b_sleep:
            if isinstance(s, dict):
                ns = _norm_sleep(s)
                if ns:
                    cur = dict(days.get(ns[0]) or {})
                    cur.update(ns[1])
                    days[ns[0]] = cur
                    b_sleep_days += 1
        backfilled = b_ok
        if not b_ok:
            warnings.append("历史数据回填未完全成功，下次同步会自动重试")
        _log(f"历史回填 {hist_start}~{today}：日汇总 {len(b_daily)} 条，睡眠 {b_sleep_days} 天（{time.time() - t_b:.1f}s）")
    if summaries or sleep_by_day:
        for s in summaries:
            if not isinstance(s, dict):
                continue
            nd = _norm_day(s)
            if nd:
                rec = dict(days.get(nd[0]) or {})
                rec.update(nd[1])        # 合并而非覆盖，保留已有睡眠字段
                days[nd[0]] = rec
        for k, rec in sleep_by_day.items():
            cur = dict(days.get(k) or {})
            cur.update(rec)
            days[k] = cur
        # 只保留去年度起点之后的数据（跨年后旧年份自动淘汰）
        days = {k: v for k, v in days.items() if k >= hist_start.isoformat()}
        out_state = {
            "updated_at": started.isoformat(timespec="seconds"),
            "source": "garmin_personal_api_dailysummaries+dailySleepSummariesByDate",
            "history_from": hist_start.isoformat() if (backfilled or state.get("history_from") == hist_start.isoformat()) else state.get("history_from"),
            "days": days,
        }
        _write_json(DAILY_FILE, out_state)
    else:
        warnings.append("未取得佳明日汇总，身体状态未更新")

    series, vals, _ = _rhr_series(days, today)
    mean28 = round(sum(vals) / len(vals), 1) if vals else None
    body = be.load_body()
    src = body.get("resting_hr_source") or "garmin_28d_mean"
    body_updated = False
    if mean28 is not None and src != "manual":
        body["resting_hr"] = mean28
        body["resting_hr_source"] = "garmin_28d_mean"
        body["resting_hr_synced_at"] = started.isoformat(timespec="seconds")
        be.save_body(body)
        body_updated = True

    return {
        "ok": True,
        "synced_at": started.isoformat(timespec="seconds"),
        "duration_s": round(time.time() - t0, 1),
        "new_activities": len(new_acts),
        "new_activity_items": [{
            "id": a.get("activityId"),
            "date": (a.get("startTimeLocal") or "")[:10],
            "name": a.get("activityName") or "",
            "type": (a.get("activityType") or {}).get("typeKey") or "",
        } for a in new_acts[:20]],
        "new_tracks": exported,
        "failed_tracks": failed,
        "total_activities": len(merged),
        "resting_hr": mean28,
        "rhr_days": len(vals),
        "resting_hr_source": body.get("resting_hr_source") or "garmin_28d_mean",
        "body_updated": body_updated,
        "daily_summaries": len(summaries),
        "sleep_days": len(sleep_by_day),
        "history_backfilled": backfilled,
        "history_from": hist_start.isoformat(),
        "warnings": warnings,
    }


def sync() -> dict:
    """执行一次增量同步；同一时刻只允许一个同步任务。"""
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有同步任务正在进行，请稍候")
    started = datetime.now(BJ)
    try:
        res = _do_sync(started)
    except Exception as e:
        _log(f"同步失败：{e}")
        _write_json(STATUS_FILE, {
            "ok": False,
            "synced_at": started.isoformat(timespec="seconds"),
            "error": str(e)[:300],
        })
        raise
    finally:
        _LOCK.release()
    _log(f"同步完成：新增活动 {res['new_activities']}，轨迹 {res['new_tracks']}，用时 {res['duration_s']}s")
    _write_json(STATUS_FILE, res)
    return res


if __name__ == "__main__":
    out = sync()
    print(json.dumps(out, ensure_ascii=False, indent=2))
