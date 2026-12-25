# -*- coding: utf-8 -*-
"""比赛日历：已报名比赛管理 + 比赛日硬约束 + 临近比赛减量。

数据保存在 data/races.json（本机）：
  {"races": [{"id","date","end_date","location","event","schedule","note","created_at"}]}
  date=开始日期；end_date=结束日期（单日赛与 date 相同）。
  schedule=[{"date","subs":[...]}]：定向越野按日期登记的二级项目（可多日逐日不同）；
    多日赛只有 subs 非空的日期才算比赛日（未列/空 = 当日无比赛、照常排课）；
    旧记录无 schedule 时，多日赛仍按 date~end_date 每一天为比赛日，单日赛 date 当天即比赛日。
  注：expected_intensity / actual_intensity 为旧字段，仅保留兼容，不再展示也不参与计划。

规则（与「目标训练」的长期目标区分：这里是短期的已报名比赛）：
- 比赛日（倒数 0 天）：不排任何训练（session=null, strength=[]，focus="比赛"），不计入本周可训练天数。
- 倒数 1–2 天：取消质量课与力量，缩短为 15/25 分钟轻松跑（代码强制）。
- 倒数 3–4 天：取消 VO2max 间歇（改为轻松有氧 30 分钟），间歇组数压到 ≤4，总量提示减约 25%。
- 倒数 5–7 天：通过 build_context 注入给模型，训练量减约 20%，保留少量阈值刺激。
- 比赛周与「每周必须 1 次结构化质量课」冲突时以减量为先（plan_engine 会跳过质量课兜底）。
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RACES_FILE = DATA / "races.json"
BJ = timezone(timedelta(hours=8))
INTENSITIES = ["低", "中", "高", "极高"]
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
ORIENT_SUBS = ["长距离", "中距离", "短距离", "百米", "短距离接力", "接力赛", "室内定向", "团队赛", "积分赛", "夜间定向"]


def _now():
    return datetime.now(BJ)


def _parse(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def load() -> list:
    if not RACES_FILE.exists():
        return []
    try:
        d = json.loads(RACES_FILE.read_text(encoding="utf-8"))
        arr = d.get("races") if isinstance(d, dict) else d
        out = [x for x in (arr or []) if isinstance(x, dict) and x.get("date")]
    except Exception:
        return []
    out.sort(key=lambda x: str(x.get("date") or ""))
    return out


def save(races):
    DATA.mkdir(parents=True, exist_ok=True)
    RACES_FILE.write_text(json.dumps({"races": races}, ensure_ascii=False, indent=1), encoding="utf-8")


def load_with_extra(extra=None) -> list:
    """已登记比赛 + 额外虚拟比赛（如目标训练的目标赛事，不写入 races.json）。

    与真实比赛同一天的虚拟比赛会被忽略（避免同一天重复计算/重复展示）。
    """
    races = list(load())
    if not extra:
        return races
    real_dates = {_parse(r.get("date")) for r in races}
    for r in extra:
        if not isinstance(r, dict) or not r.get("date"):
            continue
        d0 = _parse(r.get("date"))
        if not d0 or d0 in real_dates:
            continue
        races.append(r)
    races.sort(key=lambda x: str(x.get("date") or ""))
    return races


def _span(r: dict):
    """返回 (开始日期, 结束日期)；兼容没有 end_date 的旧记录。"""
    d0 = _parse(r.get("date"))
    if not d0:
        return None
    d1 = _parse(r.get("end_date")) or d0
    if d1 < d0:
        d1 = d0
    return d0, d1


def is_multi(r: dict) -> bool:
    sp = _span(r)
    return bool(sp and sp[1] > sp[0])


def _norm_subs(raw) -> list:
    """规范化二级项目列表：只保留合法子项，按固定顺序排列；同一子项可重复（N 次 = 当天 N 场）。"""
    cnt = {}
    if isinstance(raw, list):
        for x in raw:
            if isinstance(x, str):
                v = x.strip()
                if v in ORIENT_SUBS:
                    cnt[v] = cnt.get(v, 0) + 1
    out = []
    for x in ORIENT_SUBS:
        out.extend([x] * cnt.get(x, 0))
    return out


def fmt_subs(subs) -> str:
    """把子项列表拼成展示文本：同项多场写作「短距离×2」，按固定顺序。如 短距离×2、百米"""
    cnt = {}
    for x in (subs or []):
        cnt[x] = cnt.get(x, 0) + 1
    parts = []
    for x in ORIENT_SUBS:
        n = cnt.get(x, 0)
        if n:
            parts.append(f"{x}×{n}" if n > 1 else x)
    return "、".join(parts)


def _clean_schedule(raw, start_iso, end_iso):
    """规范化 schedule：仅保留区间内日期与合法子项（保持固定顺序；允许重复以表示同一天多场）。"""
    d0 = _parse(start_iso)
    d1 = _parse(end_iso) or d0
    if not d0 or not isinstance(raw, list):
        return []
    if d1 < d0:
        d1 = d0
    seen = {}
    for it in raw:
        if not isinstance(it, dict):
            continue
        d = _parse(it.get("date"))
        if not d or d < d0 or d > d1:
            continue
        seen[d.isoformat()] = _norm_subs(it.get("subs"))
    return [{"date": iso, "subs": seen[iso]} for iso in sorted(seen)]


def day_schedule(r: dict) -> dict:
    """返回 {date: subs 或 None}，仅包含真正的比赛日。
    subs 为二级项目列表（定向越野逐日登记）；None 表示当天按整场 event 处理（非定向/旧多日记录）。
    多日定向越野按 schedule 中 subs 非空的日期为比赛日，其余日期无比赛；
    无 schedule 的旧记录：多日按区间每天、单日按当天。
    """
    sp = _span(r)
    if not sp:
        return {}
    d0, d1 = sp
    total = (d1 - d0).days + 1
    if total == 1:
        sch = r.get("schedule")
        if isinstance(sch, list):
            for it in sch:
                if isinstance(it, dict) and _parse(it.get("date")) == d0:
                    subs = _norm_subs(it.get("subs"))
                    if subs:
                        return {d0: subs}
        return {d0: None}
    sch = r.get("schedule")
    if isinstance(sch, list) and len(sch) > 0:
        out = {}
        for it in sch:
            if not isinstance(it, dict):
                continue
            d = _parse(it.get("date"))
            if not d or d < d0 or d > d1:
                continue
            subs = _norm_subs(it.get("subs"))
            if subs:
                out[d] = subs
        if out:
            return out
    return {d0 + timedelta(days=i): None for i in range(total)}


def race_days(r: dict) -> list:
    """真正需要按比赛日处理的日期列表（升序）。"""
    return sorted(day_schedule(r).keys())


def day_event_label(r: dict, subs) -> str:
    if subs:
        txt = fmt_subs(subs)
        return "定向越野，" + txt if txt else str(r.get("event") or "比赛")
    return str(r.get("event") or "比赛")


def event_from_schedule(base_event, schedule) -> str:
    """按日期顺序汇总二级项目生成 event 文本（同一日期内保持固定子项顺序，跨日按最早出现次序）。
    仅用于定向越野（base_event 以「定向越野」开头）；无 schedule 或无任何子项时原样返回 base_event。
    """
    base = str(base_event or "").strip()
    if not base.startswith("定向越野") or not isinstance(schedule, list) or not schedule:
        return base
    order = []          # 子项首次出现的先后（按日期）
    total = {}          # 整个赛期内的场次总数
    for it in sorted((x for x in schedule if isinstance(x, dict)), key=lambda x: str(x.get("date") or "")):
        for sub in _norm_subs(it.get("subs")):
            if sub not in order:
                order.append(sub)
            total[sub] = total.get(sub, 0) + 1
    if not order:
        return base
    parts = [f"{x}×{total[x]}" if total[x] > 1 else x for x in order]
    return "定向越野，" + "、".join(parts)


def event_label(r: dict) -> str:
    """展示用项目文本：有逐日赛程时按日期顺序汇总，否则沿用 event。"""
    ev = event_from_schedule(r.get("event"), r.get("schedule"))
    return ev or str(r.get("event") or "比赛")


def _norm(body: dict) -> dict:
    ds = str(body.get("date") or "").strip()[:10]
    if not _parse(ds):
        raise RuntimeError("比赛日期无效（格式 YYYY-MM-DD）")
    de = str(body.get("end_date") or "").strip()[:10] or ds
    if not _parse(de):
        raise RuntimeError("结束日期无效（格式 YYYY-MM-DD）")
    if _parse(de) < _parse(ds):
        raise RuntimeError("结束日期不能早于开始日期")
    exp = str(body.get("expected_intensity") or "").strip()
    if exp and exp not in INTENSITIES:
        raise RuntimeError("预计强度需为：低 / 中 / 高 / 极高（或留空）")
    act = str(body.get("actual_intensity") or "").strip()
    if act and act not in INTENSITIES:
        raise RuntimeError("实际强度需为：低 / 中 / 高 / 极高（或留空）")
    sched = _clean_schedule(body.get("schedule"), ds, de)
    ev = str(body.get("event") or "").strip()[:60]
    ev = event_from_schedule(ev, sched) or ev
    return {
        "date": ds,
        "end_date": de,
        "location": str(body.get("location") or "").strip()[:40],
        "event": ev,
        "schedule": sched,
        "expected_intensity": exp,
        "actual_intensity": act,
        "note": str(body.get("note") or "").strip()[:200],
    }


def add(body: dict):
    races = load()
    item = _norm(body)
    item["id"] = "r" + uuid.uuid4().hex[:10]
    item["created_at"] = _now().isoformat(timespec="seconds")
    races.append(item)
    races.sort(key=lambda x: str(x.get("date") or ""))
    save(races)
    return races, item


def update(rid: str, body: dict):
    races = load()
    hit = False
    for r in races:
        if r.get("id") == rid:
            hit = True
            if "actual_intensity" in body:
                v = str(body.get("actual_intensity") or "").strip()
                if v and v not in INTENSITIES:
                    raise RuntimeError("实际强度需为：低 / 中 / 高 / 极高（或留空）")
                r["actual_intensity"] = v
            if "expected_intensity" in body:
                v = str(body.get("expected_intensity") or "").strip()
                if v and v not in INTENSITIES:
                    raise RuntimeError("预计强度需为：低 / 中 / 高 / 极高（或留空）")
                r["expected_intensity"] = v
            if "date" in body or "end_date" in body:
                ds = str(body.get("date", r.get("date")) or "").strip()[:10]
                de = str(body.get("end_date", r.get("end_date") or ds) or ds).strip()[:10]
                if not _parse(ds):
                    raise RuntimeError("比赛日期无效")
                if not _parse(de):
                    raise RuntimeError("结束日期无效")
                if _parse(de) < _parse(ds):
                    raise RuntimeError("结束日期不能早于开始日期")
                r["date"] = ds
                r["end_date"] = de
            if "schedule" in body or "date" in body or "end_date" in body:
                raw = body["schedule"] if "schedule" in body else (r.get("schedule") or [])
                r["schedule"] = _clean_schedule(raw, r.get("date"), r.get("end_date") or r.get("date"))
            if "location" in body:
                r["location"] = str(body.get("location") or "").strip()[:40]
            if "event" in body:
                r["event"] = str(body.get("event") or "").strip()[:60]
            if "note" in body:
                r["note"] = str(body.get("note") or "").strip()[:200]
            # 兜底：有逐日赛程时，event 一律按日期顺序重排（否则保持原值）
            if isinstance(r.get("schedule"), list) and r.get("schedule"):
                r["event"] = event_from_schedule(r.get("event"), r.get("schedule")) or str(r.get("event") or "")
            break
    if not hit:
        raise RuntimeError("未找到该比赛")
    races.sort(key=lambda x: str(x.get("date") or ""))
    save(races)
    return races


def delete(rid: str):
    races = [r for r in load() if r.get("id") != rid]
    save(races)
    return races


def dates_in(start: date, days: int = 7) -> set:
    """[start, start+days) 内的比赛日期集合（ISO）；多日赛仅计真正有比赛的日期。"""
    end = start + timedelta(days=days - 1)
    out = set()
    for r in load():
        for d in race_days(r):
            if start <= d <= end:
                out.add(d.isoformat())
    return out


def context(start: date, days: int = 21, extra=None) -> str:
    """供 build_context 注入的比赛信息与减量硬约束。extra=额外虚拟比赛（目标赛事）。"""
    races = load_with_extra(extra)
    if not races:
        return "【已报名比赛】暂无已登记的比赛。"
    lines = []
    for r in races:
        sp = _span(r)
        if not sp:
            continue
        rd, re_ = sp
        dmap = day_schedule(r)
        if not dmap:
            continue
        active = sorted(dmap)
        first_day = active[0]
        k = (first_day - start).days
        total = (re_ - rd).days + 1
        span_ok = re_ >= start and (rd - start).days < days
        if not span_ok:
            continue
        if k >= 0:
            cd = f"倒数 {k} 天（按首个比赛日 {first_day.isoformat()} 计）" if first_day != rd else f"倒数 {k} 天"
        else:
            cd = "进行中"
        meta = f"{r.get('location') or '—'} · {event_label(r)}"
        if total > 1 or len(active) > 1:
            detail_bits = []
            for d in active:
                label = day_event_label(r, dmap.get(d))
                detail_bits.append(f"{d.isoformat()} {label}")
            line = (f"- {rd.isoformat()} 至 {re_.isoformat()}（{WEEKDAY_CN[rd.weekday()]}～{WEEKDAY_CN[re_.weekday()]}，"
                    f"多日赛共 {len(active)} 个比赛日，{cd}）{meta}；比赛日：{'；'.join(detail_bits)}")
            if len(active) < total:
                line += "；区间内其余日期没有比赛，按普通日期正常排课"
            lines.append(line)
        else:
            lines.append(f"- {first_day.isoformat()}（{WEEKDAY_CN[first_day.weekday()]}，{cd}）{meta}")
    if not lines:
        return f"【已报名比赛】未来 {days} 天内没有已登记的比赛。"
    return ("【已报名比赛与比赛日硬约束（优先于常规课表要求）】\n" + "\n".join(lines) + "\n"
            "- 比赛日当天（倒数 0 天）严禁安排任何训练：session=null、strength=[]、focus=\"比赛\"、track=\"无\"，"
            "rationale 写「比赛日：不排训练…」；比赛日不计入「本周可训练 N 天」，也不要拿别的训练日去补它。\n"
            "- 多日赛：上面列出的每一个比赛日都按比赛日处理，均不排任何训练、也不要用其他日期去补；"
            "比赛期中没有比赛安排的日期按普通日期正常排课。减量倒数从首个比赛日开始算。\n"
            "- 同一天有多场比赛（如「短距离×2」）：仍只算一个比赛日，不排训练、不重复扣天数；"
            "但当日负荷明显更高，rationale 要写明当日场次，且随后 1–2 天优先安排恢复/轻松课。\n"
            "- 倒数 1 天：只允许 15–20 分钟极轻松慢跑 + 3–4 次短加速，或直接休息；不排质量课、不排力量。\n"
            "- 倒数 2 天：轻松跑 20–30 分钟；不排质量课、不排力量。\n"
            "- 倒数 3–4 天：不排 VO2max / 最大强度间歇；总量比平时减少约 25%，最多保留 1 次短阈值（≤4 组）。\n"
            "- 倒数 5–7 天：训练量减少约 20%，保留少量阈值刺激即可，不追强度、不排长距离。\n"
            "- 比赛周若与「每周至少 1 次结构化质量课」冲突，以减量为先（比赛周可以不排质量课）；赛后 1–2 天以恢复或休息为主。\n"
            "- 在受影响日期的 rationale 写明「距比赛 X 天，按减量调整」。")


# ---------- 课表强制规则 ----------

def _is_quality_session(s) -> bool:
    if not isinstance(s, dict):
        return False
    t = str(s.get("type") or "").lower()
    if t in ("threshold", "vo2", "vo2max", "tempo", "fartlek", "trail_tempo", "hill"):
        return True
    for g in (s.get("segments") or []):
        if isinstance(g, dict) and str(g.get("phase") or "") != "strides":
            try:
                if int(g.get("reps") or 0) >= 2:
                    return True
            except Exception:
                pass
    return False


def _short_easy(minutes: int, eff: dict | None = None) -> dict:
    eff = eff or {}
    rec = eff.get("recovery") or eff.get("easy") or "6'30\""
    easy = eff.get("easy") or "6'00\""
    warm, cool = 3, 3
    main = max(6, int(minutes) - warm - cool)
    return {
        "type": "recovery",
        "title": f"赛前放松跑 {warm + main + cool} 分钟",
        "total_min": warm + main + cool,
        "segments": [
            {"phase": "warmup", "min": warm, "pace": f"{rec}/km", "hr": "Z1-Z2", "note": "慢慢启动，呼吸放轻"},
            {"phase": "main", "min": main, "pace": f"{easy}/km", "hr": "Z1-Z2", "note": "极轻松，能鼻呼吸/完整说话；不要追配速"},
            {"phase": "cooldown", "min": cool, "pace": "走", "hr": "Z1", "note": "收操放松"},
        ],
        "elevation": None,
    }


def _recount_total(s: dict):
    segs = s.get("segments") or []
    tot = 0.0
    has = False
    for g in segs:
        if not isinstance(g, dict):
            continue
        try:
            m = float(g.get("min") or 0)
        except Exception:
            m = 0.0
        if m <= 0:
            continue
        has = True
        try:
            reps = int(g.get("reps") or 0)
        except Exception:
            reps = 0
        if reps >= 2:
            try:
                rest = float(g.get("rest_min") or 0)
            except Exception:
                rest = 0.0
            tot += reps * (m + rest)
        else:
            tot += m
    if has:
        s["total_min"] = int(round(tot))


def _cap_reps(s: dict, max_reps: int = 4, max_min: float | None = None):
    changed = False
    for g in (s.get("segments") or []):
        if not isinstance(g, dict):
            continue
        try:
            reps = int(g.get("reps") or 0)
        except Exception:
            reps = 0
        if reps > max_reps:
            g["reps"] = max_reps
            changed = True
    if max_min:
        try:
            cur = float(s.get("total_min") or 0)
        except Exception:
            cur = 0.0
        if cur > max_min:
            # 按比例压缩各段时长（保留 reps 不变，压缩单组/热身时长）
            segs = [g for g in (s.get("segments") or []) if isinstance(g, dict)]
            tot = 0.0
            for g in segs:
                try:
                    m = float(g.get("min") or 0)
                except Exception:
                    m = 0.0
                reps = int(g.get("reps") or 0) if g.get("reps") else 0
                if m > 0:
                    tot += reps * (m + (float(g.get("rest_min") or 0) if reps >= 2 else 0)) if reps >= 2 else m
            if tot > 0:
                scale = max_min / tot
                for g in segs:
                    if g.get("min") is not None:
                        g["min"] = round(float(g.get("min") or 0) * scale, 1)
            changed = True
    if changed:
        _recount_total(s)


def apply_day_rules(days: list, eff: dict | None = None, extra=None):
    """对 7 天课表原地应用比赛日硬约束 + 赛前减量（由 plan_engine 在归一化时调用）。

    extra=额外虚拟比赛（目标训练的目标赛事），与真实比赛同等对待但不落盘。
    """
    races = load_with_extra(extra)
    if not races:
        return
    rd = []
    for r in races:
        dmap = day_schedule(r)
        if not dmap:
            continue
        active = sorted(dmap)
        rd.append((active, dmap, r))
    if not rd:
        return
    for d in days:
        if not isinstance(d, dict) or d.get("past"):
            continue
        dd = _parse(d.get("date"))
        if not dd:
            continue
        # 1) 当天是某场比赛的比赛日（多日赛只有登记了项目的日期才算）
        hit = None
        for active, dmap, r in rd:
            if dd in dmap:
                hit = (active, dmap, r)
                break
        if hit:
            active, dmap, race = hit
            total = len(active)
            idx = active.index(dd) + 1
            subs = dmap.get(dd)
            d["race_countdown"] = 0
            d.update({
                "session": None, "strength": [], "focus": "比赛", "track": "无",
                "race": True,
                "race_location": race.get("location", ""),
                "race_event": day_event_label(race, subs),
            })
            for kk in ("race_intensity", "race_day_subs"):
                d.pop(kk, None)
            if subs:
                d["race_day_subs"] = subs
                d["race_day_count"] = len(subs)
            else:
                d.pop("race_day_count", None)
            same_day = f"当日 {len(subs)} 场" if subs and len(subs) > 1 else ""
            if total > 1:
                d["race_day_index"] = idx
                d["race_day_total"] = total
                d["rationale"] = (f"比赛日（多日赛第 {idx}/{total} 个比赛日{('，' + same_day) if same_day else ''}）："
                                  "不排训练，按比赛强度发挥；赛后优先恢复。")
            else:
                for kk in ("race_day_index", "race_day_total"):
                    d.pop(kk, None)
                d["rationale"] = (f"比赛日（{same_day}）：不排训练，按比赛强度发挥；赛后优先恢复。" if same_day
                                  else "比赛日：不排训练，按比赛强度发挥；赛后优先恢复。")
            continue
        # 2) 赛前倒数：取首个比赛日在当天之后、最近的一场比赛
        nxt = None
        for active, dmap, r in rd:
            first = active[0]
            diff = (first - dd).days
            if 0 < diff <= 14 and (nxt is None or diff < nxt[0]):
                nxt = (diff, first, r)
        if not nxt:
            continue
        k, _rdt, race = nxt
        d["race_countdown"] = k
        if k <= 2:
            if d.get("strength"):
                d["strength"] = []
            if isinstance(d.get("session"), dict):
                mins = 15 if k == 1 else 25
                old_r = d.get("rationale") or ""
                d["session"] = _short_easy(mins, eff)
                d["focus"] = "恢复"
                d["track"] = "路跑"
                phase_hint = "今日黄体期，强度与时长再降一档。" if "黄体期" in old_r else ""
                d["rationale"] = (f"距比赛 {k} 天：赛前减量，取消质量课与力量，只做 {mins} 分钟极轻松慢跑，"
                                  f"保持动作感觉、不产生疲劳。{phase_hint}")
            continue
        if k <= 4:
            s = d.get("session")
            if isinstance(s, dict):
                t = str(s.get("type") or "").lower()
                if t in ("vo2", "vo2max"):
                    d["session"] = _short_easy(30, eff)
                    d["focus"] = "有氧"
                    d["track"] = "路跑"
                    d["rationale"] = ((d.get("rationale") or "").rstrip() +
                                      f"（距比赛 {k} 天：取消 VO2max 间歇，改为轻松有氧 30 分钟。）").strip()
                else:
                    _cap_reps(s, max_reps=4, max_min=40)
                    if _is_quality_session(s):
                        d["rationale"] = ((d.get("rationale") or "").rstrip() +
                                          f"（距比赛 {k} 天：减量，间歇组数/时长已压缩。）").strip()
            continue
        # k 5–14：只由 context 提示减量，不强制改课表
