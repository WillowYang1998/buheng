# -*- coding: utf-8 -*-
"""目标训练：目标文本解析 → 目标配速与差距评估 → 注入提示词的规则块。

从目标原文（如「示例半马145完赛，2027.4.11」）解析：
- 距离：半马/半程马拉松、全马/全程马拉松/马拉松、5km/10km/任意 X km；越野/定向按地形（不强制配速）；
- 目标成绩：1:45、1:45:00、1小时45分、145（三位简写 = H:MM，如 145→1:45、330→3:30）；
  仅当有距离且换算配速落在 2'10"–15'00"/km 时采信，避免把年份/距离误当成绩；
- 目标日期：2027.5.16 / 2027-05-16 / 2027年5月16日 / 5月16日 / 5/16（表单「目标日期」已填则优先用表单）。
再与当前生效配速锚点（pace_engine.effective）比较，给出可行性等级、目标阈值推进建议与目标配速课形式；
plan_engine 在生成/按周生成目标计划时把规则块写入上下文，并按周给出本周任务要求。
"""
from __future__ import annotations

import re
from datetime import date, timedelta

# 距离 → 该距离的比赛配速通常比阈值锚点快/慢多少秒（用于判断目标难度）
# 半马比赛配速≈阈值；全马≈阈值慢 10s；10km≈阈值快 6s；5km≈阈值快 12s
_BASELINE = (
    (21.0975, "half", 0.0, -0.0),   # km, key, baseline_offset, target_threshold_offset
    (42.195, "full", 10.0, -10.0),
    (10.0, "10k", -6.0, -8.0),
    (5.0, "5k", -12.0, -15.0),
)

_HALF_RE = re.compile(r"半程马拉松|半马|半程|half[\s-]*marathon|\bhalf\b", re.I)
_FULL_RE = re.compile(r"全程马拉松|全马|full[\s-]*marathon", re.I)
_MARA_RE = re.compile(r"马拉松|marathon", re.I)
_KM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:km|公里|千米)(?![a-zA-Z])", re.I)
_TRAIL_RE = re.compile(r"越野|定向|爬升|山地|山路|trail|orient|徒步|登|ul tra", re.I)


def fmt_pace(sec: float) -> str:
    """秒/公里 → 4'59"。"""
    sec = int(round(float(sec)))
    return f"{sec // 60}'{sec % 60:02d}\""


