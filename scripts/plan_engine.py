# -*- coding: utf-8 -*-
"""步衡计划引擎：7 天微周期（周训练）+ 目标训练总览。

- 常规训练（维持）：每周 N 天训练，滚动生成 7 天课表
- 目标训练（提升）：输入目标 → 跨周期总览（基础→强化→专项→减量）+ 首周课表
- 经期阶段（月经期/卵泡期/排卵期/黄体期）注入上下文，自动降负荷
- 校验：力量动作白名单、结构化分段
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_client
import strength_library as sl
import cycle_engine as ce
import pace_engine as pce
import training_methods as tm
import race_engine as racee
import week_store as ws
import goal_target as gt

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BJ = timezone(timedelta(hours=8))


def _today() -> date:
    """当前北京日期（动态取，避免服务跨午夜后沿用启动时的旧日期）。"""
    return datetime.now(BJ).date()

PLAN_FILE = DATA / "plan.json"
GOAL_FILE = DATA / "goal_plan.json"
RPE_FILE = DATA / "rpe.json"
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def load_json(p, default):
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------- 周总结酸痛描述 → RPE 反馈同步（只读派生，单一数据源仍是 reviews.json） ----------
# 关键词覆盖「酸/痛/紧/胀/麻/抽筋/拉伤/不适」等常见描述；整句（按句号/换行等切分）保留上下文。
SORE_RE = re.compile(r"酸痛|酸困|酸胀|酸疼|发酸|酸|疼|痛|抽筋|拉伤|僵硬|发紧|紧绷|不适|疲劳|胀|麻")
SORE_SPLIT_RE = re.compile(r"[\n。；;！!？?]")


def extract_sore_sentences(text) -> list:
    """从周总结文字中提取含酸痛/不适关键词的短句（保留原话，最多 5 句）。"""
    out = []
    for seg in SORE_SPLIT_RE.split(str(text or "")):
        seg = seg.strip(" \t，,、.…-—：:")
        if seg and SORE_RE.search(seg):
            out.append(seg[:160])
    return out[:5]


def _review_items_of(v):
    """兼容 reviews.json 的两种格式：{items:[...]} 与旧版 {text, updated_at}。"""
    if isinstance(v, dict) and isinstance(v.get("items"), list):
        return [x for x in v["items"] if isinstance(x, dict)]
    if isinstance(v, dict) and v.get("text"):
        return [{"date": (v.get("updated_at") or "")[:10], "text": v["text"], "updated_at": v.get("updated_at", "")}]
    return []


def reviews_sore(days: int = 28, today: date | None = None, include_all: bool = False) -> list:
    """周总结里写到的酸痛/不适描述（供 RPE 自我反馈页展示与计划生成上下文参考）。

    include_all=True 返回全部历史周总结中的酸痛描述（RPE 页表格用）；否则仅近 days 天（生成上下文用）。
    """
    data = load_json(DATA / "reviews.json", {})
    today = today or _today()
    oldest = (today - timedelta(days=max(0, int(days) - 1))).isoformat() if not include_all else ""
    out = []
    if not isinstance(data, dict):
        return out
    for key, v in data.items():
        for it in _review_items_of(v):
            d = str(it.get("date") or "")[:10]
            if oldest and (not d or d < oldest):
                continue
            sents = extract_sore_sentences(it.get("text"))
            if not sents:
                continue
            out.append({
                "date": d,
                "key": str(key),
                "week": str(key.split(":")[-1]),
                "text": str(it.get("text") or "").strip(),
                "sore": sents,
                "sore_text": "；".join(sents),
                "updated_at": it.get("updated_at", ""),
            })
    out.sort(key=lambda x: (x.get("date") or "", x.get("updated_at") or ""), reverse=True)
    return out


# ---------- 身体状态评分（项目自定义启发式 0–100，非医疗/非佳明官方指标） ----------
BODY_DAILY_FILE = DATA / "body_daily.json"


def _body_daily_map() -> dict:
    d = load_json(BODY_DAILY_FILE, {})
    days = d.get("days") if isinstance(d, dict) else None
    return days if isinstance(days, dict) else {}


def _score_label(score: float) -> str:
    if score >= 85:
        return "状态良好"
    if score >= 70:
        return "状态一般（可正常训练）"
    if score >= 50:
        return "偏低（建议强度/时长降一档）"
    return "明显疲劳（优先恢复、取消质量课）"


def body_state_score(days: int = 7, today: date | None = None) -> dict:
    """最新身体状态评分：0–100，三个可解释分项加权。

    评分 = 40% 静息心率分 + 30% 睡眠分 + 30% 身体电量分（逐日计算，再取最新一天与近 N 天均值）：
    - 静息心率分 = 100 − max(0, 当日静息心率 − 近 28 天基线均值) × 5（高于基线才扣分，下限 0）
    - 睡眠分     = min(100, 睡眠总时长(分钟) / 450 × 100)（7.5h 记满分）
    - 身体电量分 = 当日峰值身体电量（0–100，佳明日汇总）
    仅使用 data/body_daily.json（佳明日汇总 + 睡眠汇总）；缺数据时 available=False。
    """
    dm = _body_daily_map()
    today = today or _today()
    if not dm:
        return {"available": False}
    parsed = {}
    for k, v in dm.items():
        try:
            dd = date.fromisoformat(str(k)[:10])
        except Exception:
            continue
        if isinstance(v, dict) and dd <= today:
            parsed[dd] = v
    if not parsed:
        return {"available": False}
    # 28 天静息心率基线（今天往前 28 天，含有记录的天）
    base_from = today - timedelta(days=27)
    rhr_vals = [float(v["resting_hr"]) for dd, v in parsed.items()
                if base_from <= dd <= today and isinstance(v.get("resting_hr"), (int, float))]
    if not rhr_vals:
        return {"available": False}
    rhr_base = sum(rhr_vals) / len(rhr_vals)

    def day_score(v: dict):
        rhr = v.get("resting_hr") if isinstance(v.get("resting_hr"), (int, float)) else None
        slp = v.get("sleep_total_min") if isinstance(v.get("sleep_total_min"), (int, float)) else None
        bat = v.get("body_battery_max") if isinstance(v.get("body_battery_max"), (int, float)) else None
        parts = {}
        weights = {}
        if rhr is not None:
            parts["rhr"] = max(0.0, min(100.0, 100.0 - max(0.0, rhr - rhr_base) * 5.0))
            weights["rhr"] = 0.4
        if slp is not None:
            parts["sleep"] = max(0.0, min(100.0, slp / 450.0 * 100.0))
            weights["sleep"] = 0.3
        if bat is not None:
            parts["battery"] = max(0.0, min(100.0, float(bat)))
            weights["battery"] = 0.3
        if not parts:
            return None
        wsum = sum(weights[k] for k in parts)
        score = sum(parts[k] * weights[k] for k in parts) / wsum
        return {
            "date": None, "score": round(score, 1),
            "rhr": rhr, "rhr_base": round(rhr_base, 1),
            "rhr_delta": round(rhr - rhr_base, 1) if rhr is not None else None,
            "sleep_min": slp, "sleep_h": round(slp / 60.0, 1) if slp is not None else None,
            "battery_max": bat,
            "stress_avg": v.get("stress_avg"),
            "parts": {k: round(val, 1) for k, val in parts.items()},
        }

    trend = []
    for dd in sorted(parsed):
        if dd > today or dd < today - timedelta(days=max(days, 1) - 1):
            continue
        sc = day_score(parsed[dd])
        if sc:
            sc["date"] = dd.isoformat()
            sc["label"] = _score_label(sc["score"])
            trend.append(sc)
    if not trend:
        return {"available": False}
    latest = trend[-1]
    avg = sum(x["score"] for x in trend) / len(trend)
    return {
        "available": True,
        "latest": latest,
        "avg": round(avg, 1),
        "avg_label": _score_label(avg),
        "min": min(x["score"] for x in trend),
        "max": max(x["score"] for x in trend),
        "count": len(trend),
        "trend": [{"date": x["date"], "score": x["score"]} for x in trend],
        "formula": "综合评分 = 40% 静息心率分 + 30% 睡眠分 + 30% 身体电量分（项目启发式，非医疗/非佳明官方指标）；"
                   "静息心率分 = 100 − max(0, 当日 − 近28天基线均值) × 5；睡眠分 = min(100, 睡眠分钟 / 450 × 100)；身体电量分 = 当日峰值。",
        "note": "仅使用 data/body_daily.json（佳明日汇总 + 睡眠汇总）；仅供参考，不构成医学建议。",
    }


def body_score_context(bs: dict | None = None) -> str:
    """把身体状态评分整理成给 LLM 的上下文块。"""
    bs = bs if bs is not None else body_state_score()
    if not bs or not bs.get("available"):
        return "【最新身体状态评分】暂无近 7 天身体日汇总数据（可在「身体基础」页同步身体状态）。"
    lt = bs["latest"]
    parts = lt.get("parts") or {}
    ptxt = "、".join(
        f"{nm} {parts[k]:.0f} 分" for k, nm in (("rhr", "静息心率"), ("sleep", "睡眠"), ("battery", "身体电量"))
        if k in parts)
    lines = [
        "【最新身体状态评分（项目自定义启发式 0–100，生成时参考）】",
        f"- 最新（{lt['date']}）：综合 {lt['score']:.0f}/100，{lt['label']}；分项：{ptxt}"
        + (f"（静息心率 {lt['rhr']} bpm，28 天基线 {lt['rhr_base']}，{lt['rhr_delta']:+.1f}）" if lt.get("rhr") is not None else "")
        + (f"；睡眠 {lt['sleep_h']}h" if lt.get("sleep_h") is not None else "")
        + (f"；身体电量峰值 {lt['battery_max']}" if lt.get("battery_max") is not None else ""),
        f"- 近 {bs['count']} 天综合均值 {bs['avg']:.0f}/100（{bs['avg_label']}；最低 {bs['min']:.0f}，最高 {bs['max']:.0f}）",
        "- 解读规则：≥85 状态良好，可按计划推进；70–84 状态一般，正常执行但留意反馈；50–69 偏低，本周强度与时长下调一档；<50 明显疲劳，优先恢复、取消质量课。",
    ]
    return "\n".join(lines)


SYSTEM_PROMPT = """你是「步衡」，一位专业、循证的耐力跑与定向越野教练。为学员生成一份 **7 天（一周）常规训练计划**。

【硬性事实约束】
1. 学员手表是 Garmin Instinct 1 代，不产生 VO2max、训练状态、训练负荷、恢复时间、训练效果等 Firstbeat 指标。禁止引用或编造这些指标。
2. 一切判断只基于提供的客观数据（活动、心率、睡眠、静息心率基线）、学员主观反馈（RPE）与经期阶段记录。
3. 配速基准来自历史统计反推，非生理阈值；越野跑按爬升衡量，不套平路配速。
4. 不作医学诊断；有疼痛/医嘱时以学员反馈与医嘱为准。

【本周训练天数（硬约束）】
- 上下文给出「本周可训练天数 = N」。7 天里**只有 N 天**安排训练（session 非 null 或 strength 非空），其余天必须是休息（session=null, strength=[], focus="休息"）。
- 若上下文标注了【已过日期】：这些日期已经过去，不能安排训练（session=null、strength=[]、focus="已过"、track="无"），也不计入 N 天；N 天训练全部排在今天及之后的剩余日期里。
- 学员无法每天跑，宁可少排也不要超。N 天内**必须包含 1-2 次力量训练**（这是必排项，不得只排跑步而省略力量）。
- 力量训练的放法：可放在轻松跑/有氧跑的同一天（session 与 strength 同时非空），或用一天单独力量（focus="力量", track="无", session=null, strength=[4-6 个动作]），单独力量日也计入 N 天。
- 推荐结构：N=3 → 2 跑 + 1 独立力量；N=4 → 3 跑 + 1 独立力量（或 4 跑中 1 天轻松跑后加力量）；N≥5 → 至少 1 个独立力量日 + 1 次跑后力量。力量训练不要连续两天安排。
- 排法建议：训练日之间尽量隔开，不要连续 2 天以上高强度；先安排质量/爬升，再排有氧，最后恢复。

