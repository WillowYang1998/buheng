"""全站唯一配色构建器：由 web/themes.json 生成 web/theme.css 与 web/theme.js。

所有前端页面、Canvas、Leaflet 与服务端导出 SVG 均从此处取色；
修改配色只需编辑 web/themes.json 后运行本脚本。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "web" / "themes.json"
CSS_OUT = ROOT / "web" / "theme.css"
JS_OUT = ROOT / "web" / "theme.js"
STORAGE_KEY = "buheng_theme"


def _rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _alpha(h, a):
    r, g, b = _rgb(h)
    return f"rgba({r},{g},{b},{a})"


def _lum(h):
    """WCAG 相对亮度。"""
    def _lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (_lin(x / 255) for x in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    la, lb = _lum(a), _lum(b)
    if la < lb:
        la, lb = lb, la
    return (la + 0.05) / (lb + 0.05)


def _fg_on(bg, ink):
    """为彩色徽章底自动选白字或主题墨色（取对比度更高者）。"""
    return "#FFFFFF" if _contrast(bg, "#FFFFFF") >= _contrast(bg, ink) else ink


def _mix(h, other, other_w):
    r1, g1, b1 = _rgb(h)
    r2, g2, b2 = _rgb(other)
    w = 1 - other_w
    return "#{:02X}{:02X}{:02X}".format(
        round(r1 * w + r2 * other_w),
        round(g1 * w + g2 * other_w),
        round(b1 * w + b2 * other_w),
    )


def vars_for(t):
    """将一套主题展开为全部语义 CSS 变量（不产生未使用颜色）。"""
    b, s = t["base"], t["series"]
    v = {
        # 基础画布与文字
        "--bg": _mix(b["pale2"], "#FFFFFF", 0.55),
        "--card": "#FFFFFF",
        "--surface": _mix(b["pale2"], "#FFFFFF", 0.28),
        "--surface-2": _alpha(b["neutral"], 0.04),
        "--surface-map": _alpha(b["neutral"], 0.08),
        "--ink": b["ink"],
        "--sub": b["sub"],
        "--glow": "#FFFFFF",
        "--line": _alpha(b["neutral"], 0.22),
        "--line-soft": _alpha(b["neutral"], 0.12),
        "--line-strong": _alpha(b["neutral"], 0.42),
        # 品牌与语义
        "--brand": b["brand"],
        "--brand-dark": b["brandDark"],
        "--brand-soft": _alpha(b["brand"], 0.10),
        "--brand-tint": b["pale"],
        "--accent": b["accent"],
        "--warn": b["warn"],
        "--danger": b["danger"],
        "--success": b["success"],
        "--info": b["info"],
        "--road": b["road"],
        "--trail": b["trail"],
        "--highlight": b["highlight"],
        "--neutral": b["neutral"],
        "--pale": b["pale"],
        "--pale2": b["pale2"],
        "--deep": b["deep"],
        # 卡片/状态浅底：透明度派生的层次
        "--tint-brand": _alpha(b["brand"], 0.08),
        "--tint-brand-mid": _alpha(b["brand"], 0.16),
        "--tint-success": _alpha(b["success"], 0.10),
        "--tint-warn": _alpha(b["warn"], 0.12),
        "--tint-danger": _alpha(b["danger"], 0.10),
        "--tint-info": _alpha(b["info"], 0.14),
        "--tint-accent": _alpha(b["accent"], 0.10),
        "--tint-neutral": _alpha(b["neutral"], 0.07),
        "--tint-neutral-mid": _alpha(b["neutral"], 0.12),
        "--border-success": _alpha(b["success"], 0.30),
        "--border-warn": _alpha(b["warn"], 0.45),
        "--border-danger": _alpha(b["danger"], 0.32),
        "--border-info": _alpha(b["info"], 0.38),
        "--border-pale": _alpha(b["brand"], 0.28),
        # 徽章、浮层、阴影
        "--badge-rest": b["neutral"],
        "--badge-race": b["danger"],
        "--badge-focus": b["accent"],
        "--badge-strength": b["accent"],
        "--badge-team": b["brandDark"],
        "--today-ring": b["info"],
        "--mask": _alpha(b["ink"], 0.45),
        "--shadow": _alpha(b["ink"], 0.10),
        "--shadow-strong": _alpha(b["ink"], 0.25),
        "--tip-bg": b["ink"],
        "--code-bg": "rgba(0,0,0,.8)",
        "--code-ink": "rgba(255,255,255,.92)",
        "--code-surface": "rgba(255,255,255,.08)",
        "--code-line": "rgba(255,255,255,.18)",
        "--code-head": b["pale"],
        "--white-a92": "rgba(255,255,255,.92)",
        "--white-a94": "rgba(255,255,255,.94)",
        "--white-a95": "rgba(255,255,255,.95)",
        "--white-a96": "rgba(255,255,255,.96)",
        "--black-a04": "rgba(0,0,0,.04)",
        "--black-a20": "rgba(0,0,0,.2)",
        "--black-a25": "rgba(0,0,0,.25)",
        # 等高线与轨迹图
        "--contour-major": _alpha(b["deep"], 0.78),
        "--contour-minor": _alpha(b["deep"], 0.42),
        "--svg-start": s["svgStart"],
        "--svg-end": s["svgEnd"],
        "--svg-bg": s["svgBg"],
        "--svg-text": s["svgText"],
        "--svg-line": b["neutral"],
        "--rhr": s["rhr"],
        "--rhr-fill": _alpha(s["rhr"], 0.10),
        "--battery": s["battery"],
        "--battery-fill": _alpha(s["battery"], 0.12),
    }
    for i, c in enumerate(s["elev"], 1):
        v[f"--elev-{i}"] = c
    for i, c in enumerate(s["zone"], 1):
        v[f"--zone-{i}"] = c
    for k, c in s["sleep"].items():
        v[f"--sleep-{k}"] = c
    for k, c in s["cycle"].items():
        v[f"--cyc-{k}"] = c
    for k, c in s["pace"].items():
        v[f"--pace-{k}"] = c
    for k, c in s.get("plan", {}).items():
        v[f"--plan-{k}"] = c
        v[f"--plan-{k}-fg"] = _fg_on(c, b["ink"])
    return v


def load():
    return json.loads(SRC.read_text(encoding="utf-8"))


def build():
    data = load()
    themes = data["themes"]
    default = data["default"]
    lines = ["/* 由 scripts/theme_build.py 从 themes.json 自动生成，请勿手改 */"]
    for t in themes:
        sel = ":root" if t["id"] == default else f'[data-theme="{t["id"]}"]'
        if t["id"] == default:
            sel = f':root, [data-theme="{t["id"]}"]'
        lines.append(f"{sel}{{")
        for k, val in vars_for(t).items():
            lines.append(f"  {k}:{val};")
        lines.append("}")
    CSS_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "default": default,
        "storageKey": STORAGE_KEY,
        "list": [
            {
                "id": t["id"], "name": t["name"], "pair": t["pair"],
                "swatches": t["swatches"], "dots": t.get("dots") or t["swatches"][:3], "vars": vars_for(t),
                "series": t["series"],
            }
            for t in themes
        ],
    }
    js = (
        "/* 由 scripts/theme_build.py 从 themes.json 自动生成，请勿手改 */\n"
        "window.BUHENG_THEMES = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
        + """(function(){
  var D = window.BUHENG_THEMES;
  var byId = {}; D.list.forEach(function(t){ byId[t.id] = t; });
  D.byId = byId;
  function current(){
    try { var k = localStorage.getItem(D.storageKey); if (byId[k]) return k; } catch(e){}
    return D.default;
  }
  function syncServer(id){
    try {
      if (location.protocol !== 'file:') {
        fetch('/api/theme', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:id})}).catch(function(){});
      }
    } catch(e){}
  }
  function apply(id, silent){
    if (!byId[id]) return;
    document.documentElement.setAttribute('data-theme', id);
    try { localStorage.setItem(D.storageKey, id); } catch(e){}
    document.querySelectorAll('#themePicker .tp-btn').forEach(function(b){
      b.classList.toggle('on', b.dataset.theme === id);
      b.setAttribute('aria-pressed', b.dataset.theme === id ? 'true' : 'false');
    });
    syncServer(id);
    if (!silent) window.dispatchEvent(new CustomEvent('buheng:themechange', {detail:{id:id, theme:byId[id]}}));
  }
  function init(){
    var host = document.getElementById('themePicker');
    if (!host || host.dataset.ready) return;
    host.dataset.ready = '1';
    host.innerHTML = D.list.map(function(t){
      return '<button type="button" class="tp-btn" data-theme="'+t.id+'" title="'+t.name+' · '+t.pair+'" aria-label="切换主题：'+t.name+'">'
        + '<span class="tp-dots">' + t.dots.map(function(c){ return '<i style="background:'+c+'"></i>'; }).join('') + '</span>'
        + '<span class="tp-name">'+t.name+'</span></button>';
    }).join('');
    host.querySelectorAll('.tp-btn').forEach(function(b){
      b.onclick = function(){ apply(b.dataset.theme); };
    });
    apply(current(), true);
  }
  D.apply = apply; D.current = current; D.init = init;
  D.css = function(name){ return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
"""
    )
    JS_OUT.write_text(js, encoding="utf-8")
    return data


if __name__ == "__main__":
    d = build()
    print("built theme.css / theme.js for", len(d["themes"]), "themes:", ", ".join(t["name"] for t in d["themes"]))
