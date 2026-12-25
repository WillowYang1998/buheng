# -*- coding: utf-8 -*-
"""拉取全量活动并生成训练情况总览（2026 年以来 + 最近一年）。

运行：python -B fetch_overview.py
输出：data/activities/全部活动.json + data/训练总览.md + data/配速基准.json
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import garmin_client as gc
import pace_engine as pce

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ACT_DIR = DATA / "activities"
BJ = timezone(timedelta(hours=8))


def pace(speed):
    """平均速度(m/s) -> 配速 分/公里 字符串。"""
    if not isinstance(speed, (int, float)) or speed <= 0:
        return "—"
    return pace_sec(1000.0 / speed)


def pace_sec(sec):
    """秒/公里 -> 配速 分'秒" 字符串。"""
    if not isinstance(sec, (int, float)) or sec <= 0:
        return "—"
    m, s = divmod(sec, 60)
    return f"{int(m)}'{s:04.1f}\""


def dur_min(s):
    return s / 60 if isinstance(s, (int, float)) else 0


def typ(a):
    return (a.get("activityType") or {}).get("typeKey", "unknown")


def dstr(a):
    return (a.get("startTimeLocal") or "")[:10]


# 路跑 / 越野分类口径：路跑 = 单次累计上升和累计下降都 <75m；
# 越野 = 累计上升或累计下降任一 ≥75m（纯下坡、上升很小但下降很大的路线也算越野）。
ELEV_THRESHOLD = 75


def elev_pair(a):
    """返回 (累计上升 m, 累计下降 m)，缺省按 0。"""
    g = a.get("elevationGain")
    l = a.get("elevationLoss")
    g = float(g) if isinstance(g, (int, float)) else 0.0
    l = float(l) if isinstance(l, (int, float)) else 0.0
    return g, l


def kind(a):
    """将跑步类活动分为 road / trail / other。"""
    t = typ(a)
    if t not in ("running", "trail_running"):
        return "other"
    g, l = elev_pair(a)
    return "trail" if (g >= ELEV_THRESHOLD or l >= ELEV_THRESHOLD) else "road"


