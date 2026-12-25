# -*- coding: utf-8 -*-
"""配速基准与体感校准。

- 历史统计值写在 data/配速基准.json（fetch_overview.py 每次刷新会覆盖）。
- 用户按 RPE 体感量表校准的锚点写在 data/pace_override.json，独立保存、不被刷新覆盖：
  easy / tempo 为必填；VO2max 间歇、400m 重复跑（rep）、200m 短冲（speed）可选，缺省按推导值。
- 计划生成时 effective() 优先使用自报校准值；未校准时回退到历史统计值。
- 注意：短距离速度课不能从 tempo 线性外推；VO2max 间歇、400m 重复跑、200m 短冲应由使用者单独校准或按下方推导公式估算。
- SCALE 中的配速仅为通用 RPE 示例刻度，不代表任何真实个人成绩；实际生效值以 data/pace_override.json 或历史统计为准。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATS_FILE = DATA / "配速基准.json"
OVERRIDE_FILE = DATA / "pace_override.json"
BJ = timezone(timedelta(hours=8))

# 通用 RPE 示例刻度（每 15 秒一档，仅供界面展示；底部三档对应速度/无氧课，需单独锚定，不由 tempo 外推）。
SCALE = [
    {"sec": 390, "rpe": "1–2", "feel": "恢复/热身", "talk": "能唱歌、全程鼻呼吸", "use": "恢复慢跑、走跑结合"},
    {"sec": 375, "rpe": "2–3", "feel": "很轻松", "talk": "可连续聊天", "use": "恢复跑、热身"},
    {"sec": 360, "rpe": "3", "feel": "轻松休闲", "talk": "完整句子、呼吸平稳", "use": "Easy 有氧偏慢"},
    {"sec": 345, "rpe": "3–4", "feel": "轻松，能一直跑下去", "talk": "完整句子、呼吸平稳", "use": "Easy 有氧"},
    {"sec": 330, "rpe": "4–5", "feel": "有节奏感，但不吃力", "talk": "能说句子、呼吸加快", "use": "有氧偏快 / 长距离后段"},
    {"sec": 315, "rpe": "6–7", "feel": "舒适地吃力（弱间歇）", "talk": "只能说几个词", "use": "Tempo / 阈值间歇"},
    {"sec": 300, "rpe": "7–8", "feel": "吃力，但能维持一组", "talk": "只能蹦单词", "use": "阈值间歇偏快 / 乳酸耐受限"},
    {"sec": 285, "rpe": "8–9", "feel": "很吃力", "talk": "说不出话", "use": "阈值偏快间歇 / 乳酸耐受"},
    {"sec": 275, "rpe": "8–9", "feel": "很吃力，只能维持短距离一组", "talk": "说不出话", "use": "VO2max 间歇"},
    {"sec": 235, "rpe": "9–10", "feel": "接近全力（无氧速度耐力）", "talk": "无法说话", "use": "400m 重复跑（组间充分休息）"},
    {"sec": 200, "rpe": "10", "feel": "冲刺 / 加速跑", "talk": "无法说话", "use": "200m 短冲、100m 加速跑；只看动作，不追配速"},
]


def fmt_pace(sec) -> str:
    sec = int(round(float(sec)))
    return f"{sec // 60}'{sec % 60:02d}\""


def parse_pace(text) -> int:
    """接受 6'00" / 6'00 / 6:00 / 6'00"/km，返回秒/公里。"""
    if isinstance(text, (int, float)):
        return int(round(text))
    s = str(text or "").strip().replace("”", '"').replace("’", "'").replace("：", ":")
    m = re.match(r"^(\d{1,2})\s*[':]\s*(\d{1,2})\s*\"?\s*(?:/\s*km)?$", s)
    if not m:
        raise ValueError("配速格式应为 6'00\" 或 6:00（分'秒/公里）")
    mm, ss = int(m.group(1)), int(m.group(2))
    if ss >= 60:
        raise ValueError("配速的秒数应小于 60")
    sec = mm * 60 + ss
    if not (150 <= sec <= 600):
        raise ValueError("配速应在 2'30\"–10'00\"/km 之间")
    return sec


def pace_str_to_sec(text):
    """可选字段：空值返回 None，非法值抛 ValueError。"""
    if text in (None, ""):
        return None
    return parse_pace(text)


