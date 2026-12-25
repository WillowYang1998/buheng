# -*- coding: utf-8 -*-
"""训练方法库：把「课型」从口头描述变成结构化、可校验的处方。

依据（用户提供的定向越野训练资料，2026-12 整理）：
- 李卓业《我如何备战2026定向亚锦赛·体能准备 1/2》：三类强度（有氧 <82%HRmax、阈值 82-90%、无氧 >90%），
  周占比约 60-70% / 15-25% / 5-15%；把 10km 连续节奏跑拆成 6×1600m 阈值间歇；300m 重复跑练速度耐力；
  有氧跑后 100-150m 快跑激活；大赛前 400×6-8 或 1000×3-4；力量（核心、下肢、稳定性、踝、髋）。
- 李卓业《我如何备战2026定向亚锦赛·体能准备 3》：5000m 是成人定向体能的硬标尺但不唯一（青少年用 3000m）；体能进步靠日常数据而非突击测试——
  同条件 6×1600m 连续两周同配速心率降 3-5 点/体感更轻松、或同心率配速快 3-5 秒，即为提升；体能与技术是天平两端，体能重点放在备赛第一阶段（前六周）；
  技术+体能结合课＝短线路最快速度跑完每段、追逐跑（被追压力下高速读图）；比赛保持自己节奏、不被带跑。
- Sabina Aumo（芬兰）冬训周：每周 2-3 次高强度（大部分阈值、偶尔更高），山坡 5-7×800m（爬升约50m）、
  野外 5×7min、公路 8×4min；每周 1-2 次力量；每周 1-2 天不跑。
- Florian Howald（瑞士）：质量优先于数量；速度耐力占 12-16%；每周 2 次高质量力量。
- 周期训练综述：极化（约 80% 低强度 / 20% 高强度）、挪威双阈值法（一天两练阈值）属于高训练量选手的做法。
- McNeil：有氧基础、山坡间歇、循环力量、核心稳定；每周训练量增幅不超过 10%。

对每周只能练 3-4 天的业余跑者：
- 不照搬「一日双练 / 双阈值」，改为每周 1 次结构化质量课（阈值间歇为主，轮换 VO2max 间歇 / 越野法特莱克 / 爬坡间歇）。
- 质量课必须拆成「热身 → 重复组（reps × 每组时长 @ 配速/心率 + 组间恢复）→ 放松」，而不是把间歇写在一段连续 main 里。
"""
from __future__ import annotations

# 质量课类型（有结构化间歇/重复组）
QUALITY_KEYS = ("threshold", "vo2", "tempo", "fartlek", "trail_tempo", "hill")
# 低强度/辅助课类型
EASY_KEYS = ("recovery", "aerobic", "long", "strides", "strength")

TYPE_LABEL = {
    "recovery": "恢复跑",
    "aerobic": "轻松有氧",
    "long": "有氧耐力",
    "strides": "跑后加速跑",
    "threshold": "阈值间歇",
    "vo2": "VO2max 间歇",
    "tempo": "连续节奏跑",
    "fartlek": "法特莱克",
    "trail_tempo": "越野节奏/地形间歇",
    "hill": "爬坡间歇",
    "strength": "力量",
}


def fmt_pace(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 60}'{sec % 60:02d}\""


def fmt_dur(sec: float) -> str:
    """把分段用时格式化：不足 2 分钟用「94s / 40s」，否则用「3'40"」。"""
    sec = int(round(sec))
    return f"{sec // 60}'{sec % 60:02d}\"" if sec >= 120 else f"{sec}s"


def paces(eff: dict) -> dict:
    """读取各课型配速锚点（秒/公里）与带引号字符串。

    easy / tempo 来自校准；速度类优先用 eff 里显式保存的 vo2_sec / rep_sec / speed_sec，
    缺省按 tempo 推导：VO2max = tempo−35s、400m 重复 = VO2max−40s、200m 短冲 = 400m−35s。
    短距离课不从 tempo 线性外推（200m 冲刺不会是 4'1x"/km）。
    """
    try:
        e = float(eff.get("easy_sec"))
        t = float(eff.get("tempo_sec"))
    except Exception:
        e, t = 340.0, 310.0

    def _pick(key, fallback):
        try:
            v = eff.get(key)
            return float(v) if v else fallback
        except Exception:
            return fallback

    vo2 = _pick("vo2_sec", max(210.0, t - 35.0))
    rep = _pick("rep_sec", max(180.0, vo2 - 40.0))
    speed = _pick("speed_sec", max(150.0, rep - 35.0))
    out = {
        "recovery_sec": e + 20,
        "easy_sec": e,
        "aerobic_sec": e + 5,
        "long_sec": e + 5,
        "threshold_sec": t,
        "tempo_sec": t,
        "vo2_sec": vo2,
        "rep_sec": rep,
        "speed_sec": speed,
    }
    for k, v in list(out.items()):
        if k.endswith("_sec"):
            out[k[:-4]] = fmt_pace(v)
    return out