【经期阶段（必须遵守）】
- 上下文给出今天与未来 7 天的周期阶段：月经期 / 卵泡期 / 排卵期 / 黄体期（仅使用这些医学名词，不得使用"易孕期"等表述）。
- 月经期：尤其前 1-2 天只安排休息或轻松走跑（Z1），禁止质量课、爬升专项、长距离；若当日恰是质量课则顺延到卵泡期。
- 卵泡期：恢复较好，可安排质量课与爬升专项。
- 排卵期：可安排质量课，注意补水、体温略高时降一档。
- 黄体期：强度与时长下调一档，黄体后期更保守，优先恢复。
- 在 rationale 里写明受经期阶段影响的调整。

【周期化与双轨】
- 7 天为一个微周期，负荷要有起伏：不要天天慢跑，也不要连续两天质量课。
- 每天标明主项「路跑」还是「越野」。分类口径（与训练总览一致）：路跑＝该次路线累计上升和累计下降都 <75m，按配速衡量；越野＝累计上升或累计下降任一 ≥75m，按爬升/下降与时长衡量，不套平路配速。纯下坡路线（上升小、下降大）也归为越野，下坡离心负荷大，重点提醒股四头肌控制与防延迟性酸痛。
- 定向越野需求：每周尽量有 1 次越野/爬升课（爬升专项、hill、trail_tempo、fartlek 任一种）。
- 强度分布极化：低强度(Z1-Z2)占每周跑量约 75-85%，阈值(Z4)约 15-20%，Z5 ≤5-10%。
- 睡眠偏短或静息心率高于基线时，当天降为恢复或休息。

【真正的间歇课（硬约束，必须遵守）】
- 每周必须至少有 1 次结构化质量课（session.type ∈ threshold / vo2 / tempo / fartlek / trail_tempo / hill），不能整周只有恢复跑、轻松跑和爬升专项。质量课不能连续两天安排，两次之间至少隔 48 小时。
- 按可训练天数 N 的推荐排法：
  · N=3：1 次质量课（threshold/hill/fartlek）+ 1 次有氧或越野爬升 + 1 次力量；
  · N=4：1 次质量课 + 1 次轻松有氧（可加 strides）+ 1 次越野/爬升或长距离 + 1 次力量；
  · N=5：2 次质量课（其中 1 次 threshold、另 1 次 vo2 或 hill/fartlek，周内相隔≥3天）+ 1 次轻松有氧 + 1 次长距离/越野 + 1 次力量；
  · N=1–2（赛周/繁忙周）：只排 1–2 次训练，优先轻松有氧或短质量课，力量可并在同日；不要为凑满天数硬加训练；
  · N≥6：在 N=5 基础上加恢复跑/跑后 strides。
- 间歇必须写成重复组，不允许写成一段连续的 main（例如不能写 main 37min 里“4×1分钟快段”）。在 segments 里用独立段：
  {"phase":"interval","reps":5,"min":4.0,"pace":"5'10/km","hr":"Z4","rest_min":1.5,"rest_pace":"慢跑 Z1","rest_hr":"Z1","note":"5×1000m 阈值间歇，组间 90s 慢跑；配速稳，不要越跑越快"}
  其中 min 是每组工作分钟数（5×1000m@5'10 → min≈5.2；5×800m@5'10 → min≈4.1；6×3min → min=3）；reps 是组数（2-10）；rest_min 是每组之间恢复分钟数（必填）。
- 质量课的 session.title 写清课型与组数（如「阈值间歇 5×1000m」「VO2max 间歇 5×800m」「越野法特莱克 8×(1+2)」），session.type 填对应 key。
- 选型规则：基础期/提升期优先 threshold（乳酸阈，每周首选）；VO2max 间歇（vo2）最多每 7-10 天 1 次，不进黄体期/月经期；越野路线可用 hill / trail_tempo / fartlek；疲劳、睡眠差或黄体期把 vo2/tempo 降级为 threshold 并减 1-2 组。
- 目标配速课（仅当上下文含【目标解析与目标配速】，且出现「本周目标配速任务」要求时）：按该任务给出的配速与形式安排 1 次目标配速课——type 用 threshold/tempo（越野用 trail_tempo），title 写「目标配速课 …」，segments 的 pace 写目标配速，note 注明「目标配速课（目标 X'XX\"/km）」；它占本周质量课名额，其余课仍用当前锚点，不得整体抬高 easy/阈值配速；黄体期组数减 1/3，月经期/身体状态差时改回阈值或轻松课。没有该任务时忽略本条款。
- 每次轻松跑或有氧跑结束后，可加 strides（6×100m 快跑，组间走回 60-90s，不追配速），作为 segments 里 phase="strides" 的段（reps=6, min=0.5, rest_min=1.2），不单独占训练日。
- 配速锚点（见【训练课型与方法库】与【配速基准】）：恢复段 ≈ 恢复配速；轻松/有氧段 ≈ easy~easy+5s（不要快于 easy）；阈值间歇/tempo 段 = tempo 配速；VO2max 段 = 方法库中的 VO2max 锚点；400m 重复跑段 = 方法库中的 rep 锚点；100m 加速跑不设配速（短距离速度课不要从 tempo 线性外推）；越野课不套平路配速，按心率 Z3-Z5 与体感。

【课表结构】每次训练必须拆成结构化分段：
- warmup 热身 5 分钟、main 主训练、cooldown 放松 3 分钟（按总时长比例缩放）。
- 普通分段给出：phase(warmup/main/cooldown)、时长(分钟)、目标配速(路跑)或爬升/强度描述(越野)、目标心率区间(Z1-Z5)。
- 间歇段给出：phase="interval"、reps(组数)、min(每组工作分钟)、pace(工作配速)、hr、rest_min(组间休息分钟)、rest_pace(组间方式，如"慢跑 Z1")、note(组数×距离与要点)。
- 配速用 mm'ss"/km 格式，严格以【训练课型与方法库】的当前生效锚点为准：easy/恢复段在 easy 附近（不要快于 easy），阈值/tempo 段等于 tempo，VO2max 段等于方法库的 VO2max 锚点，400m 重复跑等于 rep 锚点，200m 短冲等于 speed 锚点，不要凭空给更快配速、也不要把短冲写成 4'1x"/km 这种由 tempo 外推的慢配速。
- session.total_min 必须等于各段合计：普通段直接加 min；间歇段加 reps×(min+rest_min)。

【力量训练】
- 只能从提供的【力量动作库】中选动作 ID，每次 4-6 个动作，覆盖下肢/单腿稳定/核心/髋活动度。
- 每个动作给出：id、name、设备、组数×次数（用库里的 sets）、要点。禁止编造库外动作。

【输出格式】严格输出 JSON，不要任何额外文字：
{
  "cycle_summary": "本周训练思路（2-3句，含经期阶段考量）",
  "pace_basis": {"easy": "6'44\\\"/km", "tempo": "5'42\\\"/km"},
  "days": [
    {
      "day": 1, "date": "YYYY-MM-DD", "weekday": "周一", "focus": "恢复|有氧|质量|爬升专项|耐力|力量|休息|已过",
      "track": "路跑|越野|无",
      "session": {
        "type": "recovery|aerobic|long|threshold|vo2|tempo|fartlek|trail_tempo|hill",
        "title": "恢复有氧跑", "total_min": 30,
        "segments": [
          {"phase":"warmup","min":5,"pace":"7'30\\\"/km","hr":"Z1-Z2","note":"慢跑启动"},
          {"phase":"main","min":22,"pace":"6'44\\\"/km","hr":"Z2","note":"轻松跑，可完整说话"},
          {"phase":"cooldown","min":3,"pace":"走","hr":"Z1","note":"慢跑转走"}
        ],
        "elevation": null
      },
      "strength": [],
      "rationale": "理由"
    }
  ]
}
days 必须恰好 7 天，date 从 START_DATE 起连续 7 天。休息日 session 为 null，strength 可为 []。已过日期 session=null、strength=[]、focus="已过"、track="无"。"""


GOAL_PROMPT = """你是「步衡」，一位专业、循证的耐力跑与定向越野教练。学员要做一个**提升型目标训练计划**（超过常规训练周期）。
请输出：1) 跨周期的计划总览（分阶段：基础→强化→专项→减量，说明每个阶段主攻什么）；2) 第一周 7 天具体课表。

【硬性事实约束】
1. Garmin Instinct 1 代无 VO2max/训练状态/负荷/恢复时间/训练效果，禁止引用。
2. 只用提供的训练数据、RPE、经期阶段；配速来自历史反推，非生理阈值；越野按爬升衡量。
3. 不作医学诊断。
4. 术语只用医学名词：月经期、卵泡期、排卵期、黄体期（不得用"易孕期"等）。

【目标配速（上下文含【目标解析与目标配速】时，必须据此执行，优先于泛泛的「贴合目标赛事」）】
- 总览与 weekly_plan 都要体现「从当前阈值锚点向目标配速推进」的节奏：基础期用当前锚点打底、不排目标配速课；强化期中后段起每周最多 1 次目标配速课；专项期以目标配速课为主课并配合含后段目标配速的长距离；减量期只保留 1 次短目标配速刺激。
- 目标配速课的配速、形式严格用该块给出的「目标配速课标准形式 / 执行规则」（@ 目标配速，不是模糊的「比赛配速」）：写进 session 时 type 用 threshold/tempo（越野用 trail_tempo），title 带「目标配速课」，segments 的 pace 写该配速，note 注明「目标配速课」。
- weekly_plan 每条 focus/key 必须写明该周是否含目标配速课及具体配速（例「目标配速课 3×3km @4'59"/km」）；基础期各周不要出现目标配速主课。
- 其余课（easy/有氧/长距离/阈值/VO2max/力量）仍严格用【训练课型与方法库】当前锚点，不得因为目标更快就整体抬高 easy/阈值/VO2max 配速。
- 若该块标明目标「偏激进/不现实」：不得按原目标配速排课，改用块中给出的更现实配速，并在 overview 与 cycle_summary 写明风险与建议目标（或延长周期）。
- 若上下文没有有效的【目标解析与目标配速】（未解析出距离+成绩）：按原规则以锚点安排，不自行编造目标配速。
- 经期/身体状态规则不变：黄体期目标配速课减组数、月经期不排目标配速课；身体状态评分 <70 或近 28 天 RPE 偏高时本周改用阈值或轻松课。

【计划总览要求】
- 根据目标日期与今天的天数差，把总周数拆成 3-5 个阶段（cycle），每个阶段给出：阶段名、周数范围、主攻方向（2-3句，写清楚练什么、为什么）、关键课/注意事项、每周训练天数建议。
- 前段基础（有氧基础+力量+跑姿/爬升技术），中段强化（爬升专项/阈值/耐力），后段专项+减量（模拟比赛/减量/比赛周），要贴合定向越野与目标赛事。
- 阶段之间负荷渐进，不要一开始就上强度；中段强化期要明确加入阈值间歇/VO2max 间歇/越野间歇等结构化质量课，减量期保留少量阈值刺激但缩短总量。
- 总周数较多（>16 周）时也按 3-5 个阶段覆盖，阶段周数可放宽。

