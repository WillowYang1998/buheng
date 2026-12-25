# -*- coding: utf-8 -*-
"""历史计划：按周汇总常规/目标计划快照、评价、RPE、实际活动与比赛。

数据来源（全部只读）：
- data/week_plans.json      已保存的周计划档案（按 ISO 周键 2026-W52 存一条，显式「保存本周计划」写入）
- data/plan.json            当前常规计划（其所在周未留档时展示）
- data/goal_plan.json       当前目标计划（若存在）
- data/reviews.json         周总结评价（key = "regular:<周一日期>" / "goal:<周一日期>"）
- data/rpe.json             RPE 反馈
- data/races.json           已报名比赛（既有未来也有历史）
- data/activities/全部活动.json  佳明实际活动（用于完成情况/日历标注）
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import race_engine as racee
import week_store as ws

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BJ = timezone(timedelta(hours=8))

PLAN_FILE = DATA / "plan.json"
GOAL_FILE = DATA / "goal_plan.json"
REVIEWS_FILE = DATA / "reviews.json"
RPE_FILE = DATA / "rpe.json"
ACT_FILE = DATA / "activities" / "全部活动.json"


def _load(p: Path, default):
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _parse(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _plan_monday(plan):
    if not isinstance(plan, dict):
        return None
    dates = []
    for d in (plan.get("days") or []):
        if isinstance(d, dict) and d.get("date"):
            dd = _parse(d.get("date"))
            if dd:
                dates.append(dd)
    if not dates:
        return None
    return monday_of(min(dates))


def week_plans():
    """按周一日期（date 对象）归集计划。

    优先级：目标计划 → 当前常规计划 → 已保存周计划（最高，显式留档的该周版本）。
    当前常规计划只代表它所在的那一周；其余历史周只有显式保存过才有记录。
    """
    out = {}
    gp = _load(GOAL_FILE, None)
    if isinstance(gp, dict):
        mon = _plan_monday(gp)
        if mon:
            out[mon] = {"plan": gp, "source": "目标", "at": gp.get("generated_at") or "",
                        "origin": "goal", "review_key": f"goal:{mon.isoformat()}"}
    cp = _load(PLAN_FILE, None)
    if isinstance(cp, dict):
        mon = _plan_monday(cp)
        if mon:
            out[mon] = {"plan": cp, "source": "当前常规", "at": cp.get("generated_at") or "",
                        "origin": "regular", "review_key": f"regular:{mon.isoformat()}"}
    for key, entry in ws.load_weeks().items():
        mon = ws.parse_date(entry.get("week_start")) or _plan_monday(entry.get("plan"))
        if not mon:
            continue
        out[mon] = {"plan": entry.get("plan") or {}, "source": "已保存",
                    "at": entry.get("saved_at") or "", "saved_at": entry.get("saved_at") or "",
                    "origin": entry.get("origin", "regular"),
                    "review_key": entry.get("review_key") or f"regular:{mon.isoformat()}",
                    "cycle": entry.get("cycle"), "cycle_phase": entry.get("cycle_phase", ""),
                    "week_in_cycle": entry.get("week_in_cycle"), "cycle_week_total": entry.get("cycle_week_total"),
                    "goal_week_key": entry.get("goal_week_key", "")}
    return out


def _activity_map():
    arr = _load(ACT_FILE, [])
    out = {}
    for a in (arr if isinstance(arr, list) else []):
        if not isinstance(a, dict):
            continue
        ds = str(a.get("startTimeLocal") or "")[:10]
        if not ds:
            continue
        try:
            dur = round(float(a.get("duration") or 0) / 60) if a.get("duration") else None
        except Exception:
            dur = None
        try:
            dist = round(float(a.get("distance") or 0) / 1000, 2) if a.get("distance") else None
        except Exception:
            dist = None
        out.setdefault(ds, []).append({
            "name": a.get("activityName") or "活动",
            "type": ((a.get("activityType") or {}).get("typeKey") or ""),
            "duration_min": dur,
            "distance_km": dist,
        })
    return out


def _review_items(data, key):
    v = data.get(key) if isinstance(data, dict) else None
    if isinstance(v, dict) and isinstance(v.get("items"), list):
        return [x for x in v["items"] if isinstance(x, dict)]
    if isinstance(v, dict) and v.get("text"):
        d = key.split(":")[-1]
        if len(d) != 10 or d[4] != "-":
            d = (v.get("updated_at") or "")[:10] or datetime.now(BJ).strftime("%Y-%m-%d")
        return [{"date": d, "text": v["text"], "updated_at": v.get("updated_at", "")}]
    return []


def view(monday: date, today: date | None = None, year: int | None = None, month: int | None = None) -> dict:
    today = today or datetime.now(BJ).date()
    mon = monday_of(monday)
    # 展示月份可独立于选中周的周一：按月翻页时保持用户所选的月份
    year, month = (year or mon.year), (month or mon.month)
    wp = week_plans()
    amap = _activity_map()
    races = racee.load()

    # 计划训练日集合
    planned_days = set()
    for info in wp.values():
        for d in (info["plan"].get("days") or []):
            if isinstance(d, dict) and d.get("date") and (d.get("session") or d.get("strength")):
                dd = _parse(d.get("date"))
                if dd:
                    planned_days.add(dd.isoformat())

    race_by_date = {}
    for r in races:
        dmap = racee.day_schedule(r)
        active = sorted(dmap)
        total = len(active)
        for i, dd in enumerate(active):
            subs = dmap.get(dd)
            race_by_date.setdefault(dd.isoformat(), []).append({
                "id": r.get("id", ""),
                "date": r.get("date", ""),
                "end_date": r.get("end_date", r.get("date", "")),
                "day_index": i + 1,
                "day_total": total,
                "subs": subs or [],
                "event": racee.day_event_label(r, subs),
                "location": r.get("location", ""),
            })

    # 网格范围：包含当月 1 号的周一 ~ 当月最后一天的周日
    first = date(year, month, 1)
    last_day = (date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1))
    grid_start = monday_of(first)
    grid_end = monday_of(last_day) + timedelta(days=6)

    flags = {}
    cur = grid_start
    while cur <= grid_end:
        iso = cur.isoformat()
        acts = amap.get(iso, [])
        planned = iso in planned_days
        flags[iso] = {
            "planned": planned,
            "activity": bool(acts),
            "trained": bool(planned or acts),
            "race": race_by_date.get(iso, []),
        }
        cur += timedelta(days=1)

    weeks = []
    cursor = grid_start
    while cursor <= grid_end:
        iso_cal = cursor.isocalendar()
        wdays = []
        for i in range(7):
            dd = cursor + timedelta(days=i)
            wdays.append({"date": dd.isoformat(), "day": dd.day, "in_month": dd.month == month})
        weeks.append({"monday": cursor.isoformat(), "week": iso_cal[1], "week_year": iso_cal[0],
                      "week_key": f"{iso_cal[0]}-W{iso_cal[1]:02d}", "days": wdays})
        cursor += timedelta(days=7)

    # 选中周详情
    key = mon.isoformat()
    info = wp.get(mon) or {}
    wkinfo = ws.week_info(mon)
    plan = info.get("plan")
    plan_view = None
    if isinstance(plan, dict):
        days_in = []
        for d in (plan.get("days") or []):
            dd = _parse(d.get("date")) if isinstance(d, dict) else None
            if dd and mon <= dd <= mon + timedelta(days=6):
                days_in.append(d)
        plan_view = dict(plan)
        plan_view["days"] = days_in

    rv = _load(REVIEWS_FILE, {})
    reviews = []
    review_keys = []
    for pref in ("regular", "goal"):
        k2 = f"{pref}:{key}"
        if k2 not in review_keys:
            review_keys.append(k2)
    if info.get("review_key") and info["review_key"] not in review_keys:
        review_keys.append(info["review_key"])
    for k2 in review_keys:
        for it in _review_items(rv, k2):
            reviews.append({**it, "kind": k2.split(":")[0]})
    reviews.sort(key=lambda x: str(x.get("date") or ""))
    default_review_key = (info.get("review_key")
                          or ("goal:" if info.get("origin") == "goal" else "regular:") + key)

    rpe_all = _load(RPE_FILE, [])
    week_end = mon + timedelta(days=6)
    rpe = [x for x in (rpe_all if isinstance(rpe_all, list) else [])
           if isinstance(x, dict) and _parse(x.get("date")) and mon <= _parse(x.get("date")) <= week_end]

    acts = []
    cur = mon
    while cur <= week_end:
        for a in amap.get(cur.isoformat(), []):
            acts.append({"date": cur.isoformat(), **a})
        cur += timedelta(days=1)

    rw = []
    for r in races:
        if any(mon <= d <= week_end for d in racee.race_days(r)):
            r2 = dict(r)
            r2["event"] = racee.event_label(r)
            rw.append(r2)

    return {
        "today": today.isoformat(),
        "year": year, "month": month,
        "weeks": weeks,
        "days": flags,
        "races": races,
        "week_start": key,
        "week": {
            "week_key": wkinfo["week_key"],
            "week_year": wkinfo["week_year"],
            "week_no": wkinfo["week_no"],
            "start": key,
            "end": week_end.isoformat(),
            "label": ws.week_label(wkinfo),
            "plan": plan_view,
            "source": info.get("source", ""),
            "origin": info.get("origin", ""),
            "review_key": default_review_key,
            "cycle": info.get("cycle"),
            "cycle_phase": info.get("cycle_phase", ""),
            "week_in_cycle": info.get("week_in_cycle"),
            "cycle_week_total": info.get("cycle_week_total"),
            "at": info.get("at", ""),
            "saved_at": info.get("saved_at", ""),
            "reviews": reviews,
            "rpe": rpe,
            "activities": acts,
            "races": rw,
        },
    }
