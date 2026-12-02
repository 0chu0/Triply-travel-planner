"""天气节点返回值归一化的回归测试。

复现并锁死线上 bug：海外城市天气查询时 MCP 适配层返回 list，
旧代码直接 data.get(...) 抛 'list' object has no attribute 'get'，
导致整个天气节点失败、模型转而"解释/道歉"使正文超出 8 行硬约束。
"""
import json

from app.agents.routers.destination_router import _coerce_weather_payload


def test_dict_passthrough():
    assert _coerce_weather_payload({"city": "北京"}) == {"city": "北京"}


def test_json_string():
    assert _coerce_weather_payload(json.dumps({"casts": []})) == {"casts": []}


def test_list_of_content_blocks():
    """海外城市场景：适配层返回内容块列表，需取出 text 再解析。"""
    blocks = [{"type": "text", "text": json.dumps({"supported": False, "info": "海外不支持"})}]
    out = _coerce_weather_payload(blocks)
    assert out.get("supported") is False
    assert "海外" in out.get("info", "")


def test_list_of_objects_with_text_attr():
    class Block:
        text = json.dumps({"error": "boom"})

    assert _coerce_weather_payload([Block()]).get("error") == "boom"


def test_empty_list_is_friendly():
    out = _coerce_weather_payload([])
    assert "info" in out and out["info"]


def test_non_json_string():
    assert _coerce_weather_payload("not json").get("info") == "not json"