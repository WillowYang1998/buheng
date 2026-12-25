# -*- coding: utf-8 -*-
"""轨迹地图引擎：GPX 解析、天地图 Key 本机隔离、OSM 路网区域离线包。

合规口径（2026-12-22 定）：
1. 天地图 tk 只存项目目录内 config/tianditu-tk（已被 .gitignore 排除），仅供服务端代理在线瓦片；
   不读用户目录、不下发到前端源码、不随分享包分发。
2. 天地图瓦片仅在线代理，不落地为离线包（服务端仅做 15 分钟进程内存短时复用，不写盘、退出即清）；
   离线包只含 GPX 轨迹与 OSM 路网子集（ODbL 1.0，须署名 "© OpenStreetMap contributors"）。
3. 天地图 CGCS2000 与 GPX/OSM 的 WGS-84 在 Web 制图尺度下为亚米级差异，可直接叠加。
4. 不缓存、不转存高德/百度/腾讯等商业图商数据。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
GPX_DIR = DATA / "gpx"
OFFLINE_DIR = DATA / "offline_maps"
BJ = timezone(timedelta(hours=8))

ATTRIBUTION_OSM = "© OpenStreetMap contributors (ODbL 1.0)"
ATTRIBUTION_DEM = "等高线高程：AWS Terrain Tiles（Mapzen；SRTM/Copernicus 等公开 DEM）"
TK_FILE = ROOT / "config" / "tianditu-tk"
DEM_DIR = DATA / "dem_cache"
DEM_TILE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
TIANDITU_SUBDOMAINS = ["t0", "t1", "t2", "t3", "t4", "t5", "t6", "t7"]
TIANDITU_LAYERS = {"vec", "img", "ter", "cva", "cta", "cvb"}
UA = "BuhengLocalMap/1.0 (local personal training workbench)"
# 天地图「浏览器端」Key 会校验 User-Agent，服务端代理瓦片须使用标准浏览器 UA（403 code 301012）
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 只取与跑步/越野相关的道路等级，剔除 construction/proposed 等噪声
HIGHWAY_RE = (
    "^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|"
    "living_street|service|pedestrian|track|path|footway|steps|cycleway|"
    "bridleway|road|raceway|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"
)
MAX_BBOX_AREA = 0.30          # 约 30x30 km，防止公共 Overpass 超时
MAX_BBOX_SPAN = 0.70          # 单边上限（度）
MAX_WAYS = 16000
MAX_POINTS_TRACK = 4000
HTTP_TIMEOUT = 75


# ---------- 天地图 Key 池（项目目录 config/，仅服务端使用；按顺序自动切换） ----------
_TK_RE = re.compile(r"[A-Za-z0-9_\-]{8,128}")
_TK_LOCK = threading.Lock()
_TK_STATE: dict[tuple[str, str], dict] = {}   # (tk, layer) -> {"strikes", "cool_until", "last_err"}
# 天地图限流是「按 Key + 按图层」的瞬时 QPS 限制（返回 302010「请求已限流，请稍后重试」）：
# 冷却从 20 秒起指数退避（上限 10 分钟），且只冷却出问题的那个图层，其余图层仍用同一 Key。
_TK_COOL_MIN = 20.0
_TK_COOL_MAX = 600.0
_TK_WAIT_MAX = 4.0                   # 所有 Key 都在短冷却内时最多等这么久再重试

# 瓦片短时内存复用（仅服务进程内存，不写盘；降低重复加载对上游配额与 QPS 的消耗）
_TILE_CACHE_TTL = 900.0              # 15 分钟
_TILE_CACHE_MAX = 512                # 约 5–20 MB
_TILE_CACHE: "OrderedDict[str, tuple[float, bytes, str]]" = OrderedDict()
_TILE_LOCK = threading.Lock()
_TILE_INFLIGHT: dict[str, threading.Event] = {}

# 上游请求平滑：并发上限 + 最小发起间隔，避免整屏 30+ 瓦片同时打向天地图触发 QPS 限流
_TILE_MAX_CONCURRENCY = 4
_TILE_MIN_INTERVAL = 0.05            # 秒（约 20 次/秒）
_TILE_SEM = threading.BoundedSemaphore(_TILE_MAX_CONCURRENCY)
_TILE_PACE_LOCK = threading.Lock()
_TILE_NEXT_START = 0.0


def _mask_tk(tk: str) -> str:
    return (tk[:4] + "***" + tk[-4:]) if len(tk) > 10 else "***"


def get_tks() -> list[str]:
    """读取本机 Key 池（每行一个，去重保序）。旧版单 Key 文件天然兼容。"""
    try:
        raw = TK_FILE.read_text(encoding="utf-8")
    except Exception:
        return []
    out: list[str] = []
    for line in raw.splitlines():
        v = line.strip()
        if v and _TK_RE.fullmatch(v) and v not in out:
            out.append(v)
    return out


def get_tk() -> str:
    """当前首选 Key（兼容旧调用）。"""
    keys = get_tks()
    return keys[0] if keys else ""


def _write_tks(keys: list[str]) -> None:
    TK_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = TK_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(keys) + ("\n" if keys else ""), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, TK_FILE)


def set_tk(value: str) -> None:
    """保存一个 Key：去重后置于池首（优先使用），其余 Key 保留作自动回退。"""
    v = str(value or "").strip()
    if not v:
        raise ValueError("密钥不能为空")
    if not _TK_RE.fullmatch(v):
        raise ValueError("密钥格式无效（仅允许字母、数字、下划线与连字符，8–128 位）")
    keys = [k for k in get_tks() if k != v]
    keys.insert(0, v)
    _write_tks(keys)
    with _TK_LOCK:
        for st_key in [sk for sk in _TK_STATE if sk[0] == v]:
            _TK_STATE.pop(st_key, None)


def clear_tk() -> None:
    try:
        TK_FILE.unlink()
    except FileNotFoundError:
        pass
    with _TK_LOCK:
        _TK_STATE.clear()


def _tk_view(tk: str, now: float) -> dict:
    limited: list[str] = []
    kind = ""
    cool = 0.0
    with _TK_LOCK:
        for (k, layer), st in _TK_STATE.items():
            if k != tk:
                continue
            cu = float(st.get("cool_until") or 0)
            if cu > now:
                limited.append(layer)
                cool = max(cool, cu)
                kind = st.get("last_err") or "limited"
    limited.sort()
    return {
        "masked": _mask_tk(tk),
        "status": (kind or "limited") if limited else "ok",
        "cool_until": int(cool) if limited else 0,
        "limited_layers": limited,
    }


def tk_status() -> dict:
    keys = get_tks()
    now = time.time()
    with _TILE_LOCK:
        cache_n = len(_TILE_CACHE)
    return {
        "configured": bool(keys),
        "count": len(keys),
        "masked": _mask_tk(keys[0]) if keys else "",
        "keys": [_tk_view(k, now) for k in keys],
        "storage": str(TK_FILE),
        "tile_cache": {
            "entries": cache_n,
            "max": _TILE_CACHE_MAX,
            "ttl_sec": int(_TILE_CACHE_TTL),
            "scope": "仅本机服务进程内存，不写盘、不进离线包",
        },
        "pacing": {
            "max_concurrency": _TILE_MAX_CONCURRENCY,
            "min_interval_ms": int(_TILE_MIN_INTERVAL * 1000),
        },
        "note": "Key 仅存本项目 config 目录（可保存多个，按顺序优先尝试，某 Key 某图层限流时自动切换/冷却），由服务端代理使用，不进入浏览器代码，不随分享包分发",
    }


def tianditu_tile_url(layer: str, z: int, x: int, y: int, tk: str) -> str:
    """天地图 WMTS 球面墨卡托瓦片（_w），TILEROW/TILECOL 与标准 XYZ 一致。"""
    if layer not in TIANDITU_LAYERS:
        raise ValueError("无效图层")
    sub = TIANDITU_SUBDOMAINS[(z + x + y) % len(TIANDITU_SUBDOMAINS)]
    q = urllib.parse.urlencode({
        "SERVICE": "WMTS", "REQUEST": "GetTile", "VERSION": "1.0.0",
        "LAYER": layer, "STYLE": "default", "TILEMATRIXSET": "w",
        "FORMAT": "tiles", "TILEMATRIX": z, "TILEROW": y, "TILECOL": x,
        "tk": tk,
    })
    return f"https://{sub}.tianditu.gov.cn/{layer}_w/wmts?{q}"


class TileRateLimited(Exception):
    """天地图返回 429 / code 302010「该 tk 已限流」。"""


class TileKeyInvalid(Exception):
    """天地图 Key 无效或未授权（HTTP 401/403）。"""


def _pace_upstream() -> None:
    """上游请求平滑：相邻两次请求发起至少间隔 _TILE_MIN_INTERVAL 秒。"""
    global _TILE_NEXT_START
    with _TILE_PACE_LOCK:
        now = time.monotonic()
        wait = _TILE_NEXT_START - now
        _TILE_NEXT_START = (now if wait < 0 else _TILE_NEXT_START) + _TILE_MIN_INTERVAL
    if wait > 0:
        time.sleep(wait)


def _fetch_tile_http(tk: str, layer: str, z: int, x: int, y: int) -> tuple[bytes, str]:
    url = tianditu_tile_url(layer, z, x, y, tk)
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(), (r.headers.get("Content-Type") or "image/png")
    except urllib.error.HTTPError as ex:
        body = b""
        try:
            body = ex.read() or b""
        except Exception:
            pass
        if ex.code == 429 or b"302010" in body or "限流".encode("utf-8") in body:
            raise TileRateLimited("该 tk 已限流（302010）") from None
        if ex.code in (401, 403):
            raise TileKeyInvalid(f"tk 无效或未授权（HTTP {ex.code}）") from None
        raise


def _fetch_tile_with(tk: str, layer: str, z: int, x: int, y: int) -> tuple[bytes, str]:
    """上游请求入口：并发上限 + 最小间隔平滑，避免整屏瓦片同时打向天地图触发 QPS 限流。"""
    with _TILE_SEM:
        _pace_upstream()
        return _fetch_tile_http(tk, layer, z, x, y)


def _tk_mark_ok(tk: str, layer: str) -> None:
    with _TK_LOCK:
        _TK_STATE.pop((tk, layer), None)


def _tk_mark_fail(tk: str, layer: str, kind: str) -> None:
    now = time.time()
    with _TK_LOCK:
        st = _TK_STATE.setdefault((tk, layer), {"strikes": 0})
        st["strikes"] = int(st.get("strikes") or 0) + 1
        cool = min(_TK_COOL_MAX, _TK_COOL_MIN * (2 ** (st["strikes"] - 1)))
        st["cool_until"] = now + cool
        st["last_err"] = kind


def _tile_cache_get(key: str) -> tuple[bytes, str] | None:
    now = time.monotonic()
    with _TILE_LOCK:
        hit = _TILE_CACHE.get(key)
        if not hit:
            return None
        ts, raw, ctype = hit
        if now - ts > _TILE_CACHE_TTL:
            _TILE_CACHE.pop(key, None)
            return None
        _TILE_CACHE.move_to_end(key)
        return raw, ctype


def _tile_cache_put(key: str, raw: bytes, ctype: str) -> None:
    with _TILE_LOCK:
        _TILE_CACHE[key] = (time.monotonic(), raw, ctype)
        _TILE_CACHE.move_to_end(key)
        while len(_TILE_CACHE) > _TILE_CACHE_MAX:
            _TILE_CACHE.popitem(last=False)


def _fetch_tile_upstream(layer: str, z: int, x: int, y: int) -> tuple[bytes, str]:
    """按 Key 池顺序取瓦片：健康 Key 优先；某 Key 在某图层限流只冷却该 (Key, 图层)；
    所有 Key 都在冷却时，若最早恢复在 _TK_WAIT_MAX 秒内则等待后重试一轮，否则立即报错不空转。"""
    keys = get_tks()
    if not keys:
        raise ValueError("未配置天地图密钥")
    last_err: Exception | None = None
    for round_i in range(2):
        now = time.time()
        with _TK_LOCK:
            cool_of = {
                k: float((_TK_STATE.get((k, layer)) or {}).get("cool_until") or 0)
                for k in keys
            }
        healthy = [k for k in keys if cool_of[k] <= now]
        if not healthy:
            if round_i == 0:
                wait = min(cool_of.values()) - now
                if 0 < wait <= _TK_WAIT_MAX:
                    time.sleep(wait + 0.05)
                    continue
            with _TK_LOCK:
                kinds = {(_TK_STATE.get((k, layer)) or {}).get("last_err") for k in keys}
            if kinds == {"invalid"}:
                raise TileKeyInvalid("天地图 Key 在该图层均无效或未授权，请更换 Key")
            raise TileRateLimited("天地图 Key 在该图层均被限流冷却中，稍候会自动恢复重试")
        for tk in healthy:
            try:
                raw, ctype = _fetch_tile_with(tk, layer, z, x, y)
            except TileRateLimited as ex:
                _tk_mark_fail(tk, layer, "limited")
                last_err = ex
                continue
            except TileKeyInvalid as ex:
                _tk_mark_fail(tk, layer, "invalid")
                last_err = ex
                continue
            _tk_mark_ok(tk, layer)
            return raw, ctype
    if isinstance(last_err, TileKeyInvalid):
        with _TK_LOCK:
            any_limited = any(
                (_TK_STATE.get((k, layer)) or {}).get("last_err") == "limited" for k in keys
            )
        if not any_limited:
            raise last_err
    raise TileRateLimited("天地图 Key 均被限流（302010），请稍后重试或添加新 Key")


def fetch_tile(layer: str, z: int, x: int, y: int) -> tuple[bytes, str]:
    """取瓦片：先查短时内存缓存；同瓦片并发请求合并（single-flight）；再去上游取。"""
    if layer not in TIANDITU_LAYERS:
        raise ValueError("无效图层")
    if not (0 <= z <= 18 and x >= 0 and y >= 0 and x < (1 << z) and y < (1 << z)):
        raise ValueError("瓦片坐标越界")
    if not get_tks():
        raise ValueError("未配置天地图密钥")
    ckey = f"{layer}/{z}/{x}/{y}"
    hit = _tile_cache_get(ckey)
    if hit:
        return hit
    with _TILE_LOCK:
        ev = _TILE_INFLIGHT.get(ckey)
        owner = ev is None
        if owner:
            ev = threading.Event()
            _TILE_INFLIGHT[ckey] = ev
    if not owner:
        ev.wait(timeout=30)
        hit = _tile_cache_get(ckey)
        if hit:
            return hit
        res = _fetch_tile_upstream(layer, z, x, y)
        _tile_cache_put(ckey, res[0], res[1])
        return res
    try:
        res = _fetch_tile_upstream(layer, z, x, y)
        _tile_cache_put(ckey, res[0], res[1])
        return res
    finally:
        with _TILE_LOCK:
            _TILE_INFLIGHT.pop(ckey, None)
        ev.set()


# ---------- GPX 解析（WGS-84） ----------
_NS = "{http://www.topografix.com/GPX/1/1}"


# ---------- DEM 瓦片（AWS Terrain Tiles，terrarium 编码；公开数据，服务端代理 + 本机缓存） ----------
def fetch_dem_tile(z: int, x: int, y: int) -> bytes:
    """取 256×256 terrarium 编码高程 PNG（elevation = R*256 + G + B/256 - 32768）。"""
    if not (0 <= z <= 15 and x >= 0 and y >= 0 and x < (1 << z) and y < (1 << z)):
        raise ValueError("DEM 瓦片坐标越界")
    cache = DEM_DIR / str(z) / str(x) / f"{y}.png"
    if cache.is_file():
        try:
            raw = cache.read_bytes()
            if len(raw) > 64:
                return raw
        except Exception:
            pass
    url = DEM_TILE_URL.format(z=z, x=x, y=y)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read()
    except urllib.error.HTTPError as ex:
        if ex.code == 404:
            raise FileNotFoundError("该位置无 DEM 瓦片") from None
        raise
    if not raw:
        raise RuntimeError("DEM 瓦片为空")
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, cache)
    except Exception:
        pass
    return raw


def track_geojson(track_id: str) -> dict:
    """读取 data/gpx/<id>.gpx，输出 WGS-84 坐标点数组 [[lat, lon, ele], ...]。"""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", track_id):
        raise ValueError("轨迹标识无效")
    f = GPX_DIR / f"{track_id}.gpx"
    if not f.exists():
        raise FileNotFoundError("轨迹不存在")
    tree = ET.parse(f)
    root = tree.getroot()
    pts = []
    for tp in root.iter(_NS + "trkpt"):
        lat, lon = tp.get("lat"), tp.get("lon")
        if lat is None or lon is None:
            continue
        try:
            la, lo = float(lat), float(lon)
        except ValueError:
            continue
        ele = tp.find(_NS + "ele")
        e = None
        if ele is not None and ele.text:
            try:
                e = round(float(ele.text), 1)
            except ValueError:
                pass
        pts.append([round(la, 6), round(lo, 6), e])
    if len(pts) > MAX_POINTS_TRACK:
        step = (len(pts) - 1) / (MAX_POINTS_TRACK - 1)
        idx = sorted({int(round(i * step)) for i in range(MAX_POINTS_TRACK)} | {0, len(pts) - 1})
        pts = [pts[i] for i in idx]
    if not pts:
        raise ValueError("GPX 中无有效轨迹点")
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    return {
        "id": track_id,
        "points": pts,
        "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]],
    }


# ---------- 自定义轨迹：比赛不允许佩戴手表时，按时间/地点生成匀速直线跑 GPX ----------
CUSTOM_TRACKS_FILE = DATA / "custom_tracks.json"
_CUSTOM_LOCK = threading.Lock()
_DIR_LABELS = [(0, "北"), (45, "东北"), (90, "东"), (135, "东南"),
               (180, "南"), (225, "西南"), (270, "西"), (315, "西北")]


def _load_custom_tracks() -> list[dict]:
    if not CUSTOM_TRACKS_FILE.exists():
        return []
    try:
        arr = json.loads(CUSTOM_TRACKS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    return [r for r in arr if isinstance(r, dict) and isinstance(r.get("id"), str)]


def _write_custom_tracks(arr: list[dict]) -> None:
    CUSTOM_TRACKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CUSTOM_TRACKS_FILE.with_name(CUSTOM_TRACKS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(arr, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CUSTOM_TRACKS_FILE)


def custom_track_list() -> list[dict]:
    with _CUSTOM_LOCK:
        return list(_load_custom_tracks())


def custom_track_map() -> dict:
    return {str(r["id"]): r for r in custom_track_list()}


def _fmt_pace(sec: int) -> str:
    sec = int(sec)
    return f"{sec // 60}'{sec % 60:02d}\"/km"


def _bearing_label(bearing: float) -> str:
    b = bearing % 360.0
    best = min(_DIR_LABELS, key=lambda x: min(abs(b - x[0]), 360 - abs(b - x[0])))
    if min(abs(b - best[0]), 360 - abs(b - best[0])) <= 1:
        return best[1]
    return f"{round(b)}°"


def _offset_latlon(lat: float, lon: float, east_m: float, north_m: float) -> tuple[float, float]:
    """局部平面近似：东/北方向位移（米）→ 新经纬度（WGS-84，短距离足够精确）。"""
    dlat = north_m / 111320.0
    dlon = east_m / (111320.0 * max(0.05, math.cos(math.radians(lat))))
    return lat + dlat, lon + dlon


def custom_track_create(payload: dict) -> dict:
    """生成一条自定义匀速直线轨迹（默认 5 分钟、6'00\"/km、向东），写入 data/gpx 并登记元数据。"""
    if not isinstance(payload, dict):
        raise ValueError("参数格式无效")
    today = datetime.now(BJ).strftime("%Y-%m-%d")
    date_s = str(payload.get("date") or today).strip()
    time_s = str(payload.get("time") or "07:00").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_s) or not re.fullmatch(r"\d{2}:\d{2}", time_s):
        raise ValueError("日期或时间格式无效")
    try:
        start_local = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M").replace(tzinfo=BJ)
    except ValueError:
        raise ValueError("日期或时间无效") from None

    name = str(payload.get("name") or "").strip()[:40] or "自定义轨迹"
    place = str(payload.get("place") or "").strip()[:60]

    if payload.get("lat") in (None, "") or payload.get("lon") in (None, ""):
        raise ValueError("请填写起点纬度与经度（可在地图上选点）")
    try:
        lat0 = float(payload.get("lat"))
        lon0 = float(payload.get("lon"))
    except (TypeError, ValueError):
        raise ValueError("起点经纬度无效") from None
    if not (-90 <= lat0 <= 90 and -180 <= lon0 <= 180):
        raise ValueError("起点经纬度超出范围")

    try:
        duration_min = float(payload.get("duration_min", 5))
    except (TypeError, ValueError):
        raise ValueError("时长无效") from None
    if not (0.5 <= duration_min <= 600):
        raise ValueError("时长需在 0.5–600 分钟之间")

    try:
        pace_sec = int(round(float(payload.get("pace_sec", 360))))
    except (TypeError, ValueError):
        raise ValueError("配速无效") from None
    if not (120 <= pace_sec <= 1800):
        raise ValueError("配速需在 2'00\"–30'00\"/km 之间")

    try:
        bearing = float(payload.get("bearing_deg", 90)) % 360.0
    except (TypeError, ValueError):
        raise ValueError("方向无效") from None

    duration_sec = duration_min * 60.0
    dist_m = duration_sec / pace_sec * 1000.0
    if dist_m < 1:
        raise ValueError("轨迹距离过短")
    # 匀速直线：东向 = sin(bearing)、北向 = cos(bearing)（bearing 0=北、90=东）
    br = math.radians(bearing)
    east_total, north_total = dist_m * math.sin(br), dist_m * math.cos(br)
    n_seg = max(4, int(round(duration_sec / 5.0)))
    start_utc = start_local.astimezone(timezone.utc)
    pts = []
    for i in range(n_seg + 1):
        frac = i / n_seg
        la, lo = _offset_latlon(lat0, lon0, east_total * frac, north_total * frac)
        ts = (start_utc + timedelta(seconds=duration_sec * frac)).strftime("%Y-%m-%dT%H:%M:%SZ")
        pts.append((round(la, 7), round(lo, 7), ts))

    tid = "custom_" + datetime.now(BJ).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
    from xml.sax.saxutils import escape as _xe
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="Buheng custom track" xmlns="http://www.topografix.com/GPX/1/1">',
        f'  <metadata><name>{_xe(name)}</name><time>{pts[0][2]}</time></metadata>',
        '  <trk>',
        f'    <name>{_xe(name)}</name>',
        '    <type>running</type>',
        '    <trkseg>',
    ]
    for la, lo, ts in pts:
        lines.append(f'      <trkpt lat="{la:.7f}" lon="{lo:.7f}"><time>{ts}</time></trkpt>')
    lines += ['    </trkseg>', '  </trk>', '</gpx>', '']
    GPX_DIR.mkdir(parents=True, exist_ok=True)
    gpx_path = GPX_DIR / f"{tid}.gpx"
    tmp = gpx_path.with_name(gpx_path.name + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(tmp, gpx_path)

    now = datetime.now(BJ).isoformat(timespec="seconds")
    rec = {
        "id": tid,
        "date": date_s,
        "time": time_s,
        "start_local": start_local.isoformat(timespec="seconds"),
        "name": name,
        "place": place,
        "lat": round(lat0, 6),
        "lon": round(lon0, 6),
        "end_lat": round(pts[-1][0], 6),
        "end_lon": round(pts[-1][1], 6),
        "duration_min": round(duration_min, 1),
        "pace_sec": pace_sec,
        "pace": _fmt_pace(pace_sec),
        "bearing_deg": round(bearing, 1),
        "direction": _bearing_label(bearing),
        "distance_km": round(dist_m / 1000.0, 2),
        "points": len(pts),
        "created_at": now,
    }
    with _CUSTOM_LOCK:
        arr = _load_custom_tracks()
        arr.append(rec)
        _write_custom_tracks(arr)
    return rec


def custom_track_delete(track_id: str) -> None:
    """只允许删除自定义轨迹（custom_ 前缀）：删 GPX 与元数据，并从分组中剔除。"""
    tid = str(track_id or "").strip()
    if not tid.startswith("custom_") or not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", tid):
        raise ValueError("只能删除自定义轨迹")
    with _CUSTOM_LOCK:
        arr = _load_custom_tracks()
        keep = [r for r in arr if str(r.get("id")) != tid]
        if len(keep) == len(arr):
            raise FileNotFoundError("自定义轨迹不存在")
        _write_custom_tracks(keep)
    try:
        (GPX_DIR / f"{tid}.gpx").unlink()
    except FileNotFoundError:
        pass
    with _GROUPS_LOCK:
        groups = _load_groups()
        now = datetime.now(BJ).isoformat(timespec="seconds")
        out, changed = [], False
        for g in groups:
            if tid in g["tracks"]:
                g["tracks"] = [t for t in g["tracks"] if t != tid]
                g["updated_at"] = now
                changed = True
            if g["tracks"]:
                out.append(g)
        if changed:
            _write_groups(out)


# ---------- OSM 路网区域离线包 ----------
def _safe_id(name: str | None) -> str:
    stamp = datetime.now(BJ).strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_\-]+", "_", str(name or "").strip())[:24]
    return f"{stamp}_{slug}" if slug else stamp


