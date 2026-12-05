"""Agent 关键路径测试：StepConfigMiddleware 的模型分档 + 提示词注入 + 历史窗口。

全程 mock（memory / LLM / 摘要），不触网、不连库，验证中间件核心行为。
"""
import asyncio

from app.core import middleware as mw


class _FakeModel:
    def __init__(self, name):
        self.model_name = name


class _FakeReq:
    def __init__(self, state, messages):
        self.state = state
        self.messages = messages
        self.overrides = {}

    def override(self, **kw):
        self.overrides = kw
        return self


def _make_mw(monkeypatch, model_tier):
    light = _FakeModel("qwen-light")
    main = _FakeModel("qwen-main")
    monkeypatch.setattr(mw, "get_light_llm", lambda: light)
    monkeypatch.setattr(mw, "get_main_llm", lambda: main)

    # memory 服务 mock（middleware 顶部已 import 该名字，需打在 mw 上）
    class _MemSvc:
        async def format_memory_for_prompt(self, uid):
            return ""
    async def _get_mem():
        return _MemSvc()
    monkeypatch.setattr(mw, "get_user_memory_service", _get_mem)

    # 摘要 mock（避免触网）
    async def _no_summary(thread_id, messages, window):
        return ""
    monkeypatch.setattr(mw, "_update_history_summary", _no_summary)

    step_config = {
        "requirement_collection": {
            "requires": [],
            "tools": [],
            "prompt": "你是需求收集助手。",
            "model_tier": model_tier,
        }
    }
    return mw.StepConfigMiddleware(step_config), light, main


def _run(model_tier, messages):
    def _handler(req):
        return ("RESP", req)
    # 通过闭包拿到 middleware
    import app.core.store  # noqa
    return model_tier, messages, _handler


def test_light_tier_selects_light_model(monkeypatch):
    mw_, light, main = _make_mw(monkeypatch, "light")
    req = _FakeReq({"current_step": "requirement_collection", "user_id": "u1"}, [])
    captured = {}
    async def handler(r):
        captured["req"] = r
        return "OK"
    asyncio.run(mw_.awrap_model_call(req, handler))
    assert captured["req"].overrides["model"] is light
    sp = captured["req"].overrides["system_prompt"]
    assert "全局输出规范" in sp and "【当前时间" in sp


def test_main_tier_selects_main_model(monkeypatch):
    mw_, light, main = _make_mw(monkeypatch, "main")
    req = _FakeReq({"current_step": "requirement_collection", "user_id": "u1"}, [])
    captured = {}
    async def handler(r):
        captured["req"] = r
        return "OK"
    asyncio.run(mw_.awrap_model_call(req, handler))
    assert captured["req"].overrides["model"] is main


def test_history_window_trims_messages(monkeypatch):
    mw_, light, main = _make_mw(monkeypatch, "light")
    msgs = [f"m{i}" for i in range(10)]
    req = _FakeReq({"current_step": "requirement_collection", "user_id": "u1"}, msgs)
    captured = {}
    async def handler(r):
        captured["req"] = r
        return "OK"
    asyncio.run(mw_.awrap_model_call(req, handler))
    window = mw.settings.history_window_messages
    assert len(captured["req"].overrides["messages"]) == window
    assert captured["req"].overrides["messages"] == msgs[-window:]