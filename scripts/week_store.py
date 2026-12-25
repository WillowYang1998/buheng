# -*- coding: utf-8 -*-
"""周计划档案：按 ISO 周（周年 + 周次 + 周一日期）保存/调阅每周计划。

约定（全工作台统一，避免「第 52 周」跨年歧义）：
- 周键 week_key = "YYYY-Www"，YYYY 为 ISO 周年（该周周四所在年），ww 为 ISO 周次（01–53）；
- 同时保存 week_year / week_no / week_start（周一）/ week_end（周日）四个显式字段；
- 常规计划固定排自然周（周一–周日），因此一个计划只属于一个周键；
- 档案文件 data/week_plans.json：{"version": 1, "weeks": {week_key: entry}}，每周一条，
  显式点「保存本周计划」时写入/覆盖，不再自动生成历史备份。
"""
from __future__ import annotations

import copy
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BJ = timezone(timedelta(hours=8))
WEEK_FILE = DATA / "week_plans.json"
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def now_iso() -> str:
    return datetime.now(BJ).isoformat(timespec="seconds")


def parse_date(s) -> date | None:
    if isinstance(s, datetime):
        return s.date()
    if isinstance(s, date):
        return s
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_info(d) -> dict:
    """任一日期 → 所属 ISO 周的完整标识（周年/周次/周一周日/周键）。"""
    dd = parse_date(d) or datetime.now(BJ).date()
    mon = monday_of(dd)
    iso = mon.isocalendar()
    year, week = int(iso[0]), int(iso[1])
    return {
        "week_key": f"{year}-W{week:02d}",
        "week_year": year,
        "week_no": week,
        "week_start": mon.isoformat(),
        "week_end": (mon + timedelta(days=6)).isoformat(),
    }


def week_label(info: dict) -> str:
    return (f"{info.get('week_year')} 年第 {info.get('week_no')} 周"
            f"（{info.get('week_start')} ~ {info.get('week_end')}）")


def _plan_monday(plan) -> date | None:
    if not isinstance(plan, dict):
        return None
    dates = []
    for d in (plan.get("days") or []):
        if isinstance(d, dict) and d.get("date"):
            dd = parse_date(d.get("date"))
            if dd:
                dates.append(dd)
    if not dates:
        return None
    return monday_of(min(dates))


def plan_info(plan) -> dict | None:
    """计划所属周信息；以 days 里的实际日期为准（自愈旧数据缺字段/字段过期）。"""
    mon = _plan_monday(plan)
    return week_info(mon) if mon else None


def stamp_plan(plan: dict, monday: date | None = None, reset_flags: bool = False) -> dict:
    """把周标识写入计划顶层字段；reset_flags=True 时清掉旧的保存/加载痕迹（新生成或重排后调用）。"""
    if not isinstance(plan, dict):
        return plan
    info = week_info(monday) if monday else plan_info(plan)
    if info:
        plan.update(info)
    if reset_flags:
        for k in ("saved_at", "loaded_from", "loaded_at"):
            plan.pop(k, None)
    return plan


# ---------- 档案读写 ----------

def _empty_doc() -> dict:
    return {"version": 1, "weeks": {}}


def _load_doc() -> dict:
    if not WEEK_FILE.exists():
        return _empty_doc()
    try:
        doc = json.loads(WEEK_FILE.read_text(encoding="utf-8"))
    except Exception:
        return _empty_doc()
    if not isinstance(doc, dict) or not isinstance(doc.get("weeks"), dict):
        return _empty_doc()
    return doc


def _write_doc(doc: dict) -> None:
    """原子写：先写同目录临时文件再替换，不产生额外备份文件。"""
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = WEEK_FILE.with_name(WEEK_FILE.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, WEEK_FILE)


def _clean_entry(entry: dict) -> dict:
    """补齐周标识字段（以 week_start / plan 实际日期为准），防止旧条目缺字段。"""
    e = dict(entry or {})
    plan = e.get("plan") if isinstance(e.get("plan"), dict) else {}
    # 兼容旧档案：把历史「已过/不再安排训练」的日期按休息日展示（不回写文件，只在读取时清理）
    if isinstance(plan.get("days"), list):
        _sanitize_past_days(plan["days"])
    mon = parse_date(e.get("week_start")) or _plan_monday(plan)
    if mon:
        info = week_info(mon)
        for k, v in info.items():
            e.setdefault(k, v)
    e["plan"] = plan
    e.setdefault("saved_at", "")
    return e


def load_weeks() -> dict:
    """返回 {week_key: entry}，entry 含 week_* 字段、saved_at 与完整 plan。"""
    doc = _load_doc()
    out = {}
    for key, entry in doc.get("weeks", {}).items():
        if not isinstance(entry, dict):
            continue
        e = _clean_entry(entry)
        wk = e.get("week_key") or key
        out[wk] = e
    return out


def get_week(week_key: str) -> dict | None:
    e = load_weeks().get(str(week_key or "").strip())
    if isinstance(e, dict) and not e.get("review_key"):
        e["review_key"] = f"regular:{e.get('week_start', '')}"
    return e


def delete_week(week_key: str) -> dict | None:
    """删除某周的已保存计划留档（不回删当周评价、RPE、实际活动）。

    week_key 可为 ISO 周键（如 2026-W52）或该周周一日期（如 2026-12-21）；
    返回被删除的条目，该周没有留档时返回 None。
    """
    key = str(week_key or "").strip()
    if not key:
        return None
    doc = _load_doc()
    weeks = doc.get("weeks") or {}
    entry = weeks.pop(key, None)
    if entry is None:
        mon = parse_date(key)
        if mon:
            entry = weeks.pop(week_info(mon)["week_key"], None)
    if entry is None:
        return None
    doc["weeks"] = weeks
    _write_doc(doc)
    return _clean_entry(entry) if isinstance(entry, dict) else {}


