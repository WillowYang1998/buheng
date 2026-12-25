# -*- coding: utf-8 -*-
"""身体基础引擎：心率区间计算 + 跑鞋资料（含 LLM 后台生成的参考参数）。

数据全部留在本机：
  data/body.json   身体参数（年龄、静息心率、最大心率口径、区间自定义）
  data/shoes.json  跑鞋清单（分路跑鞋 / 越野跑鞋，spec 由 LLM 生成后落盘）
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BODY_FILE = DATA / "body.json"
SHOES_FILE = DATA / "shoes.json"
RESEARCH_FILE = DATA / "shoe_research.json"
BJ = timezone(timedelta(hours=8))
_LOCK = threading.Lock()

# 5 区模型：低强度 Z1/Z2，阈值附近 Z3/Z4，无氧 Z5
ZONE_PCT = [("Z1", 0.50, 0.60, "恢复/热身"),
            ("Z2", 0.60, 0.70, "有氧基础"),
            ("Z3", 0.70, 0.80, "节奏/耐力"),
            ("Z4", 0.80, 0.90, "阈值"),
            ("Z5", 0.90, 1.00, "无氧冲刺")]

SHOE_FIELDS = [
    "summary", "weight_g", "drop_mm", "stack_mm", "cushion", "plate",
    "sweet_spot_pace", "sweet_spot_note", "terrain", "best_use", "avoid",
    "durability_note", "match_to_plan", "disclaimer",
]


def _read(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(path: Path, obj):
    with _LOCK:
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def default_resting_hr() -> float:
    """从训练总览提取近 28 天静息心率均值，拿不到时用 48。"""
    f = DATA / "训练总览.md"
    if f.exists():
        m = re.search(r"均值\s*([\d.]+)\s*±", f.read_text(encoding="utf-8"))
        if m:
            try:
                return float(m.group(1))
            except Exception:
                pass
    return 48.0


def defaults() -> dict:
    return {
        "age": None,
        "resting_hr": default_resting_hr(),
        # garmin_28d_mean = 随手表同步自动更新为近 28 天均值；manual = 手动填写，同步时不再覆盖
        "resting_hr_source": "garmin_28d_mean",
        "resting_hr_synced_at": None,
        "resting_hr_manual_at": None,
        "hr_max_method": "tanaka",   # tanaka | classic | manual
        "hr_max_manual": None,
        "zone_pct": {z: [lo, hi] for z, lo, hi, _ in ZONE_PCT},
        "note": "",
        "updated_at": None,
    }


def load_body() -> dict:
    d = _read(BODY_FILE, {})
    base = defaults()
    base.update(d if isinstance(d, dict) else {})
    # 兼容旧数据：区间百分比缺失时补齐
    zp = base.get("zone_pct") or {}
    for z, lo, hi, _ in ZONE_PCT:
        if z not in zp:
            zp[z] = [lo, hi]
    base["zone_pct"] = zp
    return base


def save_body(obj: dict) -> dict:
    obj = dict(obj)
    obj["updated_at"] = datetime.now(BJ).isoformat()
    _write(BODY_FILE, obj)
    return obj


def hr_max(data: dict) -> tuple[int | None, str]:
    """返回 (最大心率, 计算说明)。"""
    method = data.get("hr_max_method") or "tanaka"
    if method == "manual":
        try:
            v = int(data.get("hr_max_manual"))
            if 120 <= v <= 230:
                return v, "手动填写的最大心率"
        except Exception:
            pass
        return None, "已选手动最大心率，但未填写有效值（120–230）"
    try:
        age = int(data.get("age"))
    except Exception:
        return None, "请先填写年龄（或用手动最大心率）"
    if not (10 <= age <= 100):
        return None, "年龄需在 10–100 之间"
    if method == "classic":
        return 220 - age, "经典公式：HRmax = 220 − 年龄"
    return round(208 - 0.7 * age), "Tanaka 公式：HRmax = 208 − 0.7 × 年龄（更适合普通成人）"


def compute_zones(data: dict | None = None) -> dict:
    """按 Karvonen 心率储备法计算 Z1–Z5。"""
    d = load_body() if data is None else data
    hrmax, hr_note = hr_max(d)
    try:
        rhr = float(d.get("resting_hr"))
        if not (25 <= rhr <= 120):
            raise ValueError
    except Exception:
        rhr = default_resting_hr()
    hrr = (hrmax - rhr) if hrmax is not None else None
    zones = []
    for z, _lo, _hi, desc in ZONE_PCT:
        pair = d.get("zone_pct", {}).get(z) or [_lo, _hi]
        try:
            lo_pct, hi_pct = float(pair[0]), float(pair[1])
            if not (0 < lo_pct < hi_pct <= 1):
                raise ValueError
        except Exception:
            lo_pct, hi_pct = _lo, _hi
        if hrr is not None and hrr > 0:
            low = round(rhr + hrr * lo_pct)
            high = round(rhr + hrr * hi_pct)
        else:
            low = high = None
        zones.append({"zone": z, "pct": f"{lo_pct*100:.0f}–{hi_pct*100:.0f}%",
                      "low": low, "high": high, "desc": desc,
                      "lo_raw": lo_pct, "hi_raw": hi_pct})
    return {
        "age": d.get("age"), "resting_hr": rhr, "hr_max": hrmax,
        "hr_max_method": d.get("hr_max_method") or "tanaka",
        "hr_max_note": hr_note, "hr_reserve": hrr, "zones": zones,
        "formula": "目标心率 = 静息心率 + (最大心率 − 静息心率) × 强度%（Karvonen 心率储备法）",
        "note": d.get("note") or "",
        "updated_at": d.get("updated_at"),
    }


# ---------- 跑鞋 ----------
def load_shoes() -> dict:
    d = _read(SHOES_FILE, {})
    if not isinstance(d, dict):
        d = {}
    d.setdefault("shoes", [])
    return d


def save_shoes(obj: dict):
    obj["updated_at"] = datetime.now(BJ).isoformat()
    _write(SHOES_FILE, obj)


def add_shoe(category: str, name: str, note: str = "") -> dict:
    d = load_shoes()
    item = {
        "id": uuid.uuid4().hex[:10],
        "category": "trail" if category == "trail" else "road",
        "name": (name or "").strip(),
        "note": (note or "").strip(),
        "status": "pending",
        "spec": None,
        "error": None,
        "created_at": datetime.now(BJ).isoformat(),
    }
    d["shoes"].append(item)
    save_shoes(d)
    return item


def update_shoe(shoe_id: str, **fields):
    d = load_shoes()
    for s in d["shoes"]:
        if s.get("id") == shoe_id:
            s.update(fields)
            break
    save_shoes(d)


def delete_shoe(shoe_id: str) -> bool:
    d = load_shoes()
    before = len(d["shoes"])
    d["shoes"] = [s for s in d["shoes"] if s.get("id") != shoe_id]
    save_shoes(d)
    return len(d["shoes"]) < before


SHOE_PROMPT = """你是跑步装备顾问。根据学员填写的跑鞋信息，以及随附的**该鞋款公开拆解/实测资料**，给出参考性参数与适用场景，用于训练安排参考。
严格要求：
0. 【事实优先】必须以下方【该鞋款拆解/实测资料】作为主要事实依据：中底材质与厚度、落差、重量、板材、大底齿深/橡胶、鞋面与稳定性口碑、实测配速区间，均须与资料一致，可写“约/参考”并注明以官方为准；资料没有提到的参数不要编造，写“资料未给出，以官方参数为准”。禁止套用“中底厚=慢、薄=快、鞋重=慢”的刻板印象去反推配速——甜点配速要按资料里实测反馈的配速区间、适配课型与稳定性/缓震特点来定。
1. 不确定精确官方参数时，给常见范围并明确标注“参考/以官方参数为准”，禁止编造精确克重或落差当作事实。
2. 甜点配速不写自由文本，改用结构化字段 sweet_spot_struct 选档位（程序会按固定模板拼成统一写法）：
   - 档位 key 只有 7 个：recovery（恢复）、easy（easy）、aerobic（有氧偏快）、tempo（tempo/阈值）、vo2（VO2max 间歇）、rep（400m 重复跑）、speed（200m 短冲）。
   - core：甜点起止两档 [慢档, 快档]，如 ["tempo","vo2"]；单档写 ["tempo","tempo"]。
   - extend：比甜点更快、仍可胜任的延伸档（没有就留空数组 []）；usable：比甜点更慢、能穿但不是甜点的档（没有就 []）；avoid：不适合的档，每项写成 [慢档, 快档]，可给多个区间（如 [["recovery","easy"],["speed","speed"]]），只有一个区间就写 [["rep","speed"]]。
   - 各 *_note 用一句短备注（≤18 字，如“实测最顺即此档”“后跟偏硬”“无碳板”），可留空。
   - 每个区间要有实际跨度：不要拿相邻几秒的档位凑区间（aerobic 有氧偏快一般不用）；放不下就不写这一段，宁缺毋滥；备注不得与资料结论矛盾。
   - 程序输出模板固定为：甜点：…｜可延伸：…｜可穿：…｜不建议：…（区间一律慢→快，路跑带 /km，越野甜点/可穿带“用力感”）。