def _validate_bbox(bbox) -> tuple[float, float, float, float]:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("bbox 需为 [南, 西, 北, 东]")
    s, w, n, e = [float(x) for x in bbox]
    if not (-90 <= s < n <= 90 and -180 <= w < e <= 180):
        raise ValueError("bbox 经纬度范围无效")
    if (n - s) > MAX_BBOX_SPAN or (e - w) > MAX_BBOX_SPAN or (n - s) * (e - w) > MAX_BBOX_AREA:
        raise ValueError(f"区域过大，请缩小框选范围（单边 ≤{MAX_BBOX_SPAN}°、面积 ≤{MAX_BBOX_AREA}°²）")
    return round(s, 5), round(w, 5), round(n, 5), round(e, 5)


def _overpass_query(bbox) -> dict:
    s, w, n, e = bbox
    # 简单标签查询 + 本地过滤，避免复杂正则导致公共 Overpass 超时或返回 HTML 错误页
    q = f"[out:json][timeout:60];way[\"highway\"]({s},{w},{n},{e});out geom;"
    data = urllib.parse.urlencode({"data": q}).encode("utf-8")
    errs = []
    for url in OVERPASS_ENDPOINTS:
        for mode in ("POST", "GET"):
            try:
                target = url if mode == "POST" else f"{url}?{urllib.parse.urlencode({'data': q})}"
                req = urllib.request.Request(
                    target, data=(data if mode == "POST" else None),
                    headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"},
                )
                with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                    raw = r.read()
                obj = json.loads(raw.decode("utf-8"))
                if isinstance(obj, dict) and isinstance(obj.get("elements"), list):
                    return obj
                raise ValueError("响应非 JSON")
            except Exception as ex:
                errs.append(f"{urllib.parse.urlparse(url).netloc}/{mode}:{type(ex).__name__}")
                continue
    raise RuntimeError("公共路网服务暂不可用（" + "；".join(errs[:6]) + "）。可改用「导入本地路网 GeoJSON」")


