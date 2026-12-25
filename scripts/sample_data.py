# -*- coding: utf-8 -*-
"""合成示例数据：仅用于首次启动演示，全部为虚构内容，不含任何真实个人信息。

- 首次启动（data/ 为空且无 .initialized 标记）时，server.py 调用 init_if_empty() 写入示例数据；
- 页顶显示「示例数据」横幅与三步配置向导；
- 使用者配置好凭据并同步后，可点「清空示例数据」删除全部示例文件（只删清单内文件，不动用户数据）。
"""
from __future__ import annotations

import json
import math
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "data_sample"
DATA_DIR = ROOT / "data"
SAMPLE_VERSION = 1
BJ = timezone(timedelta(hours=8))


def _iso(d: date) -> str:
    return d.isoformat()


def _week_bounds(d: date) -> tuple[date, date]:
    mon = d - timedelta(days=d.weekday())
    return mon, mon + timedelta(days=6)


def _iso_week(d: date) -> tuple[int, int]:
    th = d - timedelta(days=d.weekday()) + timedelta(days=3)
    return th.isocalendar().year, th.isocalendar().week


def _gpx(points: list[tuple[float, float, float]], name: str) -> str:
    trk = "\n".join(
        f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele></trkpt>'
        for lat, lon, ele in points
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="Buheng Sample Data" xmlns="http://www.topografix.com/GPX/1/1">\n'
        f'  <trk><name>{name}</name><trkseg>\n{trk}\n  </trkseg></trk>\n</gpx>\n'
    )


def _svg(points: list[tuple[float, float, float]], title: str, seed: int) -> str:
    """生成与导出格式一致的示例轨迹 SVG（白底、data-z 心率位置标记）。"""
    w, h = 760, 420
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    lo_lat, hi_lat = min(lats), max(lats)
    lo_lon, hi_lon = min(lons), max(lons)
    span = max(hi_lat - lo_lat, (hi_lon - lo_lon) * 0.75, 0.001)
    pad = 36
    x0, y0 = points[0][1], points[0][0]
    xe, ye = points[-1][1], points[-1][0]

    def xy(lat, lon):
        x = pad + (lon - lo_lon) / (span / 0.75) * (w - 2 * pad)
        y = pad + (hi_lat - lat) / span * (h - 2 * pad)
        return x, y

    rnd = random.Random(seed)
    parts = []
    for i in range(1, len(points)):
        x1, y1 = xy(points[i - 1][0], points[i - 1][1])
        x2, y2 = xy(points[i][0], points[i][1])
        z = min(1.0, max(0.0, 0.35 + 0.3 * math.sin(i / 6.0) + rnd.uniform(-0.05, 0.05)))
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'data-z="{z:.3f}" stroke="#3b82f6" stroke-width="2.2" stroke-linecap="round"/>'
        )
    sx, sy = xy(points[0][0], points[0][1])
    ex, ey = xy(points[-1][0], points[-1][1])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
        f'<rect width="{w}" height="{h}" fill="#fafafa"/>\n'
        f'<text x="10" y="22" font-family="sans-serif" font-size="14" fill="#333">{title}</text>\n'
        + "".join(parts) + "\n"
        f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="5" fill="#0ea5e9" stroke="#fff" stroke-width="1.5"/>\n'
        f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="5" fill="#ef4444" stroke="#fff" stroke-width="1.5"/>\n'
        f'<text x="10" y="{h-8}" font-family="sans-serif" font-size="11" fill="#666">示例轨迹 · 合成数据 · 非真实运动记录</text>\n'
        '</svg>\n'
    )


