# -*- coding: utf-8 -*-
"""批量下载活动 FIT，导出 GPX + 离线 SVG 轨迹图。

用法：
  python -B export_tracks.py                 # 导出最近一年所有跑步类活动
  python -B export_tracks.py --ids 673996764 # 指定活动 ID
  python -B export_tracks.py --limit 5       # 只处理最近 N 条

输出：
  data/fit/<id>.fit        原始 FIT
  data/gpx/<id>.gpx        GPX 1.1 轨迹
  data/tracks/<id>.svg     离线轨迹图（等距投影，色标按心率）
  data/tracks/轨迹汇总.html  可点开的汇总页
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import garmin_client as gc
import theme as _theme

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
FIT_DIR = DATA / "fit"
GPX_DIR = DATA / "gpx"
TRACK_DIR = DATA / "tracks"
SEMICIRCLE = 2 ** 31


def semicircle_to_deg(v):
    return v * 180.0 / SEMICIRCLE if isinstance(v, (int, float)) else None


def parse_fit(fit_bytes: bytes):
    from fitparse import FitFile
    ff = FitFile(fit_bytes)
    pts = []
    for m in ff.get_messages("record"):
        g = m.get_values()
        lat = semicircle_to_deg(g.get("position_lat"))
        lon = semicircle_to_deg(g.get("position_long"))
        if lat is None or lon is None:
            continue
        pts.append({
            "lat": lat, "lon": lon,
            "time": g.get("timestamp"),
            "hr": g.get("heart_rate"),
            "ele": g.get("enhanced_altitude"),
            "dist": g.get("distance"),
            "speed": g.get("enhanced_speed"),
        })
    return pts


def to_gpx(pts, activity_name, out_path):
    import gpxpy
    import gpxpy.gpx
    gpx = gpxpy.gpx.GPX()
    gpx.name = activity_name
    track = gpxpy.gpx.GPXTrack()
    seg = gpxpy.gpx.GPXTrackSegment()
    for p in pts:
        if p["time"] is None:
            continue
        seg.points.append(gpxpy.gpx.GPXTrackPoint(
            latitude=p["lat"], longitude=p["lon"],
            elevation=p["ele"], time=p["time"],
        ))
    track.segments.append(seg)
    gpx.tracks.append(track)
    out_path.write_text(gpx.to_xml(), encoding="utf-8")


def to_svg(pts, activity_name, out_path, w=760, h=420, pad=30):
    """等距投影轨迹图，颜色按心率分段。纯标准库，离线可看。"""
    if not pts:
        return
    lats = [p["lat"] for p in pts]
    lons = [p["lon"] for p in pts]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    # 等距投影：按纬度修正经度比例
    cos_lat = max(0.01, abs(__import__("math").cos(__import__("math").radians((min_lat + max_lat) / 2))))
    span_x = (max_lon - min_lon) * cos_lat
    span_y = (max_lat - min_lat)
    scale = min((w - 2 * pad) / span_x if span_x > 0 else 1e9,
                (h - 2 * pad) / span_y if span_y > 0 else 1e9)
    ox = (w - span_x * scale) / 2
    oy = (h - span_y * scale) / 2

    def xy(p):
        x = ox + (p["lon"] - min_lon) * cos_lat * scale
        y = h - oy - (p["lat"] - min_lat) * scale
        return x, y

    hrs = [p["hr"] for p in pts if isinstance(p.get("hr"), (int, float))]
    lo, hi = (min(hrs), max(hrs)) if hrs else (0, 1)
    V = _theme.vars_for()
    def color(hr):
        if not isinstance(hr, (int, float)):
            return V["--sub"]
        z = (hr - lo) / (hi - lo) if hi > lo else 0.5
        # 低 -> 高：取自当前主题的高程色阶
        stops = [(0, V["--elev-1"]), (0.4, V["--elev-2"]), (0.7, V["--elev-3"]), (1, V["--elev-5"])]
        for i in range(len(stops) - 1):
            a, ca = stops[i]
            b, cb = stops[i + 1]
            if a <= z <= b:
                t = (z - a) / (b - a) if b > a else 0
                ca_rgb = tuple(int(ca[k:k+2], 16) for k in (1, 3, 5))
                cb_rgb = tuple(int(cb[k:k+2], 16) for k in (1, 3, 5))
                rgb = tuple(int(ca_rgb[j] + (cb_rgb[j] - ca_rgb[j]) * t) for j in range(3))
                return "#%02x%02x%02x" % rgb
        return V["--elev-5"]

    # 分段折线（按心率变色）
    parts = []
    for i in range(1, len(pts)):
        x1, y1 = xy(pts[i - 1])
        x2, y2 = xy(pts[i])
        hr = pts[i].get("hr")
        z = (hr - lo) / (hi - lo) if isinstance(hr, (int, float)) and hi > lo else 0.5
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                     f'data-z="{z:.3f}" stroke="{color(hr)}" stroke-width="2.2" stroke-linecap="round"/>')
    x0, y0 = xy(pts[0])
    xe, ye = xy(pts[-1])
    title = f"{activity_name}｜{len(pts)} 点"
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<rect width="{w}" height="{h}" fill="{V['--svg-bg']}"/>
<text x="10" y="22" font-family="sans-serif" font-size="14" fill="{V['--svg-text']}">{title}</text>
{''.join(parts)}
<circle cx="{x0:.1f}" cy="{y0:.1f}" r="5" fill="{V['--svg-start']}" stroke="{V['--card']}" stroke-width="1.5"/>
<circle cx="{xe:.1f}" cy="{ye:.1f}" r="5" fill="{V['--svg-end']}" stroke="{V['--card']}" stroke-width="1.5"/>
<text x="10" y="{h-8}" font-family="sans-serif" font-size="11" fill="{V['--sub']}">心率 {lo:.0f}–{hi:.0f} bpm｜低→高｜起点·终点｜等距投影</text>
</svg>'''
    out_path.write_text(svg, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", help="逗号分隔的活动 ID")
    ap.add_argument("--limit", type=int, default=0, help="只处理最近 N 条")
    args = ap.parse_args()
    for d in (FIT_DIR, GPX_DIR, TRACK_DIR):
        d.mkdir(parents=True, exist_ok=True)

    if args.ids:
        acts = [json.loads(Path(FIT_DIR / "../activities/全部活动.json").read_text(encoding="utf-8"))] if False else None
        allacts = json.loads((DATA / "activities" / "全部活动.json").read_text(encoding="utf-8"))
        idset = {int(x) for x in args.ids.split(",")}
        acts = [a for a in allacts if a.get("activityId") in idset]
    else:
        allacts = json.loads((DATA / "activities" / "全部活动.json").read_text(encoding="utf-8"))
        year_ago = (datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=365)).isoformat()
        acts = [a for a in allacts
                if (a.get("startTimeLocal") or "")[:10] >= year_ago
                and typ_ok(a) and (a.get("distance") or 0) > 500]
        if args.limit:
            acts = acts[:args.limit]

    print(f"待处理 {len(acts)} 条活动")
    results = []
    for idx, a in enumerate(acts, 1):
        aid = a["activityId"]
        name = a.get("activityName") or f"活动{aid}"
        fit_path = FIT_DIR / f"{aid}.fit"
        try:
            if fit_path.exists():
                fit_bytes = fit_path.read_bytes()
            else:
                blob = gc.download_activity_zip(aid)
                if not blob:
                    print(f"[{idx}/{len(acts)}] {aid} 下载失败，跳过")
                    continue
                z = zipfile.ZipFile(io.BytesIO(blob))
                fn = next((i.filename for i in z.infolist() if i.filename.lower().endswith(".fit")), None)
                if not fn:
                    print(f"[{idx}/{len(acts)}] {aid} 包内无 FIT，跳过")
                    continue
                fit_bytes = z.read(fn)
                fit_path.write_bytes(fit_bytes)
            pts = parse_fit(fit_bytes)
            if not pts:
                print(f"[{idx}/{len(acts)}] {aid} 无 GPS 点，跳过")
                continue
            to_gpx(pts, name, GPX_DIR / f"{aid}.gpx")
            to_svg(pts, f"{a.get('startTimeLocal','')[:10]} {name}", TRACK_DIR / f"{aid}.svg")
            results.append((aid, a.get("startTimeLocal", "")[:10], name, len(pts)))
            print(f"[{idx}/{len(acts)}] {aid} OK ({len(pts)} 点)")
        except Exception as e:
            print(f"[{idx}/{len(acts)}] {aid} 错误: {e}")

    # 汇总页
    cards = []
    for aid, dt, name, n in results:
        cards.append(f'<div class="card"><a href="{aid}.svg"><img src="{aid}.svg" width="380"/></a>'
                     f'<div class="meta">{dt}｜{name}｜{n} 点｜<a href="../gpx/{aid}.gpx">GPX</a></div></div>')
    html = f'''<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>步衡 · 轨迹汇总</title><style>
body{{font-family:sans-serif;margin:24px;background:{V['--card']};color:{V['--ink']}}}
h1{{font-size:20px}} .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:16px}}
.card{{border:1px solid {V['--line']};border-radius:8px;padding:8px;background:{V['--surface']}}}
.meta{{font-size:12px;color:{V['--sub']};margin-top:6px}} a{{color:{V['--brand']}}}
</style></head><body><h1>步衡 · 轨迹汇总（{len(results)} 条）</h1>
<div class="grid">{''.join(cards)}</div></body></html>'''
    (TRACK_DIR / "轨迹汇总.html").write_text(html, encoding="utf-8")
    print(f"\n完成: {len(results)} 条轨迹 | 汇总页: {TRACK_DIR / '轨迹汇总.html'}")


def typ_ok(a):
    """仅路跑/跑步与越野跑计入轨迹；不含步行、徒步等其他活动类型。"""
    t = (a.get("activityType") or {}).get("typeKey", "")
    return t in ("running", "street_running", "trail_running")


if __name__ == "__main__":
    main()
