# -*- coding: utf-8 -*-
"""把步衡计划导出为佳明手表可识别的 FIT 训练课程（.fit）。

原理：Garmin Personal API 只读，不能直接把课程写进 Connect 日历；
但手表支持把 FIT workout 文件放进 GARMIN/NewFiles 后自动导入为「训练课程」。
本模块用标准库手写最小 FIT 编码器（File Id → Workout → Workout Step），
不依赖第三方库，生成的文件可用 Garmin FIT SDK / fitparse 校验。

映射规则：
- 路跑 / 越野：sport=running；时段 → 步骤（时长、强度）；路跑有干净配速时用速度区间
  （手表跑步运动下显示为配速），否则用身体基础页心率区间换算出的自定义心率区间。
- 力量日：sport=training / sub_sport=strength_training；每个动作按组数生成「动作计时 + 休息」
  的循环步骤（手表显示动作名，不区分具体器械动作）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import body_engine as be

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT_DIR = DATA / "garmin_workouts"
ZIP_FILE = DATA / "garmin_workouts.zip"
PLAN_FILE = DATA / "plan.json"
GOAL_FILE = DATA / "goal_plan.json"
BJ = timezone(timedelta(hours=8))

# FIT base type codes
T_ENUM, T_UINT8, T_UINT16, T_UINT32, T_UINT32Z, T_STRING = 0x00, 0x02, 0x84, 0x86, 0x8C, 0x07

_CRC_TABLE = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
              0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]
_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)

# FIT enums
FILE_WORKOUT = 5
SPORT_RUNNING, SPORT_TRAINING = 1, 10
SUB_GENERIC, SUB_TRAIL, SUB_STRENGTH = 0, 3, 20

INTENSITY_ACTIVE, INTENSITY_REST, INTENSITY_WARMUP, INTENSITY_COOLDOWN = 0, 1, 2, 3
DUR_TIME, DUR_OPEN, DUR_REPEAT_STEPS = 0, 5, 6
TARGET_SPEED, TARGET_HR, TARGET_OPEN = 0, 1, 2
HR_BPM_OFFSET = 100  # FIT 自定义心率绝对值需 +100，避开 0-100 的相对百分比区间


def fit_crc16(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc >> 4) & 0x0FFF) ^ _CRC_TABLE[(crc ^ b) & 0x0F]
        crc = ((crc >> 4) & 0x0FFF) ^ _CRC_TABLE[(crc ^ (b >> 4)) & 0x0F]
    return crc & 0xFFFF


def _fit_time(dt: datetime | None = None) -> int:
    dt = dt or datetime.now(timezone.utc)
    return max(0, int((dt - _FIT_EPOCH).total_seconds()))


def _fit_str(text: str, size: int) -> bytes:
    """FIT 字符串：UTF-8、NUL 结尾、定长补零；按字符边界截断。"""
    raw = (text or "").encode("utf-8")
    if len(raw) > size - 1:
        raw = raw[: size - 1]
        while raw and (raw[-1] & 0xC0) == 0x80:  # 去掉被截断的 UTF-8 续字节
            raw = raw[:-1]
        if raw and raw[-1] >= 0xC0:  # 去掉不完整的多字节起始字节
            raw = raw[:-1]
    return raw + b"\x00" * (size - len(raw))


class FitWriter:
    """极简 FIT 编码器：小端、协议 1.0、带文件头 CRC 与文件尾 CRC。"""

    def __init__(self):
        self.buf = bytearray()

    def define(self, local: int, global_num: int, fields: list[tuple[int, int, int]]):
        # fields: (field_def_num, size, base_type)
        b = bytearray([0x40 | (local & 0x0F), 0, 0])
        b += struct.pack("<H", global_num)
        b.append(len(fields))
        for num, size, btype in fields:
            b += bytes([num, size, btype])
        self.buf += b

    def data(self, local: int, payload: bytes):
        self.buf.append(local & 0x0F)
        self.buf += payload

    def finish(self) -> bytes:
        header = bytearray([14, 0x10])
        header += struct.pack("<H", 2110)  # profile version 21.10
        header += struct.pack("<I", len(self.buf))
        header += b".FIT"
        header += struct.pack("<H", fit_crc16(bytes(header)))
        body = bytes(header) + bytes(self.buf)
        return body + struct.pack("<H", fit_crc16(body))


def encode_workout(name: str, sport: int, sub_sport: int, steps: list[dict]) -> bytes:
    """steps: [{name, notes, dur_ms|None, target_type, target_value, custom_low, custom_high, intensity, repeat_from, repeat_count}]"""
    w = FitWriter()
    # ---- file_id (local 0, global 0) ----
    fid_fields = [(0, 1, T_ENUM), (1, 2, T_UINT16), (2, 2, T_UINT16), (3, 4, T_UINT32Z), (4, 4, T_UINT32)]
    w.define(0, 0, fid_fields)
    serial = int(time.time()) & 0x7FFFFFFF
    w.data(0, struct.pack("<BHHII", FILE_WORKOUT, 1, 0, serial, _fit_time()))
    # ---- workout (local 1, global 26) ----
    NAME_SZ, NOTES_SZ = 40, 180
    # 字段号按 FIT profile 21.x：sport=4, num_valid_steps=6, wkt_name=8, sub_sport=11
    w.define(1, 26, [(4, 1, T_ENUM), (6, 2, T_UINT16), (8, NAME_SZ, T_STRING), (11, 1, T_ENUM)])
    w.data(1, struct.pack("<BH", sport, len(steps)) + _fit_str(name, NAME_SZ) + struct.pack("<B", sub_sport))
    # ---- workout_step (local 2, global 27) ----
    w.define(2, 27, [
        (254, 2, T_UINT16),   # message_index
        (0, NAME_SZ, T_STRING),
        (1, 1, T_ENUM),       # duration_type
        (2, 4, T_UINT32),     # duration_value (time: ms; repeat: start index)
        (3, 1, T_ENUM),       # target_type
        (4, 4, T_UINT32),     # target_value (zone / repeat count)
        (5, 4, T_UINT32),     # custom_target_value_low
        (6, 4, T_UINT32),     # custom_target_value_high
        (7, 1, T_ENUM),       # intensity
        (8, NOTES_SZ, T_STRING),
    ])
    for i, s in enumerate(steps):
        if s.get("repeat_count"):
            payload = struct.pack(
                "<H", i) + _fit_str("", NAME_SZ) + struct.pack(
                "<BIBIIIB", DUR_REPEAT_STEPS, int(s["repeat_from"]), TARGET_OPEN, int(s["repeat_count"]), 0, 0, INTENSITY_ACTIVE
            ) + _fit_str("", NOTES_SZ)
        else:
            dur_type = DUR_TIME if s.get("dur_ms") is not None else DUR_OPEN
            dur_val = int(s.get("dur_ms") or 0)
            payload = struct.pack(
                "<H", i) + _fit_str(s.get("name", ""), NAME_SZ) + struct.pack(
                "<BIBIIIB", dur_type, dur_val, int(s.get("target_type", TARGET_OPEN)),
                int(s.get("target_value", 0)), int(s.get("custom_low", 0)),
                int(s.get("custom_high", 0)), int(s.get("intensity", INTENSITY_ACTIVE))
            ) + _fit_str(s.get("notes", ""), NOTES_SZ)
        w.data(2, payload)
    return w.finish()


# ---------------- 计划 → 课程步骤 ----------------

def _zones_by_name() -> dict:
    try:
        z = be.compute_zones()
        return {x["zone"]: x for x in z.get("zones", []) if isinstance(x, dict) and x.get("zone")}
    except Exception:
        return {}


def _parse_hr(text: str):
    """'Z1-Z2' / 'Z2' / 'Z2-Z4' → (lo_zone, hi_zone)；无则 None。"""
    m = re.match(r"^\s*Z([1-5])(?:\s*[-–~]\s*Z?([1-5]))?\s*$", str(text or ""), re.I)
    if not m:
        return None
    lo = int(m.group(1))
    hi = int(m.group(2) or lo)
    return (min(lo, hi), max(lo, hi))


def _parse_pace(text: str):
    """只接受干净的单一配速，如 6'50\"/km；描述性文字（走、或走跑结合、多配速混排）返回 None。"""
    m = re.match(r"^\s*(\d{1,2})\s*'\s*(\d{2})\s*\"\s*/\s*km\s*$", str(text or ""))
    if not m:
        return None
    sec = int(m.group(1)) * 60 + int(m.group(2))
    if not (150 <= sec <= 900):
        return None
    return sec


