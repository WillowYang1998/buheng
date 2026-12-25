# -*- coding: utf-8 -*-
"""按 data/shoe_research.json 的公开拆解/实测资料，重新生成全部跑鞋档案（或指定 id）。

用法：python scripts/regenerate_shoes.py [鞋款id ...]
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import body_engine as be  # noqa: E402


def main() -> int:
    ids = set(sys.argv[1:])
    d = be.load_shoes()
    targets = [s for s in d["shoes"] if not ids or s.get("id") in ids]
    if not targets:
        print("没有匹配的鞋款")
        return 1
    failed = 0
    for s in targets:
        name = s.get("name")
        print(f"[开始] {name} ...", flush=True)
        try:
            spec = be.generate_shoe_spec(s)
            be.update_shoe(s["id"], status="ready", spec=spec, error=None)
            print(f"[完成] {name} | 甜点：{spec.get('sweet_spot_pace', '')[:120]}", flush=True)
        except Exception as e:  # noqa: BLE001
            failed += 1
            be.update_shoe(s["id"], status="failed", error=str(e)[:200])
            print(f"[失败] {name}: {e}", flush=True)
    print(f"共 {len(targets)} 双，失败 {failed} 双")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
