---
title: "Amap Maps — 高德地图 Web 服务：地理编码、POI 搜索、路径规划、天气。"
sidebar_label: "Amap Maps"
description: "高德地图 Web 服务：地理编码、POI 搜索、路径规划、天气。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Amap Maps

高德地图 Web 服务：地理编码、POI 搜索、路径规划、天气。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-services/amap-maps` |
| Path | `optional-skills/china-services/amap-maps` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `高德`, `amap`, `地图`, `地理编码`, `POI`, `路径规划`, `天气` |
| Related skills | [`competitor-news-monitor`](../../bundled/research/research-competitor-news-monitor.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 高德地图（AMap Web 服务 API）

用高德开放平台「Web 服务」Key 调 `restapi.amap.com`：地址转坐标、坐标转地址、
POI 搜索、路径规划、距离测量、天气查询。

## When to Use

- 需要把地址批量转经纬度、或把经纬度转成结构化地址时。
- 需要按关键词/类型找周边 POI（门店、供应商、写字楼）时。
- 需要估算两点驾车/步行/骑行距离与时间，或查城市天气时。

## Prerequisites

- 高德开放平台（https://lbs.amap.com）→ 控制台 → 应用管理 → 新建应用 → 添加 Key，
  **服务平台选「Web服务」**（不是 Web端/Android/iOS）。
- 环境变量 `AMAP_KEY`；个人开发者 Key 有每日配额与 QPS 限制，企业认证可提升。

## Quick Reference

| 场景 | 请求（均带 `key=`） |
|---|---|
| 地理编码（地址→坐标） | `GET https://restapi.amap.com/v3/geocode/geo?address=&city=` |
| 逆地理编码 | `GET /v3/geocode/regeo?location=lng,lat&extensions=all` |
| POI 关键词搜索 | `GET /v3/place/text?keywords=&types=&city=&offset=25&page=1` |
| 周边搜索 | `GET /v3/place/around?location=lng,lat&radius=1000&keywords=&types=` |
| 驾车路线 | `GET /v3/direction/driving?origin=lng,lat&destination=lng,lat` |
| 步行 / 骑行 | `GET /v3/direction/walking`、`/v3/direction/bicycling`（参数同上） |
| 公交路线 | `GET /v3/direction/transit/integrated?city=&cityd=&origin=&destination=` |
| 距离测量 | `GET /v3/distance?origins=lng,lat&destination=lng,lat&type=1` |
| 天气 | `GET /v3/weather/weatherInfo?city=&extensions=base|all` |
| 行政区划 | `GET /v3/config/district?keywords=&subdistrict=1` |

- 成功判定：`status == "1"`；失败看 `info` 与 `infocode`。
- 坐标顺序是 `经度,纬度`（`lng,lat`）；坐标系是 **GCJ-02**。

## Procedure

1. 确认 `AMAP_KEY` 已配置。
2. `python3 scripts/amap_api.py geocode --address "合肥市高新区" --city 合肥`
3. `python3 scripts/amap_api.py poi --keywords "半导体" --city 合肥 --types 公司企业`
4. `python3 scripts/amap_api.py route --mode driving --origin 117.2,31.8 --destination 121.4,31.2`
5. `python3 scripts/amap_api.py weather --city 合肥 --extensions all`
6. 汇总结果时保留 `adcode`、`citycode`、`location` 等原始字段便于复核。

## Pitfalls

- 高德返回 GCJ-02 坐标；GPS（WGS-84）或国外地图数据要转换后再用，直接混用会有几百米偏移。
- 公交规划跨城必须同时给 `city`（起点城市 adcode）与 `cityd`（终点城市 adcode）。
- `types` 用高德的分类编码（「公司企业」对应 170000 等中文名/编码二选一，按文档）。
- 配额有限：批量地址先去重再请求，失败按 `infocode` 区分限流与参数错误，不要死循环重试。
- Key 写入 `.env`，不要出现在脚本源码或对话里。

## Verification

- `geocode` 返回 `status: 1` 且 `geocodes[0].location` 是 `lng,lat`。
- `route` 返回 `route.paths[0].distance`（米）与 `duration`（秒）。