def _hr_target(hr_text: str, zones: dict):
    parsed = _parse_hr(hr_text)
    if not parsed:
        return None
    lo_z, hi_z = parsed
    zlo, zhi = zones.get(f"Z{lo_z}"), zones.get(f"Z{hi_z}")
    if zlo and zhi and isinstance(zlo.get("low"), (int, float)) and isinstance(zhi.get("high"), (int, float)):
        return {
            "target_type": TARGET_HR, "target_value": 0,
            "custom_low": int(round(zlo["low"])) + HR_BPM_OFFSET,
            "custom_high": int(round(zhi["high"])) + HR_BPM_OFFSET,
        }
    # 没有身体基础数据时退化为单区间目标（取较低区间，避免强度超标）
    return {"target_type": TARGET_HR, "target_value": lo_z, "custom_low": 0, "custom_high": 0}


def _speed_target(pace_sec: int):
    """配速 → 速度区间（m/s × 1000，FIT 自定义速度单位）。目标配速 ±5 秒/公里。"""
    # 下限 = 较慢速度（配速 +5 秒），上限 = 较快速度（配速 −5 秒），数值上 low < high
    low = int(round(1000.0 / (pace_sec + 5) * 1000))
    high = int(round(1000.0 / (pace_sec - 5) * 1000))
    return {"target_type": TARGET_SPEED, "target_value": 0, "custom_low": low, "custom_high": high}