def _read(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def load_stats() -> dict:
    return _read(STATS_FILE, {}) or {}


def _opt_sec(d: dict, key: str):
    v = d.get(key)
    if v in (None, ""):
        return None
    try:
        v = float(v)
    except Exception:
        return None
    return v if 150 <= v <= 600 else None


def load_override() -> dict | None:
    d = _read(OVERRIDE_FILE, None)
    if not isinstance(d, dict):
        return None
    try:
        easy = float(d.get("easy_sec"))
        tempo = float(d.get("tempo_sec"))
    except Exception:
        return None
    if not (150 <= tempo < easy <= 600):
        return None
    out = {"easy_sec": easy, "tempo_sec": tempo, "note": d.get("note", ""),
           "updated_at": d.get("updated_at", "")}
    # 速度类锚点可选：只接受合法且快于 tempo 的值
    for k in ("vo2_sec", "rep_sec", "speed_sec"):
        v = _opt_sec(d, k)
        out[k] = v if (v is not None and v < tempo) else None
    return out


def save_override(easy_sec, tempo_sec, note: str = "",
                  vo2_sec=None, rep_sec=None, speed_sec=None) -> dict:
    easy, tempo = parse_pace(easy_sec), parse_pace(tempo_sec)
    if easy - tempo < 15:
        raise ValueError("easy 配速必须比 tempo 慢（至少每公里慢 15 秒）")
    obj = {
        "easy_sec": easy, "tempo_sec": tempo,
        "easy_str": fmt_pace(easy), "tempo_str": fmt_pace(tempo),
        "note": str(note or "")[:200],
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
    }
    # 速度类锚点：显式给值就校验；给空则按 tempo 推导默认值落盘，方便页面回显
    derived = _derive_speed_anchors(tempo, None, None, None)
    pairs = (("vo2_sec", vo2_sec, derived["vo2_sec"], "VO2max 间歇"),
             ("rep_sec", rep_sec, derived["rep_sec"], "400m 重复跑"),
             ("speed_sec", speed_sec, derived["speed_sec"], "200m 短冲"))
    for key, given, dv, label in pairs:
        val = int(round(dv)) if given in (None, "") else parse_pace(given)
        if val >= tempo - 10:
            raise ValueError(f"{label}配速必须明显快于 tempo/阈值（至少快 10 秒/公里）")
        obj[key] = val
        obj[key.replace("_sec", "_str")] = fmt_pace(val)
    if not (obj["speed_sec"] < obj["rep_sec"] < obj["vo2_sec"]):
        raise ValueError("速度锚点需满足：200m 短冲 快于 400m 重复跑 快于 VO2max 间歇")
    DATA.mkdir(parents=True, exist_ok=True)
    OVERRIDE_FILE.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return obj


def clear_override() -> None:
    try:
        OVERRIDE_FILE.unlink()
    except FileNotFoundError:
        pass


def _derive_speed_anchors(tempo: float, vo2=None, rep=None, speed=None) -> dict:
    """速度类锚点：显式值优先；否则 VO2max=tempo−35s、400m 重复=VO2max−40s、200m 短冲=400m−35s。

    例如 tempo=310 秒/km 时，VO2max=275、400m 重复=235、200m 短冲=200 秒/km（仅公式示例）。
    """
    v = float(vo2) if vo2 else max(210.0, tempo - 35.0)
    r = float(rep) if rep else max(180.0, v - 40.0)
    s = float(speed) if speed else max(150.0, r - 35.0)
    return {"vo2_sec": v, "rep_sec": r, "speed_sec": s}


def _with_derived(base: dict) -> dict:
    """在 easy/tempo 锚点（及可选速度锚点）上补齐各课型配速。"""
    out = dict(base)
    try:
        e = float(base.get("easy_sec"))
        t = float(base.get("tempo_sec"))
    except Exception:
        return out
    out["recovery_sec"] = e + 20
    out["aerobic_sec"] = e + 5
    out["threshold_sec"] = t
    sp = _derive_speed_anchors(t, base.get("vo2_custom_sec"), base.get("rep_custom_sec"), base.get("speed_custom_sec"))
    out.update(sp)
    for k in ("recovery", "aerobic", "threshold", "vo2", "rep", "speed"):
        out[k] = fmt_pace(out[k + "_sec"])
    return out


def effective() -> dict:
    """当前生效配速：自报校准 > 历史统计。"""
    stats = load_stats()
    ov = load_override()
    if ov:
        return _with_derived({
            "easy": fmt_pace(ov["easy_sec"]), "tempo": fmt_pace(ov["tempo_sec"]),
            "easy_sec": ov["easy_sec"], "tempo_sec": ov["tempo_sec"],
            "vo2_custom_sec": ov.get("vo2_sec"), "rep_custom_sec": ov.get("rep_sec"),
            "speed_custom_sec": ov.get("speed_sec"),
            "source": "user", "source_label": "自报体感校准",
            "stats_easy": stats.get("easy_pace_str", "—"),
            "stats_tempo": stats.get("tempo_pace_str", "—"),
            "note": ov.get("note", ""), "updated_at": ov.get("updated_at", ""),
        })
    return _with_derived({
        "easy": stats.get("easy_pace_str", "—"), "tempo": stats.get("tempo_pace_str", "—"),
        "easy_sec": stats.get("easy_pace_sec_per_km"), "tempo_sec": stats.get("tempo_pace_sec_per_km"),
        "source": "stats", "source_label": "历史统计反推（尚未校准）",
        "stats_easy": stats.get("easy_pace_str", "—"),
        "stats_tempo": stats.get("tempo_pace_str", "—"),
        "note": "", "updated_at": "",
    })


def pace_basis_display() -> dict:
    e = effective()
    return {"easy": f"{e['easy']}/km", "tempo": f"{e['tempo']}/km",
            "threshold": f"{e.get('threshold', e['tempo'])}/km",
            "vo2": f"{e.get('vo2', '—')}/km",
            "rep": f"{e.get('rep', '—')}/km",
            "speed": f"{e.get('speed', '—')}/km"}


def scale_view() -> list[dict]:
    return [{**x, "pace": fmt_pace(x["sec"]), "pace_km": f"{fmt_pace(x['sec'])}/km"} for x in SCALE]