def fmt_time(sec: float) -> str:
    """秒 → 1:45:00 / 45:00。"""
    sec = int(round(float(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _km_name(km: float) -> str:
    if abs(km - 10.0) < 0.05:
        return "10 公里"
    if abs(km - 5.0) < 0.05:
        return "5 公里"
    return f"{km:g} 公里"


def _baseline_of(km):
    """按距离找 (key, baseline_offset, target_threshold_offset)；不在常见路跑距离内返回 None。"""
    if not km:
        return None
    for ref, key, base, toff in _BASELINE:
        if abs(float(km) - ref) < 0.15:
            return key, base, toff
    return None


def _parse_distance(text: str):
    if not text:
        return None, ""
    if _HALF_RE.search(text):
        return 21.0975, "半程马拉松"
    if _FULL_RE.search(text):
        return 42.195, "全程马拉松"
    m = _KM_RE.search(text)
    if m:
        try:
            km = float(m.group(1))
        except Exception:
            km = 0.0
        if 1.0 <= km <= 300.0:
            return km, _km_name(km)
    if _MARA_RE.search(text):
        return 42.195, "全程马拉松"
    return None, ""


def _parse_time(text: str, distance_km, is_trail: bool):
    """返回 (秒, 形式) 或 (None, '')。"""
    if not text:
        return None, ""
    cands = []
    # 1) h:mm:ss
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})\s*[:：]\s*(\d{2})(?!\d)", text):
        h, mi, s = (int(x) for x in m.groups())
        if mi < 60 and s < 60 and h <= 48:
            cands.append(("h:mm:ss", h * 3600 + mi * 60 + s))
    # 2) h:mm
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)", text):
        h, mi = int(m.group(1)), int(m.group(2))
        if mi < 60 and h <= 48:
            cands.append(("h:mm", h * 3600 + mi * 60))
    # 3) X小时Y分 / X时Y分
    for m in re.finditer(r"(\d{1,2})\s*(?:个)?\s*(?:小时|时)\s*(?:(\d{1,2})\s*(?:分钟|分))?", text):
        h = int(m.group(1))
        mi = int(m.group(2) or 0)
        if h <= 48 and mi < 60:
            cands.append(("cn", h * 3600 + mi * 60))
    # 3b) 3h30 / 3h30m
    for m in re.finditer(r"(\d{1,2})\s*h\s*(\d{1,2})(?!\d)", text, re.I):
        h, mi = int(m.group(1)), int(m.group(2))
        if mi < 60 and h <= 48:
            cands.append(("XhY", h * 3600 + mi * 60))
    # 3c) 纯分钟（如 10km 目标 45 分钟 → 45:00）
    for m in re.finditer(r"(?<!\d)(\d{1,3})\s*分钟", text):
        mins = int(m.group(1))
        if 5 <= mins <= 36 * 60:
            cands.append(("min", mins * 60))
    # 4) 三位/四位简写：145→1:45、330→3:30、3450→3:45（需要赛事/成绩上下文，排除日期与距离）
    for m in re.finditer(r"(?<![\d:：.])(\d{3,4})(?![\d:：.])", text):
        raw = m.group(1)
        tail = text[m.end():m.end() + 3]
        if re.match(r"\s*(?:km|公里|千米|米|m(?![a-z])|年|月|日|号)", tail, re.I):
            continue
        pre = text[max(0, m.start() - 8):m.start()]
        post = text[m.end():m.end() + 4]
        ctx_ok = bool(
            re.search(r"完赛|以内|内|目标|成绩|破|跑进|打进|冲|pb", post, re.I)
            or re.search(r"半马|全马|半程|全程|马拉松|km|公里|目标|成绩|sub|pb", pre, re.I)
        )
        if not ctx_ok:
            continue
        if len(raw) == 3:
            h, mi = int(raw[0]), int(raw[1:])
            if mi >= 60:
                continue
            cands.append(("hmm", h * 3600 + mi * 60))
        else:
            h, mi = int(raw[:2]), int(raw[2:])
            if h > 48 or mi >= 60:
                continue
            cands.append(("hhmm", h * 3600 + mi * 60))
    seen = set()
    for kind, sec in cands:
        if sec <= 0 or sec in seen:
            continue
        seen.add(sec)
        if distance_km:
            pace = sec / float(distance_km)
            lo, hi = (240.0, 2400.0) if is_trail else (130.0, 900.0)   # 越野放宽到 4'–40'/km
            if not (lo <= pace <= hi):
                continue
        elif sec > 36 * 3600:
            continue
        return sec, kind
    return None, ""