3. match_to_plan 要对应当前的课型与配速档位：有氧/恢复用 easy 档，阈值间歇用 tempo 档，VO2max 用 vo2 档，400m/200m 用 rep/speed 档，具体配速以使用者在「身体基础 → 配速校准」里填写的锚点为准，并注明每周穿几次、放在哪类课。课型名称用：恢复跑、有氧跑、长距离、加速跑/短冲、阈值间歇、VO2max 间歇、400m 重复跑、节奏跑、越野节奏、爬坡、力量。
4. 同一品牌同系列的不同代之间要保持事实逻辑：更新、更贵、评测定位更竞速的那一代，甜点档位不应低于更老的入门/过渡款；若资料显示某代支撑/缓震明显更强，要体现在甜点上限和 avoid 里，而不是按“厚=慢”下调。
5. 正文里出现的配速一律用与锚点相同的写法：如 5'10"/km（分用 ' 、秒用 " ），不要用弯引号/全角符号，也不要用 5 分 10 秒之类的混写。
6. 只输出 JSON，不要额外文字。字段齐全（值不确定就写“以官方参数为准”）：
{
 "summary": "一句话定位/适合谁",
 "weight_g": "参考重量范围",
 "drop_mm": "参考落差",
 "stack_mm": "参考中底厚度",
 "cushion": "缓震风格",
 "plate": "是否有碳板/板材",
 "sweet_spot_struct": {"core": ["tempo","vo2"], "core_note": "", "extend": [], "extend_note": "", "usable": [], "usable_note": "", "avoid": [["rep","speed"]], "avoid_note": ""},
 "sweet_spot_note": "为什么是这个区间、如何判断踩对了",
 "terrain": "适合路况",
 "best_use": "适合的课表类型",
 "avoid": "不建议的场景",
 "durability_note": "耐磨/寿命提示",
 "match_to_plan": "如何放进当前训练计划（每周几次、哪类课）",
 "disclaimer": "参数与配速定位依据公开拆解/实测资料及官方标注整理，个体脚感以实际试跑为准；参数以官方为准"
}
"""


def _fmt_dur(sec) -> str:
    sec = int(round(float(sec)))
    return f"{sec // 60}'{sec % 60:02d}\"" if sec >= 120 else f"{sec}s"


# ---------- 甜点配速的固定写法 ----------
# 所有鞋的 sweet_spot_pace 一律由模板拼出，保证同一套档位名、同一种分隔符、同一种区间方向（慢 ~ 快）。
TIER_KEYS = ["recovery", "easy", "aerobic", "tempo", "vo2", "rep", "speed"]
SWEET_SEGMENTS = ["甜点", "可延伸", "可穿", "不建议"]


def tier_labels(eff: dict) -> dict:
    return {
        "recovery": f"恢复 {eff.get('recovery', '—')}",
        "easy": f"easy {eff.get('easy', '—')}",
        "aerobic": f"有氧偏快 {eff.get('aerobic', '—')}",
        "tempo": f"tempo {eff.get('tempo', '—')}",
        "vo2": f"VO2max {eff.get('vo2', '—')}",
        "rep": f"400m 重复跑 {eff.get('rep', '—')}",
        "speed": f"200m 短冲 {eff.get('speed', '—')}",
    }


def _tier_span(keys, labels: dict, trail: bool, note: str = "", prefix: str = "") -> str:
    """keys 按慢→快给出（如 ['tempo','vo2']）；单档也可。"""
    keys = [k for k in (keys or []) if k in labels]
    if not keys:
        return ""
    keys = sorted(dict.fromkeys(keys), key=TIER_KEYS.index)  # 统一慢→快
    head = labels[keys[0]] if len(keys) == 1 else f"{labels[keys[0]]} ~ {labels[keys[-1]]}"
    unit = " 用力感" if trail else "/km"
    txt = f"{prefix}{head}{unit}"
    if note:
        txt += f"（{note}）"
    return txt


def _render_spans(val, labels: dict, trail: bool, note: str = "", prefix: str = "") -> str:
    """支持单区间 ["tempo","vo2"] 或多区间 [["recovery","easy"],["speed","speed"]]。"""
    if not isinstance(val, list) or not val:
        return ""
    spans = val if isinstance(val[0], list) else [val]
    parts = [_tier_span(s, labels, trail, "", prefix) for s in spans]
    parts = [p for p in parts if p]
    if not parts:
        return ""
    txt = "、".join(parts)
    if note:
        txt += f"（{note}）"
    return txt


def build_sweet_spot(st: dict, eff: dict, trail: bool) -> str:
    """由结构化档位生成统一写法的 sweet_spot_pace。"""
    labels = tier_labels(eff)
    st = st if isinstance(st, dict) else {}
    segs = []
    core = _render_spans(st.get("core"), labels, trail, str(st.get("core_note") or "").strip(),
                         "越野 " if trail else "")
    if core:
        segs.append(f"甜点：{core}")
    ext = _render_spans(st.get("extend"), labels, trail, str(st.get("extend_note") or "").strip())
    if ext:
        segs.append(f"可延伸：{ext}")
    can = _render_spans(st.get("usable"), labels, trail, str(st.get("usable_note") or "").strip(),
                        "越野 " if trail else "")
    if can:
        segs.append(f"可穿：{can}")
    av = _render_spans(st.get("avoid"), labels, False, str(st.get("avoid_note") or "").strip())
    if av:
        segs.append(f"不建议：{av}")
    return "｜".join(segs)


def sweet_spot_ok(txt: str) -> bool:
    """校验统一写法：以'甜点：'开头，各段以固定标签+'：'分隔，区间统一用' ~ '。"""
    if not isinstance(txt, str) or not txt.startswith("甜点："):
        return False
    segs = txt.split("｜")
    if any(not any(s.startswith(p + "：") for p in SWEET_SEGMENTS) for s in segs):
        return False
    return not any(ch in txt for ch in "”″′’–—")


def clean_text(s: str) -> str:
    """统一引号字形：弯引号/分秒符号 → ASCII，避免同一配速出现多种写法。"""
    if not isinstance(s, str):
        return s
    for a, b in (("’", "'"), ("‘", "'"), ("′", "'"), ("”", '"'), ("“", '"'), ("″", '"')):
        s = s.replace(a, b)
    return re.sub(r"[ \t]+", " ", s).strip()


def load_research() -> dict:
    d = _read(RESEARCH_FILE, {})
    return (d.get("shoes") if isinstance(d, dict) else None) or {}


def research_text(shoe: dict) -> str:
    """把该鞋款的拆解/实测资料整理成提示词片段；没有资料时明确告知。"""
    r = load_research().get(shoe.get("id") or "")
    if not r:
        for v in load_research().values():
            if (v.get("name") or "") == (shoe.get("name") or ""):
                r = v
                break
    if not r or not r.get("facts"):
        return ("（资料库暂无该鞋款的拆解/实测资料：参数请用范围并标注“参考/以官方为准”，"
                "甜点配速按鞋型大类保守判断，不要给出没有依据的精确结论）")
    lines = [f"【该鞋款拆解/实测资料（事实依据；来源：{r.get('sources') or '公开评测'}）】"]
    lines += [f"- {x}" for x in r["facts"]]
    return "\n".join(lines)


def generate_shoe_spec(shoe: dict) -> dict:
    import llm_client
    import pace_engine as pce
    eff = pce.effective()
    try:
        e400 = _fmt_dur(float(eff.get("rep_sec")) * 0.4)
        e200 = _fmt_dur(float(eff.get("speed_sec")) * 0.2)
        e800 = _fmt_dur(float(eff.get("vo2_sec")) * 0.8)
    except Exception:
        e400 = e200 = e800 = "—"
    pace_src = "用户自报体感校准（已生效，优先于历史统计）" if eff.get("source") == "user" else "历史统计反推（用户尚未校准）"
    ctx = (
        f"跑鞋类型：{'越野跑鞋' if shoe.get('category')=='trail' else '路跑鞋'}\n"
        f"鞋款名称：{shoe.get('name')}\n"
        f"学员补充：{shoe.get('note') or '（无）'}\n"
        f"{research_text(shoe)}\n"
        f"【当前生效配速锚点（训练计划已按此执行；{pace_src}）】\n"
        f"- easy 有氧：{eff.get('easy','—')}/km（有氧偏快 {eff.get('aerobic','—')}/km，恢复 {eff.get('recovery','—')}/km）\n"
        f"- tempo / 阈值间歇：{eff.get('tempo','—')}/km\n"
        f"- VO2max 间歇（800–1000m）：{eff.get('vo2','—')}/km（800m≈{e800}）\n"
        f"- 400m 重复跑：{eff.get('rep','—')}/km（400m≈{e400}）\n"
        f"- 200m 短冲 / 100m 加速跑：{eff.get('speed','—')}/km（200m≈{e200}）\n"
        f"以上锚点是唯一口径：甜点配速、match_to_plan、avoid 里出现的配速都必须与此一致，不要写任何旧的历史统计值。\n"
        f"学员静息心率基线约 {default_resting_hr()} bpm；手表为 Garmin Instinct 1 代，无 Firstbeat 高级指标。\n"
    )
    obj = llm_client.chat_json(SHOE_PROMPT, ctx, timeout=120)
    if not isinstance(obj, dict):
        raise RuntimeError("模型返回格式异常，请重试")
    out = {}
    for k in SHOE_FIELDS:
        v = obj.get(k)
        if v is None:
            continue
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        out[k] = clean_text(str(v).strip())
    # 甜点配速一律由结构化档位按统一模板拼出（不采用模型自由文本）
    trail = shoe.get("category") == "trail"
    st = obj.get("sweet_spot_struct")
    built = build_sweet_spot(st, eff, trail) if isinstance(st, dict) else ""
    if not (built and sweet_spot_ok(built)):
        # 模型没按结构返回时只补一次结构化档位
        retry_ctx = ctx + "\n只返回 JSON：{\"sweet_spot_struct\": {\"core\": [慢档, 快档], \"core_note\": \"\", \"extend\": [], \"extend_note\": \"\", \"usable\": [], \"usable_note\": \"\", \"avoid\": [], \"avoid_note\": \"\"}}，档位只能用 recovery/easy/aerobic/tempo/vo2/rep/speed。"
        obj2 = llm_client.chat_json(SHOE_PROMPT, retry_ctx, timeout=120)
        st2 = obj2.get("sweet_spot_struct") if isinstance(obj2, dict) else None
        built = build_sweet_spot(st2, eff, trail) if isinstance(st2, dict) else ""
        if not (built and sweet_spot_ok(built)):
            raise RuntimeError("甜点配速结构生成失败，请重试")
    out["sweet_spot_pace"] = built
    return out


def generate_shoe_background(shoe_id: str):
    """后台线程入口：生成完写回 shoes.json；失败也落盘错误信息，便于前端显示重试。"""
    def worker():
        try:
            spec = generate_shoe_spec(next((s for s in load_shoes()["shoes"]
                                            if s.get("id") == shoe_id), {}))
            update_shoe(shoe_id, status="ready", spec=spec, error=None)
        except Exception as e:
            update_shoe(shoe_id, status="failed", error=str(e)[:200])
    threading.Thread(target=worker, daemon=True, name=f"shoe-{shoe_id}").start()
