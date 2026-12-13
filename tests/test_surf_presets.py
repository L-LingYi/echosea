"""Tests for curated WorldSense presets and first-party JSON hot-list parsers (Weibo, Bilibili, Douyin)."""

from __future__ import annotations

import json

from echosea.app.config_store import SURF_FEED_PRESETS
from echosea.infra.web_client import parse_feed_payload, parse_json_feed


def test_parse_weibo_hot_search_skips_ads() -> None:
    payload = json.dumps(
        {
            "ok": 1,
            "data": {
                "realtime": [
                    {"word": "广告推广位", "is_ad": 1, "num": 999999},
                    {"word": "独立游戏大爆", "category": "游戏", "num": 884210},
                    {"word": "AI新模型开源", "label_name": "热", "num": 650000},
                ]
            },
        },
        ensure_ascii=False,
    )
    items = parse_feed_payload(payload, source="微博热搜", limit=5)
    assert len(items) == 2
    assert items[0].title == "独立游戏大爆"
    assert "游戏" in items[0].summary
    assert items[0].url.startswith("https://s.weibo.com/weibo?q=")
    assert items[1].title == "AI新模型开源"


def test_parse_bilibili_popular_and_trending() -> None:
    popular_json = json.dumps(
        {
            "code": 0,
            "data": {
                "list": [
                    {
                        "title": "手搓迷你桌面机器人",
                        "bvid": "BV1xx411c7mD",
                        "owner": {"name": "稚晖君"},
                        "rcmd_reason": {"content": "全站硬核推荐"},
                    }
                ]
            },
        },
        ensure_ascii=False,
    )
    pop_items = parse_json_feed(popular_json, source="B站综合热门", limit=3)
    assert len(pop_items) == 1
    assert pop_items[0].title == "手搓迷你桌面机器人"
    assert "稚晖君" in pop_items[0].summary
    assert pop_items[0].url == "https://www.bilibili.com/video/BV1xx411c7mD"

    trending_json = json.dumps(
        {
            "code": 0,
            "data": {
                "trending": {
                    "list": [
                        {"show_name": "黑神话新DLC传闻", "keyword": "黑神话"},
                    ]
                }
            },
        },
        ensure_ascii=False,
    )
    trend_items = parse_feed_payload(trending_json, source="B站热搜", limit=3)
    assert len(trend_items) == 1
    assert trend_items[0].title == "黑神话新DLC传闻"
    assert trend_items[0].url.startswith("https://search.bilibili.com/all?keyword=")


def test_parse_douyin_hot_search() -> None:
    payload = json.dumps(
        {
            "word_list": [
                {"word": "新疆赛里木湖冬日蓝冰", "hot_value": 12000000},
            ]
        },
        ensure_ascii=False,
    )
    items = parse_feed_payload(payload, source="抖音热搜", limit=3)
    assert len(items) == 1
    assert items[0].title == "新疆赛里木湖冬日蓝冰"
    assert "抖音热搜" in items[0].summary
    assert items[0].url.startswith("https://www.douyin.com/search/")


def test_parse_tieba_and_zhihu_daily() -> None:
    tieba_payload = json.dumps(
        {
            "data": {
                "bang_topic": {
                    "topic_list": [
                        {
                            "topic_name": "网友吐槽奶茶越来越贵",
                            "topic_desc": "一杯快赶上一顿饭了",
                            "discuss_num": 12345,
                            "topic_url": "https://tieba.baidu.com/hottopic/1",
                        }
                    ]
                }
            }
        },
        ensure_ascii=False,
    )
    tb_items = parse_feed_payload(tieba_payload, source="贴吧热议", limit=3)
    assert len(tb_items) == 1
    assert tb_items[0].title == "网友吐槽奶茶越来越贵"
    assert "一杯快赶上一顿饭了" in tb_items[0].summary

    zhihu_payload = json.dumps(
        {
            "stories": [
                {
                    "title": "为什么熬夜后第二天反而很精神？",
                    "hint": "知乎日报 · 3 分钟阅读",
                    "url": "https://daily.zhihu.com/story/999",
                }
            ]
        },
        ensure_ascii=False,
    )
    zh_items = parse_feed_payload(zhihu_payload, source="知乎日报", limit=3)
    assert len(zh_items) == 1
    assert zh_items[0].title == "为什么熬夜后第二天反而很精神？"
    assert zh_items[0].url == "https://daily.zhihu.com/story/999"


def test_surf_feed_presets_catalog_valid() -> None:
    assert 8 <= len(SURF_FEED_PRESETS) <= 12
    names = {p["name"] for p in SURF_FEED_PRESETS}
    assert {"微博热搜", "B站综合热门", "贴吧热议", "游研社", "V2EX热门生活", "知乎日报"}.issubset(names)
    for preset in SURF_FEED_PRESETS:
        assert preset["name"].strip()
        assert preset["url"].startswith(("http://", "https://"))
        assert preset["category"].strip()