【逐周计划概览（weekly_plan，必须输出，覆盖 total_weeks 的每一周）】
- 长期计划必须让学员翻看任意一周都知道那周练什么：请为第 1 周到第 total_weeks 周**逐周**给出：所属 cycle、本周主题 focus（1-2 句，具体到练什么/量级/关键课，随周期化递进，不能每周重复同一句）、本周关键课 key（如「阈值间歇 5×1000m + 爬升专项」）、本周训练天数 days_per_week。
- 周主题要体现微周期起伏（例如「上量周」「减量/恢复周」「专项模拟周」「赛前减量周」），并与 overview 的阶段安排一致。
- overview 的 weeks 字段用「第A-B周」相对本次生成的周序（第 1 周为本次生成的第一周）。

【第一周课表要求】
- 7 天，且只有「本周可训练天数 N」天安排训练（其余休息），与总览第一阶段的安排一致；N 天中必须至少 1 次力量训练（附在轻松跑日后，或单独力量日）。
- 经期阶段规则：月经期只休息/轻松恢复，不排质量课/爬升专项/长距离；卵泡期可上强度；黄体期降一档。
- 课表结构：warmup + 主课 + cooldown；力量只用力量库动作 ID（4-6 个）。
- 路跑/越野口径：累计上升和下降都 <75m 为路跑（按配速）；上升或下降任一 ≥75m 为越野（按爬升/下降与时长，纯下坡也算越野）。
- 第一周必须有至少 1 次结构化间歇质量课：session.type ∈ threshold/vo2/tempo/fartlek/trail_tempo/hill，间歇写成独立 segment：{"phase":"interval","reps":5,"min":4.1,"pace":"5'10/km","hr":"Z4","rest_min":1.5,"rest_pace":"慢跑 Z1","note":"5×800m 阈值间歇"}；不能把间歇塞进连续 main 的文字里。N=3 时 1 次质量课 + 1 次有氧/越野 + 1 次力量；N≥4 时质量课与爬升/越野课分开排，间隔≥48h。
- 配速严格用【训练课型与方法库】锚点：easy/有氧 ≤ easy~easy+5s，阈值/tempo = tempo，VO2max = 方法库 VO2max 锚点，400m 重复 = rep 锚点，200m 短冲 = speed 锚点；越野按心率/体感。session.total_min 含组间恢复。

【输出格式】严格输出 JSON，不要额外文字：
{
  "goal": "学员目标原文",
  "goal_date": "YYYY-MM-DD",
  "total_weeks": 12,
  "overview": [
    {"cycle": 1, "phase": "基础期", "weeks": "第1-4周", "focus": "主攻什么（2-3句）", "key": "关键课/注意事项", "days_per_week": 4}
  ],
  "weekly_plan": [
    {"week": 1, "cycle": 1, "phase": "基础期", "focus": "第 1 周主题（具体练什么、量级、关键课）", "key": "关键课/注意", "days_per_week": 4}
  ],
  "cycle_summary": "第一周思路（2-3句）",
  "pace_basis": {"easy": "6'44\\\"/km", "tempo": "5'42\\\"/km"},
  "days": [
    {
      "day": 1, "date": "YYYY-MM-DD", "weekday": "周一", "focus": "恢复|有氧|质量|爬升专项|耐力|力量|休息|已过",
      "track": "路跑|越野|无",
      "session": {
        "title": "训练名称", "total_min": 40,
        "segments": [
          {"phase": "warmup", "min": 5, "pace": "7'30\\\"/km 或 走", "hr": "Z1-Z2", "note": "热身说明"},
          {"phase": "main", "min": 32, "pace": "6'44\\\"/km 或 爬升/地形说明", "hr": "Z2", "note": "主课说明"},
          {"phase": "cooldown", "min": 3, "pace": "走", "hr": "Z1", "note": "放松"}
        ],
        "elevation": null
      },
      "strength": [],
      "rationale": "理由"
    }
  ]
}
【已过日期（硬约束）】
- 上下文标注的【已过日期】已经过去：session=null、strength=[]、focus="已过"、track="无"，不安排训练、不计入 N 天；N 天训练只排在剩余日期里。
days 必须恰好 7 天，date 从 START_DATE 起连续 7 天，且每一天都必须是上面这种标准结构（必须含 focus、track、session、strength 字段）；休息日 session 为 null、strength 为 []；已过日期 focus="已过"、track="无"、session=null、strength=[]；禁止使用 train/warmup/main/cooldown/strength_ids 这类扁平字段。
质量课必须把间歇写成重复组，例如阈值间歇（session.type="threshold", title="阈值间歇 5×800m", total_min=43）：
"segments": [
  {"phase":"warmup","min":10,"pace":"6'20/km","hr":"Z1-Z2","note":"慢跑+动态活动"},
  {"phase":"interval","reps":5,"min":4.1,"pace":"5'10/km","hr":"Z4","rest_min":1.5,"rest_pace":"慢跑 Z1","note":"5×800m 阈值间歇，组间 90s 慢跑"},
  {"phase":"cooldown","min":5,"pace":"6'30/km","hr":"Z1","note":"放松慢跑"}
]
热量/恢复日不排质量课。"""


def build_context(days_per_week: int = 4, start: date | None = None, extra_context: str = "",
                  cutoff: date | None = None, goal_race=None) -> str:
    today = _today()
    start = start or today
    # cutoff：早于该日期的日子视为已过（默认今天；RPE 重排「从明天起」时传入明天）
    # 目标计划按周生成过去周时需保留整周课表：此时调用方传 cutoff=该周周一（不强制取 max(today, ...)）。
    cutoff = cutoff if cutoff is not None else today
    overview = DATA / "训练总览.md"
    ov = overview.read_text(encoding="utf-8") if overview.exists() else "（无训练总览）"
    stats = pce.load_stats()
    eff = pce.effective()
    pace_note = ""
    if eff.get("source") == "user":
        pace_note = (f"- 来源：用户自报体感校准（优先使用，覆盖历史统计值 {eff.get('stats_easy','—')} / {eff.get('stats_tempo','—')}）"
                     + (f"；校准备注：{eff.get('note')}" if eff.get("note") else ""))
    else:
        pace_note = "- 来源：历史统计反推（用户尚未做体感校准）"
    rpe = load_json(RPE_FILE, [])
    rpe_days = 28
    recent_rpe = [x for x in (rpe if isinstance(rpe, list) else [])
                  if x.get("date", "") >= (today - timedelta(days=rpe_days)).isoformat()]
    sore = reviews_sore(days=rpe_days, today=today)
    sore_lines = "\n".join(f"- {x['date']}（周总结）：{x['sore_text']}" for x in sore)
    bs = body_state_score()
    # 窗口内早于 cutoff 的日期：已过去，不再排训练、不计入 N 天
    past_days = [start + timedelta(days=i) for i in range(7) if start + timedelta(days=i) < cutoff]
    remaining_days = 7 - len(past_days)
    if past_days:
        past_lines = "\n".join(f"- {dd.isoformat()}（{WEEKDAY_CN[dd.weekday()]}）已经过去" for dd in past_days)
        past_block = (
            "【已过日期（硬约束，优先于训练天数）】\n"
            + past_lines + "\n"
            "- 这些日期不得安排任何训练：session=null、strength=[]、focus=\"已过\"、track=\"无\"，"
            "rationale 写「已过日期，不再安排训练。」\n"
            f"- 已过日期不计入「本周可训练 N 天」；N 天训练只能排在 {cutoff.isoformat()} 及之后、且不在休息日/比赛日的日期里。\n\n"
        )
        dpw_line = (f"【本周可训练天数】{days_per_week} 天（这是扣除已过日期后、剩余 {remaining_days} 天里要排的天数；"
                    f"只有这 {days_per_week} 天安排训练，其余休息；已过日期不排训练、不计数）")
    else:
        past_block = ""
        dpw_line = f"【本周可训练天数】{days_per_week} 天（7 天中只有这 {days_per_week} 天安排训练，其余休息）"
    cycle_from = start if start >= cutoff else cutoff
    ctx = f"""TODAY = {today.isoformat()}（{WEEKDAY_CN[today.weekday()]}）
START_DATE = {start.isoformat()}（{WEEKDAY_CN[start.weekday()]}）

{dpw_line}

{past_block}【经期与周期阶段】
{ce.plan_context(cycle_from, 7)}

{racee.context(start, 21, extra=goal_race)}

【训练总览】
{ov}

【配速基准（当前生效，生成课表必须以此为准）】
- easy: {eff.get('easy','—')}/km
- tempo: {eff.get('tempo','—')}/km
{pace_note}
- 平路跑样本: {stats.get('flat_run_samples','—')} 次
- 越野跑: {stats.get('trail_sessions','—')} 次，累计上升中位 {stats.get('trail_elev_median','—')}m/次、累计下降中位 {stats.get('trail_descent_median','—')}m/次

【路跑 / 越野分类口径（与训练总览、轨迹页一致）】
- 路跑：该次路线累计上升 <75m 且累计下降 <75m —— 按配速衡量。
- 越野：累计上升 ≥75m 或 累计下降 ≥75m（任一超阈值即算）—— 按爬升/下降与时长衡量；纯下坡路线（上升小但下降大）也算越野。

【近 {rpe_days} 天 RPE 反馈】
{json.dumps(recent_rpe, ensure_ascii=False) if recent_rpe else '（暂无 RPE 反馈）'}

【近 {rpe_days} 天周总结中的酸痛/不适描述（已同步到 RPE 反馈；写课表时必须参考，酸痛部位避免安排高强度/爬升专项/大力量，必要时降量）】
{sore_lines if sore_lines else '（近 28 天周总结未提到酸痛/不适）'}

{body_score_context(bs)}

【力量动作库（只能从此处选 id）】
{sl.compact()}