def main(acts=None, today=None, summaries=None):
    # 供服务端增量同步复用：可直接传入已拉取的活动列表与日汇总，today 每次调用时现取（长驻进程里模块级日期会过期）
    today = today or datetime.now(BJ).date()
    if acts is None:
        print("正在拉取全量活动（分页）...")
        acts = gc.all_activities()
    print(f"共拉取 {len(acts)} 条活动，最早 {dstr(acts[-1]) if acts else '—'}，最新 {dstr(acts[0]) if acts else '—'}")
    ACT_DIR.mkdir(parents=True, exist_ok=True)
    (ACT_DIR / "全部活动.json").write_text(
        json.dumps(acts, ensure_ascii=False, indent=1), encoding="utf-8")

    # 2026 年以来
    y2026 = [a for a in acts if dstr(a) >= "2026-01-01"]
    # 最近一年
    year_ago = (today - timedelta(days=365)).isoformat()
    last_year = [a for a in acts if dstr(a) >= year_ago]

    # 静息心率基线（近 28 天：含今天共 28 个自然日，与身体基础页「近 28 天均值」同口径）
    if summaries is None:
        summaries = gc.daily_summaries(
            (today - timedelta(days=27)).isoformat(), today.isoformat())
    rhr_series = []
    for x in summaries:
        v = (x.get("heartRate") or {}).get("restingValue")
        if isinstance(v, (int, float)):
            rhr_series.append((x.get("calendarDate"), v))
    rhr_vals = [v for _, v in rhr_series]

    # 配速基准：只用"路跑且上升、下降都 <40m"的样本反推，避免越野爬升或纯下坡污染配速
    def flat_run(a):
        g, l = elev_pair(a)
        return kind(a) == "road" and g < 40 and l < 40 and (a.get("distance") or 0) > 1000
    runs = [a for a in last_year if flat_run(a)]
    all_paces = sorted(1000.0 / a["averageSpeed"] for a in runs
                       if isinstance(a.get("averageSpeed"), (int, float)) and a["averageSpeed"] > 0)
    # easy/tempo 用配速分位：最慢 1/3 为 easy、最快 1/3 为 tempo（比心率分界更稳健）
    n = len(all_paces)
    easy_pace_secs = all_paces[2 * n // 3:] if n >= 3 else all_paces
    tempo_pace_secs = all_paces[:max(1, n // 3)] if n >= 3 else []
    trail = [a for a in last_year if kind(a) == "trail"]
    road = [a for a in last_year if kind(a) == "road"]
    trail_els = [elev_pair(a)[0] for a in trail]
    trail_des = [elev_pair(a)[1] for a in trail]
    pace_base = {
        "source": "最近一年路跑（累计上升<75m 且累计下降<75m，且升降均<40m）averageSpeed 反推，按配速分位；越野（升或降≥75m）不计入",
        "class_rule": "路跑: 累计上升<75m 且累计下降<75m; 越野: 累计上升≥75m 或 累计下降≥75m",
        "road_sessions": len(road),
        "flat_run_samples": n,
        "pace_min_sec_per_km": round(all_paces[0], 1) if all_paces else None,
        "pace_max_sec_per_km": round(all_paces[-1], 1) if all_paces else None,
        "easy_pace_sec_per_km": round(statistics.median(easy_pace_secs), 1) if easy_pace_secs else None,
        "tempo_pace_sec_per_km": round(statistics.median(tempo_pace_secs), 1) if tempo_pace_secs else None,
        "easy_pace_str": pace_sec(statistics.median(easy_pace_secs)) if easy_pace_secs else "—",
        "tempo_pace_str": pace_sec(statistics.median(tempo_pace_secs)) if tempo_pace_secs else "—",
        "easy_samples": len(easy_pace_secs),
        "tempo_samples": len(tempo_pace_secs),
        "trail_sessions": len(trail),
        "trail_elev_median": round(statistics.median(trail_els), 0) if trail_els else None,
        "trail_elev_total": round(sum(trail_els), 0),
        "trail_descent_median": round(statistics.median(trail_des), 0) if trail_des else None,
        "trail_descent_total": round(sum(trail_des), 0),
        "note": "无 VO2max/LT 设备指标，配速区间为统计反推非生理阈值；越野跑（累计上升或累计下降任一≥75m，含纯下坡）按爬升/下降单独衡量，不计入平路配速",
    }
    (DATA / "配速基准.json").write_text(
        json.dumps(pace_base, ensure_ascii=False, indent=2), encoding="utf-8")

    L = []
    add = L.append
    add(f"# 佳明训练情况总览（步衡 · 生成于 {today.isoformat()}）\n")
    add("> 数据源：佳明中国 Personal API（只读）。全部活动已落盘 `data/activities/全部活动.json`。\n")

    def block(title, arr):
        add(f"\n## {title}\n")
        if not arr:
            add("_无记录_\n")
            return
        d0, d1 = dstr(arr[-1]), dstr(arr[0])
        types = defaultdict(int)
        dist_by_type = defaultdict(float)
        total_dist = 0.0
        total_dur = 0.0
        total_kcal = 0.0
        for a in arr:
            t = typ(a)
            types[t] += 1
            d = (a.get("distance") or 0) / 1000
            dist_by_type[t] += d
            total_dist += d
            total_dur += dur_min(a.get("duration"))
            total_kcal += a.get("calories") or 0
        add(f"- 活动 {len(arr)} 次，跨度 {d0} ~ {d1}")
        add(f"- 累计距离 {total_dist:.1f} km，累计时长 {total_dur/60:.1f} h，累计消耗 {total_kcal:.0f} kcal")
        add(f"- 类型分布：" + "、".join(f"{t} {n}次({dist_by_type[t]:.0f}km)" for t, n in
                                  sorted(types.items(), key=lambda x: -x[1])))

        # 按月（总览 + 按 75m 双阈值拆分：路跑=上升和下降都<75m；越野=上升或下降≥75m）
        bymonth = defaultdict(lambda: {"n": 0, "d": 0.0, "du": 0.0,
                                       "rn": 0, "rd": 0.0, "rdu": 0.0, "rg": 0.0, "rl": 0.0,
                                       "tn": 0, "td": 0.0, "tdu": 0.0, "tg": 0.0, "tl": 0.0})
        for a in arr:
            m = dstr(a)[:7]
            if not m or m < "2000-01":
                continue
            row = bymonth[m]
            row["n"] += 1
            row["d"] += (a.get("distance") or 0) / 1000
            row["du"] += dur_min(a.get("duration"))
            k = kind(a)
            g, l = elev_pair(a)
            if k == "road":
                row["rn"] += 1
                row["rd"] += (a.get("distance") or 0) / 1000
                row["rdu"] += dur_min(a.get("duration"))
                row["rg"] += g
                row["rl"] += l
            elif k == "trail":
                row["tn"] += 1
                row["td"] += (a.get("distance") or 0) / 1000
                row["tdu"] += dur_min(a.get("duration"))
                row["tg"] += g
                row["tl"] += l
        add("\n| 月份 | 总次数 | 总距离 km | 总时长 min | 路跑(升降均<75m) 次数 | 路跑距离 km | 路跑时长 min | 越野(升或降≥75m) 次数 | 越野距离 km | 越野时长 min | 越野累计上升 m | 越野累计下降 m |")
        add("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for m in sorted(bymonth):
            r = bymonth[m]
            add(f"| {m} | {r['n']} | {r['d']:.1f} | {r['du']:.0f} | "
                f"{r['rn']} | {r['rd']:.1f} | {r['rdu']:.0f} | "
                f"{r['tn']} | {r['td']:.1f} | {r['tdu']:.0f} | "
                f"{r['tg']:.0f} | {r['tl']:.0f} |")
        add("\n> 拆分口径：跑步类活动按单次累计上升 `elevationGain` 与累计下降 `elevationLoss` 双阈值划分——"
            "**两者都 <75m 记为路跑**；**上升或下降任一 ≥75m 记为越野**（纯下坡、上升小但下降大的路线也算越野）；"
            "其他类型（如游泳）只计入总次数/总距离/总时长。")

        # 拆分合计
        rn_ = sum(r["rn"] for r in bymonth.values())
        rd_ = sum(r["rd"] for r in bymonth.values())
        rdu_ = sum(r["rdu"] for r in bymonth.values())
        rg_ = sum(r["rg"] for r in bymonth.values())
        rl_ = sum(r["rl"] for r in bymonth.values())
        tn_ = sum(r["tn"] for r in bymonth.values())
        td_ = sum(r["td"] for r in bymonth.values())
        tdu_ = sum(r["tdu"] for r in bymonth.values())
        tg_ = sum(r["tg"] for r in bymonth.values())
        tl_ = sum(r["tl"] for r in bymonth.values())
        add(f"- 低爬升路跑（累计上升与累计下降均 <75m）：{rn_} 次，{rd_:.1f} km，{rdu_:.0f} min，累计上升 {rg_:.0f} m / 下降 {rl_:.0f} m")
        add(f"- 高爬升越野（累计上升或累计下降 ≥75m）：{tn_} 次，{td_:.1f} km，{tdu_:.0f} min，累计上升 {tg_:.0f} m / 下降 {tl_:.0f} m")

        # 心率区间（按路跑 / 越野拆分，再给合计）
        def zone_sum(items):
            z = [0.0] * 5
            cnt = 0
            for a in items:
                zs = [a.get(f"hrTimeInZone_{i}") for i in range(1, 6)]
                if all(isinstance(v, (int, float)) for v in zs):
                    cnt += 1
                    for i in range(5):
                        z[i] += zs[i]
            return z, cnt

        def zone_line(label, items):
            z, cnt = zone_sum(items)
            if not cnt:
                return None
            tot = sum(z) or 1
            return (f"- 心率区间停留·{label}（{cnt} 次有区间数据）：" +
                    " / ".join(f"Z{i+1} {z[i]/60:.0f}min({z[i]/tot*100:.0f}%)" for i in range(5)))

        zlines = []
        for label, kk in (("路跑", "road"), ("越野", "trail"), ("合计", None)):
            items = arr if kk is None else [a for a in arr if kind(a) == kk]
            ln = zone_line(label, items)
            if ln:
                zlines.append(ln)
        if zlines:
            add("")
            for ln in zlines:
                add(ln)

    add("## 一、概览")
    block("2026 年以来（2026-01-01 至今）", y2026)
    block("最近一年（" + year_ago + " 至今）", last_year)

    add("\n## 二、静息心率基线（近 28 天）")
    if rhr_vals:
        mean = statistics.mean(rhr_vals)
        sd = statistics.pstdev(rhr_vals) if len(rhr_vals) > 1 else 0
        add(f"- 有效样本 {len(rhr_vals)} 天，均值 {mean:.1f} ± {sd:.1f} bpm，"
            f"范围 {min(rhr_vals):.0f}–{max(rhr_vals):.0f} bpm")
        add(f"- 最近 {len(rhr_series)} 天序列：" + "、".join(f"{d[5:]} {v:.0f}" for d, v in rhr_series[-14:]))
    else:
        add("- 近 28 天无静息心率记录")

    add("\n## 三、配速基准（步衡计划生成输入）")
    add("- 分类口径：路跑＝累计上升与累计下降均 <75m；越野＝累计上升或累计下降任一 ≥75m（纯下坡也算越野）")
    add(f"- 最近一年跑类：路跑 {pace_base.get('road_sessions')} 次 / 越野 {pace_base.get('trail_sessions')} 次")
    add(f"- 平路跑样本 {pace_base['flat_run_samples']} 次（路跑中上升、下降均 <40m 且 >1km），配速跨度 "
        f"{pace_base.get('pace_min_sec_per_km')}–{pace_base.get('pace_max_sec_per_km')} 秒/km")
    add(f"- easy 配速 **{pace_base['easy_pace_str']}/km**（最慢 1/3 分位，样本 {pace_base['easy_samples']}）")
    add(f"- tempo 配速 **{pace_base['tempo_pace_str']}/km**（最快 1/3 分位，样本 {pace_base['tempo_samples']}）")
    _eff = pce.effective()
    if _eff.get("source") == "user":
        add(f"- **当前计划使用（自报体感校准，优先于上面统计值）**：easy **{_eff['easy']}/km**、tempo **{_eff['tempo']}/km**"
            + (f"（备注：{_eff.get('note')}）" if _eff.get("note") else ""))
    add(f"- 越野跑 {pace_base['trail_sessions']} 次，累计上升中位 {pace_base.get('trail_elev_median')}m/次、"
        f"累计下降中位 {pace_base.get('trail_descent_median')}m/次，总上升 {pace_base.get('trail_elev_total')}m / "
        f"总下降 {pace_base.get('trail_descent_total')}m —— 越野按爬升与下降衡量，不计入平路配速")
    add(f"- 说明：{pace_base['note']}")

    add("\n## 四、数据可用性判断")
    add(f"- 全量活动 {len(acts)} 条，最早 {dstr(acts[-1]) if acts else '—'} —— 历史充足，可做周期化与趋势分析。")
    if len(rhr_vals) < 10:
        add("- 静息心率样本偏少，基线参考性有限。")
    add("- Instinct 1 代不产生 Firstbeat 衍生指标（训练状态/负荷/VO2max/恢复时间），"
        "本总览仅基于基础指标，属预期限制，非接口缺失。")

    out = DATA / "训练总览.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"已生成: {out}")
    print(f"配速基准: easy {pace_base['easy_pace_str']}/km, tempo {pace_base['tempo_pace_str']}/km")
    print(f"RHR 基线样本: {len(rhr_vals)} 天")


if __name__ == "__main__":
    main()