def library_lines(eff: dict) -> str:
    """注入计划提示词的课型-配速对照（纯文本）。"""
    p = paces(eff)
    return f"""【训练课型与方法库（生成质量课必须从中选型，并写出结构化重复组）】
当前生效配速锚点：easy {p['easy']}/km、tempo(阈值锚) {p['threshold']}/km、VO2max 间歇 {p['vo2']}/km（800m≈{fmt_dur(p['vo2_sec']*0.8)}）、400m 重复跑 rep {p['rep']}/km（400m≈{fmt_dur(p['rep_sec']*0.4)}）、200m 短冲 {p['speed']}/km（200m≈{fmt_dur(p['speed_sec']*0.2)}）、恢复 {p['recovery']}/km、有氧 {p['aerobic']}/km。
注意：速度类锚点来自短距离实测，不能从 tempo 线性外推；100m 加速跑不设配速、只看动作轻快。

1. threshold 阈值间歇（乳酸阈/耐乳酸，首选质量课 ★）
   - 目的：抬高乳酸阈值，让「能维持的强度」更快；比连续节奏跑更可控、恢复更快（资料：10km 节奏跑拆成 6×1600m 阈值间歇）。
   - 处方（三选一）：5×1000m @ {p['threshold']}/km（组间 90s-2min 慢跑/走）；4×6min @ {p['threshold']}/km（组间 90s 慢跑）；6×800m @ {p['threshold']}/km（组间 60-90s 慢跑）。
   - 结构：热身 10-15min @ {p['recovery']}/km → 重复组 reps × min @ {p['threshold']}/km 心率 Z4、组间 rest_min 慢跑 Z1 → 放松 5-8min。
   - 体感 RPE 7-8（只能说几个词）；总时长 40-55min；黄体期减为 4×800m 或 3×6min。
2. vo2 VO2max 间歇（拉高有氧上限/速度耐力，进阶）
   - 处方：5×800m（800m≈{fmt_dur(p['vo2_sec']*0.8)}）或 4×1000m @ {p['vo2']}/km，组间 2-3min 慢走/慢跑至 Z1-Z2；或 5×3min @ {p['vo2']}/km。开局第一组宁慢 2-3s，不抢跑。
   - 结构同上；心率 Z5 为主；RPE 9。总 40-50min。
   - 频率：最多每 7-10 天 1 次；不排在黄体期、月经期、睡眠差或静息心率偏高时；与阈值课至少隔 48h。
3. tempo 连续节奏跑（维持期/半马专项）
   - 处方：有氧跑中段连续 20-25min @ {p['threshold']}/km（Z4，RPE 7-8）；总 45-55min。疲劳或黄体期改为 threshold 分段。
4. fartlek 法特莱克（越野路线/状态一般时的质量课）
   - 处方：8×(1min 快 @ {p['threshold']}~{p['vo2']}/km + 2min 轻松跑 @ {p['aerobic']}/km)，在越野/起伏路线完成；总 40-50min；RPE 7-8。
5. trail_tempo 越野节奏/地形间歇（含爬升的质量课）
   - 处方：5×4-6min 在起伏土路/林道 @ RPE 7-8（Z3-Z4），组间 2min 慢跑；总 50-70min，累计爬升 150-300m。不套平路配速，按心率与体感。
6. hill 爬坡间歇（下肢力量与定向爬坡专项）
   - 处方：6-8×45-60s 上坡快跑（Z4-Z5，RPE 8-9），走/慢跑下坡恢复；或 5×800m 含约 50m 爬升的越野间歇；总 45-60min，累计爬升 150-250m。
7. recovery / aerobic / long 低强度课（占每周跑量 75-85%）
   - recovery：20-35min @ {p['recovery']}/km 或走跑结合，Z1-Z2，RPE 2-3。
   - aerobic：35-55min @ {p['easy']}~{p['aerobic']}/km，Z2，RPE 3-4；可在末尾加 4-6×100m 加速跑（见 strides）。
   - long（仅 N≥4 或目标计划基础期/强化期）：60-90min @ {p['easy']}~{p['aerobic']}/km，Z2；越野按累计爬升与时长。
8. strides 跑后加速跑（神经激活/步频，不单独占训练日）
   - 轻松跑/有氧跑结束后：6×100m（或 8×20s）快跑，RPE 7-8，组间走回 60-90s；不计配速；总加 8-10min。可在 session.segments 里加 {{"phase":"strides","reps":6,"min":0.5,"rest_min":1.2,"pace":"快跑（不追配速）","hr":"Z3-Z4","note":"跑后加速跑 6×100m"}}。
9. rep / speed 短距离速度课（无氧速度耐力 / 神经速度；不单独占每周质量课名额，按需穿插在基础期或赛后）
   - 400m 重复跑（rep 锚点 {p['rep']}/km，400m≈{fmt_dur(p['rep_sec']*0.4)}）：4-6×400m，组间走/慢跑 2-3min 充分恢复；RPE 9-10，Z5；用于速度耐力和跑姿经济性。
   - 200m 短冲（speed 锚点 {p['speed']}/km，200m≈{fmt_dur(p['speed_sec']*0.2)}）：4-6×200m，组间走回 2min；RPE 10，只看动作轻快，不硬追表。
   - 写在 session.segments 里用 phase="interval"、reps、min（400m@rep ≈ rep_sec*0.4/60）、pace、hr="Z5"、rest_min、rest_pace="走/慢跑 充足恢复"。仅当可训练天数 N≥4 且近期无疲劳时偶尔替代一次质量课，不连周安排。
10. strength 力量：按每周力量库安排；资料强调下肢稳定性、脚踝、核心、髋活动度（尤其越野防崴脚）。
11-12 是「执行形式」的补充（来自体能准备 3），不是新的 session.type：采用时 type 仍从上表既有 key 里选——
  6×1600m 自检→ type="threshold"；短线路高速/追逐→ type="vo2" 或 "fartlek"。不要自造 type key。
11. 体能自检基准（6×1600m；阈值间歇的一种执行形式，不占常规质量课名额，每 2-4 周排一次用于追踪体能进展，不追成绩）
   - 依据：5000m 能力是成人定向体能的硬标尺；判断进步靠日常数据而非突击测试。
   - 方法：固定路线/时段跑 6×1600m @ 阈值锚 {p['threshold']}/km，组间慢跑 90s-2min；写成 6 个 interval 段；记录平均心率与体感。
   - 判据：连续两周同配速下心率下降 3-5 点或体感更轻松，或同等心率下配速快 3-5 秒，说明体能提升；不要为测成绩突击全力跑（易提前耗尽状态或打击信心）。
   - 注意：青少年/体能薄弱者可用 6×800m 或 3000m 替代；黄体期/疲劳期不排。
12. 技术+体能结合课（定向专项；用短线路高速跑或追逐跑，在高压下保持读图专注，是「体能+技术」捏合的专项课）
   - 短线路高速版：设 4-6 条难度不大的短线路（每条 2-4min 或 300-600m），要求用最快且可控的速度跑完每一段，段间慢恢复；总时长 40-55min，RPE 7-8。
   - 追逐版：两人一组前后错开出发（后者追、前者保持读图），或水平相当者互相追逐，在高速与被追压力下维持读图专注；轮换 4-6 组。
   - 定位：属于质量课（可替代 vo2/fartlek），但强调「高速中保持技术动作」；每周仍只排 1 次结构化质量课，黄体期/疲劳期不排。"""