def area_list() -> list[dict]:
    if not OFFLINE_DIR.exists():
        return []
    out = []
    for d in sorted(OFFLINE_DIR.iterdir(), reverse=True):
        mf = d / "meta.json"
        if d.is_dir() and mf.exists():
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
                m["id"] = d.name
                out.append(m)
            except Exception:
                pass
    return out


def area_get(area_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}", area_id):
        raise ValueError("离线区域标识无效")
    d = OFFLINE_DIR / area_id
    mf, rf = d / "meta.json", d / "roads.geojson"
    if not mf.exists() or not rf.exists():
        raise FileNotFoundError("离线区域不存在")
    return {
        "meta": json.loads(mf.read_text(encoding="utf-8")),
        "roads": json.loads(rf.read_text(encoding="utf-8")),
    }


def area_create(bbox, name: str = "") -> dict:
    """按 bbox 联网拉取 OSM 路网并保存为本地离线区域包（不含天地图瓦片）。"""
    s, w, n, e = _validate_bbox(bbox)
    res = _overpass_query((s, w, n, e))
    features = []
    truncated = False
    for el in res.get("elements", []):
        geom = el.get("geometry") or []
        if el.get("type") != "way" or len(geom) < 2 or len(features) >= MAX_WAYS:
            if len(features) >= MAX_WAYS:
                truncated = True
            continue
        tags = el.get("tags") or {}
        hw = tags.get("highway")
        if not hw or not re.match(HIGHWAY_RE, hw):
            continue
        coords = []
        for pt in geom:
            try:
                la, lo = round(float(pt["lat"]), 6), round(float(pt["lon"]), 6)
            except (KeyError, TypeError, ValueError):
                continue
            if not coords or coords[-1] != [lo, la]:
                coords.append([lo, la])
        if len(coords) < 2:
            continue
        features.append({
            "type": "Feature",
            "properties": {"highway": hw, "name": tags.get("name", "")},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    if not features:
        raise RuntimeError("该区域内未获取到可显示的路网（OSM 覆盖不足或查询超时）")
    return _save_area(features, name, [s, w, n, e], "Overpass API (OpenStreetMap)", truncated)


def area_import(fc: dict, name: str = "", bbox=None) -> dict:
    """导入本地 GeoJSON 路网（如由 Geofabrik PBF 经 osmium/QGIS 裁剪导出）。"""
    if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection" or not isinstance(fc.get("features"), list):
        raise ValueError("需为 GeoJSON FeatureCollection")
    features = []
    lats, lons = [], []
    for f in fc["features"]:
        if not isinstance(f, dict) or len(features) >= MAX_WAYS:
            continue
        g = f.get("geometry") or {}
        if g.get("type") != "LineString" or not isinstance(g.get("coordinates"), list):
            continue
        props = f.get("properties") or {}
        hw = str(props.get("highway") or "")
        if not hw or not re.match(HIGHWAY_RE, hw):
            continue
        coords = []
        for c in g["coordinates"]:
            try:
                lo, la = round(float(c[0]), 6), round(float(c[1]), 6)
            except (TypeError, ValueError, IndexError):
                continue
            if not (-90 <= la <= 90 and -180 <= lo <= 180):
                continue
            if not coords or coords[-1] != [lo, la]:
                coords.append([lo, la])
            lats.append(la)
            lons.append(lo)
        if len(coords) < 2:
            continue
        features.append({
            "type": "Feature",
            "properties": {"highway": hw, "name": str(props.get("name") or "")[:80]},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    if not features:
        raise ValueError("GeoJSON 中没有可用的 highway LineString 要素")
    bb = _validate_bbox(bbox) if bbox else [
        max(-90, min(lats)), max(-180, min(lons)), min(90, max(lats)), min(180, max(lons))
    ]
    return _save_area(features, name, bb, "本地导入 GeoJSON（源自 OSM / Geofabrik）", False)


def _save_area(features, name, bbox, source, truncated=False) -> dict:
    aid = _safe_id(name)
    d = OFFLINE_DIR / aid
    d.mkdir(parents=True, exist_ok=True)
    fc = {"type": "FeatureCollection", "features": features}
    rf, mf = d / "roads.geojson", d / "meta.json"
    rf.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {
        "id": aid,
        "name": str(name or "离线区域").strip()[:40],
        "bbox": list(bbox),
        "created_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "source": source,
        "attribution": ATTRIBUTION_OSM,
        "crs": "EPSG:4326 (WGS-84)",
        "ways": len(features),
        "size_bytes": rf.stat().st_size,
        "truncated": bool(truncated),
        "contains_tianditu_tiles": False,
        "note": "仅含 OSM 路网；天地图瓦片不落地，在线底图须合法使用并标注审图号",
    }
    mf.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"meta": meta, "roads": fc}


def area_rename(area_id: str, name: str) -> dict:
    """修改离线区域的显示名称（仅改 meta.json 的 name，目录 id 与路网文件不变）。"""
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}", area_id or ""):
        raise ValueError("离线区域标识无效")
    mf = OFFLINE_DIR / area_id / "meta.json"
    if not mf.exists():
        raise FileNotFoundError("离线区域不存在")
    nm = str(name or "").strip()[:40]
    if not nm:
        raise ValueError("名称不能为空")
    meta = json.loads(mf.read_text(encoding="utf-8"))
    meta["name"] = nm
    meta["renamed_at"] = datetime.now(BJ).isoformat(timespec="seconds")
    mf.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    meta["id"] = area_id
    return {"meta": meta}


def area_delete(area_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}", area_id):
        raise ValueError("离线区域标识无效")
    d = OFFLINE_DIR / area_id
    if not d.is_dir():
        raise FileNotFoundError("离线区域不存在")
    for f in d.iterdir():
        if f.is_file():
            f.unlink()
    d.rmdir()


# ---------- 轨迹分组：把若干条轨迹保存为一个可复用、可后续增删改的命名分组 ----------
GROUPS_FILE = DATA / "track_groups.json"
MAX_GROUP_TRACKS = 300
_GROUPS_LOCK = threading.Lock()
_TRACK_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def _load_groups() -> list[dict]:
    if not GROUPS_FILE.exists():
        return []
    try:
        d = json.loads(GROUPS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    gs = d.get("groups") if isinstance(d, dict) else None
    out = []
    for g in (gs or []):
        if not isinstance(g, dict):
            continue
        gid, name, tracks = g.get("id"), g.get("name"), g.get("tracks")
        if not isinstance(gid, str) or not isinstance(name, str) or not isinstance(tracks, list):
            continue
        out.append({
            "id": gid,
            "name": name,
            "tracks": [str(t) for t in tracks if isinstance(t, (str, int))],
            "created_at": str(g.get("created_at") or ""),
            "updated_at": str(g.get("updated_at") or ""),
        })
    return out


def _write_groups(groups: list[dict]) -> None:
    GROUPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = GROUPS_FILE.with_name(GROUPS_FILE.name + ".tmp")
    tmp.write_text(json.dumps({"groups": groups}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, GROUPS_FILE)


def group_list() -> list[dict]:
    with _GROUPS_LOCK:
        return _load_groups()


def group_save(group_id: str | None, name: str, tracks) -> dict:
    """新建（无 id）或更新（有 id）轨迹分组：名称必填、成员至少 1 条且须为当前存在的轨迹。"""
    if not isinstance(tracks, list):
        raise ValueError("分组轨迹列表无效")
    cleaned, seen = [], set()
    for t in tracks:
        s = str(t).strip()
        if not _TRACK_ID_RE.fullmatch(s) or s in seen:
            continue
        seen.add(s)
        cleaned.append(s)
    if not cleaned:
        raise ValueError("分组至少需要一条轨迹")
    if len(cleaned) > MAX_GROUP_TRACKS:
        raise ValueError(f"分组最多保存 {MAX_GROUP_TRACKS} 条轨迹")
    existing = {p.stem for p in GPX_DIR.glob("*.gpx")} if GPX_DIR.exists() else set()
    missing = [t for t in cleaned if t not in existing]
    if missing:
        cleaned = [t for t in cleaned if t in existing]
        if not cleaned:
            raise ValueError("所选轨迹已不在本地库中")
    nm = str(name or "").strip()[:40]
    if not nm:
        raise ValueError("分组名称不能为空")
    now = datetime.now(BJ).isoformat(timespec="seconds")
    with _GROUPS_LOCK:
        groups = _load_groups()
        gid = str(group_id or "").strip()
        if gid:
            if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", gid):
                raise ValueError("分组标识无效")
            cur = next((g for g in groups if g["id"] == gid), None)
            if cur is None:
                raise FileNotFoundError("分组不存在")
            if any(g["name"] == nm and g["id"] != gid for g in groups):
                raise ValueError("已存在同名分组，请换一个名称")
            cur["name"] = nm
            cur["tracks"] = cleaned
            cur["updated_at"] = now
            _write_groups(groups)
            return {"group": cur}
        if any(g["name"] == nm for g in groups):
            raise ValueError("已存在同名分组，请换一个名称")
        g = {
            "id": "g" + uuid.uuid4().hex[:10],
            "name": nm,
            "tracks": cleaned,
            "created_at": now,
            "updated_at": now,
        }
        groups.append(g)
        _write_groups(groups)
        return {"group": g}


def group_delete(group_id: str) -> None:
    gid = str(group_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", gid):
        raise ValueError("分组标识无效")
    with _GROUPS_LOCK:
        groups = _load_groups()
        left = [g for g in groups if g["id"] != gid]
        if len(left) == len(groups):
            raise FileNotFoundError("分组不存在")
        _write_groups(left)