def build_all(today: date | None = None) -> dict[str, str]:
    """返回 {相对路径: 文本内容}，全部为合成数据，日期相对 today 生成。"""
    today = today or datetime.now(BJ).date()
    rnd = random.Random(20260101)
    files: dict[str, str] = {}

    def put(rel: str, obj):
        files[rel] = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n") if not isinstance(obj, str) else obj

    # ---------- 身体基础 ----------
    put("body.json", {
        "age": 30,
        "resting_hr": 55,
        "resting_hr_source": "manual",
        "resting_hr_synced_at": None,
        "resting_hr_manual_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "hr_max_method": "tanaka",
        "hr_max_manual": None,
        "zone_pct": {"Z1": [0.50, 0.60], "Z2": [0.60, 0.70], "Z3": [0.70, 0.80],
                     "Z4": [0.80, 0.90], "Z5": [0.90, 1.00]},
        "note": "示例数据；请按自己的年龄、静息心率与体感校准。",
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
    })

    days = {}
    for i in range(59, -1, -1):
        d = today - timedelta(days=i)
        s_min = 23 * 60 + rnd.randint(-25, 40)
        dur = 420 + rnd.randint(-45, 65)
        e_min = (s_min + dur) % 1440
        deep = 70 + rnd.randint(-12, 18)
        rem = 95 + rnd.randint(-15, 20)
        awake = 18 + rnd.randint(-6, 12)
        light = dur - deep - rem - awake
        days[_iso(d)] = {
            "resting_hr": 54 + rnd.randint(-3, 4),
            "hr_min": 48 + rnd.randint(-3, 4),
            "hr_max": 158 + rnd.randint(-9, 12),
            "stress_avg": 28 + rnd.randint(-8, 14),
            "body_battery_min": 18 + rnd.randint(-8, 12),
            "body_battery_max": 78 + rnd.randint(-12, 16),
            "body_battery_latest": 52 + rnd.randint(-14, 16),
            "sleep_total_min": dur,
            "sleep_deep_min": deep,
            "sleep_light_min": light,
            "sleep_rem_min": rem,
            "sleep_awake_min": awake,
            "sleep_start_min": s_min,
            "sleep_end_min": e_min,
        }
    put("body_daily.json", {
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "source": "sample_synthetic",
        "history_from": _iso(today - timedelta(days=59)),
        "days": days,
    })

    # ---------- 经期（合成） ----------
    p1 = today - timedelta(days=62)
    p2 = p1 + timedelta(days=28)
    p3 = p2 + timedelta(days=28)
    put("cycle.json", {
        "settings": {"cycle_length": 28, "period_length": 5},
        "source": "sample_synthetic",
        "note": "示例周期，仅用于演示界面；请在「经期记录」中按实际情况修改或清空。",
        "periods": [
            {"start": _iso(p1), "end": _iso(p1 + timedelta(days=4))},
            {"start": _iso(p2), "end": _iso(p2 + timedelta(days=4))},
            {"start": _iso(p3), "end": _iso(p3 + timedelta(days=4))},
        ],
        "ovulation_windows": [],
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
    })

    # ---------- 配速 ----------
    put("配速基准.json", {
        "source": "sample_synthetic",
        "class_rule": "跑步类活动按单次累计上升与下降双阈值拆分：均 <75m 为路跑，任一 ≥75m 为越野。",
        "road_sessions": 4,
        "flat_run_samples": 4,
        "pace_min_sec_per_km": 345,
        "pace_max_sec_per_km": 420,
        "easy_pace_sec_per_km": 390,
        "tempo_pace_sec_per_km": 335,
        "easy_pace_str": "6'30\"",
        "tempo_pace_str": "5'35\"",
        "easy_samples": 2,
        "tempo_samples": 2,
    })
    put("pace_override.json", {
        "easy_sec": 375, "tempo_sec": 330, "easy_str": "6'15\"", "tempo_str": "5'30\"",
        "note": "示例锚点，请在「身体基础 → 配速校准」里按自己的体感修改。",
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "vo2_sec": 295, "vo2_str": "4'55\"",
        "rep_sec": 275, "rep_str": "4'35\"",
        "speed_sec": 250, "speed_str": "4'10\"",
    })

    # ---------- 合成活动与轨迹（中立坐标，不使用真实住址或地名） ----------
    specs = [
        (900000001, "示例公园轻松跑", "running", 6.2, 2100, 24, 22, 142, 28, "road"),
        (900000002, "示例公园节奏跑", "running", 8.0, 2640, 42, 40, 158, 8, "road"),
        (900000003, "示例绿道有氧跑", "street_running", 10.1, 3600, 58, 55, 151, 15, "road"),
        (900000004, "示例丘陵越野跑", "trail_running", 12.4, 5400, 386, 372, 164, 3, "trail"),
        (900000005, "示例山地越野长距离", "trail_running", 18.6, 8100, 720, 698, 161, -6, "trail"),
        (900000006, "示例河岸恢复跑", "running", 5.0, 1830, 18, 18, 138, 34, "road"),
    ]
    acts, gpxs, svgs = [], {}, {}
    base_lat, base_lon = 30.0, 120.0
    for idx, (aid, name, tkey, dist_km, dur_s, gain, loss, hr, day_off, _grp) in enumerate(specs):
        d = today - timedelta(days=day_off)
        st = datetime.combine(d, datetime.min.time(), tzinfo=BJ) + timedelta(hours=7, minutes=idx * 7)
        acts.append({
            "activityId": aid,
            "activityName": name,
            "startTimeLocal": st.strftime("%Y-%m-%d %H:%M:%S"),
            "startTimeGMT": (st - timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
            "activityType": {"typeId": 1 if tkey != "trail_running" else 4,
                             "typeKey": tkey, "parentTypeId": 1},
            "eventType": {"typeId": 0, "typeKey": "training"},
            "isFavorite": False, "isPR": False, "isAutoCalcCalories": True, "isParent": False,
            "distance": dist_km * 1000.0,
            "duration": float(dur_s),
            "elapsedDuration": float(dur_s + 30),
            "averageHR": hr,
            "maxHR": min(190, hr + 24),
            "elevationGain": float(gain),
            "elevationLoss": float(loss),
            "calories": int(dur_s * 0.16),
            "steps": int(dist_km * 1350),
        })
        n = 40
        r = random.Random(1000 + idx)
        pts = []
        lat, lon = base_lat + idx * 0.0015, base_lon + idx * 0.0015
        for j in range(n):
            ang = j * 0.32 + idx
            lat += 0.00055 * math.cos(ang) + r.uniform(-0.00008, 0.00008)
            lon += 0.00070 * math.sin(ang) + r.uniform(-0.00008, 0.00008)
            ele = 20 + gain * (j / n) * 0.6 + 8 * math.sin(j / 4.0)
            pts.append((lat, lon, ele))
        gpxs[f"gpx/{aid}.gpx"] = _gpx(pts, name)
        svgs[f"tracks/{aid}.svg"] = _svg(pts, f"{name}｜{n} 点（示例）", 1000 + idx)
    put("activities/全部活动.json", acts)
    for k, v in gpxs.items():
        files[k] = v
    for k, v in svgs.items():
        files[k] = v

    # ---------- 当前周计划 ----------
    mon, sun = _week_bounds(today)
    wy, wn = _iso_week(today)
    sessions = [
        (1, "有氧跑", "6'15\"–6'35\"/km 轻松有氧 40 分钟（示例）"),
        (3, "阈值间歇", "热身 15 分钟 + 4×800m @5'30\"/km + 放松（示例）"),
        (5, "越野节奏", "缓坡越野 60 分钟，关注爬升与下坡稳定（示例）"),
        (6, "恢复跑", "6'30\" 以外更慢的恢复慢跑 30 分钟（示例）"),
    ]
    days_plan = []
    for i in range(7):
        dd = mon + timedelta(days=i)
        found = next((s for s in sessions if s[0] == i + 1), None)
        days_plan.append({
            "day": i + 1,
            "date": _iso(dd),
            "weekday": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][i],
            "focus": found[1] if found else "休息",
            "track": "road" if (found and found[1] != "越野节奏") else ("trail" if found else "rest"),
            "session": found[2] if found else None,
            "strength": [],
            "rationale": "示例课表：配置好 LLM 与佳明凭据后，点「生成本周计划」替换为按个人数据生成的计划。",
            "past": dd < today,
            "external": False, "external_name": "", "external_group": "",
        })
    put("plan.json", {
        "cycle_summary": "示例计划（非 AI 生成），用于展示页面排版与交互。",
        "pace_basis": {"easy": "6'15\"", "tempo": "5'30\"", "threshold": "5'30\"",
                       "vo2": "4'55\"", "rep": "4'35\"", "speed": "4'10\""},
        "days": days_plan,
        "days_per_week": 4,
        "generated_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "week_key": f"{wy}-W{wn:02d}",
        "week_year": wy, "week_no": wn,
        "week_start": _iso(mon), "week_end": _iso(sun),
        "past_cutoff": _iso(today - timedelta(days=1)),
        "mode": "sample",
    })

    # ---------- 其他台账 ----------
    put("shoes.json", {
        "shoes": [{
            "id": "sample_shoe_01",
            "category": "road",
            "name": "示例路跑鞋（虚构）",
            "note": "示例条目；添加自己的跑鞋后由模型生成参考参数。",
            "status": "sample",
            "spec": {"summary": "虚构示例鞋款，仅用于演示档案排版。", "weight_g": "示例",
                     "drop_mm": "示例", "stack_mm": "示例", "cushion": "示例",
                     "plate": "示例", "sweet_spot_note": "示例", "terrain": "公路",
                     "best_use": "示例", "avoid": "示例", "durability_note": "示例",
                     "match_to_plan": "示例"},
            "error": None,
            "created_at": datetime.now(BJ).isoformat(timespec="seconds"),
        }],
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
    })
    put("rpe.json", [
        {"date": _iso(today - timedelta(days=2)), "activity": "示例公园节奏跑", "rpe": 6, "note": "示例反馈：最后一组略吃力"},
        {"date": _iso(today - timedelta(days=6)), "activity": "示例公园轻松跑", "rpe": 3, "note": "示例反馈：全程鼻呼吸"},
    ])
    put("races.json", {
        "races": [{
            "id": "sample_race_01",
            "date": _iso(today + timedelta(days=45)),
            "end_date": "",
            "location": "示例城市",
            "event": "示例半程马拉松（虚构）",
            "schedule": [],
            "expected_intensity": "A",
            "actual_intensity": "",
            "note": "示例比赛，用于演示临近比赛减量；请改为自己的赛事或删除。",
            "created_at": datetime.now(BJ).isoformat(timespec="seconds"),
        }]
    })
    put("custom_tracks.json", [])
    put("track_groups.json", {"groups": []})
    put("week_plans.json", {})
    put("reviews.json", {})
    put("sync_status.json", {
        "ok": False, "synced_at": None, "duration_s": 0, "new_activities": 0,
        "new_activity_items": [], "new_tracks": 0, "failed_tracks": [],
        "total_activities": 0, "resting_hr": None, "rhr_days": 0,
        "resting_hr_source": "manual", "body_updated": False,
    })
    put("theme.json", {"id": "jade-olive"})

    # ---------- 训练总览（Markdown，展示编译排版） ----------
    put("训练总览.md", f"""# 训练情况总览（示例数据 · 生成于 {_iso(today)}）

> 以下全部为**合成示例数据**，不包含任何真实运动记录或个人信息。配置佳明凭据并点击「同步手表」后，本文件会被真实统计覆盖。

## 一、概览

## 近 30 天（示例）

- 活动 6 次，跨度 {_iso(today - timedelta(days=34))} ~ {_iso(today)}
- 累计距离 60.3 km，累计时长 4.6 h，累计消耗 2982 kcal
- 类型分布：trail_running 2次(31.0km)、running 3次(19.2km)、street_running 1次(10.1km)

| 月份 | 总次数 | 总距离 km | 总时长 min | 路跑次数 | 路跑距离 km | 越野次数 | 越野距离 km | 越野累计上升 m |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 示例月 | 6 | 60.3 | 276 | 4 | 29.3 | 2 | 31.0 | 1106 |

> 拆分口径：跑步类活动按单次累计上升 `elevationGain` 与累计下降 `elevationLoss` 双阈值划分——**两者都 <75m 记为路跑**；**上升或下降任一 ≥75m 记为越野**（纯下坡也算越野）。

- 低爬升路跑（累计上升与下降均 <75m）：4 次，29.3 km，139 min
- 高爬升越野（累计上升或累计下降 ≥75m）：2 次，31.0 km，137 min，累计上升 1106 m / 下降 1070 m

## 二、静息心率基线（近 28 天 · 示例）

- 有效样本 28 天，均值 54.8 ± 1.9 bpm，范围 51–58 bpm
- 说明：示例数据用于展示趋势图，真实值来自佳明日汇总，或可在「身体基础」手动填写。

## 三、配速基准（示例）

- easy 配速 **6'15"/km**、tempo 配速 **5'30"/km**（均可在「配速校准」中按体感修改）
- 速度类锚点单列：VO2max **4'55"/km**、400m 重复 **4'35"/km**、200m 短冲 **4'10"/km**

## 四、数据可用性判断

- 当前为示例数据，共 6 条虚构活动，用于演示训练总览、轨迹卡片与地图叠加。
- 首次使用时请按页面顶部引导依次配置云服务、天地图 Key 与佳明凭据，再点「同步手表」替换为自己的数据。
""")

    put("garmin_workouts/使用说明.txt",
        "示例目录：点击「导出佳明课程 (.fit)」后会在此生成示例训练课程文件与压缩包。\n"
        "用法：USB 连接手表，把 .fit 复制到 GARMIN/NewFiles（或 GARMIN/Workouts），\n"
        "拔线后在手表「训练 → 我的训练 / 训练课程」中选择。\n"
        "课程只进手表本地，不会写进 Garmin Connect 日历。\n")

    manifest = sorted(files.keys()) + [".sample_mode", ".initialized", ".sample_manifest.json"]
    put(".sample_manifest.json", {"version": SAMPLE_VERSION, "files": sorted(files.keys())})
    put(".sample_mode", {"version": SAMPLE_VERSION, "created_at": datetime.now(BJ).isoformat(timespec="seconds"),
                         "notice": "当前 data/ 为合成示例数据，配置完成后可在页顶一键清空。"})
    put(".initialized", {"version": SAMPLE_VERSION, "created_at": datetime.now(BJ).isoformat(timespec="seconds")})
    return files