def methods_view(eff: dict) -> list[dict]:
    """给页面展示用的课型清单（可选）。"""
    p = paces(eff)
    return [
        {"key": "threshold", "name": "阈值间歇", "purpose": "提高乳酸阈/耐乳酸", "rx": f"5×1000m @ {p['threshold']}/km，组间 90s-2min", "rpe": "7-8", "hr": "Z4"},
        {"key": "vo2", "name": "VO2max 间歇", "purpose": "抬高有氧上限/速度耐力", "rx": f"5×800m（≈{fmt_dur(p['vo2_sec']*0.8)}）或 4×1000m @ {p['vo2']}/km，组间 2-3min", "rpe": "9", "hr": "Z5"},
        {"key": "rep", "name": "400m 重复跑", "purpose": "无氧速度耐力/跑姿经济性（不占每周质量课名额）", "rx": f"4-6×400m @ {p['rep']}/km（400m≈{fmt_dur(p['rep_sec']*0.4)}），组间走/慢跑 2-3min", "rpe": "9-10", "hr": "Z5"},
        {"key": "speed", "name": "200m 短冲", "purpose": "神经速度/步频（不追配速，只看动作）", "rx": f"4-6×200m @ {p['speed']}/km（200m≈{fmt_dur(p['speed_sec']*0.2)}），组间走回 2min", "rpe": "10", "hr": "Z5"},
        {"key": "tempo", "name": "连续节奏跑", "purpose": "半马专项/阈值维持", "rx": f"连续 20-25min @ {p['threshold']}/km", "rpe": "7-8", "hr": "Z4"},
        {"key": "fartlek", "name": "法特莱克", "purpose": "越野路线上的质量课", "rx": f"8×(1min 快 + 2min 轻松)", "rpe": "7-8", "hr": "Z3-Z4"},
        {"key": "trail_tempo", "name": "越野节奏", "purpose": "起伏地形持续跑", "rx": "5×4-6min 起伏路，组间 2min", "rpe": "7-8", "hr": "Z3-Z4"},
        {"key": "hill", "name": "爬坡间歇", "purpose": "下肢力量/定向爬坡", "rx": "6-8×45-60s 上坡，走下恢复", "rpe": "8-9", "hr": "Z4-Z5"},
    ]
