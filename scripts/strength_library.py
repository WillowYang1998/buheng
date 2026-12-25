# -*- coding: utf-8 -*-
"""力量训练动作库（受控清单）。

用途：定向越野/跑步的力量训练，LLM 只能从此清单选动作，避免编造动作或危险建议。
每个动作给出：设备、目标肌群、建议组数×次数、要点、对定向越野的相关性。
"""
from __future__ import annotations

# 类别：bodyweight(徒手) / gym(健身房器械) / kettlebell(壶铃) / band(弹力带)
LIBRARY = {
    "下肢力量": [
        {"id": "squat", "name": "徒手深蹲", "equip": "无", "cat": "bodyweight",
         "sets": "3×12-15", "target": "股四头肌/臀大肌", "cue": "膝对齐脚尖，下蹲至大腿近水平",
         "rel": "爬升主力肌群"},
        {"id": "goblet_squat", "name": "高脚杯深蹲", "equip": "哑铃/壶铃", "cat": "gym",
         "sets": "3×10-12", "target": "股四头肌/臀/核心", "cue": "哑铃贴胸，肘沿身体内侧下蹲",
         "rel": "负重爬升耐力"},
        {"id": "split_squat", "name": "保加利亚分腿蹲", "equip": "哑铃+凳子", "cat": "gym",
         "sets": "3×8-10/侧", "target": "单腿股四头/臀", "cue": "后脚垫高，前膝不过脚尖过多",
         "rel": "单腿爬升与下坡稳定"},
        {"id": "lunge", "name": "弓步蹲", "equip": "无", "cat": "bodyweight",
         "sets": "3×10/侧", "target": "臀腿/平衡", "cue": "前后腿均约90度，躯干直立",
         "rel": "越野不平地面单腿力量"},
        {"id": "step_up", "name": "台阶踏步", "equip": "稳固台阶", "cat": "bodyweight",
         "sets": "3×10/侧", "target": "臀腿/单腿稳定", "cue": "全脚掌踩稳，推起不借后腿蹬地",
         "rel": "直接模拟上坡/上台阶"},
        {"id": "leg_press", "name": "坐姿腿举", "equip": "腿举机", "cat": "gym",
         "sets": "3×10-12", "target": "股四头/臀", "cue": "不锁死膝关节，缓慢下放",
         "rel": "基础下肢力量"},
        {"id": "leg_curl", "name": "俯卧腿弯举", "equip": "腿弯举机", "cat": "gym",
         "sets": "3×12", "target": "腘绳肌", "cue": "缓慢离心，不借力甩腿",
         "rel": "下坡制动/膝保护"},
        {"id": "rdl", "name": "罗马尼亚硬拉", "equip": "哑铃/杠铃", "cat": "gym",
         "sets": "3×8-10", "target": "腘绳肌/臀/下背", "cue": "屈髋后送，背挺直，感受腿后侧拉伸",
         "rel": "后链力量/下坡控制"},
    ],
    "单腿与稳定": [
        {"id": "single_leg_deadlift", "name": "单腿硬拉", "equip": "无/哑铃", "cat": "bodyweight",
         "sets": "3×8/侧", "target": "腘绳肌/平衡/本体感觉", "cue": "支撑膝微屈，躯干与后腿成一直线",
         "rel": "越野不平地面防扭伤"},
        {"id": "glute_bridge", "name": "臀桥", "equip": "无", "cat": "bodyweight",
         "sets": "3×15", "target": "臀大肌/腘绳", "cue": "顶髋时夹臀，不塌腰",
         "rel": "臀肌激活/爬升推进"},
        {"id": "side_plank", "name": "侧平板支撑", "equip": "无", "cat": "bodyweight",
         "sets": "3×30-45秒/侧", "target": "腹斜肌/臀中肌", "cue": "身体成一条直线，髋不下沉",
         "rel": "躯干抗侧倾/越野稳定"},
        {"id": "calf_raise", "name": "提踵", "equip": "无/台阶", "cat": "bodyweight",
         "sets": "3×15-20", "target": "小腿三头肌/跟腱", "cue": "慢起慢落，顶端停顿1秒",
         "rel": "爬蹬与落地缓冲，跟腱耐受"},
    ],
    "核心与防伤": [
        {"id": "plank", "name": "平板支撑", "equip": "无", "cat": "bodyweight",
         "sets": "3×45-60秒", "target": "核心整体", "cue": "收腹夹臀，不塌腰不撅臀",
         "rel": "长距离下坡躯干稳定"},
        {"id": "dead_bug", "name": "死虫式", "equip": "无", "cat": "bodyweight",
         "sets": "3×10/侧", "target": "深层核心/抗伸展", "cue": "腰贴地，对侧手脚缓慢伸展",
         "rel": "核心稳定防下背劳损"},
        {"id": "pallof_press", "name": "Pallof 抗旋转推", "equip": "弹力带/龙门架", "cat": "band",
         "sets": "3×12/侧", "target": "腹斜肌/抗旋转", "cue": "对抗旋转，躯干保持正对前方",
         "rel": "越野转向时躯干抗扭"},
        {"id": "bird_dog", "name": "鸟狗式", "equip": "无", "cat": "bodyweight",
         "sets": "3×10/侧", "target": "核心/平衡", "cue": "对侧手脚伸展，骨盆不晃动",
         "rel": "本体感觉与核心稳定"},
    ],
    "髋与活动度": [
        {"id": "hip_flexor_stretch", "name": "髋屈肌拉伸", "equip": "无", "cat": "bodyweight",
         "sets": "2×40秒/侧", "target": "髂腰肌", "cue": "弓步下沉，收腹避免塌腰",
         "rel": "久坐/跑后髋前侧紧张"},
        {"id": "90_90_hip", "name": "90/90 髋旋转", "equip": "无", "cat": "bodyweight",
         "sets": "2×8/侧", "target": "髋内外旋活动度", "cue": "缓慢换边，感受髋部旋转",
         "rel": "越野步幅与转向灵活"},
        {"id": "fire_hydrant", "name": "消防栓式臀中肌", "equip": "无/弹力带", "cat": "band",
         "sets": "2×12/侧", "target": "臀中肌", "cue": "四点跪姿，髋外展不带动躯干",
         "rel": "膝稳定/防髂胫束问题"},
    ],
}

ALL = [ex for group in LIBRARY.values() for ex in group]
IDS = {ex["id"]: ex for ex in ALL}


def compact() -> str:
    """给 LLM 的精简动作清单文本。"""
    lines = []
    for group, exs in LIBRARY.items():
        lines.append(f"[{group}]")
        for e in exs:
            lines.append(f"  {e['id']}: {e['name']} | 设备:{e['equip']} | {e['sets']} | "
                         f"目标:{e['target']} | 要点:{e['cue']} | 相关性:{e['rel']}")
    return "\n".join(lines)


def validate(ids):
    """剔除不在库中的动作 ID，返回 (有效ID, 无效ID)。"""
    ok = [i for i in ids if i in IDS]
    bad = [i for i in ids if i not in IDS]
    return ok, bad