_PHASE_ZH = {"warmup": "热身", "main": "主课", "cooldown": "放松", "interval": "间歇", "strides": "加速跑"}
_PHASE_INT = {"warmup": INTENSITY_WARMUP, "main": INTENSITY_ACTIVE, "cooldown": INTENSITY_COOLDOWN,
              "interval": INTENSITY_ACTIVE, "strides": INTENSITY_ACTIVE}


def _session_steps(day: dict, zones: dict) -> list[dict]:
    sess = day.get("session") or {}
    trail = day.get("track") == "越野"
    steps = []
    for seg in sess.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        try:
            minutes = float(seg.get("min") or 0)
        except Exception:
            minutes = 0
        if minutes <= 0:
            continue
        phase = str(seg.get("phase") or "main").lower()
        pace_txt = str(seg.get("pace") or "")
        hr_txt = str(seg.get("hr") or "")
        notes = " · ".join(x for x in [pace_txt, hr_txt, str(seg.get("note") or "")] if x)
        # 目标优先级：路跑干净配速 → 速度区间；否则心率区间；都没有则不限
        target = None
        if not trail:
            pace_sec = _parse_pace(pace_txt)
            if pace_sec:
                target = _speed_target(pace_sec)
        if target is None:
            target = _hr_target(hr_txt, zones)
        if target is None:
            target = {"target_type": TARGET_OPEN, "target_value": 0, "custom_low": 0, "custom_high": 0}
        try:
            reps = int(seg.get("reps") or 0)
        except Exception:
            reps = 0
        if reps >= 2:
            # 结构化重复组：工作段 + 组间恢复 + repeat 步骤（FIT DUR_REPEAT_STEPS）
            idx = len(steps)
            work = {
                "name": _PHASE_ZH.get(phase, phase),
                "notes": notes,
                "dur_ms": int(round(minutes * 60 * 1000)),
                "intensity": _PHASE_INT.get(phase, INTENSITY_ACTIVE),
            }
            work.update(target)
            steps.append(work)
            try:
                rest_min = float(seg.get("rest_min") or 1.5)
            except Exception:
                rest_min = 1.5
            rest_min = max(0.0, min(10.0, rest_min))
            rest_hr = str(seg.get("rest_hr") or "Z1")
            rest_target = _hr_target(rest_hr, zones) or {
                "target_type": TARGET_OPEN, "target_value": 0, "custom_low": 0, "custom_high": 0}
            rest_step = {
                "name": "组间恢复",
                "notes": " ".join(x for x in [str(seg.get("rest_pace") or "慢跑/走"), rest_hr] if x),
                "dur_ms": int(round(rest_min * 60 * 1000)),
                "intensity": INTENSITY_REST,
            }
            rest_step.update(rest_target)
            steps.append(rest_step)
            steps.append({"name": "", "notes": "", "repeat_count": reps, "repeat_from": idx})
            continue
        step = {
            "name": _PHASE_ZH.get(phase, phase),
            "notes": notes,
            "dur_ms": int(round(minutes * 60 * 1000)),
            "intensity": _PHASE_INT.get(phase, INTENSITY_ACTIVE),
        }
        step.update(target)
        steps.append(step)
    return steps