def _norm_date_arg(s):
    s = (s or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _parse_date_text(text: str, today: date):
    if not text:
        return None
    horizon = today + timedelta(days=3 * 365)
    # YYYY年M月D日 / YYYY-M-D / YYYY/M/D / YYYY.M.D
    for m in re.finditer(r"(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*[日号]?", text):
        try:
            dd = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if today <= dd <= horizon:
            return dd
    # M月D日
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", text):
        mo, da = int(m.group(1)), int(m.group(2))
        for y in (today.year, today.year + 1):
            try:
                dd = date(y, mo, da)
            except ValueError:
                continue
            if today <= dd <= horizon:
                return dd
    # M/D（不带年）
    for m in re.finditer(r"(?<![\d/])(\d{1,2})\s*/\s*(\d{1,2})(?![\d/])", text):
        mo, da = int(m.group(1)), int(m.group(2))
        for y in (today.year, today.year + 1):
            try:
                dd = date(y, mo, da)
            except ValueError:
                continue
            if today <= dd <= horizon:
                return dd
    return None


def parse_goal(goal_text: str, goal_date: str = "", today: date | None = None) -> dict:
    """解析目标原文 + 表单日期。返回可 JSON 序列化的字典（不依赖状态）。"""
    today = today or date.today()
    raw = (goal_text or "").strip()
    dist_km, dist_name = _parse_distance(raw)
    is_trail = bool(_TRAIL_RE.search(raw)) if raw else False
    time_sec, time_kind = _parse_time(raw, dist_km, is_trail)
    pace_sec = (time_sec / float(dist_km)) if (time_sec and dist_km) else None
    # 日期：表单优先，其次原文
    gd, src = None, ""
    gd_arg = _norm_date_arg(goal_date)
    if gd_arg:
        gd, src = gd_arg, "input"
    else:
        gd_txt = _parse_date_text(raw, today)
        if gd_txt:
            gd, src = gd_txt, "text"
    out = {
        "goal": raw,
        "distance_km": round(dist_km, 4) if dist_km else None,
        "distance_name": dist_name,
        "is_trail": is_trail,
        "time_sec": int(time_sec) if time_sec else None,
        "time_str": fmt_time(time_sec) if time_sec else "",
        "time_kind": time_kind,
        "pace_sec": round(pace_sec, 1) if pace_sec else None,
        "pace_str": fmt_pace(pace_sec) if pace_sec else "",
        "date": gd.isoformat() if gd else "",
        "date_source": src,
        "days": (gd - today).days if gd else None,
        "has_pace": bool(pace_sec),
    }
    return out


def assess(parsed: dict, eff: dict, total_weeks=None) -> dict:
    """把解析结果与当前配速锚点比较：难度等级、目标阈值、目标配速课配速、建议现实目标。"""
    out = {
        "has_pace": False, "level_key": "none", "level_label": "", "gap_sec": None,
        "delta_vs_threshold": None, "work_pace_sec": None, "work_pace": "",
        "suggested_time": "", "suggested_pace": "", "suggested_pace_sec": None,
        "target_threshold_sec": None, "target_threshold": "", "threshold_progress_sec": None,
        "note": "",
    }
    pace = parsed.get("pace_sec")
    try:
        tempo = float(eff.get("threshold_sec") or eff.get("tempo_sec"))
        vo2 = float(eff.get("vo2_sec") or 0)
    except Exception:
        tempo = None
    if not pace or not tempo:
        out["note"] = "未解析出目标距离或目标成绩，按定性目标处理（不设目标配速课）。"
        return out
    km = parsed.get("distance_km")
    out["has_pace"] = True
    out["delta_vs_threshold"] = round(tempo - pace, 1)
    out["work_pace_sec"] = round(pace, 1)
    out["work_pace"] = fmt_pace(pace)
    out["suggested_pace_sec"] = round(pace, 1)
    out["suggested_pace"] = fmt_pace(pace)
    if km:
        out["suggested_time"] = parsed.get("time_str") or fmt_time(pace * km)
    bl = _baseline_of(km)
    if bl and not parsed.get("is_trail"):
        _key, base_off, th_off = bl
        expected = tempo + base_off          # 按当前锚点预估该距离的现实比赛配速
        gap = pace - expected                # 负值 = 目标比赛配速比当前能力预估更快
        credit = 0.0
        if total_weeks:
            credit = max(-6.0, min(8.0, (float(total_weeks) - 12.0) * 0.7))   # 周期越长越有提升空间
        eg = gap + credit
        if eg >= 0:
            key, label = "comfortable", "稳妥（以有氧耐力为主，按部就班即可达成）"
        elif eg >= -12:
            key, label = "challenging", "有挑战但可争取（需要把阈值与专项耐力逐步推上去）"
        elif eg >= -22:
            key, label = "hard", "较困难（需明显突破当前阈值，强度课要到位、恢复要守住）"
        else:
            key, label = "aggressive", "偏激进（按当前锚点，周期内达成风险高）"
        out["level_key"] = key
        out["level_label"] = label
        out["gap_sec"] = round(gap, 1)
        out["suggested_pace_sec"] = round(expected, 1)
        out["suggested_pace"] = fmt_pace(expected)
        if km:
            out["suggested_time"] = fmt_time(expected * km)
        if key == "aggressive":
            out["work_pace_sec"] = round(expected, 1)
            out["work_pace"] = fmt_pace(expected)
        tt = max(150.0, pace + th_off)
        out["target_threshold_sec"] = round(tt, 1)
        out["target_threshold"] = fmt_pace(tt)
        out["threshold_progress_sec"] = round(max(0.0, tempo - tt), 1)
    else:
        # 越野/非标准距离：不评难度，只给配速参考与强度形式
        out["level_key"] = "qualitative"
        out["level_label"] = "按地形/耐力目标处理（不以平路配速评难度）"
        tt = max(150.0, pace)
        out["target_threshold_sec"] = round(tt, 1)
        out["target_threshold"] = fmt_pace(tt)
        out["threshold_progress_sec"] = round(max(0.0, tempo - tt), 1)
    return out


def _forms(km, trail: bool = False) -> dict:
    bl = _baseline_of(km)
    key = bl[0] if bl else None
    if trail or key is None:
        return {
            "specific": "按目标强度的时间口径专项课（如 3×8min 或 2×10min @ 目标强度，RPE 7-8，按实际地形/爬升）",
            "long": "长距离中含 15-25min 接近目标强度",
            "short": "3×6min 或 4×4min @ 目标强度",
        }
    if key == "half":
        return {
            "specific": "3×3km / 4×2km / 6×1600m / 5×1000m（组间 90s-2min 慢跑），或连续节奏 20-25min",
            "long": "长距离 70-90min 中含 20-30min 后段目标配速",
            "short": "3×1600m 或 2×2km",
        }
    if key == "full":
        return {
            "specific": "2×5km / 3×4km / 4×3km（组间 2-3min 慢跑），或连续 30-40min",
            "long": "长距离 90-120min 中含 30-40min 目标配速",
            "short": "3×2km 或 2×3km",
        }
    if key in ("10k", "5k"):
        return {
            "specific": "4×2km / 5×1000m / 6×800m（组间充分慢跑），或连续 15-20min",
            "long": "有氧长距离后加 10-15min 目标配速",
            "short": "4×800m 或 3×1000m",
        }
    return {"specific": "按目标强度的时间口径专项课（3×8min 或 4×5min）", "long": "长距离中含 15-20min 目标强度", "short": "3×6min"}


def target_context(parsed: dict, a: dict, eff: dict, total_weeks=None) -> str:
    """生成写入 LLM 上下文的目标规则块（纯文本）。"""
    tempo = None
    try:
        tempo = float(eff.get("threshold_sec") or eff.get("tempo_sec"))
        easy = float(eff.get("easy_sec"))
        vo2 = float(eff.get("vo2_sec") or 0)
    except Exception:
        easy = vo2 = 0
    km = parsed.get("distance_km")
    forms = _forms(km, bool(parsed.get("is_trail")))
    L = []
    L.append("【目标解析与目标配速（设计课表必须据此执行；与泛泛的“贴合目标赛事”冲突时以本块为准）】")
    L.append(f"- 目标原文：{parsed.get('goal', '')}")
    bits = []
    if parsed.get("distance_name"):
        bits.append(f"{parsed['distance_name']}（{parsed.get('distance_km')} km）")
    if parsed.get("time_str"):
        bits.append(f"目标成绩 {parsed['time_str']}")
    if parsed.get("date"):
        bits.append(f"目标日期 {parsed['date']}" + (f"（约 {total_weeks} 周）" if total_weeks else ""))
    L.append("- 解析结果：" + ("；".join(bits) if bits else "未识别出距离/成绩/日期，按定性目标处理"))
    if not a.get("has_pace"):
        L.append("- 未解析出目标距离+成绩：不设目标配速课，按当前锚点与赛事日期安排周期。")
        L.append("- 注意：若目标原文写了成绩/日期而未识别，按课型锚点保守安排，不自行臆造目标配速。")
        return "\n".join(L)
    pace_str = parsed.get("pace_str") or fmt_pace(parsed.get("pace_sec"))
    delta = a.get("delta_vs_threshold")
    L.append(f"- 目标配速：{pace_str}/km（平均，{parsed.get('time_str', '')} ÷ {parsed.get('distance_km')} km）；其他训练配速仍用当前锚点（easy {fmt_pace(easy)}/km、阈值 {fmt_pace(tempo)}/km、VO2max {fmt_pace(vo2) if vo2 else '—'}/km）。")
    if a.get("level_key") == "aggressive":
        L.append(f"- 差距评估：目标配速比当前阈值锚点快 {abs(delta):g} s/km —— {a.get('level_label')}；按当前锚点，{total_weeks or '本'} 周内达到原目标的现实目标约 {a.get('suggested_time', '—')}（{a.get('suggested_pace')}/km）。")
        L.append(f"- 【硬约束】不得按原目标配速强排课表：所有「目标配速课」按更现实配速 {a.get('work_pace')}/km 执行；overview 与 cycle_summary 必须写明「按当前锚点原目标风险高，建议下调目标至约 {a.get('suggested_time', '—')} 或延长周期」，并给出保守推进方案。")
    else:
        direction = "快" if (delta or 0) > 0 else "慢"
        L.append(f"- 差距评估：目标配速比当前阈值锚点{direction} {abs(delta or 0):g} s/km —— {a.get('level_label')}。")
        if a.get("gap_sec") is not None:
            L.append(f"- 按当前锚点预估该距离现实比赛配速约 {a.get('suggested_pace')}/km（{a.get('suggested_time')}），目标相对它{'慢' if (a['gap_sec'] or 0) >= 0 else '快'} {abs(a['gap_sec']):g} s/km。")
        tt = a.get("target_threshold")
        prog = a.get("threshold_progress_sec") or 0
        if tt:
            if prog > 0.5 and a.get("level_key") != "comfortable":
                L.append(f"- 阈值推进目标：从当前 {fmt_pace(tempo)}/km 在周期内逐步推进到约 {tt}/km（共约 {prog:g} s/km；每 3-4 周前移不超过 3-4 s/km，身体评分/RPE 差时原地维持、不硬追）。")
            elif tt:
                L.append(f"- 阈值锚点：当前 {fmt_pace(tempo)}/km 足以支持该目标（目标阈值参考 {tt}/km），不需要刻意加速锚点，重点补有氧耐力与专项配速。")
    L.append(f"- 目标配速课标准形式：{forms['specific']} @ {a.get('work_pace')}/km（路跑；越野/定向按目标强度与地形换算）。")
    L.append("- 执行规则（写入 overview / weekly_plan / 课表时必须遵守）：")
    L.append(f"  1) 基础期（前约 1/3 周）：不排目标配速课，以当前锚点打底（easy/阈值照常），可加 strides、爬坡技术与力量。")
    L.append(f"  2) 强化期中后段起：每周最多 1 次「目标配速课」替代当周质量课：{forms['specific']} @ {a.get('work_pace')}/km。")
    L.append(f"  3) 专项期：目标配速课为主课（{forms['specific']} @ {a.get('work_pace')}/km），并在 N≥4 时安排 1 次{forms['long']}。")
    L.append(f"  4) 减量期：只保留 1 次短目标配速刺激（{forms['short']} @ {a.get('work_pace')}/km），总量较专项期减 35-45%，赛前 1 天极轻松或休息，比赛日不排训练。")
    L.append(f"  5) 目标配速课写进 session：type 用 threshold/tempo（越野用 trail_tempo），title 写明「目标配速课」，pace 写 {a.get('work_pace')}/km，note 注明「目标配速课（目标 {pace_str}/km）」；其余课型仍严格用【训练课型与方法库】当前锚点，不得整体抬高。")
    L.append("  6) weekly_plan 每条的 focus/key 必须写明该周是否含目标配速课及具体配速（例：「目标配速课 3×3km @4'59\"/km」）；overview 各阶段要体现从当前阈值到目标配速的推进节奏。")
    L.append("  7) 生理与经期规则不变：黄体期降一档（目标配速课缩短组数）、月经期不排质量课/目标配速课；身体评分<70 或 RPE 偏高时，本周改为阈值或轻松课。")
    return "\n".join(L)


def week_rule(parsed: dict, a: dict, phase: str = "", abs_week: int = 0,
              total_weeks: int = 0, week_in_cycle: int = 0, cycle_week_total: int = 0) -> str:
    """按周生成的额外指令：本周该不该排目标配速课。"""
    if not parsed or not a or not a.get("has_pace"):
        return ""
    km = parsed.get("distance_km")
    forms = _forms(km, bool(parsed.get("is_trail")))
    wp = a.get("work_pace")
    phase = phase or ""
    tw = max(1, int(total_weeks or 1))
    frac = abs_week / float(tw) if tw else 0.0
    if "减量" in phase or (abs_week and abs_week >= tw):
        return (f"【本周目标配速任务】本周属于减量/赛前周：只保留最多 1 次短目标配速刺激（{forms['short']} @ {wp}/km，"
                f"黄体期减半），总量较专项期减少 35-45%；赛前 2 天轻松、赛前 1 天极轻松或休息，目标比赛日不排训练。")
    if "专项" in phase:
        return (f"【本周目标配速任务】本周属于专项期：必须安排 1 次目标配速课作为本周质量课（{forms['specific']} @ {wp}/km，"
                f"title 写「目标配速课」，note 注明目标配速）；若本周可训练天数≥4，再加 1 次{forms['long']}；"
                f"黄体期或身体状态差时把组数减 1/3。")
    if "强化" in phase:
        if abs_week >= max(3, int(round(tw * 0.33))):
            return (f"【本周目标配速任务】本周属于强化期中后段：本周质量课安排 1 次目标配速课（{forms['specific']} @ {wp}/km），"
                    f"不再另排阈值课；其余为轻松有氧/越野与力量。黄体期或身体状态差时改回阈值锚点课。")
        return ("【本周目标配速任务】本周属于强化期前段：质量课仍以当前阈值锚点为主，不强制目标配速课；"
                f"如本周主题明确写有目标配速，可按 {forms['short']} @ {wp}/km 安排。")
    if "基础" in phase or frac <= 0.33:
        return "【本周目标配速任务】本周属于基础期：不排目标配速课，按当前锚点打底（easy/阈值/力量/爬坡技术），目标配速仅作远期方向。"
    if frac >= 0.85:
        return (f"【本周目标配速任务】临近比赛：保留 1 次短目标配速刺激（{forms['short']} @ {wp}/km），总量下降，赛前 1-2 天减量。")
    return (f"【本周目标配速任务】按阶段推进：本周质量课可用目标配速课（{forms['specific']} @ {wp}/km）替代阈值课。")