def _summary(plan: dict) -> dict:
    days = plan.get("days") or []
    items = []
    train = 0
    for d in days:
        if not isinstance(d, dict):
            continue
        s = d.get("session") if isinstance(d.get("session"), dict) else None
        has = bool(s) or bool(d.get("strength"))
        if has:
            train += 1
        title = (s.get("title") if s else "") or ("力量训练" if d.get("strength") else "")
        if d.get("race"):
            title = title or "比赛"
        items.append({
            "date": d.get("date", ""),
            "weekday": d.get("weekday", ""),
            "focus": d.get("focus", ""),
            "title": title,
            "train": has or bool(d.get("race")),
            "race": bool(d.get("race")),
        })
    return {"days_per_week": plan.get("days_per_week"), "train_count": train, "items": items}


def list_weeks() -> list:
    """已保存周计划列表（按周倒序），带摘要供「回到计划」弹窗展示。"""
    out = []
    for wk, e in load_weeks().items():
        plan = e.get("plan") or {}
        out.append({
            "week_key": wk,
            "week_year": e.get("week_year"),
            "week_no": e.get("week_no"),
            "week_start": e.get("week_start"),
            "week_end": e.get("week_end"),
            "saved_at": e.get("saved_at", ""),
            "summary": _summary(plan),
        })
    out.sort(key=lambda x: (x.get("week_start") or "", x.get("week_key") or ""), reverse=True)
    return out


def _sanitize_past_days(days: list) -> None:
    """保存档案前把「已过日期」恢复为普通休息日：不出现「已过/不再安排训练」字样。

    归档的是「该周完整课表」：已过去的日期按休息日保存（若无训练即休息），
    这样在历史计划里回看已保存周时显示的是完整课表而不是「已过」占位。
    """
    for d in (days or []):
        if not isinstance(d, dict):
            continue
        was_past = bool(d.get("past")) or d.get("focus") == "已过" or "已过日期" in str(d.get("rationale") or "")
        if not was_past:
            continue
        for k in ("race_event", "race_location", "race_intensity", "race_countdown",
                  "race_day_index", "race_day_total", "race_day_subs", "race_day_count"):
            d.pop(k, None)
        d.update({
            "past": False, "session": None, "strength": [], "focus": "休息",
            "track": "无", "rationale": "", "race": False,
            "external": False, "external_name": "", "external_group": "",
        })


def save_plan(plan: dict, saved_at: str | None = None, extra: dict | None = None) -> tuple[dict, bool]:
    """保存计划到其所属周；同一周再次保存覆盖旧档。返回 (entry, 是否覆盖了已有档案)。

    extra：附加到档案条目的元信息（如 origin='goal' / review_key='goal:<周一>' / cycle 等）。
    """
    if not isinstance(plan, dict) or not plan.get("days"):
        raise RuntimeError("没有可保存的当前计划")
    info = plan_info(plan)
    if not info:
        raise RuntimeError("计划缺少有效日期，无法保存")
    saved_at = saved_at or now_iso()
    snap = copy.deepcopy(plan)
    # 档案保存的是「该周完整课表」：已过日期恢复为休息日、去掉相对保存时刻的 past 标记
    _sanitize_past_days(snap.get("days") or [])
    for d in (snap.get("days") or []):
        if isinstance(d, dict):
            d["past"] = False
    snap.update(info)
    snap["saved_at"] = saved_at
    doc = _load_doc()
    replaced = info["week_key"] in doc["weeks"]
    entry = {**info, "saved_at": saved_at, "plan": snap}
    meta = dict(extra or {})
    meta.setdefault("review_key", f"regular:{info['week_start']}")
    for k, v in meta.items():
        if v is not None:
            entry[k] = v
    doc["weeks"][info["week_key"]] = entry
    doc["version"] = 1
    _write_doc(doc)
    return entry, replaced


def load_plan_for_week(entry: dict, target_monday: date) -> dict:
    """把档案里的周计划对齐到目标周（保持周几结构，日期整体平移整周），并写入 loaded_from。"""
    src = entry.get("plan") if isinstance(entry.get("plan"), dict) else {}
    plan = copy.deepcopy(src)
    target_monday = monday_of(target_monday)
    src_monday = parse_date(entry.get("week_start")) or _plan_monday(plan)
    offset_days = (target_monday - src_monday).days if src_monday else 0
    for i, d in enumerate(plan.get("days") or []):
        if not isinstance(d, dict):
            continue
        dd = parse_date(d.get("date"))
        nd = (dd + timedelta(days=offset_days)) if dd else (target_monday + timedelta(days=i))
        d["date"] = nd.isoformat()
        d["weekday"] = WEEKDAY_CN[nd.weekday()]
        was_race = bool(d.get("race")) or d.get("focus") == "比赛"
        d["past"] = False
        for k in ("race", "race_event", "race_location", "race_countdown",
                  "race_day_index", "race_day_total", "race_day_subs", "race_day_count"):
            d.pop(k, None)
        if was_race and not d.get("session") and not d.get("strength"):
            d.update({"focus": "休息", "track": "无", "rationale": ""})
    info = week_info(target_monday)
    plan.update(info)
    plan["loaded_from"] = {
        "week_key": entry.get("week_key", ""),
        "week_year": entry.get("week_year"),
        "week_no": entry.get("week_no"),
        "week_start": entry.get("week_start", ""),
        "week_end": entry.get("week_end", ""),
    }
    for k in ("saved_at", "generated_at"):
        plan.pop(k, None)
    return plan