def _parse_sets(sets_text: str):
    """'3×10/侧' / '3×12-15' / '3×45秒' / '3组×30秒' → (sets, per_set_seconds, kind)。"""
    txt = str(sets_text or "")
    m = re.search(r"(\d+)\s*组?\s*[×xX*]\s*(\d+)(?:\s*[-~–—]\s*(\d+))?\s*(秒|s|次)?", txt)
    per_side = bool(re.search(r"/\s*侧|每侧", txt))
    if not m:
        return 1, 45, "time"
    sets = max(1, min(10, int(m.group(1))))
    a = int(m.group(2))
    b = int(m.group(3) or a)
    unit = (m.group(4) or "").lower()
    if unit in ("秒", "s"):
        sec = b
        kind = "time"
    else:
        sec = max(a, b) * 3  # 每次约 3 秒
        kind = "reps"
    if per_side:
        sec *= 2
    sec = max(15, min(600, sec))
    return sets, sec, kind


def _strength_steps(day: dict) -> list[dict]:
    items = [x for x in (day.get("strength") or []) if isinstance(x, dict)]
    steps = []
    for it in items:
        sets, sec, kind = _parse_sets(it.get("sets", ""))
        name = str(it.get("name") or "力量动作")
        note = "；".join(x for x in [str(it.get("sets") or ""), str(it.get("equip") or ""), str(it.get("cue") or "")] if x)
        active_idx = len(steps)
        steps.append({
            "name": name[:14], "notes": note, "dur_ms": sec * 1000, "intensity": INTENSITY_ACTIVE,
            "target_type": TARGET_OPEN, "target_value": 0, "custom_low": 0, "custom_high": 0,
        })
        rest_sec = 60 if sec >= 60 else 45
        steps.append({
            "name": "休息", "notes": f"组间休息 {rest_sec}s", "dur_ms": rest_sec * 1000,
            "intensity": INTENSITY_REST, "target_type": TARGET_OPEN, "target_value": 0,
            "custom_low": 0, "custom_high": 0,
        })
        if sets > 1:
            steps.append({"name": "", "notes": "", "repeat_count": sets, "repeat_from": active_idx})
    return steps


def _estimate_minutes(steps: list[dict]) -> int:
    """估算课程总时长：被 repeat 块覆盖的步骤按时长 × 次数计，不再单独累加。"""
    total_ms = 0
    covered = set()
    for i, s in enumerate(steps):
        if s.get("repeat_count"):
            j = int(s["repeat_from"])
            block = sum(int(steps[k].get("dur_ms") or 0) for k in range(j, i))
            total_ms += block * int(s["repeat_count"])
            covered.update(range(j, i))
    for i, s in enumerate(steps):
        if i not in covered and not s.get("repeat_count"):
            total_ms += int(s.get("dur_ms") or 0)
    return max(1, int(round(total_ms / 60000)))


def _safe_name(text: str) -> str:
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(text or "")).strip(" .")
    return t[:60] or "课程"


