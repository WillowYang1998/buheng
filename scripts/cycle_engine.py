# -*- coding: utf-8 -*-
"""步衡经期记录引擎：周期阶段计算、cycle 环分段、月历数据、计划上下文。

术语（医学名词，不做情感化称呼）：月经期、卵泡期、排卵期、黄体期。
数据源：data/cycle.json（本机记录：佳明周期日历 + 人工标记的实际经期开始/结束日）。
周期长度/经期长度可在工作台调节；人工标记某天为「经期第一天」后，按设定经期长度
实时生成该次经期的预测日子，并在下次开始或手动确认结束日时结算实际时长。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CYCLE_FILE = DATA / "cycle.json"
BJ = timezone(timedelta(hours=8))

PHASE_NAMES = {
    "menstrual": "月经期",
    "follicular": "卵泡期",
    "ovulation": "排卵期",
    "luteal": "黄体期",
}


PHASE_META = {k: {"name": name, "color": ""} for k, name in PHASE_NAMES.items()}


def phase_meta():
    """周期阶段元数据；颜色取自当前主题的配色方案，并同步到 PHASE_META。"""
    import theme
    cyc = theme.series_for()["cycle"]
    for k in PHASE_META:
        PHASE_META[k]["color"] = cyc[k]
    return PHASE_META

PHASE_GUIDE = {
    "menstrual": "以恢复为主：尤其前 1-2 天可休息或轻松走跑，避免质量课、爬升专项和长距离；注意补铁、补水与保暖。",
    "follicular": "恢复较好、可逐级加量：适合安排质量课、爬升专项与力量训练。",
    "ovulation": "可安排质量课；体温略高、注意补水；如体感疲劳适当降一档。",
    "luteal": "体温偏高、心率易上漂：强度与时长下调一档，黄体后期更保守，优先保证恢复。",
}

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _today():
    return datetime.now(BJ).date()


def load() -> dict:
    if not CYCLE_FILE.exists():
        return {"settings": {"cycle_length": 31, "period_length": 7},
                "periods": [], "ovulation_windows": []}
    try:
        return json.loads(CYCLE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"settings": {"cycle_length": 31, "period_length": 7},
                "periods": [], "ovulation_windows": []}


def save(data: dict):
    data["updated_at"] = datetime.now(BJ).isoformat()
    CYCLE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def settings():
    c = load().get("settings") or {}
    try:
        C = int(c.get("cycle_length", 31))
    except Exception:
        C = 31
    try:
        P = int(c.get("period_length", 7))
    except Exception:
        P = 7
    return C, P


def _ranges(key):
    out = []
    for x in load().get(key, []) or []:
        try:
            out.append((date.fromisoformat(x["start"]), date.fromisoformat(x["end"])))
        except Exception:
            continue
    return out


def _entries(data=None):
    """按开始日排序的经期条目；tentative=True 表示结束日只是预测、尚未确认。
    传入 data 时直接引用其中的原始条目，便于原地修改后 save(data)。"""
    src = data if data is not None else load()
    out = []
    for x in src.get("periods", []) or []:
        if not isinstance(x, dict):
            continue
        try:
            s = date.fromisoformat(x["start"])
            e = date.fromisoformat(x["end"])
        except Exception:
            continue
        if e < s:
            continue
        out.append({"start": s, "end": e, "tentative": bool(x.get("tentative")),
                    "source": x.get("source", ""), "raw": x})
    return sorted(out, key=lambda z: z["start"])


def period_ranges():
    """全部经期区间（含结束日待确认的预测区间），供阶段判定使用。"""
    return [(p["start"], p["end"]) for p in _entries()]


def confirmed_period_ranges():
    """仅已确认（实际）经期区间，供实际时长统计使用。"""
    return [(p["start"], p["end"]) for p in _entries() if not p["tentative"]]


def _set_entry(data: dict, raw: dict, start: date, end: date, tentative: bool, source: str):
    raw["start"] = start.isoformat()
    raw["end"] = end.isoformat()
    raw["tentative"] = tentative
    raw["source"] = source
    raw["marked_at"] = datetime.now(BJ).isoformat(timespec="seconds")


def _normalize_periods(data: dict) -> list[str]:
    """保证按开始日升序且相邻区间不重叠：后一条开始日即前一条实际结束日的上界。"""
    notes = []
    ents = []
    for x in data.get("periods", []) or []:
        if not isinstance(x, dict):
            continue
        try:
            ents.append({"start": date.fromisoformat(x["start"]), "end": date.fromisoformat(x["end"]),
                         "tentative": bool(x.get("tentative")), "raw": x})
        except Exception:
            continue
    ents.sort(key=lambda z: z["start"])
    for i in range(len(ents) - 1):
        cur, nxt = ents[i], ents[i + 1]
        if cur["end"] >= nxt["start"]:
            new_end = nxt["start"] - timedelta(days=1)
            if new_end < cur["start"]:
                continue  # 完全被下一条覆盖，丢弃
            notes.append(f"{cur['start'].isoformat()} 经期结束日已按下次开始日修正为 {new_end.isoformat()}")
            _set_entry(data, cur["raw"], cur["start"], new_end, False, cur["raw"].get("source", ""))
            cur["end"] = new_end
            cur["tentative"] = False
    data["periods"] = [e["raw"] for e in ents if e["end"] >= e["start"]]
    return notes


def current_prediction(today: date | None = None) -> dict:
    """实时生成最近一次经期的预测日子（已标记开始）或下一次经期预测。"""
    today = today or _today()
    C, P = settings()
    ents = _entries()
    if not ents:
        return {"has_start": False, "message": "尚未标记经期第一天", "cycle_length": C, "period_length": P}
    last = ents[-1]
    if last["tentative"]:
        n = (last["end"] - last["start"]).days + 1
        days = [(last["start"] + timedelta(days=i)).isoformat() for i in range(n)]
        return {
            "has_start": True, "tentative": True, "state": "current",
            "start": last["start"].isoformat(), "end": last["end"].isoformat(),
            "days": days, "count": n, "period_length_setting": P,
            "day_of_cycle": (today - last["start"]).days + 1 if today >= last["start"] else None,
            "next_period": (last["start"] + timedelta(days=C)).isoformat(),
            "note": "开始日已按实际标记，结束日按设定经期长度推算；可点「指定为本次经期最后一天」结算实际时长。",
        }
    nxt = last["start"] + timedelta(days=C)
    days = [(nxt + timedelta(days=i)).isoformat() for i in range(P)]
    return {
        "has_start": True, "tentative": True, "state": "next",
        "start": nxt.isoformat(), "end": (nxt + timedelta(days=P - 1)).isoformat(),
        "days": days, "count": P, "period_length_setting": P,
        "day_of_cycle": None, "next_period": nxt.isoformat(),
        "note": "尚未标记本次实际开始日，以下为按周期长度推算的下次经期；实际来潮后点「指定为经期第一天」即可实时重算。",
    }


def last_period_summary() -> dict:
    """总结上个已确认经期的实际时长，以及距下一次经期的周期天数。"""
    ents = _entries()
    confirmed = [p for p in ents if not p["tentative"]]
    if not confirmed:
        return {"has_last": False, "message": "暂无已确认的经期，标记「经期第一天」与「本次经期最后一天」后即可统计"}
    cur_start = ents[-1]["start"] if ents else None
    if ents and ents[-1]["tentative"]:
        prev = [p for p in confirmed if p["start"] < cur_start]
        target = prev[-1] if prev else None
    else:
        target = confirmed[-1]
    if not target:
        return {"has_last": False, "message": "暂无已确认的上个经期"}
    later = [p for p in ents if p["start"] > target["start"]]
    nxt = later[0] if later else None
    # 仅统计「上个经期」与「当前经期」之间被跳过的未确认经期，不含当前正在进行的预测经期
    upper = ents[-1]["start"] if ents and ents[-1]["tentative"] else None
    unconfirmed_between = any(
        p["tentative"] and p["start"] > target["start"] and (upper is None or p["start"] < upper)
        for p in ents
    )
    return {
        "has_last": True,
        "start": target["start"].isoformat(),
        "end": target["end"].isoformat(),
        "duration": (target["end"] - target["start"]).days + 1,
        "cycle_length": (nxt["start"] - target["start"]).days if nxt else None,
        "next_start": nxt["start"].isoformat() if nxt else None,
        "unconfirmed_between": unconfirmed_between,
    }


def mark_period_start(start_str: str, today: date | None = None) -> dict:
    """把某一天指定为实际经期第一天，实时生成该次经期预测并结算上一条实际结束日。"""
    today = today or _today()
    d = date.fromisoformat(start_str)
    if d > today:
        raise ValueError("经期开始第一天不能晚于今天")
    C, P = settings()
    data = load()
    ents = _entries(data)
    notes = []
    pred_end = d + timedelta(days=P - 1)
    # 若存在开始日略晚于 d 的预测经期，且期间没有已确认经期，视为同一经期开始日校正
    upcoming = [p for p in ents if p["tentative"] and d < p["start"] <= pred_end]
    if upcoming and not any(not p["tentative"] and d < p["start"] < upcoming[0]["start"] for p in ents):
        p = upcoming[0]
        _set_entry(data, p["raw"], d, pred_end, True, "manual")
        notes.append(f"已将预测经期的开始日由 {p['start'].isoformat()} 校正为 {d.isoformat()}，"
                     f"预测至 {pred_end.isoformat()}")
        notes += _normalize_periods(data)
        save(data)
        return {"ok": True, "notes": notes, "prediction": current_prediction(today),
                "last_period": last_period_summary()}
    prev = [p for p in ents if p["start"] <= d]
    if prev:
        p = prev[-1]
        if p["start"] == d:
            if p["tentative"]:
                _set_entry(data, p["raw"], d, pred_end, True, "manual")
                notes.append(f"已更新 {d.isoformat()} 开始经期的预测结束日为 {pred_end.isoformat()}")
            else:
                notes.append(f"{d.isoformat()} 已是已确认的经期开始日")
        elif p["tentative"] and d <= p["end"]:
            # 新开始日仍落在上一次预测经期窗口内：属于开始日校正，改开始日并重算预测结束日
            _set_entry(data, p["raw"], d, pred_end, True, "manual")
            notes.append(f"已将进行中经期的开始日由 {p['start'].isoformat()} 调整为 {d.isoformat()}，"
                         f"预测至 {pred_end.isoformat()}")
            if p["start"] < d:
                notes.append(f"原预测经期 {p['start'].isoformat()} ~ {(d - timedelta(days=1)).isoformat()} 未视为实际")
        else:
            if d <= p["end"]:
                new_end = d - timedelta(days=1)
                _set_entry(data, p["raw"], p["start"], new_end, False, p["raw"].get("source", ""))
                notes.append(f"上一条经期结束日已修正为 {new_end.isoformat()}")
            elif p["tentative"] and d - timedelta(days=1) > p["end"]:
                notes.append(f"上一条经期结束日未确认（预测至 {p['end'].isoformat()}），未计入实际时长")
            data["periods"].append({"start": d.isoformat(), "end": pred_end.isoformat(),
                                    "tentative": True, "source": "manual"})
            notes.append(f"已标记 {d.isoformat()} 为经期第一天，按设定 {P} 天预测至 {pred_end.isoformat()}")
    else:
        data["periods"].append({"start": d.isoformat(), "end": pred_end.isoformat(),
                                "tentative": True, "source": "manual"})
        notes.append(f"已标记 {d.isoformat()} 为经期第一天，按设定 {P} 天预测至 {pred_end.isoformat()}")
    notes += _normalize_periods(data)
    save(data)
    return {"ok": True, "notes": notes, "prediction": current_prediction(today),
            "last_period": last_period_summary()}


def mark_period_end(end_str: str, today: date | None = None) -> dict:
    """把某一天指定为当前（或指定）经期的实际最后一天，结算实际时长。"""
    today = today or _today()
    d = date.fromisoformat(end_str)
    if d > today:
        raise ValueError("经期最后一天不能晚于今天")
    data = load()
    ents = _entries(data)
    if not ents:
        raise ValueError("尚无经期记录，请先指定经期第一天")
    last = ents[-1]
    if d < last["start"]:
        raise ValueError("结束日期不能早于该经期第一天 " + last["start"].isoformat())
    was_tentative = last["tentative"]
    _set_entry(data, last["raw"], last["start"], d, False, "manual")
    notes = [f"已确认 {last['start'].isoformat()} ~ {d.isoformat()} 为实际经期，共 "
             f"{(d - last['start']).days + 1} 天"]
    if was_tentative and d > last["end"]:
        notes.append(f"实际结束日比原预测晚 {(d - last['end']).days} 天，下次预测已按新周期重新计算")
    notes += _normalize_periods(data)
    save(data)
    return {"ok": True, "notes": notes, "prediction": current_prediction(today),
            "last_period": last_period_summary()}


def ovulation_ranges():
    return _ranges("ovulation_windows")


def phase_for_cycle_day(day: int, C: int, P: int) -> str:
    """按周期第 day 天（1..C）判定阶段。排卵日取周期长度-14（黄体期约14天）。"""
    day = max(1, min(day, C))
    ovu = max(P + 1, C - 14)
    win_s = max(P + 1, ovu - 4)
    win_e = min(C, ovu + 2)
    if day <= P:
        return "menstrual"
    if day < win_s:
        return "follicular"
    if day <= win_e:
        return "ovulation"
    return "luteal"


def phase_on(d: date):
    """某日期的阶段。已记录窗口优先：该周期有记录的排卵期就用记录，不再叠加公式窗口。
    已记录周期的经期长度用实际记录；预测周期用设定值。无任何记录时返回 None。"""
    C, P = settings()
    for s, e in period_ranges():
        if s <= d <= e:
            return "menstrual"
    for s, e in ovulation_ranges():
        if s <= d <= e:
            return "ovulation"
    starts = [s for s, e in period_ranges() if s <= d]
    if not starts:
        return None
    last = max(starts)
    k = (d - last).days // C
    anchor = last + timedelta(days=k * C)
    day = (d - anchor).days + 1
    p_eff = P
    if anchor == last:
        for s, e in period_ranges():
            if s == last:
                p_eff = max(1, (e - s).days + 1)
                break
    # 本周期是否有已记录的排卵窗口
    cyc_end = anchor + timedelta(days=C - 1)
    for os_, oe_ in ovulation_ranges():
        if anchor <= os_ and oe_ <= cyc_end:
            if os_ <= d <= oe_:
                return "ovulation"
            if anchor + timedelta(days=p_eff) < d < os_:
                return "follicular"
            if d > oe_:
                return "luteal"
    return phase_for_cycle_day(day, C, p_eff)


def ring_segments():
    """cycle 环的分段（从周期第 1 天起）。"""
    C, P = settings()
    ovu = max(P + 1, C - 14)
    win_s = max(P + 1, ovu - 4)
    win_e = min(C, ovu + 2)
    raw = [
        ("menstrual", 1, P),
        ("follicular", P + 1, win_s - 1),
        ("ovulation", win_s, win_e),
        ("luteal", win_e + 1, C),
    ]
    segs = []
    pm = phase_meta()
    for key, s, e in raw:
        if e >= s:
            segs.append({"key": key, "name": pm[key]["name"],
                         "color": pm[key]["color"], "start": s, "end": e})
    return segs


def today_state(today: date | None = None) -> dict:
    today = today or _today()
    C, P = settings()
    st = [s for s, e in period_ranges() if s <= today]
    if not st:
        return {"date": today.isoformat(), "cycle_length": C, "period_length": P,
                "cycle_day": None, "phase": None, "phase_name": "无记录",
                "cycle_start": None, "next_period": None, "overdue": False}
    last = max(st)
    k = (today - last).days // C
    anchor = last + timedelta(days=k * C)
    day = (today - anchor).days + 1
    ph = phase_on(today) or phase_for_cycle_day(day, C, P)
    nxt = anchor + timedelta(days=C)
    return {
        "date": today.isoformat(),
        "cycle_length": C,
        "period_length": P,
        "cycle_day": day,
        "phase": ph,
        "phase_name": PHASE_META[ph]["name"],
        "cycle_start": anchor.isoformat(),
        "next_period": nxt.isoformat(),
        "overdue": (today - anchor).days + 1 > C,
    }


def month_data(year: int, month: int, today: date | None = None) -> dict:
    import calendar as _cal
    today = today or _today()
    first = date(year, month, 1)
    ndays = _cal.monthrange(year, month)[1]
    ents = _entries()
    rec_p = [(p["start"], p["end"]) for p in ents if not p["tentative"]]
    pred_p = [(p["start"], p["end"]) for p in ents if p["tentative"]]
    rec_o = ovulation_ranges()
    days = []
    for i in range(1, ndays + 1):
        d = date(year, month, i)
        rec_p_d = any(s <= d <= e for s, e in rec_p)
        pred_p_d = any(s <= d <= e for s, e in pred_p)
        rec_o_d = any(s <= d <= e for s, e in rec_o)
        # 历史日期：只显示真实记录或已标记开始但结束待确认的预测经期，不用周期公式倒推“预测”阶段
        # （例如 12.2–12.7 实际未来潮，不能因为按周期倒推就标浅粉）
        if d < today and not (rec_p_d or pred_p_d or rec_o_d):
            ph = None
        else:
            ph = phase_on(d)
        days.append({
            "date": d.isoformat(), "day": i,
            "phase": ph,
            "phase_name": PHASE_META[ph]["name"] if ph else "",
            "recorded_period": rec_p_d,
            "predicted_period": pred_p_d,
            "recorded_ovulation": rec_o_d,
            "is_today": d == today,
            "is_future": d > today,
        })
    # 周日为一周第一天（与佳明日历一致）
    return {"year": year, "month": month, "first_offset": (first.weekday() + 1) % 7,
            "days": days}


def stats() -> dict:
    # 仅统计结束日已确认的实际经期，预测中的不计入
    prs = sorted(confirmed_period_ranges())
    starts = [s for s, e in prs]
    if not starts:
        return {"count": 0}
    diffs = [(starts[i + 1] - starts[i]).days for i in range(len(starts) - 1)]
    durs = [(e - s).days + 1 for s, e in prs]
    out = {"count": len(starts),
           "first": starts[0].isoformat(), "last": starts[-1].isoformat(),
           "avg_period": round(sum(durs) / len(durs), 1) if durs else None}
    if diffs:
        out.update({"avg_cycle": round(sum(diffs) / len(diffs), 1),
                    "min_cycle": min(diffs), "max_cycle": max(diffs)})
    return out


def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else round((s[n // 2 - 1] + s[n // 2]) / 2, 1)


def stats_recent_year(today: date | None = None, days: int = 365) -> dict:
    """最近一年（滚动 365 天）的周期统计：周期数、周期长度（天）、经期时长，
    并给出建议参数，方便在经期页调整「周期长度 / 经期长度」。"""
    today = today or _today()
    cutoff = today - timedelta(days=days)
    prs = sorted(confirmed_period_ranges())
    rows, cycles = [], []
    for i, (s, e) in enumerate(prs):
        if s < cutoff or s > today:
            continue
        nxt = prs[i + 1][0] if i + 1 < len(prs) else None
        dur = (e - s).days + 1
        clen = (nxt - s).days if nxt else None
        rows.append({"start": s.isoformat(), "end": e.isoformat(),
                     "period_length": dur, "cycle_length": clen})
        if clen:
            cycles.append(clen)
    durs = [r["period_length"] for r in rows]
    out = {"window": {"from": cutoff.isoformat(), "to": today.isoformat(), "days": days},
           "period_count": len(rows), "cycle_count": len(cycles), "rows": rows}
    if durs:
        out.update({
            "period_avg": round(sum(durs) / len(durs), 1),
            "period_min": min(durs), "period_max": max(durs),
            "period_median": _median(durs),
        })
    if cycles:
        avg_c = round(sum(cycles) / len(cycles), 1)
        out.update({"cycle_avg": avg_c, "cycle_min": min(cycles),
                    "cycle_max": max(cycles), "cycle_median": _median(cycles)})
        C, P = settings()
        out["suggest"] = {
            "cycle_length": max(21, min(45, round(avg_c))),
            "period_length": max(2, min(10, round(out["period_avg"]))),
        }
        out["current"] = {"cycle_length": C, "period_length": P}
    return out


def plan_context(today: date | None = None, n_days: int = 7) -> str:
    """注入计划生成提示词的经期阶段上下文。"""
    today = today or _today()
    C, P = settings()
    st = today_state(today)
    lines = []
    if st.get("cycle_day"):
        lines.append(
            f"- 今天 {today.isoformat()}（{WEEKDAYS[today.weekday()]}）：周期第 {st['cycle_day']} 天 / 周期长度 {C} 天，"
            f"当前阶段：{st['phase_name']}；预计下次月经 {st['next_period']}。")
    else:
        lines.append("- 今天之前无经期记录，无法判断当前阶段。")
    seq = []
    for i in range(n_days):
        d = today + timedelta(days=i)
        ph = phase_on(d)
        seq.append(f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]}) {PHASE_META[ph]['name'] if ph else '—'}")
    lines.append("- 未来 7 天阶段：" + "、".join(seq))
    lines.append("- 各阶段训练提示：")
    for k in ("menstrual", "follicular", "ovulation", "luteal"):
        lines.append(f"  · {PHASE_META[k]['name']}：{PHASE_GUIDE[k]}")
    lines.append(f"- 调整规则：月经期（尤其前 1-2 天）不安排质量课、爬升专项与长距离，改休息或轻松恢复；"
                 f"月经期若与质量课冲突则顺延到卵泡期；黄体期强度/时长下调一档。")
    return "\n".join(lines)