def _user_files(data_dir: Path) -> list[Path]:
    """排除隐藏标记文件，列出 data/ 下已有的用户文件。"""
    return [p for p in data_dir.rglob("*") if p.is_file() and not p.name.startswith(".")]


def init_if_empty(data_dir: Path = DATA_DIR, today: date | None = None) -> bool:
    """data/ 首次为空时写入示例数据；已有用户数据或已初始化则跳过。"""
    if (data_dir / ".initialized").exists():
        return False
    if _user_files(data_dir):
        (data_dir / ".initialized").write_text('{"reason":"existing_data"}\n', encoding="utf-8")
        return False
    write_to(data_dir, today)
    return True


def is_sample_mode(data_dir: Path = DATA_DIR) -> bool:
    return (data_dir / ".sample_mode").exists()


def clear_sample(data_dir: Path = DATA_DIR) -> int:
    """仅删除示例清单中的文件与空目录，不动使用者后续新增的数据。"""
    mf = data_dir / ".sample_manifest.json"
    try:
        rels = json.loads(mf.read_text(encoding="utf-8")).get("files", [])
    except Exception:
        rels = []
    removed = 0
    for rel in rels:
        p = data_dir / rel
        try:
            if p.is_file():
                p.unlink()
                removed += 1
        except OSError:
            pass
    for marker in (".sample_mode", ".sample_manifest.json"):
        p = data_dir / marker
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    for sub in sorted(data_dir.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if sub.is_dir():
            try:
                sub.rmdir()
            except OSError:
                pass
    return removed


def write_to(target_dir: Path, today: date | None = None) -> int:
    target_dir.mkdir(parents=True, exist_ok=True)
    files = build_all(today)
    for rel, text in files.items():
        p = target_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return len(files)


if __name__ == "__main__":
    import sys
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else SAMPLE_DIR
    n = write_to(out)
    print(f"wrote {n} sample files to {out}")