{tm.library_lines(eff)}
{extra_context}
"""
    return ctx


DEFAULT_STRENGTH_IDS = ["squat", "lunge", "single_leg_deadlift", "glute_bridge", "plank"]


def _default_strength_block():
    """LLM 漏排力量训练时的兜底：从受控动作库取一组全身基础动作（下肢/单腿/臀/核心）。"""
    out = []
    for eid in DEFAULT_STRENGTH_IDS:
        lib = sl.IDS[eid]
        out.append({"id": eid, "name": lib["name"], "equip": lib["equip"],
                    "sets": lib["sets"], "cue": lib["cue"]})
    return out


def _ensure_strength(plan: dict, days_per_week: int):
    """保证 7 天课表里至少有 1 次力量训练。"""
    days = plan.get("days") or []
    if any(d.get("strength") for d in days):
        return
    # 优先挂到强度最低的跑步日（恢复/有氧/耐力），不额外占用训练天数
    order = {"恢复": 0, "有氧": 1, "耐力": 2, "力量": 3, "爬升专项": 4, "质量": 5}
    def _taper_blocked(d):
        k = d.get("race_countdown")
        try:
            k = int(k) if k is not None else None
        except Exception:
            k = None
        return bool(d.get("race")) or bool(d.get("past")) or (k is not None and k <= 2)
    runs = [d for d in days if d.get("session") and not _taper_blocked(d)]
    if runs:
        target = min(runs, key=lambda d: order.get(d.get("focus", ""), 1))
        target["strength"] = _default_strength_block()
        target["rationale"] = ((target.get("rationale") or "").rstrip() +
                               "（已自动补入跑后力量训练，保证每周力量刺激。）").strip()
        plan["strength_autofilled"] = True
        return
    # 没有任何跑步日：把休息日改成独立力量日（不超过可训练天数）
    cur = sum(1 for d in days if d.get("session") or d.get("strength"))
    rest = [d for d in days if not d.get("session") and not d.get("strength") and not d.get("external")
            and not d.get("past") and not _taper_blocked(d)]
    if rest and cur < days_per_week:
        t = rest[-1]
        t["focus"], t["track"] = "力量", "无"
        t["strength"] = _default_strength_block()
        t["rationale"] = "本周期未排跑课，设 1 个独立力量日维持基础力量。"
        plan["strength_autofilled"] = True


QUALITY_TYPES = set(tm.QUALITY_KEYS)


def _infer_session_type(s: dict) -> str:
    """从标题/分段推断课型 key（模型漏填 type 时兜底）。"""
    t = str(s.get("type") or "").strip().lower()
    if t in tm.TYPE_LABEL:
        return t
    title = str(s.get("title") or "")
    segs = s.get("segments") or []
    has_int = any(isinstance(g, dict) and int(g.get("reps") or 0) >= 2 for g in segs)
    if any(k in title for k in ("VO2", "vo2", "VO₂", "最大摄氧")):
        return "vo2"
    if "阈值" in title or ("间歇" in title and "越野" not in title and "爬坡" not in title and "坡" not in title):
        return "threshold" if (has_int or "间歇" in title or "阈值" in title) else "tempo"
    if "节奏" in title:
        return "trail_tempo" if "越野" in title or "地形" in title else "tempo"
    if "法特莱克" in title:
        return "fartlek"
    if "爬坡" in title or "上坡" in title or "坡" in title:
        return "hill"
    if "地形" in title or ("越野" in title and "间歇" in title):
        return "trail_tempo"
    if "恢复" in title:
        return "recovery"
    if "长距离" in title or "耐力" in title or "LSD" in title:
        return "long"
    if "有氧" in title or "轻松" in title:
        return "aerobic"
    if has_int:
        return "threshold"
    return ""


def _is_quality_day(d: dict) -> bool:
    s = d.get("session") if isinstance(d.get("session"), dict) else None
    if not s:
        return False
    t = _infer_session_type(s)
    if t in QUALITY_TYPES:
        return True
    if d.get("focus") == "质量":
        return True
    return any(isinstance(g, dict) and int(g.get("reps") or 0) >= 2
               and g.get("phase") != "strides" for g in (s.get("segments") or []))


def _has_structured_interval(d: dict) -> bool:
    """是否包含真正的重复组（reps≥2 的间歇段），而不是只把间歇写在文字里。"""
    s = d.get("session") if isinstance(d.get("session"), dict) else None
    if not s:
        return False
    for g in s.get("segments") or []:
        if not isinstance(g, dict):
            continue
        try:
            reps = int(g.get("reps") or 0)
        except Exception:
            reps = 0
        if reps >= 2 and str(g.get("phase") or "") != "strides":
            return True
    return False


def _fallback_quality_session(eff: dict, phase: str | None = None) -> dict:
    """兜底阈值间歇：根据当前 easy/tempo 锚点生成 4-5×800m 结构化间歇（配速取 tempo）。"""
    p = tm.paces(eff)
    try:
        tsec = float(eff.get("tempo_sec") or 310)
    except Exception:
        tsec = 310.0
    reps = 5
    if phase == "luteal":
        reps = 4
    work_min = round(800.0 / 1000.0 * tsec / 60.0, 1)
    rest_min = 1.5
    warm, cool = 10, 5
    total = warm + reps * (work_min + rest_min) + cool
    pace = f"{p['threshold']}/km"
    rec = f"{p['recovery']}/km"
    note_tail = "（黄体期减 1 组、不冲刺）" if phase == "luteal" else "，配速宁稳不冲，最后 1-2 组不加速"
    return {
        "type": "threshold", "title": f"阈值间歇 {reps}×800m", "total_min": int(round(total)),
        "segments": [
            {"phase": "warmup", "min": warm, "pace": rec, "hr": "Z1-Z2",
             "note": "慢跑热身 + 动态活动（踝、髋、膝）"},
            {"phase": "interval", "reps": reps, "min": work_min, "pace": pace, "hr": "Z4",
             "rest_min": rest_min, "rest_pace": "慢跑 Z1", "rest_hr": "Z1",
             "note": f"{reps}×800m 阈值间歇 @{p['threshold']}/km，组间 {rest_min}min 慢跑{note_tail}"},
            {"phase": "cooldown", "min": cool, "pace": rec, "hr": "Z1", "note": "放松慢跑，呼吸降下来"},
        ],
        "elevation": None,
    }


def _fallback_easy_session(eff: dict, minutes: int = 30) -> dict:
    """兜底轻松有氧课（训练天数不足 N 时补位；配速取当前生效锚点）。"""
    p = tm.paces(eff)
    warm, cool = 5, 3
    main = max(8, int(minutes) - warm - cool)
    return {
        "type": "aerobic", "title": f"轻松有氧跑 {int(minutes)} 分钟", "total_min": warm + main + cool,
        "segments": [
            {"phase": "warmup", "min": warm, "pace": f"{p['recovery']}/km", "hr": "Z1-Z2", "note": "慢跑启动，呼吸放轻"},
            {"phase": "main", "min": main, "pace": f"{p['easy']}/km", "hr": "Z2", "note": "轻松有氧，能完整说话/鼻呼吸，不追配速"},
            {"phase": "cooldown", "min": cool, "pace": "走", "hr": "Z1", "note": "放松收操"},
        ],
        "elevation": None,
    }


def _ensure_training_days(plan: dict, days_per_week: int, skip_weekdays=None):
    """已过日期被剔除后，若剩余训练日不足 N 天，用轻松有氧补足（避开比赛日/赛前 1–2 天/已过日期/跳过星期）。"""
    days = plan.get("days") or []
    skip = set()
    for x in (skip_weekdays or []):
        try:
            v = int(x)
            if 0 <= v <= 6:
                skip.add(v)
        except Exception:
            pass
    def is_train(d):
        return bool(d.get("session")) or bool(d.get("strength"))
    cur = sum(1 for d in days if is_train(d))
    if cur >= days_per_week:
        return
    def blocked(d):
        if d.get("past") or d.get("race"):
            return True
        try:
            idx = days.index(d)
            if idx > 0 and days[idx - 1].get("race"):
                return True  # 赛后第 1 天优先恢复，不补课
        except ValueError:
            pass
        try:
            dd = date.fromisoformat(str(d.get("date")))
            if dd.weekday() in skip:
                return True
        except Exception:
            pass
        k = d.get("race_countdown")
        try:
            k = int(k) if k is not None else None
        except Exception:
            k = None
        return k is not None and k <= 2
    cands = [d for d in days if not is_train(d) and not blocked(d)]
    if not cands:
        return
    def adj_train(d):
        try:
            idx = days.index(d)
        except ValueError:
            return 0
        n = 0
        if idx > 0 and is_train(days[idx - 1]):
            n += 1
        if idx < len(days) - 1 and is_train(days[idx + 1]):
            n += 1
        return n
    cands.sort(key=lambda d: (adj_train(d), str(d.get("date") or "")))
    try:
        eff = pce.effective()
    except Exception:
        eff = {}
    for d in cands[:days_per_week - cur]:
        try:
            ph = ce.phase_on(date.fromisoformat(str(d.get("date"))))
        except Exception:
            ph = None
        mins = 25 if ph == "menstrual" else 30
        d["session"] = _fallback_easy_session(eff, mins)
        d["focus"] = "恢复" if ph == "menstrual" else "有氧"
        d["track"] = "路跑"
        d["rationale"] = "轻松有氧跑：保持有氧刺激、促进恢复，配速轻松能鼻呼吸，不追快。"
        plan["days_autofilled"] = True


def _ensure_quality(plan: dict, days_per_week: int):
    """保证 7 天里至少有 1 次结构化间歇质量课（优先升级已有的文字版质量课，否则改造低强度跑日）。"""
    days = plan.get("days") or []
    if any(_is_quality_day(d) and _has_structured_interval(d) for d in days):
        return
    # 比赛周（距比赛 ≤7 天）以减量为先，不强制补质量课
    for d in days:
        if not isinstance(d, dict) or d.get("past"):
            continue
        k = d.get("race_countdown")
        try:
            k = int(k) if k is not None else None
        except Exception:
            k = None
        if k is not None and k <= 7:
            return
    try:
        eff = pce.effective()
    except Exception:
        eff = {}
    cands = []
    for d in days:
        if not isinstance(d.get("session"), dict) or d.get("past"):
            continue
        try:
            ph = ce.phase_on(date.fromisoformat(str(d.get("date"))))
        except Exception:
            ph = None
        if ph == "menstrual":
            continue
        if _is_quality_day(d):  # 已有质量课但只写在文字里 → 优先原地升级
            score = 0
        else:
            # 分数越小越优先被改造：优先恢复/有氧等低强度日，尽量保留越野爬升专项
            score = {"恢复": 0, "有氧": 1, "耐力": 2, "爬升专项": 3}.get(d.get("focus", ""), 4)
        cands.append((score, d, ph))
    if not cands:
        return
    cands.sort(key=lambda x: x[0])
    _, target, ph = cands[0]
    old_title = str((target.get("session") or {}).get("title") or "")
    sess = _fallback_quality_session(eff, ph)
    target["session"] = sess
    target["focus"] = "质量"
    target["track"] = "路跑"
    note = "已自动把该日升级为结构化阈值间歇（保证每周至少 1 次真正的间歇课）"
    if old_title:
        note += f"，原课表：{old_title}"
    target["rationale"] = ((target.get("rationale") or "").rstrip() + "（" + note + "）").strip()
    plan["quality_autofilled"] = True


def _coerce_strength_item(ex):
    """把模型给的力量条目（dict 或纯字符串）规范成受控动作对象；无法识别返回 None。"""
    if isinstance(ex, dict):
        eid = ex.get("id")
        if eid in sl.IDS:
            lib = sl.IDS[eid]
            return {"id": eid, "name": ex.get("name") or lib["name"],
                    "equip": ex.get("equip") or lib["equip"],
                    "sets": ex.get("sets") or lib["sets"],
                    "cue": ex.get("cue") or lib["cue"]}
        name = str(ex.get("name") or ex.get("title") or "").strip()
        if name:
            for eid2, lib in sl.IDS.items():
                if lib["name"] in name or name in lib["name"]:
                    return {"id": eid2, "name": name, "equip": ex.get("equip") or lib["equip"],
                            "sets": ex.get("sets") or lib["sets"], "cue": ex.get("cue") or lib["cue"]}
        return None
    if isinstance(ex, str):
        s = ex.strip()
        if not s:
            return None
        low = s.lower()
        for eid, lib in sl.IDS.items():
            lname = lib["name"].lower()
            if eid.lower() == low or lname in low or low in lname:
                sets = lib["sets"]
                m = re.search(r"(\d+\s*[×xX*]\s*[\d]+(?:\s*[-~–]\s*\d+)?(?:\s*/\s*[侧边秒])?)", s)
                if m:
                    sets = m.group(1).replace(" ", "")
                return {"id": eid, "name": lib["name"], "equip": lib["equip"],
                        "sets": sets, "cue": lib["cue"]}
        return None
    return None


def _days_schema_ok(plan) -> bool:
    """模型返回的 days 是否符合标准结构（focus + session 字段）。"""
    days = (plan or {}).get("days") or []
    if not isinstance(days, list) or len(days) < 5:
        return False
    ok = sum(1 for d in days if isinstance(d, dict) and "focus" in d and "session" in d)
    return ok >= 4


def _parse_min(text, default=None):
    m = re.search(r"(\d+)\s*分钟", text or "")
    return int(m.group(1)) if m else default


def _parse_pace(text):
    m = re.search(r"(\d+)'(\d+(?:\.\d+)?)\"", text or "")
    return f"{m.group(1)}'{m.group(2)}\"" if m else ""


def _adapt_flat_days(plan):
    """兼容模型偶发的扁平课表结构（train / warmup / main / cooldown / strength_ids / note），
    转成标准的 days（focus / track / session / strength）。"""
    out = dict(plan or {})
    days = []
    for i, d in enumerate(((plan or {}).get("days") or [])[:7]):
        if not isinstance(d, dict):
            continue
        if "session" in d and "focus" in d:
            days.append(d)
            continue
        train = bool(d.get("train"))
        ids = d.get("strength_ids") or []
        if isinstance(ids, str):
            ids = [x.strip() for x in re.split(r"[,，、;；]", ids) if x.strip()]
        strength = []
        for eid in ids if isinstance(ids, list) else []:
            item = _coerce_strength_item(eid)
            if item:
                strength.append(item)
        base = {"day": d.get("day", i + 1), "date": d.get("date"), "weekday": d.get("weekday")}
        warm = str(d.get("warmup") or "")
        main = str(d.get("main") or "")
        cool = str(d.get("cooldown") or "")
        note = str(d.get("note") or "")
        has_run = train and main and "休息" not in main and "不训练" not in main
        if not has_run:
            if strength:
                days.append({**base, "focus": "力量", "track": "无", "session": None,
                             "strength": strength, "rationale": note or "独立力量日"})
            else:
                days.append({**base, "focus": "休息", "track": "无", "session": None,
                             "strength": [], "rationale": note or "休息恢复"})
            continue
        ctx = main + " " + note
        if any(k in ctx for k in ("爬升", "越野", "上坡", "下坡")):
            focus, track, hr = "爬升专项", "越野", "Z2-Z3"
        elif "恢复" in main:
            focus, track, hr = "恢复", "路跑", "Z1-Z2"
        elif any(k in main for k in ("阈值", "间歇", "节奏", "快跑", "比赛配速")):
            focus, track, hr = "质量", "路跑", "Z3-Z4"
        else:
            focus, track, hr = "有氧", "路跑", "Z2"
        pace = _parse_pace(main)
        wmin = _parse_min(warm, 5)
        cmin = _parse_min(cool, 3)
        mmin = _parse_min(main, 30)
        segs = [
            {"phase": "warmup", "min": wmin, "pace": pace or "轻松跑", "hr": "Z1-Z2",
             "note": warm or "慢跑热身"},
            {"phase": "main", "min": mmin, "pace": pace or ("按爬升/地形控制" if track == "越野" else "轻松跑"),
             "hr": hr, "note": main},
            {"phase": "cooldown", "min": cmin, "pace": "走/慢跑", "hr": "Z1", "note": cool or "放松"},
        ]
        elev = None
        m_el = re.search(r"爬升\s*(\d+)(?:\s*[-~–]\s*(\d+))?\s*m", main)
        if m_el:
            elev = float(m_el.group(2) or m_el.group(1))
        title = {"爬升专项": "爬升专项越野跑", "恢复": "恢复跑", "质量": "质量课",
                 "有氧": "有氧跑"}.get(focus, "跑步训练")
        if strength:
            note = (note + " " if note else "") + "（跑后附力量训练）"
        days.append({**base, "focus": focus, "track": track,
                     "session": {"title": title, "total_min": wmin + mmin + cmin, "segments": segs,
                                 "elevation": elev},
                     "strength": strength, "rationale": note})
    out["days"] = days
    out["schema_adapted"] = True
    return out


def _mark_past_days(days: list, today: date | None = None) -> None:
    """窗口内早于今天的日期：已经过去，不再排训练（不计入可训练天数、不受星期规则/比赛减量影响）。"""
    today = today or _today()
    for d in days:
        if not isinstance(d, dict):
            continue
        try:
            dd = date.fromisoformat(str(d.get("date")))
        except Exception:
            continue
        if dd < today:
            d.update({"past": True, "session": None, "strength": [], "focus": "已过",
                      "track": "无", "external": False, "external_name": "", "external_group": "",
                      "race": False})
            for k in ("race_event", "race_location", "race_intensity", "race_countdown",
                      "race_day_index", "race_day_total", "race_day_subs", "race_day_count"):
                d.pop(k, None)
            d["rationale"] = "已过日期，不再安排训练。"
        else:
            d["past"] = False


def _normalize_days(plan: dict, days_per_week: int, start: date | None = None,
                    cutoff: date | None = None, goal_race=None) -> dict:
    """补全 tags、校验力量动作白名单、按可训练天数修剪训练日。"""
    base = start or _today()
    today = _today()
    cutoff = max(today, cutoff or today)
    plan = plan or {}
    if not _days_schema_ok(plan):
        plan = _adapt_flat_days(plan)
    days = plan.get("days") or []
    if not isinstance(days, list):
        days = []
    days = [d for d in days if isinstance(d, dict)][:7]
    for i, d in enumerate(days):
        d["day"] = i + 1
        # 7 天微周期固定从起点连续排 7 天（RPE 重排时可从明天开始）
        dd = base + timedelta(days=i)
        d["date"] = dd.isoformat()
        d["weekday"] = WEEKDAY_CN[dd.weekday()]
        raw_strength = d.get("strength") or []
        if isinstance(raw_strength, (dict, str)):
            raw_strength = [raw_strength]
        if not isinstance(raw_strength, list):
            raw_strength = []
        valid = []
        for ex in raw_strength:
            item = _coerce_strength_item(ex)
            if item:
                valid.append(item)
        d["strength"] = valid
        s = d.get("session")
        if isinstance(s, str):
            # 模型偶尔把课表写成一句文字：转换成标准分段结构（休息/无课则忽略）
            txt_s = s.strip()
            if txt_s and d.get("focus") not in ("休息", "", None) and "休息" not in txt_s:
                s = {"title": txt_s[:40], "total_min": 30,
                     "segments": [{"phase": "main", "min": 30, "pace": "—", "hr": "Z2", "note": txt_s}],
                     "elevation": None}
            else:
                s = None
            d["session"] = s
        if isinstance(s, dict):
            # 规范化 elevation / descent：LLM 可能给数字、null 或 {gain_m, loss_m} 对象
            elev = s.get("elevation")
            gain = loss = None
            if isinstance(elev, dict):
                def _num(*keys):
                    for k in keys:
                        v = elev.get(k)
                        if isinstance(v, (int, float)):
                            return float(v)
                    return None
                gain = _num("gain_m", "gain", "up", "ascent", "elevationGain")
                loss = _num("loss_m", "loss", "down", "descent", "elevationLoss")
                if elev.get("note"):
                    s["elevation_note"] = elev.get("note")
            elif isinstance(elev, (int, float)):
                gain = float(elev)
            if loss is None and isinstance(s.get("descent"), (int, float)):
                loss = float(s["descent"])
            s["elevation"] = round(gain, 0) if gain is not None else None
            s["descent"] = round(loss, 0) if loss is not None else None
            segs = s.get("segments") or []
            clean = []
            for seg in segs:
                if not isinstance(seg, dict):
                    continue
                seg = dict(seg)
                seg.setdefault("phase", "main")
                seg.setdefault("note", "")
                seg.setdefault("hr", "Z2")
                try:
                    seg["min"] = float(seg.get("min") or 0)
                except Exception:
                    seg["min"] = 0.0
                reps = seg.get("reps")
                try:
                    reps = int(reps) if reps not in (None, "", 0, "0") else 0
                except Exception:
                    reps = 0
                if reps >= 2:
                    seg["reps"] = min(12, reps)
                    seg["phase"] = "interval"
                    try:
                        rest = float(seg.get("rest_min") or 1.5)
                    except Exception:
                        rest = 1.5
                    seg["rest_min"] = max(0.0, min(10.0, rest))
                    seg.setdefault("rest_pace", "慢跑 Z1")
                    seg.setdefault("rest_hr", "Z1")
                else:
                    seg.pop("reps", None)
                clean.append(seg)
            s["segments"] = clean
            if not s.get("type"):
                s["type"] = _infer_session_type(s)
            tot = 0.0
            has_time = False
            for seg in clean:
                m = seg.get("min") or 0
                if m <= 0:
                    continue
                has_time = True
                if seg.get("reps"):
                    tot += seg["reps"] * (m + float(seg.get("rest_min") or 0))
                else:
                    tot += m
            if has_time:
                s["total_min"] = int(round(tot))

    # 已过日期（早于 cutoff）不排训练：先清空，再应用比赛规则（比赛规则会跳过已过日期）
    _mark_past_days(days, cutoff)

    # 比赛日硬约束 + 赛前减量（若窗口内有已报名比赛）
    try:
        racee.apply_day_rules(days, pce.effective(), extra=goal_race)
    except Exception:
        pass
    _mark_past_days(days, cutoff)

    # 修剪到恰好 days_per_week 个训练日：带力量训练的日期优先保留，先删纯跑步的低优先级日
    prio = {"质量": 5, "爬升专项": 4, "耐力": 3, "有氧": 2, "恢复": 1, "力量": 1, "休息": 0}

    def is_train(d):
        return bool(d.get("session")) or bool(d.get("strength"))

    train = [d for d in days if is_train(d)]
    if len(train) > days_per_week:
        train_sorted = sorted(train, key=lambda d: (1 if d.get("strength") else 0,
                                                    prio.get(d.get("focus", ""), 1)))
        drop = train_sorted[:len(train) - days_per_week]
        for d in drop:
            d["session"] = None
            d["strength"] = []
            d["focus"] = "休息"
        plan["trimmed"] = True
    plan["days"] = days
    _ensure_training_days(plan, days_per_week)
    _ensure_strength(plan, days_per_week)
    _ensure_quality(plan, days_per_week)
    plan["days_per_week"] = days_per_week
    plan["generated_at"] = datetime.now(BJ).isoformat()
    ws.stamp_plan(plan, monday_of(base), reset_flags=True)
    return plan


def _parse_start(start_date) -> date | None:
    if not start_date:
        return None
    if isinstance(start_date, date):
        return start_date
    try:
        return datetime.fromisoformat(str(start_date)).date()
    except Exception:
        return None


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def apply_weekday_rules(plan: dict, skip_weekdays=None, fixed_groups=None) -> dict:
    """把“跳过星期/队训星期”落到 7 天课表；休息日强制清空，队训日照常保留训练、只叠加标注。

    fixed_groups: [{"group":"outer|inner","name":"...","weekdays":[0,..6]}, ...]
    """
    skip = set(int(x) for x in (skip_weekdays or []) if str(x).isdigit())
    groups = []
    for g in (fixed_groups or []):
        if not isinstance(g, dict):
            continue
        gds = []
        for x in (g.get("weekdays") or []):
            try:
                v = int(x)
                if 0 <= v <= 6 and v not in gds:
                    gds.append(v)
            except Exception:
                pass
        if not gds:
            continue
        groups.append({"group": str(g.get("group") or "custom"),
                       "name": (str(g.get("name") or "固定活动").strip()[:30]),
                       "weekdays": sorted(gds)})
    for d in (plan.get("days") or []):
        if not isinstance(d, dict) or d.get("past"):
            continue
        try:
            wd = datetime.fromisoformat(str(d.get("date"))).date().weekday()
        except Exception:
            continue
        if d.get("race"):
            # 比赛日优先：不被跳过星期/队训标注覆盖
            continue
        if wd in skip:
            d.update({"session": None, "strength": [], "focus": "休息", "track": "无",
                      "external": False, "external_name": ""})
            d["rationale"] = (d.get("rationale") or "") + "（按调整申请：该星期跳过，安排休息。）"
            continue
        hit = next((g for g in groups if wd in g["weekdays"]), None)
        if hit:
            name = hit["name"]
            # 队训不占训练次数、也不占用日期：当天照常排训练，只叠加一个队训标注
            d.update({"external": True, "external_name": name, "external_group": hit["group"]})
        else:
            d.update({"external": False, "external_name": "", "external_group": ""})
    plan["weekday_rules"] = {"skip": sorted(skip), "fixed": groups}
    return plan


def generation_window(start_date=None, cutoff=None):
    """常规/目标计划统一按自然周（周一–周日）排期。

    - start_date 落在哪一周，就排那一周的周一到周日（非周一自动对齐到该周周一）；
    - cutoff（默认今天）之前的日子标记为已过：RPE 重排传 start_date=明天 时，
      窗口仍是本周一–周日，但今天及以前都算已过，新训练从明天开始排。
    返回 (start_monday, cutoff_date)。
    """
    today = _today()
    raw_start = _parse_start(start_date) or today
    start = monday_of(raw_start)
    raw_cut = _parse_start(cutoff) if cutoff else raw_start
    cut = max(today, raw_cut or today)
    return start, cut


def generate_plan(days_per_week: int = 4, start_date=None, extra_context: str = "", cutoff=None):
    if not llm_client.configured():
        raise RuntimeError("LLM 未配置：请在 config.json 配置")
    start, cut = generation_window(start_date, cutoff)
    ctx = build_context(days_per_week, start, extra_context, cutoff=cut)
    txt = llm_client.chat_json(SYSTEM_PROMPT, ctx, timeout=180)
    if not isinstance(txt, dict):
        raise RuntimeError("模型返回格式异常（非 JSON 对象），请重试一次")
    plan = _normalize_days(txt, days_per_week, start, cutoff=cut)
    plan["pace_basis"] = pce.pace_basis_display()
    plan["past_cutoff"] = cut.isoformat()
    plan["mode"] = "常规"
    PLAN_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


# ---------- 目标训练：长期多周计划（周概览 weekly_plan + 按周详细课表缓存 + cycle 映射） ----------
_RANGE_RE = re.compile(r"(\d+)\s*(?:[-–—~～至到]\s*(\d+))?\s*周")


def _parse_week_range(text):
    """解析「第1-4周」「第 5–8 周」「第13周」等为 (start, end)。"""
    m = _RANGE_RE.search(str(text or ""))
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2) or a)
    if a <= 0 or b < a:
        return None
    return a, b


def _week_key_to_monday(week_key):
    m = re.match(r"^\s*(\d{4})-W(\d{1,2})\s*$", str(week_key or ""))
    if not m:
        return None
    try:
        return date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    except Exception:
        return None


def _num(v, default=None):
    try:
        if v is None or v == "":
            return default
        return int(v)
    except Exception:
        try:
            return int(float(v))
        except Exception:
            return default


def _normalize_overview(ov_raw, ref_total, fixed_total=None):
    """规范化 overview：[{cycle, phase, weeks, focus, key, days_per_week, start_week, end_week}]。

    - weeks 文本解析成 start_week/end_week（相对本次生成的第 1 周）；缺失的自动按前后顺序补齐；
    - fixed_total 给定时总周数以它为准（断档续接），否则 total = max(ref_total, 最大周次)，并把缺口补到最后阶段。
    返回 (overview_list, total_weeks)。
    """
    if isinstance(ov_raw, dict):
        ov_raw = [ov_raw]
    items = []
    for i, c in enumerate(ov_raw if isinstance(ov_raw, list) else []):
        if isinstance(c, dict):
            c2 = dict(c)
            c2["cycle"] = _num(c2.get("cycle"), i + 1) or i + 1
            items.append(c2)
        elif isinstance(c, str) and c.strip():
            items.append({"cycle": i + 1, "phase": c.strip()[:24], "weeks": "", "focus": c.strip()})
    if not items:
        items = [{"cycle": 1, "phase": "训练期", "weeks": "", "focus": ""}]
    parsed = [_parse_week_range(c.get("weeks")) for c in items]
    ends = [p[1] for p in parsed if p]
    if fixed_total is not None:
        total = max(1, int(fixed_total))
    else:
        total = max(int(ref_total or 0) or 1, max(ends) if ends else 0)
        total = max(1, min(total, 104))
    used = 0
    for i, c in enumerate(items):
        rng = parsed[i]
        if rng:
            a, b = rng
        else:
            nxt = next((parsed[j][0] for j in range(i + 1, len(items)) if parsed[j]), None)
            a = used + 1
            b = (nxt - 1) if nxt and nxt - 1 >= a else a
        a = max(1, int(a))
        b = max(a, int(b))
        if fixed_total is not None:
            b = min(b, total)
            if a > total:
                a = b = total
        c["start_week"], c["end_week"] = a, b
        c["weeks"] = f"第{a}-{b}周" if b != a else f"第{a}周"
        used = max(used, b)
    if fixed_total is None and total > used:
        last = items[-1]
        last["end_week"] = total
        last["weeks"] = (f"第{last['start_week']}-{total}周" if total != last["start_week"]
                         else f"第{total}周")
    if fixed_total is not None:
        # 超出总周数的阶段丢弃；确保首阶段从第 1 周开始
        items = [c for c in items if c["start_week"] <= total]
        if items and items[0]["start_week"] > 1:
            items[0]["start_week"] = 1
            items[0]["weeks"] = (f"第1-{items[0]['end_week']}周" if items[0]["end_week"] > 1 else "第1周")
    return items, total


def _cycle_for_abs_week(overview, abs_week):
    for c in (overview or []):
        try:
            if int(c.get("start_week", 1)) <= int(abs_week) <= int(c.get("end_week", 0)):
                return c
        except Exception:
            continue
    return None


def _normalize_weekly_plan(raw, overview, total, dpw, fixed_total=None):
    """规范化逐周概览 weekly_plan（覆盖第 1..total 周；缺失周用所属 cycle 补齐）。"""
    total = max(1, int(total or 1))
    by_week = {}
    if isinstance(raw, dict):
        raw = [raw]
    for i, x in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(x, dict):
            continue
        w = _num(x.get("week"), None)
        if w is None:
            w = _num(x.get("week_no"), None)
        if w is None:
            w = i + 1
        by_week[int(w)] = x
    if fixed_total is not None and by_week:
        lo, hi = min(by_week), max(by_week)
        # 模型按原计划周号（非 1 起）返回时整体平移回本次第 1 周
        if lo > 1 and (hi - lo + 1) <= total and (hi - lo + 1) == len(by_week):
            shift = lo - 1
            by_week = {k - shift: v for k, v in by_week.items()}
    out = []
    for w in range(1, total + 1):
        cyc = _cycle_for_abs_week(overview, w) or {}
        x = by_week.get(w) or {}
        d = _num(x.get("days_per_week"), None)
        if d is None:
            d = _num(cyc.get("days_per_week"), None) or dpw
        d = max(1, min(7, int(d or 4)))
        focus = str(x.get("focus") or "").strip()
        if not focus:
            focus = f"按 Cycle {cyc.get('cycle', '')}「{cyc.get('phase', '')}」阶段推进（阶段主攻：{cyc.get('focus', '')}）"
        out.append({
            "week": w,
            "cycle": _num(x.get("cycle"), None) or _num(cyc.get("cycle"), 1) or 1,
            "phase": str(x.get("phase") or cyc.get("phase") or ""),
            "focus": focus[:300],
            "key": str(x.get("key") or cyc.get("key") or "").strip()[:300],
            "days_per_week": d,
            "from_model": bool(x),
        })
    return out


def ensure_goal_plan_shape(plan):
    """给目标计划补齐多周视图所需字段（兼容旧版单周目标计划，不改变原语义）。"""
    if not isinstance(plan, dict):
        return plan
    changed = False
    ov, total = _normalize_overview(plan.get("overview") or [], plan.get("total_weeks"))
    plan["overview"] = ov
    plan["total_weeks"] = total
    days = plan.get("days") if isinstance(plan.get("days"), list) else []
    sm = _parse_start(plan.get("start_monday"))
    if sm is None and days:
        info = ws.plan_info({"days": days})
        sm = ws.parse_date(info.get("week_start")) if info else None
    if sm is None:
        sm = monday_of(_today())
    sm = monday_of(sm)
    if plan.get("start_monday") != sm.isoformat():
        plan["start_monday"] = sm.isoformat()
        changed = True
    weeks = plan.get("weeks") if isinstance(plan.get("weeks"), dict) else {}
    plan["weekly_plan"] = _normalize_weekly_plan(plan.get("weekly_plan"), ov, total,
                                                _num(plan.get("days_per_week"), 4) or 4)
    if days:
        info = ws.plan_info({"days": days})
        if info and info["week_key"] not in weeks:
            tmp = dict(plan)
            tmp["weeks"] = {}
            st = goal_week_state(tmp, info["week_start"])
            weeks[info["week_key"]] = _goal_week_entry(
                st, days, plan.get("generated_at") or "", plan.get("cycle_summary") or "")
            changed = True
    plan["weeks"] = weeks
    if not plan.get("current_week") or plan.get("current_week") not in weeks:
        if weeks:
            plan["current_week"] = sorted(weeks.keys())[0]
    if changed:
        plan["_normalized"] = True
    return plan


def goal_week_state(plan, week=None) -> dict:
    """计算某周在目标长期计划中的位置：ISO 周信息、第几周、cycle/阶段、该 cycle 第几周、本周概览、是否有详细课表。"""
    plan = plan if isinstance(plan, dict) else {}
    today = _today()
    mon = None
    if isinstance(week, date):
        mon = week
    elif isinstance(week, str) and week.strip():
        mon = _week_key_to_monday(week) or _parse_start(week)
    if mon is None:
        mon = today
    mon = monday_of(mon)
    wi = ws.week_info(mon)
    sm = _parse_start(plan.get("start_monday") or plan.get("week_start"))
    if sm is None and plan.get("days"):
        info = ws.plan_info({"days": plan.get("days")})
        sm = ws.parse_date((info or {}).get("week_start"))
    if sm is None:
        sm = mon
    sm = monday_of(sm)
    abs_week = (mon - sm).days // 7 + 1
    total = _num(plan.get("total_weeks"), None) or len(plan.get("weekly_plan") or []) or 12
    total = max(1, int(total))
    in_range = 1 <= abs_week <= total
    ov = plan.get("overview") or []
    cyc = _cycle_for_abs_week(ov, abs_week)
    if cyc is None and ov:
        cyc = ov[-1] if abs_week > int(ov[-1].get("end_week", 0)) else ov[0]
    cycle_no = cyc.get("cycle") if cyc else None
    cw_total = (int(cyc["end_week"]) - int(cyc["start_week"]) + 1) if cyc else None
    week_in_cycle = (abs_week - int(cyc["start_week"]) + 1) if cyc and in_range else None
    wp = None
    if in_range:
        arr = plan.get("weekly_plan") or []
        wp = next((x for x in arr if _num(x.get("week"), 0) == abs_week), None)
        if wp is None and 0 <= abs_week - 1 < len(arr):
            wp = arr[abs_week - 1]
    wk = wi["week_key"]
    weeks = plan.get("weeks") if isinstance(plan.get("weeks"), dict) else {}
    entry = weeks.get(wk)
    days = None
    if isinstance(entry, dict) and isinstance(entry.get("days"), list):
        days = entry["days"]
    elif wi["week_key"] == plan.get("week_key") and isinstance(plan.get("days"), list):
        days = plan.get("days")
    dpw = _num((wp or {}).get("days_per_week"), None) or _num((cyc or {}).get("days_per_week"), None) \
        or _num(plan.get("days_per_week"), 4) or 4
    return {
        **wi,
        "abs_week": abs_week,
        "total_weeks": total,
        "in_range": in_range,
        "before_plan": abs_week < 1,
        "after_plan": abs_week > total,
        "cycle": cycle_no,
        "cycle_phase": (cyc or {}).get("phase", ""),
        "cycle_focus": (cyc or {}).get("focus", ""),
        "cycle_key": (cyc or {}).get("key", ""),
        "cycle_weeks": (cyc or {}).get("weeks", ""),
        "cycle_week_total": cw_total,
        "week_in_cycle": week_in_cycle,
        "weekly": wp or {},
        "days_per_week": max(1, min(7, int(dpw))),
        "has_detail": bool(days),
        "days": days,
        "cycle_summary": (entry or {}).get("cycle_summary", "") if isinstance(entry, dict) else "",
        "generated_at": (entry or {}).get("generated_at", "") if isinstance(entry, dict) else "",
        "saved_at": (entry or {}).get("saved_at", "") if isinstance(entry, dict) else "",
        "start_monday": sm.isoformat(),
    }


def _goal_week_entry(st: dict, days: list, generated_at: str = "", cycle_summary: str = "") -> dict:
    """目标计划里某一周课表的缓存条目（weeks[week_key]）。"""
    return {
        "week_key": st["week_key"], "week_year": st["week_year"], "week_no": st["week_no"],
        "week_start": st["week_start"], "week_end": st["week_end"],
        "abs_week": st["abs_week"],
        "cycle": st["cycle"], "cycle_phase": st["cycle_phase"],
        "week_in_cycle": st["week_in_cycle"], "cycle_week_total": st["cycle_week_total"],
        "days_per_week": st.get("days_per_week"),
        "generated_at": generated_at or datetime.now(BJ).isoformat(timespec="seconds"),
        "cycle_summary": cycle_summary or "",
        "days": days or [],
    }


def _goal_week_brief(plan: dict, abs_week: int) -> str:
    """生成某周课表的简短摘要（给 LLM 参考训练递进/上一周情况）。"""
    if abs_week < 1:
        return ""
    start = _parse_start(plan.get("start_monday"))
    if start is None:
        return ""
    wk = ws.week_info(start + timedelta(days=(abs_week - 1) * 7))
    entry = (plan.get("weeks") or {}).get(wk["week_key"])
    wp = next((x for x in (plan.get("weekly_plan") or []) if _num(x.get("week"), 0) == abs_week), None)
    bits = []
    if wp:
        bits.append(f"第 {abs_week} 周主题：{wp.get('focus', '')}（{wp.get('key', '')}）")
    if isinstance(entry, dict) and entry.get("days"):
        for d in entry["days"]:
            if not isinstance(d, dict):
                continue
            s = d.get("session") if isinstance(d.get("session"), dict) else None
            has_str = bool(d.get("strength"))
            if s or has_str:
                t = (s.get("title") if s else "") or ("力量训练" if has_str else "")
                mins = (s or {}).get("total_min")
                bits.append(f"  {d.get('weekday', '')} {d.get('date', '')}：{t}" + (f"（{mins} 分钟）" if mins else "") + (f" · {d.get('focus', '')}" if d.get('focus') else ""))
            else:
                bits.append(f"  {d.get('weekday', '')} {d.get('date', '')}：休息")
    elif not bits:
        return ""
    return "\n".join(bits)


def _goal_resume_plan(prev: dict, start_cycle: int, start_week: int, start: date):
    """断档续接：基于上一版目标计划，从原 Cycle 的指定周重新开始，计算新的 overview/周数/断档周数。"""
    prev = ensure_goal_plan_shape(prev)
    ovp = prev.get("overview") or []
    cyc = next((c for c in ovp if _num(c.get("cycle"), 0) == int(start_cycle)), None)
    if not cyc:
        raise RuntimeError(f"原目标计划中没有 Cycle {start_cycle}，无法从该阶段续接")
    cw = max(1, int(cyc["end_week"]) - int(cyc["start_week"]) + 1)
    sw = int(start_week) if 1 <= int(start_week or 0) <= cw else 1
    orig_abs = int(cyc["start_week"]) + sw - 1
    prev_total = max(int(prev.get("total_weeks") or 0) or 0, int(ovp[-1]["end_week"]) if ovp else 0)
    prev_total = max(prev_total, orig_abs)
    rem = prev_total - orig_abs + 1
    psm = _parse_start(prev.get("start_monday")) or start
    expected = psm + timedelta(days=(orig_abs - 1) * 7)
    break_weeks = max(0, (start - expected).days // 7)
    new_ov = []
    for c in ovp:
        if _num(c.get("cycle"), 0) < int(start_cycle):
            continue
        ns = max(1, int(c["start_week"]) - orig_abs + 1)
        ne = int(c["end_week"]) - orig_abs + 1
        if ne < 1:
            continue
        c2 = dict(c)
        c2["start_week"], c2["end_week"] = ns, ne
        c2["weeks"] = f"第{ns}-{ne}周" if ns != ne else f"第{ns}周"
        c2["orig_weeks"] = c.get("orig_weeks") or c.get("weeks", "")
        new_ov.append(c2)
    meta = {
        "from_cycle": int(start_cycle),
        "from_phase": cyc.get("phase", ""),
        "from_week_in_cycle": sw,
        "cycle_week_total": cw,
        "orig_abs_week": orig_abs,
        "orig_total_weeks": prev_total,
        "remaining_weeks": rem,
        "prev_start_monday": psm.isoformat(),
        "expected_start": expected.isoformat(),
        "actual_start": start.isoformat(),
        "break_weeks": break_weeks,
        "prev_goal": prev.get("goal", ""),
        "prev_goal_date": prev.get("goal_date", ""),
        "prev_overview": ovp,
    }
    return rem, new_ov, meta


def _goal_event_name(goal_text: str) -> str:
    """从目标原文提取赛事简称作虚拟比赛名（如「示例半马145完赛，2027.4.11」→「示例半马」）。"""
    s = (goal_text or "").strip()
    s = re.split(r"[，,。;；\n]", s)[0]
    s = re.sub(r"\d{4}\s*[年\-/.]\s*\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*[日号]?", "", s)
    s = re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]?", "", s)
    s = re.sub(r"\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?", "", s)
    s = re.sub(r"\d{1,2}\s*(?:小时|时)\s*(?:\d{1,2}\s*分)?", "", s)
    s = re.sub(r"(?<!\d)(?:sub|SUB)?\s*\d{3,4}(?!\d)", "", s)
    s = re.sub(r"目标|完赛|以内|成绩|跑进|打进|sub|SUB|大约|约|左右", "", s, flags=re.I)
    s = re.sub(r"\s+", "", s).strip("，,。、")
    return s[:20] or "目标赛事"


def _goal_races(goal_text: str, goal_date: str) -> list:
    """目标赛事作为虚拟比赛（不写入 races.json），用于比赛日硬约束 / 赛前减量 / 倒计时展示。"""
    try:
        dd = date.fromisoformat(str(goal_date)[:10]) if goal_date else None
    except Exception:
        dd = None
    if not dd:
        return []
    return [{
        "id": "__goal__", "date": dd.isoformat(), "end_date": dd.isoformat(),
        "event": _goal_event_name(goal_text), "location": "", "schedule": [],
        "note": "目标训练的目标赛事（虚拟，不落盘）",
    }]


def goal_target_info(goal_text: str, goal_date: str = "", total_weeks=None):
    """解析目标 + 评估 + 生成规则块。返回 (parsed, assess, text)。"""
    parsed = gt.parse_goal(goal_text, goal_date)
    eff = pce.effective()
    a = gt.assess(parsed, eff, total_weeks)
    return parsed, a, gt.target_context(parsed, a, eff, total_weeks)


_TARGET_PARSED_KEYS = ("distance_km", "distance_name", "time_str", "pace_str", "date",
                       "date_source", "days", "is_trail", "has_pace")
_TARGET_ASSESS_KEYS = ("has_pace", "level_key", "level_label", "gap_sec", "delta_vs_threshold",
                       "work_pace", "suggested_time", "suggested_pace", "target_threshold",
                       "threshold_progress_sec", "note")


def _target_snapshot(parsed: dict, assess: dict) -> dict:
    return {"parsed": {k: parsed.get(k) for k in _TARGET_PARSED_KEYS},
            "assess": {k: assess.get(k) for k in _TARGET_ASSESS_KEYS}}


def goal_target_view(plan):
    """给页面展示的目标解析与配速评估（按当前锚点实时计算）。"""
    if not isinstance(plan, dict) or not str(plan.get("goal") or "").strip():
        return None
    parsed, a, _txt = goal_target_info(plan.get("goal", ""), plan.get("goal_date", ""), plan.get("total_weeks"))
    snap = _target_snapshot(parsed, a)
    snap["weeks"] = plan.get("total_weeks")
    return snap


def generate_goal_plan(goal: str, goal_date: str = "", days_per_week: int = 4, start_date=None, cutoff=None,
                       start_cycle=None, start_week=None, resume_note: str = ""):
    """生成（或重新衔接）目标训练计划：总览 cycle + 逐周概览 weekly_plan + 第 1 周详细课表。

    start_cycle（≥1，配合 start_week）用于「断档后续接」：以原计划该 Cycle 该周为本次第 1 周，
    只生成剩余周数，并结合最新身体状态评分 / RPE / 周总结酸痛 / 经期阶段重新保守起步。
    """
    if not llm_client.configured():
        raise RuntimeError("LLM 未配置：请在 config.json 配置")
    goal = (goal or "").strip()
    if not goal:
        raise RuntimeError("请填写训练目标")
    today = _today()
    prev = get_goal_plan()
    sc = _num(start_cycle, 0) or 0
    sw = _num(start_week, 0) or 0
    resume = None
    new_ov = None
    goal_date = (goal_date or "").strip()
    # 解析目标文本（距离/目标成绩/日期）；表单「目标日期」为空时采用文本中的日期
    parsed = gt.parse_goal(goal, goal_date, today=today)
    if not goal_date and parsed.get("date"):
        goal_date = parsed["date"]
    if sc >= 1:
        if not isinstance(prev, dict) or not prev.get("overview"):
            raise RuntimeError("尚无可续接的目标计划：请先完整生成一次目标训练计划")
        raw_start = _parse_start(start_date) or today
        start = monday_of(raw_start)
        total_weeks, new_ov, resume = _goal_resume_plan(prev, sc, sw, start)
        cut = start  # 整周生成，不把本周之前判为「已过」
        goal = goal or prev.get("goal", "")
        goal_date = goal_date or prev.get("goal_date", "")
        parsed = gt.parse_goal(goal, goal_date, today=today)
        header = (
            f"【学员目标】{goal}" + (f"（目标日期 {goal_date}）" if goal_date else "") + "\n"
            f"【本次为断档续接 / 重新生成】\n"
            f"- 原计划共 {resume['orig_total_weeks']} 周，原起始 {resume['prev_start_monday']}；"
            f"现因中断/停训，从 原 Cycle {sc}（{resume['from_phase']}）第 {resume['from_week_in_cycle']}/{resume['cycle_week_total']} 周 重新衔接"
            f"（即原计划第 {resume['orig_abs_week']} 周，本应 {resume['expected_start']} 开始，实际 {start.isoformat()} 开始，断档约 {resume['break_weeks']} 周"
            + (f"；学员说明：{resume_note.strip()[:300]}" if resume_note and resume_note.strip() else "") + "）。\n"
            f"- 【重要】本次只生成从该周起到原计划结束的剩余 {total_weeks} 周（本次第 1 周 = 原计划第 {resume['orig_abs_week']} 周）。"
            f"中断后不要直接回到原强度：第 1 周起先把强度/时长降一档、逐步衔接，并结合最新身体状态评分、近 28 天 RPE 与周总结酸痛、经期阶段与断档时长重新起步，之后再回到原阶段节奏。\n"
            f"- overview 仍用原 cycle 编号（从 Cycle {sc} 开始），weeks 字段用「本次第 A-B 周」（相对本次第 1 周）；"
            f"weekly_plan 必须覆盖本次第 1..{total_weeks} 周（week 取 1..{total_weeks}）；days 为本次第 1 周课表（START_DATE 起 7 天）。\n"
            f"- 原计划阶段（JSON，供参考阶段名称/主攻/关键课）：{json.dumps(resume['prev_overview'], ensure_ascii=False)}\n"
            f"【本次目标总周数】{total_weeks} 周\n"
            f"【本周可训练天数】{days_per_week} 天\n"
        )
    else:
        start, cut = generation_window(start_date, cutoff)
        extra = ""
        total_weeks = 12
        gd = None
        if goal_date:
            try:
                gd = datetime.fromisoformat(goal_date).date()
            except Exception:
                gd = None
        if gd and gd >= monday_of(start):
            # 覆盖计划起始周一 ~ 目标比赛日所在周的整周数（含比赛周，不遗漏比赛日）
            total_weeks = max(1, int(math.ceil(((gd - monday_of(start)).days + 1) / 7.0)))
            days = (gd - today).days
            extra = (f"\n【目标日期】{goal_date}（距今约 {days} 天；自计划起始周周一 {monday_of(start).isoformat()} 起共 {total_weeks} 周，"
                     f"最后一周即目标比赛周）")
        header = (
            f"【学员目标】{goal}{extra}\n"
            f"【目标总周数】{total_weeks} 周（必须逐周覆盖到目标比赛周，不得漏掉比赛周）\n"
            f"【本周可训练天数】{days_per_week} 天\n"
        )
    # 目标解析与目标配速规则块（未识别出距离+成绩时内部自动降级为定性说明）
    _parsed, _assess, _target_txt = goal_target_info(goal, goal_date, total_weeks)
    goal_races = _goal_races(goal, goal_date)
    ctx = header + _target_txt + "\n" + build_context(days_per_week, start, cutoff=cut, goal_race=goal_races)
    txt = llm_client.chat_json(GOAL_PROMPT, ctx, timeout=180)
    if not isinstance(txt, dict):
        raise RuntimeError("模型返回格式异常（非 JSON 对象），请重试一次")
    plan = _normalize_days(txt, days_per_week, start, cutoff=cut, goal_race=goal_races)
    plan["pace_basis"] = pce.pace_basis_display()
    plan["past_cutoff"] = cut.isoformat()
    plan["goal"] = goal
    plan["goal_date"] = goal_date
    plan["mode"] = "目标"
    plan["start_monday"] = monday_of(start).isoformat()
    plan["target"] = _target_snapshot(_parsed, _assess)

    # 总览：解析/规范化；断档续接时保留原 cycle 编号
    raw_ov = txt.get("overview") or new_ov or []
    if resume:
        ov_llm, _tot = _normalize_overview(raw_ov, total_weeks, fixed_total=total_weeks)
        if new_ov and len(ov_llm) == len(new_ov):
            for i, c in enumerate(ov_llm):
                c["cycle"] = new_ov[i]["cycle"]
                c["phase"] = new_ov[i].get("phase") or c.get("phase", "")
                c["orig_weeks"] = new_ov[i].get("orig_weeks", "")
            ov, total_out = ov_llm, total_weeks
        else:
            ov, total_out = new_ov, total_weeks
        plan["resume"] = {k: v for k, v in resume.items() if k != "prev_overview"}
        if resume_note and resume_note.strip():
            plan["resume_note"] = resume_note.strip()[:500]
    else:
        ov, total_out = _normalize_overview(raw_ov, total_weeks, fixed_total=None)
    plan["overview"] = ov
    plan["total_weeks"] = total_out

    # 逐周概览（总周数=total_out；断档续接固定为剩余周数）
    wp = _normalize_weekly_plan(txt.get("weekly_plan") or txt.get("weeks_plan") or plan.get("weekly_plan"),
                                ov, total_out, days_per_week,
                                fixed_total=(total_out if resume else None))
    plan["weekly_plan"] = wp
    plan["weeks"] = {}

    # 第 1 周详细课表 → 写入 weeks 缓存
    st0 = goal_week_state(plan, start)
    entry = _goal_week_entry(st0, plan.get("days") or [], plan.get("generated_at") or "",
                             txt.get("cycle_summary") or plan.get("cycle_summary") or "")
    plan["weeks"] = {st0["week_key"]: entry}
    plan["current_week"] = st0["week_key"]
    plan.pop("_normalized", None)
    GOAL_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


def generate_goal_week(week, force: bool = False):
    """按目标长期计划生成某一周的详细课表（缓存到 plan['weeks'][week_key]）。

    week 可为 ISO 周键（2027-W02）或任一日期/周一（YYYY-MM-DD）。已生成过且 force=False 时直接返回。
    生成时参考：该周所属 cycle/阶段、weekly_plan 本周主题、上一周课表摘要、最新身体状态评分、
    近 28 天 RPE 与周总结酸痛描述、经期阶段；不把历史/未来周标记为「已过」。
    """
    if not llm_client.configured():
        raise RuntimeError("LLM 未配置：请在 config.json 配置")
    plan = get_goal_plan()
    if not isinstance(plan, dict):
        raise RuntimeError("尚未生成目标训练计划")
    plan = ensure_goal_plan_shape(plan)
    st = goal_week_state(plan, week)
    if not st["in_range"]:
        if st["before_plan"]:
            raise RuntimeError(f"所选周早于目标计划起始周（{plan.get('start_monday')} 起，共 {st['total_weeks']} 周），不能在计划范围内生成")
        raise RuntimeError(f"所选周超出目标计划范围（计划共 {st['total_weeks']} 周，起始 {plan.get('start_monday')}）")
    if st.get("has_detail") and not force:
        plan.pop("_normalized", None)
        return plan, st
    wk = st["week_key"]
    start = date.fromisoformat(st["week_start"])
    dpw = int(st.get("days_per_week") or 4)
    wp = st.get("weekly") or {}
    bits = [
        "【目标训练 · 长期计划按周生成】",
        f"学员目标：{plan.get('goal', '')}" + (f"（目标日期 {plan.get('goal_date')}）" if plan.get("goal_date") else ""),
        f"计划共 {st['total_weeks']} 周（起始周一 {plan.get('start_monday')}）。本次只生成其中第 {st['abs_week']} 周："
        f"{st['week_start']} ~ {st['week_end']}（{wk}）。",
        f"所属阶段：Cycle {st['cycle']} · {st['cycle_phase']}（该 Cycle 第 {st['week_in_cycle']}/{st['cycle_week_total']} 周）",
        f"阶段主攻：{st['cycle_focus']}",
        f"阶段关键课/注意：{st['cycle_key']}",
        f"本周主题（weekly_plan）：{wp.get('focus', '')}",
        f"本周关键课：{wp.get('key', '')}",
        f"本周可训练天数：{dpw} 天（7 天里只有这 {dpw} 天安排训练，其余休息）",
    ]
    if st["abs_week"] == 1:
        bits.append("这是本次计划的第 1 周（起始周）。")
    if plan.get("resume"):
        bits.append("【断档续接说明】" + json.dumps({k: v for k, v in plan["resume"].items() if k != "prev_overview"},
                                               ensure_ascii=False) + (f"；学员说明：{plan.get('resume_note', '')}" if plan.get("resume_note") else ""))
        if st["abs_week"] <= 2:
            bits.append("【断档后重新起步】前 1-2 周先按降一档的强度/时长恢复衔接，不要直接回到原阶段强度。")
    prev_brief = _goal_week_brief(plan, st["abs_week"] - 1)
    if prev_brief:
        bits.append("【上一周课表摘要（参考进度与负荷，避免突增）】\n" + prev_brief)
    else:
        nxt_wp = next((x for x in (plan.get("weekly_plan") or []) if _num(x.get("week"), 0) == st["abs_week"] + 1), None)
        if nxt_wp:
            bits.append(f"【下一周主题（仅供衔接，不生成）】{nxt_wp.get('focus', '')}｜{nxt_wp.get('key', '')}")
    # 目标解析与目标配速规则 + 本周目标配速任务（由阶段/周次决定是否排目标配速课）
    _parsed, _assess, _target_txt = goal_target_info(plan.get("goal", ""), plan.get("goal_date", ""), st.get("total_weeks"))
    bits.append(_target_txt)
    _wrule = gt.week_rule(_parsed, _assess, phase=st.get("cycle_phase", ""), abs_week=st.get("abs_week", 0),
                          total_weeks=st.get("total_weeks", 0), week_in_cycle=st.get("week_in_cycle", 0),
                          cycle_week_total=st.get("cycle_week_total", 0))
    if _wrule:
        bits.append(_wrule)
    goal_races = _goal_races(plan.get("goal", ""), plan.get("goal_date", ""))
    extra = "\n".join(bits)
    ctx = build_context(dpw, start, extra_context=extra, cutoff=start, goal_race=goal_races)
    txt = llm_client.chat_json(SYSTEM_PROMPT, ctx, timeout=180)
    if not isinstance(txt, dict):
        raise RuntimeError("模型返回格式异常（非 JSON 对象），请重试一次")
    p2 = _normalize_days(txt, dpw, start, cutoff=start, goal_race=goal_races)
    days = p2.get("days") or []
    entry = _goal_week_entry(st, days, p2.get("generated_at") or "",
                             txt.get("cycle_summary") or "")
    plan.setdefault("weeks", {})[wk] = entry
    plan["current_week"] = wk
    plan["target"] = _target_snapshot(_parsed, _assess)
    if st["abs_week"] == 1:
        plan["days"] = days
        plan["cycle_summary"] = entry.get("cycle_summary") or plan.get("cycle_summary", "")
    plan.pop("_normalized", None)
    GOAL_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan, goal_week_state(plan, wk)


def get_plan():
    return load_json(PLAN_FILE, None)


def get_goal_plan():
    plan = load_json(GOAL_FILE, None)
    if isinstance(plan, dict):
        plan = ensure_goal_plan_shape(plan)
    return plan


def clear_goal_plan() -> bool:
    """删除目标训练计划文件；返回是否真的删除了内容。"""
    if GOAL_FILE.exists():
        GOAL_FILE.unlink()
        return True
    return False


def add_rpe(entry: dict, old_date: str | None = None):
    rpe = load_json(RPE_FILE, [])
    if not isinstance(rpe, list):
        rpe = []
    entry = dict(entry or {})
    d = str(entry.get("date") or "").strip()
    try:
        datetime.fromisoformat(d).date()
    except Exception:
        raise RuntimeError("请填写有效日期")
    try:
        val = int(entry.get("rpe"))
        if not (1 <= val <= 10):
            raise ValueError
    except Exception:
        raise RuntimeError("RPE 需为 1–10 的整数")
    entry["date"] = d
    entry["activity"] = str(entry.get("activity") or "").strip()
    entry["note"] = str(entry.get("note") or "").strip()
    entry["rpe"] = val
    drop = {d}
    if old_date:
        drop.add(str(old_date))
    rpe = [x for x in rpe if x.get("date") not in drop]
    rpe.append(entry)
    rpe.sort(key=lambda x: x.get("date", ""))
    RPE_FILE.write_text(json.dumps(rpe, ensure_ascii=False, indent=1), encoding="utf-8")
    return rpe


def delete_rpe(day: str) -> list:
    rpe = load_json(RPE_FILE, [])
    if not isinstance(rpe, list):
        rpe = []
    rpe = [x for x in rpe if x.get("date") != str(day)]
    RPE_FILE.write_text(json.dumps(rpe, ensure_ascii=False, indent=1), encoding="utf-8")
    return rpe
