"""主题配色后端入口：读取唯一数据源 web/themes.json 与当前主题 data/theme.json。"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "web" / "themes.json"
CURRENT_FILE = ROOT / "data" / "theme.json"

LEGACY_SVG_COLORS = {
    "#3b82f6": "--elev-1",
    "#22c55e": "--elev-2",
    "#eab308": "--elev-3",
    "#ef4444": "--elev-5",
    "#0ea5e9": "--svg-start",
    "#fafafa": "--svg-bg",
    "#333": "--svg-text",
    "#666": "--sub",
    "#555": "--sub",
    "#e5e5e5": "--line",
    "#fff": "--card",
    "#888": "--sub",
}


def _read_json(p, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def load():
    return _read_json(SRC, {"default": "jade-olive", "themes": []})


def by_id():
    return {t["id"]: t for t in load()["themes"]}


def current_id():
    d = _read_json(CURRENT_FILE, {})
    tid = (d or {}).get("id")
    return tid if tid in by_id() else load()["default"]


def set_current(tid):
    if tid not in by_id():
        return False
    CURRENT_FILE.write_text(json.dumps({"id": tid}, ensure_ascii=False), encoding="utf-8")
    return True


def vars_for(tid=None):
    from theme_build import vars_for as _vars
    d = by_id()
    tid = tid or current_id()
    return _vars(d.get(tid, d[load()["default"]]))


def series_for(tid=None):
    d = by_id()
    tid = tid or current_id()
    return d.get(tid, d[load()["default"]])["series"]


def _interp_rgb(stops, z):
    for i in range(len(stops) - 1):
        a, ca = stops[i]
        b, cb = stops[i + 1]
        if a <= z <= b:
            t = (z - a) / (b - a) if b > a else 0
            x = tuple(int(ca[k:k + 2], 16) for k in (1, 3, 5))
            y = tuple(int(cb[k:k + 2], 16) for k in (1, 3, 5))
            return "#%02x%02x%02x" % tuple(int(x[j] + (y[j] - x[j]) * t) for j in range(3))
    return stops[-1][1]


def recolor_svg(svg_text, tid=None):
    """把已导出的静态轨迹 SVG 按当前主题重着色（用于 /data/tracks/*.svg 在线响应）。

    线段带 data-z（心率归一化位置，0..1），按当前主题高程色带精确重算；
    固定色（背景/文字/起点/终点/边框）按 LEGACY_SVG_COLORS 映射。幂等。
    """
    v = vars_for(tid)
    def repl(m):
        key = LEGACY_SVG_COLORS.get(m.group(0).lower())
        return v.get(key, m.group(0)) if key else m.group(0)
    out = re.sub(r"#[0-9a-fA-F]{3,6}\b", repl, svg_text)
    stops = [(0, v["--elev-1"]), (0.4, v["--elev-2"]), (0.7, v["--elev-3"]), (1, v["--elev-5"])]
    def repl_line(m):
        tag = m.group(0)
        mz = re.search(r'data-z="([0-9.]+)"', tag)
        if not mz:
            return tag
        c = _interp_rgb(stops, float(mz.group(1)))
        return re.sub(r'stroke="#[0-9a-fA-F]{6}"', 'stroke="' + c + '"', tag)
    out = re.sub(r"<line\b[^>]*/>", repl_line, out)
    return out.replace("蓝低→红高｜起点蓝·终点红", "低→高｜起点·终点")
