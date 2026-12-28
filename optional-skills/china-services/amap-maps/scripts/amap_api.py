#!/usr/bin/env python3
"""高德地图 Web 服务最小客户端（标准库实现）。

用法示例：
    AMAP_KEY=xxx python3 amap_api.py geocode --address "合肥市高新区" --city 合肥
    python3 amap_api.py regeo --location 117.2,31.8
    python3 amap_api.py poi --keywords "半导体" --city 合肥
    python3 amap_api.py route --mode driving --origin 117.2,31.8 --destination 121.4,31.2
    python3 amap_api.py weather --city 合肥 --extensions all

环境变量：AMAP_KEY（高德开放平台「Web服务」类型 Key）。
坐标均为 GCJ-02，顺序 "经度,纬度"。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request

BASE = "https://restapi.amap.com/v3"


def _get(path: str, params: dict):
    key = os.environ.get("AMAP_KEY", "").strip()
    if not key:
        sys.exit("缺少环境变量 AMAP_KEY")
    query = {k: v for k, v in params.items() if v not in (None, "")}
    query["key"] = key
    url = f"{BASE}{path}?{urllib.parse.urlencode(query)}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="高德 Web 服务最小客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("geocode", help="地址 → 坐标")
    s.add_argument("--address", required=True)
    s.add_argument("--city", default="")

    s = sub.add_parser("regeo", help="坐标 → 地址")
    s.add_argument("--location", required=True, help="lng,lat")
    s.add_argument("--extensions", default="all")

    s = sub.add_parser("poi", help="POI 关键词搜索")
    s.add_argument("--keywords", required=True)
    s.add_argument("--city", default="")
    s.add_argument("--types", default="")
    s.add_argument("--offset", default="25")
    s.add_argument("--page", default="1")

    s = sub.add_parser("route", help="路径规划")
    s.add_argument("--mode", default="driving", choices=["driving", "walking", "bicycling", "transit"])
    s.add_argument("--origin", required=True, help="lng,lat")
    s.add_argument("--destination", required=True, help="lng,lat")
    s.add_argument("--city", default="", help="公交规划起点城市 adcode")
    s.add_argument("--cityd", default="", help="公交规划终点城市 adcode")

    s = sub.add_parser("weather", help="天气查询")
    s.add_argument("--city", required=True, help="城市名或 adcode")
    s.add_argument("--extensions", default="base", choices=["base", "all"])

    a = p.parse_args(argv)
    if a.cmd == "geocode":
        out = _get("/geocode/geo", {"address": a.address, "city": a.city})
    elif a.cmd == "regeo":
        out = _get("/geocode/regeo", {"location": a.location, "extensions": a.extensions})
    elif a.cmd == "poi":
        out = _get("/place/text", {"keywords": a.keywords, "city": a.city, "types": a.types,
                                   "offset": a.offset, "page": a.page})
    elif a.cmd == "route":
        path = {"driving": "/direction/driving", "walking": "/direction/walking",
                "bicycling": "/direction/bicycling", "transit": "/direction/transit/integrated"}[a.mode]
        out = _get(path, {"origin": a.origin, "destination": a.destination,
                          "city": a.city, "cityd": a.cityd})
    else:
        out = _get("/weather/weatherInfo", {"city": a.city, "extensions": a.extensions})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("status") == "1" else 1


if __name__ == "__main__":
    sys.exit(main())