def _workout_name(day: dict, title: str) -> str:
    date = str(day.get("date") or "")
    mmdd = date[5:10] if len(date) >= 10 else date
    t = str(title or day.get("focus") or "训练")[:14]
    return f"{mmdd} {t}".strip()


def build_day_workout(day: dict, zones: dict):
    """返回 dict(sport, sub_sport, title, name, kind, steps, duration_min) 或 None（休息日）。"""
    sess = day.get("session") if isinstance(day.get("session"), dict) else None
    strength = [x for x in (day.get("strength") or []) if isinstance(x, dict)]
    # 独立力量日：track=无 或 session.type=strength，即使模型附了热身/主课/放松的描述段，也导出为力量课程
    standalone_strength = bool(strength) and (
        not sess or str(sess.get("type") or "").lower() == "strength" or str(day.get("track") or "无") == "无")
    if standalone_strength:
        steps = _strength_steps(day)
        if steps:
            return {
                "sport": SPORT_TRAINING, "sub_sport": SUB_STRENGTH,
                "title": "力量训练", "name": _workout_name(day, "力量训练"),
                "kind": "力量", "steps": steps,
                "duration_min": _estimate_minutes(steps),
            }
    if sess:
        steps = _session_steps(day, zones)
        if not steps:
            return None
        trail = day.get("track") == "越野"
        title = str(sess.get("title") or day.get("focus") or "跑步训练")
        return {
            "sport": SPORT_RUNNING, "sub_sport": SUB_TRAIL if trail else SUB_GENERIC,
            "title": title, "name": _workout_name(day, title),
            "kind": "越野" if trail else "路跑", "steps": steps,
            "duration_min": _estimate_minutes(steps),
        }
    if strength:
        steps = _strength_steps(day)
        if not steps:
            return None
        return {
            "sport": SPORT_TRAINING, "sub_sport": SUB_STRENGTH,
            "title": "力量训练", "name": _workout_name(day, "力量训练"),
            "kind": "力量", "steps": steps,
            "duration_min": _estimate_minutes(steps),
        }
    return None


def _load_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _clear_fit_files(out_dir: Path) -> list[str]:
    """清空目录下旧 .fit；返回删不掉的文件名（Windows 上被打开/占用时）。"""
    locked = []
    if not out_dir.exists():
        return locked
    for old in sorted(out_dir.glob("*.fit")):
        try:
            old.unlink()
        except OSError:
            locked.append(old.name)
    return locked


def _export_plan(plan: dict | None, subdir: str, prefix: str, zones: dict):
    out_dir = OUT_DIR / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.fit"):
        try:
            old.unlink()
        except Exception:
            pass
    files = []
    if not isinstance(plan, dict):
        return files
    for d in plan.get("days") or []:
        if not isinstance(d, dict):
            continue
        w = build_day_workout(d, zones)
        if not w:
            continue
        try:
            data = encode_workout(w["name"], w["sport"], w["sub_sport"], w["steps"])
        except Exception as e:
            files.append({"plan": prefix, "date": d.get("date", ""), "title": w["title"], "kind": w["kind"],
                          "error": f"编码失败：{e}", "file": ""})
            continue
        fname = f"{d.get('date','未知日期')}_{_safe_name(w['title'])}.fit"
        fpath = out_dir / fname
        fpath.write_bytes(data)
        real_steps = sum(1 for s in w["steps"] if not s.get("repeat_count"))
        files.append({
            "plan": prefix, "date": d.get("date", ""), "weekday": d.get("weekday", ""),
            "title": w["title"], "kind": w["kind"], "steps": real_steps,
            "duration_min": w["duration_min"], "size": len(data),
            "file": f"{subdir}/{fname}",
        })
    return files


README_TXT = """步衡 · 佳明训练课程导出说明
================================

1. 用 USB 数据线把手表连到电脑，打开「此电脑」里的 Garmin 设备。
2. 进入 Garmin 文件夹：
   - 有 NewFiles 文件夹：把 .fit 文件复制进 Garmin/NewFiles
   - 没有 NewFiles：新建一个，或复制进 Garmin/Workouts
3. 安全弹出/拔掉数据线，手表会自动把课程导入到「训练 → 我的训练 / 训练课程」。
4. 开始跑步时选择对应课程即可按步骤提示（配速/心率区间、热身-主课-放松、力量计时）。

说明：
- 路跑课按配速区间（±5 秒/公里）或心率区间提示；越野课按心率区间提示，爬升/技术提示写在步骤备注里。
- 力量课是「动作计时 + 组间休息」的循环计时，手表会显示动作名，但不会识别具体器械动作。
- 这是把课程文件直接放进手表，不会出现在 Garmin Connect 的网页/App 日历里。
- 重新导出会覆盖本文件夹中之前生成的 .fit 文件。
"""


def export_all(plans: list[str] | None = None) -> dict:
    """导出指定计划的非休息日课程为 .fit，并打包 ZIP。

    plans: None = 常规+目标都导出（CLI 默认）；["regular"] / ["goal"] = 只导出其中一个。
    关键约束：
    - 每个计划目录在导出前都清空旧 .fit：某计划没有计划文件（如目标训练为空）时，
      不放任何历史文件，目录也一并移除；
    - ZIP 只打包本次实际生成的文件 + 使用说明，不再整目录 rglob（避免把锁住删不掉的
      旧文件静默打进压缩包）；
    - 若旧文件被占用无法清理，不中断导出，但记入 warnings 且不会进入 ZIP。
    """
    zones = _zones_by_name()
    wanted = set(plans or ["regular", "goal"])
    specs = [("regular", PLAN_FILE, "常规训练", "常规"), ("goal", GOAL_FILE, "目标训练", "目标")]
    wanted &= {k for k, _, _, _ in specs}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    warnings = []
    for key, plan_file, subdir, prefix in specs:
        sub_dir = OUT_DIR / subdir
        # 1) 先清掉该目录下所有旧 .fit（没有计划 / 未选中计划也照清）
        stale = _clear_fit_files(sub_dir)
        if stale:
            warnings.append(f"{subdir} 下有旧文件被占用无法清理，已排除在 ZIP 之外：" + "、".join(stale))
        # 2) 只有本次选中且计划文件存在且含 days 时才生成
        plan = _load_json(plan_file) if key in wanted else None
        if isinstance(plan, dict) and plan.get("days"):
            out += _export_plan(plan, subdir, prefix, zones)
        else:
            # 空目录直接移除，文件夹与 ZIP 里都不出现空的「目标训练」
            try:
                if sub_dir.exists() and not any(sub_dir.iterdir()):
                    sub_dir.rmdir()
            except OSError:
                pass
    readme = OUT_DIR / "使用说明.txt"
    readme.write_text(README_TXT, encoding="utf-8")

    # 3) 只打包本次实际生成的文件：常规训练在前、目标训练在后，使用说明最后
    ok_files = [f for f in out if not f.get("error")]
    zip_items = [(OUT_DIR / f["file"], f["file"]) for f in ok_files if (OUT_DIR / f["file"]).exists()]
    zip_items.append((readme, "使用说明.txt"))
    tmp_zip = ZIP_FILE.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for path, arc in zip_items:
                z.write(path, arc)
        os.replace(tmp_zip, ZIP_FILE)
    except OSError as e:
        try:
            if tmp_zip.exists():
                tmp_zip.unlink()
        except OSError:
            pass
        raise RuntimeError(f"ZIP 写入失败（可能被下载/压缩软件占用，请关闭后重试）：{e}") from e

    return {
        "ok": True,
        "count": len(ok_files),
        "files": out,
        "errors": [f for f in out if f.get("error")],
        "warnings": warnings,
        "plans": sorted(wanted),
        "zip": str(ZIP_FILE),
        "dir": str(OUT_DIR),
        "name": "步衡佳明课程.zip",
    }


if __name__ == "__main__":
    r = export_all()
    print(json.dumps({k: v for k, v in r.items() if k != "files"}, ensure_ascii=False, indent=2))
    for f in r["files"]:
        print(f)
